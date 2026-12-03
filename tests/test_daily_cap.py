"""Fix 12: daily cap on tailored packages and live submissions, local day."""

from datetime import UTC, datetime, timedelta

import pytest

from applypilot import daily_cap


@pytest.fixture
def conn(tmp_db, monkeypatch, tmp_path):
    from applypilot import config
    monkeypatch.setattr(config, "get_company_limit", lambda key: (-1, 30), raising=False)
    (tmp_path / "settings.yaml").write_text("llm:\n  daily_cap: 3\n", encoding="utf-8")
    return tmp_db()


def _now():
    return datetime.now(UTC).isoformat()


def test_local_day_bounds():
    start, end = daily_cap.local_day_bounds_utc()
    s, e = datetime.fromisoformat(start), datetime.fromisoformat(end)
    assert e - s == timedelta(days=1)
    assert s.astimezone().hour == 0 and s.astimezone().minute == 0
    assert s <= datetime.now(UTC) < e


def test_counts_only_today_and_only_live(conn, seed_job):
    yesterday = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    seed_job(conn, url_suffix="t1", tailored_at=_now())
    seed_job(conn, url_suffix="t2", tailored_at=yesterday)
    seed_job(conn, url_suffix="a1", applied_at=_now(), apply_status="applied")
    seed_job(conn, url_suffix="d1", apply_status="dry_run")
    assert daily_cap.cap() == 3
    assert daily_cap.packages_today(conn) == 1
    assert daily_cap.submissions_today(conn) == 1
    assert daily_cap.packages_remaining(conn) == 2


def test_tailoring_stops_at_cap(conn, seed_job, tmp_path, monkeypatch):
    from applypilot.scoring import tailor
    (tmp_path / "profile.json").write_text('{"personal": {"full_name": "Jordan Sample"}}',
                                           encoding="utf-8")
    (tmp_path / "resume.txt").write_text("Jordan Sample", encoding="utf-8")
    monkeypatch.setattr(tailor, "RESUME_PATH", tmp_path / "resume.txt")
    seed_job(conn, url_suffix="done", tailored_at=_now(), state="tailored")
    for i in range(5):
        seed_job(conn, url_suffix=f"p{i}", company=f"co{i}", tailored_resume_path=None,
                 cover_letter_path=None, fit_score=9, state="scored")
    seen = []
    monkeypatch.setattr(tailor, "_tailor_one_job",
                        lambda job, *a, **k: seen.append(job["url"]) or {
                            "url": job["url"], "title": job["title"], "site": job["site"],
                            "status": "error", "attempts": 1, "path": None, "pdf_path": None})
    tailor.run_tailoring(min_score=0, limit=20, max_age_days=0)
    assert len(seen) == 2  # cap 3, one package already made today


def test_live_apply_stops_at_cap_but_dry_run_does_not(conn, seed_job):
    from applypilot.apply.launcher import acquire_job
    for i in range(3):
        seed_job(conn, url_suffix=f"a{i}", applied_at=_now(), apply_status="applied",
                 state="applied", company=f"x{i}")
    seed_job(conn, url_suffix="ready", state="ready_to_apply", company="globex",
             application_url="https://jobs.lever.co/globex/9")
    assert acquire_job(min_score=0, max_age_days=0, dry_run=False) is None
    assert acquire_job(min_score=0, max_age_days=0, dry_run=True) is not None


def test_status_shows_remaining(conn, seed_job):
    from typer.testing import CliRunner

    from applypilot.cli import app
    seed_job(conn, url_suffix="t1", tailored_at=_now())
    out = CliRunner().invoke(app, ["status"]).output
    assert "Tailored packages" in out and "1/3" in out
    assert "Live submissions" in out


def test_zero_cap_means_none(conn, tmp_path):
    (tmp_path / "settings.yaml").write_text("llm:\n  daily_cap: 0\n", encoding="utf-8")
    assert daily_cap.cap() == 0
    assert daily_cap.packages_remaining(conn) == 0
