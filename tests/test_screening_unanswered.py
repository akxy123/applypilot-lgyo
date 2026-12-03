"""Screening questions nobody answers must not count as answered."""

import inspect
import threading

from applypilot.apply import orchestrator
from applypilot.database import current_state, get_connection, init_db

QUESTIONS = [{"question": "Do you have inbound experience?", "field_type": "radio", "options": "No,Yes"}]


class NoKeyboard:
    def print(self, *args, **kwargs):
        pass

    def input(self, *args, **kwargs):
        raise EOFError


class Typed(NoKeyboard):
    def input(self, *args, **kwargs):
        return "2"


def test_end_of_input_parks_the_job_instead_of_relaunching(seed_job):
    init_db()
    conn = get_connection()
    seed_job(conn, url="https://example.com/q", state="applying", fit_score=8, apply_status="in_progress")
    conn.commit()
    event = threading.Event()
    orchestrator._collect_answers(NoKeyboard(), 0, QUESTIONS, event)
    assert event.is_set()
    assert orchestrator._park_if_unanswered({"url": "https://example.com/q"}, QUESTIONS, event, dry_run=False)
    conn = get_connection()
    assert current_state(conn, "https://example.com/q") == "manual_only"
    row = conn.execute("SELECT apply_status, apply_error FROM jobs WHERE url=?", ("https://example.com/q",)).fetchone()
    assert row[0] == "manual" and "inbound experience" in row[1]


def test_a_typed_answer_carries_on():
    init_db()
    event = threading.Event()
    orchestrator._collect_answers(Typed(), 0, QUESTIONS, event)
    assert not orchestrator._park_if_unanswered({"url": "https://example.com/q"}, QUESTIONS, event, dry_run=False)


def test_the_worker_and_prompt_loop_use_them():
    assert "_park_if_unanswered(job, screening_qs, answer_event, dry_run)" in inspect.getsource(
        orchestrator._worker_loop_body)
    assert "_collect_answers(console, wid, questions, answer_event)" in inspect.getsource(orchestrator.main)
