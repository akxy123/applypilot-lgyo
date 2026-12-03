"""Red-flag filter: deterministic rules that run before any model call.

Rules come from config/red_flags.example.yaml (the defaults) merged with the
user's ~/.applypilot/red_flags.yaml. Each posting gets at most one verdict:

- ``skip``: dropped before scoring (state -> archived); never tailored or
  applied to.
- ``manual``: kept in the pipeline (scored, tailored) but never auto-applied.

The rule that fired is logged and stored in jobs.red_flag_action /
red_flag_rule / red_flag_detail.
"""

from __future__ import annotations

import copy
import difflib
import hashlib
import logging
import re
from datetime import UTC, datetime
from functools import lru_cache

from applypilot import config

log = logging.getLogger(__name__)

RED_FLAGS_FILE_NAME = "red_flags.yaml"
SKIP = "skip"
MANUAL = "manual"

# Employer ATS hosts ranked ahead of open job boards.
ATS_HOST_PATTERNS = (
    r"myworkdayjobs\.com", r"\.workday\.com", r"greenhouse\.io", r"grnh\.se",
    r"lever\.co", r"ashbyhq\.com",
)
_ATS_RE = re.compile("|".join(ATS_HOST_PATTERNS), re.IGNORECASE)


# ── Rules loading ─────────────────────────────────────────────────────────

def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


@lru_cache(maxsize=1)
def default_rules() -> dict:
    import yaml
    path = config.CONFIG_DIR / "red_flags.example.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_rules() -> dict:
    """Default rules with the user's red_flags.yaml merged over them."""
    import yaml
    rules = default_rules()
    path = config.APP_DIR / RED_FLAGS_FILE_NAME
    if path.exists():
        try:
            user = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            log.error("Ignoring unreadable %s (%s); using default red-flag rules", path, exc)
            user = {}
        if isinstance(user, dict):
            rules = _deep_merge(rules, user)
    return rules


def _excluded_titles() -> list[str]:
    try:
        cfg = config.load_search_config() or {}
    except Exception:  # a broken searches.yaml must not stop filtering
        log.warning("Could not read searches.yaml; exclude_titles not applied", exc_info=True)
        return []
    return [str(t) for t in (cfg.get("exclude_titles") or []) if str(t).strip()]


# ── Text helpers ──────────────────────────────────────────────────────────

def _job_text(job: dict) -> str:
    return "\n".join(str(job.get(k) or "") for k in ("title", "salary", "full_description", "description"))


def _first_match(patterns, text: str) -> str | None:
    for pat in patterns or []:
        try:
            m = re.search(pat, text, re.IGNORECASE)
        except re.error as exc:
            log.warning("Bad red-flag pattern %r: %s", pat, exc)
            continue
        if m:
            return m.group(0)
    return None


def _norm_title(title: str) -> str:
    t = re.sub(r"[^\w\s]", " ", (title or "").lower())
    t = re.sub(r"\b(sr|senior|jr|junior|remote|hybrid|onsite|us|usa|i{1,3}|1|2|3)\b", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _desc_fingerprint(job: dict) -> str | None:
    desc = re.sub(r"\s+", " ", (job.get("full_description") or "").lower()).strip()
    if len(desc) < 200:
        return None
    return hashlib.sha256(desc.encode("utf-8")).hexdigest()


# Anti-fraud notices and negated statements say what the employer will NOT do;
# they must not trip the fee / scam rules.
_DISCLAIMER = re.compile(
    r"\b(?:will|would|do|does|can|shall)\s*(?:not|never)\s+(?:ever\s+)?(?:ask|require|request|charge)|"
    r"\b(?:won't|don't|doesn't|wouldn't)\s+(?:ever\s+)?(?:ask|require|request|charge)|"
    r"\bnever\s+(?:ever\s+)?(?:ask|require|request|charge)|"
    r"\bno\b[^.!?\n]{0,80}\bwill\s+(?:ever\s+)?(?:ask|require|request|charge)|"
    r"\bagainst\b[^.!?\n]{0,60}\bpolicy\b|"
    r"\bbeware\b|\bphishing\b|(?<!not a )(?<!no )\bscam(?:s|mers?)?\b|\bfraudulent\b|\bimpersonat",
    re.IGNORECASE,
)
# A negation that governs the matched words themselves: "no training fee",
# "you do not need to buy a kit". Never reaches across punctuation.
_NEGATED_BEFORE = re.compile(
    r"(?:\b(?:no|zero|without)\s+(?:(?:any|a|an|upfront|hidden)\s+){0,2}|"
    r"(?:\b(?:not|never)\b|n't\b)[^.;:!?,\n]{0,50})$",
    re.IGNORECASE,
)
# Rules that ignore disclaimers and negated statements.
_NEGATABLE_RULES = ("applicant_fees",)


_NEGATION = re.compile(r"\b(?:no|not|never)\b|n't\b", re.IGNORECASE)


def _sentences(text: str):
    """(sentence, its paragraph holds an anti-fraud warning) pairs."""
    for paragraph in re.split(r"\n\s*\n", text):
        warned = bool(_DISCLAIMER.search(paragraph))
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", paragraph):
            yield sentence, warned


def _first_asserted_match(patterns, text: str) -> str | None:
    """Like _first_match, but only for statements the posting actually asserts."""
    text = (text or "").replace("’", "'").replace("\\", "")
    for sentence, warned in _sentences(text):
        # Inside a fraud warning, "we do not ..." lists what the scammers do.
        if _DISCLAIMER.search(sentence) or (warned and _NEGATION.search(sentence)):
            continue
        for pat in patterns or []:
            try:
                matches = list(re.finditer(pat, sentence, re.IGNORECASE))
            except re.error as exc:
                log.warning("Bad red-flag pattern %r: %s", pat, exc)
                continue
            for m in matches:
                if not _NEGATED_BEFORE.search(sentence[:m.start()]):
                    return m.group(0)
    return None


_MONEY = re.compile(
    r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(k)?"
    r"(?:\s*(?:-|–|—|to)\s*\$?\s?(\d[\d,]*(?:\.\d+)?)\s*(k)?)?"
    r"(?P<unit>[^.\n$,;(]{0,25})",
    re.IGNORECASE,
)


_BASE_WORDS = re.compile(r"\bbase\b|base salary|base pay|base wage|\bsalary\b", re.IGNORECASE)
_VARIABLE_WORDS = re.compile(
    r"\bote\b|on[- ]target|total (?:compensation|comp|earnings)|commission|\bbonus|uncapped|"
    r"earning potential|first[- ]year earnings|\bearn up to\b|\bup to\b",
    re.IGNORECASE,
)


def _pay_amounts(job: dict) -> list[tuple[float, str]]:
    """Every annualized pay figure with its kind: "base", "variable" or "unlabeled".

    The kind comes from the words right around the figure: "base" / "salary"
    vs "OTE", "on-target", "commission", "bonus", "up to" and similar.
    """
    text = "\n".join(str(job.get(k) or "") for k in ("salary", "full_description", "description"))
    out: list[tuple[float, str]] = []
    for m in _MONEY.finditer(text):
        unit = (m.group("unit") or "").lower()
        lo = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
        hi = float(m.group(3).replace(",", "")) * (1000 if m.group(4) else 1) if m.group(3) else lo
        amount = max(lo, hi)
        if re.search(r"hour|/hr|\bhr\b|hourly", unit):
            amount *= 2080
        elif re.search(r"month|/mo\b", unit):
            amount *= 12
        elif not re.search(r"year|annual|/yr|\byr\b|salary|base|ote|k\b", unit) and amount < 1000:
            continue  # "$50 gift card", "$5 per lead": not a wage
        if amount < 10000 and not re.search(r"hour|/hr|hourly|month", unit):
            continue  # bonuses, fees and other small amounts
        # Words just before the figure, up to the previous figure or sentence
        # break, plus the unit text right after it.
        before = re.split(r"[.;\n]|\$", text[max(0, m.start() - 45):m.start()])[-1]
        # Words right after the figure ("$50K base", "$100K OTE") win over
        # words before it ("Base salary $45,000", "OTE $90,000").
        if _BASE_WORDS.search(unit):
            kind = "base"
        elif _VARIABLE_WORDS.search(unit) or _VARIABLE_WORDS.search(before):
            kind = "variable"
        elif _BASE_WORDS.search(before):
            kind = "base"
        else:
            kind = "unlabeled"
        out.append((amount, kind))
    return out


def max_annual_pay(job: dict) -> float | None:
    """Highest pay the posting states, annualized; None if none is stated."""
    amounts = [a for a, _ in _pay_amounts(job)]
    return max(amounts) if amounts else None


def base_annual_pay(job: dict) -> float | None:
    """The pay a salary floor is compared against.

    When the posting states base pay separately from OTE / commission /
    bonus, this is the highest BASE figure (not the top of the OTE range).
    Otherwise it is the highest figure that is not variable pay. None when
    the posting states no base or plain pay at all.
    """
    amounts = _pay_amounts(job)
    base = [a for a, kind in amounts if kind == "base"]
    if base:
        return max(base)
    plain = [a for a, kind in amounts if kind == "unlabeled"]
    return max(plain) if plain else None


def _required_years(job: dict) -> float | None:
    text = job.get("full_description") or ""
    found = []
    for m in re.finditer(r"(\d{1,2})\s*\+?\s*(?:-|–|to)?\s*(?:\d{1,2})?\s*\+?\s*years?\b[^.\n]{0,40}",
                         text, re.IGNORECASE):
        if re.search(r"experience|in (sales|a|an|the)|of ", m.group(0), re.IGNORECASE):
            found.append(float(m.group(1)))
    return min(found) if found else None


# ── Evaluation ────────────────────────────────────────────────────────────

def evaluate(job: dict, rules: dict, *, profile: dict | None = None,
             others: list[dict] | None = None,
             excluded_titles: list[str] | None = None) -> tuple[str, str, str] | None:
    """Return (action, rule, detail) for the first rule that fires, else None.

    ``others`` are other postings already known (for duplicate detection).
    Skip rules are checked before manual rules.
    """
    from applypilot.scoring.qualifications import profile_years
    from applypilot.scoring.tailor import display_company

    text = _job_text(job)
    title = job.get("title") or ""
    skip = rules.get("skip") or {}
    manual = rules.get("manual") or {}

    def on(section: dict, name: str) -> dict | None:
        rule = section.get(name) or {}
        return rule if rule.get("enabled", True) else None

    # ── skip rules ──
    from applypilot.scoring.regions import allowed_regions, base_title, remote_region_problem, title_region
    if on(skip, "remote_region") is not None:
        problem = remote_region_problem(job, profile)
        if problem:
            return SKIP, "remote_region", problem
    if on(skip, "regional_variant") is not None and others:
        mine, allowed = title_region(title), allowed_regions(profile)
        if allowed and mine not in allowed:
            company = (display_company(job) or "").strip().lower()
            for other in others:
                if (company and other.get("url") != job.get("url") and other.get("red_flag_action") != SKIP
                        and company == (display_company(other) or "").strip().lower()
                        and base_title(other.get("title") or "") == base_title(title)
                        and title_region(other.get("title") or "") in allowed):
                    return SKIP, "regional_variant", f"your region has its own posting: {other.get('url')}"

    if (r := on(skip, "excluded_titles")) is not None:
        titles = list(excluded_titles if excluded_titles is not None else _excluded_titles())
        titles += [str(t) for t in r.get("extra") or []]
        padded = f" {title.lower()} "
        for t in titles:
            if t.lower() in padded:
                return SKIP, "excluded_titles", f"title contains {t.strip()!r}"

    for name in ("commission_only", "contract", "applicant_fees", "unpaid_work", "equity_or_volunteer"):
        r = on(skip, name)
        if r is None:
            continue
        find = _first_asserted_match if name in _NEGATABLE_RULES else _first_match
        hit = _first_match(r.get("title_patterns"), title) or find(r.get("patterns"), text)
        if hit:
            return SKIP, name, f"matched {hit.strip()!r}"

    if (r := on(skip, "performance_pay_without_base")) is not None:
        hit = _first_match(r.get("patterns"), text)
        if hit and not _first_match(r.get("unless"), text):
            return SKIP, "performance_pay_without_base", f"matched {hit.strip()!r}; no base pay stated"

    if (r := on(skip, "pay_floor")) is not None:
        from applypilot import pay as candidate_pay
        floor = float(candidate_pay.preference(profile)["floor"] or r.get("annual_minimum") or 0)
        if floor > 0:
            pay = base_annual_pay(job)
            if pay is not None and pay < floor:
                return SKIP, "pay_floor", f"base pay ~{pay:,.0f}/yr is below the {floor:,.0f} floor"

    # Design roles outside the configured seniority (design support only).
    from applypilot.scoring.design_roles import seniority_skip_reason
    design_reason = seniority_skip_reason(job)
    if design_reason:
        return SKIP, "design_seniority", design_reason

    if (r := on(skip, "duplicates")) is not None and others:
        dup = _find_duplicate(job, others, float(r.get("title_similarity") or 0.85), display_company)
        if dup:
            return SKIP, "duplicates", f"duplicate of {dup}"

    # ── manual rules ──
    if on(manual, "no_company") is not None and not display_company(job):
        return MANUAL, "no_company", "posting does not name the employer"

    if (r := on(manual, "unsupported_ats")) is not None:
        target = f"{job.get('application_url') or ''} {job.get('url') or ''}".lower()
        for host in r.get("hosts") or []:
            if str(host).lower() in target:
                return MANUAL, "unsupported_ats", f"applications on {host} are not verified for auto-apply"

    for name in ("apply_by_email_or_form", "asks_questions_or_note"):
        r = on(manual, name)
        if r is None:
            continue
        hit = _first_match(r.get("patterns"), text + "\n" + str(job.get("application_url") or ""))
        if hit:
            return MANUAL, name, f"matched {hit.strip()!r}"

    if (r := on(manual, "seniority_above_candidate")) is not None:
        hit = _first_match(r.get("title_patterns"), title)
        if hit:
            return MANUAL, "seniority_above_candidate", f"title says {hit.strip()!r}"
        years = profile_years(profile or {})
        required = _required_years(job)
        margin = float(r.get("years_margin") or 3)
        if years is not None and required is not None and required >= years + margin:
            return MANUAL, "seniority_above_candidate", (
                f"requires {required:g}+ years; profile states {years:g}")
    return None


def _find_duplicate(job: dict, others: list[dict], threshold: float, display_company) -> str | None:
    """URL of an earlier, kept posting that this one duplicates."""
    company = (display_company(job) or "").strip().lower()
    title = _norm_title(job.get("title") or "")
    fp = _desc_fingerprint(job)
    mine = (job.get("discovered_at") or "", job.get("url") or "")
    for other in others:
        if other.get("url") == job.get("url") or other.get("red_flag_action") == SKIP:
            continue
        if (other.get("discovered_at") or "", other.get("url") or "") >= mine:
            continue  # only an earlier posting can be the original
        from applypilot.scoring.regions import title_region
        if title_region(job.get("title") or "") != title_region(other.get("title") or ""):
            continue  # regional variants are separate openings
        same_desc = fp is not None and fp == _desc_fingerprint(other) and \
            _norm_title(other.get("title") or "") == title
        same_company = company and company == (display_company(other) or "").strip().lower()
        similar = difflib.SequenceMatcher(None, title, _norm_title(other.get("title") or "")).ratio()
        if same_desc or (same_company and similar >= threshold):
            return other.get("url")
    return None


def ats_rank(job: dict) -> int:
    """0 for an employer ATS posting, 1 for an open job-board posting."""
    target = f"{job.get('application_url') or ''} {job.get('url') or ''}"
    return 0 if _ATS_RE.search(target) else 1


def ats_rank_sql(alias: str = "") -> str:
    """SQL expression equal to ats_rank() for ORDER BY clauses."""
    p = f"{alias}." if alias else ""
    hosts = ("myworkdayjobs.com", ".workday.com", "greenhouse.io", "grnh.se", "lever.co", "ashbyhq.com")
    conds = " OR ".join(
        f"LOWER(COALESCE({p}application_url, '') || ' ' || COALESCE({p}url, '')) LIKE '%{h}%'"
        for h in hosts
    )
    return f"(CASE WHEN {conds} THEN 0 ELSE 1 END)"


# ── Pipeline entry point ──────────────────────────────────────────────────

def screen_jobs(conn, jobs: list[dict], *, profile: dict | None = None,
                rules: dict | None = None) -> list[dict]:
    """Apply red-flag rules to ``jobs``, persist verdicts, return the kept jobs.

    Skipped postings are archived (with the rule in the audit trail) and
    removed from the returned list. Manual-review postings stay in the list
    but are marked so apply never picks them up. Postings already screened
    keep their earlier verdict unless their text changed (a description was
    added since), in which case they are screened again.
    """
    from applypilot.database import transition_state

    if not jobs:
        return []
    rules = rules if rules is not None else load_rules()
    if profile is None:
        try:
            profile = config.load_profile()
        except FileNotFoundError:
            profile = {}
    excluded = _excluded_titles()
    others = [dict(r) for r in conn.execute(
        "SELECT url, title, company, site, strategy, application_url, discovered_at, location, "
        "full_description, red_flag_action FROM jobs"
    ).fetchall()]
    now = datetime.now(UTC).isoformat()

    kept: list[dict] = []
    counts: dict[str, int] = {}
    for job in jobs:
        verdict = evaluate(job, rules, profile=profile, others=others, excluded_titles=excluded)
        action, rule, detail = verdict if verdict else (None, None, None)
        conn.execute(
            "UPDATE jobs SET red_flag_action = ?, red_flag_rule = ?, red_flag_detail = ?, "
            "red_flag_checked_at = ? WHERE url = ?",
            (action, rule, detail, now, job["url"]),
        )
        job.update(red_flag_action=action, red_flag_rule=rule, red_flag_detail=detail)
        for o in others:
            if o["url"] == job["url"]:
                o["red_flag_action"] = action
        if action:
            counts[f"{action}:{rule}"] = counts.get(f"{action}:{rule}", 0) + 1
            log.info("Red flag %s [%s] %s: %s", action.upper(), rule,
                     (job.get("title") or "?")[:60], detail)
        if action == SKIP:
            transition_state(conn, job["url"], "archived", reason=f"red_flag:{rule}",
                             metadata={"rule": rule, "detail": detail}, force=True)
            continue
        kept.append(job)
    conn.commit()
    if counts:
        log.info("Red-flag filter: %d checked, %d kept; %s", len(jobs), len(kept),
                 ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return kept
