"""Clean synthetic installations only. Do not touch the current desktop or registry."""
import base64
import os
from pathlib import Path
import sqlite3
import subprocess
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from classcue.desktop import uninstall as u
from classcue.desktop import install_receipt
from classcue.updates.security import digest, sign


def put(path, data=b"test"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def install(tmp_path, monkeypatch):
    root = tmp_path / "安装 样例"
    key = Ed25519PrivateKey.generate()
    private = base64.b64encode(key.private_bytes_raw()).decode()
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    monkeypatch.setattr(u, "OFFICIAL_KEY", public)
    cfg = json.dumps({"repository": u.REPOSITORY, "public_key": public, "data_schema": 1})
    put(root / "release_config.json", cfg.encode())
    shipped = ["release_config.json", "pyproject.toml", "uv.lock", "scripts/desktop_launcher.vbs",
               "frontend/dist/index.html"]
    for name in shipped[1:]:
        put(root / name)
    hashes = {name: digest(root / name) for name in shipped}
    marker = sign({"schema": 1, "version": "1.2.0", "repository": u.REPOSITORY,
                   "data_schema": 1, "files": hashes}, private)
    put(root / u.MARKER, json.dumps(marker).encode())
    monkeypatch.delenv("CLASSROOM_DATA_ROOT", raising=False)
    return root


def test_tracks_owned_files_not_neighbors_and_protects_moved_video(install, tmp_path):
    root = install
    lib = root / "data/library"
    vid = put(lib / "videos/course.mp4")
    original = put(tmp_path / "original.mp4")
    outside = put(lib / "videos/my-export.mp4")
    screenshot = put(lib / "question-captures" / ("b" * 32 + ".image"))
    slide = put(lib / "slides" / ("c" * 64) / "generation-xyz/known.jpg")
    (lib / "project.db").touch()
    with sqlite3.connect(lib / "project.db") as db:
        db.execute("CREATE TABLE videos(video_path,content_hash)")
        db.executemany("INSERT INTO videos VALUES(?,?)", [(str(vid), digest(vid)), (str(original), digest(original))])
        db.execute("CREATE TABLE question_captures(id,image_hash)")
        db.execute("INSERT INTO question_captures VALUES(?,?)", ("b"*32, digest(screenshot)))
        db.execute("CREATE TABLE video_slides(image_path,image_hash)")
        db.execute("INSERT INTO video_slides VALUES(?,?)",
                   (slide.relative_to(lib/"slides").as_posix(), digest(slide)))
    put(root / "data/asr_storage.json", json.dumps({"log_dir": str(tmp_path/"my logs")}).encode())
    put(root / ".runtime/course_tools_auth.json")
    put(root / "notes.txt")
    put(root / ".venv/pyvenv.cfg")
    put(root / ".venv/private.md")
    put(root / ".runtime/updates/staging" / ("a"*32) / "private.md")
    result = u.build_plan(root)
    files = set(result["files"])
    assert {vid.relative_to(root).as_posix(), screenshot.relative_to(root).as_posix(),
            slide.relative_to(root).as_posix(), ".runtime/course_tools_auth.json", "data/library/project.db"} <= files
    assert outside.relative_to(root).as_posix() not in files and str(original) not in files
    assert "notes.txt" not in files and not any(x.startswith(".venv/") for x in files)
    assert result["trees"] == [] and str(tmp_path / "my logs") in result["external"]


def test_setup_proves_registration_files_instead_of_executing_them(install):
    with pytest.raises(ValueError, match="旧版 Setup"):
        u.build_plan(install, "1.0.0")
    a,b = (put(install / n) for n in ("unins000.exe", "unins000.dat"))
    put(install / u.SETUP_RECORD, f"{digest(a)}\r\n{digest(b)}".encode())
    assert u.build_plan(install, "1.0.0")["files"]["unins000.dat"] == digest(b)
    a.write_bytes(b"new owner")
    with pytest.raises(ValueError, match="已改变"):
        u.build_plan(install, "1.0.0")


def test_untracked_or_replaced_at_receipt_path_is_preserved(install):
    known = put(install / ".runtime/venv/known.py")
    replaced = put(install / ".runtime/venv/replaced.py")
    install_receipt.capture(install, [".runtime/venv"])
    replaced.write_text("different")
    put(install / ".runtime/venv/user.txt")
    result = u.build_plan(install)
    assert known.relative_to(install).as_posix() in result["files"]
    assert ".runtime/venv/replaced.py" not in result["files"]
    assert ".runtime/venv/user.txt" not in result["files"]
    assert ".runtime/venv" not in result["trees"]


def test_workspace_tamper_and_link_fail_closed(install, tmp_path):
    (install / ".git").mkdir()
    with pytest.raises(ValueError, match="源码工作区"):
        u.build_plan(install)
    (install / ".git").rmdir()
    put(install / "uv.lock", b"modified")
    with pytest.raises(ValueError, match="已改动"):
        u.build_plan(install)
    put(install / "uv.lock")
    external = tmp_path / "other"
    external.mkdir()
    symlink = install / "data"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(symlink), str(external)], check=True, capture_output=True)
    else:
        symlink.symlink_to(external, target_is_directory=True)
    with pytest.raises(ValueError, match="联接"):
        u.build_plan(install)
    assert external.is_dir()


@pytest.mark.skipif(os.name != "nt", reason="Win32 handle and junction semantics")
def test_windows_worker_compiles_protects_foreign_and_is_idempotent(tmp_path):
    helper = Path(__file__).resolve().parents[1] / "scripts/uninstall_entries.cs"
    fixture = tmp_path / "owned"
    fixture.mkdir()
    put(fixture / "owned.dat")
    put(fixture / "user.txt")
    other = put(tmp_path / "outside/keep.txt")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(fixture / "alias"), str(other.parent)],
                   check=True, capture_output=True)
    code = """
$ErrorActionPreference = 'Stop'
Add-Type -Path $env:CLASSCUE_HELPER
$root=$env:CLASSCUE_FIXTURE
$p=[ClassCueEntries]::PathIn($root,'owned.dat')
$id=[ClassCueEntries]::FileId($p)
[ClassCueEntries]::Verified($p,(Get-FileHash -LiteralPath $p).Hash,$id,$true)
[ClassCueEntries]::Verified($p,'',$id,$true)
$refused=$false
try { [ClassCueEntries]::Visit([ClassCueEntries]::PathIn($root,'alias/keep.txt'),'',$false,$false,$true) }
catch { $refused=$true }
if (!$refused) { throw 'Followed a junction' }
[ClassCueEntries]::Visit($root,'',$false,$true,$true)
"""
    env = {**os.environ, "CLASSCUE_HELPER": str(helper), "CLASSCUE_FIXTURE": str(fixture)}
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", code],
                            env=env, timeout=45, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert not (fixture/"owned.dat").exists()
    assert (fixture/"user.txt").read_bytes() == b"test" and other.read_bytes() == b"test"
