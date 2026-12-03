"""Which remote postings the candidate can actually take.

"Remote" is often limited: to a city or state, to "select states", or to a
time zone. A remote posting passes when it explicitly allows the whole US, or
when its stated region, states or time zone match the candidate's. The region
mapping and the allowed regions live in settings.yaml under ``location``.
"""

from __future__ import annotations

import re

from applypilot import settings

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana",
    "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
    "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio",
    "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}

# Words in a title or location that name a region.
_REGION_WORDS = {
    "west": "west", "west coast": "west", "western": "west",
    "central": "central", "midwest": "central",
    "east": "east", "east coast": "east", "eastern": "east", "northeast": "east", "southeast": "east",
}
_WORDS = "west coast|east coast|midwest|northeast|southeast|western|eastern|west|east|central"
_TITLE_REGION = re.compile(
    rf"\(\s*({_WORDS})(?:\s+region)?\s*\)"
    rf"|[-–—,|]\s*({_WORDS})(?:\s+(?:region|territory))?\s*(?:$|[)(|,])"
    rf"|\b({_WORDS})\s+(?:region|territory)\b",
    re.IGNORECASE,
)

_REMOTE_FIELD = re.compile(r"remote|anywhere|work from home|\bwfh\b|distributed", re.IGNORECASE)
_REMOTE_TEXT = re.compile(
    r"#LI-REMOTE|\b(?:fully|100%|completely)\s+remote\s+(?:position|role|job|opportunity)"
    r"|\bremote\s+(?:position|role|job|opportunity)\b"
    r"|\b(?:position|role|job)\s+is\s+(?:fully\s+|100%\s+)?remote\b",
    re.IGNORECASE,
)

_US = r"(?:u\.\s?s\.(?:\s?a\.)?|usa?\b|united states)"
_NATIONWIDE = re.compile(
    rf"anywhere\s+(?:in|within|across)\s+(?:the\s+)?{_US}"
    rf"|\ball\s+50\s+(?:{_US}\s*)?states\b"
    r"|\bu\.?s\.?[- ]wide\b"
    r"|open to candidates anywhere"
    r"|\bany (?:of the )?50 (?:united )?states\b"
    rf"|\bremote\s+(?:anywhere\s+)?(?:within|across|throughout)\s+(?:the\s+)?{_US}"
    r"|(?:remote|work\w*|hiring|candidates|applicants|located|based)[^.\n]{0,40}\bnationwide\b"
    r"|\bnationwide\b[^.\n]{0,20}(?:remote|hiring|candidates)",
    re.IGNORECASE,
)

_SELECT_STATES = re.compile(
    r"\b(?:select|certain|specific|approved|the following|these)\s+(?:u\.?\s?s\.?\s+)?states\b", re.IGNORECASE)
# "Certain states require employers to post pay" is not a hiring limit.
_HIRING_WORDS = re.compile(r"remote|eligib|\bhir|resid|available|open to|\bonly\b|consider", re.IGNORECASE)
_PAY_NOTICE = re.compile(r"\s*(?:(?:and|or)\s+(?:localities|jurisdictions|cities)\b|require)", re.IGNORECASE)
_MUST_LIVE = re.compile(
    r"(?i:must\s+(?:currently\s+)?(?:reside|live|be\s+(?:located|based|residing|living)))"
    r"\s+(?i:in|within|near|around)\b(?=\s+(?:(?:the|one of|any of)\s+)?(?:following|[A-Z]))")

_ZONE = r"(?:(?i:pacific|mountain|central|eastern)|PST|PDT|MST|MDT|CST|CDT|EST|EDT)"
_ZONE_LIST = rf"{_ZONE}(?:\s*(?:/|,|or|and|&)\s*{_ZONE})*"
_ZONE_REQUIRED = re.compile(
    rf"(?i:must|required to|requires?|need(?:ed|s)? to|located|based|reside|residing)[^.\n]{{0,70}}?"
    rf"\b{_ZONE_LIST}\s*(?i:standard\s+|daylight\s+)?(?i:time|hours|business hours)"
    rf"|\b{_ZONE_LIST}\s*(?i:time ?zones?)\s*(?i:required|only|candidates)")
_ZONE_TITLE = re.compile(rf"\b{_ZONE_LIST}\s*(?i:time(?: ?zones?)?|hours)")
_ZONE_NAMES = {"pacific": "pacific", "pst": "pacific", "pdt": "pacific", "mountain": "mountain",
               "mst": "mountain", "mdt": "mountain", "central": "central", "cst": "central",
               "cdt": "central", "eastern": "eastern", "est": "eastern", "edt": "eastern"}


def _config() -> dict:
    return settings.load_settings().get("location") or {}


def _state_code(text: str) -> str | None:
    text = (text or "").strip()
    if text.upper() in STATES:
        return text.upper()
    return next((code for code, name in STATES.items() if name.lower() == text.lower()), None)


def candidate_state(profile: dict | None) -> str | None:
    """The candidate's US state from profile.json, or None (rule off)."""
    personal = (profile or {}).get("personal") or {}
    country = str(personal.get("country") or "US").strip().lower()
    if country not in ("", "us", "usa", "u.s.", "u.s.a.", "united states", "united states of america"):
        return None
    code = _state_code(str(personal.get("province_state") or ""))
    if code:
        return code
    tail = re.search(r",\s*([A-Z]{2})\b", str(personal.get("city") or ""))
    return _state_code(tail.group(1)) if tail else None


def region_of(state: str) -> str | None:
    for region, spec in (_config().get("regions") or {}).items():
        if state in (spec.get("states") or []):
            return region
    return None


def allowed_regions(profile: dict | None) -> set[str]:
    chosen = {str(r).lower() for r in _config().get("allowed_regions") or []}
    if chosen:
        return chosen
    state = candidate_state(profile)
    region = region_of(state) if state else None
    return {region} if region else set()


def _zone_regions(zones: set[str]) -> set[str]:
    return {region for region, spec in (_config().get("regions") or {}).items()
            if zones & set(spec.get("time_zones") or [])}


def title_region(title: str) -> str | None:
    m = _TITLE_REGION.search(title or "")
    if not m:
        return None
    return _REGION_WORDS[next(g for g in m.groups() if g).lower()]


def base_title(title: str) -> str:
    """The role without its regional marker, to match variants of one role."""
    plain = _TITLE_REGION.sub(" ", title or "")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain.lower()).split())


def states_in(location: str) -> list[str]:
    text = location or ""
    found = [c for c in re.findall(r"(?:,|^|;|\|)\s*([A-Z]{2})\b", text) if c in STATES]
    if found:
        return found
    for code, name in sorted(STATES.items(), key=lambda kv: -len(kv[1])):
        if re.search(rf"\b{name}\b", text, re.IGNORECASE):
            found.append(code)
            text = re.sub(rf"\b{name}\b", " ", text, flags=re.IGNORECASE)
    return found


def is_remote(job: dict) -> bool:
    head = f"{job.get('location') or ''} {job.get('title') or ''}"
    return bool(_REMOTE_FIELD.search(head) or _REMOTE_TEXT.search(job.get("full_description") or ""))


def _zones(match: str) -> set[str]:
    return {_ZONE_NAMES[z.lower()] for z in re.findall(_ZONE, match)}


def remote_region_problem(job: dict, profile: dict | None) -> str | None:
    """Why this remote posting does not cover the candidate, or None if it does."""
    if not _config().get("remote_region_rule", True):
        return None
    state, allowed = candidate_state(profile), allowed_regions(profile)
    if not allowed or not is_remote(job):
        return None
    title, location = job.get("title") or "", job.get("location") or ""
    text = (job.get("full_description") or job.get("description") or "").replace("\\", "")
    if not text.strip():
        return None  # nationwide wording cannot be seen yet; screened again once the description is read
    where = "/".join(sorted(allowed))

    def named_here(window: str) -> bool:
        if state and (re.search(rf"\b{STATES[state]}\b", window, re.IGNORECASE)
                      or re.search(rf"\b{state}\b", window)):
            return True
        return any(_REGION_WORDS.get(w.lower()) in allowed for w in re.findall(rf"(?i)\b({_WORDS})\b", window))

    marker = title_region(title)
    for limited in _SELECT_STATES.finditer(text):
        before = re.split(r"\n|(?<=[a-z]{3})\.\s", text[max(0, limited.start() - 80):limited.start()])[-1]
        after = text[limited.end():limited.end() + 300]
        if _PAY_NOTICE.match(after) or not _HIRING_WORDS.search(before + after.split(". ")[0][:60]):
            continue
        if not named_here(after):
            return f"remote only in {limited.group(0)!r} and {state or 'your state'} is not listed"
    for must in _MUST_LIVE.finditer(text):
        window = text[must.end():must.end() + 200].split("\n\n")[0]
        if re.match(rf"(?i)\s*(?:the\s+)?(?:continental\s+)?{_US}(?!\s*(?:state|of))", window):
            continue
        if not named_here(window):
            return f"requires living in {window.strip()[:60]!r}"

    title_zone = _ZONE_TITLE.search(title)
    required = [title_zone.group(0)] if title_zone else []
    required += [m.group(0) for m in _ZONE_REQUIRED.finditer(text) if "prefer" not in m.group(0).lower()]
    for span in required:
        if not (_zone_regions(_zones(span)) & allowed):
            return f"requires a time zone outside your region ({span.strip()[:60]!r})"
    if required:
        return None
    if _NATIONWIDE.search(text) or _NATIONWIDE.search(location) or re.search(r"(?i)nationwide|anywhere", location):
        return None
    if marker:
        return None if marker in allowed else f"the title is for the {marker} region; yours is {where}"
    states = states_in(location)
    if states:
        if any(region_of(s) in allowed for s in states):
            return None
        return f"tied to {location.strip()!r}, outside your region, with no nationwide wording"
    word = re.search(rf"(?i)\b({_WORDS})\b", location)
    if word and _REGION_WORDS[word.group(1).lower()] not in allowed:
        return f"location {location.strip()!r} is outside your region"
    return None


def prompt_rule(profile: dict | None) -> str:
    """The same rule in words, for the apply agent reading the live page."""
    state, allowed = candidate_state(profile), allowed_regions(profile)
    if not allowed or not _config().get("remote_region_rule", True):
        return ""
    regions = _config().get("regions") or {}
    states = sorted(s for r in allowed for s in (regions.get(r) or {}).get("states") or [])
    zones = sorted(z for r in allowed for z in (regions.get(r) or {}).get("time_zones") or [])
    return (
        "REMOTE REGION RULE. A remote posting is eligible only if it explicitly allows the whole US "
        "(\"anywhere in the US\", \"all 50 states\", \"nationwide\", or simply \"Remote - US\" with no state, "
        f"region, city or time-zone limit), or its stated states include {', '.join(states)}, or its time zone "
        f"is {' or '.join(zones)}. The candidate lives in {STATES.get(state or '', 'the US')}. A city or state "
        "elsewhere (e.g. \"Columbus, OH (Remote)\") without nationwide wording, \"select states\" that do not list "
        "the candidate's state, or another time zone -> NOT ELIGIBLE: RESULT:FAILED:not_eligible_location."
    )
