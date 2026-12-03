"""Score and apply only to a posting that has actually been read.

A truncated description, or an aggregator's copy of one, is replaced with the
employer's own page before scoring; without it the job is not scored or
applied to. The apply agent in turn may only submit to that same opening.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit

from applypilot import settings
from applypilot.database import commit_with_retry

log = logging.getLogger(__name__)

RULE = "incomplete_description"
DIFFERENT = "different_posting"


def _config() -> dict:
    return settings.load_settings().get("scoring") or {}


class FetchUnavailable(RuntimeError):
    """The browser itself would not start: says nothing about any posting."""


def is_aggregator(url: str | None) -> bool:
    host = (urlsplit(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) or (h.endswith(".") and h in host)
               for h in _config().get("aggregator_hosts") or [])


def incomplete_reason(job: dict) -> str | None:
    """Why this description is not good enough to score, or None."""
    if job.get("description_source") == "employer":
        return None
    if is_aggregator(job.get("url")):
        return "the description is an aggregator's copy"
    length = len((job.get("full_description") or "").strip())
    minimum = int(_config().get("min_description_chars") or 0)
    if length < minimum:
        return f"the description is only {length} characters"
    return None


def _same_opening(title: str, page: dict) -> bool:
    from applypilot.scoring.regions import base_title
    wanted = base_title(title).split()
    seen = base_title(f"{page.get('title') or ''} {(page.get('full_description') or '')[:2000]}")
    return bool(wanted) and all(re.search(rf"\b{re.escape(w)}\b", seen) for w in wanted)


def employer_description(job: dict, fetch: Callable[[str], dict],
                         notes: list[str] | None = None) -> tuple[str, str] | None:
    """(description, url) from the employer's own page for this opening, or None.

    ``notes`` collects, per page tried, why it would not do.
    """
    start = job.get("application_url") or job.get("url") or ""
    queue, tried = [urljoin(job.get("url") or "", start), job.get("url") or ""], set()
    minimum = int(_config().get("min_description_chars") or 0)
    while queue and len(tried) < 3:
        url = queue.pop(0)
        if not url.startswith("http") or url in tried:
            continue
        tried.add(url)
        page = fetch(url) or {}
        final = page.get("final_url") or url
        text = (page.get("full_description") or "").strip()
        if not is_aggregator(final) and len(text) >= minimum and _same_opening(job.get("title") or "", page):
            return text, final
        if notes is not None:
            host = urlsplit(final).hostname or final[:40]
            if is_aggregator(final):
                problem = "is still the aggregator"
            elif len(text) < minimum:
                problem = f"gave only {len(text)} characters"
            else:
                problem = "shows a different opening"
            if f"{host} {problem}" not in notes:
                notes.append(f"{host} {problem}")
        onward = page.get("application_url")
        if onward:
            queue.insert(0, urljoin(final, onward))
    return None


def browser_fetch(url: str) -> dict:
    """Read one page with the same extractor enrichment uses."""
    from playwright.sync_api import sync_playwright

    from applypilot.enrichment.detail import scrape_detail_page
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True, chromium_sandbox=True)
        except Exception as exc:
            raise FetchUnavailable(f"the reading browser did not start (run `playwright install chromium`): "
                                   f"{str(exc).splitlines()[0]}") from exc
        try:
            page = browser.new_page()
            result = scrape_detail_page(page, url)
            result["final_url"], result["title"] = page.url, page.title()
            return result
        except Exception as exc:  # noqa: BLE001 - a page that cannot be read means "not fetched"
            log.warning("Could not read %s: %s", url[:80], exc)
            return {}
        finally:
            browser.close()


def ensure_full_descriptions(conn, jobs: list[dict], fetch: Callable[[str], dict] | None = None) -> list[dict]:
    """Return the jobs that can be scored, fetching employer descriptions where needed.

    The rest are listed for the user (red flag ``incomplete_description``) and
    are not fetched again.
    """
    ready: list[dict] = []
    for job in jobs:
        why = incomplete_reason(job)
        if not why:
            ready.append(job)
            continue
        if job.get("description_fetch_failed_at"):
            continue
        notes: list[str] = []
        try:
            found = employer_description(job, fetch or browser_fetch, notes)
        except FetchUnavailable as exc:
            log.error("Not scored, will try again next run: %s", exc)
            continue
        if found:
            text, url = found
            conn.execute("UPDATE jobs SET full_description = ?, application_url = ?, description_source = 'employer' "
                         "WHERE url = ?", (text, url, job["url"]))
            job.update(full_description=text, application_url=url, description_source="employer")
            ready.append(job)
            continue
        mark_incomplete(conn, job["url"], why, notes)
        log.info("Not scored [%s] %s: %s", RULE, (job.get("title") or "?")[:60], why)
    commit_with_retry(conn)
    return ready


def mark_incomplete(conn, url: str, why: str, notes: list[str] | None = None) -> None:
    now = datetime.now(UTC).isoformat()
    conn.execute("UPDATE jobs SET red_flag_action = 'manual', red_flag_rule = ?, red_flag_detail = ?, "
                 "description_fetch_failed_at = ? WHERE url = ?",
                 (RULE, f"{why}; the employer's own page could not be read"
                  + (f" ({'; '.join(notes)})" if notes else ""), now, url))


# ── The apply agent's report on the live page ───────────────────────────────

APPLY_RULES = """== SAME POSTING ONLY ==
You may apply ONLY to the opening named in == JOB == above. If the apply link redirects, or you find the employer's own posting, continue only if it is the same requisition: same title and same location. If not, do not apply to it. Output the better link (including a regional variant that covers the candidate, if one exists) on its own line, then the result:
BETTER_LINK:{url}|{title}|{location}
RESULT:FAILED:different_posting
BEFORE clicking Submit, quote the location line exactly as the live page shows it, on its own line:
POSTING_LOCATION:{the quoted line}
If that line contradicts the location or remote region rules above, do not submit: RESULT:FAILED:not_eligible_location."""


def record_live_posting(conn, job_url: str, output: str, description: str | None = None) -> None:
    """Keep what the agent saw: the live location line and any better link."""
    location = re.findall(r"^\s*POSTING_LOCATION:\s*(.+?)\s*$", output, re.MULTILINE)
    if location:
        conn.execute("UPDATE jobs SET live_location = ? WHERE url = ?", (location[-1][:300], job_url))
    if description:
        conn.execute("UPDATE jobs SET applied_description = ? WHERE url = ?", (description, job_url))
    if f"RESULT:FAILED:{DIFFERENT}" in output:
        links = re.findall(r"^\s*BETTER_LINK:\s*(.+?)\s*$", output, re.MULTILINE)
        detail = "the live posting is a different opening" + (f"; better link: {' ; '.join(links)}" if links else "")
        conn.execute("UPDATE jobs SET red_flag_action = 'manual', red_flag_rule = ?, red_flag_detail = ? "
                     "WHERE url = ?", (DIFFERENT, detail[:500], job_url))
    commit_with_retry(conn)
