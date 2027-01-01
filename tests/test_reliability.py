"""Rules that keep the published numbers honest: free means free, stale or broken data is never published."""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import analyze
import benchmark
import common
import watch_models

ZERO = {"prompt": "0", "completion": "0"}
COUNT = {"count_to": 60}
GOOD_ANSWER = ",".join(str(n) for n in range(1, 61)) + "\nSUM=1830"


def api_model(model_id="a/b:free", **extra):
    return {"id": model_id, "name": model_id, "pricing": dict(ZERO), "context_length": 1000,
            "supported_parameters": ["max_tokens"], **extra}


class TestFreePricing(unittest.TestCase):
    def check(self, pricing):
        return watch_models.is_benchmarkable(api_model(pricing=pricing))[0]

    def test_explicit_zero_is_free(self):
        self.assertTrue(self.check(ZERO))
        self.assertTrue(self.check({"prompt": 0, "completion": 0, "request": "0"}))

    def test_unproven_prices_are_not_free(self):
        for pricing in (
            {}, None, {"prompt": "0"}, {"prompt": "0", "completion": None},
            {"prompt": "-1", "completion": "-1"},
            {"prompt": "NaN", "completion": "0"},
            {"prompt": "inf", "completion": "0"},
            {"prompt": "0", "completion": "0", "request": "0.01"},
            {"prompt": "0", "completion": "0", "internal_reasoning": "0.000001"},
            {"prompt": "0", "completion": "0", "overrides": [{"prompt": "1"}]},
            {"prompt": False, "completion": False},
        ):
            with self.subTest(pricing=pricing):
                self.assertFalse(self.check(pricing))

    def test_web_search_price_is_ignored_because_it_is_never_requested(self):
        self.assertTrue(self.check({**ZERO, "web_search": "0.01"}))

    def test_saved_catalog_row_without_pricing_is_not_live(self):
        self.assertFalse(analyze._catalog_model_is_live({"model_id": "a/b:free"}))


class TestCatalog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.current = Path(tmp.name) / "current.json"
        self.history = Path(tmp.name) / "history.jsonl"
        for name, value in (("CURRENT_MODELS_FILE", self.current), ("HISTORY_FILE", self.history)):
            p = patch.object(watch_models, name, value)
            p.start()
            self.addCleanup(p.stop)

    def discover(self, models, **kwargs):
        with patch.object(watch_models, "fetch_models", return_value={"data": models}):
            return watch_models.discover_models(**kwargs)

    def saved(self):
        return json.loads(self.current.read_text(encoding="utf-8"))

    def test_metadata_change_with_same_ids_is_saved(self):
        self.discover([api_model()])
        result = self.discover([api_model(context_length=2000)])
        self.assertTrue(result["has_changes"])
        self.assertEqual(result["changed_models"], ["a/b:free"])
        self.assertEqual((result["new_models"], result["removed_models"]), ([], []))
        self.assertEqual(self.saved()["models"][0]["context_length"], 2000)

    def test_unchanged_catalog_only_moves_the_check_time(self):
        self.discover([api_model()])
        before, lines = self.saved(), self.history.read_text(encoding="utf-8")
        with patch.object(watch_models, "now_iso", return_value="2099-01-01T00:00:00+00:00"):
            result = self.discover([api_model()])
        after = self.saved()
        self.assertFalse(result["has_changes"])
        self.assertEqual(after["last_checked_at"], "2099-01-01T00:00:00+00:00")
        self.assertEqual(after["timestamp"], before["timestamp"])
        self.assertEqual(self.history.read_text(encoding="utf-8"), lines)

    def test_removal_only_counts_as_a_change(self):
        self.discover([api_model("a/1:free"), api_model("a/2:free")])
        result = self.discover([api_model("a/1:free")])
        self.assertTrue(result["has_changes"])
        self.assertEqual(result["removed_models"], ["a/2:free"])

    def test_collapsed_catalog_is_refused_unless_forced(self):
        many = [api_model(f"a/{i}:free") for i in range(11)]
        self.discover(many)
        self.assertFalse(self.discover(many[:2])["success"])
        self.assertEqual(self.saved()["total_models"], 11)
        self.assertTrue(self.discover(many[:2], force=True)["success"])
        self.assertEqual(self.saved()["total_models"], 2)

    def test_a_lasting_drop_is_accepted_without_help(self):
        many = [api_model(f"a/{i}:free") for i in range(11)]
        self.discover(many)
        common.save_json(self.current, {**self.saved(), "last_checked_at": "2026-01-01T00:00:00+00:00"})
        self.assertTrue(self.discover(many[:2])["success"])
        self.assertEqual(self.saved()["total_models"], 2)

    def test_workflow_outputs_come_from_this_run(self):
        out = self.current.with_name("out.txt")
        self.discover([api_model()])
        with patch.dict(os.environ, {"GITHUB_OUTPUT": str(out)}), patch("sys.argv", ["x"]), \
             patch.object(watch_models, "fetch_models", return_value={"data": [api_model()]}), patch("builtins.print"):
            watch_models.main()
        self.assertIn("has_changes=false", out.read_text(encoding="utf-8").splitlines())
        self.assertIn("total_models=1", out.read_text(encoding="utf-8").splitlines())

    def test_corrupt_catalog_is_an_error_not_a_fresh_start(self):
        self.current.write_text("{broken", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.discover([api_model()])


class TestAnswerCheck(unittest.TestCase):
    def test_complete_answer_passes(self):
        for text in (GOOD_ANSWER, GOOD_ANSWER.replace(",", ", "), GOOD_ANSWER.replace("SUM=1830", "**SUM = 1,830**")):
            with self.subTest(text=text[-20:]):
                self.assertEqual(benchmark.check_answer(text, COUNT), "1")

    def test_wrong_or_partial_answers_fail(self):
        for text in (
            "57,58,59,60 SUM=18300",
            GOOD_ANSWER + "0",
            GOOD_ANSWER.replace("7,8", "8,7", 1),
            GOOD_ANSWER.replace("7,8", "7,7,8", 1),
            "Sure! " + GOOD_ANSWER,
            GOOD_ANSWER + "\nDone.",
            "",
        ):
            with self.subTest(text=text[:30]):
                self.assertEqual(benchmark.check_answer(text, COUNT), "0")

    def test_default_prompt_uses_the_strict_check(self):
        prompts = json.loads((ROOT_DIR / "prompts.json").read_text(encoding="utf-8"))
        default = next(p for p in prompts["prompts"] if p["id"] == prompts["default_prompt_id"])
        self.assertEqual(default["expect"], COUNT)


class TestSingleBenchmark(unittest.TestCase):
    def ask(self, *responses):
        with patch("requests.post", side_effect=list(responses)), patch("time.sleep"):
            return benchmark.benchmark_single_model("a/b:free", "prompt", "2.1.0")

    def stream(self, *chunks, done=True):
        lines = [f"data: {json.dumps(c)}".encode() for c in chunks] + ([b"data: [DONE]"] if done else [])
        response = MagicMock(status_code=200, headers={}, text="")
        response.iter_lines.return_value = lines
        return response

    def http(self, code, text=""):
        return MagicMock(status_code=code, headers={}, text=text)

    def chunk(self, text="42", finish=None):
        return {"choices": [{"delta": {"content": text}, "finish_reason": finish}]}

    def test_cut_off_stream_is_not_a_success(self):
        result = self.ask(self.stream(self.chunk(), done=False))
        self.assertEqual(result["status"], "error")
        self.assertIn("interrupted", result["error_message"])

    def test_finish_reason_or_done_completes_a_stream(self):
        self.assertEqual(self.ask(self.stream(self.chunk(finish="stop"), done=False))["status"], "success")
        self.assertEqual(self.ask(self.stream(self.chunk()))["status"], "success")

    def test_missing_usage_is_unknown_not_zero(self):
        result = self.ask(self.stream(self.chunk(finish="stop")))
        self.assertEqual((result["cost"], result["completion_tokens"]), ("", ""))

    def test_402_is_our_account_not_the_model(self):
        self.assertEqual(self.ask(self.http(402, "Insufficient credits"))["status"], "quota")
        self.assertEqual(self.ask(self.stream({"error": {"code": 402, "message": "x"}}))["status"], "quota")

    def test_retries_are_recorded(self):
        result = self.ask(self.http(500), self.stream(self.chunk(finish="stop")))
        self.assertEqual(result["http_requests"], 2)
        self.assertIn("wall_time_sec", result)


class TestRunBenchmark(unittest.TestCase):
    def setUp(self):
        self.rows = []
        for p in (
            patch.object(benchmark, "append_csv_row", side_effect=lambda _p, row, columns: self.rows.append(row)),
            patch("time.sleep"),
        ):
            p.start()
            self.addCleanup(p.stop)

    def models(self, n, pricing=ZERO):
        return [{"model_id": f"a/{i}:free", "pricing": pricing} for i in range(n)]

    def run_with(self, models, result):
        with patch.object(benchmark, "benchmark_single_model", return_value=result) as call, \
             patch.object(benchmark, "load_current_catalog", return_value={"models": models}):
            return benchmark.run_benchmark(), call

    def test_models_without_a_proven_zero_price_are_never_called(self):
        result, call = self.run_with(self.models(2, {"prompt": "-1", "completion": "-1"}), {"status": "success"})
        call.assert_not_called()
        self.assertFalse(result["success"])

    def test_any_charge_stops_the_run(self):
        result, call = self.run_with(self.models(3), {"status": "success", "cost": 0.002})
        self.assertEqual(call.call_count, 1)
        self.assertEqual(len(self.rows), 1)
        self.assertFalse(result["success"])
        self.assertIn("cost", result["error"].lower())

    def test_full_run_without_one_answer_is_a_failure(self):
        result, _ = self.run_with(self.models(5), {"status": "error", "error_message": "Connection error"})
        self.assertFalse(result["success"])

    def test_normal_run_succeeds(self):
        result, _ = self.run_with(self.models(2), {"status": "success", "cost": ""})
        self.assertTrue(result["success"])

    def test_rate_limit_pauses_have_a_total_limit(self):
        with patch("time.sleep") as sleep:
            self.run_with(self.models(60), {"status": "rate_limited", "error_message": "429"})
        pauses = sum(c.args[0] for c in sleep.call_args_list if c.args[0] >= benchmark.CIRCUIT_BREAKER_PAUSE)
        self.assertGreater(pauses, 0)
        self.assertLessEqual(pauses, benchmark.CIRCUIT_BREAKER_TOTAL_PAUSE)

    def test_new_only_skips_models_that_already_have_results(self):
        with patch.object(benchmark, "read_csv", return_value=[{"model_id": "a/0:free"}]):
            fresh = benchmark.never_benchmarked(self.models(2))
        self.assertEqual([m["model_id"] for m in fresh], ["a/1:free"])

    def test_cli_refuses_ids_outside_the_free_catalog(self):
        with patch.object(benchmark, "load_current_catalog", return_value={"models": self.models(1)}), \
             patch.object(benchmark, "benchmark_single_model") as call, \
             patch.dict(os.environ, {"OPENROUTER_API_KEY": "test"}), \
             patch("sys.argv", ["x", "--models", "paid/model"]), patch("builtins.print"), \
             self.assertRaises(SystemExit) as raised:
            benchmark.main()
        self.assertEqual(raised.exception.code, 1)
        call.assert_not_called()


def raw(model="a/b:free", status="success", ago_days=1.0, version="2.1.0", **extra):
    ts = datetime.now(timezone.utc) - timedelta(days=ago_days)
    return {
        "run_id": f"r{ago_days}", "model_id": model, "status": status, "prompt_version": version,
        "prompt_id": "count_and_sum", "timestamp_utc": ts.isoformat(), "latency_sec": "2.0",
        "completion_tokens": "100", "cost": "0.0", "answer_ok": "1", "display_name": model, **extra,
    }


class TestStatistics(unittest.TestCase):
    def metrics(self, rows):
        return analyze.aggregate_model_metrics(rows)[0]

    def test_window_drops_old_invalid_and_future_rows(self):
        rows = [raw(), raw(ago_days=31), raw(ago_days=-400), raw(timestamp_utc="nonsense"), raw(timestamp_utc="")]
        self.assertEqual(analyze.filter_rows_by_window(rows, 30), rows[:1])

    def test_sample_sizes_are_reported(self):
        m = self.metrics([raw(), raw(version="1.0.0"), raw(status="rate_limited")])
        self.assertEqual((m["successful_runs"], m["timing_samples"], m["checked_runs"]), (2, 1, 1))

    def test_correct_only_counts_the_current_check(self):
        m = self.metrics([raw(version="2.0.0", answer_ok="1"), raw(answer_ok="0"), raw(prompt_id="other")])
        self.assertEqual((m["correct_rate"], m["checked_runs"]), (0.0, 1))
        self.assertEqual(m["timing_samples"], 2)  # same prompt text, so timings still compare

    def test_replies_cut_at_the_token_limit_are_not_timed(self):
        m = self.metrics([raw(finish_reason="length"), raw(finish_reason="stop")])
        self.assertEqual((m["successful_runs"], m["timing_samples"]), (2, 1))

    def test_p95_needs_twenty_samples(self):
        self.assertIsNone(self.metrics([raw() for _ in range(19)])["latency_sec_p95"])
        rows = [raw(latency_sec=str(i)) for i in range(1, 21)]
        self.assertEqual(self.metrics(rows)["latency_sec_p95"], 19.0)

    def test_unknown_cost_is_not_zero(self):
        self.assertIsNone(self.metrics([raw(cost="")])["cost_total"])

    def test_old_402_rows_become_quota(self):
        self.assertEqual(analyze._reclassify_historical_status("error", "HTTP 402: payment required"), "quota")

    def test_missed_weekdays_ignores_weekends(self):
        def day(text):
            return datetime.fromisoformat(text + "+00:00")
        self.assertEqual(analyze.missed_weekdays(day("2027-01-01T12:00"), day("2027-01-04T12:00")), 0)  # Fri, Mon
        self.assertEqual(analyze.missed_weekdays(day("2027-01-01T12:00"), day("2027-01-05T12:00")), 1)  # Fri, Tue
        self.assertEqual(analyze.missed_weekdays(day("2026-12-22T18:00"), day("2026-12-31T12:00")), 6)


class TestPublishing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.readme = self.root / "README.md"
        self.readme.write_text("top\n<!-- LEADERBOARD_START -->\nold\n<!-- LEADERBOARD_END -->\nend\n", encoding="utf-8")
        self.docs = self.root / "docs"
        self.raw_file = self.root / "runs.csv"
        for name, value in (
            ("BENCHMARK_RUNS_FILE", self.raw_file),
            ("MODEL_INDEX_FILE", self.root / "index.csv"),
            ("CURRENT_MODELS_FILE", self.root / "catalog.json"),
            ("README_FILE", self.readme),
            ("DOCS_DIR", self.docs),
        ):
            p = patch.object(analyze, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.catalog(api_model())

    def catalog(self, *models):
        common.save_json(self.root / "catalog.json", {
            "last_checked_at": "2027-01-01T12:00:00+00:00",
            "models": [watch_models.normalize_model(m) for m in models],
        })

    def rows(self, *rows):
        common.atomic_csv_write(self.raw_file, list(rows), common.BENCHMARK_CSV_COLUMNS)

    def run_main(self, *argv):
        with patch("sys.argv", ["analyze.py", *argv]), patch("builtins.print"):
            analyze.main()

    def assert_refused(self, *argv):
        before = self.readme.read_text(encoding="utf-8")
        with self.assertRaises(SystemExit) as raised:
            self.run_main("--update-readme", "--write-pages", *argv)
        self.assertNotIn(raised.exception.code, (0, None))
        self.assertEqual(self.readme.read_text(encoding="utf-8"), before)
        self.assertFalse((self.docs / "index.html").exists())

    def latest(self):
        return json.loads((self.docs / "latest.json").read_text(encoding="utf-8"))

    def test_failed_analysis_publishes_nothing(self):
        self.rows(raw())
        self.run_main()  # leaves a valid index behind
        self.rows(raw(ago_days=60))
        self.assert_refused()

    def test_no_live_models_publishes_nothing(self):
        self.rows(raw("gone/model:free"))
        self.assert_refused()

    def test_charged_rows_publish_nothing(self):
        self.rows(raw(cost="0.01"))
        self.assert_refused()

    def test_publishing_always_recomputes_the_index(self):
        self.rows(raw())
        self.run_main()
        self.assert_refused("--skip-index")

    def test_all_outputs_share_one_snapshot_and_measurement_time(self):
        row = raw(ago_days=2)
        self.rows(row)
        self.run_main("--update-readme", "--write-pages")
        data = self.latest()
        self.assertEqual(data["measured_at"], row["timestamp_utc"][:19] + "+00:00")
        self.assertEqual(data["catalog_checked_at"], "2027-01-01T12:00:00+00:00")
        measured = datetime.fromisoformat(data["measured_at"])
        self.assertIn(measured.strftime("%d %b %Y, %H:%M UTC"), self.readme.read_text(encoding="utf-8"))
        self.assertIn(data["measured_at"], (self.docs / "index.html").read_text(encoding="utf-8"))
        self.assertEqual((data["models"][0]["answers"], data["models"][0]["attempts"]), (1, 1))

    def test_labels_use_the_real_window(self):
        self.rows(raw())
        self.run_main("--update-readme", "--write-pages", "--window-days", "7")
        self.assertEqual(self.latest()["window_days"], 7)
        self.assertIn("7 days", self.readme.read_text(encoding="utf-8"))
        self.assertNotIn("30 days", (self.docs / "index.html").read_text(encoding="utf-8"))

    def test_recent_strip_stays_inside_the_window(self):
        self.rows(raw(ago_days=40), raw())
        self.run_main("--update-readme", "--write-pages")
        self.assertIn("Last 1 runs", (self.docs / "index.html").read_text(encoding="utf-8"))

    def test_more_than_thirty_models_are_all_published(self):
        ids = [f"a/{i}:free" for i in range(35)]
        self.catalog(*(api_model(i) for i in ids))
        self.rows(*(raw(i) for i in ids))
        self.run_main("--update-readme", "--write-pages")
        self.assertEqual(len(self.latest()["models"]), 35)

    def test_model_names_cannot_inject_markdown(self):
        self.rows(raw(display_name="x](https://evil.example) | <b>"))
        self.run_main("--update-readme", "--write-pages")
        text = self.readme.read_text(encoding="utf-8")
        self.assertNotIn("x](https://evil", text)
        self.assertNotIn("<b>", text)

    def test_declared_capabilities_are_published(self):
        self.catalog(api_model(
            supported_parameters=["max_tokens", "tools", "structured_outputs"], is_open_weight=True,
            architecture={"input_modalities": ["text", "image"], "output_modalities": ["text"]},
        ))
        self.rows(raw())
        self.run_main("--update-readme", "--write-pages")
        self.assertEqual(self.latest()["models"][0]["capabilities"], ["tools", "json", "images", "open"])

    def test_freshness_check_fails_when_measurements_stop(self):
        self.rows(raw(ago_days=10))
        with self.assertRaises(SystemExit):
            self.run_main("--check-fresh")
        self.rows(raw(ago_days=0))
        self.run_main("--check-fresh")


class TestSecrets(unittest.TestCase):
    def test_importing_modules_does_not_load_the_api_key(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            os.environ.pop("OPENROUTER_API_KEY", None)
            env = Path(tmp) / ".env"
            env.write_text("OPENROUTER_API_KEY=sk-test\nFMP_PLAIN=1\n", encoding="utf-8")
            common.load_env(env)
            self.assertFalse("OPENROUTER_API_KEY" in os.environ)  # assertNotIn would print the environment
            self.assertEqual(os.environ["FMP_PLAIN"], "1")
            self.assertEqual(common.get_api_key(env), "sk-test")

    def test_api_errors_are_sanitized_in_logs(self):
        response = MagicMock(status_code=400, headers={}, text="bad sk-or-v1-SECRET123")
        with patch("requests.get", return_value=response), self.assertLogs(watch_models.LOG, "ERROR") as logs:
            watch_models.fetch_models_with_retry(retries=1)
        self.assertNotIn("SECRET123", "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
