"""searches.yaml location filters are honoured in both layouts."""

import pytest

from applypilot import config
from applypilot.discovery import jobspy, smartextract, workday


def _ok(cfg, location):
    return jobspy._location_ok(location, *jobspy._load_location_config(cfg))


def test_example_layout_is_read():
    cfg = {"location": {"accept_patterns": ["Austin"], "reject_patterns": ["London"]}}
    assert _ok(cfg, "Austin, TX")
    assert not _ok(cfg, "London, UK")
    assert not _ok(cfg, "Denver, CO")


def test_no_patterns_keeps_every_searched_location():
    assert _ok({"locations": [{"location": "Austin, TX"}]}, "Austin, TX, US")


@pytest.mark.parametrize("module", [workday, smartextract])
def test_other_sources_share_the_reader(module):
    loader = module._load_location_filter
    assert loader({"location_accept": ["Austin"]}) == config.location_filter({"location_accept": ["Austin"]})
