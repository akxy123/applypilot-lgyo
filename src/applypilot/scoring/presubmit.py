"""Pre-submit check: every application package is verified before apply.

Runs after tailoring and cover letters, and again when apply picks a job.
A package that fails any check is never submitted. Results are stored in
jobs.presubmit_status / presubmit_reasons and written to
~/.applypilot/presubmit_report.md (next to the review pack).

Checks:
  company        the posting's company (or none) is the only employer named;
                 no other company from the batch; no job board as employer
  artifacts      no Python/template leftovers: ['  ']  {{  None  null
  header_title   resume header title matches the configured rule (Fix 4)
  skills         every listed skill is on the allowlist (Fix 5)
  numbers        every number, percentage and dollar figure appears in resume.txt
  qualifications years and degrees within the profile / master resume (Fix 6)
  portfolio      portfolio URL present when the role requires one (Fix 10)
  manual_review  postings flagged for manual review are never auto-applied
  opening        the letter's first sentence differs from other recent letters'
  files          files exist and are not shared with another posting (Fix 1)
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from applypilot import config
from applypilot.database import SCORER_VERSION

log = logging.getLogger(__name__)

REPORT_FILE_NAME = "presubmit_report.md"

_ARTIFACTS = re.compile(r"\['|'\]|\[\"|\"\]|\{\{|\}\}|\bNone\b|\bnull\b")
_NUMBER = re.compile(r"(?<![\w.])\$?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|k\b|m\b|mm\b|million\b|billion\b))?",
                     re.IGNORECASE)
_SECTION = re.compile(r"^[A-Z][A-Z &/]{2,}$")


@dataclass
class CheckResult:
    url: str
    title: str = ""
    company: str = ""
    reasons: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.reasons


def _txt(path: str | None) -> tuple[Path | None, str | None]:
    """The .txt source of a stored resume/letter path and its text."""
    if not path:
        return None, None
    p = Path(path)
    for cand in (p.with_suffix(".txt"), p):
        if cand.suffix == ".txt" and cand.exists():
            return cand, cand.read_text(encoding="utf-8", errors="replace")
    return p, None


def _number_core(token: str) -> str:
    """Comparable value of a figure: "600K", "$600,000" -> "600000"."""
    suffix = re.search(r"(k|mm|m|million|billion)$", token.strip(), re.IGNORECASE)
    scale = {"k": 10**3, "m": 10**6, "mm": 10**6, "million": 10**6, "billion": 10**9}.get(
        suffix.group(1).lower() if suffix else "", 1)
    core = re.sub(r"[^\d.]", "", token.replace(",", ""))
    core = core.rstrip(".")
    if "." in core:
        core = core.rstrip("0").rstrip(".")
    if core and scale > 1:
        value = float(core) * scale
        core = str(round(value)) if abs(value - round(value)) < 1e-6 else str(value)
    return core


def numbers_in(text: str) -> set[str]:
    return {c for c in (_number_core(m.group(0)) for m in _NUMBER.finditer(text or "")) if c}


# Meeting and schedule lengths ("a 20-minute call") are not claimed metrics.
_DURATION = re.compile(r"(?<![\w$.])\d{1,3}\s*-?\s*(?:minute|min|hour|day|week)s?\b", re.IGNORECASE)
# A sentence in which the candidate claims something about their own results.
_OWN_CLAIM = re.compile(
    r"\bI(?:'ve|'d)?\s+(?:have\s+)?(?:also\s+)?(?:closed|generated|grew|drove|booked|sold|cut|reduced|"
    r"increased|managed|achieved|hit|reached|exceeded|beat|delivered|built|sourced|sent|ranked|placed|won|"
    r"earned|added|produced|raised|lifted|made|carried|ran|led|signed)\b|\bmy\s+(?:\w+\s+){0,2}"
    r"(?:quota|record|results|pipeline|revenue|attainment)\b", re.IGNORECASE)


def unsupported_numbers(text: str, allowed: set[str], posting: str = "") -> list[str]:
    """Figures in ``text`` that are not backed by the candidate's resume.

    For a letter, pass the posting: quoting the posting's own figures is fine
    unless the sentence claims them as the candidate's results.
    """
    from_posting = numbers_in(posting)
    unknown: set[str] = set()
    for sentence in re.split(r"(?<=[.!?])\s+|\n", _DURATION.sub(" ", text or "")):
        extra = numbers_in(sentence) - allowed
        if posting and not _OWN_CLAIM.search(sentence):
            extra -= from_posting
        unknown |= extra
    return sorted(unknown, key=lambda x: (len(x), x))


def _strip_header(resume: str) -> str:
    """Resume body without the code-injected header (name, title, contact)."""
    parts = resume.split("\n\n", 1)
    return parts[1] if len(parts) == 2 else resume


def skills_listed(resume: str) -> list[str]:
    """Skill items in the resume's TECHNICAL SKILLS section."""
    from applypilot.scoring.skills_allowlist import _flatten
    items: list[str] = []
    in_section = False
    for line in resume.splitlines():
        s = line.strip()
        if s.upper() == "TECHNICAL SKILLS" or s.upper() == "SKILLS":
            in_section = True
            continue
        if in_section:
            if _SECTION.match(s):
                break
            if not s:
                continue
            body = s.split(":", 1)[1] if ":" in s else s
            items.extend(_flatten(body))
    return items


def _other_companies(conn, job: dict) -> list[str]:
    """Employer names of the other postings in the batch (packaged jobs)."""
    from applypilot.scoring.tailor import display_company
    own = (job.get("_display_company") or "").lower()
    names: set[str] = set()
    for row in conn.execute(
        "SELECT url, company, site, strategy, application_url FROM jobs "
        "WHERE tailored_resume_path IS NOT NULL AND url != ?", (job["url"],)
    ).fetchall():
        name = (display_company(dict(row)) or "").strip()
        low = name.lower()
        if len(low) < 3 or (own and (low in own or own in low)):
            continue
        names.add(name)
    return sorted(names)


def _names(text: str | None, name: str) -> bool:
    """True when ``text`` mentions ``name`` as a whole word (case-insensitive)."""
    return bool(re.search(r"\b" + re.escape(name) + r"\b", text or "", re.IGNORECASE))


def portfolio_required(job: dict, settings: dict) -> bool:
    design = settings.get("design") or {}
    if not design.get("enabled") or not design.get("require_portfolio", True):
        return False
    from applypilot.scoring.design_roles import is_design_role
    return is_design_role(job, settings)


def check_package(conn, job: dict, profile: dict, master_resume: str,
                  settings: dict | None = None) -> CheckResult:
    """Run every pre-submit check on one job's package."""
    from applypilot.scoring.header_title import header_title
    from applypilot.scoring.package_id import path_owned_by_other_job
    from applypilot.scoring.qualifications import qualification_errors, role_title_errors
    from applypilot.scoring.skills_allowlist import load_allowlist, normalize_skill
    from applypilot.scoring.tailor import display_company
    from applypilot.scoring.validator import job_boards_named

    if settings is None:
        from applypilot import settings as settings_mod
        settings = settings_mod.load_settings()

    company = display_company(job)
    res = CheckResult(url=job["url"], title=job.get("title") or "", company=company)
    reasons = res.reasons

    # files
    _resume_path, resume = _txt(job.get("tailored_resume_path"))
    _letter_path, letter = _txt(job.get("cover_letter_path"))
    if resume is None:
        reasons.append("files: tailored resume text not found")
    if letter is None:
        reasons.append("files: cover letter text not found")
    for label, path in (("resume", job.get("tailored_resume_path")),
                        ("cover letter", job.get("cover_letter_path"))):
        other = path_owned_by_other_job(conn, job["url"], path)
        if other:
            reasons.append(f"files: {label} is shared with another posting ({other})")

    # stale score or package: never submitted
    if (job.get("scorer_version") or 0) < SCORER_VERSION or (job.get("package_version") or 0) < SCORER_VERSION:
        reasons.append("stale: scored or tailored by an older pipeline; re-score and regenerate")

    # manual review
    if job.get("red_flag_action") == "manual":
        reasons.append(f"manual_review: {job.get('red_flag_rule')} ({job.get('red_flag_detail')})")
    elif job.get("red_flag_action") == "skip":
        reasons.append(f"red_flag: skipped by {job.get('red_flag_rule')}")

    # remote region (also for packages made before the rule existed)
    from applypilot.scoring.regions import remote_region_problem
    problem = remote_region_problem(job, profile)
    if problem and job.get("red_flag_action") != "skip":
        reasons.append(f"red_flag: remote_region: {problem}")

    from applypilot.scoring.posting import RULE, is_aggregator
    if job.get("description_source") != "employer" and is_aggregator(job.get("url")):
        reasons.append(f"red_flag: {RULE}: scored from an aggregator's copy, not the employer's posting")

    outputs = [(n, t) for n, t in (("resume", resume), ("cover letter", letter)) if t]

    # company
    job["_display_company"] = company
    # Companies the candidate really worked for (named in resume.txt) are
    # allowed even when another posting in the batch is at that company.
    others = [o for o in _other_companies(conn, job) if not _names(master_resume, o)]
    for name, text in outputs:
        boards = job_boards_named(text, company, master_resume)
        if boards:
            reasons.append(f"company: {name} names a job board as employer ({', '.join(boards)})")
        for other in others:
            if _names(text, other):
                reasons.append(f"company: {name} names another posting's company ({other})")

    # artifacts
    for name, text in outputs:
        found = sorted({m.group(0) for m in _ARTIFACTS.finditer(text)})
        if found:
            reasons.append(f"artifacts: {name} contains {' '.join(found)}")

    # opening: no two letters may start the same way
    if letter and job.get("cover_letter_at"):
        from applypilot.scoring.cover_letter import recent_openings, repeated_opening
        again = repeated_opening(letter, recent_openings(conn, job["url"], before=job["cover_letter_at"]))
        if again:
            reasons.append(f"opening: cover letter starts like another recent letter ({again[:60]!r})")

    # header title
    if resume:
        lines = resume.splitlines()
        actual = lines[1].strip() if len(lines) > 1 else ""
        expected = header_title(job, profile, (settings.get("resume") or {}).get("header_title"))
        if actual != expected:
            reasons.append(f"header_title: is {actual!r}, expected {expected!r}")

    # skills
    if resume:
        allowed, _source = load_allowlist(profile)
        if not allowed:
            reasons.append("skills: no skills allowlist configured")
        else:
            extra = [s for s in skills_listed(resume) if normalize_skill(s) not in allowed]
            if extra:
                reasons.append(f"skills: not on the allowlist: {', '.join(extra)}")

    # numbers
    personal = (profile or {}).get("personal") or {}
    allowed_numbers = numbers_in(master_resume) | numbers_in(" ".join(str(v) for v in personal.values()))
    allowed_numbers |= numbers_in(str(((profile or {}).get("experience") or {}).get("years_of_experience_total") or ""))
    for name, text in outputs:
        body = _strip_header(text) if name == "resume" else text
        posting = ""
        if name == "cover letter":
            posting = "\n".join(str(job.get(k) or "") for k in ("title", "salary", "full_description"))
        unknown = unsupported_numbers(body, allowed_numbers, posting)
        if unknown:
            reasons.append(f"numbers: {name} has figures not in resume.txt: {', '.join(unknown)}")

    # qualifications
    for name, text in outputs:
        for err in qualification_errors(text, profile, master_resume):
            reasons.append(f"qualifications: {name}: {err}")

    # job titles
    if resume:
        reasons.extend(f"titles: {e}" for e in role_title_errors(resume, master_resume))

    # portfolio
    if portfolio_required(job, settings):
        url = (personal.get("portfolio_url") or "").strip()
        if not url:
            reasons.append("portfolio: role requires a portfolio URL but profile.json has none")
        elif resume and url not in resume:
            reasons.append("portfolio: portfolio URL missing from the resume header")

    job.pop("_display_company", None)
    return res


# Failures that regenerating the package cannot fix: never regenerate or
# escalate for these (they need a config change or the user's attention).
_NOT_REGENERABLE = (
    "skills: no skills allowlist",
    "manual_review:",
    "red_flag:",
    "portfolio: role requires a portfolio URL but profile.json has none",
)


def regenerable(reasons: list[str]) -> bool:
    """True when every reason is a content problem a new generation could fix."""
    return bool(reasons) and not any(r.startswith(_NOT_REGENERABLE) for r in reasons)


def _reset_package(conn, url: str, reason: str) -> None:
    from applypilot.database import transition_state
    conn.execute(
        "UPDATE jobs SET tailored_resume_path = NULL, cover_letter_path = NULL, "
        "presubmit_status = 'fail' WHERE url = ?", (url,))
    transition_state(conn, url, "scored", reason=f"pre-submit failed; regenerating: {reason}"[:200],
                     force=True)


def handle_failures(conn, results: list[CheckResult]) -> None:
    """Regenerate or escalate failed packages (Fix 13).

    1st content failure: regenerate on the stage model.
    2nd: regenerate once on opus (an escalation, within the daily opus cap).
    After that (or past the cap): manual review.
    Passing packages close any pending package escalation as passed.
    """
    from applypilot import escalation
    from applypilot.scoring.tailor import _stage_model

    for res in results:
        row = conn.execute("SELECT gen_failures, gen_model FROM jobs WHERE url = ?",
                           (res.url,)).fetchone()
        failures, gen_model = (row[0] or 0, row[1]) if row else (0, None)
        pending = conn.execute(
            "SELECT id FROM escalations WHERE job_url = ? AND stage = 'package' AND outcome = 'pending' "
            "ORDER BY id DESC LIMIT 1", (res.url,)).fetchone()
        if res.passed:
            if pending:
                escalation.set_outcome(conn, pending[0], "passed")
            continue
        if not regenerable(res.reasons):
            continue
        reason = "; ".join(res.reasons)[:400]
        failures += 1
        conn.execute("UPDATE jobs SET gen_failures = ? WHERE url = ?", (failures, res.url))
        if pending:
            escalation.set_outcome(conn, pending[0], "failed")
        if gen_model == escalation.ESCALATION_MODEL or failures >= 3:
            escalation.send_to_manual_review(conn, res.url, "package", reason)
        elif failures == 1:
            _reset_package(conn, res.url, reason)
        else:
            base = _stage_model("tailor")
            esc_id = escalation.try_escalate(conn, res.url, "package", reason, base or "default") \
                if base else None
            if esc_id is None:
                escalation.send_to_manual_review(conn, res.url, "package", reason)
            else:
                conn.execute("UPDATE jobs SET gen_model = ? WHERE url = ?",
                             (escalation.ESCALATION_MODEL, res.url))
                _reset_package(conn, res.url, reason)
        conn.commit()


def run_presubmit(conn=None, urls: list[str] | None = None, write_report: bool = True,
                  act: bool = False) -> list[CheckResult]:
    """Check every packaged job (or ``urls``), store results, write the report.

    With ``act=True`` (after cover-letter generation), failed packages are
    regenerated or escalated per handle_failures(); the `check` command only
    reports.
    """
    from applypilot import settings as settings_mod
    from applypilot.database import get_connection

    conn = conn or get_connection()
    profile = config.load_profile()
    master = config.RESUME_PATH.read_text(encoding="utf-8") if config.RESUME_PATH.exists() else ""
    settings = settings_mod.load_settings()

    if urls:
        ph = ",".join("?" * len(urls))
        rows = conn.execute(f"SELECT * FROM jobs WHERE url IN ({ph})", urls).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE tailored_resume_path IS NOT NULL AND applied_at IS NULL "
            "AND COALESCE(state, '') NOT IN ('archived', 'applied')"
        ).fetchall()

    now = datetime.now(UTC).isoformat()
    results = []
    for row in rows:
        res = check_package(conn, dict(row), profile, master, settings)
        results.append(res)
        conn.execute(
            "UPDATE jobs SET presubmit_status = ?, presubmit_reasons = ?, presubmit_at = ? WHERE url = ?",
            ("pass" if res.passed else "fail", json.dumps(res.reasons), now, res.url),
        )
        if not res.passed:
            log.info("Pre-submit FAIL %s: %s", res.title[:50], "; ".join(res.reasons))
    conn.commit()
    if write_report and results:
        write_report_file(results)
    if act:
        handle_failures(conn, results)
    return results


def write_report_file(results: list[CheckResult], path: Path | None = None) -> Path:
    path = path or (config.APP_DIR / REPORT_FILE_NAME)
    passed = sum(r.passed for r in results)
    lines = [
        "# Pre-submit report",
        "",
        (f"Generated {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')}. "
         f"{passed} passed, {len(results) - passed} failed. Failed packages are never submitted."),
        "",
        "| Result | Title | Company | Reasons |",
        "|---|---|---|---|",
    ]
    for r in sorted(results, key=lambda r: (r.passed, r.title)):
        reasons = "<br>".join(r.reasons).replace("|", "/") if r.reasons else ""
        lines.append(f"| {'PASS' if r.passed else 'FAIL'} | {r.title.replace('|', '/')} | "
                     f"{(r.company or 'unknown').replace('|', '/')} | {reasons} |")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def presubmit_ok(conn, job: dict) -> tuple[bool, list[str]]:
    """Fresh check used by apply right before a job is acquired."""
    from applypilot import settings as settings_mod
    profile = config.load_profile()
    master = config.RESUME_PATH.read_text(encoding="utf-8") if config.RESUME_PATH.exists() else ""
    full = conn.execute("SELECT * FROM jobs WHERE url = ?", (job["url"],)).fetchone()
    res = check_package(conn, dict(full) if full else dict(job), profile, master,
                        settings_mod.load_settings())
    return res.passed, res.reasons
