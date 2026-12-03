"""`applypilot manual`: the jobs you have to apply to yourself.

Everything apply will never send on its own: manual-review rules, sites that
need their own account (Workday), postings that ask for email, a form or
custom answers, apply attempts that hit a login wall or asked for help, and
packages with no application link. Read-only.
"""

from __future__ import annotations

from pathlib import Path

from applypilot import config
from applypilot import settings as settings_mod
from applypilot.database import _AUTH_ERRORS, get_connection

LIST_FILE_NAME = "manual_list.md"

RULE_REASONS = {
    "apply_by_email_or_form": "the posting asks you to apply by email or through an outside form",
    "asks_questions_or_note": "the posting asks application questions or wants a personal note",
    "unsupported_ats": "the application site is one apply cannot fill in",
    "no_company": "the company name could not be read, so check who is hiring first",
    "seniority_above_candidate": "the role looks more senior than your experience, so decide for yourself",
    "incomplete_description": "the full description could not be read, so it was not scored",
    "different_posting": "the application link led to a different opening",
}


def _reasons(job: dict) -> list[str]:
    reasons = []
    if config.is_manual_ats(job.get("application_url")):
        reasons.append("this site is never auto-applied (Workday and similar need their own account)")
    if job.get("red_flag_action") == "manual":
        rule = job.get("red_flag_rule") or ""
        if rule.startswith("escalation_"):
            text = f"{rule.removeprefix('escalation_')} failed after retries: {job.get('red_flag_detail') or ''}".strip()
        else:
            text = RULE_REASONS.get(rule, rule or "marked for manual review")
            if rule in ("different_posting", "incomplete_description") and job.get("red_flag_detail"):
                text = job["red_flag_detail"]
        reasons.append(text)
    if job.get("apply_error") in _AUTH_ERRORS:
        reasons.append(f"apply hit a login or account wall ({job['apply_error']})")
    if job.get("apply_status") == "needs_human" or job.get("state") == "needs_human":
        reasons.append(f"apply stopped and needs you: {job.get('needs_human_reason') or 'no reason recorded'}")
    if job.get("tailored_resume_path") and not job.get("application_url"):
        reasons.append("no application link was found; apply from the posting")
    if not reasons and job.get("state") == "manual_only":
        reasons.append(f"marked manual: {job.get('apply_error') or 'no reason recorded'}")
    return reasons


def manual_jobs(conn=None) -> list[dict]:
    """Open manual jobs, those with documents first, then by score."""
    conn = conn or get_connection()
    threshold = settings_mod.min_score()
    found = []
    for row in conn.execute(
        "SELECT * FROM jobs WHERE applied_at IS NULL AND COALESCE(state, '') NOT IN ('archived', 'applied') "
        "AND COALESCE(red_flag_action, '') != 'skip'"
    ):
        job = dict(row)
        # A manual site alone does not make a low-scoring posting worth listing.
        flagged = (job.get("red_flag_action") == "manual" or job.get("state") in ("manual_only", "needs_human")
                   or job.get("apply_error") in _AUTH_ERRORS or job.get("tailored_resume_path"))
        if not flagged and (job.get("fit_score") or 0) < threshold:
            continue
        reasons = _reasons(job)
        if reasons:
            job["manual_reasons"] = reasons
            found.append(job)
    found.sort(key=lambda j: (not j.get("tailored_resume_path"), -(j.get("fit_score") or 0),
                              (j.get("company") or "").lower()))
    return found


def _document(path: str | None) -> str:
    if not path:
        return "(none yet)"
    return path if Path(path).exists() else f"{path} (file missing)"


def format_manual_list(jobs: list[dict]) -> str:
    ready = sum(1 for j in jobs if j.get("tailored_resume_path"))
    lines = ["# Apply by hand", "",
             f"{len(jobs)} job(s) apply will not send for you; {ready} already have documents.", ""]
    for number, job in enumerate(jobs, 1):
        score = job.get("fit_score")
        lines += [
            (f"## {number}. {job.get('title') or 'untitled'}, {job.get('company') or 'unknown company'}"
            f" (score {score if score is not None else 'not scored'})"),
            f"- Why: {'; '.join(job['manual_reasons'])}",
            f"- Posting: {job.get('url')}",
        ]
        if job.get("application_url") and job["application_url"] != job.get("url"):
            lines.append(f"- Apply link: {job['application_url']}")
        lines += [f"- Resume: {_document(job.get('tailored_resume_path'))}",
                  f"- Cover letter: {_document(job.get('cover_letter_path'))}", ""]
    return "\n".join(lines)


def write_manual_list(conn=None) -> tuple[Path, str]:
    text = format_manual_list(manual_jobs(conn))
    path = config.APP_DIR / LIST_FILE_NAME
    path.write_text(text, encoding="utf-8")
    return path, text
