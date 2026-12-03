"""Fix 5: tailored skills come only from the allowlist; the model may not add any."""

import json
import logging

import pytest

from applypilot.scoring import skills_allowlist as sa


@pytest.fixture
def app_dir(tmp_path, monkeypatch):
    from applypilot import config
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    return tmp_path


def _write(app_dir, payload):
    (app_dir / sa.ALLOWLIST_FILE_NAME).write_text(json.dumps(payload), encoding="utf-8")


def test_enforce_keeps_order_and_drops_additions(app_dir):
    _write(app_dir, {"skills": {"Sales": ["Prospecting", "Negotiation"], "Tools": ["Salesforce"]}})
    allowed, source = sa.load_allowlist({})
    assert source == "file"
    kept, dropped = sa.enforce_allowlist(
        {"Sales": "negotiation, Prospecting, Cold Calling",
         "Tools": ["Salesforce", "Gong", "Kubernetes"]}, allowed)
    assert kept == {"Sales": "Negotiation, Prospecting", "Tools": "Salesforce"}
    assert dropped == ["Cold Calling", "Gong", "Kubernetes"]


def test_empty_categories_removed_and_list_input(app_dir):
    _write(app_dir, {"skills": ["HubSpot"]})
    allowed, _ = sa.load_allowlist({})
    kept, dropped = sa.enforce_allowlist(["Tableau", "hubspot"], allowed)
    assert kept == {"Skills": "HubSpot"}
    assert dropped == ["Tableau"]


def test_profile_boundary_fallback_and_none(app_dir):
    allowed, source = sa.load_allowlist({"skills_boundary": {"tools": ["Excel"]}})
    assert source == "profile" and list(allowed.values()) == ["Excel"]
    allowed, source = sa.load_allowlist({})
    assert source == "none" and allowed == {}
    assert sa.enforce_allowlist({"Tools": "Excel"}, allowed) == ({}, ["Excel"])


def test_tailor_resume_drops_and_logs_unlisted_skills(tmp_db, app_dir, monkeypatch, caplog):
    tmp_db()
    from applypilot.scoring import tailor

    _write(app_dir, {"skills": {"Sales": ["Prospecting", "Negotiation"]}})
    model_json = json.dumps({
        "title": "x", "summary": "Closes deals.",
        "skills": {"Sales": ["Negotiation", "Prospecting", "Gong"], "Cloud": "AWS"},
        "experience": [], "projects": [], "education": "State College",
    })

    class Stub:
        def chat(self, messages, **kw):
            return model_json

    monkeypatch.setattr(tailor, "get_client", lambda quality=False, **_kw: Stub())
    job = {"url": "https://example.com/1", "title": "Account Executive", "site": "lever",
           "company": "Globex", "full_description": "Needs Gong and AWS."}
    with caplog.at_level(logging.INFO, logger="applypilot.scoring.tailor"):
        text, report = tailor.tailor_resume("Jordan Sample\nRESUME", job,
                                            {"personal": {"full_name": "Jordan Sample"}})
    assert "Sales: Negotiation, Prospecting" in text
    assert "Gong" not in text and "AWS" not in text and "Cloud:" not in text
    assert report["skills_dropped"] == ["Gong", "AWS"]
    assert "not on the allowlist" in caplog.text


def test_prompt_lists_only_allowlist(app_dir):
    from applypilot.scoring.tailor import _build_tailor_prompt
    _write(app_dir, {"skills": ["Prospecting"]})
    prompt = _build_tailor_prompt({"skills_boundary": {"tools": ["Excel"]}})
    assert "Prospecting" in prompt
    assert "never add a skill" in prompt


def test_prompt_no_longer_invites_added_tools(app_dir):
    from applypilot.scoring.tailor import _build_tailor_prompt
    prompt = _build_tailor_prompt({})
    assert "MAY add" not in prompt


def test_cover_letter_prompt_uses_allowlist(app_dir):
    from applypilot.scoring.cover_letter import _build_cover_letter_prompt
    _write(app_dir, {"skills": ["HubSpot"]})
    prompt = _build_cover_letter_prompt({"personal": {"full_name": "Jordan Sample"},
                                         "skills_boundary": {"tools": ["Excel"]}})
    assert "real tools are ONLY: HubSpot." in prompt


def test_no_allowlist_stops_before_any_model_call(app_dir, monkeypatch):
    from applypilot.scoring import tailor

    def boom(quality=False, **_kw):
        class C:
            def chat(self, *a, **k):
                raise AssertionError("model called without an allowlist")
        return C()

    monkeypatch.setattr(tailor, "get_client", boom)
    _text, report = tailor.tailor_resume("RESUME", {"url": "u", "title": "AE"}, {})
    assert report["status"] == "failed_validation"
    assert "No skills allowlist" in report["validator"]["errors"][0]


def test_judge_prompt_allows_zero_fabrication(app_dir):
    from applypilot.scoring.tailor import _build_judge_prompt
    prompt = _build_judge_prompt({})
    assert "minor stretches" not in prompt.lower()
    assert "MINOR STRETCH" not in prompt
    assert "ZERO FABRICATION" in prompt
