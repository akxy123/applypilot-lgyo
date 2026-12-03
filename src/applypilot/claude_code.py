"""Claude Code provider: every LLM step runs through `claude -p` on the
user's own Claude subscription. No API keys.

Each call is minimal and isolated:
- run from a fresh, empty temporary directory (no project CLAUDE.md);
- ``--tools ""`` (no tools), ``--setting-sources ""`` (no user/project
  settings or hooks), ``--strict-mcp-config`` (no MCP servers),
  ``--no-session-persistence``;
- the stage's prompt goes in via ``--system-prompt-file`` and stdin only.
  (``--bare`` is NOT used: it authenticates only with ANTHROPIC_API_KEY,
  i.e. API billing, never the subscription login.)

Billing safety: every claude subprocess (here and in apply) gets an
environment with all variables that would switch Claude Code to API or
third-party billing removed (see AUTH_ENV_VARS).

Usage limits: a usage-limit response raises UsageLimitReached, the reset
time is saved to usage_limit.json and printed, and the run stops or waits
(settings llm.on_usage_limit). There is never a fallback to another provider.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from applypilot import config

log = logging.getLogger(__name__)

ALLOWED_MODELS = ("haiku", "sonnet", "opus")
STAGES = ("enrich", "score", "tailor", "cover", "review", "track", "apply")
USAGE_LIMIT_FILE = "usage_limit.json"

# Variables that make Claude Code bill an API account or a cloud provider
# instead of the user's subscription, or mark a nested session.
AUTH_ENV_VARS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_BEDROCK_BASE_URL",
    "ANTHROPIC_VERTEX_BASE_URL",
    "ANTHROPIC_VERTEX_PROJECT_ID",
    "ANTHROPIC_FOUNDRY_API_KEY",
    "ANTHROPIC_FOUNDRY_BASE_URL",
    "ANTHROPIC_FOUNDRY_RESOURCE",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "AWS_BEARER_TOKEN_BEDROCK",
    "CLAUDE_CODE_API_KEY_HELPER_TTL_MS",
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
)


class UsageLimitReached(RuntimeError):
    """Claude Code reported that the subscription's usage limit is reached."""

    def __init__(self, message: str, resets_at: datetime | None = None):
        super().__init__(message)
        self.resets_at = resets_at


class ClaudeCodeError(RuntimeError):
    """A claude -p call failed for a reason other than the usage limit."""


def _run_claude(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    """The single place a `claude` process is started (tests replace this)."""
    return subprocess.run(cmd, check=False, **kwargs)


def claude_subprocess_env(base: dict | None = None) -> dict:
    """A copy of the environment that cannot switch Claude Code to API billing."""
    env = dict(os.environ if base is None else base)
    for key in AUTH_ENV_VARS:
        env.pop(key, None)
    return env


def auth_vars_present(base: dict | None = None) -> list[str]:
    env = os.environ if base is None else base
    return [k for k in AUTH_ENV_VARS
            if env.get(k) and k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")]


def claude_executable() -> str:
    exe = shutil.which("claude")
    if not exe:
        raise ClaudeCodeError("Claude Code CLI not found on PATH. Install it and run `claude` once to log in.")
    return exe


def auth_status() -> dict:
    """`claude auth status` as a dict ({} if it cannot be read)."""
    try:
        out = _run_claude(
            [claude_executable(), "auth", "status"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60, env=claude_subprocess_env(),
        )
        return json.loads(out.stdout or "{}")
    except (ClaudeCodeError, OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return {}


# ── Settings helpers ──────────────────────────────────────────────────────

def _llm_settings() -> dict:
    from applypilot import settings
    return settings.load_settings().get("llm") or {}


def model_for(stage: str) -> str:
    """The configured model for a stage; never below sonnet unless the user set haiku."""
    models = _llm_settings().get("models") or {}
    model = str(models.get(stage) or models.get("default") or "sonnet").lower()
    if model not in ALLOWED_MODELS:
        raise ValueError(f"settings llm.models.{stage} must be one of {ALLOWED_MODELS}, got {model!r}")
    return model


# ── Usage-limit state ─────────────────────────────────────────────────────

_LIMIT_PATTERNS = re.compile(
    r"usage limit|hit your limit|limit reached|limit will reset|out of (extra )?usage|"
    r"rate[_ ]limit|too many requests|weekly limit|session limit",
    re.IGNORECASE,
)


def _parse_reset(text: str) -> datetime | None:
    """Reset time from a usage-limit message, if it states one."""
    m = re.search(r"\|(\d{10})\b", text or "")
    if m:
        return datetime.fromtimestamp(int(m.group(1)), tz=UTC)
    m = re.search(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text or "", re.IGNORECASE)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        ampm = (m.group(3) or "").lower()
        if ampm == "pm" and hour < 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
        now = datetime.now().astimezone()
        reset = now.replace(hour=hour % 24, minute=minute, second=0, microsecond=0)
        if reset <= now:
            reset += timedelta(days=1)
        return reset.astimezone(UTC)
    return None


def _limit_path() -> Path:
    return config.APP_DIR / USAGE_LIMIT_FILE


def save_usage_limit(message: str, resets_at: datetime | None) -> None:
    data = {"hit_at": datetime.now(UTC).isoformat(),
            "resets_at": resets_at.isoformat() if resets_at else None,
            "message": message[:300]}
    try:
        _limit_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        log.warning("Could not save usage-limit state", exc_info=True)


def current_usage_limit() -> dict | None:
    """The saved usage-limit state if it has not reset yet, else None."""
    path = _limit_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    resets = data.get("resets_at")
    if resets:
        if datetime.fromisoformat(resets) <= datetime.now(UTC):
            return None
    elif datetime.fromisoformat(data["hit_at"]) < datetime.now(UTC) - timedelta(hours=1):
        return None  # no reset time given: retry after an hour
    return data


def format_reset(resets_at: datetime | None) -> str:
    if not resets_at:
        return "unknown (retry later)"
    return resets_at.astimezone().strftime("%Y-%m-%d %H:%M %Z")


def _respect_saved_limit() -> None:
    state = current_usage_limit()
    if not state:
        return
    resets = datetime.fromisoformat(state["resets_at"]) if state.get("resets_at") else None
    if (_llm_settings().get("on_usage_limit") or "stop") == "wait":
        until = resets or datetime.now(UTC) + timedelta(hours=1)
        wait = max(0.0, (until - datetime.now(UTC)).total_seconds()) + 30
        log.warning("Claude usage limit reached; waiting until %s", format_reset(until))
        time.sleep(wait)
        return
    raise UsageLimitReached(f"Claude usage limit reached; resets {format_reset(resets)}", resets)


# ── Token usage recording ─────────────────────────────────────────────────

def record_usage(stage: str, model: str, data: dict, duration_ms: int | None) -> None:
    usage = data.get("usage") or {}
    try:
        from applypilot.database import get_connection
        conn = get_connection()
        conn.execute(
            "INSERT INTO llm_usage (ts, stage, model, input_tokens, output_tokens, "
            "cache_read_tokens, cache_creation_tokens, cost_usd, duration_ms, is_error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (datetime.now(UTC).isoformat(), stage, model,
             int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0),
             int(usage.get("cache_read_input_tokens") or 0),
             int(usage.get("cache_creation_input_tokens") or 0),
             float(data.get("total_cost_usd") or 0.0), duration_ms,
             1 if data.get("is_error") else 0),
        )
        conn.commit()
    except Exception:  # recording must never break a pipeline stage
        log.debug("Could not record token usage", exc_info=True)


# ── The client ────────────────────────────────────────────────────────────

def _split_messages(messages: list[dict]) -> tuple[str, str]:
    system = "\n\n".join(m.get("content", "") for m in messages if m.get("role") == "system")
    turns = [m for m in messages if m.get("role") != "system"]
    if len(turns) == 1:
        return system, turns[0].get("content", "")
    parts = [f"[{m.get('role', 'user').upper()}]\n{m.get('content', '')}" for m in turns]
    return system, "\n\n".join(parts)


class ClaudeCodeClient:
    """Drop-in for LLMClient.chat/ask that calls `claude -p` once per request."""

    provider = "claude-code"

    def __init__(self, stage: str, model: str | None = None, timeout: int | None = None):
        self.stage = stage
        self.model = model or model_for(stage)
        if self.model not in ALLOWED_MODELS:
            raise ValueError(f"model must be one of {ALLOWED_MODELS}")
        self.timeout = int(timeout or _llm_settings().get("timeout_seconds") or 600)
        self.last_usage: dict = {}

    def build_command(self, system_file: str | None) -> list[str]:
        cmd = [claude_executable(), "-p", "--output-format", "json", "--model", self.model,
               "--tools", "", "--setting-sources", "", "--strict-mcp-config",
               "--no-session-persistence"]
        if system_file:
            cmd += ["--system-prompt-file", system_file]
        return cmd

    def chat(self, messages: list[dict], max_tokens: int | None = None,
             temperature: float | None = None, **_ignored) -> str:
        # max_tokens / temperature are API parameters; claude -p manages its own.
        _respect_saved_limit()
        system, prompt = _split_messages(messages)
        with tempfile.TemporaryDirectory(prefix="applypilot-cc-") as workdir:
            system_file = None
            if system:
                system_file = str(Path(workdir) / ".system_prompt.txt")
                Path(system_file).write_text(system, encoding="utf-8")
                # the prompt file is the only thing in the directory
            t0 = time.monotonic()
            try:
                proc = _run_claude(
                    self.build_command(system_file), input=prompt, capture_output=True,
                    text=True, encoding="utf-8", errors="replace", cwd=workdir,
                    env=claude_subprocess_env(), timeout=self.timeout,
                )
            except subprocess.TimeoutExpired as exc:
                raise ClaudeCodeError(f"claude -p timed out after {self.timeout}s ({self.stage})") from exc
            duration_ms = int((time.monotonic() - t0) * 1000)
        return self._handle_output(proc.returncode, proc.stdout, proc.stderr, duration_ms)

    def _handle_output(self, returncode: int, stdout: str, stderr: str, duration_ms: int | None) -> str:
        data: dict = {}
        try:
            data = json.loads(stdout or "{}")
        except json.JSONDecodeError:
            data = {}
        text = str(data.get("result") or "")
        blob = " ".join([text, stdout or "", stderr or ""])
        is_error = bool(data.get("is_error")) or returncode != 0 or not data
        if data:
            self.last_usage = data.get("usage") or {}
            record_usage(self.stage, self.model, data, duration_ms)
        if is_error and (data.get("api_error_status") == 429 or _LIMIT_PATTERNS.search(blob)):
            resets = _parse_reset(blob)
            save_usage_limit(text or blob.strip()[:300], resets)
            msg = f"Claude usage limit reached during {self.stage}; resets {format_reset(resets)}"
            log.error(msg)
            raise UsageLimitReached(msg, resets)
        if is_error:
            raise ClaudeCodeError(
                f"claude -p failed ({self.stage}, exit {returncode}): {(text or stderr or stdout)[:300]}")
        return text

    def ask(self, prompt: str, **kwargs) -> str:
        return self.chat([{"role": "user", "content": prompt}], **kwargs)

    def close(self) -> None:
        pass
