"""Record files created by first-run provisioning in previously empty private roots.

A directory name or Python environment marker alone is not an ownership claim.
Untracked legacy runtime files stay visible for manual review. Never adopt an
existing environment, source tree, custom model cache, or external directory.
"""
from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from uuid import uuid4
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile

NAME = ".runtime/uninstall-bootstrap.json"
ASR_ENVS = {"qwen-asr", "firered-asr2", "paraformer-cpu", "paraformer-gpu", "dolphin-cpu",
            "dolphin-gpu", "fun-asr-nano-cpu", "fun-asr-nano-gpu", "slides-gpu"}
ROOTS = {".runtime/bin", ".runtime/python", ".runtime/venv", *(".runtime/" + n for n in ASR_ENVS)}
PROFILE_RECORD = ".runtime/webview-ownership.json"


def identity(path):
    s = path.lstat()
    if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400:
        raise ValueError("拒绝跟随链接。")
    return [s.st_dev, s.st_ino]


def under(root, name):
    if not isinstance(name, str) or ":" in name or "\\" in name:
        raise ValueError("无效的所有权记录。")
    p = Path(name)
    if p.is_absolute() or ".." in p.parts or p.as_posix() != name:
        raise ValueError("无效的所有权记录。")
    actual = root / p
    for ancestor in (*reversed(actual.parents), actual):
        identity(ancestor)
    return actual


def capture(root, fresh):
    root = Path(root).absolute()
    if not (root / ".release-install.json").is_file() or (root / ".git").exists():
        return
    if any(key not in ROOTS for key in fresh):
        raise ValueError("非应用私有的环境目录。")
    target = root / NAME
    saved = json.loads(under(root, NAME).read_bytes()) if os.path.lexists(target) else {}
    if saved and saved.get("installation") != identity(root):
        return
    for key in fresh:
        base = under(root, key)
        files = {}
        for directory, children, leaves in os.walk(base, followlinks=False):
            parent = Path(directory)
            safe_children = []
            for name in children:
                try:
                    identity(parent / name)
                    safe_children.append(name)
                except (OSError, ValueError):
                    pass
            children[:] = safe_children
            for name in leaves:
                p = parent / name
                try:
                    ident = identity(p)
                    meta = p.stat()
                    if stat.S_ISREG(meta.st_mode):
                        files[p.relative_to(base).as_posix()] = [*ident, meta.st_size, meta.st_mtime_ns]
                except (OSError, ValueError):
                    pass
        saved.setdefault("components", {})[key] = {"directory": identity(base), "files": files}
    saved["installation"] = identity(root)
    with NamedTemporaryFile(mode="w", encoding="ascii", dir=target.parent, delete=False) as tmp:
        json.dump(saved, tmp, ensure_ascii=True, separators=(",", ":"))
    os.replace(tmp.name, target)


def owned(root):
    target = root / NAME
    if not target.exists():
        return
    saved = json.loads(under(root, NAME).read_bytes())
    if saved.get("installation") != identity(root):
        return
    for key, component in saved.get("components", {}).items():
        if key not in ROOTS:
            continue
        try:
            base = under(root, key)
        except FileNotFoundError:
            continue
        if component.get("directory") != identity(base):
            continue
        for relative, fingerprint in component.get("files", {}).items():
            try:
                p = under(base, relative)
                s = p.stat()
            except FileNotFoundError:
                continue
            if [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns] == fingerprint and stat.S_ISREG(s.st_mode):
                yield p
    yield target


@contextmanager
def record_provisioning(root, component):
    root, component = Path(root), Path(component)
    allowed = {root / ".runtime" / name for name in ASR_ENVS}
    fresh = (component in allowed and not os.path.lexists(component)
             and not (root / ".git").exists() and (root / ".release-install.json").is_file())
    try:
        yield
    finally:
        if fresh and (component / "pyvenv.cfg").is_file():
            try:
                # Serialize writers from independently prepared components.
                from filelock import FileLock
                with FileLock(str(root / (NAME + ".lock")), timeout=20):
                    capture(root, [component.relative_to(root).as_posix()])
            except (ValueError, OSError) as e:
                logging.getLogger(__name__).warning("Ownership inventory not recorded: %s", e)


def owned_profile(root):
    name = root / PROFILE_RECORD
    if not name.exists():
        return None
    obj = json.loads(under(root, PROFILE_RECORD).read_bytes())
    token = obj.get("token", "")
    if not isinstance(token, str) or len(token) != 32 or any(c not in "0123456789abcdef" for c in token):
        return None
    try:
        path = under(root, ".runtime/webview/profile-" + token)
    except FileNotFoundError:
        return None
    return path if obj.get("root") == identity(root) and obj.get("directory") == identity(path) else None


def desktop_profile(root):
    """Old WebView profiles stay at their existing location. Allocate a
    separate, exclusively created user-data folder for NEW signed installs."""
    base = root / ".runtime/webview"
    if (root / ".git").exists() or not (root / ".release-install.json").is_file():
        return base
    existing = owned_profile(root)
    if existing is not None:
        return existing
    if os.path.lexists(base) or os.path.lexists(root / PROFILE_RECORD):
        return base
    under(root, ".runtime")
    base.mkdir()
    token = uuid4().hex
    path = base / ("profile-" + token)
    path.mkdir()
    with (root / PROFILE_RECORD).open("x", encoding="ascii") as out:
        json.dump({"token": token, "root": identity(root), "directory": identity(path)}, out)
    return path


if __name__ == "__main__":
    import sys
    capture(Path(__file__).resolve().parents[2], sys.argv[1:])
