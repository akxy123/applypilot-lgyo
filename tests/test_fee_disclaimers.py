"""Fee rules ignore anti-fraud notices and negated statements."""

import pytest

from applypilot.scoring.red_flags import default_rules, evaluate


def _verdict(description):
    job = {"url": "u", "title": "Account Executive", "company": "Acme Analytics",
           "full_description": description}
    return evaluate(job, default_rules(), profile={}, others=[], excluded_titles=[])


@pytest.mark.parametrize("text", [
    "Globex will not ask you to purchase equipment.",
    "We will never ask candidates to pay a fee or buy a kit.",
    "Beware of recruiting scams that request a training fee.",
    "Phishing alert: messages demanding a registration fee are not from Acme Analytics.",
    "We won’t ask you to purchase equipment at any stage.",
    "There is no training fee.",
    "You do not need to buy a starter kit.",
    "*No recruitment agency working with Acme & Globex will ask candidates to pay a fee at any time.*",
    "It is against company policy for candidates to pay a fee.",
    ("Beware of job fraudsters! We use company email only. We do not interview by text, "
     "or ask for bank details, or to purchase equipment through us."),
])
def test_disclaimers_and_negations_are_not_fees(text):
    verdict = _verdict(text)
    assert verdict is None or verdict[1] != "applicant_fees", verdict


@pytest.mark.parametrize("text", [
    "New hires purchase a starter kit before the first shift.",
    "A training fee of $99 applies.",
    "No experience needed, just a one-time registration fee.",
    "This is not a scam: you pay a training fee once.",
    "Beware of scams.\nAll new agents pay an enrollment fee.",
    "Beware of scams.\n\nWe do not provide a laptop; you must purchase equipment.",
])
def test_real_fees_are_still_skipped(text):
    verdict = _verdict(text)
    assert verdict and verdict[:2] == ("skip", "applicant_fees"), verdict
