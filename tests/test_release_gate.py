import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from textwrap import dedent

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from classcue.updates.center import write_json
from classcue.updates.version import VERSION
from classcue.updates.security import config, digest, sign, verify
from scripts.release import build, feed
from scripts.release_gate import verify_candidate
from scripts.windows_setup import setup_name


ROOT = Path(__file__).resolve().parents[1]


def build_candidate(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    key = Ed25519PrivateKey.generate()
    private = base64.b64encode(key.private_bytes_raw()).decode()
    write_json(root / "release_config.json", {
        "repository": "owner/project",
        "public_key": base64.b64encode(key.public_key().public_bytes_raw()).decode(),
        "data_schema": 1,
    })
    write_json(root / "release/announcements.json", [])
    files = [
        "pyproject.toml", "uv.lock", "release_config.json", "scripts/desktop_launcher.vbs",
        "classcue/updates/center.py", "classcue/updates/install.py", "classcue/updates/version.py",
        "classcue/updates/security.py", "api/updates.py", "scripts/app_update_worker.py",
    ]
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text("# fixture", encoding="utf-8")
    (root / "pyproject.toml").write_text(f'[project]\nversion = "{VERSION}"\n', encoding="utf-8")
    (root / "uv.lock").write_text(
        f'[[package]]\nname="fixture"\nversion="{VERSION}"\nsource={{virtual="."}}\n',
        encoding="utf-8",
    )
    (root / "release_manifest.toml").write_text(
        "schema = 1\nfiles = " + json.dumps(files), encoding="utf-8",
    )
    (root / "frontend/dist").mkdir(parents=True)
    (root / "frontend/dist/index.html").write_text("<h1>Fixture</h1>", encoding="utf-8")
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()
    git("init")
    git("add", "--", *files, "release_manifest.toml")
    git("-c", "user.name=Release Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-m", "Fixture")
    tag = "v" + VERSION
    git("tag", tag)
    directory = tmp_path / "dist"
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("RELEASE_SIGNING_KEY", private)
        uninstaller = tmp_path / "Uninstall.exe"
        uninstaller.write_bytes(b"MZfixture")
        package = build(root, directory, tag=tag, uninstaller=uninstaller)
    installer = directory / setup_name(VERSION)
    installer.write_bytes(b"reviewed installer")
    commit = git("rev-parse", "HEAD")
    release = {"tagName": tag, "targetCommitish": commit, "isDraft": True,
               "isPrerelease": False, "assets": [
                   {"name": package.name}, {"name": installer.name}, {"name": "app-release.json"},
               ]}
    options = dict(tag=tag, commit=commit, checksum=digest(package), setup_checksum=digest(installer), release=release)
    return root, directory, options, private


@pytest.fixture(scope="module")
def shared_candidate(tmp_path_factory):
    return build_candidate(tmp_path_factory.mktemp("reviewed_release"))


@pytest.fixture
def candidate(shared_candidate):
    # Metadata checks change only their own options. File changes use a separate fixture.
    root, directory, options, private = shared_candidate
    return root, directory, deepcopy(options), private


@pytest.fixture
def mutable_candidate(tmp_path):
    return build_candidate(tmp_path)


def test_reviewed_draft_and_idempotent_public_retry_pass(candidate):
    root, directory, options, _ = candidate
    assert verify_candidate(root, directory, **options)["commit"] == options["commit"]
    options["release"]["isDraft"] = False
    assert verify_candidate(root, directory, **options)["sha256"] == options["checksum"]


def test_portable_name_on_disk_in_draft_and_in_signed_feed(candidate, tmp_path, monkeypatch):
    root, directory, options, private = candidate
    name = f"ClassCue-AI-{VERSION}-Windows-x64-Portable.zip"
    assert [path.name for path in directory.glob("*.zip")] == [name]
    assert {asset["name"] for asset in options["release"]["assets"]} == {
        name, f"ClassCue-AI-{VERSION}-Windows-x64-Setup.exe", "app-release.json",
    }

    descriptor = directory / "app-release.json"
    cfg = config(root)
    release = verify(json.loads(descriptor.read_text(encoding="utf-8")), cfg["public_key"])["release"]
    assert release["asset"] == name
    assert release["url"] == f"https://github.com/owner/project/releases/download/v{VERSION}/{name}"
    assert (release["size"], release["sha256"]) == ((directory / name).stat().st_size, options["checksum"])

    monkeypatch.setenv("RELEASE_SIGNING_KEY", private)
    result = tmp_path / "feed.json"
    feed(root, result, descriptor)
    assert verify(json.loads(result.read_text(encoding="utf-8")), cfg["public_key"])["release"] == release


def test_setup_must_match_the_reviewed_bytes(mutable_candidate):
    root, directory, options, _ = mutable_candidate
    (directory / setup_name(VERSION)).write_bytes(b"different installer")
    with pytest.raises(ValueError, match="Setup.exe does not match"):
        verify_candidate(root, directory, **options)


@pytest.mark.parametrize("field,value", [
    ("tag", "../main"), ("tag", "v01.2.3"), ("commit", "a" * 40),
    ("checksum", "b" * 64), ("checksum", "short"),
    ("latest", "v99.0.0"),
])
def test_wrong_identity_or_unreviewed_assets_are_rejected(candidate, field, value):
    root, directory, options, _ = candidate
    options[field] = value
    with pytest.raises(ValueError):
        verify_candidate(root, directory, **options)


@pytest.mark.parametrize("field,value", [
    ("targetCommitish", "main"), ("tagName", "v99.0.0"), ("isPrerelease", True),
    ("assets", [{"name": "unexpected.zip"}]),
])
def test_wrong_draft_metadata_is_rejected(candidate, field, value):
    root, directory, options, _ = candidate
    options["release"][field] = value
    with pytest.raises(ValueError):
        verify_candidate(root, directory, **options)


def test_even_validly_signed_descriptor_cannot_change_download_identity(mutable_candidate):
    root, directory, options, private = mutable_candidate
    path = directory / "app-release.json"
    value = json.loads(path.read_text(encoding="utf-8"))["payload"]
    value["release"]["url"] = "https://untrusted.example/package.zip"
    write_json(path, sign(value, private))
    with pytest.raises(ValueError, match="download URL"):
        verify_candidate(root, directory, **options)


def test_packaged_source_must_match_the_reviewed_checkout(mutable_candidate):
    root, directory, options, _ = mutable_candidate
    (root / "classcue/updates/center.py").write_text("# different source", encoding="utf-8")
    with pytest.raises(ValueError, match="source differs"):
        verify_candidate(root, directory, **options)


def test_tag_build_cannot_publish_or_refresh_feed():
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "Create Reviewed Draft" in workflow
    assert "--target \"$Commit\" --draft" in workflow
    assert "Verify Reviewed Assets And Finalize" in workflow
    assert "inputs.action == 'finalize'" in workflow
    assert 'if: "!(github.event_name == \'push\' && startsWith' in workflow
    assert "--sha256" in workflow and "--commit" in workflow

def test_preview_upload_uses_generated_notes_and_asset():
    workflow = (ROOT / ".github/workflows/test-release.yml").read_text(encoding="utf-8")
    upload = workflow.split("      - name: Upload test draft without changing the update feed\n", 1)[1]
    assert '--notes-file "$env:PREVIEW_NOTES" "$env:PREVIEW_ZIP"' in upload
    assert "--draft --prerelease --latest=false" in upload
    assert "release/test-notes.md" not in workflow


@pytest.mark.parametrize("legacy", [True, False], ids=["old-checkout", "new-checkout"])
def test_preview_notes_use_verified_zip_even_with_stale_checkout_notes(candidate, tmp_path, legacy):
    pwsh = shutil.which("pwsh")
    if not pwsh:
        pytest.skip("PowerShell 7 is needed to run the GitHub Actions step")
    root, directory, _, _ = candidate
    name = (f"ClassroomVideoStudy-{VERSION}-windows-x64.zip" if legacy
            else f"ClassCue-AI-{VERSION}-Windows-x64-Portable.zip")
    # The signed bytes are identical in both cases; only the builder's outer name differs.
    package = tmp_path / ".runtime/dist" / name
    package.parent.mkdir(parents=True)
    shutil.copyfile(next(directory.glob("*.zip")), package)

    for path in ("scripts/release.py", "release/test-notes.md"):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, target)
    shutil.copyfile(root / "release_config.json", tmp_path / "release_config.json")

    # Execute the actual workflow step, including signature verification, but never the upload.
    workflow = (ROOT / ".github/workflows/test-release.yml").read_text(encoding="utf-8")
    step = workflow.split("      - name: Prepare verified test draft assets and notes\n", 1)[1]
    step = step.split("\n      - name: ", 1)[0].split("        run: |\n", 1)[1]
    script = tmp_path / "preview.ps1"
    script.write_text(dedent(step), encoding="utf-8")
    env_file = tmp_path / "github-env"
    env = {**os.environ, "TEST_VERSION": VERSION, "GITHUB_ENV": str(env_file),
           "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1",
           "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")}
    result = subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-File", str(script)],
        cwd=tmp_path, env=env, text=True, encoding="utf-8", errors="replace", capture_output=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Verified " + VERSION in result.stdout

    values = dict(line.split("=", 1) for line in env_file.read_text(encoding="utf-8").splitlines())
    assert Path(values["PREVIEW_ZIP"]) == package
    notes = (tmp_path / values["PREVIEW_NOTES"]).read_text(encoding="utf-8")
    assert notes.startswith(f"# ClassCue AI {VERSION} 测试版")
    assert f"`{name}`" in notes
    assert "ClassroomVideoStudy-0.2.3-windows-x64.zip" not in notes
    assert "此包使用独立的测试签名，不使用正式发布密钥。" in notes
    assert "不会推送至应用自动更新渠道" in notes
