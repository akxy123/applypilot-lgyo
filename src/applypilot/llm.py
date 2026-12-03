"""
Unified LLM client for ApplyPilot.

Auto-detects provider from environment:
  GEMINI_API_KEY    -> Google Gemini (primary)
  OPENAI_API_KEY    -> OpenAI (fallback)
  ANTHROPIC_API_KEY -> Anthropic (fallback)
  LLM_URL           -> Local llama.cpp / Ollama compatible endpoint

LLM_MODEL env var overrides the default (fast) model for any provider.
LLM_MODEL_QUALITY env var sets a higher-quality model for critical steps
(resume tailoring, cover letters). Falls back to LLM_MODEL if not set.

When a model hits a 429 rate limit, the client automatically tries the
next model in the fallback chain — including cross-provider fallback to
OpenAI and Anthropic if their API keys are configured.
"""

import logging
import os
import time
from dataclasses import dataclass

import httpx

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Model registry — each entry knows its provider, endpoint, and API key
# ---------------------------------------------------------------------------

# Gemini models verified to answer on a free-tier key (2026-12-02). The 2.0 and
# 2.5 families now return 404 ("no longer available"), and the Pro models have
# a free-tier quota of 0, so neither belongs in a default chain.
GEMINI_FAST_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3-flash-preview")
GEMINI_QUALITY_MODELS = ("gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.1-flash-lite")
GEMINI_DEFAULT_MODEL = GEMINI_FAST_MODELS[0]

_GEMINI_COMPAT_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
_GEMINI_NATIVE_BASE = "https://generativelanguage.googleapis.com/v1beta"

# A rate-limit wait at or under this is slept through on the same model;
# anything longer (e.g. a daily quota) parks the model and moves down the chain.
_MAX_INLINE_WAIT = 60


def _parse_duration(value: str) -> float | None:
    """Parse '25710s', '1.5s', '6m0s', '1h2m3s' or a bare number of seconds."""
    value = (value or "").strip().lower()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        pass
    total, num = 0.0, ""
    units = {"h": 3600, "m": 60, "s": 1}
    i = 0
    while i < len(value):
        ch = value[i]
        if ch.isdigit() or ch == ".":
            num += ch
        elif value.startswith("ms", i):
            total += float(num or 0) / 1000
            num = ""
            i += 1
        elif ch in units and num:
            total += float(num) * units[ch]
            num = ""
        else:
            return None
        i += 1
    return total if not num else None


def _retry_after_seconds(resp: httpx.Response) -> float | None:
    """How long a 429 says to wait: Retry-After / X-RateLimit-Reset-Requests
    headers, or Gemini's RetryInfo.retryDelay in the JSON body."""
    header = resp.headers.get("retry-after")
    if header:
        secs = _parse_duration(header)
        if secs is None:
            try:
                from email.utils import parsedate_to_datetime
                secs = parsedate_to_datetime(header).timestamp() - time.time()
            except (TypeError, ValueError):
                secs = None
        if secs is not None:
            return max(0.0, secs)
    reset = _parse_duration(resp.headers.get("x-ratelimit-reset-requests", ""))
    if reset is not None:
        return reset
    try:
        data = resp.json()
    except ValueError:
        return None
    errors = data if isinstance(data, list) else [data]
    for item in errors:
        details = (item or {}).get("error", {}).get("details", []) if isinstance(item, dict) else []
        for det in details:
            if isinstance(det, dict) and det.get("@type", "").endswith("RetryInfo"):
                return _parse_duration(det.get("retryDelay", ""))
    return None


def _fmt_wait(seconds: float) -> str:
    seconds = round(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"
    if seconds >= 60:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds}s"


def _rate_limit_backoff(attempt: int) -> float:
    """Backoff for a 429 that gives no wait hint: 10s, 20s, 40s, capped at 60s."""
    return min(10 * 2 ** attempt, _MAX_INLINE_WAIT)


class _GeminiCompatForbidden(Exception):
    """Sentinel: Gemini's OpenAI-compat layer returned 403 for this model."""


@dataclass(frozen=True)
class ModelEntry:
    """A model with everything needed to call it."""
    name: str
    provider: str           # "gemini", "openai", "anthropic", "local"
    base_url: str
    api_key: str


def _build_fallback_chain(primary_model: str, quality: bool = False) -> list[ModelEntry]:
    """Build a cross-provider fallback chain starting from the primary model.

    Gemini models come first (free tier), then OpenAI (cheap), then Anthropic.
    Only includes providers whose API keys are configured.
    """
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    openai_key = os.environ.get("OPENAI_API_KEY", "")
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "")
    deepseek_key = os.environ.get("DEEPSEEK_API_KEY", "")
    gemini_url = "https://generativelanguage.googleapis.com/v1beta/openai"
    openai_url = "https://api.openai.com/v1"
    anthropic_url = "https://api.anthropic.com"
    deepseek_url = "https://api.deepseek.com/v1"

    # Gemini chains — use verified model IDs only. Each model has its own
    # free-tier daily quota, so a longer chain means more requests per day.
    if quality:
        gemini_models = list(GEMINI_QUALITY_MODELS)
    else:
        gemini_models = list(GEMINI_FAST_MODELS)

    # OpenAI fallbacks (cost-efficient)
    if quality:
        openai_models = ["gpt-4.1-mini", "gpt-4.1-nano"]
    else:
        openai_models = ["gpt-4.1-nano", "gpt-4.1-mini"]

    # Anthropic fallbacks (cost-efficient)
    if quality:
        anthropic_models = ["claude-sonnet-4-5-20250514", "claude-haiku-4-5-20251001"]
    else:
        anthropic_models = ["claude-haiku-4-5-20251001"]

    chain: list[ModelEntry] = []

    # Start from the primary model in the Gemini chain
    if gemini_key:
        started = False
        for m in gemini_models:
            if m == primary_model:
                started = True
            if started:
                chain.append(ModelEntry(m, "gemini", gemini_url, gemini_key))
        # If primary wasn't found in chain, add full chain
        if not started:
            chain.append(ModelEntry(primary_model, "gemini", gemini_url, gemini_key))
            for m in gemini_models:
                if m != primary_model:
                    chain.append(ModelEntry(m, "gemini", gemini_url, gemini_key))

    # DeepSeek fallbacks (cheap, OpenAI-compatible)
    if quality:
        deepseek_models = ["deepseek-chat"]
    else:
        deepseek_models = ["deepseek-chat"]

    # OpenAI fallbacks
    if openai_key:
        for m in openai_models:
            chain.append(ModelEntry(m, "openai", openai_url, openai_key))

    # DeepSeek fallbacks
    if deepseek_key:
        for m in deepseek_models:
            chain.append(ModelEntry(m, "deepseek", deepseek_url, deepseek_key))

    # Anthropic fallbacks
    if anthropic_key:
        for m in anthropic_models:
            chain.append(ModelEntry(m, "anthropic", anthropic_url, anthropic_key))

    # If nothing was added (no keys), raise
    if not chain:
        raise RuntimeError(
            "No LLM provider configured. "
            "Set GEMINI_API_KEY, OPENAI_API_KEY, DEEPSEEK_API_KEY, or ANTHROPIC_API_KEY."
        )

    return chain


# ---------------------------------------------------------------------------
# Provider detection (for primary model selection)
# ---------------------------------------------------------------------------

def _detect_provider(quality: bool = False) -> tuple[str, str, str]:
    """Return (base_url, model, api_key) for the primary provider."""
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    openai_key = os.environ.get("OPENAI_API_KEY", "")
    local_url = os.environ.get("LLM_URL", "")

    model_override = os.environ.get("LLM_MODEL", "")
    quality_model = os.environ.get("LLM_MODEL_QUALITY", "")

    if quality and quality_model:
        chosen_model = quality_model
    else:
        chosen_model = model_override

    if gemini_key and not local_url:
        return (
            "https://generativelanguage.googleapis.com/v1beta/openai",
            chosen_model or GEMINI_DEFAULT_MODEL,
            gemini_key,
        )
    if openai_key and not local_url:
        return (
            "https://api.openai.com/v1",
            chosen_model or "gpt-4.1-nano",
            openai_key,
        )
    if local_url:
        return (
            local_url.rstrip("/"),
            chosen_model or "local-model",
            os.environ.get("LLM_API_KEY", ""),
        )
    raise RuntimeError(
        "No LLM provider configured. "
        "Set GEMINI_API_KEY, OPENAI_API_KEY, or LLM_URL."
    )


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------

_MAX_RETRIES = 3
_TIMEOUT = 300  # seconds


class LLMClient:
    """Multi-provider LLM client with automatic model fallback."""

    def __init__(self, base_url: str, model: str, api_key: str,
                 quality: bool = False) -> None:
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.quality = quality
        self._fallback_chain = _build_fallback_chain(model, quality=quality)
        self._client = httpx.Client(timeout=_TIMEOUT)
        # model name -> epoch seconds until which it is skipped (quota, 404, ...)
        self._exhausted: dict[str, float] = {}
        # Gemini models whose OpenAI-compat endpoint returned 403; these go
        # straight to the native generateContent API from then on.
        self._native_gemini: set[str] = set()

        chain_names = [f"{e.name} ({e.provider})" for e in self._fallback_chain]
        log.info("Fallback chain (%s): %s",
                 "quality" if quality else "fast", " -> ".join(chain_names))

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> str:
        """Send a chat completion request with automatic cross-provider fallback."""
        # Qwen3 optimization
        if "qwen" in self.model.lower() and messages:
            first = messages[0]
            if first.get("role") == "user" and not first["content"].startswith("/no_think"):
                messages = [{"role": first["role"], "content": f"/no_think\n{first['content']}"}] + messages[1:]

        # Build list of models to try: skip recently exhausted ones
        now = time.time()
        entries_to_try = [
            e for e in self._fallback_chain
            if now >= self._exhausted.get(e.name, 0.0)
        ]
        if not entries_to_try:
            self._exhausted.clear()
            entries_to_try = list(self._fallback_chain)

        for idx, entry in enumerate(entries_to_try):
            is_last = (idx == len(entries_to_try) - 1)
            result = self._try_entry(entry, messages, temperature, max_tokens, is_last)
            if result is not None:
                return result

        raise RuntimeError(
            f"All models exhausted after trying: "
            f"{[e.name for e in entries_to_try]}. "
            "Wait a few minutes for rate limits to reset."
        )

    def _park(self, entry: ModelEntry, seconds: float, reason: str) -> None:
        """Skip this model for `seconds` and let chat() move down the chain."""
        self._exhausted[entry.name] = time.time() + seconds
        log.warning("%s/%s %s; skipping it for %s, trying next",
                    entry.provider, entry.name, reason, _fmt_wait(seconds))

    def _is_parked(self, entry: ModelEntry) -> bool:
        return time.time() < self._exhausted.get(entry.name, 0.0)

    def _handle_rate_limit(self, entry: ModelEntry, resp: httpx.Response,
                           attempt: int, is_last: bool) -> bool:
        """Handle a 429. Returns True to retry the same model (after sleeping),
        False to give up on it (parked for long waits) and move on."""
        wait = _retry_after_seconds(resp)
        if wait is not None and wait > _MAX_INLINE_WAIT:
            # e.g. Gemini free-tier daily quota: "retry in 7h8m"
            self._park(entry, wait, "rate limit with a long reset")
            return False
        if attempt >= _MAX_RETRIES - 1:
            if is_last:
                return False
            self._park(entry, wait if wait is not None else 300, "still rate-limited after retries")
            return False
        if wait is None:
            wait = _rate_limit_backoff(attempt)
        log.warning("%s/%s 429, retry in %s (%d/%d)", entry.provider, entry.name,
                    _fmt_wait(wait), attempt + 1, _MAX_RETRIES)
        time.sleep(wait + 0.5)
        return True

    def _try_entry(self, entry: ModelEntry, messages: list[dict],
                   temperature: float, max_tokens: int,
                   is_last: bool = False) -> str | None:
        """Try a single model entry. Dispatches to the right provider."""
        if entry.provider == "anthropic":
            return self._try_anthropic(entry, messages, temperature, max_tokens, is_last)
        else:
            return self._try_openai_compat(entry, messages, temperature, max_tokens, is_last)

    def _try_openai_compat(self, entry: ModelEntry, messages: list[dict],
                           temperature: float, max_tokens: int,
                           is_last: bool = False) -> str | None:
        """Try an OpenAI-compatible endpoint (Gemini, OpenAI, local)."""
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {entry.api_key}",
        }
        # DeepSeek deepseek-chat has an 8192 max output token limit
        if entry.provider == "deepseek":
            max_tokens = min(max_tokens, 8192)
        payload = {
            "model": entry.name,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        if entry.provider == "gemini" and entry.name in self._native_gemini:
            return self._try_native_gemini(entry, messages, temperature, max_tokens, is_last)

        for attempt in range(_MAX_RETRIES):
            try:
                resp = self._client.post(
                    f"{entry.base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                )
                if resp.status_code == 402:
                    # Payment Required — account out of credits
                    self._park(entry, 3600, "payment required (402)")
                    return None

                if resp.status_code == 403 and entry.provider == "gemini":
                    # Ported from Pickle-Pixel/ApplyPilot@de13c8c: some Gemini
                    # models (previews/experimental) aren't exposed on the
                    # OpenAI-compat layer but work on native generateContent.
                    log.warning("gemini/%s: compat endpoint returned 403, switching this model "
                                "to the native generateContent API", entry.name)
                    self._native_gemini.add(entry.name)
                    return self._try_native_gemini(entry, messages, temperature, max_tokens, is_last)

                if resp.status_code == 400:
                    body = resp.text.lower()
                    if "api_key_invalid" in body or "api key expired" in body:
                        self._park(entry, 300, "API key invalid/expired")
                        return None
                    # Any other 400 (content safety, model not found, malformed prompt)
                    # — don't mark exhausted (it's per-request, not a quota), just skip
                    if not is_last:
                        log.warning("%s/%s 400 Bad Request, trying next: %.120s",
                                    entry.provider, entry.name, resp.text)
                        return None

                if resp.status_code == 404:
                    # Retired / unknown model: no point retrying it soon.
                    self._park(entry, 3600, "model not found (404)")
                    return None

                if resp.status_code == 429:
                    if self._handle_rate_limit(entry, resp, attempt, is_last):
                        continue
                    if is_last and not self._is_parked(entry):
                        resp.raise_for_status()
                    return None

                if resp.status_code == 503 and attempt < _MAX_RETRIES - 1:
                    wait = 2 ** attempt
                    log.warning("%s/%s 503, retry in %ds", entry.provider, entry.name, wait)
                    time.sleep(wait)
                    continue

                resp.raise_for_status()
                data = resp.json()
                # Guard against malformed responses (null body, null choices, null content)
                if not isinstance(data, dict) or not data.get("choices"):
                    if not is_last:
                        log.warning("%s/%s: malformed response (no choices), trying next",
                                    entry.provider, entry.name)
                        return None
                    raise RuntimeError(
                        f"Malformed response from {entry.provider}/{entry.name}: "
                        f"no choices in {type(data).__name__}"
                    )
                text = data["choices"][0]["message"]["content"]
                if text is None:
                    # Model returned null content (refusal, tool_call, etc.)
                    if not is_last:
                        log.warning("%s/%s: null content in response, trying next",
                                    entry.provider, entry.name)
                        return None
                    raise RuntimeError(
                        f"Null content from {entry.provider}/{entry.name} "
                        f"(refusal: {data['choices'][0]['message'].get('refusal', 'none')})"
                    )

                if entry.name != self.model:
                    log.info("Used fallback %s/%s (primary: %s)",
                             entry.provider, entry.name, self.model)
                return text

            except httpx.TimeoutException:
                if attempt < _MAX_RETRIES - 1:
                    wait = 2 ** attempt
                    log.warning("%s/%s timeout, retry in %ds",
                                entry.provider, entry.name, wait)
                    time.sleep(wait)
                    continue
                if not is_last:
                    log.warning("%s/%s timeout after retries, trying next",
                                entry.provider, entry.name)
                    return None
                raise

        return None

    def _try_native_gemini(self, entry: ModelEntry, messages: list[dict],
                           temperature: float, max_tokens: int,
                           is_last: bool = False) -> str | None:
        """Call Gemini's native generateContent API (ported from
        Pickle-Pixel/ApplyPilot@de13c8c), converting OpenAI-style messages to
        contents/systemInstruction. The key goes in a header, not the URL."""
        contents: list[dict] = []
        system_parts: list[dict] = []
        for msg in messages:
            role, text = msg["role"], msg.get("content", "")
            if role == "system":
                system_parts.append({"text": text})
            elif role == "user":
                contents.append({"role": "user", "parts": [{"text": text}]})
            elif role == "assistant":
                contents.append({"role": "model", "parts": [{"text": text}]})

        payload: dict = {
            "contents": contents,
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": system_parts}
        headers = {"Content-Type": "application/json", "x-goog-api-key": entry.api_key}
        url = f"{_GEMINI_NATIVE_BASE}/models/{entry.name}:generateContent"

        for attempt in range(_MAX_RETRIES):
            try:
                resp = self._client.post(url, json=payload, headers=headers)
                if resp.status_code == 429:
                    if self._handle_rate_limit(entry, resp, attempt, is_last):
                        continue
                    if is_last and not self._is_parked(entry):
                        resp.raise_for_status()
                    return None
                if resp.status_code == 503 and attempt < _MAX_RETRIES - 1:
                    wait = 2 ** attempt
                    log.warning("gemini/%s (native) 503, retry in %ds", entry.name, wait)
                    time.sleep(wait)
                    continue
                if resp.status_code >= 400:
                    if not is_last:
                        log.warning("gemini/%s (native) HTTP %d, trying next: %.120s",
                                    entry.name, resp.status_code, resp.text)
                        if resp.status_code in (403, 404):
                            self._park(entry, 3600, f"unavailable on both endpoints ({resp.status_code})")
                        return None
                    raise RuntimeError(
                        f"Both Gemini endpoints failed for {entry.name}. Compat: 403 Forbidden. "
                        f"Native: {resp.status_code}: {resp.text[:200]}"
                    )
                data = resp.json()
                parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                if not text:
                    if not is_last:
                        log.warning("gemini/%s (native): empty response, trying next", entry.name)
                        return None
                    raise RuntimeError(f"Empty response from gemini/{entry.name} (native API)")
                if entry.name != self.model:
                    log.info("Used fallback gemini/%s (primary: %s)", entry.name, self.model)
                return text
            except httpx.TimeoutException:
                if attempt < _MAX_RETRIES - 1:
                    time.sleep(2 ** attempt)
                    continue
                if not is_last:
                    log.warning("gemini/%s (native) timeout after retries, trying next", entry.name)
                    return None
                raise
        return None

    def _try_anthropic(self, entry: ModelEntry, messages: list[dict],
                       temperature: float, max_tokens: int,
                       is_last: bool = False) -> str | None:
        """Try the Anthropic Messages API (different format from OpenAI)."""
        headers = {
            "Content-Type": "application/json",
            "x-api-key": entry.api_key,
            "anthropic-version": "2023-06-01",
        }

        # Convert OpenAI message format to Anthropic format
        # Extract system message if present
        system_text = ""
        api_messages = []
        for msg in messages:
            if msg["role"] == "system":
                system_text = msg["content"]
            else:
                api_messages.append({
                    "role": msg["role"],
                    "content": msg["content"],
                })

        # Anthropic requires at least one user message
        if not api_messages:
            return None

        payload: dict = {
            "model": entry.name,
            "messages": api_messages,
            "max_tokens": max_tokens,
        }
        if system_text:
            payload["system"] = system_text
        if temperature > 0:
            payload["temperature"] = temperature

        for attempt in range(_MAX_RETRIES):
            try:
                resp = self._client.post(
                    f"{entry.base_url}/v1/messages",
                    json=payload,
                    headers=headers,
                )
                if resp.status_code == 429:
                    if self._handle_rate_limit(entry, resp, attempt, is_last):
                        continue
                    if is_last and not self._is_parked(entry):
                        resp.raise_for_status()
                    return None

                if resp.status_code == 529 and attempt < _MAX_RETRIES - 1:
                    # Anthropic overloaded
                    wait = 2 ** attempt + 2
                    log.warning("anthropic/%s overloaded (529), retry in %ds",
                                entry.name, wait)
                    time.sleep(wait)
                    continue

                resp.raise_for_status()
                data = resp.json()

                # Extract text from Anthropic response format
                text_parts = []
                for block in data.get("content", []):
                    if block.get("type") == "text":
                        text_parts.append(block["text"])
                text = "\n".join(text_parts)

                if entry.name != self.model:
                    log.info("Used fallback anthropic/%s (primary: %s)",
                             entry.name, self.model)
                return text

            except httpx.TimeoutException:
                if attempt < _MAX_RETRIES - 1:
                    wait = 2 ** attempt
                    log.warning("anthropic/%s timeout, retry in %ds",
                                entry.name, wait)
                    time.sleep(wait)
                    continue
                if not is_last:
                    return None
                raise

        return None

    def ask(self, prompt: str, **kwargs) -> str:
        """Convenience: single user prompt -> assistant response."""
        return self.chat([{"role": "user", "content": prompt}], **kwargs)

    def close(self) -> None:
        self._client.close()


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------

_instance: LLMClient | None = None
_quality_instance: LLMClient | None = None


def provider() -> str:
    """The configured LLM provider: "claude-code" (default) or "api"."""
    from applypilot import settings
    return str((settings.load_settings().get("llm") or {}).get("provider") or "claude-code").lower()


def get_client(quality: bool = False, stage: str | None = None, model: str | None = None):
    """Return the client for an LLM step.

    With the default provider ("claude-code") this is a ClaudeCodeClient for
    ``stage`` that runs `claude -p` on the user's subscription; there is no
    fallback to any API provider. The legacy API-key providers below are
    used only when settings llm.provider is set to something else.

    Args:
        quality: Legacy hint (tailoring/cover letters) for the API providers;
                 picks the "tailor" stage when ``stage`` is not given.
        stage: enrich | score | tailor | cover | review | track.
        model: Override the stage's configured model (used by escalation).
    """
    if provider() == "claude-code":
        from applypilot.claude_code import ClaudeCodeClient
        return ClaudeCodeClient(stage or ("tailor" if quality else "score"), model=model)
    return _get_api_client(quality)


def _get_api_client(quality: bool = False) -> LLMClient:
    """Legacy API-key providers (Gemini / OpenAI / DeepSeek / Anthropic API)."""
    global _instance, _quality_instance

    if quality and os.environ.get("LLM_MODEL_QUALITY"):
        if _quality_instance is None:
            base_url, model, api_key = _detect_provider(quality=True)
            log.info("LLM quality provider: %s  model: %s", base_url, model)
            _quality_instance = LLMClient(base_url, model, api_key, quality=True)
        return _quality_instance

    if _instance is None:
        base_url, model, api_key = _detect_provider()
        log.info("LLM provider: %s  model: %s", base_url, model)
        _instance = LLMClient(base_url, model, api_key, quality=False)
    return _instance
