"""Fix 2: each letter names only its own company; job boards are never the employer."""

from applypilot.scoring.tailor import UNKNOWN_COMPANY_FIELD, display_company
from applypilot.scoring.validator import is_job_board, job_boards_named, validate_cover_letter

GOOD_BODY = (
    "Dear Hiring Team,\n\n" + ("I rebuilt the renewal pipeline for a mid-market book of business. " * 6)
    + "\n\n" + ("I ran discovery calls and closed the quarter at plan with a new process. " * 7)
    + "\n\n" + ("Your team sells analytics to operations leaders, a buyer I know well. " * 4)
    + "\n\n" + "I can walk you through the renewal playbook and the pipeline review.\n\nJordan Sample"
)


def test_job_boards_are_not_employers():
    for name in ("Indeed", "LinkedIn", "Glassdoor", "ZipRecruiter", "Google Jobs", "indeed.com",
                 "LinkedIn Corp"):
        assert is_job_board(name), name
    for name in ("Acme Analytics", "Globex", "Google", ""):
        assert not is_job_board(name), name


def test_display_company_drops_a_board_in_the_company_column():
    job = {"url": "https://www.indeed.com/viewjob?jk=1", "site": "indeed", "company": "Indeed"}
    assert display_company(job) == ""
    assert display_company(dict(job, company="Globex")) == "Globex"


def test_letter_naming_a_job_board_is_rejected():
    letter = GOOD_BODY.replace("Your team sells", "I am drawn to Indeed, which sells")
    result = validate_cover_letter(letter, company="")
    assert not result["passed"]
    assert any("job board" in e for e in result["errors"])


def test_board_name_allowed_when_it_is_the_real_employer():
    assert job_boards_named("I want to build Indeed's hiring tools.", company="Indeed") == []


def test_clean_letter_passes_board_check():
    assert job_boards_named(GOOD_BODY, company="") == []


def test_unknown_company_prompt_says_your_team_and_isolated(monkeypatch):
    from applypilot.scoring import cover_letter as cl

    calls = []

    class Stub:
        def chat(self, messages, **kw):
            calls.append(messages)
            return GOOD_BODY

    monkeypatch.setattr(cl, "get_client", lambda quality=False, **_kw: Stub())
    job_a = {"url": "https://www.indeed.com/viewjob?jk=a", "title": "Account Executive",
             "site": "indeed", "company": None, "full_description": "Sell analytics software."}
    job_b = {"url": "https://jobs.lever.co/globex/1", "title": "Account Executive",
             "site": "lever", "company": "Globex", "full_description": "Globex makes widgets."}
    cl.generate_cover_letter("RESUME", job_a, {"personal": {"full_name": "Jordan Sample"}})
    cl.generate_cover_letter("RESUME", job_b, {"personal": {"full_name": "Jordan Sample"}})

    first_user = calls[0][1]["content"]
    assert f"COMPANY: {UNKNOWN_COMPANY_FIELD}" in first_user
    assert "your team" in first_user
    # Isolation: the first call carries nothing from the second posting.
    assert "Globex" not in str(calls[0])
    assert "COMPANY: Globex" in calls[1][1]["content"]
    assert "Sell analytics software" not in str(calls[1])


def test_apply_prompt_never_names_the_job_board(tmp_path, monkeypatch):
    """The apply agent is told the employer, not the listing's source site."""
    from test_design_roles import _prompt_env

    from applypilot.apply.prompt import build_prompt
    _home, job = _prompt_env(tmp_path, monkeypatch)
    job = dict(job, site="indeed", company=None,
               application_url="https://www.indeed.com/viewjob?jk=9", url="https://www.indeed.com/viewjob?jk=9")
    text = build_prompt(job, "TAILORED", doc_format="docx")
    assert "Company: indeed" not in text
    assert "Company: unknown" in text
    named = build_prompt(dict(job, company="Globex"), "TAILORED", doc_format="docx")
    assert "Company: Globex" in named


def test_profile_urls_are_not_job_board_mentions():
    """The candidate's own LinkedIn profile link is not naming LinkedIn as employer."""
    header = "Jordan Sample | jordan@example.com | linkedin.com/in/jordansample"
    assert job_boards_named(header) == []
    assert job_boards_named("See https://www.linkedin.com/in/jordan-sample for more.") == []
    assert job_boards_named("I found this role on Indeed.") == ["indeed"]
