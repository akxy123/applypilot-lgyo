"""Pay questions use the candidate's preference, and nothing is invented without one."""

from applypilot import pay
from applypilot.apply import prompt
from applypilot.database import get_connection, init_db, store_qa
from applypilot.scoring.red_flags import evaluate, load_rules


def profile(**comp):
    return {"personal": {}, "work_authorization": {}, "compensation": comp}


def test_blank_and_placeholder_values_mean_no_preference():
    assert pay.amount("n/a") is None and pay.amount("") is None
    assert pay.amount("$85k") == 85000 and pay.amount("85,000") == 85000
    section = prompt._build_salary_section(profile(salary_expectation="n/a", salary_currency="n/a"))
    assert '"Negotiable"' in section and "midpoint" in section and "n/a" not in section


def test_a_preference_is_always_used():
    section = prompt._build_salary_section(profile(target_base="90000", target_ote="150000"))
    assert "90,000" in section and "150,000" in section and "ALWAYS" in section
    assert "Negotiable" not in section


def test_the_floor_filters_on_the_top_of_the_base_range():
    job = {"url": "u", "title": "Account Executive", "company": "Acme",
           "full_description": "Base salary $60,000 - $70,000. OTE $150,000."}
    assert evaluate(job, load_rules(), profile=profile(floor_base="80000"))[1] == "pay_floor"
    for fine in (profile(floor_base="70000"), profile()):
        verdict = evaluate(job, load_rules(), profile=fine)
        assert verdict is None or verdict[1] != "pay_floor"


def test_pay_answers_given_earlier_by_an_agent_are_not_reused():
    init_db()
    store_qa("What are your salary expectations?", "$99,000", source="agent")
    store_qa("Are you authorized to work?", "Yes", source="agent")
    get_connection().commit()
    section = prompt._build_qa_section()
    assert "authorized" in section and "99,000" not in section
