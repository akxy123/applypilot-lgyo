"""Fix 6: years and education come verbatim from the profile and master resume."""

import json

import pytest

from applypilot.scoring.qualifications import profile_years, qualification_errors, years_claims

PROFILE = {"experience": {"years_of_experience_total": "4", "education_level": "Some college"}}
MASTER = "Jordan Sample\nEDUCATION\nState College\nCommunications coursework, 2016 - 2018"


@pytest.mark.parametrize("text", [
    "Account executive with 5+ years of B2B sales experience.",
    "over 4 years in SaaS sales",
    "5-7 years of experience",
    "a decade of selling",
    "Holds a Bachelor's degree in Marketing.",
    "BS in Economics from State College",
    "MBA candidate",
])
def test_rounded_up_claims_are_rejected(text):
    assert qualification_errors(text, PROFILE, MASTER)


@pytest.mark.parametrize("text", [
    "4+ years of experience closing mid-market deals",
    "four years of quota-carrying sales",
    "Grew revenue 30% over 2 years.",
    "Proficient in MS Excel and MS Office",
    "State College, Communications coursework",
])
def test_truthful_text_passes(text):
    assert qualification_errors(text, PROFILE, MASTER) == []


def test_degree_on_master_resume_is_allowed():
    assert qualification_errors("B.A. in Communications", PROFILE,
                                MASTER + "\nB.A. Communications") == []


def test_profile_years_parsing():
    assert profile_years({"experience": {"years_of_experience_total": "4-5"}}) == 5
    assert profile_years({}) is None
    assert years_claims("Grew pipeline over 3 years.") == []


def test_tailor_rejects_inflated_years(tmp_db, tmp_path, monkeypatch):
    tmp_db()
    from applypilot import config
    from applypilot.scoring import tailor

    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    (tmp_path / "skills_allowlist.json").write_text('{"skills": ["Prospecting"]}', encoding="utf-8")
    payload = {"title": "x", "summary": "Seller with 6+ years of experience.",
               "skills": {"Sales": "Prospecting"},
               "experience": [{"header": "Account Executive at Acme Analytics",
                               "bullets": ["Closed new accounts."]}],
               "projects": [], "education": "State College"}

    class Stub:
        calls = 0

        def chat(self, messages, **kw):
            Stub.calls += 1
            return json.dumps(payload)

    monkeypatch.setattr(tailor, "get_client", lambda quality=False, **_kw: Stub())
    job = {"url": "https://example.com/1", "title": "Account Executive", "site": "lever",
           "company": "Globex", "full_description": "5+ years required."}
    _text, report = tailor.tailor_resume(MASTER, job, dict(PROFILE, personal={"full_name": "Jordan Sample"}))
    assert report["status"] == "manual_review"  # sonnet x2, opus x1, all rejected
    assert any("6+ years" in e for e in report["validator"]["errors"])
    assert Stub.calls == 3  # retried with the error as feedback, then escalated
    assert report["models"] == ["sonnet", "sonnet", "opus"]


def test_cover_letter_rejects_added_degree(tmp_db, monkeypatch):
    tmp_db()
    from applypilot.scoring import cover_letter as cl

    body = ("Dear Hiring Manager,\n\n" + "I sold analytics to operations teams for years. " * 20
            + "\n\nWith my MBA I can lead your team.\n\nJordan Sample")

    class Stub:
        def chat(self, messages, **kw):
            return body

    monkeypatch.setattr(cl, "get_client", lambda quality=False, **_kw: Stub())
    job = {"url": "https://example.com/1", "title": "Account Executive", "company": "Globex",
           "full_description": "Sell."}
    _letter, validation = cl.generate_cover_letter(MASTER, job, dict(PROFILE, personal={"full_name": "Jordan Sample"}),
                                                   max_retries=0)
    assert not validation["passed"]
    assert any("mba degree" in e for e in validation["errors"])


def test_revenue_wording_must_match_the_resume():
    master = "Generated $410,000 in closed-won revenue at Acme Analytics."
    for bad in ("I closed $410,000 in new SaaS revenue.", "I closed $410,000 in SaaS revenue.",
                "I added $410,000 in new ARR."):
        assert qualification_errors(bad, {}, master), bad
    assert qualification_errors("I closed $410,000 in closed-won revenue.", {}, master) == []
    assert qualification_errors("I closed $410,000 against a quota.", {}, master) == []


ROLES = """Jordan Sample
Acme Analytics        Springfield
Account Executive        August 2022 - August 2023
* Sold software.
Globex (Widgets)        Remote
Co-Founder - Sales & Marketing        July 2016 - October 2018
"""


def test_role_titles_must_match():
    from applypilot.scoring.qualifications import master_roles, role_title_errors
    assert master_roles(ROLES) == [("Acme Analytics", "Account Executive"),
                                   ("Globex", "Co-Founder - Sales & Marketing")]
    good = "Account Executive at Acme Analytics\nCo-Founder, Sales & Marketing at Globex"
    assert role_title_errors(good, ROLES) == []
    errors = role_title_errors("Account Executive at Acme Analytics\nGlobex - Co-Founder, Brand", ROLES)
    assert len(errors) == 1 and "Globex" in errors[0]


def test_prompt_does_not_invite_a_year_count_the_resume_lacks():
    from applypilot.scoring.qualifications import qualifications_prompt_block
    block = qualifications_prompt_block(PROFILE)
    assert "do not state a number of years unless the resume text itself states one" in block
    assert "never exceed 4" in block


def test_describing_the_role_is_not_a_revenue_claim():
    master = "Generated $410,000 in closed-won revenue at Acme Analytics."
    ok = "Your team owns new ARR for hotel bookings. I generated $410,000 in closed-won revenue."
    assert qualification_errors(ok, {}, master) == []
    assert qualification_errors("I added new ARR every quarter.", {}, master)
    assert "closed-won revenue" in __import__("applypilot.scoring.qualifications",
                                              fromlist=["x"]).qualifications_prompt_block({})
