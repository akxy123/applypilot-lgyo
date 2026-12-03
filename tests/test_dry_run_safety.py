"""A dry run has no side effects: no accounts, no sign-in, no email, no failure record."""

import inspect

from test_prompt_doc_format import _build_job, _make_resume, _mock_db_calls, _setup_paths


def _prompt(tmp_path, monkeypatch, dry_run):
    from applypilot.apply.prompt import build_prompt
    _setup_paths(tmp_path, monkeypatch)
    _mock_db_calls(monkeypatch)
    resume = _make_resume(tmp_path, "docx")
    return build_prompt(_build_job(resume), resume.read_text(encoding="utf-8"), dry_run=dry_run, doc_format="docx")


def test_dry_run_prompt_never_asks_for_an_account(tmp_path, monkeypatch):
    prompt = _prompt(tmp_path, monkeypatch, dry_run=True)
    assert "Sign up IS allowed" not in prompt
    assert 'Click "Create Account"' not in prompt
    assert "DRY RUN RULES" in prompt and "FIELD |" in prompt
    assert "\n6. Upload resume." in prompt


def test_live_prompt_is_unchanged(tmp_path, monkeypatch):
    prompt = _prompt(tmp_path, monkeypatch, dry_run=False)
    assert "Sign up IS allowed" in prompt and "DRY RUN RULES" not in prompt


def test_dry_run_agent_cannot_send_email():
    from applypilot.apply import launcher
    from applypilot.apply.dry_run import BLOCKED_TOOLS
    assert "mcp__gmail__send_email" in BLOCKED_TOOLS
    assert "*(dry_run_blocked_tools if dry_run else ())" in inspect.getsource(launcher.run_job)


def test_failed_dry_run_is_not_recorded_as_a_failure():
    from applypilot.apply import orchestrator
    src = inspect.getsource(orchestrator._worker_loop_body)
    branch = src[src.index("elif dry_run:"):]
    branch = branch[:branch.index("break")]
    assert "release_lock" in branch and "mark_result" not in branch
