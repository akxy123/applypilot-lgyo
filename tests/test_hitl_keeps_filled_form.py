"""Pausing must show the filled form, not load the page again."""

from applypilot.apply import human_review

FORM = "https://jobs.example.com/acme/apply"


def _run(monkeypatch, tabs, url=FORM):
    calls = []
    monkeypatch.setattr(human_review, "_cdp_list_targets", lambda port: tabs)
    monkeypatch.setattr("urllib.request.urlopen", lambda req, **kw: calls.append(getattr(req, "full_url", req)))
    assert human_review._navigate_chrome(9300, url)
    return calls


def _tab(ident, url):
    return {"type": "page", "id": ident, "url": url}


def test_an_open_form_is_only_brought_to_the_front(monkeypatch):
    calls = _run(monkeypatch, [_tab("home", "http://localhost:7380/home"), _tab("form", FORM + "?step=2")])
    assert calls == ["http://localhost:9300/json/activate/form"]


def test_a_form_that_moved_to_another_address_is_still_kept(monkeypatch):
    calls = _run(monkeypatch, [_tab("other", "https://ats.example.net/step/3")])
    assert calls == ["http://localhost:9300/json/activate/other"]


def test_with_nothing_open_the_page_is_loaded(monkeypatch):
    calls = _run(monkeypatch, [_tab("home", "http://localhost:7380/home")])
    assert calls[0] == f"http://localhost:9300/json/new?{FORM}"
