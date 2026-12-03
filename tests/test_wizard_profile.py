"""A profile written by `applypilot init` works with the rest of ApplyPilot."""

import pytest
from test_prompt_doc_format import _build_job, _make_resume, _mock_db_calls, _setup_paths

ANSWERS = {
    "Full name": "Jordan Sample", "Email address": "jordan@example.com", "Phone number": "555-0100",
    "City": "Austin", "Country": "United States", "State or province": "TX",
    "Years of professional experience": "5", "Current/most recent job title": "Product Designer",
    "Expected annual salary (number)": "110000", "Currency": "USD",
}


@pytest.fixture
def profile(tmp_path, monkeypatch):
    from applypilot.wizard import init as wizard

    app_dir = _setup_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(wizard, "PROFILE_PATH", app_dir / "profile.json")
    monkeypatch.setattr(wizard.Prompt, "ask",
                        lambda text, *a, **k: next((v for key, v in ANSWERS.items() if text.startswith(key)),
                                                   k.get("default", "")))
    monkeypatch.setattr(wizard.Confirm, "ask", lambda text, *a, **k: "authorized" in text)
    return wizard._setup_profile()


def test_wizard_profile_builds_an_apply_prompt(profile, tmp_path, monkeypatch):
    from applypilot.apply.prompt import build_prompt
    _mock_db_calls(monkeypatch)
    resume = _make_resume(tmp_path, "docx")
    prompt = build_prompt(_build_job(resume), resume.read_text(encoding="utf-8"), doc_format="docx")
    assert "Jordan Sample" in prompt


def test_wizard_uses_the_keys_the_pipeline_reads(profile):
    assert profile["work_authorization"]["legally_authorized_to_work"] == "Yes"
    assert profile["work_authorization"]["require_sponsorship"] == "No"
    assert profile["experience"]["current_job_title"] == "Product Designer"
    assert profile["personal"]["preferred_name"] == "Jordan"
    assert "race_ethnicity" in profile["eeo_voluntary"]
