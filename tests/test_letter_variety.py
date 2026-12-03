"""Cover letters do not all open and close the same way."""

from applypilot import config
from applypilot.database import get_connection, init_db
from applypilot.scoring import cover_letter as cl
from applypilot.scoring.presubmit import check_package
from applypilot.scoring.validator import validate_cover_letter

PROFILE = {"personal": {"full_name": "Jordan Sample"}}


def letter(opening):
    return f"Dear Hiring Manager,\n\n{opening} More follows here.\n\nJordan Sample"


def test_the_first_sentence_is_found_after_the_salutation():
    assert cl.first_sentence(letter("Globex sells to clinics.")) == "Globex sells to clinics."


def test_a_repeated_opening_is_flagged_on_the_later_letter(seed_job, tmp_path):
    init_db()
    conn = get_connection()
    openings = {"a": "At Initech, I closed every target set for me.",
                "b": "At Initech, I closed every target set for me!",
                "c": "Globex clinics still book appointments by phone."}
    for day, (name, opening) in enumerate(openings.items(), 1):
        path = tmp_path / f"{name}_CL.txt"
        path.write_text(letter(opening), encoding="utf-8")
        seed_job(conn, url=f"https://example.com/{name}", cover_letter_path=str(path))
        conn.execute("UPDATE jobs SET cover_letter_at=? WHERE url=?",
                     (f"2030-01-0{day}T00:00:00", f"https://example.com/{name}"))
    conn.commit()

    def flagged(name):
        job = dict(conn.execute("SELECT * FROM jobs WHERE url=?", (f"https://example.com/{name}",)).fetchone())
        return any(r.startswith("opening:") for r in check_package(conn, job, PROFILE, "", {}).reasons)

    assert [flagged(n) for n in "abc"] == [False, True, False]


def test_the_stock_close_is_rejected_and_not_asked_for():
    result = validate_cover_letter(letter("I can break down the plan for you."))
    assert any("i can break down" in e for e in result["errors"])
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    text = cl._build_cover_letter_prompt(PROFILE)
    assert "NEVER \"I can break down" in text and "Start with the work" not in text


def test_an_initial_does_not_end_the_sentence():
    opening = "At J. Sample Studio Inc. Design, I rebuilt the booking flow."
    assert cl.first_sentence(letter(opening)) == opening
    other = letter("At J. Placeholder Labs, I ran the support desk.")
    assert cl.repeated_opening(other, [opening]) is None
