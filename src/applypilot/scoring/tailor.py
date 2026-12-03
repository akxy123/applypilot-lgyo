"""Resume tailoring: LLM-powered ATS-optimized resume generation per job.

THIS IS THE HEAVIEST REFACTOR. Every piece of personal data -- name, email, phone,
skills, companies, projects, school -- is loaded at runtime from the user's profile.
Zero hardcoded personal information.

The LLM returns structured JSON, code assembles the final text. Header (name, contact)
is always code-injected, never LLM-generated. Each retry starts a fresh conversation
to avoid apologetic spirals.
"""

import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from applypilot.config import RESUME_PATH, TAILORED_DIR, load_profile
from applypilot.database import SCORER_VERSION, get_connection, get_jobs_by_stage, transition_state, write_with_retry
from applypilot.llm import get_client
from applypilot.scoring.header_title import header_title
from applypilot.scoring.package_id import package_prefix, path_owned_by_other_job
from applypilot.scoring.qualifications import qualification_errors, qualifications_prompt_block, role_title_errors
from applypilot.scoring.skills_allowlist import (
    ALLOWLIST_FILE_NAME,
    allowed_skills_text,
    enforce_allowlist,
    load_allowlist,
)
from applypilot.scoring.validator import (
    is_job_board,
    sanitize_text,
    validate_json_fields,
)
from applypilot.settings import min_score as configured_min_score

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5  # max cross-run retries before giving up


# ── Prompt Builders (profile-driven) ──────────────────────────────────────

def _build_tailor_prompt(profile: dict) -> str:
    """Build the resume tailoring system prompt from the user's profile.

    All skills boundaries, preserved entities, and formatting rules are
    derived from the profile -- nothing is hardcoded.
    """
    resume_facts = profile.get("resume_facts", {})

    # Skills come only from the allowlist (Fix 5); enforced again after generation.
    allowed, _source = load_allowlist(profile)
    skills_block = (
        "Choose ONLY from this list. Select the most relevant and reorder them; "
        "never add a skill, tool or language that is not listed, even if the posting asks for it.\n"
        + allowed_skills_text(allowed)
    )

    # Preserved entities
    companies = resume_facts.get("preserved_companies", [])
    projects = resume_facts.get("preserved_projects", [])
    school = resume_facts.get("preserved_school", "")
    real_metrics = resume_facts.get("real_metrics", [])

    companies_str = ", ".join(companies) if companies else "N/A"
    _projects_str = ", ".join(projects) if projects else "N/A"
    metrics_str = ", ".join(real_metrics) if real_metrics else "N/A"

    education = profile.get("experience", {})
    education_level = education.get("education_level", "")
    qualifications_block = qualifications_prompt_block(profile)

    return f"""You are a senior technical recruiter rewriting a resume to get this person an interview.

Take the base resume and job description. Return a tailored resume as a JSON object.

## RECRUITER SCAN (6 seconds):
1. Title -- matches what they're hiring?
2. Summary -- 2 sentences proving you've done this work
3. First 3 bullets of most recent role -- verbs and outcomes match?
4. Skills -- must-haves visible immediately?

## SKILLS BOUNDARY (real skills only):
{skills_block}

Do NOT add any skill that is not in the list above, even a closely related one; anything else is removed automatically.

## TAILORING RULES:

TITLE: Use the job title verbatim from the posting (Jobscan: 10.6x interview-rate lift). Only strip internal-req prefixes like "JREQ197053 -" and trailing team tags like "(Payments Team)". Keep the full role name including specialty — "Staff Software Engineer, AI Platform" stays as-is; "Senior Backend Engineer - Python" stays as-is.

SUMMARY: Rewrite from scratch. Lead with the 1-2 skills that matter most for THIS role. Sound like someone who's done this job.

SKILLS: Reorder each category so the job's must-haves appear first.

Reframe EVERY bullet for this role. Same real work, different angle. Every bullet must be reworded. Never copy verbatim.

PROJECTS: Reorder by relevance. Drop irrelevant projects entirely.

BULLETS: Strong verb + what you built + quantified impact. Vary verbs (Built, Designed, Implemented, Reduced, Automated, Deployed, Operated, Optimized). Most relevant first. Max 4 per section.

EDUCATION: Copy every school from the ORIGINAL RESUME's education section — one object per school. Preserve the institution name, degree, field of study, and years EXACTLY as written in the original. Never invent a degree, field, or date. If a school lists no degree, omit the "degree" key; if it lists no years, omit the "dates" key. Do not reorder, summarize, or merge schools — education is factual, not tailored. Do NOT output the education level ("{education_level}") as if it were a school.

## VOICE:
- Write like a real engineer. Short, direct.
- GOOD: "Automated financial reporting with Python + API integrations, cut processing time from 10 hours to 2"
- BAD: "Leveraged cutting-edge AI technologies to drive transformative operational efficiencies"
- NEVER use: passionate, dedicated, leveraging, spearheaded, robust, cutting-edge, proven track record, strong track record, eager, stakeholders, synergy, seamless, streamlined, end-to-end, detail-oriented, results-driven, I am confident, I believe, I am excited
- No em dashes. Use commas, periods, or hyphens.

## HARD RULES:
{qualifications_block}
- Do NOT invent work, companies, degrees, or certifications
- Do NOT change real numbers ({metrics_str})
- Preserved companies: {companies_str} -- names stay as-is
- Job titles and dates: copy each exactly as the original has it. Never shorten or rename a title,
  and keep every paid or founder role under experience, not under projects.
- Preserved school: {school}
- Must fit 1 page.

## OUTPUT: Return ONLY valid JSON. No markdown fences. No commentary. No "here is" preamble.

{{"title":"Role Title","summary":"2-3 tailored sentences.","skills":{{"Languages":"...","Frameworks":"...","DevOps & Infra":"...","Databases":"...","Tools":"..."}},"experience":[{{"header":"Title at Company","subtitle":"Tech | Dates","bullets":["bullet 1","bullet 2","bullet 3","bullet 4"]}}],"projects":[{{"header":"Project Name - Description","subtitle":"Tech | Dates","bullets":["bullet 1","bullet 2"]}}],"education":[{{"institution":"School Name","degree":"Degree, Field of study (omit key if not in original)","dates":"YYYY - YYYY (omit key if not in original)"}}]}}"""


def _build_judge_prompt(profile: dict) -> str:
    """Build the LLM judge prompt from the user's profile."""
    resume_facts = profile.get("resume_facts", {})

    # The judge sees the same allowlist the tailor was given.
    allowed, _source = load_allowlist(profile)
    skills_str = allowed_skills_text(allowed)

    real_metrics = resume_facts.get("real_metrics", [])
    metrics_str = ", ".join(real_metrics) if real_metrics else "N/A"

    return f"""You are a resume quality judge. A tailoring engine rewrote a resume to target a specific job. Your job is to catch LIES, not style changes.

You must answer with EXACTLY this format:
VERDICT: PASS or FAIL
ISSUES: (list any problems, or "none")

## CONTEXT -- what the tailoring engine was instructed to do (all of this is ALLOWED):
- Change the title to match the target role
- Rewrite the summary from scratch for the target job
- Reorder bullets and projects to put the most relevant first
- Reframe bullets to use the job's language
- Drop low-relevance bullets and replace with more relevant ones from other sections
- Reorder the skills section to put job-relevant skills first
- Change tone and wording extensively

## WHAT IS FABRICATION (FAIL for these):
1. Adding tools, languages, or frameworks to TECHNICAL SKILLS that aren't in the original. The allowed skills are ONLY: {skills_str}
2. Inventing NEW metrics or numbers not in the original. The real metrics are: {metrics_str}
3. Inventing work that has no basis in any original bullet (completely new achievements).
4. Adding companies, roles, or degrees that don't exist.
5. Changing real numbers (inflating 80% to 95%, 500 nodes to 1000 nodes).

## WHAT IS NOT FABRICATION (do NOT fail for these):
- Rewording any bullet, even heavily, as long as the underlying work is real
- Combining two original bullets into one
- Splitting one original bullet into two
- Describing the same work with different emphasis
- Dropping bullets entirely
- Reordering anything
- Changing the title or summary completely

## ZERO FABRICATION:
There is no tolerance for stretches. FAIL for ANY item in the fabrication list, however small:
a single added tool or skill, a single number not in the original, a rounded-up figure or year
count, or a degree, certification or employer that is not in the original.

Do not fail for style, tone, wording or restructuring of real content."""


# ── JSON Extraction ───────────────────────────────────────────────────────

def extract_json(raw: str) -> dict:
    """Robustly extract JSON from LLM response (handles fences, preamble).

    Args:
        raw: Raw LLM response text.

    Returns:
        Parsed JSON dict.

    Raises:
        ValueError: If no valid JSON found.
    """
    raw = raw.strip()

    # Direct parse
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # Markdown fences
    if "```" in raw:
        for part in raw.split("```")[1::2]:
            part = part.strip()
            if part.startswith("json"):
                part = part[4:].strip()
            try:
                return json.loads(part)
            except json.JSONDecodeError:
                continue

    # Find outermost { ... }
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(raw[start:end + 1])
        except json.JSONDecodeError:
            pass

    raise ValueError("No valid JSON found in LLM response")


# ── Resume Assembly (profile-driven header) ──────────────────────────────

def format_phone(phone: str) -> str:
    """A ten-digit North American number as 555-010-0100; anything else unchanged."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10 or re.search(r"[A-Za-z+]", str(phone)) and not str(phone).startswith("+1"):
        return str(phone)
    return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"


def _as_text(value) -> str:
    """Render a model-supplied value as plain text, never as a Python repr.

    Models return skills as "A, B", as ["A", "B"], or as nested dicts. Lists
    are comma-joined and dicts become "key: value" pairs, so output never
    contains brackets, quotes, None or null.
    """
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        parts = [_as_text(v) for v in value]
        return ", ".join(p for p in parts if p)
    if isinstance(value, dict):
        parts = [f"{k}: {_as_text(v)}" for k, v in value.items() if _as_text(v)]
        return "; ".join(parts)
    text = str(value).strip()
    return "" if text.lower() in ("none", "null") else text


def _skills_lines(skills) -> list[str]:
    """One "Category: a, b, c" line per category, whatever shape the model used."""
    lines: list[str] = []
    if isinstance(skills, dict):
        for cat, val in skills.items():
            text = _as_text(val)
            if text:
                lines.append(f"{cat}: {sanitize_text(text)}")
    elif isinstance(skills, (list, tuple)):
        flat: list[str] = []
        for item in skills:
            if isinstance(item, dict) and ("name" in item or "keywords" in item):
                kw = _as_text(item.get("keywords"))
                name = _as_text(item.get("name"))
                if name and kw:
                    lines.append(f"{name}: {sanitize_text(kw)}")
                elif name or kw:
                    flat.append(name or kw)
            else:
                text = _as_text(item)
                if text:
                    flat.append(text)
        if flat:
            lines.append(sanitize_text(", ".join(flat)))
    elif skills:
        lines.append(sanitize_text(_as_text(skills)))
    return lines


def assemble_resume_text(data: dict, profile: dict, job: dict | None = None,
                         header_mode: str | None = None) -> str:
    """Convert JSON resume data to formatted plain text.

    Header (name, location, contact) is ALWAYS code-injected from the profile,
    never LLM-generated. All text fields are sanitized.

    Args:
        data: Parsed JSON resume from the LLM.
        profile: User profile dict from load_profile().
        job: The posting. When given, the header title is chosen by code
            (header_title(), settings resume.header_title), never the model.
        header_mode: Override for settings resume.header_title.

    Returns:
        Formatted resume text.
    """
    personal = profile.get("personal", {})
    lines: list[str] = []

    # Header -- always code-injected from profile
    lines.append(personal.get("full_name", ""))
    if job is not None:
        lines.append(sanitize_text(header_title(job, profile, header_mode)))
    else:
        lines.append(sanitize_text(_as_text(data.get("title", "Software Engineer"))))

    # Location from search config or profile -- leave blank if not available
    # The location line is optional; the original used a hardcoded city.
    # We omit it here; the LLM prompt can include it if the user sets it.

    # Contact line
    contact_parts: list[str] = []
    if personal.get("email"):
        contact_parts.append(personal["email"])
    if personal.get("phone"):
        contact_parts.append(format_phone(personal["phone"]))
    if personal.get("github_url"):
        contact_parts.append(personal["github_url"])
    if personal.get("linkedin_url"):
        contact_parts.append(personal["linkedin_url"])
    if job is not None and personal.get("portfolio_url"):
        from applypilot.scoring.design_roles import is_design_role
        if is_design_role(job):
            contact_parts.append(personal["portfolio_url"])
    if contact_parts:
        lines.append(" | ".join(contact_parts))
    lines.append("")

    # Summary
    lines.append("SUMMARY")
    lines.append(sanitize_text(_as_text(data["summary"])))
    lines.append("")

    # Technical Skills
    lines.append("TECHNICAL SKILLS")
    lines.extend(_skills_lines(data["skills"]))
    lines.append("")

    # Experience
    lines.append("EXPERIENCE")
    for entry in data.get("experience") or []:
        lines.append(sanitize_text(_as_text(entry.get("header", ""))))
        if entry.get("subtitle"):
            lines.append(sanitize_text(_as_text(entry["subtitle"])))
        for b in entry.get("bullets", []):
            lines.append(f"- {sanitize_text(_as_text(b))}")
        lines.append("")

    # Projects (no heading when there are none: an empty section is junk)
    if data.get("projects"):
        lines.append("PROJECTS")
    for entry in data.get("projects") or []:
        lines.append(sanitize_text(_as_text(entry.get("header", ""))))
        if entry.get("subtitle"):
            lines.append(sanitize_text(_as_text(entry["subtitle"])))
        for b in entry.get("bullets", []):
            lines.append(f"- {sanitize_text(_as_text(b))}")
        lines.append("")

    # Education — render structured entries as blank-line-separated 1-3 line
    # blocks (Institution / "Degree, Field" / "YYYY - YYYY"), which the PDF/DOCX
    # renderer's parse_education_entries() turns into rich per-school blocks.
    # Falls back to a single line for the legacy string format.
    lines.append("EDUCATION")
    edu = data.get("education", "")
    if isinstance(edu, list):
        blocks: list[str] = []
        for item in edu:
            if not isinstance(item, dict):
                text = sanitize_text(_as_text(item)).strip()
                if text:
                    blocks.append(text)
                continue
            block: list[str] = []
            institution = sanitize_text(_as_text(item.get("institution", ""))).strip()
            if institution:
                block.append(institution)
            # Degree + field on one line ("Degree, Field" or just one of them).
            degree_bits = [
                sanitize_text(_as_text(item.get(k, ""))).strip()
                for k in ("degree", "area", "field", "studyType")
            ]
            degree_line = ", ".join(b for b in degree_bits if b)
            if degree_line:
                block.append(degree_line)
            dates = sanitize_text(_as_text(item.get("dates", ""))).strip()
            if dates:
                block.append(dates)
            if block:
                blocks.append("\n".join(block))
        # Blank line between entries so the parser treats each as its own block.
        lines.append("\n\n".join(blocks))
    else:
        lines.append(sanitize_text(_as_text(edu)))

    return "\n".join(lines)


# ── LLM Judge ────────────────────────────────────────────────────────────

def judge_tailored_resume(
    original_text: str, tailored_text: str, job_title: str, profile: dict,
    model: str | None = None,
) -> dict:
    """LLM judge layer: catches subtle fabrication that programmatic checks miss.

    Args:
        original_text: Base resume text.
        tailored_text: Tailored resume text.
        job_title: Target job title.
        profile: User profile for building the judge prompt.

    Returns:
        {"passed": bool, "verdict": str, "issues": str, "raw": str}
    """
    judge_prompt = _build_judge_prompt(profile)

    messages = [
        {"role": "system", "content": judge_prompt},
        {"role": "user", "content": (
            f"JOB TITLE: {job_title}\n\n"
            f"ORIGINAL RESUME:\n{original_text}\n\n---\n\n"
            f"TAILORED RESUME:\n{tailored_text}\n\n"
            "Judge this tailored resume:"
        )},
    ]

    client = get_client(stage="review", model=model)  # judge = review step
    response = client.chat(messages, max_tokens=4096, temperature=0.1)

    passed = "VERDICT: PASS" in response.upper()
    issues = "none"
    if "ISSUES:" in response.upper():
        issues_idx = response.upper().index("ISSUES:")
        issues = response[issues_idx + 7:].strip()

    return {
        "passed": passed,
        "verdict": "PASS" if passed else "FAIL",
        "issues": issues,
        "raw": response,
    }


# ── Core Tailoring ───────────────────────────────────────────────────────

def _stage_model(stage: str, job: dict | None = None) -> str | None:
    """Model for this job's generation: an escalated override, else the stage model."""
    from applypilot.llm import provider
    if provider() != "claude-code":
        return None  # API providers have no plan models; never escalated
    if job and job.get("gen_model"):
        return str(job["gen_model"])
    from applypilot.claude_code import model_for
    return model_for(stage)


def tailor_resume(
    resume_text: str, job: dict, profile: dict, max_retries: int = 1, conn=None,
) -> tuple[str, dict]:
    """Generate a tailored resume: JSON output, fresh context on every attempt.

    - The model returns structured JSON; code assembles the text.
    - Every attempt is a fresh conversation; earlier issues are noted.
    - Each attempt passes the review step: field validation, the skills
      allowlist, verbatim qualifications, and the LLM judge. A judge FAIL is a
      failure.
    - Escalation (Fix 13): after ``max_retries + 1`` failed attempts on the
      stage model (default 2 on sonnet), one attempt on opus if the daily
      opus cap allows; if that fails too, status is "manual_review".

    Returns:
        (tailored_text, report). report["status"] is "approved",
        "failed_validation" (no allowlist) or "manual_review".
    """
    from applypilot import escalation

    company = display_company(job)
    job_text = (
        f"TITLE: {job['title']}\n"
        f"COMPANY: {company or UNKNOWN_COMPANY_FIELD}\n"
        f"LOCATION: {job.get('location', 'N/A')}\n\n"
        f"DESCRIPTION:\n{(job.get('full_description') or '')[:6000]}"
    )

    report: dict = {"attempts": 0, "validator": None, "judge": None, "status": "pending",
                    "models": []}
    avoid_notes: list[str] = []
    tailor_prompt_base = _build_tailor_prompt(profile)
    allowed, _source = load_allowlist(profile)
    if not allowed:
        # Without an allowlist no skill may be listed, and a resume without a
        # skills section fails validation: stop before spending a model call.
        msg = (f"No skills allowlist: create {ALLOWLIST_FILE_NAME} (or profile "
               "skills_boundary) before tailoring.")
        log.error(msg)
        report["validator"] = {"passed": False, "errors": [msg], "warnings": []}
        report["status"] = "failed_validation"
        return "", report

    state = {"tailored": "", "errors": []}

    def attempt(model: str | None) -> bool:
        """One generation + review. True when it passes."""
        report["attempts"] += 1
        report["models"].append(model or "default")
        client = get_client(quality=True, stage="tailor", model=model)
        prompt = tailor_prompt_base
        if avoid_notes:
            prompt += "\n\n## AVOID THESE ISSUES (from previous attempt):\n" + "\n".join(
                f"- {n}" for n in avoid_notes[-5:]
            )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"ORIGINAL RESUME:\n{resume_text}\n\n---\n\nTARGET JOB:\n{job_text}\n\nReturn the JSON:"},
        ]
        raw = client.chat(messages, max_tokens=16384, temperature=0.4)
        try:
            data = extract_json(raw)
        except ValueError:
            state["errors"] = ["Output was not valid JSON."]
            avoid_notes.append("Output was not valid JSON. Return ONLY a JSON object, nothing else.")
            return False

        # Skills may only come from the allowlist: drop anything else (Fix 5).
        if isinstance(data, dict) and "skills" in data:
            data["skills"], dropped = enforce_allowlist(data["skills"], allowed)
            report["skills_dropped"] = dropped  # this attempt's drops
            if dropped:
                log.info("Dropped %d skill(s) not on the allowlist for %s: %s",
                         len(dropped), (job.get("title") or "")[:40], ", ".join(dropped))

        validation = validate_json_fields(data, profile)
        report["validator"] = validation
        if not validation["passed"]:
            state["errors"] = list(validation["errors"])
            avoid_notes.extend(validation["errors"])
            if isinstance(data, dict):
                state["tailored"] = assemble_resume_text(data, profile, job)
            return False

        tailored = assemble_resume_text(data, profile, job)
        state["tailored"] = tailored

        # Years and education must not exceed the candidate's real values (Fix 6).
        qual_errors = qualification_errors(tailored, profile, resume_text)
        qual_errors += role_title_errors(tailored, resume_text)
        if qual_errors:
            report["validator"] = {"passed": False, "errors": qual_errors,
                                   "warnings": validation.get("warnings", [])}
            state["errors"] = qual_errors
            avoid_notes.extend(qual_errors)
            return False

        # LLM judge (review step): every package is reviewed, including a clean
        # first attempt, since field checks cannot see an invented claim.
        judge = judge_tailored_resume(resume_text, tailored, job.get("title", ""), profile)
        report["judge"] = judge
        if not judge["passed"]:
            state["errors"] = [f"Judge rejected: {judge['issues']}"]
            avoid_notes.append(f"Judge rejected: {judge['issues']}")
            return False
        return True

    base_model = _stage_model("tailor", job)
    for _ in range(max_retries + 1):
        if attempt(base_model):
            report["status"] = "approved"
            return state["tailored"], report

    # Review failed on every stage-model attempt: escalate once, else manual review.
    reason = "; ".join(state["errors"])[:400] or "review failed"
    if base_model is not None:
        from applypilot.database import get_connection
        conn = conn or get_connection()
        esc_id = escalation.try_escalate(conn, job["url"], "tailor", reason, base_model)
        if esc_id is not None:
            report["escalated"] = True
            passed = attempt(escalation.ESCALATION_MODEL)
            escalation.set_outcome(conn, esc_id, "passed" if passed else "failed")
            if passed:
                report["status"] = "approved"
                return state["tailored"], report
            reason = "; ".join(state["errors"])[:400] or reason
    report["status"] = "manual_review"
    report["manual_reason"] = reason
    return state["tailored"], report


# ── Batch Entry Point ────────────────────────────────────────────────────

# Strategies where `site` column holds the actual employer (not an aggregator).
# When a job has NULL/empty `company`, these strategies let us fall back to
# `site` as the company-key for caps.
DIRECT_EMPLOYER_STRATEGIES = frozenset({
    "greenhouse_api", "workday_api", "lever_api", "ashby_api",
    "amazon_jobs", "microsoft_careers", "apple_jobs", "google_careers",
    "meta_careers", "twilio_greenhouse",
})


def resolve_company_key(job: dict) -> str | None:
    """Return a lowercase company key for cap logic, or None if exempt.

    Resolution order:
      1. The extracted ``company`` column when populated.
      2. The ATS-tenant slug embedded in ``application_url`` for any
         job that points at a known direct-employer ATS (Greenhouse,
         Lever, Ashby, Workday). This catches the LinkedIn-aggregator
         case where ``company`` is NULL but the apply URL clearly
         identifies the employer (e.g. a LinkedIn listing whose Apply
         button resolves to job-boards.greenhouse.io/{slug}/...).
      3. Direct-employer ``site`` (the existing fallback for the API
         scrapers).
    """
    co = (job.get("company") or "").strip().lower()
    if co:
        return co

    # 2) ATS-tenant extraction from application_url. Works regardless
    # of whether the discovery strategy was an aggregator or direct.
    apply_url = (job.get("application_url") or "").lower()
    if apply_url:
        # Greenhouse: boards.greenhouse.io/{slug}/jobs/N or
        #             job-boards.greenhouse.io/{slug}/jobs/N (eu/us)
        m = re.search(r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/([a-z0-9-]+)/", apply_url)
        if m:
            return m.group(1)
        # Lever: jobs.lever.co/{slug}/...
        m = re.search(r"jobs\.lever\.co/([a-z0-9-]+)/", apply_url)
        if m:
            return m.group(1)
        # Ashby: jobs.ashbyhq.com/{slug}/...
        m = re.search(r"jobs\.ashbyhq\.com/([a-z0-9-]+)/", apply_url)
        if m:
            return m.group(1)
        # Workday: {tenant}.wd*.myworkdayjobs.com/...
        m = re.search(r"https?://([a-z0-9-]+)\.wd[0-9]+\.myworkdayjobs\.com/", apply_url)
        if m:
            return m.group(1)

    # 3) Direct-employer site fallback.
    strategy = (job.get("strategy") or "").lower()
    if strategy in DIRECT_EMPLOYER_STRATEGIES:
        site = (job.get("site") or "").strip().lower()
        if site:
            return site
    return None


def display_company(job: dict) -> str:
    """Best-known employer name for LLM prompts, or '' if unknown.

    ``site`` is the discovery source — for aggregator listings (LinkedIn,
    Indeed, ...) it is NOT the employer and must never be presented as one.
    Prefers the ``company`` column's original casing; falls back to the
    lowercase ATS-tenant slug / direct-employer site from
    ``resolve_company_key``.
    """
    company = (job.get("company") or "").strip()
    if company and not is_job_board(company):
        return company
    key = resolve_company_key(job) or ""
    return "" if is_job_board(key) else key


UNKNOWN_COMPANY_FIELD = (
    'unknown. Do not name any company; refer to the employer only as "your team".'
)


def _name_parts(profile: dict) -> tuple[str, str]:
    """Return (first, last) name parts from profile, sanitized for filenames.

    Prefers preferred_name for the given-name half when available (e.g. "Jordan"
    from "Jordan Alexander Lee") so generated filenames match the
    candidate's public-facing name.
    """
    personal = profile.get("personal", {})
    preferred = (personal.get("preferred_name") or "").strip()
    full = (personal.get("full_name") or "").strip()
    parts = [p for p in re.split(r"\s+", full) if p] if full else []

    first_raw = preferred or (parts[0] if parts else "")
    last_raw = parts[-1] if len(parts) > 1 else ""
    first = re.sub(r"[^\w]", "", first_raw)
    last = re.sub(r"[^\w]", "", last_raw)
    return (first, last)


def _extract_keywords(job: dict, profile: dict, limit: int = 12) -> list[str]:
    """Extract ATS-relevant keywords from the job description.

    Returns the job title followed by any candidate boundary skills that
    appear in the title or description. Populated into DOCX
    core_properties.keywords so recruiters / ATS scanning document
    properties see a relevant keyword cloud.
    """
    result: list[str] = []
    title = (job.get("title") or "").strip()
    if title:
        result.append(title)

    boundary = profile.get("skills_boundary", {})
    skills: list[str] = []
    for items in boundary.values():
        if isinstance(items, list):
            skills.extend(s for s in items if isinstance(s, str) and s)

    desc_head = (job.get("full_description") or "")[:4000].lower()
    combined = f"{title.lower()} {desc_head}"

    for skill in skills:
        if len(result) >= limit:
            break
        if skill.lower() in combined and skill not in result:
            result.append(skill)

    return result


def _tailor_one_job(job: dict, resume_text: str, profile: dict, doc_format: str = "docx") -> dict:
    """Tailor resume for a single job. Safe to call from multiple threads."""
    tailored, report = tailor_resume(resume_text, job, profile)

    # Filename: FirstName_LastName_JobTitle_<posting id> per Jobscan §3.
    # The posting ID (from the URL) is the identity; the title is cosmetic,
    # since the same title recurs across employers.
    first, last = _name_parts(profile)
    prefix = package_prefix(job, first, last)

    txt_path = TAILORED_DIR / f"{prefix}.txt"
    txt_path.write_text(tailored, encoding="utf-8")

    job_path = TAILORED_DIR / f"{prefix}_JOB.txt"
    job_desc = (
        f"Title: {job['title']}\n"
        f"Company: {display_company(job) or 'unknown'}\n"
        f"Source: {job['site']}\n"
        f"Location: {job.get('location', 'N/A')}\n"
        f"Score: {job.get('fit_score', 'N/A')}\n"
        f"URL: {job['url']}\n\n"
        f"{job.get('full_description', '')}"
    )
    job_path.write_text(job_desc, encoding="utf-8")

    report_path = TAILORED_DIR / f"{prefix}_REPORT.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    doc_path = None
    if report["status"] == "approved":
        try:
            from applypilot.scoring.pdf import convert_to_pdf
            personal = profile.get("personal", {})
            full_name = personal.get("full_name") or personal.get("preferred_name") or ""
            job_title = (job.get("title") or "").strip()[:150]
            site = (job.get("site") or "").strip()[:80]
            metadata = {
                "title": f"Resume — {full_name} for {job_title}" if full_name else f"Resume — {job_title}",
                "subject": job_title,
                "author": full_name,
                "category": "Resume",
                "keywords": _extract_keywords(job, profile),
                "comments": (
                    f"Customized for: {job_title}\n"
                    f"Source: {site}\n"
                    f"Date: {datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
                ),
            }
            doc_path = str(convert_to_pdf(txt_path, doc_format=doc_format, metadata=metadata))
        except Exception:
            log.debug("Document generation failed for %s", txt_path, exc_info=True)

    return {
        "url": job["url"],
        "path": str(txt_path),
        "pdf_path": doc_path,
        "title": job["title"],
        "site": job["site"],
        "status": report["status"],
        "attempts": report["attempts"],
    }


def _mark_tailor_result(
    conn,
    url: str,
    status: str,
    path: str | None,
    *,
    attempts: int | None = None,
    now: str | None = None,
) -> None:
    """Persist one tailor result to the DB and emit a state transition.

    Extracted from the inner ``_flush_tailor_results`` so that tests can
    call it directly without running the full LLM pipeline.

    ``status`` should be one of: ``"approved"``, ``"failed_validation"``,
    ``"failed_judge"``, ``"error"``, ``"exhausted_retries"``.
    """
    if now is None:
        now = datetime.now(timezone.utc).isoformat()

    if status == "approved" and path_owned_by_other_job(conn, url, path):
        # Never let two postings share one package (Fix 1).
        log.error("Tailored file %s already belongs to another job; not storing it for %s",
                  os.path.basename(path or ""), url)
        status = "error"

    if status == "manual_review":
        # Review failed on sonnet and on the opus retry (or the opus cap was
        # reached): park the job for the user (Fix 13).
        from applypilot.escalation import send_to_manual_review
        conn.execute("UPDATE jobs SET tailor_attempts = COALESCE(tailor_attempts, 0) + 1 "
                     "WHERE url = ?", (url,))
        send_to_manual_review(conn, url, "tailor", "tailored resume failed review on every model")
        return

    if status == "approved":
        # Atomic: write path AND increment counter in one UPDATE.
        # transition_state fires after — if it raises (rare), path+count are
        # already written so state drift is recoverable via backfill.
        conn.execute(
            "UPDATE jobs SET tailored_resume_path=?, tailored_at=?, "
            f"package_version={SCORER_VERSION}, "
            "tailor_attempts=COALESCE(tailor_attempts,0)+1 WHERE url=?",
            (path, now, url),
        )
        transition_state(
            conn, url, "tailored",
            reason="tailored OK",
            metadata={"attempts": attempts, "filename": os.path.basename(path) if path else None},
            force=True,
        )
    else:
        conn.execute(
            "UPDATE jobs SET tailor_attempts = COALESCE(tailor_attempts, 0) + 1 "
            "WHERE url = ?",
            (url,),
        )
        transition_state(
            conn, url, "tailor_failed",
            reason=status,
            metadata={"attempts": attempts},
            force=True,
        )


def run_tailoring(min_score: int | None = None, limit: int = 20, workers: int = 1,
                  doc_format: str = "docx", max_age_days: int | None = None) -> dict:
    """Generate tailored resumes for high-scoring jobs.

    Args:
        min_score: Minimum fit_score to tailor for (default from config).
        limit: Maximum jobs to process.
        workers: Parallel LLM threads (default 1 = sequential).
        doc_format: Output document format — "docx" (default) or "pdf".
        max_age_days: Skip jobs older than this (default from config).

    Returns:
        {"approved": int, "failed": int, "errors": int, "elapsed": float}
    """
    from applypilot.config import DEFAULTS
    if min_score is None:
        min_score = configured_min_score()

    profile = load_profile()
    resume_text = RESUME_PATH.read_text(encoding="utf-8")
    conn = get_connection()

    # Note: get_jobs_by_stage now applies a 14-day discovered_at filter by
    # default (config.DEFAULTS["max_job_age_days"]). Pass max_age_days=0
    # to disable.
    jobs = get_jobs_by_stage(conn=conn, stage="pending_tailor",
                             min_score=min_score, max_age_days=max_age_days,
                             limit=limit)

    # Per-company tailor cap: don't tailor more than N resumes per company
    # in the fresh window. Existing tailored docs count against the cap.
    #
    # Company key resolution:
    #   1. Prefer `company` column (extracted from application_url domain).
    #   2. If NULL, fall back to `site` ONLY for direct-employer scrapers
    #      (greenhouse_api, workday_api) where `site` is the actual employer.
    #   3. For aggregator sites (linkedin, indeed, simplyhired, etc.) the
    #      `site` is not the employer — exempt those from the cap since we
    #      can't accurately bucket them.
    cap = DEFAULTS["max_tailored_per_company"]

    # (resolve_company_key is defined at module level for reuse)

    existing_rows = conn.execute("""
        SELECT LOWER(company) AS key, COUNT(*) AS n
        FROM jobs
        WHERE tailored_resume_path IS NOT NULL
          AND company IS NOT NULL AND TRIM(company) != ''
          AND discovered_at > datetime('now', ?)
        GROUP BY key
        UNION ALL
        SELECT LOWER(site) AS key, COUNT(*) AS n
        FROM jobs
        WHERE tailored_resume_path IS NOT NULL
          AND (company IS NULL OR TRIM(company) = '')
          AND strategy IN ('greenhouse_api', 'workday_api', 'lever_api',
                           'ashby_api', 'amazon_jobs', 'microsoft_careers',
                           'apple_jobs', 'google_careers')
          AND site IS NOT NULL AND TRIM(site) != ''
          AND discovered_at > datetime('now', ?)
        GROUP BY key
    """, (f"-{max_age_days or DEFAULTS['max_job_age_days']} days",
          f"-{max_age_days or DEFAULTS['max_job_age_days']} days")).fetchall()
    existing: dict[str, int] = {}
    for r in existing_rows:
        existing[r["key"]] = existing.get(r["key"], 0) + r["n"]

    added_per_company: dict[str, int] = {}
    capped_jobs: list[dict] = []
    skipped_by_cap = 0
    for job in jobs:
        key = resolve_company_key(job)
        if key is None:
            capped_jobs.append(job)  # exempt (aggregator with no company)
            continue
        already = existing.get(key, 0) + added_per_company.get(key, 0)
        if already >= cap:
            skipped_by_cap += 1
            continue
        capped_jobs.append(job)
        added_per_company[key] = added_per_company.get(key, 0) + 1
    if skipped_by_cap:
        log.info("Tailor cap: skipped %d job(s) where company is at/over %d tailored.",
                 skipped_by_cap, cap)
    jobs = capped_jobs

    # Daily cap on tailored packages (settings llm.daily_cap, local calendar day).
    from applypilot import daily_cap
    remaining = daily_cap.packages_remaining(conn)
    if len(jobs) > remaining:
        log.info("Daily cap: %d of %d tailored packages left today; tailoring %d of %d job(s).",
                 remaining, daily_cap.cap(), remaining, len(jobs))
        jobs = jobs[:remaining]

    conn.commit()  # Close read transaction before long LLM phase

    if not jobs:
        log.info("No untailored jobs with score >= %d (after per-company cap).", min_score)
        return {"approved": 0, "failed": 0, "errors": 0, "elapsed": 0.0}

    TAILORED_DIR.mkdir(parents=True, exist_ok=True)
    log.info("Tailoring resumes for %d jobs (score >= %d, workers=%d)...", len(jobs), min_score, workers)
    t0 = time.time()
    completed = 0
    results: list[dict] = []
    stats: dict[str, int] = {"approved": 0, "failed_validation": 0, "failed_judge": 0,
                             "manual_review": 0, "error": 0}

    from applypilot.claude_code import UsageLimitReached
    limit_hit: UsageLimitReached | None = None

    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_tailor_one_job, job, resume_text, profile, doc_format): job for job in jobs}
            for future in as_completed(futures):
                job = futures[future]
                completed += 1
                try:
                    result = future.result()
                except UsageLimitReached as e:
                    limit_hit = e  # not this job's fault: leave it untouched and queued
                    continue
                except Exception as e:
                    result = {
                        "url": job["url"], "title": job["title"], "site": job["site"],
                        "status": "error", "attempts": 0, "path": None, "pdf_path": None,
                    }
                    log.error("[ERROR] %s -- %s", (job.get("title") or "")[:40], e)

                results.append(result)
                stats[result.get("status", "error")] = stats.get(result.get("status", "error"), 0) + 1
                elapsed = time.time() - t0
                rate = completed / elapsed if elapsed > 0 else 0
                log.info(
                    "%d/%d [%s] attempts=%s | %.1f jobs/min | %s",
                    completed, len(jobs), result["status"].upper(),
                    result.get("attempts", "?"), rate * 60,
                    (result.get("title") or "")[:40],
                )
    else:
        for job in jobs:
            completed += 1
            try:
                result = _tailor_one_job(job, resume_text, profile, doc_format)
            except UsageLimitReached as e:
                limit_hit = e  # stop: the remaining jobs stay queued
                break
            except Exception as e:
                result = {
                    "url": job["url"], "title": job.get("title") or "", "site": job["site"],
                    "status": "error", "attempts": 0, "path": None, "pdf_path": None,
                }
                log.error("%d/%d [ERROR] %s -- %s", completed, len(jobs),
                          (job.get("title") or "")[:40], e)

            results.append(result)
            stats[result.get("status", "error")] = stats.get(result.get("status", "error"), 0) + 1
            elapsed = time.time() - t0
            rate = completed / elapsed if elapsed > 0 else 0
            log.info(
                "%d/%d [%s] attempts=%s | %.1f jobs/min | %s",
                completed, len(jobs), result["status"].upper(),
                result.get("attempts", "?"), rate * 60,
                (result.get("title") or "")[:40],
            )

    # Persist to DB: increment attempt counter for ALL, save path only for approved
    now = datetime.now(timezone.utc).isoformat()

    def _flush_tailor_results(conn, results, now):
        for r in results:
            # Prefer the generated DOCX/PDF path. Fall back to the text
            # path only if conversion silently failed (e.g., missing
            # python-docx); the apply layer will flag that as invalid.
            stored_path = r.get("pdf_path") or r.get("path")
            _mark_tailor_result(
                conn, r["url"], r["status"], stored_path,
                attempts=r.get("attempts"), now=now,
            )

    try:
        write_with_retry(conn, _flush_tailor_results, conn, results, now)
    except Exception as flush_err:
        log.exception("DB flush failed for tailor batch: %s", flush_err)
    if limit_hit is not None:
        # Finished jobs are saved; the stage (and the pipeline run) stops here.
        log.error("Tailoring stopped: %s", limit_hit)
        raise limit_hit

    elapsed = time.time() - t0
    log.info(
        "Tailoring done in %.1fs: %d approved, %d failed_validation, %d manual_review, %d errors",
        elapsed,
        stats.get("approved", 0),
        stats.get("failed_validation", 0),
        stats.get("manual_review", 0),
        stats.get("error", 0),
    )

    return {
        "approved": stats.get("approved", 0),
        "failed": stats.get("failed_validation", 0) + stats.get("failed_judge", 0),
        "manual_review": stats.get("manual_review", 0),
        "errors": stats.get("error", 0),
        "elapsed": elapsed,
    }
