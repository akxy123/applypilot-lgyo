"""acquire_job binds blocked sites/URL patterns and score limits as SQL
parameters instead of interpolating them into the query text.

Before the fix, a blocked site name containing a quote (e.g. "Macy's")
produced invalid SQL, and a crafted value in sites.yaml could inject SQL.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def seed_job(seed_job):
    """Jobs seeded here are apply candidates: resume + cover letter, ready_to_apply."""
    def _seed(conn, **kw):
        kw.setdefault("state", "ready_to_apply")
        return seed_job(conn, **kw)
    return _seed


def _setup(monkeypatch, sites=(), patterns=()):
    from applypilot import config
    from applypilot.apply import launcher

    monkeypatch.setattr(config, "get_company_limit", lambda key: (-1, 30), raising=False)
    monkeypatch.setattr(launcher, "_load_blocked", lambda: (set(sites), list(patterns)))


def test_blocked_site_with_quote_does_not_break_query(tmp_db, seed_job, monkeypatch):
    _setup(monkeypatch, sites=["Macy's"])
    from applypilot.apply.launcher import acquire_job

    conn = tmp_db()
    seed_job(conn, url_suffix="ok", site="greenhouse", company="acme", fit_score=9,
             application_url="https://job-boards.greenhouse.io/acme/jobs/1")
    job = acquire_job(min_score=7, max_age_days=0)
    assert job is not None and job["url"].endswith("/ok")


def test_blocked_site_and_pattern_are_excluded(tmp_db, seed_job, monkeypatch):
    _setup(monkeypatch, sites=["Macy's"], patterns=["%/blocked-path/%"])
    from applypilot.apply.launcher import acquire_job

    conn = tmp_db()
    seed_job(conn, url_suffix="blocked-site", site="Macy's", company="macys", fit_score=10,
             application_url="https://example.com/apply/1")
    seed_job(conn, url_suffix="blocked-path/x", site="greenhouse", company="beta", fit_score=10,
             application_url="https://example.com/apply/2")
    seed_job(conn, url_suffix="allowed", site="greenhouse", company="gamma", fit_score=8,
             application_url="https://example.com/apply/3")
    job = acquire_job(min_score=7, max_age_days=0)
    assert job is not None and job["url"].endswith("/allowed")


def test_injection_text_in_blocked_site_is_treated_as_data(tmp_db, seed_job, monkeypatch):
    # Interpolated, this closed the string literal and rewrote the WHERE clause
    # to "site != 'x' AND 0=1 AND 'a'='a'", so no job could ever be acquired.
    _setup(monkeypatch, sites=["x' AND 0=1 AND 'a'='a"])
    from applypilot.apply.launcher import acquire_job

    conn = tmp_db()
    seed_job(conn, url_suffix="normal", site="greenhouse", company="acme", fit_score=9,
             application_url="https://example.com/apply/9")
    job = acquire_job(min_score=7, max_age_days=0)
    assert job is not None and job["url"].endswith("/normal")


def test_max_score_is_bound(tmp_db, seed_job, monkeypatch):
    _setup(monkeypatch)
    from applypilot.apply.launcher import acquire_job

    conn = tmp_db()
    seed_job(conn, url_suffix="high", company="a", fit_score=10,
             application_url="https://example.com/apply/h")
    seed_job(conn, url_suffix="mid", company="b", fit_score=8,
             application_url="https://example.com/apply/m")
    job = acquire_job(min_score=7, max_score=8, max_age_days=0)
    assert job is not None and job["url"].endswith("/mid")
