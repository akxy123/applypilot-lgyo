"""Missing employer names are backfilled; a job board is never the company."""

import json

import pytest

from applypilot import company_backfill as cb


@pytest.mark.parametrize(("url", "name"), [
    ("https://acmeanalytics.zohorecruit.com/jobs/Careers/1", "acmeanalytics"),
    ("https://jobs.lever.co/globex/abc", "globex"),
    ("https://ats.rippling.com/initech/jobs/1", "initech"),
    ("https://job-boards.greenhouse.io/umbrella/jobs/2", "umbrella"),
    ("https://hooli.wd5.myworkdayjobs.com/en-US/careers/job/1", "hooli"),
    ("https://www.indeed.com/viewjob?jk=1", None),
    ("https://www.linkedin.com/jobs/view/1", None),
    ("https://grnh.se/abc", None),
])
def test_company_from_ats_url(url, name):
    assert cb.company_from_ats_url(url) == name


def test_boards_and_vendors_are_never_companies():
    for bad in ("Indeed", "LinkedIn", "ZipRecruiter", "Greenhouse", "Lever", "null", ""):
        assert cb.valid_company(bad) is None, bad
    assert cb.valid_company("Acme Analytics.") == "Acme Analytics"


def test_backfill_order_and_verbatim_check(tmp_db, seed_job, monkeypatch):
    conn = tmp_db()
    seed_job(conn, url_suffix="desc", company=None, application_url="https://jobs.lever.co/wrongslug/1",
             full_description="Globex is hiring a seller.")
    seed_job(conn, url_suffix="made-up", company=None, application_url="https://jobs.lever.co/initech/1",
             full_description="We are hiring a seller.")
    seed_job(conn, url_suffix="board", company=None, application_url="https://www.indeed.com/viewjob?jk=2",
             full_description="Apply on Indeed today.")

    class Stub:
        def chat(self, messages, **kw):
            user = messages[1]["content"]
            answers = {}
            for block in user.split("=== POSTING ")[1:]:
                number = block.split(" ")[0]
                answers[number] = ("Globex" if "Globex" in block else
                                   "Indeed" if "Indeed" in block else "Invented Corp")
            return json.dumps(answers)

    monkeypatch.setattr("applypilot.llm.get_client", lambda **kw: Stub())
    counts = cb.backfill_missing_companies(conn)
    got = dict(conn.execute("SELECT url, company FROM jobs").fetchall())
    assert got["https://example.com/job/desc"] == "Globex"        # description beats ATS host
    assert got["https://example.com/job/made-up"] == "initech"    # unnamed in text: ATS host
    assert got["https://example.com/job/board"] is None           # a job board is not the employer
    assert counts == {"stored": 0, "description": 1, "ats_url": 1, "unidentified": 1}
