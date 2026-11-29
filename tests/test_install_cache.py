import os
from pathlib import Path

import pytest

from classcue.storage.install_cache import finish_installation, install_cache_target, install_environment


def test_finish_installation_only_removes_its_cache_and_keeps_installed_hardlinks(tmp_path):
    root = tmp_path / ".runtime"
    legacy = root / "cache" / "legacy.whl"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"pre-upgrade download")
    preparing = install_environment(root, "semantic-search-cpu")
    other = Path(install_environment(root, "semantic-search-cuda")["UV_CACHE_DIR"]) / "partial"
    other.write_bytes(b"unfinished download")
    source = Path(preparing["UV_CACHE_DIR"]) / "installed.dll"
    source.write_bytes(b"installed file")
    installed = root / "semantic-search-cpu" / "installed.dll"
    installed.parent.mkdir()
    os.link(source, installed)
    temp_file = Path(preparing["TMP"]) / "unpacking"
    temp_file.write_bytes(b"temporary extraction")

    finish_installation(root, "semantic-search-cpu")
    finish_installation(root, "semantic-search-cpu")

    assert not source.parent.parent.exists()
    assert installed.read_bytes() == b"installed file"
    assert other.read_bytes() == b"unfinished download"
    assert legacy.read_bytes() == b"pre-upgrade download"


def test_unowned_directory_is_never_adopted_or_removed(tmp_path):
    root = tmp_path / ".runtime"
    existing = root / "install-cache" / "qwen" / "keep.txt"
    existing.parent.mkdir(parents=True)
    existing.write_text("data with no ownership record")

    assert install_cache_target(root, "qwen") is None
    with pytest.raises(ValueError, match="无法确认"):
        install_environment(root, "qwen")
    finish_installation(root, "qwen")
    assert existing.read_text() == "data with no ownership record"
