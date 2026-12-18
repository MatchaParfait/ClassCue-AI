"""Record files created by first-run provisioning in previously empty private roots.

A directory name or Python environment marker alone is not an ownership claim.
Untracked legacy runtime files stay visible for manual review. Never adopt an
existing environment, source tree, custom model cache, or external directory.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile

NAME = ".runtime/uninstall-bootstrap.json"
ROOTS = {".runtime/bin", ".runtime/python", ".runtime/venv", ".runtime/webview"}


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
    saved = json.loads(target.read_bytes()) if target.exists() else {}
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


if __name__ == "__main__":
    import sys
    capture(Path(__file__).resolve().parents[2], sys.argv[1:])
