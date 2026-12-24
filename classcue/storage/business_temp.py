"""Project-private scratch for ASR and PDF work; never clean a user's TEMP.

Most jobs write exactly one named file. Allocate it up front so a complete
uninstall can identify the same file even if a worker died while writing it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import time
from uuid import uuid4

from classcue import paths

RELATIVE = Path(".runtime/business-temp")
_ROOT_MARKER = ".classcue-business-root.json"
_JOB_MARKER = ".classcue-job.json"
_PIN = ".original"
_JOB = re.compile(r"job-[0-9a-f]{32}")
_LEAVES = {"timeline.wav", "speech.json", "output.log"}


def _identity(path: Path, *, file=False):
    status = path.lstat()
    kind = stat.S_ISREG if file else stat.S_ISDIR
    if not kind(status.st_mode) or getattr(status, "st_file_attributes", 0) & 0x400 or not status.st_ino:
        raise ValueError("业务临时文件或目录的身份已变化。")
    return [status.st_dev, status.st_ino, getattr(status, "st_birthtime_ns", status.st_ctime_ns if os.name == "nt" else None)]


def _project(project):
    project = Path(project if project is not None else paths.PROJECT_ROOT).absolute()
    if project.resolve() != project:
        raise ValueError("项目位置已变化，未访问临时目录。")
    return project


def _write_marker(path, record):
    with path.open("x", encoding="ascii") as f:
        json.dump({**record, "marker": _identity(path, file=True)}, f, separators=(",", ":"))


def _read_marker(path):
    ident = _identity(path, file=True)
    if path.stat().st_size > 2048:
        raise ValueError("不是应用临时文件记录。")
    record = json.loads(path.read_bytes())
    if not isinstance(record, dict) or record.get("marker") != ident:
        raise ValueError("应用临时文件记录不一致。")
    return record


def temp_root(project=None):
    """Return a private *installation* path; never fall back to system TEMP."""
    project = _project(project)
    root = project / RELATIVE
    runtime = root.parent
    runtime.mkdir(mode=0o700, exist_ok=True)
    _identity(runtime)
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        root_id = _identity(root)
        # Another worker may be in the tiny exclusive mkdir -> marker interval.
        for attempt in range(8):
            try:
                record = _read_marker(root / _ROOT_MARKER)
                if record.get("project") != _identity(project) or record.get("root") != root_id:
                    raise ValueError("业务临时目录不属于本安装。")
                break
            except (FileNotFoundError, json.JSONDecodeError):
                if attempt == 7:
                    raise ValueError("业务临时目录未能确认归属，未写入。") from None
                time.sleep(.02)
    else:
        _write_marker(root / _ROOT_MARKER, {"project": _identity(project), "root": _identity(root)})
    return root


def _job_record(project, folder):
    if folder.parent != project / RELATIVE or not _JOB.fullmatch(folder.name):
        raise ValueError("不是托管作业。")
    root = folder.parent
    _identity(root.parent)
    root_id, job_id = _identity(root), _identity(folder)
    row = _read_marker(folder / _JOB_MARKER)
    if (row.get("project") != _identity(project) or row.get("root") != root_id
            or row.get("job") != [folder.name, job_id] or row.get("leaf") not in _LEAVES):
        raise ValueError("不是本安装创建的作业。")
    return row


def _owned_files(project, folder):
    row = _job_record(project, folder)
    leaf = folder / row["leaf"]
    witness = row.get("file")
    if not isinstance(witness, list) or len(witness) != 3:
        return ()
    pins = ()
    if witness[2] is None:
        pin = folder / _PIN
        if _identity(pin, file=True) != witness:
            return ()
        pins = (pin,)
    try:
        if _identity(leaf, file=True) != row.get("file"):
            return ()  # A replacement at the old name belongs to nobody we can verify.
    except FileNotFoundError:
        return (*pins, folder / _JOB_MARKER)
    return (leaf, *pins, folder / _JOB_MARKER)


def is_timeline_workspace(folder):
    try:
        return _job_record(_project(None), Path(folder)).get("leaf") == "timeline.wav"
    except (OSError, ValueError, TypeError):
        return False


class WorkDirectory:
    def __init__(self, leaf, *, project=None):
        if leaf not in _LEAVES:
            raise ValueError("无效的业务临时文件名。")
        self.project = _project(project)
        root = temp_root(self.project)
        self.folder = root / ("job-" + uuid4().hex)
        self.folder.mkdir(mode=0o700)
        self.name = str(self.folder)
        path = self.folder / leaf
        try:
            with path.open("xb"):
                pass
            ident = _identity(path, file=True)
            if ident[2] is None:
                # Pin the inode on filesystems without creation time, so a later
                # unlinked-and-recreated file can never recycle its identity.
                os.link(path, self.folder / _PIN, follow_symlinks=False)
            _write_marker(self.folder / _JOB_MARKER, {"project": _identity(self.project),
                          "root": _identity(root), "job": [self.folder.name, _identity(self.folder)],
                          "leaf": leaf, "file": ident})
        except BaseException:
            # Never recursively sweep even this newly created work directory.
            path.unlink(missing_ok=True)
            try:
                self.folder.rmdir()
            except OSError:
                pass
            raise

    def cleanup(self):
        try:
            items = _owned_files(self.project, self.folder)
        except FileNotFoundError:
            return
        for path in items:
            path.unlink(missing_ok=True)
        try:
            self.folder.rmdir()  # Foreign additions survive; never rmtree.
        except FileNotFoundError:
            pass
        except OSError:
            if not self.folder.is_dir() or not any(self.folder.iterdir()):
                raise

    def __enter__(self):
        return self.name

    def __exit__(self, *_):
        self.cleanup()


def inspect_scratch(project):
    """Inventory app-created files; a foreign, changed or unreadable scope stays put."""
    project = _project(project)
    root = project / RELATIVE
    owned, retained = set(), set()
    marker = root / _ROOT_MARKER
    try:
        _identity(root.parent)
        root_id = _identity(root)
        row = _read_marker(marker)
        if row.get("project") != _identity(project) or row.get("root") != root_id:
            return owned, {root}
        owned.add(marker)
        for entry in root.iterdir():
            if entry == marker:
                continue
            if not _JOB.fullmatch(entry.name):
                retained.add(entry)
                continue
            try:
                known = set(_owned_files(project, entry))
                if not known:
                    retained.add(entry)
                    continue
                owned.update(known)
                if any(child not in known for child in entry.iterdir()):
                    retained.add(entry)
            except (OSError, ValueError, TypeError):
                retained.add(entry)
    except FileNotFoundError:
        if os.path.lexists(root):
            retained.add(root)
    except (OSError, ValueError, TypeError):
        retained.add(root)
    return owned, retained
