"""Fix 4: the resume header title is chosen by code, never by the model."""

import pytest

from applypilot.scoring.header_title import clean_posting_title, header_title
from applypilot.scoring.tailor import assemble_resume_text

PROFILE = {"personal": {"full_name": "Jordan Sample"},
           "experience": {"target_role": "Account Executive"}}
DATA = {"title": "Account Engineer", "summary": "S.", "skills": {"Sales": "Prospecting"},
        "experience": [], "projects": [], "education": "State College"}


@pytest.mark.parametrize(("raw", "clean"), [
    ("\U0001F680 Account Executive | Remote", "Account Executive"),
    ("Remote High-Ticket Closer (Inbound Leads Only) \u2013 $12K\u2013$15K Offer",
     "Remote High-Ticket Closer"),
    ("Account Executive - Acme Analytics", "Account Executive"),
    ("Sr. Account Executive, SMB!!", "Sr Account Executive SMB"),
    ("R&D Sales/Marketing Lead", "R&D Sales/Marketing Lead"),
])
def test_clean_posting_title(raw, clean):
    assert clean_posting_title(raw) == clean


def test_header_uses_posting_title_not_model_title():
    job = {"url": "https://example.com/1", "title": "Account Executive \u2b50"}
    text = assemble_resume_text(DATA, PROFILE, job, header_mode="posting")
    assert text.splitlines()[1] == "Account Executive"
    assert "Account Engineer" not in text


def test_header_profile_mode_is_fixed():
    profile = dict(PROFILE, experience={"resume_title": "Senior Account Executive",
                                        "target_role": "Sales"})
    for title in ("Closer", "Account Manager | Globex"):
        job = {"url": "https://example.com/x", "title": title}
        assert header_title(job, profile, "profile") == "Senior Account Executive"


def test_header_mode_from_settings(tmp_path, monkeypatch):
    from applypilot import config
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    (tmp_path / "settings.yaml").write_text("resume:\n  header_title: profile\n", encoding="utf-8")
    job = {"url": "https://example.com/1", "title": "Closer (Remote)"}
    assert header_title(job, PROFILE) == "Account Executive"


def test_invalid_mode_rejected():
    with pytest.raises(ValueError):
        header_title({"title": "X"}, PROFILE, "model")


def test_literal_escaped_emoji_removed():
    """Some scrapers store emoji as escape text; it must not reach the header."""
    assert clean_posting_title(r"B2B Account Executive! 🚀") == "B2B Account Executive"
    assert clean_posting_title(r"Closer \U0001F680 | Remote") == "Closer"
