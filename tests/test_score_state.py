"""Fix 14 (state): a below-threshold score moves the job to low_score."""


def test_low_score_transition_from_enriched(tmp_db, seed_job):
    from applypilot.scoring.scorer import _flush_score_batch
    conn = tmp_db()
    seed_job(conn, url_suffix="lo", state="enriched", fit_score=None)
    seed_job(conn, url_suffix="hi", state="enriched", fit_score=None)
    _flush_score_batch(conn, [
        {"url": "https://example.com/job/lo", "score": 3, "keywords": "", "reasoning": "- weak",
         "eligibility": "eligible"},
        {"url": "https://example.com/job/hi", "score": 9, "keywords": "", "reasoning": "- strong",
         "eligibility": "eligible"},
    ], "2026-12-02T00:00:00+00:00")
    states = dict(conn.execute("SELECT url, state FROM jobs").fetchall())
    assert states["https://example.com/job/lo"] == "low_score"
    assert states["https://example.com/job/hi"] == "scored"
