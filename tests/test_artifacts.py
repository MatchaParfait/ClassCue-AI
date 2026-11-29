"""Exercise real process boundaries, independent runs and pytest's destructive basetemp."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest

from tests import artifacts

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def environment(tmp_path):
    values = {key: value for key, value in os.environ.items()
              if key not in {"CLASSCUE_TEST_RUN_DIR", "CLASSCUE_TEST_FRONTEND_DIST", "CLASSCUE_TEST_SOURCE_ROOT"}}
    values["CLASSCUE_TEST_RUNS_ROOT"] = str(tmp_path / "runs with spaces")
    values["PYTHONPATH"] = str(ROOT)
    return values


def records(directory):
    return [json.loads(path.read_text(encoding="utf-8")) for path in directory.glob("results/*.json")]


def test_python_run_keeps_tempfiles_outside_source_and_never_reuses_a_directory(tmp_path, monkeypatch):
    for key in ("TEMP", "TMP", "TMPDIR"):
        monkeypatch.setenv(key, os.environ[key])
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setenv("CLASSCUE_TEST_SOURCE_ROOT", str(ROOT))
    for key in ("CLASSCUE_TEST_RUN_DIR", "CLASSCUE_TEST_FRONTEND_DIST"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CLASSCUE_TEST_RUNS_ROOT", str(tmp_path / "output"))
    first = artifacts.TestRun("../same label")
    first.finish()
    monkeypatch.delenv("CLASSCUE_TEST_RUN_DIR")
    second = artifacts.TestRun("../same label")
    second.finish()
    assert first.root != second.root
    assert first.root.parent == second.root.parent
    assert os.environ["TEMP"] == str(second.root / "temp")
    assert not first.root.is_relative_to(ROOT)
    one = first.directory("backend", "pytest")
    two = first.directory("backend", "pytest")
    assert one != two
    assert first.contains(one) == one
    with pytest.raises(ValueError, match="child"):
        first.contains(first.root)
    with pytest.raises(ValueError, match="child"):
        first.contains(tmp_path)


def test_python_rejects_in_checkout_and_unmarked_run_directories(tmp_path, monkeypatch):
    monkeypatch.delenv("CLASSCUE_TEST_RUN_DIR", raising=False)
    monkeypatch.setenv("CLASSCUE_TEST_RUNS_ROOT", str(ROOT / ".runtime" / "bad-root"))
    with pytest.raises(ValueError, match="outside"):
        artifacts.TestRun("bad")
    monkeypatch.setenv("CLASSCUE_TEST_RUN_DIR", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        artifacts.TestRun("unmarked")


@pytest.mark.skipif(NODE is None, reason="Node not installed")
def test_python_context_is_inherited_by_node_and_its_tempfiles(tmp_path):
    code = (
        "from tests.artifacts import run; import subprocess,sys; "
        "context=run('python-parent'); "
        "subprocess.run(sys.argv[1:],check=True); context.finish()"
    )
    node_code = (
        "const a=require('./tests/artifacts.cjs');const fs=require('node:fs');"
        "const os=require('node:os');const path=require('node:path');const r=a.run('node-child');"
        "fs.writeFileSync(path.join(r.root,'child.json'),JSON.stringify({root:r.root,temp:os.tmpdir()}))"
    )
    subprocess.run([sys.executable, "-c", code, NODE, "-e", node_code],
                   cwd=ROOT, env=environment(tmp_path), check=True, capture_output=True)
    directory = next((tmp_path / "runs with spaces").glob("*/*"))
    child = json.loads((directory / "child.json").read_text())
    assert Path(child["root"]) == directory
    assert Path(child["temp"]) == directory / "temp"
    assert len(records(directory)) == 2
    assert all(record["status"] == "passed" for record in records(directory))


@pytest.mark.skipif(NODE is None, reason="Node not installed")
def test_parallel_launchers_isolate_runs_and_report_child_failures(tmp_path):
    command = [NODE, "tests/run_validation.cjs", "--label", "parallel", "--", NODE, "-e",
               "console.log(require('node:os').tmpdir());process.exitCode=7"]
    processes = [subprocess.Popen(command, cwd=ROOT, env=environment(tmp_path),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
    for process in processes:
        stdout, stderr = process.communicate(timeout=30)
        assert process.returncode == 7, stderr
        assert b"temp" in stdout
    directories = list((tmp_path / "runs with spaces").glob("*/*"))
    assert len(directories) == 2
    for directory in directories:
        assert records(directory)[0]["status"] == "failed"
        assert records(directory)[0]["exit_code"] == 7
        assert list(directory.glob("commands/*/command.log"))


@pytest.mark.skipif(NODE is None, reason="Node not installed")
def test_node_context_is_inherited_by_python(tmp_path):
    code = "from tests.artifacts import run; import tempfile; r=run('child'); print(tempfile.gettempdir()); r.finish()"
    result = subprocess.run([NODE, "tests/run_validation.cjs", "--", sys.executable, "-c", code],
                            cwd=ROOT, env=environment(tmp_path), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    directory = next((tmp_path / "runs with spaces").glob("*/*"))
    assert str(directory / "temp") in result.stdout
    assert all(record["status"] == "passed" for record in records(directory))


@pytest.mark.skipif(NODE is None, reason="Node not installed")
def test_full_validation_runs_one_pipeline_and_keeps_an_earlier_failure(tmp_path):
    checkout = tmp_path / "source"
    backend = checkout / "tests"
    backend.mkdir(parents=True)
    for name in ("run_validation.cjs", "artifacts.cjs"):
        shutil.copy2(ROOT / "tests" / name, backend / name)
    (backend / "test_sample.py").write_text(
        "import os\n"
        "from pathlib import Path\n"
        "def test_sample():\n"
        "    (Path(os.environ['CLASSCUE_TEST_RUN_DIR']) / 'order').write_text('backend\\n')\n"
        "    assert False, 'synthetic backend failure'\n",
        encoding="utf-8",
    )
    frontend = checkout / "frontend"
    commands = {
        "vitest/vitest.mjs": """
            import fs from 'node:fs';
            if (!process.argv.includes('--maxWorkers=1')) process.exit(3);
            fs.appendFileSync(process.env.CLASSCUE_TEST_RUN_DIR + '/order', 'frontend\\n');
        """,
        "typescript/bin/tsc": """
            require('node:fs').appendFileSync(process.env.CLASSCUE_TEST_RUN_DIR + '/order', 'types\\n');
        """,
        "vite/bin/vite.js": """
            require('node:fs').appendFileSync(process.env.CLASSCUE_TEST_RUN_DIR + '/order', 'build\\n');
        """,
    }
    for name, script in commands.items():
        entry = frontend / "node_modules" / name
        entry.parent.mkdir(parents=True)
        entry.write_text(script, encoding="utf-8")
    env = {**environment(tmp_path), "CLASSROOM_TEST_PYTHON": sys.executable}
    env.pop("PYTHONPATH")
    result = subprocess.run([NODE, "tests/run_validation.cjs", "--full"], cwd=checkout,
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1, result.stderr
    directory, = (tmp_path / "runs with spaces").glob("*/*")
    assert (directory / "order").read_text().splitlines() == ["backend", "frontend", "types", "types", "build"]
    assert records(directory)[0]["status"] == "failed"


def test_pytest_uses_fresh_basetemp_and_keeps_a_callers_existing_directory(tmp_path):
    victim = tmp_path / "must-survive"
    victim.mkdir()
    (victim / "sentinel").write_text("keep")
    sample = tmp_path / "test_sample.py"
    sample.write_text(
        "def test_example(tmp_path,pytestconfig):\n"
        "    from pathlib import Path\n"
        "    import os\n"
        "    assert tmp_path.is_relative_to(Path(os.environ['CLASSCUE_TEST_RUN_DIR']))\n"
        "    assert pytestconfig.cache._cachedir.is_relative_to(Path(os.environ['CLASSCUE_TEST_RUN_DIR']))\n"
        "    assert False, 'synthetic failure'\n",
        encoding="utf-8",
    )
    result = subprocess.run([sys.executable, "-m", "pytest", "-p", "tests.conftest", str(sample),
                             "--basetemp", str(victim), "-q"], cwd=ROOT,
                            env=environment(tmp_path), capture_output=True, text=True, timeout=60)
    assert result.returncode == 1, result.stdout + result.stderr
    assert (victim / "sentinel").read_text() == "keep"
    directory = next((tmp_path / "runs with spaces").glob("*/*"))
    assert list(directory.glob("backend/*/junit.xml"))
    assert records(directory)[0]["counts"]["failed"] == 1
    assert not (tmp_path / ".pytest_cache").exists()


@pytest.mark.skipif(NODE is None, reason="Node not installed")
def test_launcher_cancellation_stops_its_child_and_records_cancelled(tmp_path):
    runner = str(ROOT / "tests/run_validation.cjs")
    script = (
        f"process.argv=[process.execPath,{json.dumps(runner)},'--',process.execPath,'-e','setInterval(()=>{{}},1000)'];"
        f"require({json.dumps(runner)});setTimeout(()=>process.emit('SIGINT'),700)"
    )
    result = subprocess.run([NODE, "-e", script], cwd=ROOT, env=environment(tmp_path),
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 130, result.stderr
    directory = next((tmp_path / "runs with spaces").glob("*/*"))
    assert records(directory)[0]["status"] == "cancelled"


@pytest.mark.skipif(NODE is None, reason="Node not installed")
def test_built_acceptance_rejects_stale_shared_dist(tmp_path):
    result = subprocess.run([NODE, "-e", "require('./tests/artifacts.cjs').frontendDist()"],
                            cwd=ROOT, env=environment(tmp_path), capture_output=True, text=True)
    assert result.returncode != 0
    assert "--build" in result.stderr


@pytest.mark.skipif(NODE is None, reason="Node not installed")
def test_frontend_copy_uses_the_original_run_helper_without_copying_tests(tmp_path):
    copy = tmp_path / "copied application" / "frontend"
    copy.mkdir(parents=True)
    shutil.copy2(ROOT / "frontend/test-artifacts.mjs", copy / "test-artifacts.mjs")
    code = (
        f"import {{validationArtifacts}} from {json.dumps((copy / 'test-artifacts.mjs').as_uri())};"
        "console.log(validationArtifacts('development'))"
    )
    result = subprocess.run([NODE, "tests/run_validation.cjs", "--", NODE, "--input-type=module", "-e", code],
                            cwd=ROOT, env=environment(tmp_path), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    directory = next((tmp_path / "runs with spaces").glob("*/*"))
    assert str(directory / "frontend") in result.stdout
    assert not (copy.parent / "tests").exists()
