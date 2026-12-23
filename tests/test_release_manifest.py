import ast
import base64
import json
from pathlib import Path
import shutil
import subprocess
import tomllib
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from scripts.release import build, source_files
from classcue.updates.security import managed_name


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def source_repository(tmp_path):
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    (tmp_path / "app.py").write_text("# application\n", encoding="utf-8")
    return tmp_path


def write_manifest(root, entries, *, schema=1, stage=True):
    (root / "release_manifest.toml").write_text(
        f"schema = {schema}\nfiles = " + json.dumps(entries), encoding="utf-8",
    )
    if stage:
        subprocess.run(["git", "add", "--", "release_manifest.toml", "app.py"],
                       cwd=root, check=True)


def test_source_selection_uses_manifest_not_tracked_directory_contents(source_repository):
    root = source_repository
    write_manifest(root, ["app.py"])
    for name in ("private.py", "scripts/benchmark.py", "docs/notes.md", "Agent.md"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("private", encoding="utf-8")
        subprocess.run(["git", "add", "--", name], cwd=root, check=True)
    assert source_files(root) == {"app.py"}
    assert source_files(root, include_untracked=True) == {"app.py"}


@pytest.mark.parametrize("entries", [
    [], ["app.py", "APP.py"], ["../escape.py"], ["scripts/../../secret.py"],
    [".runtime/private.py"], ["frontend/dist/index.html"], [".release-install.json"],
    ["missing.py"], [42], ["app.py", "app.py"],
])
def test_invalid_or_missing_manifest_entries_fail_closed(source_repository, entries):
    write_manifest(source_repository, entries)
    with pytest.raises(ValueError):
        source_files(source_repository)


def test_unstaged_manifest_is_rejected_by_default(source_repository):
    write_manifest(source_repository, ["app.py"], stage=False)
    with pytest.raises(ValueError, match="manifest must be staged"):
        source_files(source_repository)
    assert source_files(source_repository, include_untracked=True) == {"app.py"}


def test_unstaged_source_requires_explicit_local_acceptance(source_repository):
    root = source_repository
    write_manifest(root, ["app.py", "new_module.py"])
    (root / "new_module.py").write_text("# reviewed new module", encoding="utf-8")
    with pytest.raises(ValueError, match="new_module.py"):
        source_files(root)
    assert source_files(root, include_untracked=True) == {"app.py", "new_module.py"}
    (root / "app.py").unlink()
    with pytest.raises(ValueError, match="app.py"):
        source_files(root, include_untracked=True)


def test_unsupported_manifest_schema_is_rejected(source_repository):
    write_manifest(source_repository, ["app.py"], schema=2)
    with pytest.raises(ValueError, match="Invalid"):
        source_files(source_repository)


def test_manifest_source_link_is_rejected(source_repository):
    root = source_repository
    source = root / "scripts"
    source.mkdir()
    linked = source / "linked.py"
    linked.write_text("# staged source\n", encoding="utf-8")
    write_manifest(root, ["app.py", "scripts/linked.py"])
    subprocess.run(["git", "add", "--", "scripts/linked.py"], cwd=root, check=True)
    assert source_files(root) == {"app.py", "scripts/linked.py"}

    linked.unlink()
    try:
        linked.symlink_to(root / "app.py")
    except OSError as error:
        if getattr(error, "winerror", None) != 1314:
            raise
        # A junction exercises the same path guard without Windows symlink privileges.
        target = root / "junction-target"
        target.mkdir()
        source.rmdir()
        (target / linked.name).write_text("# junction target\n", encoding="utf-8")
        subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(source), str(target)],
                       check=True, capture_output=True)
        try:
            assert source.is_junction()
            assert linked.is_file()
            with pytest.raises(ValueError, match="目录联接"):
                source_files(root)
        finally:
            source.rmdir()
    else:
        with pytest.raises(ValueError, match="符号链接"):
            source_files(root)


def test_application_manifest_covers_runtime_sources_and_excludes_development_material():
    entries = tomllib.loads((ROOT / "release_manifest.toml").read_text(encoding="utf-8"))["files"]
    files = set(entries)
    assert len(files) == len(entries)
    assert all((ROOT / name).is_file() for name in files)
    assert not list(ROOT.glob("*.py"))
    assert {path.relative_to(ROOT).as_posix() for path in (ROOT / "classcue").rglob("*.py")} <= files
    source_only_scripts = {
        "build_desktop_icon.py", "build_uninstaller.py", "check_repository_hygiene.py",
        "prepare_settings_herons.py", "release.py", "release_gate.py", "windows_setup.py",
        "uninstall_exe.py", "uninstall_options.ps1",
        "\u542f\u52a8\u672c\u5730\u524d\u7aef.cmd",
    }
    assert {
        path.relative_to(ROOT).as_posix() for path in (ROOT / "scripts").iterdir()
        if path.is_file() and path.name not in source_only_scripts
    } <= files
    assert {path.relative_to(ROOT).as_posix() for path in (ROOT / "prompts").rglob("*")
            if path.is_file()} <= files
    assert {path.relative_to(ROOT).as_posix() for path in (ROOT / "assets").rglob("*")
            if path.is_file()} <= files
    assert {name for name in files if name.startswith("docs/")} == {
        "docs/dolphin_upstream_LICENSE.txt", "docs/dsh_bili_humanism_LICENSE.txt",
        "docs/retired-vector-search.md",
    }
    assert not any(name.startswith(("tests/", "experiments/", ".github/")) for name in files)
    assert not {f"scripts/{name}" for name in source_only_scripts} & files
    assert {"LICENSE", "scripts/desktop_launcher.vbs", "api/main.py", "scripts/start_frontend.py"} <= files

    # Follow local static imports so a new runtime dependency cannot be silently omitted.
    for name in files:
        if not name.endswith(".py"):
            continue
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            modules = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            for module in modules:
                dependency = module.replace(".", "/") + ".py"
                if (ROOT / dependency).is_file():
                    assert dependency in files, f"{name} imports unpackaged {dependency}"


def test_application_manifest_paths_are_accepted_without_requiring_staging():
    entries = tomllib.loads((ROOT / "release_manifest.toml").read_text(encoding="utf-8"))["files"]
    for name in entries:
        assert managed_name(name) == name


def test_application_manifest_is_accepted_by_update_path_validation():
    files = source_files(ROOT, include_untracked=True)
    assert "integrations/agent/server.bundle.mjs" in files
    assert not any(path.startswith(("integrations/codex-desktop/", "integrations/dsh-desktop/")) for path in files)
    for name in files:
        assert managed_name(name) == name


def test_packaged_readme_retired_search_guide_link_resolves(tmp_path, monkeypatch):
    root = tmp_path / "source"
    # Use the production source list and README, not a fixture link or manifest.
    for name in source_files(ROOT, include_untracked=True) | {"release_manifest.toml"}:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)

    # Build an isolated test ZIP using a disposable signing identity.
    key = Ed25519PrivateKey.generate()
    monkeypatch.setenv("RELEASE_SIGNING_KEY", base64.b64encode(key.private_bytes_raw()).decode("ascii"))
    config_path = root / "release_config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["public_key"] = base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii")
    config_path.write_text(json.dumps(config), encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
    subprocess.run(["git", "add", "--force", "--", "."], cwd=root, check=True)
    frontend = root / "frontend/dist"
    frontend.mkdir(parents=True)
    (frontend / "index.html").write_text("<h1>Fixture</h1>", encoding="utf-8")

    guide = "docs/retired-vector-search.md"
    exe = tmp_path / "Uninstall.exe"
    exe.write_bytes(b"MZfixture")
    from scripts.release import UNINSTALL_ARTIFACT, verify_package
    package = build(root, tmp_path / "dist", uninstaller=exe)
    assert verify_package(root, package)["files"][UNINSTALL_ARTIFACT]
    with ZipFile(package) as archive:
        assert archive.read(UNINSTALL_ARTIFACT) == b"MZfixture"
        readme = archive.read("README.md").decode("utf-8")
        assert f"]({guide})" in readme
        assert guide in archive.namelist(), f"Packaged README links to missing {guide}"
        assert archive.read(guide) == (ROOT / guide).read_bytes()
