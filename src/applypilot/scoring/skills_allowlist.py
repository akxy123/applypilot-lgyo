"""Skills allowlist: the only skills a tailored resume may list.

The allowlist lives at ~/.applypilot/skills_allowlist.json (see
config/skills_allowlist.example.json). The model may select and reorder
skills from it but never add one: after generation, every skill not on the
allowlist is dropped and the drop is logged.

File format (either shape):
    {"skills": {"Sales": ["Prospecting", "Negotiation"], "Tools": ["Salesforce"]}}
    {"skills": ["Prospecting", "Negotiation", "Salesforce"]}

Without the file, the profile's ``skills_boundary`` is used instead. With
neither, no skill is allowed (the skills section stays empty and the
pre-submit check fails the package).
"""

from __future__ import annotations

import json
import logging
import re

from applypilot import config

log = logging.getLogger(__name__)

ALLOWLIST_FILE_NAME = "skills_allowlist.json"
_SPLIT = re.compile(r"\s*[,;\n|•·]\s*")


def allowlist_path():
    return config.APP_DIR / ALLOWLIST_FILE_NAME


def normalize_skill(skill: str) -> str:
    """Comparison key: case-, spacing- and punctuation-insensitive."""
    s = (skill or "").strip().lower()
    s = re.sub(r"\s+", " ", s)
    return re.sub(r"[^\w+#/& ]", "", s).strip()


def _flatten(value) -> list[str]:
    if isinstance(value, dict):
        out: list[str] = []
        for v in value.values():
            out.extend(_flatten(v))
        return out
    if isinstance(value, (list, tuple, set)):
        out = []
        for v in value:
            out.extend(_flatten(v))
        return out
    if isinstance(value, str):
        # A sentence-ending period ("..., Closing.") is not part of the skill.
        return [p.strip().rstrip(".").rstrip() for p in _SPLIT.split(value) if p.strip().rstrip(".")]
    return []


def load_allowlist(profile: dict | None = None) -> tuple[dict[str, str], str]:
    """Return ({normalized: canonical}, source) for the active allowlist.

    ``source`` is "file", "profile" or "none".
    """
    path = allowlist_path()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.error("Cannot read %s (%s); treating the allowlist as empty", path, exc)
            return {}, "file"
        items = _flatten(raw.get("skills", raw) if isinstance(raw, dict) else raw)
        return {normalize_skill(s): s.strip() for s in items if normalize_skill(s)}, "file"

    boundary = (profile or {}).get("skills_boundary") or {}
    items = _flatten(boundary)
    if items:
        return {normalize_skill(s): s.strip() for s in items if normalize_skill(s)}, "profile"
    return {}, "none"


def allowed_skills_text(allowed: dict[str, str]) -> str:
    return ", ".join(allowed.values()) if allowed else "(none configured)"


def enforce_allowlist(skills, allowed: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Keep only allowlisted skills, preserving the model's order and grouping.

    Returns (skills_by_category, dropped). Category names come from the
    model; each kept skill uses the allowlist's spelling; empty categories
    are removed. Non-dict input is grouped under "Skills".
    """
    if isinstance(skills, dict):
        groups = list(skills.items())
    else:
        groups = [("Skills", skills)]

    kept: dict[str, str] = {}
    dropped: list[str] = []
    seen: set[str] = set()
    for category, value in groups:
        names: list[str] = []
        for item in _flatten(value):
            key = normalize_skill(item)
            if not key:
                continue
            canonical = allowed.get(key)
            if canonical is None:
                dropped.append(item.strip())
                continue
            if key in seen:
                continue
            seen.add(key)
            names.append(canonical)
        if names:
            kept[str(category)] = ", ".join(names)
    return kept, dropped


def skills_outside_allowlist(skills, allowed: dict[str, str]) -> list[str]:
    """Skills in ``skills`` that are not on the allowlist (for checks)."""
    return enforce_allowlist(skills, allowed)[1]
