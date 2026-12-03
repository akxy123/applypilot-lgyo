"""Design-role support (off by default; settings ``design.enabled``).

When enabled:
- a posting is a design role when its title matches ``design.title_include``
  and none of ``design.title_exclude``;
- design roles whose title names an excluded seniority (or, when
  ``seniority_include`` is set, a seniority not on it) are skipped by the
  red-flag filter;
- the portfolio URL goes in the resume header and in form portfolio /
  website fields, with an optional portfolio password for the form;
- each cover letter cites the single best-matching real case study from
  profile.json ``case_studies`` and never invents one.
"""

from __future__ import annotations

import re

SENIORITY_WORDS = ("intern", "junior", "jr", "associate", "mid", "senior", "sr", "lead",
                   "staff", "principal", "head of", "director", "vp", "vice president", "chief")


def _design(settings: dict | None) -> dict:
    if settings is None:
        from applypilot import settings as settings_mod
        settings = settings_mod.load_settings()
    return settings.get("design") or {}


def enabled(settings: dict | None = None) -> bool:
    return bool(_design(settings).get("enabled"))


def _has(title: str, words) -> str | None:
    for w in words or []:
        if re.search(r"(?<!\w)" + re.escape(str(w).lower()) + r"(?!\w)", title):
            return str(w)
    return None


def is_design_role(job: dict, settings: dict | None = None) -> bool:
    d = _design(settings)
    if not d.get("enabled"):
        return False
    title = (job.get("title") or "").lower()
    return bool(_has(title, d.get("title_include"))) and not _has(title, d.get("title_exclude"))


def seniority_skip_reason(job: dict, settings: dict | None = None) -> str | None:
    """Why a design role is outside the configured seniority, else None."""
    if not is_design_role(job, settings):
        return None
    d = _design(settings)
    title = (job.get("title") or "").lower()
    hit = _has(title, d.get("seniority_exclude"))
    if hit:
        return f"design seniority {hit!r} is excluded"
    include = d.get("seniority_include") or []
    if include:
        named = _has(title, SENIORITY_WORDS)
        if named and not _has(title, include):
            return f"design seniority {named!r} is not in seniority_include"
    return None


def portfolio(profile: dict) -> tuple[str, str]:
    personal = (profile or {}).get("personal") or {}
    return (personal.get("portfolio_url") or "").strip(), (personal.get("portfolio_password") or "").strip()


def best_case_study(job: dict, profile: dict) -> dict | None:
    """The single case study whose words best match the posting, or None."""
    studies = [c for c in (profile or {}).get("case_studies") or [] if isinstance(c, dict) and c.get("title")]
    if not studies:
        return None
    posting = set(re.findall(r"[a-z]{4,}", f"{job.get('title') or ''} {job.get('full_description') or ''}".lower()))

    def score(study: dict) -> int:
        words = " ".join(str(study.get(k) or "") for k in ("title", "summary", "keywords", "tags"))
        if isinstance(study.get("keywords"), list):
            words += " " + " ".join(map(str, study["keywords"]))
        return len(posting & set(re.findall(r"[a-z]{4,}", words.lower())))

    return max(studies, key=score)  # ties keep profile order


def case_study_prompt(study: dict) -> str:
    parts = [f"Title: {study['title']}"]
    if study.get("summary"):
        parts.append(f"Summary: {study['summary']}")
    if study.get("url"):
        parts.append(f"Link: {study['url']}")
    return (
        "CASE STUDY: cite exactly this one real case study by its title in the evidence paragraph. "
        "Do not mention, invent or imply any other case study or project.\n" + "\n".join(parts)
    )


def case_study_errors(letter: str, study: dict | None, profile: dict) -> list[str]:
    """The letter must cite the chosen case study and no other."""
    if not study:
        return []
    errors = []
    low = (letter or "").lower()
    if study["title"].lower() not in low:
        errors.append(f'Does not cite the case study "{study["title"]}" by title.')
    for other in (profile or {}).get("case_studies") or []:
        t = (other.get("title") or "").strip() if isinstance(other, dict) else ""
        if t and t != study["title"] and _cites(letter or "", other, study):
            errors.append(f'Cites a second case study "{t}"; cite only "{study["title"]}".')
    return errors


def _cites(letter: str, other: dict, chosen: dict) -> bool:
    """True when the letter refers to ``other`` as a case study.

    A title is often a plain description of work that is also on the resume
    ("mobile onboarding flow"), so only the title as written, the title next
    to "case study", or its own link counts.
    """
    title = other["title"].strip()
    if title in letter:
        return True
    t = re.escape(title.lower())
    if re.search(rf"{t}\W+case stud|case stud(?:y|ies)\W+(?:\w+\W+){{0,2}}{t}", letter.lower()):
        return True
    url = str(other.get("url") or "").strip().rstrip("/")
    if url and url != str(chosen.get("url") or "").strip().rstrip("/"):
        return re.search(re.escape(url) + r"(?![\w/-])", letter) is not None
    return False
