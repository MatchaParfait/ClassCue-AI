"""Inventory only objects a writer created in specific local download slots.

Never infer ownership from a .part suffix. Pre-existing files, user-selected
roots, replaced files and files modified after a writer exits stay untouched.
An unrecorded hard interruption is conservative, not permission to sweep.
"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from classcue.desktop.install_receipt import identity, under

INDEX = ".runtime/uninstall-downloads"
LOG = logging.getLogger(__name__)


def _valid(name):
    if not isinstance(name, str) or any(c in name for c in ("\\", ":")):
        return False
    p = Path(name)
    if p.is_absolute() or p.as_posix() != name or ".." in p.parts:
        return False
    if re.fullmatch(r"\.runtime/updates/\d+\.\d+\.\d+-[a-f0-9]{64}\.part", name):
        return True
    if p.parts[:2] == (".runtime", "torch-packages") and len(p.parts) == 3:
        from classcue.storage.torch_packages import WHEEL_HASHES, wheel_name
        return p.name in {wheel_name(*key) + ".part" for key in WHEEL_HASHES}
    if p.parts[:3] == (".runtime", "slides-cache", "cuda"):
        # Opaque driver-generated cache keys, not arbitrary documents placed beside them.
        return (len(p.parts) >= 4
                and all(re.fullmatch(r"[0-9A-Fa-f]{1,64}", x) for x in p.parts[3:-1])
                and bool(re.fullmatch(r"(?:[0-9A-Fa-f]{8,128}(?:[.][0-9A-Fa-f]{1,64})*(?:[.](?:bin|cubin|ptx))?|index)", p.name)))
    if p.parts[:2] != ("models", "asr") or len(p.parts) < 4:
        return False
    from classcue.video_transcription.models import HUB_ALLOW_PATTERNS, MODELS, RETIRED_MODELS
    model = MODELS.get(p.parts[2]) or RETIRED_MODELS.get(p.parts[2])
    if not model:
        return False
    if len(p.parts) == 4:
        return p.name in {".preparation-state.json", ".preparation-state.json.tmp"}
    if p.parts[3] not in dict(model.repositories):
        return False
    if p.parts[4:6] == (".cache", "huggingface"):
        tail = p.parts[6:]
        if tail in {(".gitignore",), ("CACHEDIR.TAG",)}:
            return True
        if (len(tail) < 2 or tail[0] != "download" or any(s.startswith(".") for s in tail[1:])
                or not tail[-1].endswith((".metadata", ".lock"))):
            return False
        # Only the exact metadata/lock slot for an individual published model file.
        from fnmatch import fnmatchcase
        asset = Path(tail[-1]).stem
        return asset in {"global_cmvn", "units.txt"} or any(fnmatchcase(asset, pat) for pat in HUB_ALLOW_PATTERNS)
    if any(s.startswith(".") for s in p.parts[4:]):
        return False
    from fnmatch import fnmatchcase
    leaf = p.name
    for suffix in (".part.json", ".part.aria2", ".part"):
        if leaf.endswith(suffix):
            leaf = leaf[:-len(suffix)]
            break
    # The ModelScope writer calls track only for items in the validated repository listing.
    return bool(leaf in {"global_cmvn", "units.txt"} or any(fnmatchcase(leaf, pat) for pat in HUB_ALLOW_PATTERNS))


def _stamp(root, name):
    info = under(root, name).lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Not a regular download file")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _index_name(name):
    return sha256(name.encode("utf-8")).hexdigest() + ".json"


def _load(record):
    try:
        if record.stat().st_size <= 8192:
            value = json.loads(record.read_bytes())
            if isinstance(value, dict):
                return value
    except (OSError, ValueError):
        pass
    return {}


def _save(record, data):
    tmp = record.parent / (".write-" + uuid4().hex)
    try:
        with tmp.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=True)
        os.replace(tmp, record)
    finally:
        tmp.unlink(missing_ok=True)


def _enabled(root):
    return (root / ".release-install.json").is_file() and not (root / ".git").exists()


def _authorized(root, name, old):
    idxname = f"{INDEX}/{_index_name(name)}"
    try:
        record = under(root, idxname)
    except FileNotFoundError:
        return old is None
    previous = _load(record)
    return (previous.get("root") == identity(root) and previous.get("path") == name
            and (old is None or previous.get("stamp") == old))


def _settle(root, name, proof=None):
    idxname = f"{INDEX}/{_index_name(name)}"
    try:
        try:
            stamp = _stamp(root, name)
        except FileNotFoundError:
            try:
                under(root, idxname).unlink()
            except FileNotFoundError:
                pass
            return
        (root / ".runtime").mkdir(exist_ok=True)
        under(root, ".runtime")
        (root / INDEX).mkdir(exist_ok=True)
        under(root, INDEX)
        row = {"root": identity(root), "path": name, "stamp": stamp}
        if proof is not None:
            # The reader will verify this digest again when building the uninstall plan.
            checksum = proof(root / name)
            if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
                return
            row["sha256"] = checksum
        _save(root / idxname, row)
    except (OSError, ValueError) as exc:
        LOG.warning("Skipped download inventory for %s: %s", name, exc)


@contextmanager
def track(root, paths, *, proofs=None):
    """The owning download implementation serializes writers of these paths."""
    root = Path(root).absolute()
    watches = []
    if _enabled(root):
        for path in paths:
            try:
                name = Path(path).absolute().relative_to(root).as_posix()
                if not _valid(name):
                    continue
                try:
                    old = _stamp(root, name)
                except FileNotFoundError:
                    old = None
                if _authorized(root, name, old):
                    watches.append((name, proofs.get(path) if proofs else None))
            except (OSError, ValueError):
                continue
    try:
        yield
    finally:
        for name, proof in watches:
            _settle(root, name, proof)


def _compute_files(root, directory):
    found = {}
    try:
        base = under(root, directory.relative_to(root).as_posix())
    except (FileNotFoundError, OSError, ValueError):
        return found
    if not base.is_dir():
        return found
    for parent, children, leaves in os.walk(base, followlinks=False):
        for child in children[:]:
            try:
                if not re.fullmatch(r"[0-9A-Fa-f]{1,64}", child):
                    raise ValueError
                under(root, (Path(parent)/child).relative_to(root).as_posix())
            except (OSError, ValueError):
                children.remove(child)
        for leaf in leaves:
            name = (Path(parent) / leaf).relative_to(root).as_posix()
            if _valid(name):
                try:
                    found[name] = _stamp(root, name)
                except (OSError, ValueError):
                    pass
    return found


@contextmanager
def observe_compute(root, directory):
    """Capture regular cache objects actually created/changed by one local GPU operation."""
    root, directory = Path(root).absolute(), Path(directory).absolute()
    if not _enabled(root) or directory != root / ".runtime/slides-cache/cuda":
        yield
        return
    before = _compute_files(root, directory)
    try:
        yield
    finally:
        for name, stamp in _compute_files(root, directory).items():
            if before.get(name) != stamp:
                try:
                    if _authorized(root, name, before.get(name)):
                        _settle(root, name)
                except (OSError, ValueError):
                    continue


def owned(root, *, include_models=True):
    try:
        directory = under(root, INDEX)
    except (FileNotFoundError, ValueError):
        return
    if not directory.is_dir():
        return
    for record in directory.iterdir():
        try:
            if not re.fullmatch(r"[a-f0-9]{64}\.json", record.name):
                continue
            under(root, record.relative_to(root).as_posix())
            value = _load(record)
            name = value.get("path")
            if (not _valid(name) or record.name != _index_name(name)
                    or value.get("root") != identity(root)):
                continue
            if not include_models and not name.startswith(".runtime/updates/"):
                continue
            checksum = value.get("sha256")
            if (checksum is not None and (not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum))
                    or "/.cache/huggingface/" in name and not checksum):
                continue
            try:
                if _stamp(root, name) == value.get("stamp"):
                    yield root / name, checksum
            except (FileNotFoundError, ValueError):
                pass
            yield record, None
        except (OSError, ValueError):
            continue
