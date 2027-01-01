#!/usr/bin/env python3
"""
Unit tests for free-model-pulse core functions.

Tests:
- Model filtering (is_benchmarkable)
- Model normalization (normalize_model)
- Diff detection (detect_changes)
- Aggregate calculations on mixed success/error rows
- CSV / JSONL file operations
- benchmark_single_model HTTP layer (mocked)
- Circuit breaker logic in run_benchmark (mocked)

Run with: pytest tests/ -v
"""

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from common import (
    append_csv_row,
    ensure_csv_header,
    html_escape,
    safe_float,
    safe_int,
    sanitize_error_message,
)

# ---------------------------------------------------------------------------
# Safe conversions
# ---------------------------------------------------------------------------

class TestSafeConversions(unittest.TestCase):
    def test_safe_float_with_valid_value(self):
        self.assertEqual(safe_float(1.5), 1.5)
        self.assertEqual(safe_float("1.5"), 1.5)
        self.assertEqual(safe_float(0), 0.0)

    def test_safe_float_with_none(self):
        self.assertEqual(safe_float(None), 0.0)
        self.assertEqual(safe_float(None, 99.0), 99.0)

    def test_safe_float_with_invalid(self):
        self.assertEqual(safe_float("invalid"), 0.0)
        self.assertEqual(safe_float([1, 2]), 0.0)
        self.assertEqual(safe_float("invalid", 42.0), 42.0)

    def test_safe_int_with_valid_value(self):
        self.assertEqual(safe_int(5), 5)
        self.assertEqual(safe_int(5.9), 5)
        self.assertEqual(safe_int("42"), 42)
        self.assertEqual(safe_int(0), 0)

    def test_safe_int_with_none(self):
        self.assertEqual(safe_int(None), 0)
        self.assertEqual(safe_int(None, 99), 99)

    def test_safe_int_with_invalid(self):
        self.assertEqual(safe_int("invalid"), 0)
        self.assertEqual(safe_int("invalid", 42), 42)


# ---------------------------------------------------------------------------
# Model filtering
# ---------------------------------------------------------------------------

class TestModelFiltering(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from watch_models import is_benchmarkable
        cls.is_benchmarkable = staticmethod(is_benchmarkable)

    def _free_model(self, **overrides):
        base = {
            "id": "test/model",
            "pricing": {"prompt": 0, "completion": 0},
        }
        base.update(overrides)
        return base

    def test_free_model_with_provider_prefix(self):
        is_free, _ = self.is_benchmarkable(self._free_model(id="google/gemini-pro"))
        self.assertTrue(is_free)

    def test_excludes_router_free(self):
        is_free, reason = self.is_benchmarkable(self._free_model(id="openrouter/free"))
        self.assertFalse(is_free)
        self.assertIn("router", reason)

    def test_excludes_router_fusion(self):
        """openrouter/fusion must be blocked (returns 403)."""
        is_free, reason = self.is_benchmarkable(self._free_model(id="openrouter/fusion"))
        self.assertFalse(is_free)
        self.assertIn("router", reason)

    def test_excludes_model_with_price(self):
        is_free, reason = self.is_benchmarkable(
            self._free_model(id="openai/gpt-4", pricing={"prompt": 0.00001, "completion": 0.00002})
        )
        self.assertFalse(is_free)
        self.assertIn("not free", reason)

    def test_excludes_disabled_model(self):
        is_free, reason = self.is_benchmarkable(self._free_model(disabled=True))
        self.assertFalse(is_free)
        self.assertIn("disabled", reason)

    def test_excludes_hidden_model(self):
        is_free, reason = self.is_benchmarkable(self._free_model(hidden=True))
        self.assertFalse(is_free)
        self.assertIn("hidden", reason)

    def test_excludes_empty_model_id(self):
        is_free, reason = self.is_benchmarkable(self._free_model(id=""))
        self.assertFalse(is_free)
        self.assertIn("empty", reason)

    def test_excludes_image_output_modality(self):
        model = self._free_model(architecture={
            "input_modalities": ["text"],
            "output_modalities": ["text", "image"],
        })
        is_free, reason = self.is_benchmarkable(model)
        self.assertFalse(is_free)
        self.assertIn("modality", reason)

    def test_excludes_blocklist_keyword_in_id(self):
        is_free, reason = self.is_benchmarkable(self._free_model(id="test/whisper-large"))
        self.assertFalse(is_free)
        self.assertIn("whisper", reason)

    def test_excludes_blocklist_keyword_in_name(self):
        model = self._free_model(id="test/model", name="Some TTS Model")
        is_free, reason = self.is_benchmarkable(model)
        self.assertFalse(is_free)
        self.assertIn("tts", reason)

    def test_excludes_empty_supported_parameters(self):
        model = self._free_model(supported_parameters=[])
        is_free, reason = self.is_benchmarkable(model)
        self.assertFalse(is_free)
        self.assertIn("supported_parameters", reason)

    def test_excludes_non_chat_supported_parameters(self):
        model = self._free_model(supported_parameters=["prompt"])
        is_free, reason = self.is_benchmarkable(model)
        self.assertFalse(is_free)
        self.assertIn("chat", reason)

    def test_allows_chat_supported_parameters(self):
        model = self._free_model(supported_parameters=["max_tokens", "temperature"])
        is_free, _ = self.is_benchmarkable(model)
        self.assertTrue(is_free)

    def test_excludes_router_suffix_ids(self):
        model = self._free_model(id="typesafe/jev-router")
        is_free, reason = self.is_benchmarkable(model)
        self.assertFalse(is_free)
        self.assertIn("router", reason)

    def test_excludes_switchyard_keyword(self):
        model = self._free_model(id="nvidia/switchyard", supported_parameters=["max_tokens"])
        is_free, reason = self.is_benchmarkable(model)
        self.assertFalse(is_free)
        self.assertIn("switchyard", reason)


# ---------------------------------------------------------------------------
# Model normalization
# ---------------------------------------------------------------------------

class TestModelNormalization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from watch_models import normalize_model
        cls.normalize_model = staticmethod(normalize_model)

    def test_normalize_model_with_provider(self):
        model = {
            "id": "google/gemini-pro",
            "name": "Gemini Pro",
            "context_length": 32000,
            "created": 1700000000,
            "description": "A great model",
        }
        result = self.normalize_model(model)
        self.assertEqual(result["model_id"], "google/gemini-pro")
        self.assertEqual(result["display_name"], "Gemini Pro")
        self.assertEqual(result["canonical_family"], "google")
        self.assertEqual(result["context_length"], 32000)
        self.assertEqual(result["created"], 1700000000)

    def test_normalize_model_without_provider(self):
        model = {"id": "unknown-model", "name": "Unknown Model"}
        result = self.normalize_model(model)
        self.assertEqual(result["canonical_family"], "unknown")

    def test_normalize_model_truncates_description(self):
        model = {"id": "test/model", "description": "x" * 1000}
        result = self.normalize_model(model)
        self.assertEqual(len(result["description"]), 500)

    def test_normalize_model_handles_none_description(self):
        model = {"id": "test/model", "description": None}
        result = self.normalize_model(model)
        self.assertEqual(result["description"], "")

    def test_normalize_model_stores_architecture(self):
        """architecture must be stored so leaderboard can read input_modalities."""
        arch = {"input_modalities": ["text", "image"], "output_modalities": ["text"]}
        model = {"id": "test/model", "architecture": arch}
        result = self.normalize_model(model)
        self.assertEqual(result["architecture"], arch)

    def test_normalize_model_created_none_when_missing(self):
        model = {"id": "test/model"}
        result = self.normalize_model(model)
        self.assertIsNone(result.get("created"))


# ---------------------------------------------------------------------------
# Diff detection
# ---------------------------------------------------------------------------

class TestDiffDetection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from watch_models import detect_changes
        cls.detect_changes = staticmethod(detect_changes)

    def test_detect_changes_with_no_old_catalog(self):
        new_models = [{"model_id": "model/1"}, {"model_id": "model/2"}]
        result = self.detect_changes(None, new_models)
        self.assertTrue(result["has_changes"])
        self.assertEqual(sorted(result["new_models"]), ["model/1", "model/2"])
        self.assertEqual(result["removed_models"], [])
        self.assertEqual(result["total_new"], 2)

    def test_detect_changes_with_added_models(self):
        old_catalog = {"models": [{"model_id": "model/1"}]}
        new_models = [{"model_id": "model/1"}, {"model_id": "model/2"}, {"model_id": "model/3"}]
        result = self.detect_changes(old_catalog, new_models)
        self.assertTrue(result["has_changes"])
        self.assertEqual(sorted(result["new_models"]), ["model/2", "model/3"])
        self.assertEqual(result["removed_models"], [])
        self.assertEqual(result["total_new"], 2)

    def test_detect_changes_with_removed_models(self):
        old_catalog = {"models": [{"model_id": "model/1"}, {"model_id": "model/2"}]}
        new_models = [{"model_id": "model/1"}]
        result = self.detect_changes(old_catalog, new_models)
        self.assertTrue(result["has_changes"])
        self.assertEqual(result["new_models"], [])
        self.assertEqual(result["removed_models"], ["model/2"])
        self.assertEqual(result["total_removed"], 1)

    def test_detect_changes_with_no_changes(self):
        old_catalog = {"models": [{"model_id": "model/1"}, {"model_id": "model/2"}]}
        new_models = [{"model_id": "model/1"}, {"model_id": "model/2"}]
        result = self.detect_changes(old_catalog, new_models)
        self.assertFalse(result["has_changes"])
        self.assertEqual(result["new_models"], [])
        self.assertEqual(result["removed_models"], [])

    def test_detect_changes_handles_non_dict_models(self):
        old_catalog = {"models": [{"model_id": "model/1"}, None, "invalid"]}
        new_models = [{"model_id": "model/1"}, {"model_id": "model/3"}]
        result = self.detect_changes(old_catalog, new_models)
        self.assertTrue(result["has_changes"])
        self.assertEqual(result["new_models"], ["model/3"])
        self.assertEqual(result["removed_models"], [])


# ---------------------------------------------------------------------------
# Aggregate calculations
# ---------------------------------------------------------------------------

class TestAggregateCalculations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from analyze import aggregate_model_metrics
        cls.aggregate = staticmethod(aggregate_model_metrics)

    def _row(self, model_id, status, latency="1.0", tokens="100", run_id="r1", ts="2024-01-01T00:00:00Z"):
        return {
            "model_id": model_id, "status": status,
            "latency_sec": latency, "total_tokens": tokens, "completion_tokens": tokens,
            "cost": "0.0", "run_id": run_id,
            "canonical_family": "test", "display_name": model_id.upper(),
            "timestamp_utc": ts,
        }

    def test_aggregate_with_all_success(self):
        rows = [
            self._row("m1", "success", latency="1.0", run_id="r1"),
            self._row("m1", "success", latency="2.0", run_id="r2", ts="2024-01-02T00:00:00Z"),
        ]
        result = self.aggregate(rows, min_runs=1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["total_runs"], 2)
        self.assertEqual(result[0]["successful_runs"], 2)
        self.assertEqual(result[0]["failed_runs"], 0)
        self.assertEqual(result[0]["success_rate"], 1.0)
        self.assertEqual(result[0]["latency_sec_avg"], 1.5)

    def test_aggregate_with_mixed_success_error(self):
        rows = [
            self._row("m1", "success", run_id="r1"),
            self._row("m1", "error", run_id="r2", ts="2024-01-02T00:00:00Z"),
        ]
        result = self.aggregate(rows, min_runs=1)
        self.assertEqual(result[0]["total_runs"], 2)
        self.assertEqual(result[0]["successful_runs"], 1)
        self.assertEqual(result[0]["failed_runs"], 1)
        self.assertEqual(result[0]["success_rate"], 0.5)

    def test_aggregate_excludes_below_min_runs(self):
        rows = [self._row("m1", "success")]
        result = self.aggregate(rows, min_runs=3)
        self.assertEqual(len(result), 0)

    def test_aggregate_handles_empty_rows(self):
        self.assertEqual(self.aggregate([], min_runs=1), [])

    def test_aggregate_sorts_by_success_rate_and_latency(self):
        rows = [
            self._row("m1", "success", latency="5.0"),
            self._row("m2", "success", latency="1.0"),
            self._row("m3", "success", latency="2.0"),
        ]
        result = self.aggregate(rows, min_runs=1)
        self.assertEqual(result[0]["model_id"], "m2")
        self.assertEqual(result[1]["model_id"], "m3")
        self.assertEqual(result[2]["model_id"], "m1")

    def test_aggregate_excludes_quota_from_success_rate(self):
        rows = [
            self._row("m1", "success", run_id="r1"),
            self._row("m1", "quota", run_id="r2", ts="2024-01-02T00:00:00Z"),
            self._row("m1", "auth", run_id="r3", ts="2024-01-03T00:00:00Z"),
        ]
        result = self.aggregate(rows, min_runs=1)
        self.assertEqual(result[0]["successful_runs"], 1)
        self.assertEqual(result[0]["infra_runs"], 2)
        self.assertEqual(result[0]["failed_runs"], 0)
        self.assertEqual(result[0]["success_rate"], 1.0)
        self.assertEqual(result[0]["total_runs"], 3)

    def test_aggregate_tokens_per_sec_pairs_per_row(self):
        rows = [
            self._row("m1", "success", latency="1.0", tokens="100", run_id="r1"),
            # success with zero tokens must not shift pairing for the next row
            {
                **self._row("m1", "success", latency="2.0", tokens="0", run_id="r2", ts="2024-01-02T00:00:00Z"),
                "completion_tokens": "0",
            },
            self._row("m1", "success", latency="4.0", tokens="40", run_id="r3", ts="2024-01-03T00:00:00Z"),
        ]
        result = self.aggregate(rows, min_runs=1)
        # Each row pairs its own tokens and latency: 100/1 and 40/4 => median 55.
        self.assertEqual(result[0]["tokens_per_sec_median"], 55.0)


# ---------------------------------------------------------------------------
# CSV operations
# ---------------------------------------------------------------------------

class TestCSVOperations(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.csv_path = Path(self.temp_dir) / "test.csv"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_append_csv_row_creates_header(self):
        append_csv_row(self.csv_path, {"col1": "val1", "col2": "val2"})
        self.assertTrue(self.csv_path.exists())
        content = self.csv_path.read_text()
        self.assertIn("col1,col2", content)
        self.assertIn("val1,val2", content)

    def test_append_csv_row_appends_without_duplicate_header(self):
        append_csv_row(self.csv_path, {"col1": "val1", "col2": "val2"})
        append_csv_row(self.csv_path, {"col1": "val3", "col2": "val4"})
        lines = self.csv_path.read_text().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0].strip(), "col1,col2")

    def test_ensure_csv_header_preserves_existing(self):
        append_csv_row(self.csv_path, {"col1": "val1", "col2": "val2"})
        result = ensure_csv_header(self.csv_path, ["col1", "col2"])
        self.assertFalse(result)

    def test_ensure_csv_header_refuses_mismatch_without_wiping(self):
        append_csv_row(self.csv_path, {"col1": "val1", "col2": "val2"})
        before = self.csv_path.read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            ensure_csv_header(self.csv_path, ["col1", "col3"])
        self.assertEqual(self.csv_path.read_text(encoding="utf-8"), before)
        self.assertIn("val1", before)

    def test_append_csv_row_uses_explicit_column_order(self):
        append_csv_row(
            self.csv_path,
            {"b": "2", "a": "1"},
            columns=["a", "b"],
        )
        append_csv_row(
            self.csv_path,
            {"a": "3", "b": "4"},
            columns=["a", "b"],
        )
        lines = self.csv_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "a,b")
        self.assertEqual(lines[1], "1,2")
        self.assertEqual(lines[2], "3,4")


# ---------------------------------------------------------------------------
# benchmark_single_model — HTTP layer (mocked)
# ---------------------------------------------------------------------------

class TestBenchmarkSingleModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from benchmark import benchmark_single_model
        cls.benchmark_single_model = staticmethod(benchmark_single_model)

    def _mock_response(self, status_code, body=None, headers=None):
        mock = MagicMock()
        mock.status_code = status_code
        mock.headers = headers or {}
        mock.text = json.dumps(body or {})
        mock.iter_lines.return_value = self._sse(body or {})
        return mock

    def _sse(self, body):
        """Turn a completion body into the lines OpenRouter streams."""
        chunks = [{
            "id": body.get("id"),
            "choices": [
                {"delta": {"content": (c.get("message") or {}).get("content")}, "finish_reason": c.get("finish_reason")}
                for c in body.get("choices", [])
            ],
        }]
        if body.get("usage"):
            chunks.append({"choices": [], "usage": body["usage"]})
        lines = [": OPENROUTER PROCESSING"] + [f"data: {json.dumps(c)}" for c in chunks] + ["data: [DONE]"]
        return [line.encode() for line in lines]

    def _success_body(self):
        return {
            "id": "test-response-id",
            "choices": [{"message": {"content": "42"}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.0,
                "completion_tokens_details": {"reasoning_tokens": 3},
            },
        }

    def test_success_response(self):
        with patch("requests.post", return_value=self._mock_response(200, self._success_body())):
            result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["total_tokens"], 15)
        self.assertEqual(result["finish_reason"], "stop")

    def test_handles_429_returns_rate_limited(self):
        """After MAX_RETRIES of 429, status is 'rate_limited' and '429' appears in error_message."""
        mock_resp = self._mock_response(429, headers={"Retry-After": "1"})
        with patch("requests.post", return_value=mock_resp):
            with patch("time.sleep"):  # don't actually sleep
                result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "rate_limited")
        self.assertIn("429", result["error_message"])

    def test_429_on_our_own_free_tier_is_quota(self):
        body = {"error": {"message": "Rate limit exceeded: free-models-per-day",
                          "metadata": {"limit_source": "openrouter_free_tier_daily"}}}
        with patch("requests.post", return_value=self._mock_response(429, body)), patch("time.sleep"):
            result = self.benchmark_single_model("test/model", "prompt", "2.0")
        self.assertEqual(result["status"], "quota")
        self.assertEqual(result["rate_limit_source"], "openrouter_free_tier_daily")

    def test_success_records_usage_and_answer_check(self):
        with patch("requests.post", return_value=self._mock_response(200, self._success_body())):
            good = self.benchmark_single_model("test/model", "prompt", "2.0", expect=["42"])
            bad = self.benchmark_single_model("test/model", "prompt", "2.0", expect=["43"])
        self.assertEqual((good["answer_ok"], bad["answer_ok"]), ("1", "0"))
        self.assertEqual(good["reasoning_tokens"], 3)
        self.assertNotEqual(good["ttft_sec"], "")

    def test_empty_answer_is_a_failure(self):
        body = {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
        with patch("requests.post", return_value=self._mock_response(200, body)):
            result = self.benchmark_single_model("test/model", "prompt", "2.0")
        self.assertEqual(result["status"], "error")
        self.assertIn("Empty response", result["error_message"])

    def test_mid_stream_error_is_a_failure(self):
        response = self._mock_response(200)
        response.iter_lines.return_value = [b'data: {"error": {"code": 502, "message": "provider died"}}']
        with patch("requests.post", return_value=response):
            result = self.benchmark_single_model("test/model", "prompt", "2.0")
        self.assertEqual(result["status"], "error")
        self.assertIn("provider died", result["error_message"])

    def test_slow_stream_hits_the_total_timeout(self):
        clock = {"t": 0.0}
        response = self._mock_response(200)

        def lines(**_):
            while True:
                clock["t"] += 50
                yield b": OPENROUTER PROCESSING"

        response.iter_lines.side_effect = lines
        with patch("requests.post", return_value=response), patch("time.sleep"), \
             patch("time.time", side_effect=lambda: clock["t"]):
            result = self.benchmark_single_model("test/model", "prompt", "2.0", timeout=120)
        self.assertEqual(result["status"], "timeout")

    def test_handles_403_non_retryable_as_auth(self):
        """403 must return immediately without retrying and map to auth."""
        mock_resp = self._mock_response(403, {"error": "forbidden"})
        with patch("requests.post", return_value=mock_resp) as mock_post:
            result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "auth")
        self.assertIn("403", result["error_message"])
        self.assertEqual(mock_post.call_count, 1)  # no retries

    def test_handles_403_key_limit_as_quota(self):
        body = {"error": {"message": "Key limit exceeded (total limit). $0.00 of $0.00"}}
        mock_resp = self._mock_response(403, body)
        with patch("requests.post", return_value=mock_resp):
            result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "quota")

    def test_handles_401_non_retryable(self):
        mock_resp = self._mock_response(401, {"error": "unauthorized"})
        with patch("requests.post", return_value=mock_resp) as mock_post:
            result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "auth")
        self.assertEqual(mock_post.call_count, 1)

    def test_latency_excludes_retry_backoff(self):
        fail_resp = self._mock_response(500)
        ok_resp = self._mock_response(200, self._success_body())
        clock = {"t": 1000.0}

        def fake_time():
            return clock["t"]

        def fake_sleep(seconds):
            clock["t"] += float(seconds)

        def fake_post(*args, **kwargs):
            # Each HTTP call takes 0.25s of attempt time.
            clock["t"] += 0.25
            call_idx = fake_post.calls
            fake_post.calls += 1
            return fail_resp if call_idx == 0 else ok_resp

        fake_post.calls = 0

        with patch("requests.post", side_effect=fake_post):
            with patch("time.sleep", side_effect=fake_sleep):
                with patch("time.time", side_effect=fake_time):
                    result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "success")
        # Last attempt was 0.25s; if wall time with backoff were used it would be >> 1s.
        self.assertAlmostEqual(result["latency_sec"], 0.25, places=2)

    def test_error_message_redacts_key_urls(self):
        body = (
            'Key limit exceeded. Manage it using '
            'https://openrouter.ai/workspaces/default/keys/'
            '8724ace02991ecf1948d3922e0ddc50ce1da732a9956fc292d1999c179687894'
        )
        mock_resp = self._mock_response(403, {"error": {"message": body}})
        mock_resp.text = body
        with patch("requests.post", return_value=mock_resp):
            result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertNotIn("8724ace0", result["error_message"])
        self.assertIn("[redacted-key-url]", result["error_message"])

    def test_handles_500_retries_then_fails(self):
        mock_resp = self._mock_response(500, {"error": "server error"})
        with patch("requests.post", return_value=mock_resp):
            with patch("time.sleep"):
                result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "error")
        self.assertIn("500", result["error_message"])

    def test_handles_timeout(self):
        import requests as req
        with patch("requests.post", side_effect=req.exceptions.Timeout()):
            with patch("time.sleep"):
                result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "timeout")
        self.assertIn("timed out", result["error_message"].lower())

    def test_handles_connection_error(self):
        import requests as req
        with patch("requests.post", side_effect=req.exceptions.ConnectionError("conn refused")):
            with patch("time.sleep"):
                result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "error")
        self.assertIn("connection", result["error_message"].lower())

    def test_handles_empty_choices(self):
        body = {"choices": [], "usage": {}}
        with patch("requests.post", return_value=self._mock_response(200, body)):
            result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "error")
        self.assertIn("empty response", result["error_message"].lower())

    def test_success_after_one_retry(self):
        """First call returns 500, second returns 200 — should succeed."""
        fail_resp = self._mock_response(500)
        ok_resp = self._mock_response(200, self._success_body())
        with patch("requests.post", side_effect=[fail_resp, ok_resp]):
            with patch("time.sleep"):
                result = self.benchmark_single_model("test/model", "prompt", "1.0")
        self.assertEqual(result["status"], "success")


# ---------------------------------------------------------------------------
# Circuit breaker in run_benchmark (mocked)
# ---------------------------------------------------------------------------

class TestCircuitBreaker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from benchmark import CIRCUIT_BREAKER_PAUSE, CIRCUIT_BREAKER_THRESHOLD, run_benchmark
        cls.run_benchmark = staticmethod(run_benchmark)
        cls.threshold = CIRCUIT_BREAKER_THRESHOLD
        cls.base_pause = CIRCUIT_BREAKER_PAUSE  # pause for the first trip

    def _make_models(self, n):
        return [
            {"model_id": f"test/model-{i}", "display_name": f"Model {i}", "canonical_family": "test",
             "pricing": {"prompt": "0", "completion": "0"}}
            for i in range(n)
        ]

    def _429_result(self):
        return {"status": "error", "error_message": "429: Rate limited after 3 attempts", "latency_sec": 1.0}

    def _ok_result(self):
        return {
            "status": "success", "latency_sec": 0.5,
            "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15,
            "cost": 0.0, "finish_reason": "stop", "response_id": "r1",
        }

    def _mock_env(self):
        return {
            "prompts": [{"id": "p1", "text": "What is 2+2?"}],
            "default_prompt_id": "p1",
            "version": "1.0",
        }

    def test_circuit_breaker_triggers_after_threshold(self):
        """After THRESHOLD consecutive 429s, time.sleep must be called with base_pause (first trip)."""
        models = self._make_models(self.threshold)

        with patch("benchmark.benchmark_single_model", return_value=self._429_result()), \
             patch("benchmark.append_csv_row"), \
             patch("benchmark.load_current_catalog", return_value={"catalog_id": "test", "models": []}), \
             patch("benchmark.load_prompts", return_value=self._mock_env()), \
             patch("time.sleep") as mock_sleep:

            self.run_benchmark(models=models, run_id="test-run")

        # First trip fires with base_pause (120s)
        pause_calls = [c.args[0] for c in mock_sleep.call_args_list]
        self.assertIn(
            self.base_pause, pause_calls,
            f"Expected circuit breaker sleep({self.base_pause}s) but got: {pause_calls}",
        )

    def test_circuit_breaker_resets_on_success(self):
        """A successful result resets the consecutive counter — breaker must NOT fire."""
        # Pattern: 2 x 429, then 1 success, then 2 x 429 → never hits threshold of 3 in a row
        results = (
            [self._429_result()] * 2
            + [self._ok_result()]
            + [self._429_result()] * 2
        )
        models = self._make_models(len(results))

        with patch("benchmark.benchmark_single_model", side_effect=results), \
             patch("benchmark.append_csv_row"), \
             patch("benchmark.load_current_catalog", return_value={"catalog_id": "test", "models": []}), \
             patch("benchmark.load_prompts", return_value=self._mock_env()), \
             patch("time.sleep") as mock_sleep:

            self.run_benchmark(models=models, run_id="test-run")

        # No sleep call >= base_pause should have been made (circuit breaker didn't fire)
        breaker_calls = [c.args[0] for c in mock_sleep.call_args_list if c.args[0] >= self.base_pause]
        self.assertEqual(
            len(breaker_calls), 0,
            f"Circuit breaker must NOT fire when successes break the streak; got sleeps: {breaker_calls}",
        )

    def test_circuit_breaker_does_not_trigger_on_non_429_errors(self):
        """Non-429 errors (e.g. 500, timeout) must NOT increment the 429 counter."""
        non_429 = {"status": "error", "error_message": "HTTP 500: server error", "latency_sec": 1.0}
        models = self._make_models(self.threshold + 1)

        with patch("benchmark.benchmark_single_model", return_value=non_429), \
             patch("benchmark.append_csv_row"), \
             patch("benchmark.load_current_catalog", return_value={"catalog_id": "test", "models": []}), \
             patch("benchmark.load_prompts", return_value=self._mock_env()), \
             patch("time.sleep") as mock_sleep:

            self.run_benchmark(models=models, run_id="test-run")

        breaker_calls = [c.args[0] for c in mock_sleep.call_args_list if c.args[0] >= self.base_pause]
        self.assertEqual(
            len(breaker_calls), 0,
            f"Circuit breaker must only fire on 429 errors, not generic errors; got: {breaker_calls}",
        )


# ---------------------------------------------------------------------------
# Security helpers + live leaderboard
# ---------------------------------------------------------------------------

class TestSecurityHelpers(unittest.TestCase):
    def test_sanitize_error_message_redacts_key_url_and_sk(self):
        raw = (
            "HTTP 403: Key limit. "
            "https://openrouter.ai/workspaces/default/keys/"
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
            "sk-or-v1-SECRETVALUE1234567890"
        )
        cleaned = sanitize_error_message(raw)
        self.assertNotIn("aaaaaaaa", cleaned)
        self.assertNotIn("sk-or-v1-SECRET", cleaned)
        self.assertIn("[redacted-key-url]", cleaned)
        self.assertIn("[redacted-key]", cleaned)

    def test_html_escape_neutralizes_tags(self):
        self.assertEqual(
            html_escape('<img src=x onerror=alert(1)>'),
            "&lt;img src=x onerror=alert(1)&gt;",
        )


class TestLiveLeaderboard(unittest.TestCase):
    def test_leaderboard_entries_only_include_current_catalog(self):
        import analyze as analyze_mod
        from analyze import _leaderboard_entries

        index_rows = [
            {
                "model_id": "gone/old:free",
                "display_name": "Gone Old",
                "success_rate": "1.0",
                "latency_sec_median": "0.1",
                "latency_sec_min": "0.1",
                "latency_sec_max": "0.2",
                "tokens_per_sec_median": "100",
                "successful_runs": "10",
                "total_runs": "10",
            },
            {
                "model_id": "live/now:free",
                "display_name": "Live Now",
                "success_rate": "0.9",
                "latency_sec_median": "1.0",
                "latency_sec_min": "0.8",
                "latency_sec_max": "1.2",
                "tokens_per_sec_median": "50",
                "successful_runs": "5",
                "total_runs": "5",
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            index_path = tmp_path / "model_index.csv"
            catalog_path = tmp_path / "current_free_models.json"

            with open(index_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(index_rows[0].keys()))
                writer.writeheader()
                writer.writerows(index_rows)

            catalog_path.write_text(
                json.dumps({
                    "catalog_id": "x",
                    "models": [{"model_id": "live/now:free", "created": 1700000000}],
                }),
                encoding="utf-8",
            )

            with patch.object(analyze_mod, "MODEL_INDEX_FILE", index_path), \
                 patch.object(analyze_mod, "BENCHMARK_RUNS_FILE", tmp_path / "none.csv"), \
                 patch("analyze._load_catalog", return_value={"live/now:free": {"created": 1700000000}}):
                entries = _leaderboard_entries()

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["name"], "Live Now")

    def test_pages_html_escapes_model_names(self):
        from datetime import datetime, timezone

        from analyze import render_json
        from pages import render_site

        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        snapshot = {
            "generated_at": now, "measured_at": now, "catalog_checked_at": now, "window_days": 30, "min_sample": 5,
            "entries": [{
                "rank": 1, "model_id": 'a/b"><script>', "name": "<script>alert(1)</script>", "context_length": 1000,
                "answered_rate": 1.0, "success_rate": 1.0, "rate_limited_rate": 0.0, "correct_rate": None,
                "ttft_sec": None, "latency_sec": 1.0, "latency_p95_sec": None, "tokens_per_sec": 10.0,
                "answers": 5, "attempts": 5, "timing_samples": 1, "checked_runs": 0, "capabilities": [],
                "recent": [("2026-01-01", "ok")],
            }],
        }
        html = render_site(snapshot)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn('"><script>', html.split("</head>")[1])
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("recent", json.loads(render_json(snapshot))["models"][0])


class TestMetrics(unittest.TestCase):
    def _row(self, status, version="2.0.0", latency="2.0", error="", tokens="100"):
        return {
            "model_id": "m", "status": status, "prompt_version": version, "latency_sec": latency,
            "completion_tokens": tokens, "error_message": error, "run_id": "r",
            "timestamp_utc": "2026-01-01T00:00:00Z",
        }

    def test_rate_limits_are_separate_from_success(self):
        from analyze import aggregate_model_metrics

        rows = [
            self._row("success"),
            self._row("rate_limited"),
            self._row("error", error="429: Rate limited after 3 attempts"),  # pre-v2 row
            self._row("error", error="boom"),
        ]
        m = aggregate_model_metrics(rows)[0]
        self.assertEqual(m["success_rate"], 0.5)
        self.assertEqual(m["rate_limited_rate"], 0.5)
        self.assertEqual(m["answered_rate"], 0.25)

    def test_speed_uses_only_the_newest_prompt(self):
        from analyze import aggregate_model_metrics

        rows = [self._row("success", version="1.0.0", latency="9.0"), self._row("success", latency="2.0")]
        m = aggregate_model_metrics(rows)[0]
        self.assertEqual(m["latency_sec_median"], 2.0)
        self.assertEqual(m["tokens_per_sec_median"], 50.0)
        self.assertEqual(m["successful_runs"], 2)

    def test_small_samples_rank_last(self):
        from analyze import _sort_leaderboard_rows

        rows = [
            {"model_id": "lucky", "answered_rate": "1.0", "successful_runs": "1"},
            {"model_id": "proven", "answered_rate": "0.8", "successful_runs": "8", "failed_runs": "2"},
        ]
        self.assertEqual([r["model_id"] for r in _sort_leaderboard_rows(rows)], ["proven", "lucky"])


class TestProjectSetup(unittest.TestCase):
    def test_load_env_reads_file_without_overriding(self):
        import os

        from common import load_env

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"FMP_KEEP": "shell"}):
            env = Path(tmp) / ".env"
            env.write_text("# comment\nFMP_KEEP=file\nFMP_NEW=\"quoted\"\n", encoding="utf-8")
            load_env(env)
            self.assertEqual((os.environ["FMP_KEEP"], os.environ["FMP_NEW"]), ("shell", "quoted"))

    def test_old_csv_gains_new_columns_without_losing_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs.csv"
            append_csv_row(path, {"a": "1"}, columns=["a"])
            append_csv_row(path, {"a": "2", "b": "3"}, columns=["a", "b"])
            self.assertEqual(path.read_text(encoding="utf-8").splitlines(), ["a,b", "1,", "2,3"])

    def test_aliases_and_tool_only_models_are_excluded(self):
        from watch_models import is_benchmarkable

        self.assertFalse(is_benchmarkable({"id": "~a/b-latest:free"})[0])
        self.assertFalse(is_benchmarkable({"id": "a/toolcall:free", "supported_parameters": ["tools"]})[0])

    def test_discovery_failure_exits_nonzero(self):
        import watch_models

        with patch.object(watch_models, "fetch_models", return_value=None), patch("sys.argv", ["x"]):
            with self.assertRaises(SystemExit) as raised:
                watch_models.main()
        self.assertEqual(raised.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
