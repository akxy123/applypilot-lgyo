"""Fix 12: the claude-code provider, billing safety, usage limits, token usage."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from applypilot import claude_code as cc

LEAKY = {name: "leak-me" for name in cc.AUTH_ENV_VARS}


def _ok(result="OK", **extra):
    data = {"type": "result", "subtype": "success", "is_error": False, "result": result,
            "usage": {"input_tokens": 12, "output_tokens": 34, "cache_read_input_tokens": 5,
                      "cache_creation_input_tokens": 6}, "total_cost_usd": 0.01}
    data.update(extra)
    return json.dumps(data)


@pytest.fixture
def capture(monkeypatch, tmp_db):
    tmp_db()
    for k, v in LEAKY.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(cc, "claude_executable", lambda: "claude")
    calls = []

    def fake_run(cmd, **kw):
        calls.append({"cmd": cmd, **kw})
        files = list(__import__("pathlib").Path(kw["cwd"]).iterdir())
        calls[-1]["cwd_files"] = sorted(p.name for p in files)
        return SimpleNamespace(returncode=0, stdout=calls[-1].get("stdout", _ok()), stderr="")

    monkeypatch.setattr(cc, "_run_claude", fake_run)
    return calls


def test_default_provider_is_claude_code(tmp_db):
    tmp_db()
    from applypilot.llm import get_client
    client = get_client(stage="score")
    assert isinstance(client, cc.ClaudeCodeClient)
    assert client.model == "sonnet"
    assert get_client(quality=True).stage == "tailor"


def test_call_is_minimal_and_isolated(capture):
    client = cc.ClaudeCodeClient("cover")
    out = client.chat([{"role": "system", "content": "SYSTEM RULES"},
                       {"role": "user", "content": "JOB TEXT"}])
    assert out == "OK"
    call = capture[0]
    cmd = call["cmd"]
    for flag in ("-p", "--output-format", "--tools", "--setting-sources",
                 "--strict-mcp-config", "--no-session-persistence", "--system-prompt-file"):
        assert flag in cmd, flag
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--setting-sources") + 1] == ""
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--model") + 1] == "sonnet"
    assert "--bare" not in cmd  # --bare only authenticates with an API key
    assert call["input"] == "JOB TEXT"
    assert call["cwd_files"] == [".system_prompt.txt"]  # empty temp dir + prompt file


def test_no_auth_variable_leaks_into_any_claude_subprocess(capture, monkeypatch):
    cc.ClaudeCodeClient("score").ask("hi")
    env = capture[0]["env"]
    leaked = [k for k in cc.AUTH_ENV_VARS if k in env]
    assert leaked == [], leaked

    # Apply's Claude sessions use the same stripped environment.
    from applypilot.apply import launcher
    seen = {}
    fake_stdin = SimpleNamespace(write=lambda _s: None, close=lambda: None)
    monkeypatch.setattr(launcher.subprocess, "Popen",
                        lambda cmd, **kw: seen.update(kw) or SimpleNamespace(pid=1, stdin=fake_stdin))
    launcher._run_mini_task(0, 9222, "do something")
    leaked = [k for k in cc.AUTH_ENV_VARS if k in seen["env"]]
    assert leaked == [], leaked
    src = __import__("inspect").getsource(launcher)
    assert "os.environ.copy()" not in src


def test_usage_limit_stops_and_saves_reset(capture, monkeypatch, tmp_path):
    limit = json.dumps({"is_error": True, "result": "Claude AI usage limit reached|1893456000",
                        "api_error_status": 429})
    monkeypatch.setattr(cc, "_run_claude",
                        lambda cmd, **kw: SimpleNamespace(returncode=1, stdout=limit, stderr=""))
    with pytest.raises(cc.UsageLimitReached) as exc:
        cc.ClaudeCodeClient("score").ask("hi")
    assert exc.value.resets_at.year == 2030
    saved = json.loads((tmp_path / cc.USAGE_LIMIT_FILE).read_text(encoding="utf-8"))
    assert saved["resets_at"].startswith("2030-01-01")
    # The next call stops immediately without spending another request.
    monkeypatch.setattr(cc, "_run_claude", lambda *a, **k: pytest.fail("called after limit"))
    with pytest.raises(cc.UsageLimitReached):
        cc.ClaudeCodeClient("tailor").ask("hi")


def test_usage_limit_never_falls_back(capture, monkeypatch, tmp_path):
    from applypilot.llm import get_client
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    limit = json.dumps({"is_error": True, "result": "You've hit your limit · resets 3pm"})
    monkeypatch.setattr(cc, "_run_claude",
                        lambda cmd, **kw: SimpleNamespace(returncode=1, stdout=limit, stderr=""))
    with pytest.raises(cc.UsageLimitReached):
        get_client(stage="score").ask("hi")


def test_token_usage_recorded_per_stage(capture, tmp_db):
    conn = tmp_db()
    cc.ClaudeCodeClient("tailor").ask("hi")
    row = conn.execute("SELECT stage, model, input_tokens, output_tokens, cache_read_tokens "
                       "FROM llm_usage").fetchone()
    assert tuple(row) == ("tailor", "sonnet", 12, 34, 5)


def test_models_configurable_per_stage(tmp_db, tmp_path):
    tmp_db()
    (tmp_path / "settings.yaml").write_text("llm:\n  models:\n    tailor: opus\n    score: haiku\n",
                                            encoding="utf-8")
    assert cc.model_for("tailor") == "opus"
    assert cc.model_for("score") == "haiku"
    assert cc.model_for("cover") == "sonnet"
    (tmp_path / "settings.yaml").write_text("llm:\n  models:\n    tailor: gpt-4\n", encoding="utf-8")
    with pytest.raises(ValueError):
        cc.model_for("tailor")


def test_tests_cannot_call_real_claude(tmp_db):
    tmp_db()
    with pytest.raises(AssertionError):
        cc._run_claude(["claude", "-p"])
    assert subprocess.run is not cc._run_claude  # only the provider hook is blocked


def test_doctor_reports_plan_and_warns_on_api_key(tmp_db, monkeypatch):
    from typer.testing import CliRunner

    from applypilot.cli import app
    tmp_db()
    monkeypatch.setattr(cc, "auth_status", lambda: {"loggedIn": True, "authMethod": "claude.ai",
                                                     "subscriptionType": "pro"})
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    out = CliRunner().invoke(app, ["doctor"]).output
    assert "Claude plan login" in out and "(pro)" in out
    assert "ANTHROPIC_API_KEY set" in out
    assert "sk-test" not in out


def test_init_wizard_asks_for_no_api_keys(tmp_db, monkeypatch, tmp_path):
    from applypilot.wizard import init as wizard
    tmp_db()
    asked = []
    monkeypatch.setattr(wizard.Prompt, "ask", lambda *a, **k: asked.append(a) or "x")
    monkeypatch.setattr(wizard.Confirm, "ask", lambda *a, **k: asked.append(a) or True)
    monkeypatch.setattr(wizard.shutil, "which", lambda name: "/usr/bin/claude")
    monkeypatch.setattr(cc, "auth_status", lambda: {"loggedIn": True, "authMethod": "claude.ai",
                                                     "subscriptionType": "pro"})
    wizard._setup_ai_features()
    wizard._setup_auto_apply()
    assert not any("key" in str(a).lower() for a in asked), asked
    assert not (tmp_path / ".env").exists()


def test_readme_documents_no_api_keys():
    from pathlib import Path
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8").lower()
    for word in ("gemini", "openai", "deepseek", "capsolver", "api key (free)"):
        assert word not in readme, word
