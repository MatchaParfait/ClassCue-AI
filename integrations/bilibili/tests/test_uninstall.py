"""Exercise the Windows uninstall command using isolated fake installations.
用隔离的合成安装目录验证 Windows 卸载命令。
"""

import os
from pathlib import Path
import subprocess

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows plugin installer")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "uninstall.ps1"
SETUP = SCRIPT.with_name("setup.ps1")


@pytest.fixture
def installation(tmp_path):
    folder = tmp_path / "plugin"
    (folder / "runtime").mkdir(parents=True)
    (folder / "chat-qr").mkdir()
    for location in (folder, folder / "runtime"):
        (location / ".classcue-bilibili").write_text("ClassCue.Bilibili.MCP.v1")
    for name in ("runtime/package.py", "chat-qr/bili-fake.png", "chat-qr/other.png",
                 "bilibili_cookie.dpapi", "state.sqlite3", "state.sqlite3-wal", "keep.txt"):
        (folder / name).write_text("synthetic")
    return folder


def uninstall(folder, *args, command_root=None):
    env = {**os.environ, "BILIBILI_MCP_HOME": str(folder)}
    if command_root is not None:
        env["PATH"] = f"{command_root}{os.pathsep}{env['PATH']}"
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(SCRIPT), *args],
        env=env, capture_output=True, text=True, timeout=30,
    )


def test_uninstall_preview_default_purge_and_retry(installation):
    assert uninstall(installation, "-LocalOnly", "-WhatIf").returncode == 0
    assert (installation / "runtime" / "package.py").is_file()
    assert not (installation / ".runtime.lock").exists()

    assert uninstall(installation, "-LocalOnly").returncode == 0
    assert not (installation / "runtime").exists()
    assert not (installation / "chat-qr" / "bili-fake.png").exists()
    assert (installation / "state.sqlite3").is_file()
    assert (installation / "bilibili_cookie.dpapi").is_file()

    for _ in range(2):
        assert uninstall(installation, "-LocalOnly", "-PurgeData").returncode == 0
        for filename in ("bilibili_cookie.dpapi", "state.sqlite3", "state.sqlite3-wal"):
            assert not (installation / filename).exists()
        assert (installation / "chat-qr" / "other.png").is_file()
        assert (installation / "keep.txt").is_file()


def test_refuses_a_replaced_runtime_or_non_file_purge_target(installation):
    marker = installation / "runtime" / ".classcue-bilibili"
    marker.unlink()
    denied = uninstall(installation, "-LocalOnly")
    assert denied.returncode and "Cannot confirm ownership" in denied.stderr
    assert (installation / "runtime" / "package.py").is_file()
    marker.write_text("ClassCue.Bilibili.MCP.v1")
    bad = installation / "state.sqlite3"
    bad.unlink()
    bad.mkdir()
    (bad / "keep.txt").write_text("synthetic")
    denied = uninstall(installation, "-LocalOnly", "-PurgeData")
    assert denied.returncode and "Expected a Bilibili MCP file" in denied.stderr
    assert (bad / "keep.txt").is_file()


def test_refuses_junction_inside_runtime(installation, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("synthetic")
    junction = installation / "runtime" / "junction"
    subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                    "New-Item -ItemType Junction -Path $env:LINK_PATH -Target $env:LINK_TARGET"],
                   env={**os.environ, "LINK_PATH": str(junction), "LINK_TARGET": str(outside)},
                   check=True, capture_output=True)
    result = uninstall(installation, "-LocalOnly")
    assert result.returncode and "junction or symbolic link" in result.stderr
    assert (outside / "keep.txt").is_file()
    assert junction.exists()


def test_uninstall_waits_for_active_mcp_runtime_lease(installation):
    env = {**os.environ, "BILIBILI_MCP_HOME": str(installation), "UNINSTALL_SCRIPT": str(SCRIPT)}
    command = """
        $lock = [IO.File]::Open((Join-Path $env:BILIBILI_MCP_HOME '.runtime.lock'), 'OpenOrCreate')
        try {
            & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $env:UNINSTALL_SCRIPT -LocalOnly
            exit $LASTEXITCODE
        } finally {
            $lock.Dispose()
        }
    """
    denied = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command],
                            env=env, capture_output=True, text=True, timeout=30)
    assert denied.returncode and "runtime is busy" in denied.stderr
    assert (installation / "runtime" / "package.py").is_file()
    assert uninstall(installation, "-LocalOnly").returncode == 0


def test_keeps_local_files_when_codex_removal_fails_then_allows_retry(installation, tmp_path):
    shim = tmp_path / "codex.cmd"
    shim.write_text('@echo off\nexit /b 5\n')
    failed = uninstall(installation, command_root=tmp_path)
    assert failed.returncode and "Codex could not remove the plugin" in failed.stderr
    assert (installation / "runtime" / "package.py").is_file()
    shim.write_text('@echo off\nif "%*"=="plugin remove bilibili@classcue" exit /b 0\nexit /b 6\n')
    assert uninstall(installation, command_root=tmp_path).returncode == 0
    assert not (installation / "runtime").exists()


def test_setup_refuses_to_claim_preexisting_data(tmp_path):
    (tmp_path / "state.sqlite3").write_text("unrelated data")
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SETUP)],
        env={**os.environ, "BILIBILI_MCP_HOME": str(tmp_path)}, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode and "contains unregistered Bilibili data" in result.stderr
    assert not (tmp_path / ".classcue-bilibili").exists()
    assert (tmp_path / "state.sqlite3").read_text() == "unrelated data"
