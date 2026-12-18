"""Recognize the narrow documentation-only PR path; default to full CI."""

import os
from pathlib import Path
import re
import subprocess
import tomllib


OID = rb"[0-9a-f]{40}"
RAW_CHANGE = re.compile(rb":([0-9]{6}) ([0-9]{6}) " + OID + rb" " + OID + rb" ([AM])")
ENGINEERING_DOC = re.compile(rb"docs/engineering/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+[.]md")
DOC_MODES = {b"A": (b"000000", b"100644"), b"M": (b"100644", b"100644")}


def changed_docs(diff: bytes) -> set[str]:
    """Return a nonempty set only for regular additions/edits of allowlisted paths."""
    records = diff.split(b"\0")
    if not records or records.pop() or not records or len(records) % 2:
        return set()
    paths = set()
    for change, path in zip(records[::2], records[1::2]):
        match = RAW_CHANGE.fullmatch(change)
        if not match:
            return set()
        old_mode, new_mode, status = match.groups()
        if (old_mode, new_mode) != DOC_MODES[status]:
            return set()
        if path != b"CONTRIBUTING.md" and not ENGINEERING_DOC.fullmatch(path):
            return set()
        normalized = path.decode("ascii").casefold()  # Packaging on Windows is case-insensitive.
        if normalized in paths:
            return set()
        paths.add(normalized)
    return paths


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(
        ["git", *args], cwd=root, stderr=subprocess.DEVNULL, timeout=15
    )


def docs_only(root: Path, event: str, base_ref: str, base: str, head: str, merge: str) -> bool:
    if event != "pull_request" or base_ref != "main":
        return False
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (base, head, merge)):
        return False
    try:
        # Compare the precise tested merge against its verified base, not a moving ref.
        # With renames disabled, every rename includes a deletion and goes full.
        parents = git(root, "rev-list", "--parents", "-n", "1", "HEAD").decode("ascii").split()
        if parents != [merge, base, head]:
            return False
        paths = changed_docs(git(
            root, "diff", "--raw", "-z", "--no-renames", "--no-abbrev", "--no-ext-diff",
            "--no-textconv", base, merge, "--",
        ))
        if not paths:
            return False
        manifest = tomllib.loads(git(root, "show", f"{merge}:release_manifest.toml").decode("utf-8"))
        files = manifest.get("files")
        if (manifest.get("schema") != 1 or not isinstance(files, list) or not files
                or any(not isinstance(path, str) or not path for path in files)):
            return False
        return paths.isdisjoint(path.casefold() for path in files)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def main() -> None:
    quick = docs_only(
        Path.cwd(), os.getenv("GITHUB_EVENT_NAME", ""), os.getenv("PR_BASE_REF", ""),
        os.getenv("PR_BASE_SHA", ""), os.getenv("PR_HEAD_SHA", ""), os.getenv("GITHUB_SHA", ""),
    )
    print("Documentation-only CI (repository hygiene)" if quick else "Full CI required")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"docs_only={str(quick).lower()}", file=output)


if __name__ == "__main__":
    main()
