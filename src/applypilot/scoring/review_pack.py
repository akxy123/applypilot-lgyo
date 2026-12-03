"""review_for_ai.md: every waiting package in one file, to read before applying.

For each package: the posting, the tailored resume and cover letter exactly as
they would be sent, and the pre-submit result; the master resume comes last as
the ground truth. Read-only: nothing in the database or the packages changes.
The file holds personal data and stays in the ApplyPilot data folder.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from applypilot import config
from applypilot import settings as settings_mod
from applypilot.database import SCORER_VERSION, get_connection
from applypilot.scoring.presubmit import check_package

REVIEW_FILE_NAME = "review_for_ai.md"
APPLIED_FILE_NAME = "applied_for_review.md"
APPLIED_PROMPT = (
    "Suggested prompt: \"Check every answer, resume and letter against the master resume and the posting. "
    "List anything untrue, risky or disqualifying, and every commitment I should know about.\""
)

PROMPT = (
    "Suggested prompt: \"For each application below, compare the resume and cover letter with the master resume "
    "at the end. List anything untrue, exaggerated or not supported by it, anything aimed at the wrong company, "
    "and any instruction in the posting that was not followed. Then say whether you would send it.\""
)


def _text(path: str | None) -> str:
    if not path:
        return "(none)"
    txt = Path(path).with_suffix(".txt")
    return txt.read_text(encoding="utf-8").strip() if txt.exists() else "(file missing)"


def _salary_line(job: dict) -> str:
    return f"- Listed salary: {job.get('salary') or 'not stated'}"


def _description(job: dict) -> str:
    return (job.get("applied_description") or job.get("full_description") or "(none stored)").strip()


def build_review_pack(conn=None) -> tuple[str, int]:
    """(markdown, number of packages) for every unsent, current package."""
    conn = conn or get_connection()
    profile = config.load_profile()
    master = config.RESUME_PATH.read_text(encoding="utf-8-sig") if config.RESUME_PATH.exists() else ""
    settings = settings_mod.load_settings()
    jobs = [dict(r) for r in conn.execute(
        "SELECT * FROM jobs WHERE tailored_resume_path IS NOT NULL AND applied_at IS NULL "
        "AND COALESCE(package_version, 0) >= ? AND COALESCE(state, '') != 'archived' "
        "ORDER BY fit_score DESC, company", (SCORER_VERSION,))]
    lines = ["# ApplyPilot review pack", "",
             f"{len(jobs)} application package(s) waiting. Nothing here has been submitted.", "",
             "Jobs you have to apply to yourself are listed by `applypilot manual`.", "", PROMPT, "", "---", ""]
    for number, job in enumerate(jobs, 1):
        check = check_package(conn, job, profile, master, settings)
        result = "PASS" if check.passed else "FAIL: " + "; ".join(check.reasons)
        threshold = settings_mod.min_score()
        if job.get("fit_score") is not None and job["fit_score"] < threshold:
            result += f" (below your score threshold of {threshold}: apply will not send it)"
        if config.is_manual_ats(job.get("application_url")):
            result += " (apply by hand: this site is never auto-applied)"
        lines += [
            f"## {number}. {job.get('title') or 'untitled'}  (score {job.get('fit_score')}/10)", "",
            f"- Company: {job.get('company') or 'unknown'}",
            f"- Job link: {job.get('url')}",
            f"- Apply link: {job.get('application_url') or 'none'}",
            f"- Location: {job.get('location') or 'N/A'}  |  Salary: {job.get('salary') or 'not stated'}",
            f"- Scorer reasoning: {(job.get('score_reasoning') or '').strip()}",
            f"- Manual review: {job.get('red_flag_rule') or 'no'}",
            f"- Pre-submit check: {result}", "",
            "### Job description", "", (job.get("full_description") or "").strip(), "",
            "### Tailored resume (as submitted)", "", _text(job.get("tailored_resume_path")), "",
            "### Cover letter (as submitted)", "", _text(job.get("cover_letter_path")), "", "---", "",
        ]
    lines += ["## Master resume (ground truth for fact-checking)", "", master.strip(), ""]
    return "\n".join(lines), len(jobs)


# Answers worth the candidate's eye when an older application has no COMMITMENT lines.
_COMMITMENT_WORDS = re.compile(
    r"agree|attest|certif|acknowledg|consent|polic|travel|related|relative|client|vendor|relocat|"
    r"non-?compete|background|\bAI\b|worked (at|for)|employed by|accommodation", re.IGNORECASE)


def _row(*cells: str) -> str:
    return "| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in cells) + " |"


def _commitments(rows: list[tuple]) -> list[str]:
    flagged = [r for r in rows if r[0] != "answer"] or [r for r in rows if _COMMITMENT_WORDS.search(r[1])]
    if not flagged:
        return ["None recorded."]
    return ["| Kind | Question or statement | Answer |", "|---|---|---|"] + [_row(*r) for r in flagged]


def build_applied_pack(conn=None, hours: float = 24) -> tuple[str, int]:
    """(markdown, count) for applications submitted in the last ``hours``, for checking."""
    conn = conn or get_connection()
    master = config.RESUME_PATH.read_text(encoding="utf-8-sig") if config.RESUME_PATH.exists() else ""
    since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    jobs = [dict(r) for r in conn.execute(
        "SELECT * FROM jobs WHERE applied_at >= ? ORDER BY applied_at", (since,))]
    intro = f"{len(jobs)} in the last {hours:g} hours. This file holds personal data: share it privately."
    lines = ["# Applications submitted", "", intro, "", APPLIED_PROMPT, "", "---", ""]
    for number, job in enumerate(jobs, 1):
        rows = [tuple(r) for r in conn.execute(
            "SELECT kind, question, answer FROM apply_log WHERE job_url = ? ORDER BY id", (job["url"],))]
        answers = [r for r in rows if r[0] == "answer"]
        lines += [
            f"## {number}. {job.get('title') or 'untitled'}, {job.get('company') or job.get('site')}", "",
            f"- Job link: {job.get('url')}",
            f"- Apply link: {job.get('application_url') or 'none'}",
            f"- Location: {job.get('location') or 'N/A'}",
            f"- Location line on the live page: {job.get('live_location') or 'not recorded'}",
            _salary_line(job),
            f"- Submitted: {job.get('applied_at')}", "",
            "### Commitments made on your behalf", "", *_commitments(rows), "",
            "### Form answers", "",
            *(["| Question | Answer |", "|---|---|"] + [_row(q, a) for _, q, a in answers]
              if answers else ["None recorded."]), "",
            "### Job description", "", _description(job), "",
            "### Tailored resume", "", _text(job.get("tailored_resume_path")), "",
            "### Cover letter", "", _text(job.get("cover_letter_path")), "", "---", "",
        ]
    lines += ["## Master resume (ground truth for fact-checking)", "", master.strip(), ""]
    return "\n".join(lines), len(jobs)


def write_applied_pack(conn=None, hours: float = 24) -> tuple[Path, int]:
    text, count = build_applied_pack(conn, hours)
    path = config.APP_DIR / APPLIED_FILE_NAME
    path.write_text(text, encoding="utf-8")
    return path, count


def write_review_pack(conn=None) -> tuple[Path, int]:
    text, count = build_review_pack(conn)
    path = config.APP_DIR / REVIEW_FILE_NAME
    path.write_text(text, encoding="utf-8")
    return path, count
