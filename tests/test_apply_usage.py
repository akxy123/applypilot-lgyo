"""Apply sessions' token usage is recorded like every other stage's."""

import inspect

from applypilot.apply import launcher
from applypilot.database import get_connection, init_db


def test_apply_usage_is_stored():
    init_db()
    launcher._record_apply_usage("sonnet", {"input_tokens": 10, "output_tokens": 20, "cache_read": 300,
                                            "cache_create": 40, "cost_usd": 0.5}, 1000)
    row = get_connection().execute(
        "SELECT stage, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, cost_usd "
        "FROM llm_usage ORDER BY id DESC LIMIT 1").fetchone()
    assert tuple(row) == ("apply", 10, 20, 300, 40, 0.5)


def test_run_job_records_it():
    assert "_record_apply_usage(model, stats, duration_ms)" in inspect.getsource(launcher.run_job)
