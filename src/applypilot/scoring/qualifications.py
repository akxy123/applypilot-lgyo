"""Years of experience and education, taken verbatim from the candidate's data.

Generated resumes and letters may not round up: a claim of more years than
profile.json states, or a degree that the master resume (resume.txt) and
profile do not contain, is an error that forces regeneration and fails the
pre-submit check.
"""

from __future__ import annotations

import re

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20,
}
_NUM = r"(\d+(?:\.\d+)?|" + "|".join(_WORD_NUMBERS) + r")"

# "5+ years", "5 years of", "over 5 years", "more than 5 years", "5-7 years",
# "nearly 5 years", "a decade of".
_YEARS_RE = re.compile(
    r"(?P<qual>over|more than|nearly|almost|about|around|approximately|at least)?\s*"
    r"(?P<lo>" + _NUM[1:-1] + r")\s*(?P<plus>\+)?\s*"
    r"(?:(?:-|–|to)\s*(?P<hi>" + _NUM[1:-1] + r")\s*\+?\s*)?"
    r"(?P<unit>years?|yrs?)\b(?P<after>[^.;\n]{0,60})",
    re.IGNORECASE,
)

# Degree kinds, each with the patterns that name it.
DEGREE_PATTERNS: dict[str, re.Pattern] = {
    "doctorate": re.compile(r"\bph\.?\s?d\b|\bdoctorate\b|\bdoctoral degree\b", re.IGNORECASE),
    "mba": re.compile(r"\bm\.?b\.?a\b", re.IGNORECASE),
    "master": re.compile(
        r"\bmaster'?s\b|\bmasters? degree\b|\bmaster of\b|\bm\.\s?[as]\.|\bm\.?sc\b|\b(?:ma|ms)\s+(?:in|of)\s",
        re.IGNORECASE),
    "bachelor": re.compile(
        r"\bbachelor'?s?\b|\bb\.\s?[as]\.|\bb\.?sc\b|\bbba\b|\b(?:ba|bs)\s+(?:in|of)\s|\b(?:ba|bs),",
        re.IGNORECASE),
    "associate": re.compile(r"\bassociate'?s?\s+(?:degree|of|in)\b|\ba\.a\.|\ba\.s\.", re.IGNORECASE),
}


def _to_number(token: str | None) -> float | None:
    if not token:
        return None
    token = token.lower()
    if token in _WORD_NUMBERS:
        return float(_WORD_NUMBERS[token])
    try:
        return float(token)
    except ValueError:
        return None


def profile_years(profile: dict) -> float | None:
    """Most years the profile supports ("4" -> 4, "4-5" -> 5), or None if unset."""
    raw = str(((profile or {}).get("experience") or {}).get("years_of_experience_total") or "")
    nums = [_to_number(n) for n in re.findall(_NUM, raw, re.IGNORECASE)]
    nums = [n for n in nums if n is not None]
    return max(nums) if nums else None


def years_claims(text: str) -> list[tuple[str, float, bool]]:
    """Experience-length claims in ``text`` as (phrase, years, strictly_more).

    Only phrases about the candidate's experience count ("5+ years of",
    "5 years experience", "over 5 years in sales"); "grew revenue over 2
    years" does not.
    """
    claims: list[tuple[str, float, bool]] = []
    for m in _YEARS_RE.finditer(text or ""):
        after = (m.group("after") or "").lower()
        qual = (m.group("qual") or "").lower()
        plus = bool(m.group("plus"))
        is_experience = (
            plus
            or after.lstrip().startswith(("of ", "experience", "in ", "selling", "working", "across"))
            or "experience" in after[:40]
        )
        if not is_experience:
            continue
        lo = _to_number(m.group("lo"))
        hi = _to_number(m.group("hi"))
        years = hi if hi is not None else lo
        if years is None:
            continue
        strictly_more = qual in ("over", "more than") or (plus and hi is None)
        claims.append((m.group(0).split("\n")[0].strip()[:60], years, strictly_more))
    for m in re.finditer(r"\b(a|over a|more than a|nearly a) decade\b", text or "", re.IGNORECASE):
        claims.append((m.group(0), 10.0, m.group(1).lower() in ("over a", "more than a")))
    return claims


def degree_kinds(text: str) -> set[str]:
    return {kind for kind, pat in DEGREE_PATTERNS.items() if pat.search(text or "")}


_REVENUE_TERMS = ("arr", "mrr", "annual recurring revenue", "net new revenue", "net-new revenue",
                  "new revenue", "new saas revenue", "new business revenue", "new logo revenue")


def revenue_wording_errors(text: str, master_resume: str) -> list[str]:
    """Revenue must be described the way the master resume describes it.

    "closed-won revenue" may not become "new ARR", "new SaaS revenue" or
    plain "SaaS revenue".
    """
    errors: list[str] = []
    master = (master_resume or "").lower()
    # Only the candidate's own claims count; describing the role in the
    # posting's words ("your team owns new ARR") is not a claim.
    claims = " ".join(s for s in re.split(r"(?<=[.!?])\s+|\n", text or "")
                      if re.search(r"\bI\b|\bmy\b|\$\d", s) or not re.search(r"\byou(r)?\b", s, re.IGNORECASE))
    low = claims.lower()
    for term in _REVENUE_TERMS:
        pat = r"\b" + re.escape(term) + r"\b"
        if re.search(pat, low) and not re.search(pat, master):
            errors.append(f'Uses "{term}", which the master resume does not; keep its revenue wording.')
    for figure in re.findall(r"(\$[\d,.]+[km]?) in closed-won revenue", master):
        said = re.search(re.escape(figure) + r" in ((?:[\w-]+ ){0,3})revenue", low)
        if said and "closed-won" not in said.group(1):
            errors.append(f'Reworded "{figure} in closed-won revenue" as "{said.group(0)}"; use "closed-won revenue".')
    return errors


_MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
_ROLE_LINE = re.compile(r"^(?P<title>.+?)(?:\s{2,}|\t)\s*" + _MONTH + r"\s+\d{4}\b", re.IGNORECASE)


def _plain(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def master_roles(master_resume: str) -> list[tuple[str, str]]:
    """(employer, title) pairs from "Employer   City" / "Title   Month Year" lines."""
    lines = [ln.rstrip() for ln in (master_resume or "").splitlines()]
    roles = []
    for i, line in enumerate(lines):
        m = _ROLE_LINE.match(line.strip())
        if m and i:
            employer = re.split(r"\s{2,}|\t|\s*\(", lines[i - 1].strip())[0]
            if employer:
                roles.append((employer, m.group("title").strip()))
    return roles


def role_title_errors(resume: str, master_resume: str) -> list[str]:
    """Every employer on the resume keeps its title exactly as the master resume has it."""
    have = _plain(resume)
    return [f'Job title at {employer} must read exactly "{title}".'
            for employer, title in master_roles(master_resume)
            if _plain(employer) in have and _plain(title) not in have]


def qualification_errors(text: str, profile: dict, master_resume: str) -> list[str]:
    """Errors for claims that exceed the profile's years or the resume's degrees."""
    errors: list[str] = revenue_wording_errors(text, master_resume)
    allowed_years = profile_years(profile)
    if allowed_years is not None:
        for phrase, years, strictly_more in years_claims(text):
            # "5+ years" with 5 allowed is fine; "over 5 years" with 5 is not.
            if years > allowed_years or (strictly_more and "+" not in phrase and years >= allowed_years):
                errors.append(
                    f'Claims "{phrase}" but the profile states {allowed_years:g} years of experience; '
                    "state the profile's number exactly."
                )
    education_source = " ".join([
        master_resume or "",
        str(((profile or {}).get("experience") or {}).get("education_level") or ""),
    ])
    allowed_degrees = degree_kinds(education_source)
    for kind in sorted(degree_kinds(text) - allowed_degrees):
        errors.append(f"Mentions a {kind} degree that is not on the master resume.")
    return errors


def qualifications_prompt_block(profile: dict) -> str:
    """Prompt lines that pin years and education to the candidate's real values."""
    years = profile_years(profile)
    raw_years = str(((profile or {}).get("experience") or {}).get("years_of_experience_total") or "").strip()
    lines = []
    if years is not None:
        lines.append(
            "- Years of experience: do not state a number of years unless the resume text itself "
            f"states one. If it does, never exceed {raw_years}, never round up, never write "
            "\"over\"/\"more than\" it."
        )
    lines.append(
        "- Revenue: describe money results in the resume's own words (for example keep "
        "\"closed-won revenue\" exactly); never call it new revenue, ARR or bookings."
    )
    lines.append(
        "- Education: only the degrees and schools written in the candidate's resume. "
        "Never add, upgrade or imply a degree that is not there."
    )
    return "\n".join(lines)
