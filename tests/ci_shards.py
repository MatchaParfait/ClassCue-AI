"""Balance pytest files across Windows runners and verify their coverage.

按文件分组，校验每个已收集用例恰好分配一次。
"""

from collections import Counter, defaultdict
import json
from pathlib import Path
import sys


# Rounded per-file timings from a full Windows run. Other files use case counts,
# so new files are included automatically without requiring a timing update.
FILE_SECONDS = {
    "tests/test_webui_lifecycle.py": 115,
    "tests/test_web_batch.py": 93,
    "tests/test_course_batch.py": 36,
    "tests/test_video_library.py": 33,
    "tests/test_asr_lifecycle.py": 23,
    "tests/test_storage_migration.py": 22,
    "tests/test_study_share.py": 18,
    "tests/test_secondary_view.py": 15,
    "tests/test_library_undo.py": 14,
    "tests/test_library_recovery.py": 14,
    "tests/test_desktop_runtime.py": 14,
    "tests/test_slide_extractor.py": 13,
    "tests/test_llm_experiments.py": 13,
    "tests/test_api.py": 13,
    "tests/test_subtitle_search.py": 12,
    "tests/test_desktop_host.py": 12,
    "tests/test_release_gate.py": 12,
}


def pytest_addoption(parser):
    group = parser.getgroup("CI shards")
    group.addoption("--ci-shards", type=int)
    group.addoption("--ci-shard", type=int)
    group.addoption("--ci-shard-report", type=Path)


def pytest_collection_modifyitems(session, config, items):
    import pytest

    count = config.getoption("--ci-shards")
    index = config.getoption("--ci-shard")
    report = config.getoption("--ci-shard-report")
    if count is None or index is None or not 1 <= index <= count or report is None:
        raise pytest.UsageError("Set --ci-shards, --ci-shard (1-based), and --ci-shard-report.")

    files = defaultdict(list)
    for item in items:
        files[item.path.relative_to(session.config.rootpath).as_posix()].append(item)
    if count > len(files):
        raise pytest.UsageError(f"Cannot split {len(files)} test files into {count} shards.")

    weights = {file: FILE_SECONDS.get(file, len(cases) * 0.22) for file, cases in files.items()}
    loads = [0.0] * count
    selected_files = set()
    for file in sorted(files, key=lambda name: (-weights[name], name)):
        target = min(range(count), key=loads.__getitem__)
        loads[target] += weights[file]
        if target == index - 1:
            selected_files.add(file)

    # Keep pytest's original order within each group, including parametrized cases.
    selected = [item for item in items if item.path.relative_to(config.rootpath).as_posix() in selected_files]
    selected_set = set(selected)
    deselected = [item for item in items if item not in selected_set]
    report.write_text(json.dumps({
        "count": count,
        "index": index,
        "collected": sorted(item.nodeid for item in items),
        "selected": sorted(item.nodeid for item in selected),
    }), encoding="utf-8")
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected


def verify(directory, expected_counts):
    reports = defaultdict(dict)
    for path in sorted(directory.rglob("shard-report.json")):
        report = json.loads(path.read_text(encoding="utf-8"))
        count, index = report["count"], report["index"]
        if index in reports[count]:
            raise ValueError(f"Duplicate report for shard {index}/{count}")
        reports[count][index] = report
    if set(reports) != set(expected_counts):
        raise ValueError(f"Expected shard counts {expected_counts}, got {sorted(reports)}")

    reference = None
    for count, group in sorted(reports.items()):
        if set(group) != set(range(1, count + 1)):
            raise ValueError(f"Missing or unexpected shard indices for {count} groups")
        assigned = Counter()
        for index, report in sorted(group.items()):
            collected = report["collected"]
            if not collected or len(set(collected)) != len(collected):
                raise ValueError(f"Invalid collection for shard {index}/{count}")
            if reference is None:
                reference = collected
            if collected != reference:
                raise ValueError(f"Collection differs in shard {index}/{count}")
            if not report["selected"]:
                raise ValueError(f"Empty shard {index}/{count}")
            assigned.update(report["selected"])
        if assigned != Counter(reference):
            raise ValueError(f"Missing or repeated test assignments in {count} groups")
        print(f"{count} groups cover all {len(reference)} collected tests exactly once.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), [int(count) for count in sys.argv[2:]])
