"""Only a producer's known contents may turn a first-run snapshot into deletion authority."""
from __future__ import annotations

import base64
import csv
from email.parser import BytesHeaderParser
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tomllib

from classcue.desktop.install_receipt import under

CATALOG = "bootstrap-cpython-inventory.json"
_PYTHON = re.compile(r"cpython-3\.12(?:\.\d+)?-windows-(?:x86_64|aarch64|i686)-[a-z0-9_]+", re.I)
_BUILTINS = {"python.exe", "pythonw.exe", "python3.dll", "python312.dll", "vcruntime140.dll",
             "vcruntime140_1.dll", "license.txt", "news.txt"}
_TEXT = {".py", ".txt", ".cfg", ".tcl", ".h", ".ps1", ".bat", ".pth", ".pyi"}
# uv activation templates (including extensionless POSIX variants) embed the local
# venv root. Only these precise scaffold names get path normalization; unknown
# scripts never become eligible by sharing a suffix with them.
_ACTIVATION = {"@venv/scripts/"+leaf for leaf in
               ("activate", "activate.bat", "activate.csh", "activate.fish", "activate.nu",
                "activate.ps1", "activate.xsh", "activate_this.py", "deactivate.bat")}

_LIMIT = 128 * 1024 * 1024


def _catalog_id(relative, file):
    if file.stat().st_size > _LIMIT:
        return ""
    h = hashlib.sha256(relative.casefold().encode() + b"\0")
    with file.open("rb") as stream:
        if (file.suffix.lower() in _TEXT or relative.casefold() in _ACTIVATION) and file.stat().st_size <= 8 * 1024 * 1024:
            data=stream.read().replace(b"\r\n", b"\n")
            if relative.casefold() in _ACTIVATION:
                parts=relative.removeprefix("@venv/").split("/")
                anchor=file.parents[len(parts)-1]
                for variant in {str(anchor),anchor.as_posix(),str(anchor).replace("\\","\\\\")}:
                    data=data.replace(variant.encode("utf-8"),b"@venv")
            h.update(data)
        else:
            for block in iter(lambda: stream.read(1048576), b""):
                h.update(block)
    return h.hexdigest()


def write_reference(base: Path, target: Path, *, store=None, venv=None):
    """Each release contains anonymous fingerprints of the pristine uv-managed x64
    distribution, not the environment of the computer being uninstalled."""
    allowed = {"lib", "dlls", "include", "libs", "tcl"}
    marks = set()
    for prefix, anchor in (("",base),("@uvstore/",store),("@venv/",venv)):
        if anchor is None:
            continue
        for folder, dirs, files in os.walk(anchor, followlinks=False):
            here = Path(folder)
            dirs[:] = [d for d in dirs if not (here/d).is_symlink()
                       and not getattr((here/d).lstat(), "st_file_attributes", 0) & 0x400
                       and (store is not None or ((here!=base or d.lower() in allowed)
                            and d.lower() not in {"site-packages","__pycache__"}))]
            if prefix == "@uvstore/" and here == store:
                dirs[:] = []  # distribution files already catalogued under their portable relative names
            for name in files:
                path=here/name
                if store is None and here==base and name.lower() not in _BUILTINS:
                    continue
                if path.is_symlink() or not stat.S_ISREG(path.lstat().st_mode) or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
                    continue
                item=_catalog_id(prefix+path.relative_to(anchor).as_posix(),path)
                if item:
                    marks.add(item)
    target.write_text(json.dumps({"format":1,"files":sorted(marks)},separators=(",",":")),encoding="ascii")


@lru_cache(maxsize=1)
def reference():
    folder=getattr(sys, "_MEIPASS", None)
    if not folder:
        return frozenset()
    try:
        record=json.loads((Path(folder)/CATALOG).read_bytes())
        return frozenset(record["files"]) if record["format"] == 1 else frozenset()
    except (OSError, TypeError, ValueError, KeyError):
        return frozenset()


def _actual_digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def _wheel_files(project, base, scope, candidates):
    """uv.lock names the distribution; its unchanged METADATA and RECORD must both have
    been observed in provisioning. Never trust a filename, extension or wheel row alone."""
    try:
        lock=tomllib.loads((project/"uv.lock").read_text(encoding="utf-8"))
        canonical=lambda s: re.sub(r"[-_.]+", "-", str(s)).lower()
        packages={(canonical(p["name"]), str(p["version"])) for p in lock["package"] if "version" in p}
    except (ValueError, OSError, KeyError, TypeError):
        return set()
    verified=set()
    for record in candidates:
        if (record.name != "RECORD" or not record.parent.name.endswith(".dist-info")
                or record.parent.parent != scope or record.stat().st_size > 8*1024*1024):
            continue
        meta = record.parent/"METADATA"
        if meta not in candidates or meta.stat().st_size > 4*1024*1024:
            continue
        try:
            msg=BytesHeaderParser().parsebytes(meta.read_bytes())
            label = re.fullmatch(r"(.+)-([^-]+)\.dist-info", record.parent.name)
            if (not label or (canonical(msg["Name"]),msg["Version"]) not in packages
                    or (canonical(label[1]),label[2]) != (canonical(msg["Name"]), msg["Version"])):
                continue
            entries = {}
            with record.open(encoding="utf-8", newline="") as stream:
                for row in csv.reader(stream):
                    if len(row) != 3 or "\\" in row[0] or ":" in row[0] or Path(row[0]).is_absolute():
                        continue
                    # RECORD can legitimately refer to ../../Scripts/name.exe. Normalize inside the
                    # fixed component; under() rejects linked ancestors before we open the file.
                    try:
                        rel=Path(os.path.normpath(scope/row[0])).relative_to(base)
                    except ValueError:
                        continue
                    target=base/rel
                    if target in candidates and re.fullmatch(r"sha256=[A-Za-z0-9_-]{43}", row[1]):
                        entries[target] = row[1][7:]
            # A partial/corrupt RECORD is not adequate to bless arbitrary neighbours.
            if entries.get(meta) != base64.urlsafe_b64encode(_actual_digest(meta)).decode().rstrip("="):
                continue
            for target, expected in entries.items():
                if base64.urlsafe_b64encode(_actual_digest(under(base, target.relative_to(base).as_posix()))).decode().rstrip("=") == expected:
                    verified.add(target)
            verified.add(record)
        except (ValueError, OSError, TypeError, csv.Error):
            continue
    return verified


def _scaffold(base, file):
    relative=file.relative_to(base).as_posix().lower()
    if relative == ".gitignore":
        return file.stat().st_size<256 and file.read_bytes().strip() in {b"*", b"# Automatically created by uv.\n*"}
    if relative == "cachedir.tag":
        return file.stat().st_size<1024 and file.read_bytes().startswith(b"Signature: 8a477f597d28d172789f06886806bc55")
    if relative == "pyvenv.cfg" and file.stat().st_size<16384:
        config=dict(line.split(" = ",1) for line in file.read_text(encoding="utf-8").splitlines() if " = " in line)
        return bool(config.get("uv") and config.get("home") and config.get("version_info"))
    return False


def verify(project, key, base, candidates):
    if key == "bin":
        # These exact output names are checkpointed only during uv's own download invocation.
        return {p for p in candidates if p.parent == base and p.name.lower() in {"uv.exe","uvx.exe","uvw.exe"}
                and _pe(p)}
    known=set()
    marks=reference()
    if key == "venv":
        known.update(_wheel_files(project, base, base/"Lib/site-packages", candidates))
    for file in candidates - known:
        try:
            rel=file.relative_to(base).as_posix()
            if key == "python":
                bits=rel.split("/",1)
                relative=bits[1] if len(bits)==2 and _PYTHON.fullmatch(bits[0]) else "@uvstore/"+rel
                if marks and _catalog_id(relative,file) in marks:
                    known.add(file)
            elif key == "venv":
                if (marks and _catalog_id("@venv/"+rel,file) in marks) or _scaffold(base,file):
                    known.add(file)
                elif marks and rel.lower() in {"scripts/python.exe", "scripts/pythonw.exe"}:
                    # Windows venv launchers ship under Lib/venv/scripts/nt in the reference Python.
                    leaf=file.name.lower()
                    if any(_catalog_id(p,file) in marks for p in (leaf, "Lib/venv/scripts/nt/"+leaf,
                                                                 "Lib/venv/scripts/nt/venvlauncher.exe" if leaf=="python.exe"
                                                                 else "Lib/venv/scripts/nt/venvwlauncher.exe")):
                        known.add(file)
        except (ValueError, OSError, UnicodeError):
            continue
    return known


def _pe(file):
    try:
        with file.open("rb") as f:
            prefix=f.read(64)
            if len(prefix)!=64 or prefix[:2] != b"MZ":
                return False
            offset=int.from_bytes(prefix[60:64], "little")
            if offset < 64 or offset>1048576:
                return False
            f.seek(offset)
            return f.read(4)==b"PE\0\0"
    except OSError:
        return False
