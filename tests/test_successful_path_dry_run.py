"""A dry run submits nothing, so it must not be remembered as a successful path."""

import inspect

from applypilot.apply import launcher


def test_both_memo_sites_skip_dry_runs():
    src = inspect.getsource(launcher.run_job)
    assert src.count("save_path(job_ats") == 2
    assert 'if canonical == "applied" and job_ats and not dry_run:' in src
    assert "if job_ats and not dry_run:" in src
