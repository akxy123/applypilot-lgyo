"""The candidate's optional pay preferences from profile.json.

``compensation.target_base``, ``target_ote`` and ``floor_base`` are all
optional. An older profile's ``salary_expectation`` counts as the target base.
"""

from __future__ import annotations

import re


def amount(value) -> int | None:
    """A yearly figure from "85,000", "$85k" or 85000; None for blank or "n/a"."""
    m = re.fullmatch(r"\s*\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(k)?\s*", str(value or ""), re.IGNORECASE)
    if not m:
        return None
    number = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
    return int(number) or None


def preference(profile: dict | None) -> dict:
    comp = (profile or {}).get("compensation") or {}
    currency = str(comp.get("salary_currency") or "")
    return {
        "base": amount(comp.get("target_base")) or amount(comp.get("salary_expectation")),
        "ote": amount(comp.get("target_ote")),
        "floor": amount(comp.get("floor_base")),
        "currency": currency if currency.isalpha() and len(currency) == 3 else "USD",
    }
