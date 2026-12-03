"""Fix 12: scoring is driven by the user's profile and searches.yaml, scores
job quality as well as fit, gives written reasons, and runs in batches."""

import json

import pytest

from applypilot.scoring import scorer

SALES_PROFILE = {
    "personal": {"full_name": "Jordan Sample", "city": "Springfield", "province_state": "IL",
                 "country": "United States"},
    "experience": {"current_job_title": "Account Executive", "target_role": "Account Executive",
                   "years_of_experience_total": "4", "education_level": "Some college"},
    "compensation": {"salary_range_min": "55000", "salary_currency": "USD"},
    "work_authorization": {"legally_authorized_to_work": "Yes", "require_sponsorship": "No"},
}
SALES_SEARCH = {"queries": [{"query": "account executive"}, {"query": "inside sales"}],
                "locations": [{"location": "Remote"}], "exclude_titles": ["intern"]}

DESIGN_PROFILE = {
    "personal": {"full_name": "Riley Example", "city": "Toronto", "province_state": "ON",
                 "country": "Canada", "portfolio_url": "https://riley.example.com"},
    "experience": {"current_job_title": "Product Designer", "target_role": "Senior Product Designer",
                   "years_of_experience_total": "6"},
}
DESIGN_SEARCH = {"queries": [{"query": "product designer"}, {"query": "ux designer"}]}

# Long enough to count as a full description.
FILLER = " Details of the role and the team." * 40


def _job(n, title, desc="Base salary $70,000 per year.", **kw):
    d = {"url": f"https://example.com/job/{n}", "title": title, "full_description": desc,
         "company": "Globex", "site": "lever", "application_url": f"https://jobs.lever.co/globex/{n}",
         "location": "Remote (US)"}
    d.update(kw)
    return d


@pytest.fixture
def app_dir(tmp_path, monkeypatch):
    from applypilot import config
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    return tmp_path


def test_sales_profile_drives_the_prompt(app_dir):
    text = scorer._build_candidate_summary(SALES_PROFILE, SALES_SEARCH)
    assert "Account Executive" in text and "inside sales" in text
    assert "Springfield" in text and "55000" in text
    assert "Titles the candidate does not want: intern" in text
    for upstream in ("Seattle", "Kotlin", "Go/", "Software Engineer", "Kubernetes"):
        assert upstream not in text
    assert "Seattle" not in scorer.SCORE_SYSTEM_PROMPT
    assert "engineer" not in scorer.SCORE_SYSTEM_PROMPT.lower()


def test_design_profile_drives_the_prompt(app_dir):
    text = scorer._build_candidate_summary(DESIGN_PROFILE, DESIGN_SEARCH)
    assert "Senior Product Designer" in text and "ux designer" in text
    assert "Toronto" in text and "Canada" in text


def test_prompt_scores_job_quality_and_requires_reasons():
    p = scorer.SCORE_SYSTEM_PROMPT
    for factor in ("Pay structure", "Commission-only", "Employer", "Application channel",
                   "Seniority", "REQUIRED qualifications", '"reasons"'):
        assert factor in p, factor


def test_prefilter_follows_candidate_country():
    uk_only = _job(1, "Senior Product Designer", location="London, Ireland")
    assert scorer._check_ineligible(uk_only, SALES_PROFILE) is not None
    # A Canadian candidate is not filtered by US-centric geography rules.
    assert scorer._check_ineligible(_job(2, "Product Designer", location="Toronto, Canada"),
                                    DESIGN_PROFILE) is None
    for title in ("Enterprise Account Executive", "Senior Product Designer"):
        assert scorer._check_ineligible(_job(3, title), SALES_PROFILE) is None


class _Stub:
    def __init__(self, scores):
        self.scores = scores
        self.calls = []

    def chat(self, messages, **kw):
        self.calls.append(messages)
        user = messages[1]["content"]
        ids = [line.split("JOB_ID: ")[1].split(" ")[0] for line in user.splitlines()
               if line.startswith("=== JOB_ID: ")]
        return json.dumps({jid: {"score": self.scores.get(jid, 7), "eligibility": "eligible",
                                 "keywords": ["prospecting"],
                                 "reasons": ["Matches the target role.", "Base salary stated."]}
                           for jid in ids})


def test_batches_of_eight_tagged_by_id(app_dir, monkeypatch):
    from applypilot.scoring.package_id import posting_id
    stub = _Stub({})
    monkeypatch.setattr(scorer, "get_client", lambda **kw: stub)
    jobs = [_job(i, "Account Executive") for i in range(8)]
    results = scorer.score_batch("RESUME", jobs, SALES_PROFILE, SALES_SEARCH)
    assert len(stub.calls) == 1
    user = stub.calls[0][1]["content"]
    for j in jobs:
        assert f"=== JOB_ID: {posting_id(j)} ===" in user
    assert [r["url"] for r in results] == [j["url"] for j in jobs]
    assert all(r["score"] == 7 for r in results)
    assert results[0]["reasoning"].startswith("- Matches the target role.")


def test_missing_id_becomes_retryable_error(app_dir, monkeypatch):
    class Partial(_Stub):
        def chat(self, messages, **kw):
            data = json.loads(super().chat(messages))
            data.pop(next(iter(data)))
            return json.dumps(data)
    monkeypatch.setattr(scorer, "get_client", lambda **kw: Partial({}))
    results = scorer.score_batch("RESUME", [_job(1, "AE"), _job(2, "AE")], SALES_PROFILE, SALES_SEARCH)
    assert results[0]["score"] is None and "no score returned" in results[0]["error"]
    assert results[1]["score"] == 7


def test_run_scoring_uses_batch_size_and_stores_reasons(tmp_db, seed_job, tmp_path, monkeypatch):
    conn = tmp_db()
    (tmp_path / "profile.json").write_text(json.dumps(SALES_PROFILE), encoding="utf-8")
    (tmp_path / "resume.txt").write_text("Jordan Sample resume", encoding="utf-8")
    (tmp_path / "settings.yaml").write_text("llm:\n  score_batch_size: 3\n", encoding="utf-8")
    for i in range(7):
        seed_job(conn, url_suffix=f"s{i}", title="Account Executive", fit_score=None, company=f"co{i}",
                 full_description=f"Base salary $70,000 per year. Team {i}." + FILLER, state="enriched",
                 tailored_resume_path=None, cover_letter_path=None)
    from applypilot.scoring.package_id import posting_id

    class Nine(_Stub):
        def chat(self, messages, **kw):
            data = json.loads(super().chat(messages))
            return json.dumps({k: dict(v, score=9) for k, v in data.items()})

    stub = Nine({})
    monkeypatch.setattr(scorer, "get_client", lambda **kw: stub)
    monkeypatch.setattr(scorer, "RESUME_PATH", tmp_path / "resume.txt")
    result = scorer.run_scoring()
    assert result["scored"] == 7 and len(stub.calls) == 3  # 3 + 3 + 1
    row = conn.execute("SELECT fit_score, score_reasoning, state FROM jobs LIMIT 1").fetchone()
    assert row[0] == 9 and "Base salary stated." in row[1] and row[2] == "scored"
    sent = "".join(c[1]["content"] for c in stub.calls)
    for i in range(7):
        assert sent.count(f"JOB_ID: {posting_id({'url': f'https://example.com/job/s{i}'})}") == 1


def test_usage_limit_stops_scoring_without_fallback(tmp_db, seed_job, tmp_path, monkeypatch):
    from applypilot.claude_code import UsageLimitReached
    conn = tmp_db()
    (tmp_path / "profile.json").write_text(json.dumps(SALES_PROFILE), encoding="utf-8")
    (tmp_path / "resume.txt").write_text("resume", encoding="utf-8")
    seed_job(conn, url_suffix="u", fit_score=None, full_description="Base $70,000/yr." + FILLER,
             state="enriched", tailored_resume_path=None, cover_letter_path=None)

    class Limited:
        def chat(self, *a, **k):
            raise UsageLimitReached("limit", None)

    monkeypatch.setattr(scorer, "get_client", lambda **kw: Limited())
    monkeypatch.setattr(scorer, "RESUME_PATH", tmp_path / "resume.txt")
    result = scorer.run_scoring()
    assert result["stopped"].startswith("usage limit reached")
    assert conn.execute("SELECT fit_score FROM jobs").fetchone()[0] is None
