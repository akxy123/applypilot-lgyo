"""An unanswered pause must not hold up the rest of the queue."""

import threading

from applypilot import config
from applypilot.apply import hitl, human_review
from applypilot.database import current_state, get_connection, init_db


def test_unanswered_pause_moves_the_job_to_the_manual_list(monkeypatch, seed_job):
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    (config.APP_DIR / "settings.yaml").write_text("apply:\n  pause_minutes: 0.002\n", encoding="utf-8")
    init_db()
    conn = get_connection()
    seed_job(conn, url="https://example.com/p", state="applying", fit_score=8)
    conn.commit()
    monkeypatch.setattr(hitl, "_inject_banner_for_worker", lambda *a, **k: None)
    monkeypatch.setattr(hitl, "notify_human_needed", lambda *a, **k: None)
    monkeypatch.setattr(human_review, "_start_done_watcher", lambda *a, **k: None)
    outcome = hitl._run_hitl(
        worker_id=7, port=9300, job={"url": "https://example.com/p", "title": "Designer"}, reason="captcha",
        instructions="Solve it", navigate_url="https://example.com/p", duration_ms=1, headless=False,
        ats_slug=None, total_workers=1, model="sonnet", dry_run=False, no_hitl=False, chrome_proc=None,
        add_event=None, update_state=None, stop_event=threading.Event())
    assert outcome is None
    conn = get_connection()
    assert current_state(conn, "https://example.com/p") == "manual_only"
    row = conn.execute("SELECT apply_status, apply_error, applied_at FROM jobs WHERE url=?",
                       ("https://example.com/p",)).fetchone()
    assert row[0] == "manual" and "captcha" in row[1] and row[2] is None


def test_default_wait_is_fifteen_minutes():
    assert hitl._pause_seconds() == 900
