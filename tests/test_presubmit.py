"""Fix 8: pre-submit check after tailoring; apply refuses failing packages."""

import json

import pytest

pytestmark = pytest.mark.real_presubmit

MASTER = """Jordan Sample
Account Executive
jordan@example.com | 555-0100

SUMMARY
Account executive closing mid-market software deals.

EXPERIENCE
Account Executive at Acme Analytics
2021 - 2024
- Closed 32 new accounts and grew pipeline 40%.
- Managed a $1.2M book of business.

EDUCATION
State College
"""

PROFILE = {"personal": {"full_name": "Jordan Sample", "email": "jordan@example.com",
                        "phone": "555-0100"},
           "experience": {"years_of_experience_total": "4", "target_role": "Account Executive"}}

GOOD_RESUME = """Jordan Sample
Account Executive
jordan@example.com | 555-0100

SUMMARY
Account executive with 4 years of experience closing mid-market software deals.

TECHNICAL SKILLS
Sales: Prospecting, Negotiation
Tools: Salesforce

EXPERIENCE
Account Executive at Acme Analytics
Sales | 2021 - 2024
- Closed 32 new accounts and grew pipeline 40%.
- Managed a $1.2M book of business.

EDUCATION
State College
"""

GOOD_LETTER = """Dear Hiring Manager,

I closed 32 new accounts at Acme Analytics and grew pipeline 40%.

Your team sells analytics to operations leaders, the buyer I sold to for 4 years.

Jordan Sample
"""


@pytest.fixture
def env(tmp_db, seed_job, tmp_path, monkeypatch):
    from applypilot import config
    conn = tmp_db()
    (tmp_path / "profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")
    (tmp_path / "resume.txt").write_text(MASTER, encoding="utf-8")
    (tmp_path / "skills_allowlist.json").write_text(
        json.dumps({"skills": ["Prospecting", "Negotiation", "Salesforce"]}), encoding="utf-8")
    monkeypatch.setattr(config, "get_company_limit", lambda key: (-1, 30), raising=False)

    def make(suffix="a", resume=GOOD_RESUME, letter=GOOD_LETTER, **kw):
        r = tmp_path / f"Jordan_Sample_AE_{suffix}.txt"
        c = tmp_path / f"Jordan_Sample_AE_{suffix}_CL.txt"
        r.write_text(resume, encoding="utf-8")
        c.write_text(letter, encoding="utf-8")
        row = {"url_suffix": suffix, "title": "Account Executive", "company": "Globex",
               "application_url": f"https://jobs.lever.co/globex/{suffix}",
               "tailored_resume_path": str(r.with_suffix(".docx")),
               "cover_letter_path": str(c.with_suffix(".docx")), "fit_score": 9,
               "state": "ready_to_apply"}
        row.update(kw)
        return seed_job(conn, **row)

    return conn, make


def _check(conn, url):
    from applypilot.scoring.presubmit import run_presubmit
    return run_presubmit(conn, urls=[url], write_report=False)[0]


def test_clean_package_passes(env):
    conn, make = env
    job = make()
    res = _check(conn, job["url"])
    assert res.passed, res.reasons


@pytest.mark.parametrize(("change", "fragment"), [
    ({"letter": GOOD_LETTER.replace("Your team sells", "I am drawn to Indeed, which sells")}, "job board"),
    ({"resume": GOOD_RESUME.replace("Sales: Prospecting", "Sales: ['Prospecting'")}, "artifacts"),
    ({"letter": GOOD_LETTER + "\nNone\n"}, "artifacts"),
    ({"resume": GOOD_RESUME.replace("Account Executive\njordan", "Account Engineer\njordan", 1)},
     "header_title"),
    ({"resume": GOOD_RESUME.replace("Tools: Salesforce", "Tools: Salesforce, Gong")}, "skills"),
    ({"letter": GOOD_LETTER.replace("32 new accounts", "45 new accounts")}, "numbers"),
    ({"resume": GOOD_RESUME.replace("$1.2M", "$2.5M")}, "numbers"),
    ({"resume": GOOD_RESUME.replace("4 years of experience", "5+ years of experience")},
     "qualifications"),
    ({"letter": GOOD_LETTER + "\nMy MBA helps.\n"}, "qualifications"),
    ({"red_flag_action": "manual", "red_flag_rule": "apply_by_email_or_form"}, "manual_review"),
])
def test_each_check_fails_the_package(env, change, fragment):
    conn, make = env
    job = make(**change)
    res = _check(conn, job["url"])
    assert not res.passed
    assert any(fragment in r for r in res.reasons), res.reasons


def test_other_batch_company_is_caught(env):
    conn, make = env
    make("other", company="Acme Analytics", application_url="https://jobs.lever.co/acme/1")
    job = make("b", letter=GOOD_LETTER.replace("Your team", "Initech's team"))
    make("c", company="Initech", application_url="https://jobs.lever.co/initech/1")
    res = _check(conn, job["url"])
    assert any("another posting's company (Initech)" in r for r in res.reasons), res.reasons
    # Acme Analytics is the candidate's real past employer (in resume.txt), so
    # naming it is allowed even though another posting is at Acme Analytics.
    assert not any("(Acme Analytics)" in r for r in res.reasons), res.reasons


def test_shared_package_fails(env):
    conn, make = env
    a = make("a")
    b = make("b", tailored_resume_path=a["tailored_resume_path"])
    res = _check(conn, b["url"])
    assert any("shared with another posting" in r for r in res.reasons)


def test_report_written_next_to_review_pack(env, tmp_path):
    from applypilot.scoring.presubmit import run_presubmit
    conn, make = env
    make("a")
    make("b", letter=GOOD_LETTER.replace("32", "99"))
    run_presubmit(conn)
    report = (tmp_path / "presubmit_report.md").read_text(encoding="utf-8")
    assert "1 passed, 1 failed" in report
    assert "numbers" in report
    status = dict(conn.execute("SELECT url, presubmit_status FROM jobs").fetchall())
    assert sorted(status.values()) == ["fail", "pass"]


def test_apply_refuses_failing_package(env):
    from applypilot.apply.launcher import acquire_job
    _conn, make = env
    make("bad", letter=GOOD_LETTER.replace("32", "99"))
    assert acquire_job(min_score=0, max_age_days=0) is None
    good = make("good")
    picked = acquire_job(min_score=0, max_age_days=0)
    assert picked is not None and picked["url"] == good["url"]


def test_apply_refuses_failing_target_url(env):
    from applypilot.apply.launcher import acquire_job
    _conn, make = env
    bad = make("bad", letter=GOOD_LETTER.replace("32", "99"))
    assert acquire_job(target_url=bad["url"], min_score=0, max_age_days=0) is None


def test_portfolio_required_for_design_roles(env, tmp_path):
    conn, make = env
    (tmp_path / "settings.yaml").write_text(
        "design:\n  enabled: true\n  title_include: [designer]\n", encoding="utf-8")
    job = make("d", title="Product Designer",
               resume=GOOD_RESUME.replace("Account Executive\njordan", "Product Designer\njordan", 1))
    res = _check(conn, job["url"])
    assert any(r.startswith("portfolio:") for r in res.reasons), res.reasons
    sales = make("s")
    assert _check(conn, sales["url"]).passed


def test_equivalent_figures_and_experience_with_a_board_are_not_flagged():
    from applypilot.scoring.presubmit import numbers_in
    from applypilot.scoring.validator import job_boards_named
    assert numbers_in("$600,000 pipeline") == numbers_in("600K pipeline") == {"600000"}
    assert numbers_in("$1.2M") == numbers_in("$1,200,000")
    master = "Ran LinkedIn Advertising campaigns for Acme Analytics."
    assert job_boards_named("I ran LinkedIn Advertising campaigns.", "", master) == []
    assert job_boards_named("I am drawn to LinkedIn.", "", master) == ["linkedin"]
    assert job_boards_named("I am drawn to Indeed.", "", master) == ["indeed"]


def test_posting_figures_and_durations_allowed_but_claims_flagged():
    from applypilot.scoring.presubmit import numbers_in, unsupported_numbers
    allowed = numbers_in(MASTER)
    posting = "Offer a 10% off coupon. Manage 500+ accounts."
    ok = "Your 10% off coupon is a clear offer. Your 500+ accounts need triage. Could we set up a 20-minute call?"
    assert unsupported_numbers(ok, allowed, posting) == []
    assert unsupported_numbers("I closed 500 new accounts.", allowed, posting) == ["500"]
    assert unsupported_numbers("My win rate rose 37%.", allowed, posting) == ["37"]
    assert unsupported_numbers("I managed 500+ accounts.", allowed, "") == ["500"]
