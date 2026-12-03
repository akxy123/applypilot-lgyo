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


_DASHES = "-–—"
_POSTED = re.compile(
    r"(\$\s?\d[\d,]*(?:\.\d+)?\s?[kK]?)"
    rf"(?:\s?(?:[{_DASHES}]|to)\s?(\$?\s?\d[\d,]*(?:\.\d+)?\s?[kK]?))?")
_PAY_WORD = re.compile(
    r"\b(?:OTE|on[- ]target earnings|base salary|base pay|base|salary|compensation|pay range|"
    r"commission|per year|annually|per hour|hourly)\b|/yr|/hr", re.IGNORECASE)


def _posted_in(text: str) -> list[str]:
    """Pay figures a description states, each with the word that labels it."""
    found: list[str] = []
    text = (text or "").replace("\\", "").replace("*", "")
    for m in _POSTED.finditer(text):
        after = text[m.end():m.end() + 25]
        if re.match(r"\s?(?:million|billion|MM?\b|B\b)", after, re.IGNORECASE):
            continue  # funding or revenue, not pay
        before = re.split(r"[.\n|]", text[max(0, m.start() - 60):m.start()])[-1]
        labels = _PAY_WORD.findall(before) or _PAY_WORD.findall(re.split(r"[.$|]", after)[0])
        if not labels:
            continue
        top = amount((m.group(2) or m.group(1)).replace(" ", "")) or 0
        if top < 10000 and not re.search(r"hour|/hr", before + after, re.IGNORECASE):
            continue
        figure = m.group(1).strip() + (f" - {m.group(2).strip()}" if m.group(2) else "")
        label = next((w for w in labels if w.upper() == "OTE"), labels[-1])
        entry = f"{figure} ({label})"
        if entry not in found:
            found.append(entry)
    return found


def listed_salary(job: dict) -> str:
    """The pay the posting states: the salary field if it holds figures, else the description's."""
    field = str(job.get("salary") or "").strip()
    if re.search(r"\d", field):
        return field
    posted = _posted_in(job.get("applied_description") or job.get("full_description") or "")
    return "; ".join(posted[:3]) + " (from the description)" if posted else "not stated"
