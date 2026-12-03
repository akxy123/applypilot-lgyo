"""Fix 9: `applypilot apply` is a dry run unless --live is passed."""

import inspect

import pytest
from typer.testing import CliRunner


@pytest.fixture
def captured(monkeypatch, tmp_db, seed_job, tmp_path):
    seed_job(tmp_db())  # one tailored job so apply has something to do
    (tmp_path / "profile.json").write_text('{"personal": {"full_name": "Jordan Sample"}}',
                                           encoding="utf-8")
    calls = {}
    from applypilot.apply import launcher
    monkeypatch.setattr(launcher, "main", lambda **kw: calls.update(kw))
    monkeypatch.setattr("applypilot.config.check_tier", lambda *a, **k: None)
    return calls


def _run(args):
    from applypilot.cli import app
    return CliRunner().invoke(app, ["apply", *args])


def test_default_is_dry_run(captured):
    result = _run(["--limit", "1"])
    assert result.exit_code == 0, result.output
    assert captured["dry_run"] is True
    assert "DRY RUN" in result.output


def test_live_submits(captured):
    result = _run(["--live", "--limit", "1"])
    assert result.exit_code == 0, result.output
    assert captured["dry_run"] is False
    assert "LIVE" in result.output


def test_live_and_dry_run_conflict(captured):
    result = _run(["--live", "--dry-run"])
    assert result.exit_code == 2
    assert captured == {}


def test_help_mentions_live():
    from applypilot.cli import app
    out = CliRunner().invoke(app, ["apply", "--help"]).output
    assert "--live" in out


def test_library_defaults_are_dry_run():
    from applypilot.apply import launcher, orchestrator, prompt
    for fn in (launcher.run_job, orchestrator.worker_loop, orchestrator.main, prompt.build_prompt):
        assert inspect.signature(fn).parameters["dry_run"].default is True, fn.__name__
