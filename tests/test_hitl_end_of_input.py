"""With no terminal to type in, a paused application keeps waiting."""

import inspect

from applypilot.apply import hitl

ENTER = chr(10)


def test_end_of_input_is_not_a_done():
    assert hitl._stdin_says_done("") is False


def test_typed_answers_still_work():
    assert all(hitl._stdin_says_done(text + ENTER) for text in ("done", "D", ""))
    assert hitl._stdin_says_done("wait" + ENTER) is False


def test_the_pause_uses_it():
    assert "_stdin_says_done(sys.stdin.readline())" in inspect.getsource(hitl._run_hitl)
