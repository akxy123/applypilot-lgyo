"""--url applies to the posting asked for, never another one on the same site."""

from applypilot.apply import launcher
from applypilot.database import SCORER_VERSION, init_db


def _ready(conn, seed_job, url, application_url, company):
    seed_job(conn, url=url, application_url=application_url, company=company, fit_score=9, state="ready_to_apply",
             tailored_resume_path="r.docx", cover_letter_path="c.docx", scorer_version=SCORER_VERSION,
             package_version=SCORER_VERSION)
    conn.commit()


def _matches(conn, target):
    patterns = launcher._target_patterns(target)
    where = " OR ".join(["url LIKE ?"] * len(patterns))
    return sorted(r[0] for r in conn.execute(f"SELECT url FROM jobs WHERE {where}", patterns))


def test_identifying_parameters_are_kept(seed_job):
    conn = init_db()
    for n in ("aaa", "bbb"):
        _ready(conn, seed_job, f"https://jobs.example.com/viewjob?jk={n}", None, f"Acme {n}")
    assert _matches(conn, "https://jobs.example.com/viewjob?jk=aaa") == ["https://jobs.example.com/viewjob?jk=aaa"]
    assert _matches(conn, "https://jobs.example.com/viewjob?jk=zzz") == []


def test_tracking_parameters_and_subpages_still_match(seed_job):
    conn = init_db()
    _ready(conn, seed_job, "https://ats.example.com/jobs/1?jobSite=Board", None, "Acme Analytics")
    _ready(conn, seed_job, "https://ats.example.com/jobs/12", None, "Globex")
    assert _matches(conn, "https://ats.example.com/jobs/1") == ["https://ats.example.com/jobs/1?jobSite=Board"]
    assert _matches(conn, "https://ats.example.com/jobs/1/?utm_source=x") == [
        "https://ats.example.com/jobs/1?jobSite=Board"]


def test_acquire_job_uses_them():
    import inspect
    assert "_target_patterns(target_url)" in inspect.getsource(launcher.acquire_job)
