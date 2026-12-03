"""Describing resume work is not citing a second case study."""

import pytest

from applypilot.scoring.design_roles import case_study_errors

CHOSEN = {"title": "Reporting Dashboard Redesign", "url": "https://example.com/portfolio/dashboard"}
OTHER = {"title": "Mobile Onboarding Flow", "url": "https://example.com/portfolio/onboarding"}
PROFILE = {"case_studies": [CHOSEN, OTHER]}
BASE = "My Reporting Dashboard Redesign case study (https://example.com/portfolio/dashboard) covers it. "


def test_plain_description_of_the_same_work_is_allowed():
    letter = BASE + "At Globex I designed a mobile onboarding flow that raised completion."
    assert case_study_errors(letter, CHOSEN, PROFILE) == []


@pytest.mark.parametrize("second", [
    "See also Mobile Onboarding Flow.",
    "My mobile onboarding flow case study shows more.",
    "Another case study, mobile onboarding flow, shows more.",
    "More at https://example.com/portfolio/onboarding.",
])
def test_a_second_citation_is_still_rejected(second):
    assert case_study_errors(BASE + second, CHOSEN, PROFILE)
