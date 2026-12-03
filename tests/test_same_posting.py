"""Only a posting that was actually read is scored, and only that one is applied to."""

from applypilot.apply.result_handlers import _is_permanent_failure
from applypilot.database import get_connection, init_db
from applypilot.manual_list import manual_jobs
from applypilot.scoring import posting

FULL = "Account Executive at Acme Analytics. " + "Own the full sales cycle for our analytics product. " * 30
STUB_URL = "https://www.talent.com/view?id=1"


def seeded(seed_job, url=STUB_URL, description="Short stub."):
    init_db()
    conn = get_connection()
    seed_job(conn, url=url, state="enriched", fit_score=None)
    conn.execute("UPDATE jobs SET title='Account Executive', full_description=?, application_url=? WHERE url=?",
                 (description, url, url))
    conn.commit()
    return conn, dict(conn.execute("SELECT * FROM jobs WHERE url=?", (url,)).fetchone())


def test_stubs_and_aggregator_copies_are_incomplete():
    assert posting.incomplete_reason({"url": "https://example.com/1", "full_description": "Tiny"})
    assert posting.incomplete_reason({"url": STUB_URL, "full_description": FULL})
    assert posting.incomplete_reason({"url": "https://www.experteer.com/x", "full_description": FULL})
    assert not posting.incomplete_reason({"url": "https://example.com/1", "full_description": FULL})


def test_the_employer_page_replaces_the_stub(seed_job):
    conn, job = seeded(seed_job)
    pages = {STUB_URL: {"application_url": "https://careers.acme.example/jobs/7", "final_url": STUB_URL},
             "https://careers.acme.example/jobs/7": {"full_description": FULL, "title": "Account Executive",
                                                     "final_url": "https://careers.acme.example/jobs/7"}}
    ready = posting.ensure_full_descriptions(conn, [job], fetch=lambda url: pages.get(url, {}))
    assert ready[0]["full_description"] == FULL.strip()
    assert ready[0]["application_url"] == "https://careers.acme.example/jobs/7"


def test_without_it_the_job_is_listed_and_not_scored(seed_job):
    conn, job = seeded(seed_job)
    other = {"final_url": "https://careers.acme.example/9", "title": "Warehouse Lead",
             "full_description": "Warehouse Lead role. " * 80}
    calls = []
    assert posting.ensure_full_descriptions(conn, [job], fetch=lambda u: calls.append(u) or other) == []
    row = dict(conn.execute("SELECT * FROM jobs WHERE url=?", (STUB_URL,)).fetchone())
    assert row["red_flag_rule"] == "incomplete_description" and row["fit_score"] is None
    before = len(calls)
    posting.ensure_full_descriptions(conn, [row], fetch=lambda u: calls.append(u) or other)
    assert len(calls) == before


def test_a_different_opening_goes_to_the_manual_list_with_the_better_link(seed_job):
    conn, job = seeded(seed_job, url="https://example.com/ae", description=FULL)
    output = ("POSTING_LOCATION:Columbus, OH\n"
              "BETTER_LINK:https://careers.acme.example/west|Account Executive (West)|Remote, West\n"
              "RESULT:FAILED:different_posting")
    posting.record_live_posting(conn, job["url"], output, description=FULL)
    listed = manual_jobs(conn)
    assert "https://careers.acme.example/west" in listed[0]["manual_reasons"][0]
    assert listed[0]["live_location"] == "Columbus, OH" and listed[0]["applied_description"] == FULL
    assert _is_permanent_failure("failed:different_posting")


def test_the_agent_is_told():
    assert "BETTER_LINK:" in posting.APPLY_RULES and "POSTING_LOCATION:" in posting.APPLY_RULES
    import inspect

    from applypilot.apply import prompt
    assert "{posting_rules}" in inspect.getsource(prompt.build_prompt)


def test_a_missing_browser_does_not_give_up_on_the_posting(seed_job):
    conn, job = seeded(seed_job)

    def no_browser(url):
        raise posting.FetchUnavailable("no browser")

    assert posting.ensure_full_descriptions(conn, [job], fetch=no_browser) == []
    row = conn.execute("SELECT red_flag_rule, description_fetch_failed_at FROM jobs WHERE url=?",
                       (job["url"],)).fetchone()
    assert tuple(row) == (None, None)


def test_the_reason_says_what_each_page_did(seed_job):
    conn, job = seeded(seed_job)
    posting.ensure_full_descriptions(conn, [job], fetch=lambda url: {"final_url": url, "full_description": ""})
    reason = manual_jobs(conn)[0]["manual_reasons"][0]
    assert "could not be read" in reason and "talent.com is still the aggregator" in reason
