"""Deterministic resume header title (the line under the candidate's name).

The model never chooses it. Depending on settings ``resume.header_title``:

- ``posting`` (default): the posting's title, cut at the first separator
  (" | ", " - ", " – ", "(" ...) and stripped of emoji and punctuation.
- ``profile``: a fixed title from profile.json, ``experience.resume_title``
  falling back to ``experience.target_role``.
"""

from __future__ import annotations

import re
import unicodedata

HEADER_TITLE_MODES = ("posting", "profile")
_MAX_LEN = 60

# A title ends at the first of these: "Account Executive | Remote",
# "Closer (Inbound Leads Only)", "Account Executive - West", "AE: SMB".
_SEPARATORS = re.compile(r"\s[|\-–—:•·]\s|[(\[{]|\s[/]\s|\s{2,}")
# Characters kept inside a title: letters, digits, spaces, and joiners that
# are part of real titles ("High-Ticket", "Sales/Marketing", "R&D", "C++").
_KEEP = re.compile(r"[^\w\s&/+'-]", re.UNICODE)


def clean_posting_title(title: str) -> str:
    """Posting title without emoji, punctuation, or trailing qualifiers."""
    # Some scrapers store emoji as literal escape text ("🚀").
    text = re.sub(r"\\u[0-9a-fA-F]{4}|\\U[0-9a-fA-F]{8}", " ", title or "")
    text = unicodedata.normalize("NFKC", text)
    # Drop emoji / pictographs / symbols (Unicode categories So, Sk, Cs, Co).
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("So", "Sk", "Cs", "Co"))
    text = _SEPARATORS.split(text, maxsplit=1)[0]
    text = _KEEP.sub(" ", text)
    text = text.replace("_", " ")
    # Joiners only count between word characters ("High-Ticket", not "- X").
    text = re.sub(r"(?<!\w)[-/&+']+|[-/&']+(?!\w)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > _MAX_LEN:
        text = text[:_MAX_LEN].rsplit(" ", 1)[0]
    return text


def profile_title(profile: dict) -> str:
    exp = (profile or {}).get("experience", {}) or {}
    for key in ("resume_title", "target_role", "current_job_title", "current_title"):
        value = (exp.get(key) or "").strip()
        if value:
            return clean_posting_title(value) or value
    return ""


def header_title(job: dict, profile: dict, mode: str | None = None) -> str:
    """The header title for this posting under the configured mode."""
    if mode is None:
        from applypilot import settings
        mode = settings.get("resume.header_title", "posting")
    mode = (mode or "posting").strip().lower()
    if mode not in HEADER_TITLE_MODES:
        raise ValueError(f"resume.header_title must be one of {HEADER_TITLE_MODES}, got {mode!r}")
    if mode == "profile":
        title = profile_title(profile)
        if title:
            return title
        # No title in the profile: fall back to the posting rather than leave it blank.
    return clean_posting_title(job.get("title") or "") or profile_title(profile)
