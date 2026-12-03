"""Experience answers follow the master resume, and commitments are logged."""

from applypilot import config
from applypilot.apply import prompt
from applypilot.apply.result_handlers import _record_application_log
from applypilot.database import get_connection, init_db
from applypilot.scoring.review_pack import build_applied_pack

PROFILE = {"personal": {"city": "Portland"}, "work_authorization": {}}


def test_experience_must_be_in_the_master_resume():
    section = prompt._build_screening_section(PROFILE)
    assert "ONLY if the MASTER RESUME supports it" in section and "COMMITMENT:" in section
    assert "Don't sell short" not in section
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    config.RESUME_PATH.write_text("Jordan Sample, outbound sales", encoding="utf-8")
    assert "Jordan Sample" in prompt._master_resume()


def test_defaults_do_not_pause():
    section = prompt._build_screening_section(PROFILE)
    assert "related to an employee = No" in section and "do not pause" in section


def test_commitments_reach_the_applied_pack(seed_job):
    init_db()
    conn = get_connection()
    seed_job(conn, url="https://example.com/c", state="applied", company="Globex")
    conn.execute("UPDATE jobs SET applied_at = strftime('%Y-%m-%dT%H:%M:%S+00:00','now')")
    conn.commit()
    _record_application_log("QA:Willing to travel?|Yes|radio\n"
                            "COMMITMENT:No AI tools during interviews|I agree|attestation\n"
                            "COMMITMENT:Related to an employee?|No|default\n", "https://example.com/c")
    text, count = build_applied_pack(conn)
    part = text.split("### Commitments made on your behalf")[1].split("### Form answers")[0]
    assert count == 1 and "No AI tools during interviews" in part and "default" in part
    assert "Willing to travel?" in text.split("### Form answers")[1]


def test_an_application_without_commitment_lines_still_flags_them(seed_job):
    init_db()
    conn = get_connection()
    seed_job(conn, url="https://example.com/d", state="applied")
    conn.execute("UPDATE jobs SET applied_at = strftime('%Y-%m-%dT%H:%M:%S+00:00','now')")
    conn.commit()
    _record_application_log("QA:Are you related to an employee?|No|radio\nQA:City?|Portland|text", "https://example.com/d")
    part = build_applied_pack(conn)[0].split("### Commitments made on your behalf")[1].split("### Form answers")[0]
    assert "related to an employee" in part and "Portland" not in part


def test_a_dry_run_reports_location_salary_and_commitments():
    from applypilot.apply.dry_run import RULES
    assert "POSTING_LOCATION" in RULES and "COMMITMENT line" in RULES and "SALARY |" in RULES
