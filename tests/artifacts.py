"""Disposable validation runs, shared with artifacts.cjs through environment variables."""

from __future__ import annotations

import atexit
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
MARKER = ".classcue-test-run.json"
_current = None


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _slug(value):
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", str(value)).strip("-")[:60] or "test"


def _atomic(path, text):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def _unlinked(path):
    path = Path(os.path.abspath(path))
    for parent in (path, *path.parents):
        if parent.is_symlink() or (hasattr(parent, "is_junction") and parent.is_junction()):
            raise ValueError("Test output must not pass through a link or junction")
    return path


def _outside_repository(path):
    path = _unlinked(path)
    if path.is_relative_to(ROOT):
        raise ValueError("Test run directories must be outside the source checkout")
    return path


class TestRun:
    def __init__(self, label):
        inherited = os.environ.get("CLASSCUE_TEST_RUN_DIR")
        self.owner = not inherited
        if inherited:
            self.root = _outside_repository(inherited)
            marker = json.loads((self.root / MARKER).read_text(encoding="utf-8"))
            if marker.get("schema") != 1 or os.path.normcase(marker.get("repository", "")) != os.path.normcase(str(ROOT)):
                raise ValueError("Not a test run for this source checkout")
        else:
            base = _outside_repository(os.environ.get(
                "CLASSCUE_TEST_RUNS_ROOT", ROOT.parent / ".classcue-test-runs" / ROOT.name,
            ))
            clock = datetime.now(timezone.utc)
            self.root = base / clock.strftime("%Y-%m-%d") / (
                clock.strftime("%H%M%SZ-") + _slug(label)[:10] + "-" + uuid.uuid4().hex[:10]
            )
            self.root.mkdir(parents=True)
            (self.root / MARKER).write_text(json.dumps({
                "schema": 1, "repository": str(ROOT), "started": _now(), "label": str(label),
            }, indent=2) + "\n", encoding="utf-8")
        os.environ["CLASSCUE_TEST_RUN_DIR"] = str(self.root)
        os.environ["CLASSCUE_TEST_SOURCE_ROOT"] = str(ROOT)
        temporary = self.root / "temp"
        temporary.mkdir(exist_ok=True)
        for key in ("TEMP", "TMP", "TMPDIR"):
            os.environ[key] = str(temporary)
        tempfile.tempdir = None
        results = self.root / "results"
        results.mkdir(exist_ok=True)
        self.record = results / f"{os.getpid()}-{uuid.uuid4().hex[:10]}.json"
        self.info = {"label": str(label), "pid": os.getpid(), "started": _now(), "status": "running"}
        self._write()
        atexit.register(self._incomplete)

    def _write(self):
        _atomic(self.record, json.dumps(self.info, indent=2) + "\n")
        if self.owner:
            self.summarize()

    def summarize(self):
        items = [json.loads(path.read_text(encoding="utf-8")) for path in (self.root / "results").glob("*.json")]
        rows = [
            "| " + str(item["label"]).replace("\n", " ").replace("\r", " ").replace("|", "\\|")
            + f" | {item['status']} | {item['started']} | "
            f"{item.get('finished', '-')} | {json.dumps(item.get('counts', {}))} |"
            for item in sorted(items, key=lambda value: value["started"])
        ]
        _atomic(self.root / "summary.md",
                "# 测试运行记录\n\n时间使用 UTC；每行对应一次调用，详细结果保存在 results/。\n\n"
                "| 调用 | 状态 | 开始 | 结束 | 测试计数 |\n| --- | --- | --- | --- | --- |\n"
                + "\n".join(rows) + "\n\n"
                "目录只收纳本轮产物；共享工具、依赖环境和下载缓存单独保存。\n"
                "running/incomplete 表示未确认正常结束，需先核对相关进程。\n"
                "手动删除前停止使用此目录的服务，并保留仍需排查的证据。\n")

    def directory(self, category, label):
        parent = _unlinked(self.root / _slug(category))
        parent.mkdir(exist_ok=True)
        directory = parent / f"{_slug(label)}-{uuid.uuid4().hex[:10]}"
        directory.mkdir()
        return directory

    def contains(self, path):
        candidate = _unlinked(path)
        if candidate == self.root or not candidate.is_relative_to(self.root):
            raise ValueError("Output must be a child of the current test run")
        return candidate

    def finish(self, code=0, **details):
        self.info.update(details, status="passed" if code == 0 else "cancelled" if code == 2 else "failed",
                         exit_code=int(code), finished=_now())
        self._write()

    def _incomplete(self):
        if self.info["status"] == "running":
            self.info.update(status="incomplete", finished=_now())
            self._write()


def run(label="python"):
    global _current
    if _current is None:
        _current = TestRun(label)
    return _current


def artifact_dir(category, label):
    return run(label).directory(category, label)


def frontend_dist():
    context = run()
    selected = os.environ.get("CLASSCUE_TEST_FRONTEND_DIST")
    if not selected and (context.root / "frontend-build.json").is_file():
        selected = context.root / json.loads((context.root / "frontend-build.json").read_text())["dist"]
    if not selected:
        raise ValueError("Use node tests/run_validation.cjs --build -- <command> for built-page acceptance")
    path = context.contains(selected)
    if not (path / "index.html").is_file():
        raise ValueError("The selected validation frontend has not been built")
    return path


def main_session(label, operation):
    context = run(label)
    try:
        result = operation()
    except KeyboardInterrupt:
        context.finish(2)
        raise
    except BaseException as error:
        context.finish(error.code if isinstance(error, SystemExit) and isinstance(error.code, int) else 1)
        raise
    else:
        context.finish()
        return result
