"""Fix 14: apply picks jobs by canonical state and requires a cover letter;
every "ready" count in status uses the same definition."""

import pytest


@pytest.fixture
def conn(tmp_db, monkeypatch):
    from applypilot import config
    monkeypatch.setattr(config, "get_company_limit", lambda key: (-1, 30), raising=False)
    return tmp_db()


def _seed_all(conn, seed_job):
    rows = {
        "ready": {"state": "ready_to_apply"},
        "retry": {"state": "apply_failed", "apply_status": "failed", "apply_attempts": 1},
        "spent": {"state": "apply_failed", "apply_status": "failed", "apply_attempts": 99},
        "no_cover": {"state": "ready_to_apply", "cover_letter_path": None},
        "tailored_only": {"state": "tailored"},           # paths set but state lags
        "null_state": {"state": None},                    # legacy row, no state
        "manual": {"state": "manual_only"},
    }
    for i, (name, kw) in enumerate(rows.items()):
        seed_job(conn, url_suffix=name, company=f"co{i}",
                 application_url=f"https://careers.co{i}.example.com/apply", **kw)
    return rows


def test_acquire_only_takes_correct_states(conn, seed_job):
    from applypilot.apply.launcher import acquire_job
    _seed_all(conn, seed_job)
    picked = []
    while (job := acquire_job(min_score=0, max_age_days=0)) is not None:
        picked.append(job["url"].rsplit("/", 1)[1])
    assert sorted(picked) == ["ready", "retry"]


def test_target_url_requires_correct_state(conn, seed_job):
    from applypilot.apply.launcher import acquire_job
    _seed_all(conn, seed_job)
    for name in ("no_cover", "tailored_only", "null_state", "manual"):
        assert acquire_job(target_url=f"https://example.com/job/{name}", min_score=0,
                           max_age_days=0) is None, name
    assert acquire_job(target_url="https://example.com/job/ready", min_score=0,
                       max_age_days=0) is not None


def test_status_counts_agree_with_apply(conn, seed_job):
    from applypilot.database import get_jobs_by_stage, get_stats
    _seed_all(conn, seed_job)
    stats = get_stats(conn)
    funnel_ready = sum(r["cover_ready"] for r in stats["score_funnel"])
    pending = len(get_jobs_by_stage(conn, "pending_apply", min_score=0, max_age_days=0))
    assert stats["ready_to_apply"] == funnel_ready == pending == 2
