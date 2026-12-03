"""Apply can start Claude Code and the npx MCP servers on Windows."""

import inspect

from applypilot.apply import launcher


def test_npx_runs_through_cmd_on_windows(monkeypatch):
    monkeypatch.setattr(launcher.platform, "system", lambda: "Windows")
    assert launcher._npx_server(["-y", "pkg"]) == {"command": "cmd", "args": ["/c", "npx", "-y", "pkg"]}


def test_npx_runs_directly_elsewhere(monkeypatch):
    monkeypatch.setattr(launcher.platform, "system", lambda: "Linux")
    assert launcher._npx_server(["pkg"]) == {"command": "npx", "args": ["pkg"]}


def test_mcp_config_uses_the_wrapper(monkeypatch):
    monkeypatch.setattr(launcher.platform, "system", lambda: "Windows")
    servers = launcher._make_mcp_config(9222)["mcpServers"]
    assert {s["command"] for s in servers.values()} == {"cmd"}


def test_agent_is_started_by_resolved_path():
    source = inspect.getsource(launcher.run_job)
    assert "claude_executable()," in source
