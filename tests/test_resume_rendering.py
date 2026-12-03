"""Fix 3: list values from the model render as text, never as a Python list."""

from applypilot.scoring.tailor import _as_text, assemble_resume_text

PROFILE = {"personal": {"full_name": "Jordan Sample", "email": "jordan@example.com",
                        "phone": "555-0100"}}


def _data(skills):
    return {
        "title": "Account Executive",
        "summary": "Closes mid-market deals.",
        "skills": skills,
        "experience": [{"header": "Account Executive at Acme Analytics",
                        "subtitle": ["Sales", "2021 - 2024"],
                        "bullets": ["Grew pipeline.", ["Ran", "demos"]]}],
        "projects": [],
        "education": [{"institution": "State College", "degree": ["BA", "Communications"]}],
    }


def _assert_clean(text: str):
    for bad in ("['", "']", '["', "[]", "{", "}", "None", "null"):
        assert bad not in text, (bad, text)


def test_skill_lists_are_joined():
    text = assemble_resume_text(_data({"Sales": ["Prospecting", "Negotiation"],
                                       "Tools": "Salesforce, HubSpot"}), PROFILE)
    assert "Sales: Prospecting, Negotiation" in text
    assert "Tools: Salesforce, HubSpot" in text
    _assert_clean(text)


def test_flat_and_jsonresume_skill_shapes():
    flat = assemble_resume_text(_data(["Prospecting", "Negotiation"]), PROFILE)
    assert "Prospecting, Negotiation" in flat
    jr = assemble_resume_text(_data([{"name": "Sales", "keywords": ["Prospecting", "CRM"]}]), PROFILE)
    assert "Sales: Prospecting, CRM" in jr
    _assert_clean(flat)
    _assert_clean(jr)


def test_nested_lists_elsewhere_are_joined():
    text = assemble_resume_text(_data({"Sales": ["Prospecting"]}), PROFILE)
    assert "Sales, 2021 - 2024" in text
    assert "- Ran, demos" in text
    assert "BA, Communications" in text
    _assert_clean(text)


def test_as_text_drops_none_and_null():
    assert _as_text(None) == ""
    assert _as_text(["A", None, "null", "B"]) == "A, B"


def test_no_trailing_periods_or_empty_projects(tmp_path, monkeypatch):
    from applypilot.scoring.skills_allowlist import enforce_allowlist, load_allowlist
    allowed, _ = load_allowlist({"skills_boundary": {"s": "Negotiation, Closing."}})
    assert list(allowed.values()) == ["Negotiation", "Closing"]
    assert enforce_allowlist({"Sales": "Closing."}, allowed)[0] == {"Sales": "Closing"}
    assert "PROJECTS" not in assemble_resume_text(_data({"Sales": ["Closing"]}), PROFILE)
