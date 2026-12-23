"""Default study exports. Receipts prove individual files; an arbitrary directory is never owned.

导出时记录完成的文件，彻底卸载仅承认安装目录内的标准位置及未被更改的成品。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
from uuid import uuid4


DEFAULT_LEAF = "exports"
LEDGER = ".runtime/study-export-receipts"
_LOCAL = "@standard-library"
_FORMAT = "ClassCue-AI:study-export:1"
_HEX = re.compile(r"[0-9a-f]{64}")
_RECORD_NAME = re.compile(r"[0-9a-f]{32}\.json")
_MAX_RECORD = 16384


def default_export_directory(project: Path) -> Path:
    from classcue.storage.directories import active_library_directory
    return active_library_directory(project) / DEFAULT_LEAF


def _standard(project):
    return project / "data" / "library" / DEFAULT_LEAF


def _plain(path):
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("无效的归属记录路径")
    for part in (*reversed(path.parents), path):
        s = part.lstat()
        if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400:
            raise ValueError("归属不明确：保留链接或目录联接")
    return s


def _id(s):
    if not s.st_ino:
        raise ValueError("文件系统未提供稳定的文件身份")
    return [s.st_dev, s.st_ino]


def _creation(s):
    # Up through Python 3.11 Windows exposes creation time as st_ctime.
    return getattr(s, "st_birthtime_ns", s.st_ctime_ns if os.name == "nt" else None)


def _fingerprint(s):
    return [*_id(s), s.st_size, s.st_mtime_ns, getattr(s, "st_birthtime_ns", None)]


def _leaf(name):
    return (isinstance(name, str) and 0 < len(name) < 256 and Path(name).name == name
            and PureWindowsPath(name).name == name and not PureWindowsPath(name).drive
            and not re.search(r'[\x00-\x1f\x7f<>:"/\\|?*]', name)
            and Path(name).suffix in (".studyshare", ".studybundle", ".pdf"))


def _bytes(obj):
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def _write(project, directory, directory_stat, obj):
    if directory != default_export_directory(project) or not os.path.samestat(_plain(directory), directory_stat):
        raise ValueError("默认导出目录的身份已变化")
    root_id = _id(_plain(project))
    # Unique immutable receipts, not a read/modify/write manifest. Concurrent saves cannot lose a row.
    runtime = project / ".runtime"
    runtime.mkdir(exist_ok=True)
    _plain(runtime)
    ledger = project / LEDGER
    ledger.mkdir(exist_ok=True)
    ledger_id = _id(_plain(ledger))
    receipt = ledger / (uuid4().hex + ".json")
    with receipt.open("xb") as stream:
        row = {**obj, "format": _FORMAT, "installation": root_id, "ledger": ledger_id,
               "receipt": _id(os.fstat(stream.fileno())), "token": receipt.stem,
               "directory": _id(directory_stat), "scope": _LOCAL if directory == _standard(project) else str(directory)}
        data = _bytes({"row": row, "checksum": hashlib.sha256(_bytes(row)).hexdigest()})
        if len(data) > _MAX_RECORD:
            raise ValueError("导出位置过长，无法登记归属")
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return receipt


def record_default_directory(project: Path, directory: Path, *, directory_stat: os.stat_result):
    """Only after this app exclusively created the exact default leaf, never on exist_ok."""
    _write(project, directory, directory_stat, {"kind": "created-directory"})


def record_default_export(project: Path, path: Path, *, directory_stat: os.stat_result,
                          file_stat: os.stat_result, sha256: str, size: int):
    """Called after exclusive publication. A receipt error must not turn a saved package into a failure."""
    s = _plain(path)
    if (not _leaf(path.name) or not stat.S_ISREG(s.st_mode) or not os.path.samestat(s, file_stat)
            or not _HEX.fullmatch(sha256) or size <= 0 or s.st_size != size):
        raise ValueError("成品的文件身份或大小已变化")
    _write(project, path.parent, directory_stat, {"kind": "package", "name": path.name,
                                                  "file": _fingerprint(s), "sha256": sha256})


def record_stage(project, path, directory_stat, file_stat):
    """Witness the default stage *before* any large write. Never register an external target."""
    if path.parent != _standard(project):
        return None
    name = path.name
    if (not re.fullmatch(r"\.classcue-[a-f0-9]{32}\.part", name)
            or not os.path.samestat(_plain(path), file_stat) or not stat.S_ISREG(file_stat.st_mode)):
        raise ValueError("导出中间文件的身份已变化。")
    birth = _creation(file_stat)
    ticket = _write(project, path.parent, directory_stat, {"kind": "stage", "name": name,
                    "file": [*_id(file_stat), birth]})
    if birth is None:
        # Without a birth timestamp an inode may be reused. A second name pins the
        # original inode without consuming a second copy of the file's contents.
        os.link(path, ticket.with_suffix(".pin"), follow_symlinks=False)
    return ticket, _identity_for_stage(ticket.stat())


def _identity_for_stage(st):
    return [*_id(st), _creation(st)]


def retire_stage(ticket, project, path, file_stat):
    if ticket is None:
        return
    record, original = ticket
    if _identity_for_stage(_plain(record)) != original:
        return
    row, _ = _read_record(record, _id(_plain(project)), _id(_plain(record.parent)))
    if row.get("kind") != "stage" or row.get("name") != path.name or row.get("file") != _identity_for_stage(file_stat):
        return
    # If the original .part is still there, e.g. a transient NT lock, keep the ticket.
    try:
        if os.path.samestat(_plain(path), file_stat):
            return
    except FileNotFoundError:
        pass
    pin = record.with_suffix(".pin")
    if _creation(file_stat) is None:
        if not os.path.samestat(_plain(pin), file_stat):
            return
        pin.unlink()
    record.unlink()


@dataclass
class Ownership:
    # Absolute paths in packages/records can ONLY be descendants of fixed LOCAL roots.
    packages: dict[Path, str] = field(default_factory=dict)
    records: dict[Path, str] = field(default_factory=dict)
    retained: set[Path] = field(default_factory=set)
    outside: set[str] = field(default_factory=set)  # display only; never open or delete
    created: bool = False


def _read_record(path, project_id, ledger_id):
    before = _plain(path)
    if not stat.S_ISREG(before.st_mode) or before.st_size > _MAX_RECORD or not _RECORD_NAME.fullmatch(path.name):
        raise ValueError("不是可核验的导出回执")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(before, opened):
            raise ValueError("回执已变化")
        raw = stream.read(_MAX_RECORD + 1)
    if len(raw) != before.st_size or not os.path.samestat(before, _plain(path)):
        raise ValueError("回执已变化")
    record = json.loads(raw); row = record["row"]
    if (type(row) is not dict or record["checksum"] != hashlib.sha256(_bytes(row)).hexdigest()
            or row["format"] != _FORMAT or row["installation"] != project_id or row["ledger"] != ledger_id
            or row["receipt"] != _id(before) or row["token"] != path.stem
            or row["kind"] not in {"created-directory", "package", "stage"}
            or not isinstance(row["directory"], list) or len(row["directory"]) != 2
            or any(type(n) is not int for n in row["directory"])):
        raise ValueError("回执不能证明本次安装的归属")
    if row["kind"] == "package" and (not _leaf(row["name"]) or not _HEX.fullmatch(row["sha256"])
            or not isinstance(row["file"], list) or len(row["file"]) != 5
            or any(type(n) is not int for n in row["file"][:4])
            or row["file"][4] is not None and type(row["file"][4]) is not int):
        raise ValueError("无效的成品归属记录")
    if row["kind"] == "stage" and (row.get("scope") != _LOCAL
            or not isinstance(row.get("name"), str) or not re.fullmatch(r"\.classcue-[a-f0-9]{32}\.part", row["name"])
            or not isinstance(row.get("file"), list) or len(row["file"]) != 3
            or any(type(n) is not int for n in row["file"][:2])
            or row["file"][2] is not None and type(row["file"][2]) is not int):
        raise ValueError("无效的导出中间文件记录")
    return row, hashlib.sha256(raw).hexdigest()


def inspect_default_exports(project: Path, *, local_exclusive: bool) -> Ownership:
    """Read only the current installation's receipts. Never follow a location supplied by a receipt."""
    out = Ownership(); directory = _standard(project); ledger = project / LEDGER
    try:
        current = default_export_directory(project)
        if current != directory:
            out.outside.add(str(current))  # including absent/disconnected libraries, no disk scan
    except (OSError, ValueError):
        pass
    try:
        current_id = _id(_plain(directory)) if local_exclusive else None
    except (ValueError, OSError):
        current_id = None
    try:
        root_id = _id(_plain(project)); ledger_id = _id(_plain(ledger))
        pins = set()
        for p in ledger.iterdir():
            if p.suffix == ".pin":
                pins.add(p)
                continue
            try:
                row, checksum = _read_record(p, root_id, ledger_id)
                scope = row["scope"]
                if scope != _LOCAL:
                    # Informative locations only: even a valid, reachable old library is not ours to delete.
                    if (not isinstance(scope, str) or not Path(scope).is_absolute() or
                            Path(scope).name != DEFAULT_LEAF or ".." in Path(scope).parts or any(ord(c) < 32 for c in scope)):
                        raise ValueError("无效的外部位置")
                    out.outside.add(scope)
                elif current_id is not None and row["directory"] == current_id:
                    if row["kind"] == "stage":
                        # Never trust an arbitrary path in a ticket. A pin is in the
                        # installation ledger, never in another volume or user's directory.
                        stage = directory / row["name"]
                        pin = p.with_suffix(".pin")
                        ident = row["file"]
                        pinned = False
                        if ident[2] is None:
                            try:
                                ps = _plain(pin)
                                pinned = stat.S_ISREG(ps.st_mode) and _identity_for_stage(ps) == ident
                            except FileNotFoundError:
                                pass
                        from classcue.updates.security import digest
                        if pinned:
                            out.records[pin] = digest(pin)
                        try:
                            st = _plain(stage)
                            if (stat.S_ISREG(st.st_mode) and _identity_for_stage(st) == ident
                                    and (pinned or ident[2] is not None)):
                                out.packages[stage] = out.records[pin] if pinned else digest(stage)
                            else:
                                out.retained.add(stage)
                        except FileNotFoundError:
                            pass
                    elif row["kind"] == "created-directory":
                        out.created = True
                    else:
                        package = directory / row["name"]
                        try:
                            s = _plain(package)
                        except FileNotFoundError:
                            pass  # User moved or deleted the file. Do not search for it.
                        else:
                            if stat.S_ISREG(s.st_mode) and _fingerprint(s) == row["file"]:
                                out.packages[package] = row["sha256"]
                            else:
                                out.retained.add(package)
                out.records[p] = checksum
            except (ValueError, OSError, TypeError, KeyError, RecursionError):
                out.retained.add(ledger)
        if pins - out.records.keys():
            out.retained.add(ledger)
    except FileNotFoundError:
        pass
    except (ValueError, OSError):
        out.retained.add(ledger)
    return out
