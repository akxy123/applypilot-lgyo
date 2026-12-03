"""Fix 10: design-role support (off by default), Ashby routing, own resume file."""

import json

import pytest

from applypilot.scoring import design_roles as dr

ON = {"design": {"enabled": True, "require_portfolio": True,
                 "title_include": ["designer", "ux"], "title_exclude": ["graphic"],
                 "seniority_include": [], "seniority_exclude": ["intern", "director"]}}
PROFILE = {
    "personal": {"full_name": "Jordan Sample", "email": "jordan@example.com", "phone": "555-0100",
                 "portfolio_url": "https://jordansample.example.com", "portfolio_password": "pw-1234"},
    "experience": {"years_of_experience_total": "4"},
    "case_studies": [
        {"title": "Checkout Redesign", "summary": "Rebuilt an ecommerce checkout flow for mobile shoppers.",
         "keywords": ["ecommerce", "checkout", "mobile"]},
        {"title": "Clinic Scheduling", "summary": "Patient scheduling for healthcare clinics.",
         "keywords": ["healthcare", "scheduling", "patients"]},
    ],
}


@pytest.fixture
def app_dir(tmp_path, monkeypatch):
    from applypilot import config
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    return tmp_path


def test_off_by_default(app_dir):
    assert not dr.is_design_role({"title": "Product Designer"})
    assert dr.seniority_skip_reason({"title": "Design Intern"}) is None


def test_title_and_seniority_lists():
    assert dr.is_design_role({"title": "Senior Product Designer"}, ON)
    assert not dr.is_design_role({"title": "Graphic Designer"}, ON)
    assert not dr.is_design_role({"title": "Account Executive"}, ON)
    assert "intern" in dr.seniority_skip_reason({"title": "UX Designer Intern"}, ON)
    only_senior = {"design": dict(ON["design"], seniority_include=["senior", "lead"])}
    assert dr.seniority_skip_reason({"title": "Junior Product Designer"}, only_senior)
    assert dr.seniority_skip_reason({"title": "Senior Product Designer"}, only_senior) is None
    assert dr.seniority_skip_reason({"title": "Product Designer"}, only_senior) is None


def test_best_case_study_and_citation_check():
    job = {"title": "Product Designer", "full_description": "Own the mobile checkout for our ecommerce app."}
    study = dr.best_case_study(job, PROFILE)
    assert study["title"] == "Checkout Redesign"
    assert dr.case_study_errors("I led the Checkout Redesign.", study, PROFILE) == []
    assert dr.case_study_errors("I led a redesign.", study, PROFILE)
    assert any("second case study" in e for e in
               dr.case_study_errors("Checkout Redesign and Clinic Scheduling.", study, PROFILE))
    assert dr.best_case_study(job, {"case_studies": []}) is None


def test_resume_header_gets_portfolio_for_design_roles(app_dir):
    from applypilot.scoring.tailor import assemble_resume_text
    (app_dir / "settings.yaml").write_text("design: {enabled: true}\n", encoding="utf-8")
    data = {"summary": "S.", "skills": {}, "experience": [], "projects": [], "education": ""}
    design = assemble_resume_text(data, PROFILE, {"url": "u", "title": "Product Designer"})
    sales = assemble_resume_text(data, PROFILE, {"url": "u", "title": "Account Executive"})
    assert "https://jordansample.example.com" in design.splitlines()[2]
    assert "jordansample.example.com" not in sales


def test_cover_letter_cites_case_study(tmp_db, app_dir, monkeypatch):
    tmp_db()
    from applypilot.scoring import cover_letter as cl
    (app_dir / "settings.yaml").write_text("design: {enabled: true}\n", encoding="utf-8")
    seen = []

    class Stub:
        def chat(self, messages, **kw):
            seen.append(messages[1]["content"])
            return "Dear Hiring Manager,\n\nNo case study here.\n\nJordan Sample"

    monkeypatch.setattr(cl, "get_client", lambda quality=False, **_kw: Stub())
    job = {"url": "u", "title": "Product Designer", "company": "Globex",
           "full_description": "Mobile checkout for ecommerce."}
    _letter, validation = cl.generate_cover_letter("RESUME", job, PROFILE, max_retries=0)
    assert "CASE STUDY: cite exactly this one" in seen[0]
    assert "Checkout Redesign" in seen[0] and "Clinic Scheduling" not in seen[0]
    assert any("Checkout Redesign" in e for e in validation["errors"])


def test_design_seniority_skip_and_ashby_manual(app_dir):
    from applypilot.scoring import red_flags as rf
    (app_dir / "settings.yaml").write_text("design: {enabled: true}\n", encoding="utf-8")
    rules = rf.load_rules()
    base = {"url": "https://example.com/1", "company": "Globex",
            "full_description": "Base salary $90,000 per year.",
            "application_url": "https://jobs.lever.co/globex/1"}
    v = rf.evaluate(dict(base, title="Product Design Intern"), rules, profile=PROFILE, excluded_titles=[])
    assert v[:2] == ("skip", "design_seniority")
    ashby = dict(base, title="Account Executive", application_url="https://jobs.ashbyhq.com/globex/1")
    assert rf.evaluate(ashby, rules, profile=PROFILE, excluded_titles=[])[:2] == ("manual", "unsupported_ats")


def _prompt_env(tmp_path, monkeypatch, settings_yaml=""):
    from applypilot import config, database
    from applypilot.apply import prompt as prompt_module
    home = tmp_path / "home"
    home.mkdir()
    (home / "profile.json").write_text(json.dumps(dict(
        PROFILE, work_authorization={}, availability={"earliest_start_date": "Immediately"},
        compensation={"salary_expectation": "60000", "salary_currency": "USD"}, eeo_voluntary={},
        skills_boundary={}, resume_facts={}, files={})), encoding="utf-8")
    (home / "searches.yaml").write_text("queries: []\n", encoding="utf-8")
    (home / "resume.txt").write_text("Jordan Sample\nMASTER RESUME TEXT", encoding="utf-8")
    (home / "own_resume.pdf").write_bytes(b"%PDF-own")
    (home / "settings.yaml").write_text(settings_yaml, encoding="utf-8")
    for name, path in (("APP_DIR", home), ("PROFILE_PATH", home / "profile.json"),
                       ("SEARCH_CONFIG_PATH", home / "searches.yaml"),
                       ("RESUME_PATH", home / "resume.txt"), ("RESUME_PDF_PATH", home / "resume.pdf"),
                       ("APPLY_WORKER_DIR", home / "apply-workers")):
        monkeypatch.setattr(config, name, path)
    monkeypatch.setattr(prompt_module, "get_all_qa", lambda **_kw: [])
    monkeypatch.setattr(database, "get_accounts_for_prompt", dict)
    tailored = home / "Jordan_Sample_Product_Designer_abc.txt"
    tailored.write_text("TAILORED TEXT", encoding="utf-8")
    tailored.with_suffix(".docx").write_bytes(b"docx")
    return home, {"url": "https://example.com/1", "title": "Product Designer", "site": "lever",
                  "company": "Globex", "application_url": "https://jobs.lever.co/globex/1",
                  "fit_score": 9, "tailored_resume_path": str(tailored.with_suffix(".docx")),
                  "cover_letter_path": None}


def test_apply_prompt_portfolio_fields(tmp_path, monkeypatch):
    from applypilot.apply.prompt import build_prompt
    _home, job = _prompt_env(tmp_path, monkeypatch, "design: {enabled: true}\n")
    text = build_prompt(job, "TAILORED TEXT", doc_format="docx")
    assert "== PORTFOLIO (design role) ==" in text
    assert "https://jordansample.example.com in every Portfolio, Website" in text
    assert "pw-1234" in text


def test_apply_uploads_own_resume_file(tmp_path, monkeypatch):
    from applypilot.apply.prompt import build_prompt
    home, job = _prompt_env(tmp_path, monkeypatch,
                            "apply:\n  resume_upload: file\n  resume_file: " + str(home_pdf(tmp_path)) + "\n")
    text = build_prompt(job, "TAILORED TEXT", doc_format="docx", worker_id=1)
    upload = home / "apply-workers" / "worker-1" / "Jordan_Sample_Resume.pdf"
    assert upload.read_bytes() == b"%PDF-own"
    assert "Resume PDF (upload this)" in text
    assert "MASTER RESUME TEXT" in text and "TAILORED TEXT" not in text.split("== COVER LETTER")[0]


def home_pdf(tmp_path):
    return tmp_path / "home" / "own_resume.pdf"


def test_apply_default_uploads_generated(tmp_path, monkeypatch):
    from applypilot.apply.prompt import build_prompt
    home, job = _prompt_env(tmp_path, monkeypatch)
    text = build_prompt(job, "TAILORED TEXT", doc_format="docx", worker_id=2)
    assert (home / "apply-workers" / "worker-2" / "Jordan_Sample_Resume.docx").read_bytes() == b"docx"
    assert "PORTFOLIO" not in text
