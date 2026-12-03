"""User settings: ~/.applypilot/settings.yaml merged over built-in defaults.

Only keys the user sets are overridden; everything else keeps the default
below. See config/settings.example.yaml for the documented file.
"""

from __future__ import annotations

import copy
import logging
from typing import Any

from applypilot import config

log = logging.getLogger(__name__)

SETTINGS_FILE_NAME = "settings.yaml"

DEFAULT_SETTINGS: dict[str, Any] = {
    "scoring": {
        # Shorter descriptions, and copies on these sites, are replaced with the
        # employer's own page before scoring (or the job is not scored).
        "min_description_chars": 800,
        "aggregator_hosts": ["talent.com", "experteer.", "jooble.org", "adzuna.", "lensa.com",
                             "jobrapido.com", "neuvoo.", "whatjobs.com", "learn4good.com", "bebee.com"],
        # Lowest fit score that is tailored and applied to (--min-score overrides).
        "min_score": 7,
    },
    "resume": {
        # "posting": header title = the posting's title, cleaned of emoji and
        #            punctuation. "profile": a fixed title from profile.json
        #            (experience.resume_title, else target_role).
        "header_title": "posting",
    },
    "design": {
        # Design-role support. Off by default.
        "enabled": False,
        "require_portfolio": True,
        "title_include": ["designer", "ux", "ui/ux", "ux/ui", "product design",
                          "visual design", "interaction design", "design lead"],
        "title_exclude": [],
        "seniority_include": [],
        "seniority_exclude": ["intern", "director", "vp", "vice president", "head of", "chief"],
    },
    "llm": {
        # "claude-code": every LLM step runs `claude -p` on the user's Claude
        # subscription (no API keys). Any other value selects the legacy
        # API-key providers, which are disabled unless chosen explicitly.
        "provider": "claude-code",
        # Model per stage: haiku | sonnet | opus.
        "models": {"enrich": "sonnet", "score": "sonnet", "tailor": "sonnet",
                   "cover": "sonnet", "review": "sonnet", "track": "sonnet",
                   "apply": "sonnet"},
        "score_batch_size": 8,
        "timeout_seconds": 600,
        # On a usage-limit response: "stop" the run, or "wait" for the reset.
        "on_usage_limit": "stop",
        # Max tailored packages per local calendar day, and separately max
        # live submissions per day.
        "daily_cap": 15,
        # Max automatic sonnet -> opus escalations per local day.
        "opus_daily_cap": 5,
    },
    "location": {
        # Remote postings must cover the candidate's region (see scoring/regions.py).
        "remote_region_rule": True,
        "allowed_regions": [],  # empty = the region of your own state
        "regions": {
            "west": {"states": ["WA", "OR", "CA", "NV", "ID", "MT", "WY", "UT", "CO", "AZ", "NM", "AK", "HI"], "time_zones": ["pacific", "mountain"]},
            "central": {"states": ["ND", "SD", "NE", "KS", "OK", "TX", "MN", "IA", "MO", "AR", "LA", "WI", "IL", "MS", "AL", "TN"], "time_zones": ["central"]},
            "east": {"states": ["MI", "IN", "OH", "KY", "WV", "VA", "NC", "SC", "GA", "FL", "PA", "NY", "NJ", "DE", "MD", "DC", "CT", "RI", "MA", "VT", "NH", "ME"], "time_zones": ["eastern"]},
        },
    },
    "apply": {
        # "generated": upload the tailored resume. "file": upload resume_file
        # (default ~/.applypilot/resume.pdf) for every application instead.
        # Minutes a paused application waits for you (captcha, login...) before
        # it is moved to the manual list and the queue goes on. 0 = wait forever.
        "pause_minutes": 15,
        # Paused applications that may sit in their own browser window while
        # the rest of the queue goes on in another. 0 = wait instead.
        "max_waiting_browsers": 3,
        # False: application forms get the real demographic answers from
        # profile.json, never "decline to answer". True: declining is allowed.
        "decline_demographics": False,
        "resume_upload": "generated",
        "resume_file": "",
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def settings_path():
    return config.APP_DIR / SETTINGS_FILE_NAME


def load_settings() -> dict[str, Any]:
    """Return the effective settings (defaults + the user's settings.yaml)."""
    import yaml

    path = settings_path()
    user: dict = {}
    if path.exists():
        try:
            user = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            log.warning("Ignoring unreadable %s: %s", path, exc)
            user = {}
        if not isinstance(user, dict):
            log.warning("Ignoring %s: top level must be a mapping", path)
            user = {}
    return _deep_merge(DEFAULT_SETTINGS, user)


def get(dotted: str, default: Any = None) -> Any:
    """Look up one setting by dotted path, e.g. get("resume.header_title")."""
    node: Any = load_settings()
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def min_score() -> int:
    """The tailor / apply score threshold (settings scoring.min_score)."""
    default = DEFAULT_SETTINGS["scoring"]["min_score"]
    value = (load_settings().get("scoring") or {}).get("min_score")
    try:
        value = int(value)
    except (TypeError, ValueError):
        if value is not None:
            log.warning("scoring.min_score %r is not a number; using %d", value, default)
        return default
    return min(10, max(1, value))
