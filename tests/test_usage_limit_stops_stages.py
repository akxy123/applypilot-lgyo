"""Fix 12: a usage limit stops tailoring and cover letters; jobs stay queued."""

import pytest

from applypilot.claude_code import UsageLimitReached


@pytest.fixture
def env(tmp_db, seed_job, tmp_path, monkeypatch):
    conn = tmp_db()
    (tmp_path / "profile.json").write_text('{"personal": {"full_name": "Jordan Sample"}}',
                                           encoding="utf-8")
    (tmp_path / "resume.txt").write_text("Jordan Sample", encoding="utf-8")
    return conn, seed_job, tmp_path


@pytest.mark.parametrize("workers", [1, 3])
def test_tailoring_stops_and_leaves_jobs_untouched(env, monkeypatch, workers):
    from applypilot.scoring import tailor
    conn, seed_job, tmp_path = env
    monkeypatch.setattr(tailor, "RESUME_PATH", tmp_path / "resume.txt")
    for i in range(4):
        seed_job(conn, url_suffix=f"t{i}", company=f"c{i}", tailored_resume_path=None,
                 cover_letter_path=None, state="scored")

    def limited(*a, **k):
        raise UsageLimitReached("limit", None)

    monkeypatch.setattr(tailor, "_tailor_one_job", limited)
    with pytest.raises(UsageLimitReached):
        tailor.run_tailoring(min_score=0, max_age_days=0, workers=workers)
    rows = conn.execute("SELECT tailor_attempts, state FROM jobs").fetchall()
    assert all(r[0] in (0, None) and r[1] == "scored" for r in rows), rows


@pytest.mark.parametrize("workers", [1, 3])
def test_cover_letters_stop_and_leave_jobs_untouched(env, monkeypatch, workers):
    from applypilot.scoring import cover_letter as cl
    conn, seed_job, tmp_path = env
    monkeypatch.setattr(cl, "RESUME_PATH", tmp_path / "resume.txt")
    for i in range(3):
        seed_job(conn, url_suffix=f"c{i}", company=f"k{i}", cover_letter_path=None, state="tailored")

    def limited(*a, **k):
        raise UsageLimitReached("limit", None)

    monkeypatch.setattr(cl, "_cover_one_job", limited)
    with pytest.raises(UsageLimitReached):
        cl.run_cover_letters(min_score=0, max_age_days=0, workers=workers)
    rows = conn.execute("SELECT cover_attempts, state FROM jobs").fetchall()
    assert all(r[0] in (0, None) and r[1] == "tailored" for r in rows), rows
