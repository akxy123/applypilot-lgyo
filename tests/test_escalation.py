"""Fix 13: automatic sonnet -> opus escalation, capped per day, logged."""

import json

import pytest

from applypilot import escalation


@pytest.fixture
def conn(tmp_db, monkeypatch):
    from applypilot import config
    monkeypatch.setattr(config, "get_company_limit", lambda key: (-1, 30), raising=False)
    return tmp_db()


def _rows(conn):
    return [tuple(r) for r in conn.execute(
        "SELECT stage, from_model, to_model, outcome FROM escalations ORDER BY id").fetchall()]


def test_cap_and_manual_review(conn, seed_job, tmp_path):
    (tmp_path / "settings.yaml").write_text("llm:\n  opus_daily_cap: 2\n", encoding="utf-8")
    for i in range(3):
        seed_job(conn, url_suffix=f"j{i}")
    ids = [escalation.try_escalate(conn, f"https://example.com/job/j{i}", "tailor", "bad", "sonnet")
           for i in range(3)]
    assert ids[0] and ids[1] and ids[2] is None
    assert [r[3] for r in _rows(conn)] == ["pending", "pending", "capped"]
    assert escalation.used_today(conn) == 2
    # Never escalates from opus, never below sonnet.
    assert escalation.try_escalate(conn, "https://example.com/job/j0", "tailor", "x", "opus") is None
    assert all(r[2] == "opus" for r in _rows(conn))


def _tailor_env(conn, tmp_path, monkeypatch, outputs):
    from applypilot.scoring import tailor
    (tmp_path / "skills_allowlist.json").write_text('{"skills": ["Prospecting"]}', encoding="utf-8")
    models = []

    class Stub:
        def __init__(self, model):
            self.model = model

        def chat(self, messages, **kw):
            return outputs[len(models) - 1] if len(models) <= len(outputs) else outputs[-1]

    def fake_get_client(quality=False, stage=None, model=None):
        if stage == "tailor":
            models.append(model)
        return Stub(model)

    monkeypatch.setattr(tailor, "get_client", fake_get_client)
    monkeypatch.setattr(tailor, "judge_tailored_resume",
                        lambda *a, **k: {"passed": False, "verdict": "FAIL", "issues": "made-up tool",
                                         "raw": ""})
    return tailor, models


GOOD = json.dumps({"title": "x", "summary": "Seller.", "skills": {"Sales": "Prospecting"},
                   "experience": [{"header": "AE at Acme Analytics", "bullets": ["Closed deals."]}],
                   "projects": [], "education": "State College"})
WARN = json.loads(GOOD)
WARN["projects"] = None  # optional-field warning -> the judge runs


def test_tailor_two_sonnet_failures_then_opus_then_manual(conn, seed_job, tmp_path, monkeypatch):
    job = seed_job(conn, url_suffix="t", title="Account Executive", company="Globex",
                   tailored_resume_path=None, cover_letter_path=None, state="scored")
    tailor, models = _tailor_env(conn, tmp_path, monkeypatch, [json.dumps(WARN)])
    _text, report = tailor.tailor_resume("Jordan Sample", job,
                                         {"personal": {"full_name": "Jordan Sample"}}, conn=conn)
    assert models == ["sonnet", "sonnet", "opus"]
    assert report["status"] == "manual_review" and report["escalated"]
    assert _rows(conn) == [("tailor", "sonnet", "opus", "failed")]
    tailor._mark_tailor_result(conn, job["url"], report["status"], None, attempts=3)
    state, flag = conn.execute("SELECT state, red_flag_action FROM jobs WHERE url = ?",
                               (job["url"],)).fetchone()
    assert (state, flag) == ("manual_only", "manual")


def test_judge_fail_is_never_accepted(conn, seed_job, tmp_path, monkeypatch):
    """The final-attempt 'accept anyway' path is gone: a judge FAIL is a failure."""
    (tmp_path / "settings.yaml").write_text("llm:\n  opus_daily_cap: 0\n", encoding="utf-8")
    job = seed_job(conn, url_suffix="t", tailored_resume_path=None, cover_letter_path=None)
    tailor, models = _tailor_env(conn, tmp_path, monkeypatch, [json.dumps(WARN)])
    _text, report = tailor.tailor_resume("Jordan Sample", job, {}, conn=conn)
    assert report["status"] == "manual_review"
    assert models == ["sonnet", "sonnet"]  # cap 0: no opus attempt
    assert _rows(conn)[0][3] == "capped"


def test_presubmit_failures_regenerate_then_escalate_then_manual(conn, seed_job, tmp_path):
    from applypilot.scoring.presubmit import CheckResult, handle_failures
    job = seed_job(conn, url_suffix="p", state="ready_to_apply")
    fail = [CheckResult(url=job["url"], title="AE", reasons=["numbers: letter has figures not in resume.txt: 99"])]

    handle_failures(conn, fail)  # 1st: regenerate on sonnet
    row = conn.execute("SELECT gen_failures, gen_model, tailored_resume_path, state FROM jobs").fetchone()
    assert tuple(row) == (1, None, None, "scored")

    handle_failures(conn, fail)  # 2nd: regenerate once on opus
    row = conn.execute("SELECT gen_failures, gen_model, state FROM jobs").fetchone()
    assert tuple(row) == (2, "opus", "scored")
    assert _rows(conn) == [("package", "sonnet", "opus", "pending")]

    handle_failures(conn, fail)  # opus package failed too: manual review
    assert conn.execute("SELECT state FROM jobs").fetchone()[0] == "manual_only"
    assert _rows(conn)[0][3] == "failed"


def test_presubmit_config_failures_never_regenerate(conn, seed_job):
    from applypilot.scoring.presubmit import CheckResult, handle_failures
    job = seed_job(conn, url_suffix="c", state="ready_to_apply")
    handle_failures(conn, [CheckResult(url=job["url"], reasons=["skills: no skills allowlist configured"])])
    row = conn.execute("SELECT gen_failures, tailored_resume_path FROM jobs").fetchone()
    assert row[0] == 0 and row[1] is not None
    assert _rows(conn) == []


def test_apply_repeated_failure_escalates_once(conn, seed_job):
    url = seed_job(conn, url_suffix="a", apply_error="form_validation")["url"]
    assert escalation.handle_apply_failure(conn, url, "upload_failed", "sonnet") == "retry"
    assert escalation.handle_apply_failure(conn, url, "form_validation", "sonnet") == "escalate"
    assert conn.execute("SELECT apply_model FROM jobs").fetchone()[0] == "opus"
    assert escalation.handle_apply_failure(conn, url, "form_validation", "opus") == "manual"
    assert conn.execute("SELECT state FROM jobs").fetchone()[0] == "manual_only"
    assert _rows(conn) == [("apply", "sonnet", "opus", "failed")]


def test_escalated_job_runs_on_opus(conn, seed_job):
    from applypilot.apply.launcher import acquire_job
    seed_job(conn, url_suffix="o", state="ready_to_apply", apply_model="opus")
    job = acquire_job(min_score=0, max_age_days=0)
    assert job["apply_model"] == "opus"
    import inspect

    from applypilot.apply import orchestrator
    assert 'job_model = job.get("apply_model") or model' in inspect.getsource(orchestrator)


def test_no_escalation_outside_the_plan(conn, seed_job, tmp_path):
    (tmp_path / "settings.yaml").write_text("llm:\n  provider: api\n", encoding="utf-8")
    seed_job(conn, url_suffix="x")
    assert escalation.try_escalate(conn, "https://example.com/job/x", "tailor", "r", "sonnet") is None


def test_status_shows_escalation_summary(conn, seed_job):
    from typer.testing import CliRunner

    from applypilot.cli import app
    seed_job(conn, url_suffix="s")
    escalation.try_escalate(conn, "https://example.com/job/s", "cover", "r", "sonnet")
    out = CliRunner().invoke(app, ["status"]).output
    assert "Escalations to opus today: 1/5" in out and "cover pending: 1" in out


def test_judge_reviews_a_clean_first_attempt(conn, seed_job, tmp_path, monkeypatch):
    job = seed_job(conn, url_suffix="clean", tailored_resume_path=None, cover_letter_path=None)
    tailor, _models = _tailor_env(conn, tmp_path, monkeypatch, [GOOD])
    _text, report = tailor.tailor_resume("Jordan Sample", job, {}, conn=conn)
    assert report["judge"]["verdict"] == "FAIL" and report["status"] == "manual_review"
