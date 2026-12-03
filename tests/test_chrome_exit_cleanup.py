"""Exiting a process that never opened a browser must not close someone else's."""

from applypilot.apply import chrome


def _record(monkeypatch):
    killed = []
    monkeypatch.setattr(chrome, "_kill_on_port", killed.append)
    monkeypatch.setattr(chrome, "_chrome_procs", {})
    return killed


def test_no_browser_launched_means_no_port_is_touched(monkeypatch):
    killed = _record(monkeypatch)
    monkeypatch.setattr(chrome, "_launched_ports", set(), raising=False)
    chrome.cleanup_on_exit()
    assert killed == []


def test_own_browser_ports_are_still_swept(monkeypatch):
    killed = _record(monkeypatch)
    monkeypatch.setattr(chrome, "_launched_ports", {9300}, raising=False)
    chrome.cleanup_on_exit()
    assert killed == [9300]
