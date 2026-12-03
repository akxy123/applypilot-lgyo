"""The user must actually hear about a pause, on Windows too."""

from applypilot.apply import hitl

NASTY = 'Designer"; Remove-Item x; "$(calc)'


def _capture(monkeypatch, system):
    calls = []
    monkeypatch.setattr(hitl.platform, "system", lambda: system)
    monkeypatch.setattr(hitl.subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw)))
    monkeypatch.setattr(hitl.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)))
    hitl._send_desktop_notification("ApplyPilot", NASTY)
    return calls[0]


def test_windows_gets_a_notification_with_the_text_kept_out_of_the_script(monkeypatch):
    cmd, kwargs = _capture(monkeypatch, "Windows")
    assert cmd[0] == "powershell"
    assert NASTY not in " ".join(cmd)
    assert kwargs["env"]["APPLYPILOT_NOTE_BODY"] == NASTY


def test_mac_passes_the_text_as_arguments(monkeypatch):
    cmd, _ = _capture(monkeypatch, "Darwin")
    assert cmd[0] == "osascript" and cmd[-1] == NASTY
    assert NASTY not in cmd[2]
