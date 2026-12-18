"""Exercise the CI decision through the workflow's CLI and real Git trees."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.ci_changes import changed_docs


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci_changes.py"
GUIDE = "docs/engineering/guide.md"
NESTED = "docs/engineering/review/notes.md"
MANIFEST = 'schema = 1\nfiles = ["README.md", "docs/engineering/packaged.md"]\n'


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def put(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "--quiet", "--initial-branch=main")
    git(root, "config", "user.name", "CI fixture")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    for name in ("README.md", "CONTRIBUTING.md", GUIDE, "docs/engineering/packaged.md",
                 "release/notes.md", "app.py"):
        put(root, name, "baseline content")
    put(root, "release_manifest.toml", MANIFEST)
    git(root, "add", "--", ".")
    git(root, "commit", "--quiet", "-m", "base")
    git(root, "switch", "--quiet", "-c", "pr")
    return root


def merge_env(root):
    git(root, "add", "-A", "--", ".")
    git(root, "commit", "--quiet", "--allow-empty", "-m", "change")
    head = git(root, "rev-parse", "HEAD")
    git(root, "switch", "--quiet", "main")
    # Match the two-parent checkout used by GitHub Actions.
    git(root, "merge", "--quiet", "--no-ff", "-m", "test merge", "pr")
    return {
        "GITHUB_EVENT_NAME": "pull_request",
        "PR_BASE_REF": "main",
        "PR_BASE_SHA": git(root, "rev-parse", "HEAD^1"),
        "PR_HEAD_SHA": head,
        "GITHUB_SHA": git(root, "rev-parse", "HEAD"),
    }


def run_classifier(root, env):
    output = root.parent / "output.txt"  # Keep it outside the fixture's Git tree.
    subprocess.run([sys.executable, str(SCRIPT)], cwd=root, check=True,
                   env={**os.environ, **env, "GITHUB_OUTPUT": str(output)})
    return output.read_text(encoding="utf-8").strip()


@pytest.mark.parametrize("paths", [("CONTRIBUTING.md",), (GUIDE, NESTED)])
def test_regular_development_docs_choose_the_fast_path(repo, paths):
    for path in paths:
        put(repo, path, "documentation edit")
    assert run_classifier(repo, merge_env(repo)) == "docs_only=true"


@pytest.mark.parametrize("path", [
    "README.md",
    "release/notes.md",
    "release_manifest.toml",
    "docs/retired-vector-search.md",
    "docs/engineering/packaged.md",
    "docs/engineering/script.cjs",
    "docs/engineering/with space.md",
    "app.py",
    ".github/workflows/tests.yml",
])
def test_mixed_or_release_input_requires_full_ci(repo, path):
    put(repo, GUIDE, "documentation edit")
    put(repo, path, "also a full-CI input")
    assert run_classifier(repo, merge_env(repo)) == "docs_only=false"


@pytest.mark.parametrize("rename", [False, True])
def test_even_docs_deletions_and_renames_require_full_ci(repo, rename):
    path = repo / GUIDE
    if rename:
        path.rename(path.with_name("renamed.md"))
    else:
        path.unlink()
    assert run_classifier(repo, merge_env(repo)) == "docs_only=false"


@pytest.mark.parametrize("override", [
    {"GITHUB_EVENT_NAME": "push"},
    {"PR_BASE_REF": "product"},
    {"PR_BASE_SHA": "3" * 40},
    {"PR_HEAD_SHA": "4" * 40},
    {"GITHUB_SHA": "5" * 40},
    {"GITHUB_SHA": ""},
])
def test_unverified_pr_or_other_event_requires_full_ci(repo, override):
    put(repo, GUIDE, "documentation edit")
    assert run_classifier(repo, {**merge_env(repo), **override}) == "docs_only=false"


def test_empty_diff_requires_full_ci(repo):
    assert run_classifier(repo, merge_env(repo)) == "docs_only=false"


def test_shallow_checkout_with_both_parents_can_still_classify(repo, tmp_path):
    put(repo, GUIDE, "documentation edit")
    env = merge_env(repo)
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "--quiet", "--depth", "2", repo.resolve().as_uri(), str(shallow))
    assert run_classifier(shallow, env) == "docs_only=true"


def test_one_parent_checkout_requires_full_ci(repo):
    put(repo, GUIDE, "documentation edit")
    env = merge_env(repo)
    git(repo, "checkout", "--quiet", "--detach", env["PR_HEAD_SHA"])
    assert run_classifier(repo, env) == "docs_only=false"


def test_missing_git_repository_requires_full_ci(tmp_path):
    assert run_classifier(tmp_path, {
        "GITHUB_EVENT_NAME": "pull_request", "PR_BASE_REF": "main", "PR_BASE_SHA": "1" * 40,
        "PR_HEAD_SHA": "2" * 40, "GITHUB_SHA": "3" * 40,
    }) == "docs_only=false"


@pytest.mark.parametrize("mode,status,end", [
    (b"120000", b"M", b"\0"),  # Symlink, even if its name ends in .md.
    (b"100755", b"M", b"\0"),  # Executable change.
    (b"100644", b"X", b"\0"),  # Unknown raw diff status.
    (b"100644", b"M", b""),     # Truncated record.
])
def test_unexpected_raw_git_records_require_full_ci(mode, status, end):
    record = b":100644 " + mode + b" " + b"1" * 40 + b" " + b"2" * 40 + b" " + status
    assert not changed_docs(record + b"\0" + GUIDE.encode() + end)
