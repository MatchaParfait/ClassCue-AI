"""Isolate installer downloads from persistent runtime and model files.
隔离依赖安装临时文件，在安装验证成功后回收。
"""

import logging
from pathlib import Path
import re


LOGGER = logging.getLogger(__name__)
OWNER = "ClassCue installer cache v1"


def _check_path(path):
    if path.resolve() != path or (path.exists()
            and getattr(path.lstat(), "st_file_attributes", 0) & 0x400):
        raise ValueError("安装缓存不能经过符号链接或目录联接")


def _owner_path(directory):
    return directory.with_suffix(".owner")


def _directory(runtime_root, name):
    if not re.fullmatch(r"[a-z][a-z0-9-]*", name):
        raise ValueError("无效的安装缓存目录名")
    root = Path(runtime_root).absolute()
    directory = root / "install-cache" / name
    for path in (root, directory.parent, directory, _owner_path(directory)):
        _check_path(path)
    return directory


def _owned(directory):
    marker = _owner_path(directory)
    return marker.is_file() and marker.read_text(encoding="utf-8-sig").strip() == OWNER


def install_cache_target(runtime_root, name):
    try:
        directory = _directory(runtime_root, name)
        return directory if directory.is_dir() and _owned(directory) else None
    except (OSError, ValueError):
        return None


def install_cache_targets(runtime_root, names):
    targets = [install_cache_target(runtime_root, name) for name in names]
    return [(path, "依赖安装临时文件") for path in targets if path is not None]


def install_environment(runtime_root, name):
    """Needs the same installer lock as finish_installation()."""
    directory = _directory(runtime_root, name)
    if not _owned(directory):
        if directory.exists() or _owner_path(directory).exists():
            raise ValueError("已有同名目录，无法确认它属于依赖安装")
        directory.parent.mkdir(parents=True, exist_ok=True)
        with _owner_path(directory).open("x", encoding="utf-8") as marker:
            marker.write(OWNER)
    locations = {key: directory / leaf for key, leaf in
                 (("UV_CACHE_DIR", "uv"), ("PIP_CACHE_DIR", "pip"), ("TMP", "tmp"))}
    for path in locations.values():
        _check_path(path)
        path.mkdir(parents=True, exist_ok=True)
    return {**{key: str(path) for key, path in locations.items()},
            "TEMP": str(locations["TMP"]), "TMPDIR": str(locations["TMP"]),
            # A link into the cache would make the installed environment depend on it.
            "UV_LINK_MODE": "hardlink"}


def finish_installation(runtime_root, name):
    """After the readiness check, delete only this installer's own cache."""
    try:
        directory = install_cache_target(runtime_root, name)
        if directory is not None:
            from classcue.storage.cleanup_progress import cleanup_directories, cleanup_events

            with cleanup_events(None):
                cleanup_directories(directory.parent, [(directory, "依赖安装临时文件")],
                                    scope="依赖安装临时文件")
        return True
    except (OSError, ValueError):
        LOGGER.warning("Installer cache cleanup deferred for %s", name, exc_info=True)
        return False


if __name__ == "__main__":
    raise SystemExit(0 if finish_installation(Path.cwd() / ".runtime", "bootstrap") else 1)
