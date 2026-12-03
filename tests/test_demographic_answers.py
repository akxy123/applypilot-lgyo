"""Forms get the user's real demographic answers, not an automatic "decline"."""

from applypilot import config
from applypilot.apply import prompt
from applypilot.database import get_connection, init_db, store_qa
from applypilot.wizard import init as wizard

DECLINES = ("Decline to self-identify", "I DON'T WISH TO ANSWER", "I choose not to self-identify at this time",
            "Prefer not to say", "Choose not to disclose", "I DO NOT WANT TO ANSWER")
ANSWERS = ("Female", "I am not a protected veteran", "No, I do not have a disability", "No, not Hispanic or Latino")


def test_decline_wording_is_recognised_and_real_answers_are_not():
    assert all(prompt._is_decline_answer(text) for text in DECLINES)
    assert not any(prompt._is_decline_answer(text) for text in ANSWERS)


def test_profile_answers_are_used_and_nothing_is_made_up():
    lines = "\n".join(prompt._eeo_lines({"gender": "Female", "race_ethnicity": "Decline to self-identify"}))
    assert "Gender: Female" in lines
    assert "Race/Ethnicity: no answer on file" in lines
    assert "Veteran: no answer on file" in lines and "Disability: no answer on file" in lines
    assert "Decline" not in lines and "wish to answer" not in lines
    assert "NEVER choose" in prompt._eeo_rule()


def test_remembered_declines_are_not_offered_again():
    init_db()
    store_qa("Gender", "I DON'T WISH TO ANSWER", source="agent", field_type="radio")
    store_qa("Are you authorized to work?", "Yes", source="agent", field_type="radio")
    get_connection().commit()
    section = prompt._build_qa_section()
    assert "authorized to work" in section and "WISH TO ANSWER" not in section


def test_the_setting_allows_declining_again():
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    (config.APP_DIR / "settings.yaml").write_text("apply:\n  decline_demographics: true\n", encoding="utf-8")
    assert "Gender: Decline to self-identify" in prompt._eeo_lines({})
    assert "NEVER choose" not in prompt._eeo_rule()


def test_setup_asks_instead_of_filling_in_decline(monkeypatch):
    monkeypatch.setattr(wizard.Prompt, "ask", lambda question, default="": "Female" if question == "Gender" else default)
    answers = wizard._ask_demographics()
    assert answers["gender"] == "Female" and answers["veteran_status"] == ""
