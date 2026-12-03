"""Discovery must keep the employer name JobSpy reports."""

import pandas as pd


def _frame(company):
    return pd.DataFrame([{"job_url": "https://example.com/j/1", "title": "Account Executive",
                          "company": company, "location": "Remote", "site": "indeed",
                          "description": "Sell analytics software. " * 20}])


def test_company_is_stored_and_backfilled(tmp_db):
    from applypilot.discovery.jobspy import store_jobspy_results
    conn = tmp_db()
    store_jobspy_results(conn, _frame(float("nan")), "indeed")
    assert conn.execute("SELECT company FROM jobs").fetchone()[0] is None
    store_jobspy_results(conn, _frame("Acme Analytics"), "indeed")
    assert conn.execute("SELECT company FROM jobs").fetchone()[0] == "Acme Analytics"
    conn.execute("DELETE FROM jobs")
    conn.execute("DELETE FROM job_state_transitions")
    store_jobspy_results(conn, _frame("Globex"), "indeed")
    assert conn.execute("SELECT company FROM jobs").fetchone()[0] == "Globex"
