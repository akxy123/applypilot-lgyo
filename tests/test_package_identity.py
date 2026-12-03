"""Fix 1: generated packages are keyed by posting ID, never by title.

Two postings that share a title must never share a resume or cover letter.
"""

from applypilot.scoring.package_id import package_prefix, path_owned_by_other_job, posting_id

JOB_A = {"url": "https://boards.greenhouse.io/acmeanalytics/jobs/101",
         "title": "Account Executive", "site": "greenhouse"}
JOB_B = {"url": "https://jobs.lever.co/globex/7f3c",
         "title": "Account Executive", "site": "lever"}


def test_same_title_different_postings_get_different_prefixes():
    assert package_prefix(JOB_A, "Jordan", "Sample") != package_prefix(JOB_B, "Jordan", "Sample")
    assert package_prefix(JOB_A) != package_prefix(JOB_B)


def test_prefix_is_stable_and_ends_with_posting_id():
    p1 = package_prefix(JOB_A, "Jordan", "Sample")
    assert p1 == package_prefix(dict(JOB_A), "Jordan", "Sample")
    assert p1.endswith(posting_id(JOB_A))
    assert p1.startswith("Jordan_Sample_Account_Executive_")


def test_title_only_never_identifies_a_package():
    """Same title, different URL -> different ID; same URL, other title -> same ID."""
    renamed = dict(JOB_A, title="Senior Account Executive")
    assert posting_id(renamed) == posting_id(JOB_A)
    assert posting_id(JOB_B) != posting_id(JOB_A)


def test_tailor_and_cover_use_posting_id(monkeypatch, tmp_path):
    """Both generators write files carrying the posting ID."""
    from applypilot.scoring import cover_letter as cl
    from applypilot.scoring import tailor

    profile = {"personal": {"full_name": "Jordan Sample"}}
    monkeypatch.setattr(tailor, "TAILORED_DIR", tmp_path)
    monkeypatch.setattr(tailor, "tailor_resume",
                        lambda r, j, p: ("RESUME", {"status": "failed_validation", "attempts": 1}))
    monkeypatch.setattr(cl, "COVER_LETTER_DIR", tmp_path)
    monkeypatch.setattr(cl, "generate_cover_letter",
                        lambda r, j, p: ("Dear team,", {"passed": False, "errors": ["x"], "warnings": []}))

    tailor._tailor_one_job(JOB_A, "RESUME", profile)
    tailor._tailor_one_job(JOB_B, "RESUME", profile)
    cl._cover_one_job(JOB_A, "RESUME", profile)
    cl._cover_one_job(JOB_B, "RESUME", profile)

    names = sorted(p.name for p in tmp_path.iterdir())
    assert any(posting_id(JOB_A) in n for n in names)
    assert any(posting_id(JOB_B) in n for n in names)
    resumes = [n for n in names if n.endswith(".txt") and "_JOB" not in n and "_CL" not in n]
    assert len(resumes) == 2, names


def test_shared_path_is_detected(tmp_db, seed_job):
    conn = tmp_db()
    seed_job(conn, url_suffix="a", tailored_resume_path="C:/out/Jordan_Account_Executive.docx",
             cover_letter_path=None)
    seed_job(conn, url_suffix="b", tailored_resume_path=None, cover_letter_path=None)
    other = path_owned_by_other_job(conn, "https://example.com/job/b",
                                    "C:/out/Jordan_Account_Executive.txt")
    assert other == "https://example.com/job/a"
    assert path_owned_by_other_job(conn, "https://example.com/job/a",
                                   "C:/out/Jordan_Account_Executive.docx") is None


def test_mark_results_refuse_a_shared_package(tmp_db, seed_job):
    from applypilot.scoring.cover_letter import _mark_cover_result
    from applypilot.scoring.tailor import _mark_tailor_result

    conn = tmp_db()
    seed_job(conn, url_suffix="a", tailored_resume_path="C:/out/AE.docx",
             cover_letter_path="C:/out/AE_CL.docx")
    seed_job(conn, url_suffix="b", tailored_resume_path=None, cover_letter_path=None)
    b = "https://example.com/job/b"

    _mark_tailor_result(conn, b, "approved", "C:/out/AE.docx", attempts=1)
    _mark_cover_result(conn, b, "C:/out/AE_CL.docx")
    row = conn.execute("SELECT tailored_resume_path, cover_letter_path FROM jobs WHERE url=?",
                       (b,)).fetchone()
    assert row[0] is None and row[1] is None
