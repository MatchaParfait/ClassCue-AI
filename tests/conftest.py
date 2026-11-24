"""Shared test defaults for the local HTTP API."""

from __future__ import annotations

import starlette.testclient
import pytest
from tests.artifacts import run


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    context = run("pytest")
    output = context.directory("backend", "p")
    # pytest deletes basetemp before use; it must never receive the whole run.
    config.option.basetemp = str(output / "t")
    config.inicfg["cache_dir"] = str(output / "cache")
    config.option.xmlpath = str(output / "junit.xml")
    config._classcue_artifacts = output


def pytest_report_header(config):
    return f"Test artifacts: {config._classcue_artifacts}"


def pytest_sessionfinish(session, exitstatus):
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    counts = {key: len(items) for key, items in reporter.stats.items()
              if key in {"passed", "failed", "skipped", "error"}} if reporter else {}
    run().finish(int(exitstatus), counts=counts)

# The production request boundary only trusts real loopback host names, so
# implicit TestClient bases must not use the fictional http://testserver.
_LOOPBACK_BASE_URL = "http://127.0.0.1:8765"
_testclient_init = starlette.testclient.TestClient.__init__


def _loopback_default_init(self, app, *args, **kwargs):
    # Only the implicit default is replaced; base_url given positionally or
    # by keyword reaches the original constructor untouched.
    if not args and kwargs.get("base_url") is None:
        kwargs["base_url"] = _LOOPBACK_BASE_URL
    _testclient_init(self, app, *args, **kwargs)


starlette.testclient.TestClient.__init__ = _loopback_default_init


@pytest.fixture(autouse=True)
def isolated_recycle_transport(monkeypatch):
    # Existing transaction/compensation tests inspect local staging directly.
    # Shell transport is exercised explicitly with disposable bundles in
    # test_windows_recycle.py, keeping ordinary unit tests out of the real bin.
    monkeypatch.setattr("classcue.library_edit.recovery.recycle_directory", lambda _directory: None)
