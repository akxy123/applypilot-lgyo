"""`applypilot manual` lists every job the user has to apply to by hand."""

from pathlib import Path

from typer.testing import CliRunner

from applypilot.cli import app
from applypilot.database import init_db
from applypilot.manual_list import format_manual_list, manual_jobs

ROOT = Path(__file__).parent.parent


def test_every_kind_of_manual_job_is_listed(tmp_path, seed_job):
    conn = init_db(tmp_path / "t.db")
    resume = tmp_path / "resume.docx"
    resume.write_text("x", encoding="utf-8")
    base = {"company": "Acme Analytics", "tailored_resume_path": None, "cover_letter_path": None, "state": "scored"}
    seed_job(conn, **{**base, "url": "https://example.com/workday", "fit_score": 8,
                      "application_url": "https://acme.wd5.myworkdayjobs.com/careers/job/1",
                      "tailored_resume_path": str(resume)})
    seed_job(conn, **{**base, "url": "https://example.com/email", "fit_score": 4,
                      "red_flag_action": "manual", "red_flag_rule": "apply_by_email_or_form"})
    seed_job(conn, **{**base, "url": "https://example.com/wall", "state": "needs_human",
                      "needs_human_reason": "account creation required"})
    seed_job(conn, **{**base, "url": "https://example.com/auto", "fit_score": 9,
                      "application_url": "https://example.com/apply"})
    seed_job(conn, **{**base, "url": "https://example.com/skipped", "red_flag_action": "skip",
                      "state": "archived"})
    jobs = manual_jobs(conn)
    assert jobs[0]["url"] == "https://example.com/workday"
    assert {j["url"].rsplit("/", 1)[1] for j in jobs} == {"workday", "email", "wall"}
    text = format_manual_list(jobs)
    for expected in ("never auto-applied", "by email", "account creation required",
                     "https://acme.wd5.myworkdayjobs.com/careers/job/1", str(resume), "(none yet)"):
        assert expected in text, expected


def test_command_exists_and_docs_mention_it():
    result = CliRunner().invoke(app, ["manual", "--help"])
    assert result.exit_code == 0
    assert "applypilot manual" in (ROOT / "QUICKSTART.md").read_text(encoding="utf-8")
    assert "applypilot manual" in (ROOT / "src/applypilot/scoring/review_pack.py").read_text(encoding="utf-8")
