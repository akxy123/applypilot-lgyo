"""Daily cap: at most N tailored packages and N live submissions per day.

N is settings llm.daily_cap (default 15). A "day" is the calendar day in the
user's local time zone. Dry runs never count; only live submissions do.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def cap() -> int:
    from applypilot import settings
    value = (settings.load_settings().get("llm") or {}).get("daily_cap")
    return 15 if value is None else max(0, int(value))


def local_day_bounds_utc(now: datetime | None = None) -> tuple[str, str]:
    """[start, end) of the local calendar day containing ``now``, as UTC ISO strings."""
    local_now = (now or datetime.now(UTC)).astimezone()
    start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return start.astimezone(UTC).isoformat(), end.astimezone(UTC).isoformat()


def _count(conn, column: str, extra: str = "", now: datetime | None = None) -> int:
    start, end = local_day_bounds_utc(now)
    row = conn.execute(
        f"SELECT COUNT(*) FROM jobs WHERE {column} >= ? AND {column} < ? {extra}",  # column is an internal name, never user input
        (start, end),
    ).fetchone()
    return int(row[0])


def packages_today(conn, now: datetime | None = None) -> int:
    """Tailored packages created today (approved tailored resumes)."""
    return _count(conn, "tailored_at", "AND tailored_resume_path IS NOT NULL", now)


def submissions_today(conn, now: datetime | None = None) -> int:
    """Live submissions today. Dry runs never set applied_at."""
    return _count(conn, "applied_at", "AND apply_status = 'applied'", now)


def packages_remaining(conn, now: datetime | None = None) -> int:
    return max(0, cap() - packages_today(conn, now))


def submissions_remaining(conn, now: datetime | None = None) -> int:
    return max(0, cap() - submissions_today(conn, now))
