"""A review file of waiting packages exists for every user."""

from applypilot import config
from applypilot.database import init_db
from applypilot.scoring.review_pack import write_review_pack


def test_pack_lists_waiting_packages_and_the_master_resume(tmp_path, seed_job):
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    config.PROFILE_PATH.write_text('{"personal": {"full_name": "Jordan Sample"}}', encoding="utf-8")
    config.RESUME_PATH.write_text("Jordan Sample master resume", encoding="utf-8")
    resume = tmp_path / "resume.txt"
    resume.write_text("Tailored text for Acme", encoding="utf-8")
    conn = init_db(tmp_path / "t.db")
    seed_job(conn, title="Product Designer", company="Acme Analytics", tailored_resume_path=str(resume),
             cover_letter_path=None, state="tailored")
    path, count = write_review_pack(conn)
    text = path.read_text(encoding="utf-8")
    assert count == 1
    for expected in ("Product Designer", "Acme Analytics", "Tailored text for Acme", "Pre-submit check:",
                     "Jordan Sample master resume"):
        assert expected in text


def test_sent_applications_are_left_out(tmp_path, seed_job):
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    config.PROFILE_PATH.write_text('{"personal": {"full_name": "Jordan Sample"}}', encoding="utf-8")
    conn = init_db(tmp_path / "t.db")
    seed_job(conn, applied_at="2026-01-01T00:00:00+00:00", state="applied")
    assert write_review_pack(conn)[1] == 0


def test_a_site_that_is_never_auto_applied_says_so(tmp_path, seed_job):
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    config.PROFILE_PATH.write_text('{"personal": {"full_name": "Jordan Sample"}}', encoding="utf-8")
    resume = tmp_path / "resume.txt"
    resume.write_text("Tailored text", encoding="utf-8")
    conn = init_db(tmp_path / "t.db")
    seed_job(conn, tailored_resume_path=str(resume), state="manual_only",
             application_url="https://acme.wd5.myworkdayjobs.com/careers/job/1")
    assert "apply by hand" in write_review_pack(conn)[0].read_text(encoding="utf-8")
