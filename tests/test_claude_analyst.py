"""Stage D2 tests: Anthropic API client (claude_analyst.py).

Tests are grouped into classes:
  TestAPIKeyLoading          — credential loading from env / .env
  TestCallAPIDisabled        — returns disabled when not configured
  TestCallAPINoKey           — returns no_key when key missing
  TestCallAPIValidResponse   — parses a successful mocked response
  TestCallAPIHTTPErrors      — 429, 401, 500, 503 (retried), 400
  TestCallAPINetworkErrors   — timeout, URLError
  TestCallAPIInvalidResponse — malformed JSON, empty content, missing fields
  TestRateLimiting           — per-minute, per-day, monthly limits
  TestTokenLimits            — oversized input blocked, valid size allowed
  TestCredentialSafety       — key never in logs, results, or status output
  TestFailureIsolation       — never raises, monitoring engine unaffected

All tests use mocked HTTP responses. No real API credits are spent.
"""

from __future__ import annotations

import io
import json
import logging
import os
import socket
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(_ROOT))

import claude_analyst
from claude_analyst import (
    ANTHROPIC_API_URL,
    _estimate_input_tokens,
    _load_api_key,
    _safe_result,
    call_api,
    get_service_status,
    reset_state,
)


# ---------------------------------------------------------------- shared helpers

def _enabled_cfg(**overrides) -> dict:
    """Return a minimal config with claude_ai enabled."""
    base = {
        "enabled":                 True,
        "max_retries":             0,
        "retry_delay_seconds":     0,
        "request_timeout_seconds": 5,
        "rate_limit": {
            "max_requests_per_minute": 100,
            "max_requests_per_day":    1000,
            "max_requests_per_month":  10000,
        },
    }
    base.update(overrides)
    return {"claude_ai": base}


def _mock_urlopen(body: dict | bytes) -> MagicMock:
    """Return a MagicMock for urllib.request.urlopen returning body."""
    if isinstance(body, dict):
        body = json.dumps(body).encode()
    m = MagicMock()
    m.__enter__ = MagicMock(return_value=m)
    m.__exit__  = MagicMock(return_value=False)
    m.read.return_value = body
    return m


def _success_body(text: str = "Analysis complete.") -> dict:
    return {
        "type":    "message",
        "role":    "assistant",
        "content": [{"type": "text", "text": text}],
        "model":   "claude-haiku-5-5",
        "usage":   {"input_tokens": 42, "output_tokens": 18},
    }


def _logger() -> logging.Logger:
    return logging.getLogger("test_claude_analyst")


# ================================================================ API key loading

class TestAPIKeyLoading(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    def test_missing_key_returns_none(self):
        self.assertIsNone(_load_api_key())

    def test_key_from_env_var(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-test-abc123"
        self.assertEqual(_load_api_key(), "sk-test-abc123")

    def test_empty_key_returns_none(self):
        os.environ["ANTHROPIC_API_KEY"] = "   "
        self.assertIsNone(_load_api_key())

    def test_whitespace_stripped(self):
        os.environ["ANTHROPIC_API_KEY"] = "  sk-test-xyz  "
        self.assertEqual(_load_api_key(), "sk-test-xyz")


# ================================================================ Disabled

class TestCallAPIDisabled(unittest.TestCase):

    def setUp(self):
        reset_state()

    def test_no_claude_ai_block_returns_disabled(self):
        result = call_api([{"role": "user", "content": "hi"}], {}, _logger())
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "disabled")

    def test_explicit_enabled_false(self):
        cfg = {"claude_ai": {"enabled": False}}
        result = call_api([{"role": "user", "content": "hi"}], cfg, _logger())
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "disabled")

    def test_disabled_result_has_all_keys(self):
        result = call_api([{"role": "user", "content": "hi"}], {}, _logger())
        for key in ("available", "status", "content", "usage", "model", "error_code"):
            self.assertIn(key, result)


# ================================================================ No API key

class TestCallAPINoKey(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    def test_enabled_but_no_key_returns_no_key(self):
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "no_key")

    def test_no_key_safe_message_logged(self):
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        logger = logging.getLogger("test_no_key_log")
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        try:
            call_api([{"role": "user", "content": "hi"}], _enabled_cfg(), logger)
            log_text = output.getvalue()
            self.assertIn("ANTHROPIC_API_KEY", log_text)  # named but not revealed
        finally:
            logger.removeHandler(handler)


# ================================================================ Valid response

class TestCallAPIValidResponse(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-valid-key"

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    @patch("urllib.request.urlopen")
    def test_success_response_parsed(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body("Market looks bullish."))
        result = call_api(
            [{"role": "user", "content": "Analyse EURUSD."}],
            _enabled_cfg(), _logger(),
        )
        self.assertTrue(result["available"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["content"], "Market looks bullish.")
        self.assertEqual(result["model"], "claude-haiku-5-5")

    @patch("urllib.request.urlopen")
    def test_usage_tokens_recorded(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body())
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
        )
        self.assertIsNotNone(result["usage"])
        self.assertEqual(result["usage"]["input_tokens"], 42)
        self.assertEqual(result["usage"]["output_tokens"], 18)

    @patch("urllib.request.urlopen")
    def test_system_prompt_included_in_payload(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body())
        call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
            system="You are a helpful assistant.",
        )
        call_args = mock_open.call_args[0][0]  # urllib.request.Request object
        sent_body = json.loads(call_args.data.decode())
        self.assertIn("system", sent_body)
        self.assertEqual(sent_body["system"], "You are a helpful assistant.")

    @patch("urllib.request.urlopen")
    def test_max_tokens_sent_in_payload(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body())
        cfg = _enabled_cfg(max_output_tokens=200)
        call_api([{"role": "user", "content": "hi"}], cfg, _logger())
        call_args = mock_open.call_args[0][0]
        sent_body = json.loads(call_args.data.decode())
        self.assertEqual(sent_body["max_tokens"], 200)


# ================================================================ HTTP errors

class TestCallAPIHTTPErrors(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-key"

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    def _http_error(self, code: int, body: bytes = b"{}") -> urllib.error.HTTPError:
        return urllib.error.HTTPError(
            url=ANTHROPIC_API_URL, code=code,
            msg="Error", hdrs=None, fp=io.BytesIO(body),
        )

    @patch("urllib.request.urlopen")
    def test_http_429_returns_rate_limited(self, mock_open):
        mock_open.side_effect = self._http_error(429)
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "rate_limited")
        self.assertEqual(result["error_code"], 429)

    @patch("urllib.request.urlopen")
    def test_http_401_returns_http_error(self, mock_open):
        mock_open.side_effect = self._http_error(401)
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "http_error")
        self.assertEqual(result["error_code"], 401)

    @patch("urllib.request.urlopen")
    def test_http_500_returns_http_error(self, mock_open):
        mock_open.side_effect = self._http_error(500)
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=0), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "http_error")
        self.assertEqual(result["error_code"], 500)

    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_http_503_retried_once_then_fails(self, mock_open, mock_sleep):
        mock_open.side_effect = self._http_error(503)
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=1, retry_delay_seconds=0), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "http_error")
        self.assertEqual(mock_open.call_count, 2)  # initial + 1 retry

    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_http_503_retried_then_succeeds(self, mock_open, mock_sleep):
        mock_open.side_effect = [
            self._http_error(503),
            _mock_urlopen(_success_body()),
        ]
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=1, retry_delay_seconds=0), _logger(),
        )
        self.assertTrue(result["available"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(mock_open.call_count, 2)

    @patch("urllib.request.urlopen")
    def test_http_400_not_retried(self, mock_open):
        mock_open.side_effect = self._http_error(400)
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=1, retry_delay_seconds=0), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(mock_open.call_count, 1)  # no retry on client error


# ================================================================ Network errors

class TestCallAPINetworkErrors(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-key"

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    @patch("urllib.request.urlopen")
    def test_timeout_returns_timeout_status(self, mock_open):
        mock_open.side_effect = urllib.error.URLError(socket.timeout("timed out"))
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=0), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "timeout")

    @patch("urllib.request.urlopen")
    def test_network_error_returns_network_error(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("Connection refused")
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=0), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "network_error")

    @patch("time.sleep")
    @patch("urllib.request.urlopen")
    def test_timeout_retried_once(self, mock_open, mock_sleep):
        mock_open.side_effect = urllib.error.URLError(socket.timeout("timed out"))
        call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=1, retry_delay_seconds=0), _logger(),
        )
        self.assertEqual(mock_open.call_count, 2)


# ================================================================ Invalid response

class TestCallAPIInvalidResponse(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-key"

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    @patch("urllib.request.urlopen")
    def test_invalid_json_returns_invalid_response(self, mock_open):
        mock_open.return_value = _mock_urlopen(b"not-json{{{{")
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "invalid_response")

    @patch("urllib.request.urlopen")
    def test_empty_content_array_returns_invalid(self, mock_open):
        mock_open.return_value = _mock_urlopen({"content": [], "usage": {}})
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "invalid_response")

    @patch("urllib.request.urlopen")
    def test_missing_text_field_returns_invalid(self, mock_open):
        body = {"content": [{"type": "text", "no_text": "oops"}], "usage": {}}
        mock_open.return_value = _mock_urlopen(body)
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "invalid_response")

    @patch("urllib.request.urlopen")
    def test_non_dict_response_returns_invalid(self, mock_open):
        mock_open.return_value = _mock_urlopen(b'"just a string"')
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
        )
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "invalid_response")


# ================================================================ Rate limiting

class TestRateLimiting(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-key"

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    def _cfg_with_limits(self, per_min=100, per_day=100, per_month=100) -> dict:
        return _enabled_cfg(**{
            "rate_limit": {
                "max_requests_per_minute": per_min,
                "max_requests_per_day":    per_day,
                "max_requests_per_month":  per_month,
            }
        })

    @patch("urllib.request.urlopen")
    def test_per_minute_limit_blocks_excess(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body())
        cfg = self._cfg_with_limits(per_min=2, per_day=100, per_month=100)
        logger = _logger()

        r1 = call_api([{"role": "user", "content": "hi"}], cfg, logger)
        r2 = call_api([{"role": "user", "content": "hi"}], cfg, logger)
        r3 = call_api([{"role": "user", "content": "hi"}], cfg, logger)

        # First two may succeed; third must be blocked
        self.assertFalse(r3["available"])
        self.assertEqual(r3["status"], "rate_limited")

    @patch("urllib.request.urlopen")
    def test_per_day_limit_blocks_excess(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body())
        cfg = self._cfg_with_limits(per_min=100, per_day=2, per_month=100)
        logger = _logger()

        r1 = call_api([{"role": "user", "content": "hi"}], cfg, logger)
        r2 = call_api([{"role": "user", "content": "hi"}], cfg, logger)
        r3 = call_api([{"role": "user", "content": "hi"}], cfg, logger)

        self.assertFalse(r3["available"])
        self.assertEqual(r3["status"], "rate_limited")

    @patch("urllib.request.urlopen")
    def test_monthly_limit_blocks_excess(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body())
        cfg = self._cfg_with_limits(per_min=100, per_day=100, per_month=2)
        logger = _logger()

        r1 = call_api([{"role": "user", "content": "hi"}], cfg, logger)
        r2 = call_api([{"role": "user", "content": "hi"}], cfg, logger)
        r3 = call_api([{"role": "user", "content": "hi"}], cfg, logger)

        self.assertFalse(r3["available"])
        self.assertEqual(r3["status"], "rate_limited")

    @patch("urllib.request.urlopen")
    def test_reset_clears_counters(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body())
        cfg = self._cfg_with_limits(per_min=1, per_day=1, per_month=1)
        logger = _logger()

        r1 = call_api([{"role": "user", "content": "hi"}], cfg, logger)
        r2 = call_api([{"role": "user", "content": "hi"}], cfg, logger)
        self.assertEqual(r2["status"], "rate_limited")

        reset_state()
        mock_open.return_value = _mock_urlopen(_success_body())
        r3 = call_api([{"role": "user", "content": "hi"}], cfg, logger)
        self.assertTrue(r3["available"])


# ================================================================ Token limits

class TestTokenLimits(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-key"

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    def test_oversized_input_blocked(self):
        # 400 chars → ~100 estimated tokens; limit = 10
        big_msg = [{"role": "user", "content": "x" * 400}]
        cfg = _enabled_cfg(max_input_tokens=10)
        result = call_api(big_msg, cfg, _logger())
        self.assertFalse(result["available"])
        self.assertEqual(result["status"], "token_limit_exceeded")

    def test_estimate_input_tokens_scales_with_length(self):
        short = [{"role": "user", "content": "hi"}]
        long_  = [{"role": "user", "content": "x" * 1000}]
        self.assertLess(
            _estimate_input_tokens(short, None),
            _estimate_input_tokens(long_,  None),
        )

    def test_estimate_includes_system_prompt(self):
        msgs = [{"role": "user", "content": "hi"}]
        without = _estimate_input_tokens(msgs, None)
        with_sys = _estimate_input_tokens(msgs, "x" * 400)
        self.assertGreater(with_sys, without)

    @patch("urllib.request.urlopen")
    def test_valid_size_allowed(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body())
        # 10 chars → ~2 estimated tokens; limit = 100
        result = call_api(
            [{"role": "user", "content": "hi there"}],
            _enabled_cfg(max_input_tokens=100), _logger(),
        )
        # Should not be blocked by token limit (may be ok or fail for other reasons)
        self.assertNotEqual(result["status"], "token_limit_exceeded")


# ================================================================ Credential safety

class TestCredentialSafety(unittest.TestCase):

    _TEST_KEY = "sk-ant-unit-test-secret-99999-xyzabc"

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ["ANTHROPIC_API_KEY"] = self._TEST_KEY

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    def _capturing_logger(self) -> tuple[logging.Logger, io.StringIO]:
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        handler.setLevel(logging.DEBUG)
        logger = logging.getLogger(f"test_cred_{id(self)}")
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        return logger, output

    def _assert_key_absent(self, text: str, label: str = "") -> None:
        self.assertNotIn(
            self._TEST_KEY, text,
            msg=f"API key found in {label}: {text[:200]!r}",
        )

    @patch("urllib.request.urlopen")
    def test_key_not_in_log_on_success(self, mock_open):
        mock_open.return_value = _mock_urlopen(_success_body())
        logger, output = self._capturing_logger()
        call_api([{"role": "user", "content": "hi"}], _enabled_cfg(), logger)
        self._assert_key_absent(output.getvalue(), "log output (success)")

    @patch("urllib.request.urlopen")
    def test_key_not_in_log_on_401(self, mock_open):
        mock_open.side_effect = urllib.error.HTTPError(
            url=None, code=401, msg="Unauthorized",
            hdrs=None, fp=io.BytesIO(b"{}"),
        )
        logger, output = self._capturing_logger()
        call_api([{"role": "user", "content": "hi"}], _enabled_cfg(), logger)
        self._assert_key_absent(output.getvalue(), "log output (401)")

    @patch("urllib.request.urlopen")
    def test_key_not_in_log_on_timeout(self, mock_open):
        mock_open.side_effect = urllib.error.URLError(socket.timeout("timed out"))
        logger, output = self._capturing_logger()
        call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=0), logger,
        )
        self._assert_key_absent(output.getvalue(), "log output (timeout)")

    @patch("urllib.request.urlopen")
    def test_key_not_in_result_dict(self, mock_open):
        mock_open.side_effect = urllib.error.HTTPError(
            url=None, code=500, msg="Server Error",
            hdrs=None, fp=io.BytesIO(b"{}"),
        )
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=0), _logger(),
        )
        result_str = json.dumps(result, default=str)
        self._assert_key_absent(result_str, "result dict")

    def test_key_not_in_service_status(self):
        status = get_service_status(_enabled_cfg())
        status_str = json.dumps(status, default=str)
        self._assert_key_absent(status_str, "service_status output")
        # has_key is a boolean flag, not the key value
        self.assertIsInstance(status["has_key"], bool)
        self.assertTrue(status["has_key"])

    @patch("urllib.request.urlopen")
    def test_api_key_header_not_logged(self, mock_open):
        """The x-api-key header value must not appear in any log message."""
        mock_open.return_value = _mock_urlopen(_success_body())
        logger, output = self._capturing_logger()
        call_api([{"role": "user", "content": "hi"}], _enabled_cfg(), logger)
        # The request object contains the key, but logs must not
        self._assert_key_absent(output.getvalue(), "request log")


# ================================================================ Failure isolation

class TestFailureIsolation(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-key"

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    @patch("urllib.request.urlopen")
    def test_never_raises_on_unexpected_exception(self, mock_open):
        """call_api must return a dict even when urlopen raises RuntimeError."""
        mock_open.side_effect = RuntimeError("unexpected crash inside urlopen")
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=0), _logger(),
        )
        self.assertIsInstance(result, dict)
        self.assertIn("available", result)
        self.assertFalse(result["available"])

    def test_disabled_never_raises(self):
        """call_api with no config never raises."""
        result = call_api([{"role": "user", "content": "hi"}], {}, _logger())
        self.assertIsInstance(result, dict)
        self.assertEqual(result["status"], "disabled")

    def test_no_key_never_raises(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        result = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(), _logger(),
        )
        self.assertIsInstance(result, dict)
        self.assertEqual(result["status"], "no_key")

    def test_monitoring_engine_unaffected_when_claude_unavailable(self):
        """Python evaluate_signals works normally regardless of Claude availability."""
        # Claude disabled returns structured result
        result = call_api([{"role": "user", "content": "hi"}], {}, _logger())
        self.assertEqual(result["status"], "disabled")

        # Existing monitor module is importable and functional
        from monitor import evaluate_signals
        import json as _json

        with open(_ROOT / "config.example.json", encoding="utf-8") as f:
            cfg = _json.load(f)

        candles = [
            {"t": i * 60, "o": 1.0, "h": 1.0 + i * 0.0001,
             "l": 1.0 - i * 0.0001, "c": 1.0, "v": 100}
            for i in range(150)
        ]
        signals_result = evaluate_signals(
            "EURUSD=X", "1m", candles, cfg, logging.getLogger("eval_isolation"))
        self.assertIsNotNone(signals_result)

    @patch("urllib.request.urlopen")
    def test_result_always_has_all_keys(self, mock_open):
        """Every code path returns a dict with all required keys."""
        required = {"available", "status", "content", "usage", "model", "error_code"}

        # Success
        mock_open.return_value = _mock_urlopen(_success_body())
        r = call_api([{"role": "user", "content": "hi"}], _enabled_cfg(), _logger())
        self.assertTrue(required.issubset(r.keys()))

        # HTTP error
        reset_state()
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-key"
        mock_open.side_effect = urllib.error.HTTPError(
            url=None, code=500, msg="Error", hdrs=None, fp=io.BytesIO(b"{}"))
        r = call_api(
            [{"role": "user", "content": "hi"}],
            _enabled_cfg(max_retries=0), _logger())
        self.assertTrue(required.issubset(r.keys()))

        # Disabled
        r = call_api([{"role": "user", "content": "hi"}], {}, _logger())
        self.assertTrue(required.issubset(r.keys()))


# ================================================================ Service status

class TestGetServiceStatus(unittest.TestCase):

    def setUp(self):
        reset_state()
        self._orig = os.environ.pop("ANTHROPIC_API_KEY", None)

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        if self._orig is not None:
            os.environ["ANTHROPIC_API_KEY"] = self._orig
        reset_state()

    def test_disabled_no_key_status(self):
        status = get_service_status({})
        self.assertFalse(status["enabled"])
        self.assertFalse(status["has_key"])
        self.assertEqual(status["status"], "disabled")

    def test_enabled_no_key_status(self):
        status = get_service_status(_enabled_cfg())
        self.assertTrue(status["enabled"])
        self.assertFalse(status["has_key"])
        self.assertEqual(status["status"], "no_key")

    def test_enabled_with_key_status(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-key"
        status = get_service_status(_enabled_cfg())
        self.assertTrue(status["enabled"])
        self.assertTrue(status["has_key"])
        self.assertEqual(status["status"], "ready")

    def test_all_expected_keys_present(self):
        expected = {
            "enabled", "has_key", "model", "daily_requests",
            "max_requests_per_day", "monthly_requests", "max_requests_per_month",
            "estimated_daily_cost_usd", "warn_usd_per_day",
            "hard_stop_usd_per_day", "status",
        }
        status = get_service_status({})
        self.assertTrue(expected.issubset(status.keys()))

    def test_status_never_serialises_key_value(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-secret-should-not-appear"
        status = get_service_status(_enabled_cfg())
        status_str = json.dumps(status)
        self.assertNotIn("sk-ant-secret-should-not-appear", status_str)


if __name__ == "__main__":
    unittest.main()
