"""Only jobs at or above the settings threshold may be ready_to_apply."""

from applypilot import config
from applypilot.database import current_state, init_db, transition_state


def _write(value):
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    (config.APP_DIR / "settings.yaml").write_text(f"scoring:\n  min_score: {value}\n", encoding="utf-8")


def test_a_low_score_job_cannot_become_ready(tmp_path, seed_job):
    conn = init_db(tmp_path / "t.db")
    seed_job(conn, url="https://example.com/low", fit_score=5, state="cover_writing")
    transition_state(conn, "https://example.com/low", "ready_to_apply", reason="cover letter done", force=True)
    assert current_state(conn, "https://example.com/low") == "low_score"


def test_a_job_at_the_threshold_can(tmp_path, seed_job):
    conn = init_db(tmp_path / "t.db")
    seed_job(conn, url="https://example.com/ok", fit_score=7, state="cover_writing")
    transition_state(conn, "https://example.com/ok", "ready_to_apply", force=True)
    assert current_state(conn, "https://example.com/ok") == "ready_to_apply"


def test_stored_rows_follow_the_threshold_both_ways(tmp_path, seed_job):
    db = tmp_path / "t.db"
    conn = init_db(db)
    seed_job(conn, url="https://example.com/a", fit_score=5, state="ready_to_apply",
             tailored_resume_path="r.txt", cover_letter_path="c.txt")
    conn.commit()
    init_db(db)
    assert current_state(conn, "https://example.com/a") == "low_score"
    _write(5)
    init_db(db)
    assert current_state(conn, "https://example.com/a") == "ready_to_apply"
