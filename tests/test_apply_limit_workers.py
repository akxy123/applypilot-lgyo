"""A limit on apply is a limit, however many workers there are."""

import inspect

from typer.testing import CliRunner

from applypilot.apply import orchestrator
from applypilot.apply.orchestrator import plan_workers
from applypilot.cli import app


def test_no_spare_worker_runs_unlimited():
    assert plan_workers(1, 5) == [1]
    assert plan_workers(3, 5) == [1, 1, 1]
    assert plan_workers(7, 3) == [3, 2, 2]


def test_one_posting_gets_one_attempt():
    assert plan_workers(0, 5, target_url="https://example.com/job") == [1]


def test_no_limit_still_means_keep_going():
    assert plan_workers(0, 2) == [0, 0]
    assert plan_workers(5, 2, continuous=True) == [0, 0]


def test_main_uses_it_and_one_worker_is_the_default():
    assert "plan_workers(limit, workers, target_url, continuous)" in inspect.getsource(orchestrator.main)
    assert "[default: 1]" in CliRunner().invoke(app, ["apply", "--help"], env={"COLUMNS": "200"}).output
