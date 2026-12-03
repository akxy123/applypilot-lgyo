"""Remote postings must cover the candidate's region."""

import pytest

from applypilot.scoring import regions
from applypilot.scoring.red_flags import evaluate, load_rules

WEST = {"personal": {"city": "Portland, OR", "province_state": "Oregon", "country": "United States"}}
REMOTE = "This is a remote role. "


def job(location, text="", title="Account Executive", url="https://example.com/1", company="Acme Analytics"):
    return {"url": url, "title": title, "company": company, "location": location,
            "full_description": REMOTE + text, "application_url": url}


@pytest.mark.parametrize("posting", [
    job("Columbus, OH, USA (Remote)", "You can work from anywhere in the United States."),
    job("Madison, WI, USA (Remote)", "Do this job from anywhere in the United States."),
    job("Remote, USA (Remote)", "Remote - US"),
    job("Denver, CO, USA (Remote)"),
    job("Boston, MA (Remote)", "We are hiring remote candidates nationwide."),
    job("Chicago, IL (Remote)", title="Product Designer (Pacific Time Zone)"),
    job("Remote", "Remote work eligibility in select states: Oregon, Washington and Idaho."),
    job("Remote", "You must reside in the United States."),
    job("Remote", "Our customers are nationwide. Central time preferred."),
])
def test_postings_that_cover_the_candidate(posting):
    assert regions.remote_region_problem(posting, WEST) is None


@pytest.mark.parametrize("posting", [
    job("Columbus, OH, United States", "This remote role is open to US residents."),
    job("Raleigh, NC, USA (Remote)", "We can only hire in certain states."),
    job("Remote", "Candidates must reside in Texas or Florida."),
    job("Remote", "You must be based in the Eastern Time Zone."),
    job("Remote", title="Account Executive, Central Region"),
    job("New York, NY (Remote)", "Our product serves banks nationwide."),
])
def test_postings_that_do_not(posting):
    assert regions.remote_region_problem(posting, WEST)


def test_onsite_and_unknown_home_are_left_alone():
    onsite = {"title": "AE", "location": "Austin, TX", "full_description": "In our office."}
    assert regions.remote_region_problem(onsite, WEST) is None
    assert regions.remote_region_problem(job("Columbus, OH (Remote)"), {"personal": {}}) is None


def test_regions_are_configurable(tmp_path):
    from applypilot import config
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    (config.APP_DIR / "settings.yaml").write_text("location:\n  allowed_regions: [west, east]\n", encoding="utf-8")
    assert regions.remote_region_problem(job("Columbus, OH (Remote)"), WEST) is None


def test_only_the_variant_for_the_candidate_is_kept():
    plain = job("Remote, US", title="Support Specialist, Enterprise", url="https://example.com/a")
    west = job("Remote", title="Support Specialist, Enterprise (West)", url="https://example.com/b")
    others = [plain, west]
    assert evaluate(plain, load_rules(), profile=WEST, others=others)[1] == "regional_variant"
    kept = evaluate(west, load_rules(), profile=WEST, others=others)
    assert kept is None or kept[0] != "skip"


def test_the_rule_is_logged_as_a_red_flag_and_told_to_the_agent():
    verdict = evaluate(job("Raleigh, NC (Remote)"), load_rules(), profile=WEST)
    assert verdict[:2] == ("skip", "remote_region")
    assert "REMOTE REGION RULE" in regions.prompt_rule(WEST) and "pacific" in regions.prompt_rule(WEST)


def test_example_settings_match_the_defaults():
    import yaml

    from applypilot import config, settings
    example = yaml.safe_load((config.CONFIG_DIR / "settings.example.yaml").read_text(encoding="utf-8"))
    assert example["location"] == settings.DEFAULT_SETTINGS["location"]


@pytest.mark.parametrize("text", [
    "Notice: certain states require employers to publish pay ranges.",
    "In certain states and cities, pay is listed below.",
])
def test_a_pay_notice_is_not_a_hiring_limit(text):
    assert regions.remote_region_problem(job("Remote, US", text), WEST) is None


@pytest.mark.parametrize("text", [
    "Staff may live in any of the 50 states.",
    "Location: remote across the United States.",
])
def test_more_nationwide_wording(text):
    assert regions.remote_region_problem(job("Boston, MA (Remote)", text), WEST) is None
    assert regions.remote_region_problem(job("Remote", text, title="Designer, East Region"), WEST) is None


def test_a_posting_not_read_yet_is_not_judged():
    unread = {"title": "Designer", "location": "Boston, MA (Remote)", "full_description": None}
    assert regions.remote_region_problem(unread, WEST) is None
    assert regions.remote_region_problem(dict(unread, full_description="Join our studio."), WEST)
