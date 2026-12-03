"""Workday postings are shown as manual, matching what apply actually does."""

from applypilot import config
from applypilot.scoring.red_flags import default_rules, evaluate


def test_workday_posting_is_flagged_for_manual_application():
    url = "https://acme.wd5.myworkdayjobs.com/en-US/careers/job/1"
    job = {"url": url, "application_url": url, "title": "Account Executive", "company": "Acme Analytics",
           "full_description": "Sell analytics software."}
    assert config.is_manual_ats(url)
    assert evaluate(job, default_rules(), profile={}, others=[], excluded_titles=[])[:2] == ("manual", "unsupported_ats")
