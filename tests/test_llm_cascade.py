"""Tests for the LLM client cascade and exhaustion state machine.

Covers:
- Exhausted models are skipped within the cooldown window
- Exhaustion clears after the cooldown period
- All models exhausted: client clears state and retries
- Failed _try_entry marks model exhausted and falls through to next
- _build_fallback_chain returns quality vs fast model sets correctly
- _build_fallback_chain raises RuntimeError when no keys are configured
"""

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


def _make_client(n_models: int = 2):
    """Instantiate an LLMClient with fake models injected directly into the chain."""
    from applypilot.llm import LLMClient, ModelEntry

    # Patch _build_fallback_chain to return fake models so no real API keys needed
    fake_chain = [
        ModelEntry(f"fake-model-{i}", "openai_compat", "https://fake.api/v1", "fake-key")
        for i in range(n_models)
    ]
    with patch("applypilot.llm._build_fallback_chain", return_value=fake_chain):
        client = LLMClient(
            base_url="https://fake.api/v1",
            model="fake-model-0",
            api_key="fake-key",
        )
    return client


class TestModelExhaustion(unittest.TestCase):
    """Exhausted models are skipped; exhaustion clears after cooldown."""

    def test_exhausted_model_skipped(self):
        """A parked model (exhausted until a future time) is not tried."""
        client = _make_client(2)
        first_name = client._fallback_chain[0].name
        second_name = client._fallback_chain[1].name

        client._exhausted[first_name] = time.time() + 300  # parked for 5 more minutes

        tried = []

        def fake_try(entry, messages, temperature, max_tokens, is_last):
            tried.append(entry.name)
            return "ok"

        with patch.object(client, "_try_entry", side_effect=fake_try):
            client.chat([{"role": "user", "content": "hello"}])

        self.assertNotIn(first_name, tried, "Exhausted model should not have been tried")
        self.assertIn(second_name, tried, "Non-exhausted model should have been tried")

    def test_exhausted_model_retried_after_cooldown(self):
        """A model whose parking time has passed is eligible again."""
        client = _make_client(2)
        first_name = client._fallback_chain[0].name

        # Parked until a moment ago
        client._exhausted[first_name] = time.time() - 1

        tried = []

        def fake_try(entry, messages, temperature, max_tokens, is_last):
            tried.append(entry.name)
            return "ok"

        with patch.object(client, "_try_entry", side_effect=fake_try):
            client.chat([{"role": "user", "content": "hello"}])

        self.assertIn(first_name, tried, "Model should be retried after cooldown expires")

    def test_exhaustion_clears_when_all_exhausted(self):
        """When every model is exhausted, the client clears state and retries all."""
        client = _make_client(2)
        now = time.time()
        for m in client._fallback_chain:
            client._exhausted[m.name] = now + 300

        call_count = {"n": 0}

        def fake_try(entry, messages, temperature, max_tokens, is_last):
            call_count["n"] += 1
            return "ok"

        with patch.object(client, "_try_entry", side_effect=fake_try):
            result = client.chat([{"role": "user", "content": "hello"}])

        self.assertGreater(call_count["n"], 0, "At least one model should have been tried")
        self.assertEqual(result, "ok")

    def test_failed_try_falls_through_to_next(self):
        """Returning None from _try_entry causes the cascade to try the next model."""
        client = _make_client(2)
        first_name = client._fallback_chain[0].name
        second_name = client._fallback_chain[1].name
        call_order = []

        def fake_try(entry, messages, temperature, max_tokens, is_last):
            call_order.append(entry.name)
            if entry.name == first_name:
                return None  # simulate failure
            return "success from fallback"

        with patch.object(client, "_try_entry", side_effect=fake_try):
            result = client.chat([{"role": "user", "content": "test"}])

        self.assertIn(first_name, call_order)
        self.assertIn(second_name, call_order)
        self.assertEqual(result, "success from fallback")


class TestBuildFallbackChain(unittest.TestCase):
    """_build_fallback_chain returns different model sets for quality vs fast."""

    def _build(self, quality: bool) -> list[str]:
        with patch.dict("os.environ", {
            "GEMINI_API_KEY": "fake-gemini",
            "OPENAI_API_KEY": "fake-openai",
        }):
            from applypilot.llm import GEMINI_FAST_MODELS, GEMINI_QUALITY_MODELS, _build_fallback_chain
            primary = GEMINI_QUALITY_MODELS[0] if quality else GEMINI_FAST_MODELS[0]
            return [m.name for m in _build_fallback_chain(primary, quality=quality)]

    def test_fast_chain_includes_flash_or_mini(self):
        names = self._build(quality=False)
        self.assertTrue(
            any("flash" in n or "nano" in n or "mini" in n for n in names),
            f"Fast chain should include a flash/nano/mini model. Got: {names}",
        )

    def test_quality_chain_starts_with_quality_models(self):
        # Gemini Pro has no free-tier quota, so "quality" is the stronger flash tier.
        from applypilot.llm import GEMINI_QUALITY_MODELS
        names = self._build(quality=True)
        self.assertEqual(names[:len(GEMINI_QUALITY_MODELS)], list(GEMINI_QUALITY_MODELS))

    def test_no_retired_gemini_models_in_chains(self):
        for quality in (False, True):
            names = self._build(quality=quality)
            retired = [n for n in names if n.startswith(("gemini-2.0", "gemini-2.5", "gemini-1."))]
            self.assertEqual(retired, [], f"Retired models in chain: {retired}")

    def test_fast_and_quality_chains_differ(self):
        fast = self._build(quality=False)
        quality = self._build(quality=True)
        self.assertNotEqual(fast, quality, "Fast and quality chains should differ")

    def test_chain_nonempty_with_keys(self):
        names = self._build(quality=False)
        self.assertGreater(len(names), 0, "Should have at least one model when keys are set")

    def test_raises_without_api_keys(self):
        """RuntimeError is raised when no API keys are configured."""
        env_without_keys = {
            k: v for k, v in __import__("os").environ.items()
            if k not in ("GEMINI_API_KEY", "OPENAI_API_KEY",
                         "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "LLM_URL")
        }
        with patch.dict("os.environ", env_without_keys, clear=True):
            from applypilot.llm import _build_fallback_chain
            with self.assertRaises(RuntimeError):
                _build_fallback_chain("gemini-3.5-flash-lite", quality=False)


def _resp(status: int, json_body=None, headers=None):
    import httpx
    req = httpx.Request("POST", "https://fake.api/v1/chat/completions")
    return httpx.Response(status, json=json_body, headers=headers or {}, request=req)


class TestRetryAfterParsing(unittest.TestCase):
    """_retry_after_seconds reads headers and Gemini's RetryInfo body."""

    def test_retry_after_header_seconds(self):
        from applypilot.llm import _retry_after_seconds
        self.assertEqual(_retry_after_seconds(_resp(429, {}, {"Retry-After": "12"})), 12.0)

    def test_openai_reset_header(self):
        from applypilot.llm import _retry_after_seconds
        self.assertEqual(_retry_after_seconds(_resp(429, {}, {"x-ratelimit-reset-requests": "6m0s"})), 360.0)

    def test_gemini_retry_info_body(self):
        from applypilot.llm import _retry_after_seconds
        body = [{"error": {"code": 429, "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": []},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "25710s"},
        ]}}]
        self.assertEqual(_retry_after_seconds(_resp(429, body)), 25710.0)

    def test_no_hint(self):
        from applypilot.llm import _retry_after_seconds
        self.assertIsNone(_retry_after_seconds(_resp(429, {"error": {"message": "slow down"}})))

    def test_duration_formats(self):
        from applypilot.llm import _parse_duration
        self.assertEqual(_parse_duration("1h2m3s"), 3723.0)
        self.assertEqual(_parse_duration("1.5s"), 1.5)
        self.assertEqual(_parse_duration("250ms"), 0.25)
        self.assertIsNone(_parse_duration("soon"))


class TestRateLimitHandling(unittest.TestCase):
    """429s: short waits retry the same model, long waits park it."""

    def _client_with_responses(self, responses, n_models=2):
        client = _make_client(n_models)
        calls = []

        def fake_post(url, json=None, headers=None):
            calls.append(json["model"])
            return responses.pop(0)

        client._client.post = fake_post
        return client, calls

    def _ok(self):
        return _resp(200, {"choices": [{"message": {"content": "ok"}}]})

    def test_daily_quota_parks_model_and_falls_through(self):
        long_wait = {"error": {"details": [
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "25710s"}]}}
        client, calls = self._client_with_responses([_resp(429, long_wait), self._ok()])
        with patch("applypilot.llm.time.sleep") as sleep:
            self.assertEqual(client.ask("hi"), "ok")
        sleep.assert_not_called()
        self.assertEqual(calls, ["fake-model-0", "fake-model-1"])
        self.assertGreater(client._exhausted["fake-model-0"], time.time() + 25000)

    def test_short_retry_after_is_respected_on_same_model(self):
        client, calls = self._client_with_responses([_resp(429, {}, {"Retry-After": "7"}), self._ok()])
        with patch("applypilot.llm.time.sleep") as sleep:
            self.assertEqual(client.ask("hi"), "ok")
        self.assertEqual(calls, ["fake-model-0", "fake-model-0"])
        self.assertGreaterEqual(sleep.call_args[0][0], 7)

    def test_no_hint_uses_longer_backoff(self):
        client, _calls = self._client_with_responses([_resp(429, {}), self._ok()])
        with patch("applypilot.llm.time.sleep") as sleep:
            client.ask("hi")
        self.assertGreaterEqual(sleep.call_args[0][0], 10)


class TestNativeGeminiFallback(unittest.TestCase):
    """A Gemini 403 on the compat layer switches that model to the native API."""

    def test_403_switches_to_native_and_sticks(self):
        from applypilot.llm import LLMClient, ModelEntry
        chain = [ModelEntry("gemini-x", "gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "k")]
        with patch("applypilot.llm._build_fallback_chain", return_value=chain):
            client = LLMClient(base_url=chain[0].base_url, model="gemini-x", api_key="k")
        urls = []
        native_ok = _resp(200, {"candidates": [{"content": {"parts": [{"text": "native ok"}]}}]})

        def fake_post(url, json=None, headers=None):
            urls.append(url)
            if url.endswith("/chat/completions"):
                return _resp(403, {"error": {"message": "forbidden"}})
            self.assertEqual(headers.get("x-goog-api-key"), "k")
            self.assertNotIn("key=", url)
            self.assertEqual(json["systemInstruction"]["parts"][0]["text"], "sys")
            return native_ok

        client._client.post = fake_post
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
        self.assertEqual(client.chat(msgs), "native ok")
        self.assertEqual(client.chat(msgs), "native ok")
        self.assertEqual(sum(u.endswith("/chat/completions") for u in urls), 1,
                         "second call should go straight to native")


if __name__ == "__main__":
    unittest.main(verbosity=2)
