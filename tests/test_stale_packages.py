"""Nothing scored or tailored by an older pipeline can reach apply."""

import pytest


@pytest.mark.parametrize("stale", [{"scorer_version": None}, {"package_version": None}, {"scorer_version": 11}])
def test_stale_work_is_never_picked_up(tmp_db, seed_job, monkeypatch, stale):
    from applypilot import config
    from applypilot.apply.launcher import acquire_job
    monkeypatch.setattr(config, "get_company_limit", lambda key: (-1, 30), raising=False)
    conn = tmp_db()
    seed_job(conn, url_suffix="old", state="ready_to_apply", **stale)
    assert acquire_job(min_score=0, max_age_days=0) is None
    assert acquire_job(target_url="https://example.com/job/old", min_score=0, max_age_days=0) is None


def test_scoring_and_tailoring_stamp_the_version(tmp_db, seed_job):
    from applypilot.database import SCORER_VERSION
    from applypilot.scoring.scorer import _flush_score_batch
    from applypilot.scoring.tailor import _mark_tailor_result
    conn = tmp_db()
    url = seed_job(conn, url_suffix="n", state="enriched", scorer_version=None, package_version=None,
                   tailored_resume_path=None, cover_letter_path=None)["url"]
    _flush_score_batch(conn, [{"url": url, "score": 9, "keywords": "", "reasoning": "",
                               "eligibility": "eligible"}], "2026-01-01T00:00:00+00:00")
    _mark_tailor_result(conn, url, "approved", "/tmp/new_resume.docx", attempts=1)
    row = conn.execute("SELECT scorer_version, package_version FROM jobs WHERE url = ?", (url,)).fetchone()
    assert tuple(row) == (SCORER_VERSION, SCORER_VERSION)
