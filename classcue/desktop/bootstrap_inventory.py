"""Read Windows bootstrap checkpoints without ever treating a directory as a deletion claim."""
from __future__ import annotations

import ctypes
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct

from classcue.desktop.install_receipt import under
from classcue.desktop.bootstrap_provenance import verify

LEDGER = ".runtime/bootstrap-receipts"
KEYS = ("bin", "python", "venv")
MAX = 64 * 1024 * 1024
HEX = re.compile("[a-f0-9]{32}")


@lru_cache(maxsize=1)
def _kernel():
    from ctypes import wintypes as w
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    dll.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
    dll.CreateFileW.restype = w.HANDLE
    dll.GetFileInformationByHandle.argtypes = (w.HANDLE, ctypes.c_void_p)
    dll.GetFileInformationByHandle.restype = w.BOOL
    dll.CloseHandle.argtypes = (w.HANDLE,)
    return dll


def stamp(path: Path):
    """Match unsigned native volume/file IDs and FILETIME without rounding through floats."""
    if os.name != "nt":  # portable, isolated receipt fixtures
        s = path.lstat()
        if stat.S_ISLNK(s.st_mode):
            raise ValueError("link")
        return f"{s.st_dev}:{s.st_ino >> 32}:{s.st_ino & 0xffffffff}", s.st_size, s.st_mtime_ns // 100 + 116444736000000000
    k = _kernel()
    h = k.CreateFileW("\\\\?\\" + str(path), 128, 7, None, 3, 0x00200000 | 0x02000000, None)
    if h == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = ctypes.create_string_buffer(52)  # BY_HANDLE_FILE_INFORMATION: 13 DWORDs
        if not k.GetFileInformationByHandle(h, info):
            raise ctypes.WinError(ctypes.get_last_error())
        n = struct.unpack("<13I", info.raw)
        if n[0] & 0x400:
            raise ValueError("link or junction")
        return f"{n[7]}:{n[11]}:{n[12]}", n[8] << 32 | n[9], n[6] << 32 | n[5]
    finally:
        k.CloseHandle(h)


def _read(file, project_id, ledger_id, key, owner, directory):
    if not file.is_file() or file.stat().st_size > MAX:
        return None
    raw = file.read_bytes()
    envelope = json.loads(raw)
    payload = envelope["payload"].encode("utf-8")
    if envelope["checksum"] != hashlib.sha256(payload).hexdigest():
        return None
    row = json.loads(payload)
    if (row["schema"] != 1 or row["installation"] != project_id or row["ledger"] != ledger_id
            or row["self"] != stamp(file)[0] or row["component"] != key or row["directory"] != directory
            or not HEX.fullmatch(row["owner"]) or owner is not None and row["owner"] != owner
            or not isinstance(row["files"], dict) or len(row["files"]) > 100000):
        return None
    return row


def inventory(root):
    """Only known unchanged individually recorded objects; directories are empty-only."""
    files, directories = set(), set()
    try:
        ledger = under(root, LEDGER)
        project_id, ledger_id = stamp(root)[0], stamp(ledger)[0]
    except (ValueError, OSError):
        return files, directories
    for key in KEYS:
        try:
            base = under(root, ".runtime/" + key)
            directory = stamp(base)[0]
            owner_file = under(ledger, key + ".owner.json")
            owner = _read(owner_file, project_id, ledger_id, key, None, directory)
            if owner is None or owner["files"]:
                continue
            files.add(owner_file)
            directories.add(base)
            candidates=set()  # phase observations are not proof of producer ownership
            for entry in ledger.iterdir():
                match = re.fullmatch(key + r"\.(?:[a-f0-9]{32}|done)\.json", entry.name)
                if not match:
                    continue
                try:
                    entry = under(ledger, entry.name)
                    proof = _read(entry, project_id, ledger_id, key, owner["owner"], directory)
                    if proof is None:
                        continue
                    for rel, expected in proof["files"].items():
                        try:
                            if key == "bin" and rel.casefold() not in {"uv.exe", "uvx.exe", "uvw.exe"}:
                                continue
                            item = under(base, rel)
                            if item.is_file() and ":".join(map(str, stamp(item))) == expected:
                                candidates.add(item)
                        except (ValueError, OSError, TypeError):
                            pass
                    files.add(entry)
                except (OSError, ValueError, TypeError, KeyError, RecursionError):
                    pass
            files.update(verify(root, key, base, candidates))
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            pass
    return files, directories
