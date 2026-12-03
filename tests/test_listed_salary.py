"""The review files show the pay a posting states, and the description that was used."""

from applypilot import pay
from applypilot.database import get_connection, init_db
from applypilot.scoring.red_flags import base_annual_pay
from applypilot.scoring.review_pack import build_applied_pack

FUNDED = "Acme raised $900 million. Backed by $900MM. Pay includes **bonus (OTE $64k - $71k).**"
DASH = "Deals run $11k to $12k. Annual OTE Salary$61,200—$72,300 USD"


def test_empty_field_is_read_from_the_description():
    shown = pay.listed_salary({"salary": None, "full_description": FUNDED})
    assert shown.startswith("$64k - $71k (OTE)") and "900" not in shown


def test_a_field_without_figures_is_wrong_and_ignored():
    shown = pay.listed_salary({"salary": "Full-time", "full_description": DASH})
    assert "$61,200 - $72,300" in shown and "$11k" not in shown and "Full-time" not in shown


def test_a_real_field_and_no_pay_at_all():
    assert pay.listed_salary({"salary": "USD50,000/yearly"}) == "USD50,000/yearly"
    assert pay.listed_salary({"salary": "Full-time", "full_description": "No figures here."}) == "not stated"


def test_the_pay_floor_reads_the_same_dash():
    assert base_annual_pay({"full_description": "Base salary $41,000—$52,000."}) == 52000


def test_the_applied_pack_shows_the_description_that_was_used(seed_job):
    init_db()
    conn = get_connection()
    seed_job(conn, url="https://example.com/s", state="applied", full_description="Rewritten later.")
    conn.execute("UPDATE jobs SET salary='Full-time', applied_description=?, "
                 "applied_at = strftime('%Y-%m-%dT%H:%M:%S+00:00','now')", (DASH,))
    conn.commit()
    text = build_applied_pack(conn)[0]
    assert "Deals run" in text and "Rewritten later." not in text
    assert "Listed salary: $61,200 - $72,300" in text
