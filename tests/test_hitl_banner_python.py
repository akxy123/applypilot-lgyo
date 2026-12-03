"""The pause banner and its Done button need nothing beyond ApplyPilot's own install."""

import inspect
import sys

from applypilot.apply import human_review


def test_no_node_packages_are_required():
    src = inspect.getsource(human_review)
    assert "require('@playwright/test')" not in src
    for script in (human_review._INJECT_SCRIPT, human_review._WATCH_SCRIPT):
        compile(script, "<banner>", "exec")


def test_both_helpers_run_with_this_python(monkeypatch):
    calls = []

    class Done:
        returncode = 0
        pid = 1

    monkeypatch.setattr(human_review.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Done())
    monkeypatch.setattr(human_review.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd) or Done())
    assert human_review._inject_banner(9300, {"url": "https://example.com/j", "title": "Designer"})
    assert human_review._start_done_watcher(9300, 7380, "abc")
    assert [cmd[0] for cmd in calls] == [sys.executable, sys.executable]
