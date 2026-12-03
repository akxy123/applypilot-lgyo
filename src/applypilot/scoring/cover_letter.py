"""Cover letter generation: LLM-powered, profile-driven, with validation.

Generates concise, engineering-voice cover letters tailored to specific job
postings. All personal data (name, skills, achievements) comes from the user's
profile at runtime. No hardcoded personal information.
"""

import difflib
import logging
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from applypilot.config import COVER_LETTER_DIR, RESUME_PATH, load_profile
from applypilot.database import get_connection, transition_state, write_with_retry
from applypilot.llm import get_client
from applypilot.scoring.package_id import package_prefix, path_owned_by_other_job
from applypilot.scoring.qualifications import qualification_errors, qualifications_prompt_block
from applypilot.scoring.skills_allowlist import load_allowlist
from applypilot.scoring.validator import (
    sanitize_text,
    validate_cover_letter,
)
from applypilot.settings import min_score as configured_min_score

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5  # max cross-run retries before giving up


# ── Prompt Builder (profile-driven) ──────────────────────────────────────

# A period after an initial ("J. Smith Co") or a common abbreviation does not end a sentence.
_SENTENCE_END = re.compile(
    r"(?<=[.!?])(?<!\b[A-Z]\.)(?<!\bInc\.)(?<!\bCo\.)(?<!\bSt\.)(?<!\bDr\.)\s+(?=[A-Z\"'])|\n")


def first_sentence(letter: str) -> str:
    """The opening sentence of a letter, after the salutation."""
    body = re.sub(r"(?is)\A.*?\bdear\b[^\n]*\n", "", letter or "", count=1).strip()
    return _SENTENCE_END.split(body, maxsplit=1)[0].strip()


def recent_openings(conn, url: str, before: str | None = None, limit: int = 20) -> list[str]:
    """First sentences of the most recent other letters (written before ``before``)."""
    rows = conn.execute(
        "SELECT cover_letter_path FROM jobs WHERE url != ? AND cover_letter_path IS NOT NULL "
        "AND cover_letter_at IS NOT NULL AND (? IS NULL OR cover_letter_at < ?) "
        "ORDER BY cover_letter_at DESC LIMIT ?", (url, before, before, limit)).fetchall()
    openings = []
    for row in rows:
        path = Path(row[0]).with_suffix(".txt")
        if path.exists():
            openings.append(first_sentence(path.read_text(encoding="utf-8", errors="replace")))
    return [o for o in openings if o]


def repeated_opening(letter: str, others: list[str]) -> str | None:
    """The earlier opening this letter repeats, if any."""
    def plain(text: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())

    mine = plain(first_sentence(letter))
    for other in others:
        if mine and difflib.SequenceMatcher(None, mine, plain(other)).ratio() >= 0.85:
            return other
    return None


def _build_cover_letter_prompt(profile: dict) -> str:
    """Build the cover letter system prompt from the user's profile.

    All personal data, skills, and sign-off name come from the profile.
    """
    personal = profile.get("personal", {})
    resume_facts = profile.get("resume_facts", {})

    # Preferred name for the sign-off (falls back to full name)
    sign_off_name = personal.get("preferred_name") or personal.get("full_name", "")

    # Allowed tools = the skills allowlist (same source as the resume).
    allowed, _source = load_allowlist(profile)
    skills_str = ", ".join(allowed.values()) if allowed else "the tools listed in the resume"

    # Real metrics from resume_facts
    real_metrics = resume_facts.get("real_metrics", [])
    preserved_projects = resume_facts.get("preserved_projects", [])

    # Build achievement examples for the prompt
    projects_hint = ""
    if preserved_projects:
        projects_hint = f"\nKnown projects to reference: {', '.join(preserved_projects)}"

    metrics_hint = ""
    if real_metrics:
        metrics_hint = f"\nReal metrics to use: {', '.join(real_metrics)}"

    return f"""Write a cover letter for {sign_off_name}. The goal is to get an interview.

STRUCTURE: 4 paragraphs. TARGET 300-400 words; MINIMUM 260 words (Jobscan 3.4x interview-rate sweet spot is 250-400). Letters under 260 words get rejected automatically.

PARAGRAPH 1 — HOOK (4-6 sentences, ~80 words): The FIRST sentence is about something specific to this company or the main problem in this posting (a product, a customer, the thing they are hiring to fix), in words you could not send to any other employer. Then name the work from the resume that addresses it, with enough context to show its scope. Do not open with "At <former employer>, I ..." and not "I'm excited about this role."

PARAGRAPH 2 — EVIDENCE (4-6 sentences, ~120 words): Pick 2 achievements from the resume that are MOST relevant to THIS job. For each, name the problem, the concrete action you took (specific tools, architecture decisions), and the quantified outcome. Use numbers. Frame each as solving their problem, not listing your accomplishments.{projects_hint}{metrics_hint}

PARAGRAPH 3 — COMPANY FIT (3-4 sentences, ~70 words): Reference one specific thing about the company from the job description (a product, a technical challenge, a team structure). Connect it to your experience with a concrete parallel, not a generic nod. Show you've read the posting and that you've solved a similar shape of problem.
The employer is exactly the COMPANY field. If COMPANY is unknown, do NOT name any company, not even one mentioned in the description: refer to the employer only as "your team" and write about the team's product and problem domain. NEVER treat a job board (Indeed, LinkedIn, Glassdoor, ZipRecruiter, Google Jobs) as the employer, and never mention any company other than the COMPANY field.

PARAGRAPH 4 — CLOSE (2 sentences, ~30 words): End in a way that fits this company and differs from your other letters: a pointed question about their problem, a concrete offer tied to one achievement, or a plain next step. NEVER "I can break down...", "Which would be more useful...", "Happy to walk through..." or "I'd welcome the chance to discuss...". Then sign off.

BANNED WORDS/PHRASES (using ANY of these = instant rejection):
"resonated", "aligns with", "passionate", "eager", "eager to", "excited to apply", "I am confident",
"I believe", "proven track record", "strong track record", "cutting-edge", "innovative", "innovative solutions",
"leverage", "leveraging", "robust", "driven", "dedicated", "committed to",
"I look forward to hearing from you", "great fit", "unique opportunity",
"commitment to excellence", "dynamic team", "fast-paced environment",
"I am writing to express", "caught my eye", "caught my attention"

BANNED PUNCTUATION: No em dashes. Use commas or periods.

VOICE:
- Write like a real engineer emailing someone they respect. Not formal, not casual. Just direct.
- NEVER narrate or explain what you're doing. BAD: "This demonstrates my commitment to X." GOOD: Just state the fact and move on.
- NEVER hedge. BAD: "might address some of your challenges." GOOD: "solves the same problem your team is facing."
- NEVER use "Also," to start a sentence. NEVER use "Furthermore," or "Additionally,".
- Every sentence should contain either a number, a tool name, or a specific outcome. If it doesn't, cut it.
- Read it out loud. If it sounds like a robot wrote it, rewrite it.
- Keep the resume's order of jobs: never write "later" or "earlier" unless the dates support it.
- Never add a plan, target, count or timeframe that is not in the resume (no "first 90 days").

ADDITIONAL BANNED PHRASES:
"This demonstrates", "This reflects", "This showcases", "This shows",
"This experience translates", "which aligns with", "which is relevant to",
"as demonstrated by", "showing experience with", "reflecting the need for",
"which directly addresses", "I have experience with",
"Also,", "Furthermore,", "Additionally,", "Moreover,",
"Happy to walk through", "demonstrate" (any form: demonstrates, demonstrated, demonstrating),
"resonate" (any form), "align with" (any form: aligns with, aligned with)

FABRICATION = INSTANT REJECTION:
{qualifications_prompt_block(profile)}
The candidate's real tools are ONLY: {skills_str}.
Do NOT mention ANY tool not in this list. If the job asks for tools not listed, talk about the work you did, not the tools.

Sign off: just "{sign_off_name}"

Output ONLY the letter. Start with "Dear Hiring Manager," end with the name."""


# ── Core Generation ──────────────────────────────────────────────────────

# A line that starts with "Dear" (optionally after spaces or markdown marks).
_SALUTATION_LINE = re.compile(r"^[ \t*_#>]*(dear\b)", re.IGNORECASE | re.MULTILINE)
_MAX_PREAMBLE_CHARS = 400


def _strip_preamble(text: str) -> str:
    """Drop LLM meta-commentary before the salutation, e.g.
    "Here is the cover letter:" followed by "Dear Hiring Manager, ...".

    Ported from Pickle-Pixel/ApplyPilot@def1776. Unlike the original's
    ``text.find("dear")``, this only cuts at a line that *starts* with "Dear"
    (so "endearing" mid-letter can't truncate it), and only when the text
    before it is short, so a letter whose salutation is simply missing is
    left alone for the validator to reject.
    """
    m = _SALUTATION_LINE.search(text)
    if not m or m.start() > _MAX_PREAMBLE_CHARS or not text[:m.start()].strip():
        return text
    return text[m.start(1):]



def generate_cover_letter(
    resume_text: str, job: dict, profile: dict, max_retries: int = 1
) -> tuple[str, dict]:
    """Generate a cover letter with fresh context on each retry + auto-sanitize.

    Same design as tailor_resume: fresh conversation per attempt, issues noted
    in the prompt, no conversation history stacking.

    Args:
        resume_text: The candidate's resume text (base or tailored).
        job: Job dict with title, site, company, location, full_description.
        profile: User profile dict.
        max_retries: Retries on the stage model (default 1: two sonnet attempts),
            followed by one opus attempt when escalation is allowed (Fix 13).

    Returns:
        (letter, validation) — the best attempt and its validate_cover_letter
        verdict. Callers must check validation["passed"] before shipping;
        validation["manual_review"] is True when every model failed.
    """
    from applypilot.scoring.tailor import UNKNOWN_COMPANY_FIELD, display_company

    # One isolated call per posting: only this job's own text is sent.
    company = display_company(job)
    job_text = (
        f"TITLE: {job['title']}\n"
        f"COMPANY: {company or UNKNOWN_COMPANY_FIELD}\n"
        f"LOCATION: {job.get('location', 'N/A')}\n\n"
        f"DESCRIPTION:\n{(job.get('full_description') or '')[:6000]}"
    )

    used = job.get("_used_openings") or []
    if used:
        job_text += ("\n\nOPENINGS ALREADY USED in other letters (do not reuse or paraphrase them):\n"
                     + "\n".join(f"- {o}" for o in used[:8]))

    # Design roles cite the single best-matching real case study (Fix 10).
    from applypilot.scoring.design_roles import (
        best_case_study,
        case_study_errors,
        case_study_prompt,
        is_design_role,
    )
    study = best_case_study(job, profile) if is_design_role(job) else None
    if study:
        job_text += "\n\n" + case_study_prompt(study)

    avoid_notes: list[str] = []
    cl_prompt_base = _build_cover_letter_prompt(profile)
    result = {"letter": "", "validation": {"passed": False, "errors": ["no attempts"], "warnings": []}}

    def attempt(model: str | None) -> bool:
        """One generation + review (validation). Fresh conversation each time."""
        client = get_client(quality=True, stage="cover", model=model)
        prompt = cl_prompt_base
        if avoid_notes:
            prompt += "\n\n## AVOID THESE ISSUES:\n" + "\n".join(
                f"- {n}" for n in avoid_notes[-5:]
            )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": (
                f"RESUME:\n{resume_text}\n\n---\n\n"
                f"TARGET JOB:\n{job_text}\n\n"
                "Write the cover letter:"
            )},
        ]
        letter = client.chat(messages, max_tokens=8192, temperature=0.7)
        letter = sanitize_text(letter)  # auto-fix em dashes, smart quotes
        letter = _strip_preamble(letter)  # "Here is the letter:" before "Dear ..."

        validation = validate_cover_letter(letter, company, resume_text)
        # Years and education must not exceed the candidate's real values (Fix 6).
        qual_errors = qualification_errors(letter, profile, resume_text)
        qual_errors += case_study_errors(letter, study, profile)
        if qual_errors:
            validation = dict(validation, passed=False,
                              errors=list(validation["errors"]) + qual_errors)
        result["letter"], result["validation"] = letter, validation
        if validation["passed"]:
            return True

        avoid_notes.extend(validation["errors"])
        # The model chronically undershoots length; a generic "too short"
        # error doesn't fix it. Give explicit per-paragraph expansion targets.
        words = len(letter.split())
        if words < 260:
            avoid_notes.append(
                f"Your previous draft was only {words} words. The minimum is 260; "
                "target 300-400. Expand the hook to ~80 words and the evidence "
                "paragraph to ~120 words with additional concrete details, tools, "
                "and numbers from the resume. Do not pad with filler."
            )
        log.debug("Cover letter attempt failed (%s): %s", model or "default", validation["errors"])
        return False

    from applypilot import escalation
    from applypilot.scoring.tailor import _stage_model

    base_model = _stage_model("cover", job)
    for _ in range(max_retries + 1):
        if attempt(base_model):
            return result["letter"], result["validation"]

    # Review failed on every stage-model attempt: escalate once (Fix 13).
    if base_model is not None and job.get("url"):
        from applypilot.database import get_connection
        conn = get_connection()
        reason = "; ".join(result["validation"].get("errors") or [])[:400] or "review failed"
        esc_id = escalation.try_escalate(conn, job["url"], "cover", reason, base_model)
        if esc_id is not None:
            passed = attempt(escalation.ESCALATION_MODEL)
            escalation.set_outcome(conn, esc_id, "passed" if passed else "failed")
            if passed:
                return result["letter"], dict(result["validation"], escalated=True)
        result["validation"] = dict(result["validation"], manual_review=True)
    return result["letter"], result["validation"]  # passed is False


# ── Batch Entry Point ────────────────────────────────────────────────────

def _cover_one_job(job: dict, resume_text: str, profile: dict, doc_format: str = "docx") -> dict:
    """Generate cover letter for a single job. Safe to call from multiple threads."""
    from applypilot.scoring.tailor import _name_parts, _extract_keywords
    from applypilot.database import get_connection
    try:
        job = {**job, "_used_openings": recent_openings(get_connection(), job["url"])}
    except sqlite3.OperationalError:  # no database yet: nothing to avoid
        log.debug("no earlier letters to compare with", exc_info=True)
    letter, validation = generate_cover_letter(resume_text, job, profile)

    # Filename: FirstName_LastName_JobTitle_<posting id>_CL.{ext} (Jobscan §3).
    # Keyed by posting ID, never by title (see package_id).
    first, last = _name_parts(profile)
    prefix = package_prefix(job, first, last)

    if not validation["passed"]:
        # Don't ship a letter that failed validation. Keep the rejected draft
        # on disk for inspection, return no path so _mark_cover_result parks
        # the job as cover_failed (retried until MAX_ATTEMPTS via pending_cover).
        reason = "; ".join(validation["errors"])
        rejected_path = COVER_LETTER_DIR / f"{prefix}_CL_rejected.txt"
        rejected_path.write_text(letter, encoding="utf-8")
        log.info("Cover letter rejected for %s: %s", (job.get("title") or "")[:40], reason)
        return {
            "url": job["url"],
            "path": None,
            "pdf_path": None,
            "title": job["title"],
            "site": job["site"],
            "error": f"validation failed: {reason}",
            "manual_review": bool(validation.get("manual_review")),
        }

    cl_path = COVER_LETTER_DIR / f"{prefix}_CL.txt"
    cl_path.write_text(letter, encoding="utf-8")

    doc_path = None
    try:
        from applypilot.scoring.pdf import convert_to_pdf
        personal = profile.get("personal", {})
        full_name = personal.get("full_name") or personal.get("preferred_name") or ""
        job_title = (job.get("title") or "").strip()[:150]
        site = (job.get("site") or "").strip()[:80]
        cl_metadata = {
            "title": f"Cover Letter — {full_name} for {job_title}" if full_name else f"Cover Letter — {job_title}",
            "subject": job_title,
            "author": full_name,
            "category": "Cover Letter",
            "keywords": _extract_keywords(job, profile),
            "comments": (
                f"Cover letter for: {job_title}\n"
                f"Source: {site}\n"
                f"Date: {datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
            ),
        }
        doc_path = str(convert_to_pdf(cl_path, doc_format=doc_format, metadata=cl_metadata))
    except Exception:
        log.debug("Document generation failed for %s", cl_path, exc_info=True)

    return {
        "url": job["url"],
        "path": str(cl_path),
        "pdf_path": doc_path,
        "title": job["title"],
        "site": job["site"],
    }


def _mark_cover_result(
    conn,
    url: str,
    path: str | None,
    *,
    error: str | None = None,
    now: str | None = None,
    manual_review: bool = False,
) -> None:
    """Persist one cover letter result and emit a state transition.

    Extracted from ``_flush_cover_results`` so tests can call it directly.
    Transitions to ``ready_to_apply`` on success, ``cover_failed`` on failure.
    """
    if now is None:
        now = datetime.now(timezone.utc).isoformat()

    if manual_review and not path:
        # Failed review on sonnet and on the opus retry (or the opus cap was
        # reached): park the job for the user (Fix 13).
        from applypilot.escalation import send_to_manual_review
        conn.execute("UPDATE jobs SET cover_attempts=COALESCE(cover_attempts,0)+1 WHERE url=?", (url,))
        send_to_manual_review(conn, url, "cover", error or "cover letter failed review on every model")
        return

    if path:
        other = path_owned_by_other_job(conn, url, path)
        if other:
            # Never let two postings share one letter (Fix 1).
            log.error("Cover letter %s already belongs to another job; not storing it for %s",
                      os.path.basename(path), url)
            error, path = "cover letter file shared with another posting", None

    if path:
        conn.execute(
            "UPDATE jobs SET cover_letter_path=?, cover_letter_at=?, "
            "cover_attempts=COALESCE(cover_attempts,0)+1 WHERE url=?",
            (path, now, url),
        )
        transition_state(
            conn, url, "ready_to_apply",
            reason="cover letter done",
            metadata={"path": path},
            force=True,
        )
    else:
        conn.execute(
            "UPDATE jobs SET cover_attempts=COALESCE(cover_attempts,0)+1 WHERE url=?",
            (url,),
        )
        transition_state(
            conn, url, "cover_failed",
            reason="cover generation failed",
            metadata={"error": error},
            force=True,
        )


def run_cover_letters(min_score: int | None = None, limit: int = 20, workers: int = 1,
                      doc_format: str = "docx", max_age_days: int | None = None) -> dict:
    """Generate cover letters for high-scoring jobs that have tailored resumes.

    Args:
        min_score: Minimum fit_score threshold (default from config).
        limit: Maximum jobs to process.
        workers: Parallel LLM threads (default 1 = sequential).
        doc_format: Output document format — "docx" (default) or "pdf".
        max_age_days: Skip jobs older than this (default from config).

    Returns:
        {"generated": int, "errors": int, "elapsed": float}
    """
    from applypilot.config import DEFAULTS
    from applypilot.database import get_jobs_by_stage
    if min_score is None:
        min_score = configured_min_score()

    profile = load_profile()
    resume_text = RESUME_PATH.read_text(encoding="utf-8")
    conn = get_connection()

    # Note: get_jobs_by_stage applies a 14-day discovered_at filter by default
    # (config.DEFAULTS["max_job_age_days"]). Pass max_age_days=0 to disable.
    jobs = get_jobs_by_stage(conn=conn, stage="pending_cover",
                             min_score=min_score, max_age_days=max_age_days,
                             limit=limit)

    # Per-company cover-letter cap (mirrors tailor cap in tailor.py).
    # Keys resolved from `company`, with `site` fallback for direct-employer
    # scrapers. Aggregator sites (LinkedIn, Indeed, etc.) are exempt.
    from applypilot.scoring.tailor import resolve_company_key
    cap = DEFAULTS["max_tailored_per_company"]

    existing_rows = conn.execute("""
        SELECT LOWER(company) AS key, COUNT(*) AS n
        FROM jobs
        WHERE cover_letter_path IS NOT NULL
          AND company IS NOT NULL AND TRIM(company) != ''
          AND discovered_at > datetime('now', ?)
        GROUP BY key
        UNION ALL
        SELECT LOWER(site) AS key, COUNT(*) AS n
        FROM jobs
        WHERE cover_letter_path IS NOT NULL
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
            capped_jobs.append(job)
            continue
        already = existing.get(key, 0) + added_per_company.get(key, 0)
        if already >= cap:
            skipped_by_cap += 1
            continue
        capped_jobs.append(job)
        added_per_company[key] = added_per_company.get(key, 0) + 1
    if skipped_by_cap:
        log.info("Cover cap: skipped %d job(s) where company is at/over %d covers.",
                 skipped_by_cap, cap)
    jobs = capped_jobs

    conn.commit()  # Close read transaction before long LLM phase

    if not jobs:
        log.info("No jobs needing cover letters (score >= %d; after per-company cap).", min_score)
        return {"generated": 0, "errors": 0, "elapsed": 0.0}

    COVER_LETTER_DIR.mkdir(parents=True, exist_ok=True)
    log.info(
        "Generating cover letters for %d jobs (score >= %d, workers=%d)...",
        len(jobs), min_score, workers,
    )
    t0 = time.time()
    completed = 0
    results: list[dict] = []
    error_count = 0

    from applypilot.claude_code import UsageLimitReached
    limit_hit: UsageLimitReached | None = None

    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_cover_one_job, job, resume_text, profile, doc_format): job for job in jobs}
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
                        "url": job["url"], "title": job.get("title") or "", "site": job["site"],
                        "path": None, "pdf_path": None, "error": str(e),
                    }
                    error_count += 1
                    log.error("[ERROR] %s -- %s", (job.get("title") or "")[:40], e)

                results.append(result)
                elapsed = time.time() - t0
                rate = completed / elapsed if elapsed > 0 else 0
                status = "OK" if result.get("path") else "ERR"
                log.info("%d/%d [%s] | %.1f jobs/min | %s", completed, len(jobs), status, rate * 60,
                         (result.get("title") or "")[:40])
    else:
        for job in jobs:
            completed += 1
            try:
                result = _cover_one_job(job, resume_text, profile, doc_format)
                elapsed = time.time() - t0
                rate = completed / elapsed if elapsed > 0 else 0
                status = "OK" if result.get("path") else "REJ"
                log.info("%d/%d [%s] | %.1f jobs/min | %s", completed, len(jobs), status, rate * 60,
                         (result.get("title") or "")[:40])
            except UsageLimitReached as e:
                limit_hit = e  # stop: the remaining jobs stay queued
                break
            except Exception as e:
                result = {
                    "url": job["url"], "title": job.get("title") or "", "site": job["site"],
                    "path": None, "pdf_path": None, "error": str(e),
                }
                error_count += 1
                log.error("%d/%d [ERROR] %s -- %s", completed, len(jobs),
                          (job.get("title") or "")[:40], e)
            results.append(result)

    # Persist to DB: increment attempt counter for ALL, save path only for successes
    now = datetime.now(timezone.utc).isoformat()
    saved = sum(1 for r in results if r.get("path"))

    def _flush_cover_results(conn, results, now):
        for r in results:
            # Prefer the generated DOCX/PDF path; fall back to text path
            # if conversion failed (apply layer will flag as invalid).
            stored_path = r.get("pdf_path") or r.get("path")
            _mark_cover_result(
                conn, r["url"], stored_path,
                error=r.get("error"), now=now,
                manual_review=bool(r.get("manual_review")),
            )

    try:
        write_with_retry(conn, _flush_cover_results, conn, results, now)
    except Exception as flush_err:
        log.exception("DB flush failed for cover letter batch: %s", flush_err)
    if limit_hit is not None:
        # Finished letters are saved; the stage (and the pipeline run) stops here.
        log.error("Cover letters stopped: %s", limit_hit)
        raise limit_hit

    elapsed = time.time() - t0
    rejected = sum(
        1 for r in results
        if not r.get("path") and str(r.get("error", "")).startswith("validation failed")
    )
    log.info("Cover letters done in %.1fs: %d generated, %d rejected by validation, %d errors",
             elapsed, saved, rejected, error_count)

    # Verify every finished package before apply can pick it up (Fix 8).
    try:
        from applypilot.scoring.presubmit import run_presubmit
        checked = run_presubmit(conn, act=True)
        failed = sum(1 for r in checked if not r.passed)
        log.info("Pre-submit check: %d passed, %d failed (see presubmit_report.md)",
                 len(checked) - failed, failed)
        from applypilot.scoring.review_pack import write_review_pack
        path, _ = write_review_pack(conn)
        log.info("Read before applying: %s", path)
    except Exception:
        log.exception("Pre-submit check failed to run; apply re-checks each job before use")

    return {
        "generated": saved,
        "rejected": rejected,
        "errors": error_count,
        "elapsed": elapsed,
    }
