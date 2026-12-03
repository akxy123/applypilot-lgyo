"""Automatic model escalation (sonnet -> opus), capped per day, always logged.

Rules:
- Tailoring and cover letters start on the stage model (sonnet). When the
  review step (validation + judge) fails twice for the same job, the job is
  retried once with opus. If opus also fails, the job goes to manual review.
- The pre-submit check counts failures per job: the first regenerates the
  package normally, the second regenerates it once with opus; another
  failure sends the job to manual review. Failures that regeneration cannot
  fix (configuration, red flags) never trigger regeneration.
- Apply starts on sonnet. When the same failure (form step) repeats on a job,
  the job is retried once with opus; otherwise it goes to manual review.
- At most settings llm.opus_daily_cap escalations per local day (default 5);
  past the cap, failures go straight to manual review.
- Escalation stays on the user's Claude plan (claude-code provider only) and
  only ever moves up to opus, never below sonnet.

Every escalation is a row in the ``escalations`` table (stage, reason,
from/to model, outcome) and is summarized in ``applypilot status``.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

log = logging.getLogger(__name__)

ESCALATION_MODEL = "opus"
OUTCOMES = ("pending", "passed", "failed", "capped")


def daily_cap() -> int:
    from applypilot import settings
    value = (settings.load_settings().get("llm") or {}).get("opus_daily_cap")
    return 5 if value is None else max(0, int(value))


def available() -> bool:
    """Escalation only exists on the Claude plan provider."""
    from applypilot.llm import provider
    return provider() == "claude-code"


def used_today(conn) -> int:
    from applypilot.daily_cap import local_day_bounds_utc
    start, end = local_day_bounds_utc()
    row = conn.execute(
        "SELECT COUNT(*) FROM escalations WHERE ts >= ? AND ts < ? AND outcome != 'capped'",
        (start, end),
    ).fetchone()
    return int(row[0])


def can_escalate(conn) -> bool:
    return available() and used_today(conn) < daily_cap()


def record(conn, job_url: str, stage: str, reason: str, from_model: str,
           outcome: str = "pending", to_model: str = ESCALATION_MODEL) -> int:
    cur = conn.execute(
        "INSERT INTO escalations (ts, job_url, stage, reason, from_model, to_model, outcome) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (datetime.now(UTC).isoformat(), job_url, stage, (reason or "")[:500], from_model,
         to_model, outcome),
    )
    conn.commit()
    log.warning("Escalation %s for %s: %s -> %s (%s): %s", stage, job_url[:60], from_model,
                to_model, outcome, (reason or "")[:120])
    return int(cur.lastrowid)


def set_outcome(conn, escalation_id: int, outcome: str) -> None:
    if outcome not in OUTCOMES:
        raise ValueError(outcome)
    conn.execute("UPDATE escalations SET outcome = ? WHERE id = ?", (outcome, escalation_id))
    conn.commit()


def try_escalate(conn, job_url: str, stage: str, reason: str, from_model: str) -> int | None:
    """Start an escalation if the plan and the daily cap allow it.

    Returns the escalation id, or None when the job must go to manual review
    instead (the refusal is logged with outcome 'capped').
    """
    if from_model == ESCALATION_MODEL:
        return None  # already on opus: nothing higher on the plan
    if not can_escalate(conn):
        record(conn, job_url, stage, f"{reason} [opus cap {daily_cap()}/day reached or unavailable]",
               from_model, outcome="capped")
        return None
    return record(conn, job_url, stage, reason, from_model)


def send_to_manual_review(conn, job_url: str, stage: str, reason: str) -> None:
    """Park a job for the user: never auto-applied."""
    from applypilot.database import transition_state
    conn.execute(
        "UPDATE jobs SET red_flag_action = 'manual', red_flag_rule = ?, red_flag_detail = ? WHERE url = ?",
        (f"escalation_{stage}", (reason or "")[:300], job_url),
    )
    transition_state(conn, job_url, "manual_only", reason=f"{stage}: {reason}"[:200], force=True)
    conn.commit()
    log.warning("Manual review (%s): %s - %s", stage, job_url[:60], (reason or "")[:120])


def summary_today(conn) -> list[tuple[str, str, int]]:
    """(stage, outcome, count) for today's escalations."""
    from applypilot.daily_cap import local_day_bounds_utc
    start, end = local_day_bounds_utc()
    return [tuple(r) for r in conn.execute(
        "SELECT stage, outcome, COUNT(*) FROM escalations WHERE ts >= ? AND ts < ? "
        "GROUP BY stage, outcome ORDER BY stage, outcome", (start, end)).fetchall()]


def handle_apply_failure(conn, job_url: str, reason: str, model_used: str) -> str:
    """Decide what happens after a non-permanent apply failure.

    Returns "retry" (try again later on the same model), "escalate" (the
    next attempt runs on opus) or "manual" (parked for the user).
    The same failure reason twice in a row means the same form step keeps
    failing.
    """
    row = conn.execute("SELECT apply_error, apply_model FROM jobs WHERE url = ?", (job_url,)).fetchone()
    previous = (row[0] or "") if row else ""
    pending = conn.execute(
        "SELECT id FROM escalations WHERE job_url = ? AND stage = 'apply' AND outcome = 'pending' "
        "ORDER BY id DESC LIMIT 1", (job_url,)).fetchone()
    if model_used == ESCALATION_MODEL:
        if pending:
            set_outcome(conn, pending[0], "failed")
        send_to_manual_review(conn, job_url, "apply", f"failed on opus: {reason}")
        return "manual"
    if previous and previous == reason:
        esc_id = try_escalate(conn, job_url, "apply", f"repeated failure: {reason}", model_used)
        if esc_id is None:
            send_to_manual_review(conn, job_url, "apply", f"repeated failure: {reason}")
            return "manual"
        conn.execute("UPDATE jobs SET apply_model = ? WHERE url = ?", (ESCALATION_MODEL, job_url))
        conn.commit()
        return "escalate"
    return "retry"


def apply_succeeded(conn, job_url: str) -> None:
    """Close a pending apply escalation for this job as passed."""
    pending = conn.execute(
        "SELECT id FROM escalations WHERE job_url = ? AND stage = 'apply' AND outcome = 'pending' "
        "ORDER BY id DESC LIMIT 1", (job_url,)).fetchone()
    if pending:
        set_outcome(conn, pending[0], "passed")
