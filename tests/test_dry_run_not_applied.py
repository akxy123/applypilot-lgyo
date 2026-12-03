"""Fix 9: a dry run is never recorded as an application."""

import pytest


@pytest.fixture
def conn(tmp_db, monkeypatch):
    from applypilot import config
    monkeypatch.setattr(config, "get_company_limit", lambda key: (-1, 30), raising=False)
    return tmp_db()


def test_dry_run_result_is_not_applied(conn, seed_job):
    from applypilot.apply.launcher import acquire_job, mark_dry_run
    seed_job(conn, url_suffix="a", state="ready_to_apply")
    job = acquire_job(min_score=0, max_age_days=0, dry_run=True)
    mark_dry_run(job["url"], duration_ms=1000)
    row = conn.execute("SELECT applied_at, apply_status, state FROM jobs").fetchone()
    assert tuple(row) == (None, "dry_run", "ready_to_apply")


def test_dry_run_jobs_skipped_by_dry_runs_but_taken_by_live(conn, seed_job):
    from applypilot.apply.launcher import acquire_job, mark_dry_run
    seed_job(conn, url_suffix="a", state="ready_to_apply")
    mark_dry_run(acquire_job(min_score=0, max_age_days=0)["url"])
    assert acquire_job(min_score=0, max_age_days=0, dry_run=True) is None
    live = acquire_job(min_score=0, max_age_days=0, dry_run=False)
    assert live is not None


def test_orchestrator_marks_dry_run_not_applied():
    import inspect

    from applypilot.apply import orchestrator
    src = inspect.getsource(orchestrator._worker_loop_body)
    dry = src.index('elif result == "applied" and dry_run:')
    live = src.index('elif result == "applied":')
    assert dry < live and "mark_dry_run" in src[dry:live]
