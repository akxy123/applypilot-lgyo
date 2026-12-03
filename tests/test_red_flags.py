"""Fix 7: deterministic red-flag filter before any model call."""

import pytest

from applypilot.scoring import red_flags as rf

PROFILE = {"experience": {"years_of_experience_total": "4"}}
GH = "https://boards.greenhouse.io/acmeanalytics/jobs/1"

# Long enough to count as a full description.
FILLER = " Details of the role and the team." * 40


def job(title="Account Executive", desc="Base salary $60,000 - $70,000 per year. Sell software.",
        company="Acme Analytics", url="https://example.com/j/1", **kw):
    d = {"url": url, "title": title, "full_description": desc, "company": company,
         "site": "indeed", "application_url": kw.pop("application_url", GH),
         "discovered_at": kw.pop("discovered_at", "2026-12-01T00:00:00")}
    d.update(kw)
    return d


@pytest.fixture
def rules(tmp_path, monkeypatch):
    from applypilot import config
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    return rf.load_rules()


def verdict(j, rules, **kw):
    kw.setdefault("excluded_titles", [])
    return rf.evaluate(j, rules, profile=PROFILE, **kw)


@pytest.mark.parametrize(("desc", "rule"), [
    ("This is a 100% commission role with huge upside.", "commission_only"),
    ("Commission only. Top reps earn six figures.", "commission_only"),
    ("There is no base or draw.", "commission_only"),
    ("Performance-based pay. Unlimited earning potential!", "performance_pay_without_base"),
    ("This is an independent contractor (1099) position.", "contract"),
    ("New reps purchase a starter kit for $199.", "applicant_fees"),
    ("Candidates complete an unpaid design test before the interview.", "unpaid_work"),
    ("Compensation is equity only until we raise.", "equity_or_volunteer"),
    ("This is a volunteer position.", "equity_or_volunteer"),
])
def test_skip_rules(desc, rule, rules):
    assert verdict(job(desc=desc), rules)[:2] == ("skip", rule)


def test_performance_pay_with_stated_base_is_kept(rules):
    desc = "Base salary $55,000 plus performance-based compensation."
    assert verdict(job(desc=desc), rules) is None


def test_contract_rule_is_configurable(tmp_path, rules):
    (tmp_path / "red_flags.yaml").write_text("skip:\n  contract: {enabled: false}\n", encoding="utf-8")
    assert verdict(job(desc="Independent contractor role. $40/hour."), rf.load_rules()) is None


def test_pay_floor(tmp_path, rules):
    (tmp_path / "red_flags.yaml").write_text("skip:\n  pay_floor: {annual_minimum: 50000}\n",
                                             encoding="utf-8")
    r = rf.load_rules()
    assert verdict(job(desc="Pay: $18 - $20 per hour."), r)[1] == "pay_floor"
    assert verdict(job(desc="Salary $65,000 - $80,000 a year."), r) is None
    assert verdict(job(desc="Competitive pay."), r) is None  # no stated pay: not skipped
    assert rf.max_annual_pay({"salary": "$45K - $52K yearly"}) == 52000


def test_excluded_titles_from_searches(rules):
    v = verdict(job(title="Sales Intern"), rules, excluded_titles=["intern", "VP "])
    assert v[:2] == ("skip", "excluded_titles")
    assert verdict(job(title="Internal Sales Rep"), rules, excluded_titles=["VP "]) is None


def test_excluded_titles_read_from_searches_yaml(tmp_path, rules):
    (tmp_path / "searches.yaml").write_text("exclude_titles:\n  - intern\n", encoding="utf-8")
    from applypilot import config
    config_path = tmp_path / "searches.yaml"
    import unittest.mock as m
    with m.patch.object(config, "SEARCH_CONFIG_PATH", config_path):
        assert rf.evaluate(job(title="Sales Intern"), rules, profile=PROFILE)[1] == "excluded_titles"


def test_duplicates_same_company_similar_title(rules):
    first = job(url="https://example.com/a", title="Account Executive", discovered_at="2026-11-01")
    second = job(url="https://example.com/b", title="Account Executive - Remote", discovered_at="2026-11-05")
    other_co = job(url="https://example.com/c", title="Account Executive", company="Globex",
                   discovered_at="2026-11-06", application_url="https://jobs.lever.co/globex/1")
    others = [first, second, other_co]
    assert verdict(second, rules, others=others) == ("skip", "duplicates", "duplicate of https://example.com/a")
    assert verdict(first, rules, others=others) is None
    assert verdict(other_co, rules, others=others) is None


@pytest.mark.parametrize(("kw", "rule"), [
    ({"company": None, "application_url": "https://www.indeed.com/viewjob?jk=1"}, "no_company"),
    ({"desc": "Base $60,000/yr. Apply here: https://forms.gle/abc123"}, "apply_by_email_or_form"),
    ({"desc": "Base $60,000/yr. Send your resume to hiring@example.com"}, "apply_by_email_or_form"),
    ({"desc": "Base $60,000/yr. Please answer the following questions in your note."},
     "asks_questions_or_note"),
    ({"title": "Director of Sales"}, "seniority_above_candidate"),
    ({"desc": "Base $90,000/yr. Requires 8+ years of sales experience."}, "seniority_above_candidate"),
])
def test_manual_review_rules(kw, rule, rules):
    assert verdict(job(**kw), rules)[:2] == ("manual", rule)


def test_ats_rank(rules):
    assert rf.ats_rank(job()) == 0
    assert rf.ats_rank(job(application_url="https://www.indeed.com/viewjob?jk=2",
                           url="https://www.indeed.com/viewjob?jk=2")) == 1


def test_screen_jobs_persists_and_scorer_never_sees_skips(tmp_db, seed_job, monkeypatch, tmp_path):
    from applypilot.database import get_jobs_by_stage
    from applypilot.scoring import scorer

    conn = tmp_db()
    seed_job(conn, url_suffix="ok", title="Account Executive", fit_score=None,
             full_description="Base salary $60,000 per year." + FILLER, state="enriched")
    seed_job(conn, url_suffix="bad", title="Closer", fit_score=None,
             full_description="100% commission, uncapped." + FILLER, state="enriched")
    seed_job(conn, url_suffix="form", title="Account Manager", fit_score=None,
             full_description="Base $58,000 per year. Apply at https://forms.gle/x" + FILLER, state="enriched")
    monkeypatch.setattr("applypilot.config.SEARCH_CONFIG_PATH", tmp_path / "searches.yaml")
    monkeypatch.setattr(scorer, "RESUME_PATH", tmp_path / "resume.txt")
    (tmp_path / "resume.txt").write_text("Jordan Sample", encoding="utf-8")
    monkeypatch.setattr("applypilot.config.load_profile", lambda: PROFILE)
    monkeypatch.setattr(scorer, "load_profile", lambda: PROFILE)
    scored = []

    def fake_batch(resume, jobs, profile=None):
        scored.extend(j["url"] for j in jobs)
        return [{"score": 7, "keywords": "", "reasoning": "ok", "eligibility": "eligible",
                 "url": j["url"]} for j in jobs]

    monkeypatch.setattr(scorer, "score_batch", fake_batch)

    scorer.run_scoring()

    assert "https://example.com/job/bad" not in scored
    assert set(scored) == {"https://example.com/job/ok", "https://example.com/job/form"}
    rows = {r["url"].rsplit("/", 1)[1]: r for r in conn.execute(
        "SELECT url, state, red_flag_action, red_flag_rule FROM jobs").fetchall()}
    assert (rows["bad"]["red_flag_action"], rows["bad"]["red_flag_rule"], rows["bad"]["state"]) == \
        ("skip", "commission_only", "archived")
    assert rows["form"]["red_flag_action"] == "manual"
    assert "https://example.com/job/form" not in [j["url"] for j in get_jobs_by_stage(conn, "pending_apply", min_score=0)]


def test_skipped_postings_are_not_pending_scoring(tmp_db, seed_job):
    from applypilot.database import get_stats
    conn = tmp_db()
    seed_job(conn, url_suffix="s", fit_score=None, red_flag_action="skip", red_flag_rule="contract")
    seed_job(conn, url_suffix="p", fit_score=None)
    assert get_stats(conn)["unscored"] == 1


@pytest.mark.parametrize(("text", "base", "top"), [
    ("Base salary $45,000 - $50,000 per year, OTE $90,000 - $120,000.", 50000, 120000),
    ("$50K base + commission ($100K OTE)", 50000, 100000),
    ("OTE: $120,000. Base: $55,000.", 55000, 120000),
    ("Salary $65,000 - $80,000 a year.", 80000, 80000),
    ("Earn up to $150,000 per year in commission!", None, 150000),
    ("Pay: $18 - $20 per hour.", 41600, 41600),
])
def test_base_pay_is_separated_from_ote(text, base, top):
    job = {"full_description": text}
    assert rf.base_annual_pay(job) == base
    assert rf.max_annual_pay(job) == top


def test_pay_floor_compares_base_not_ote(tmp_path, rules):
    """Acme Analytics pays $50K base with $120K OTE: a $55K floor must skip it,
    although the top of the OTE range is far above the floor."""
    (tmp_path / "red_flags.yaml").write_text("skip:\n  pay_floor: {annual_minimum: 55000}\n",
                                             encoding="utf-8")
    r = rf.load_rules()
    low_base = job(desc="Base salary $45,000 - $50,000 per year, OTE $90,000 - $120,000.")
    assert verdict(low_base, r)[:2] == ("skip", "pay_floor")
    ok_base = job(desc="Base salary $60,000 per year, OTE $96,000.")
    assert verdict(ok_base, r) is None


@pytest.mark.parametrize("ask", [
    "Application Question(s):\n* Do the stated earnings meet your expectations?",
    "Apply: send your resume and a short note on your best self-sourced deal.",
])
def test_application_questions_and_notes_are_manual(ask, rules):
    v = verdict(job(desc="Base salary $60,000 per year.\n" + ask), rules)
    assert v and v[0] == "manual", v
