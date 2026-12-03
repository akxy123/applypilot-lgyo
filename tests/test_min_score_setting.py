"""The tailor / apply threshold comes from settings.yaml (default 7)."""

from applypilot import config, settings
from applypilot.database import get_jobs_by_stage, init_db


def _write(value):
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    (config.APP_DIR / "settings.yaml").write_text(f"scoring:\n  min_score: {value}\n", encoding="utf-8")


def test_default_is_seven():
    assert settings.min_score() == 7


def test_settings_value_wins_and_bad_values_fall_back():
    _write(9)
    assert settings.min_score() == 9
    _write("high")
    assert settings.min_score() == 7


def test_tailor_queue_follows_the_setting(tmp_path, seed_job):
    conn = init_db(tmp_path / "t.db")
    seed_job(conn, url="https://example.com/a", fit_score=7, state="low_score", tailored_resume_path=None,
             cover_letter_path=None, company="Acme Analytics")
    urls = lambda: [j["url"] for j in get_jobs_by_stage(conn, "pending_tailor", max_age_days=0)]
    assert urls() == ["https://example.com/a"]
    _write(8)
    assert urls() == []
