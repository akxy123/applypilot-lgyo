"""A job waiting for the user must not hold up the jobs behind it."""

import threading

from applypilot import config
from applypilot.apply import hitl, human_review, orchestrator
from applypilot.database import get_connection, init_db


def test_the_rest_of_the_limit_moves_to_a_new_slot(monkeypatch):
    lanes = orchestrator._Lanes(1, 2)
    monkeypatch.setattr(orchestrator, "_lanes", lanes)
    assert orchestrator._hand_over(5, 1, False, None) == 1
    assert lanes.pending.get_nowait() == (1, 3)
    assert orchestrator._hand_over(0, 4, True, None) == 2
    assert lanes.pending.get_nowait() == (2, 0)
    assert orchestrator._hand_over(5, 0, False, None) is None  # every slot taken
    lanes.release(1)
    assert orchestrator._hand_over(5, 0, False, None) == 1


def test_a_limit_is_never_exceeded(monkeypatch):
    monkeypatch.setattr(orchestrator, "_lanes", orchestrator._Lanes(1, 2))
    assert orchestrator._hand_over(1, 0, False, None) is None
    assert orchestrator._hand_over(3, 2, False, None) is None
    assert orchestrator._hand_over(5, 0, False, "https://example.com/job") is None


def test_main_starts_the_new_worker_while_the_first_still_waits(monkeypatch):
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    init_db()
    second_ran = threading.Event()
    seen = []

    def fake_worker(worker_id, limit, **_):
        seen.append((worker_id, limit))
        if worker_id == 0:
            orchestrator._hand_over(limit, 0, False, None)
            return (int(second_ran.wait(timeout=20)), 0)
        second_ran.set()
        return (1, 0)

    monkeypatch.setattr(orchestrator, "worker_loop", fake_worker)
    for name in ("kill_all_chrome", "start_health_checks", "stop_health_checks"):
        monkeypatch.setattr(orchestrator, name, lambda *a, **k: None)
    monkeypatch.setattr(orchestrator.signal, "signal", lambda *a, **k: None)
    orchestrator.main(limit=3)
    assert second_ran.is_set()
    assert seen == [(0, 3), (1, 2)]


def test_a_pause_asks_for_the_queue_to_go_on(monkeypatch, seed_job):
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    (config.APP_DIR / "settings.yaml").write_text("apply:\n  pause_minutes: 0.002\n", encoding="utf-8")
    init_db()
    conn = get_connection()
    seed_job(conn, url="https://example.com/q", state="applying", fit_score=8)
    conn.commit()
    monkeypatch.setattr(hitl, "_inject_banner_for_worker", lambda *a, **k: None)
    monkeypatch.setattr(hitl, "notify_human_needed", lambda *a, **k: None)
    monkeypatch.setattr(human_review, "_start_done_watcher", lambda *a, **k: None)
    asked = []
    hitl._run_hitl(
        worker_id=7, port=9300, job={"url": "https://example.com/q", "title": "Designer"}, reason="captcha",
        instructions="Solve it", navigate_url="https://example.com/q", duration_ms=1, dry_run=False,
        stop_event=threading.Event(), on_pause=lambda: asked.append(True))
    assert asked == [True]
    import inspect
    assert inspect.getsource(orchestrator._worker_loop_body).count("on_pause=keep_queue_moving") == 3
