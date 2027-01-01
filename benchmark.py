#!/usr/bin/env python3
"""
Benchmarking Module.

Benchmarks free models using stable prompts from prompts.json.
Records results to append-only CSV raw datasets.
"""

import json
import os
import re
import sys
import time
from typing import Optional

import requests

from common import (
    BENCHMARK_CSV_COLUMNS,
    BENCHMARK_RUNS_FILE,
    CURRENT_MODELS_FILE,
    INFRA_STATUSES,
    append_csv_row,
    compute_backoff_delay,
    get_api_headers,
    get_api_key,
    get_logger,
    get_run_id,
    load_json,
    load_prompts,
    now_iso,
    read_csv,
    safe_float,
    safe_int,
    sanitize_error_message,
    setup_logging,
)
from watch_models import is_zero_price

OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"
REQUEST_TIMEOUT = int(os.getenv("BENCHMARK_TIMEOUT_SEC", "120"))
MAX_RETRIES = int(os.getenv("BENCHMARK_MAX_RETRIES", "3"))
# Reasoning models spend tokens before they answer, so leave room.
MAX_OUTPUT_TOKENS = 4096
RETRY_BUDGET_SEC = 300

# Delay between models inside a batch
INTER_MODEL_DELAY = float(os.getenv("BENCHMARK_INTER_MODEL_DELAY", "8"))

# Batching: test N models, then pause before next batch
BATCH_SIZE = int(os.getenv("BENCHMARK_BATCH_SIZE", "5"))
BATCH_PAUSE_SEC = float(os.getenv("BENCHMARK_BATCH_PAUSE_SEC", "60"))

# Circuit breaker: pause entire benchmark after N consecutive 429s.
# CIRCUIT_BREAKER_PAUSE is the *base* pause (first trip).
# Each subsequent trip doubles it: 120s -> 240s -> 480s -> capped at 600s.
CIRCUIT_BREAKER_THRESHOLD = int(os.getenv("BENCHMARK_CIRCUIT_BREAKER_THRESHOLD", "3"))
CIRCUIT_BREAKER_PAUSE = float(os.getenv("BENCHMARK_CIRCUIT_BREAKER_PAUSE", "120"))  # base / trip-1 pause
CIRCUIT_BREAKER_MAX_PAUSE = 600
# All pauses of one run together, so a day full of rate limits still finishes in time.
CIRCUIT_BREAKER_TOTAL_PAUSE = 1800

# HTTP status codes that are never worth retrying
NON_RETRYABLE_STATUSES = {400, 401, 402, 403, 404, 422}

LOG = get_logger("benchmark")


def is_retryable_status(status_code: int) -> bool:
    if status_code in NON_RETRYABLE_STATUSES:
        return False
    return status_code == 429 or (500 <= status_code < 600)


def load_current_catalog() -> Optional[dict]:
    return load_json(CURRENT_MODELS_FILE)


def classify_http_failure(status_code: int, body: str) -> str:
    """Map HTTP failures to status labels. quota/auth are infra, not model quality."""
    if status_code == 402:
        return "quota"  # OpenRouter's "out of credits", never the model's fault
    body_l = (body or "").lower()
    if status_code in (401, 403):
        if any(token in body_l for token in (
            "key limit exceeded",
            "limit exceeded",
            "insufficient credits",
            "quota",
            "credit",
            "usage limit",
        )):
            return "quota"
        return "auth"
    return "error"


def parse_rate_limit(body: str) -> str:
    """Return who rate limited us, from an OpenRouter 429 body ('' when unknown)."""
    try:
        error = json.loads(body).get("error") or {}
        meta = error.get("metadata") or {}
    except (ValueError, AttributeError, TypeError):
        return ""
    source = meta.get("limit_source") or meta.get("provider_name") or ""
    message = str(error.get("message") or "")
    if not source and "free-models-per" in message:
        source = "openrouter_free_tier"
    return str(source)[:80]


def rate_limit_result(source: str, latency: float) -> dict:
    """A limit on our own account is our problem (quota). Anything else counts against availability."""
    ours = source.startswith("openrouter_free_tier")
    return {
        "status": "quota" if ours else "rate_limited",
        "error_message": f"429: Rate limited after {MAX_RETRIES} attempts",
        "rate_limit_source": sanitize_error_message(source, max_len=80),
        "latency_sec": round(latency, 3),
    }


class AttemptTimeout(Exception):
    pass


def read_stream(response, started: float, timeout: int) -> dict:
    """Collect a streamed chat completion and time the first token."""
    content: list[str] = []
    out: dict = {"usage": {}, "finish_reason": "", "response_id": "", "ttft": None, "error": None,
                 "complete": False}
    for raw in response.iter_lines(chunk_size=None):
        # requests' timeout only limits silence; this limits the whole answer.
        if time.time() - started > timeout:
            raise AttemptTimeout
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
        if not line.startswith("data:"):
            continue  # SSE comments such as ": OPENROUTER PROCESSING"
        data = line[5:].strip()
        if data == "[DONE]":
            out["complete"] = True
            break
        try:
            chunk = json.loads(data)
        except ValueError:
            continue
        if chunk.get("error"):
            out["error"] = chunk["error"]
            break
        out["response_id"] = chunk.get("id") or out["response_id"]
        out["usage"] = chunk.get("usage") or out["usage"]
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            if out["ttft"] is None and (delta.get("content") or delta.get("reasoning")):
                out["ttft"] = time.time() - started
            if delta.get("content"):
                content.append(delta["content"])
            out["finish_reason"] = choice.get("finish_reason") or out["finish_reason"]
    out["complete"] = out["complete"] or bool(out["finish_reason"])
    out["content"] = "".join(content)
    return out


def is_count_and_sum(content: str, count_to: int) -> bool:
    """True for exactly "1, 2, ... N" followed by "SUM=<total>". Bold and 1,830 are fine."""
    match = re.fullmatch(r"([\d\s,]+?)[\s,]*SUM\s*=\s*(\d[\d,]*)", re.sub(r"[*`]", "", content).strip())
    if not match:
        return False
    numbers = [n.strip() for n in match[1].split(",")]
    expected = range(1, count_to + 1)
    return numbers == [str(n) for n in expected] and match[2].replace(",", "") == str(sum(expected))


def check_answer(content: str, expect: list | dict | None) -> str:
    """'1' or '0' when the prompt defines a correct answer, else ''.

    expect is a list of patterns that must all appear, or {"count_to": N} for the counting prompt.
    """
    if not expect:
        return ""
    if isinstance(expect, dict):
        ok = is_count_and_sum(content, expect["count_to"])
    else:
        ok = all(re.search(pattern, content) for pattern in expect)
    return "1" if ok else "0"


def benchmark_single_model(
    model_id: str,
    prompt_text: str,
    prompt_version: str,
    timeout: int = REQUEST_TIMEOUT,
    expect: list | dict | None = None,
) -> dict:
    """Ask one model, with retries. Also records how many requests and how long that took in total."""
    started = time.time()
    requests_sent: list[int] = []
    result = _ask_with_retries(model_id, prompt_text, timeout, expect, requests_sent)
    return {**result, "http_requests": len(requests_sent), "wall_time_sec": round(time.time() - started, 3)}


def _ask_with_retries(
    model_id: str,
    prompt_text: str,
    timeout: int,
    expect: list | dict | None,
    requests_sent: list[int],
) -> dict:
    headers = get_api_headers()

    payload = {
        "model": model_id,
        "messages": [{"role": "user", "content": prompt_text}],
        "max_tokens": MAX_OUTPUT_TOKENS,
        "stream": True,
        "usage": {"include": True},
    }

    budget_start = time.time()
    last_attempt_latency = 0.0

    def failure(status: str, message: str, latency: float) -> dict:
        return {
            "status": status,
            "error_message": sanitize_error_message(message),
            "latency_sec": round(latency, 3),
        }

    def backoff(attempt: int, why: str, retry_after: Optional[int] = None) -> bool:
        """Sleep before another attempt. False when there are no attempts left."""
        if attempt >= MAX_RETRIES - 1:
            return False
        delay = compute_backoff_delay(attempt, retry_after)
        LOG.warning("[%s] %s. Attempt %d/%d. Waiting %.1fs", model_id, why, attempt + 1, MAX_RETRIES, delay)
        time.sleep(delay)
        return True

    for attempt in range(MAX_RETRIES):
        wall_elapsed = time.time() - budget_start
        if wall_elapsed >= RETRY_BUDGET_SEC:
            LOG.warning("Retry budget exhausted for %s after %.1fs", model_id, wall_elapsed)
            return failure("timeout", f"Retry budget exhausted after {wall_elapsed:.1f}s",
                           last_attempt_latency or wall_elapsed)

        attempt_start = time.time()
        requests_sent.append(attempt)
        try:
            response = requests.post(
                OPENROUTER_API_URL,
                headers=headers,
                json=payload,
                timeout=timeout,
                stream=True,
            )
            code = response.status_code

            if code == 200:
                data = read_stream(response, attempt_start, timeout)
            # Latency is the final attempt only (retries/backoff excluded).
            elapsed = time.time() - attempt_start
            last_attempt_latency = elapsed

            if code != 200:
                body = response.text
                if code == 429:
                    retry_after = safe_int(response.headers.get("Retry-After"))
                    if backoff(attempt, "Rate limited", retry_after):
                        continue
                    return rate_limit_result(parse_rate_limit(body), elapsed)
                if is_retryable_status(code):
                    if backoff(attempt, f"Server error {code}"):
                        continue
                    return failure("error", f"Server error {code} after {MAX_RETRIES} attempts", elapsed)
                return failure(classify_http_failure(code, body[:300]), f"HTTP {code}: {body[:300]}", elapsed)

            if data["error"]:
                error = data["error"]
                if safe_int(error.get("code")) == 429:
                    if backoff(attempt, "Rate limited mid-stream"):
                        continue
                    return rate_limit_result(parse_rate_limit(json.dumps({"error": error})), elapsed)
                message = str(error.get("message", "unknown"))
                return failure(classify_http_failure(safe_int(error.get("code")), message),
                               f"Stream error: {message}", elapsed)

            if not data["complete"]:
                return failure("error", "Stream interrupted before the answer was complete", elapsed)

            if not data["content"].strip():
                return failure("error", f"Empty response (finish_reason={data['finish_reason'] or 'unknown'})", elapsed)

            usage = data["usage"]

            def known(field: str, convert):
                """Blank when OpenRouter did not report it. Unknown is not zero."""
                return "" if usage.get(field) is None else convert(usage[field])

            prompt_details = usage.get("prompt_tokens_details") or {}
            completion_details = usage.get("completion_tokens_details") or {}
            return {
                "status": "success",
                "latency_sec": round(elapsed, 3),
                "ttft_sec": round(data["ttft"], 3) if data["ttft"] is not None else "",
                "answer_ok": check_answer(data["content"], expect),
                "prompt_tokens": known("prompt_tokens", safe_int),
                "completion_tokens": known("completion_tokens", safe_int),
                "total_tokens": known("total_tokens", safe_int),
                "cached_tokens": prompt_details.get("cached_tokens"),
                "cache_write_tokens": prompt_details.get("cache_write_tokens"),
                "reasoning_tokens": completion_details.get("reasoning_tokens"),
                "cost": known("cost", safe_float),
                "finish_reason": data["finish_reason"] or "unknown",
                "response_id": data["response_id"],
            }

        except (requests.exceptions.Timeout, AttemptTimeout):
            elapsed = time.time() - attempt_start
            last_attempt_latency = elapsed
            if backoff(attempt, f"Timeout after {elapsed:.1f}s"):
                continue
            return failure("timeout", f"Request timed out after {timeout}s", elapsed)

        except requests.exceptions.ConnectionError as e:
            elapsed = time.time() - attempt_start
            last_attempt_latency = elapsed
            if backoff(attempt, f"Connection error: {sanitize_error_message(str(e), 100)}"):
                continue
            return failure("error", f"Connection error: {e}", elapsed)

        except requests.exceptions.RequestException as e:
            elapsed = time.time() - attempt_start
            LOG.error("[%s] Request failed: %s", model_id, sanitize_error_message(str(e)))
            return failure("error", str(e), elapsed)

    return failure("error", "Max retries exceeded", last_attempt_latency)


def run_benchmark(
    models: Optional[list[dict]] = None,
    prompt_id: Optional[str] = None,
    benchmark_reason: str = "manual",
    run_id: Optional[str] = None,
) -> dict:
    LOG.info("Starting benchmark run")

    prompts_data = load_prompts()
    prompts_list = prompts_data.get("prompts", [])

    if prompt_id:
        selected_prompts = [p for p in prompts_list if p["id"] == prompt_id]
    else:
        default_id = prompts_data.get("default_prompt_id", "reasoning_simple")
        selected_prompts = [p for p in prompts_list if p["id"] == default_id]
        if not selected_prompts and prompts_list:
            selected_prompts = [prompts_list[0]]

    if not selected_prompts:
        LOG.error("No prompts found in prompts.json")
        return {"success": False, "error": "No prompts found in prompts.json"}

    prompt = selected_prompts[0]
    prompt_id = prompt["id"]
    prompt_text = prompt["text"]
    prompt_version = prompts_data.get("version", "1.0.0")

    full_run = not models
    if not models:
        catalog = load_current_catalog()
        if not catalog:
            LOG.error("No catalog available. Run watch_models.py first.")
            return {"success": False, "error": "No catalog available. Run watch_models.py first."}
        models = catalog.get("models", [])

    if not run_id:
        run_id = get_run_id()

    catalog_id = None
    catalog = load_current_catalog()
    if catalog:
        catalog_id = catalog.get("catalog_id")

    free_models = [m for m in models if is_zero_price(m.get("pricing"))]
    for model in models:
        if model not in free_models:
            LOG.error("Refusing to test %s: no proven zero price", model.get("model_id"))
    models = free_models
    if not models:
        return {"success": False, "error": "No models with a proven zero price to test"}

    error = None
    total_tests = len(models)
    completed = 0
    successful = 0
    failed = 0
    infra_failed = 0
    skipped = 0

    LOG.info("Run ID: %s", run_id)
    LOG.info("Reason: %s", benchmark_reason)
    LOG.info("Prompt: %s (v%s)", prompt_id, prompt_version)
    LOG.info("Models to test: %d", total_tests)
    LOG.info("Batch size: %d, pause between batches: %.0fs", BATCH_SIZE, BATCH_PAUSE_SEC)
    LOG.info("Inter-model delay: %.1fs", INTER_MODEL_DELAY)
    LOG.info(
        "Circuit breaker: %d consecutive 429s -> pause %ds (doubles each trip, max %ds)",
        CIRCUIT_BREAKER_THRESHOLD, CIRCUIT_BREAKER_PAUSE, CIRCUIT_BREAKER_MAX_PAUSE,
    )

    start_time = time.time()
    consecutive_429s = 0
    circuit_breaker_trips = 0
    circuit_breaker_paused = 0.0

    for i, model in enumerate(models):
        model_id = model.get("model_id")
        if not model_id:
            skipped += 1
            LOG.warning("Skipping model with empty model_id")
            continue

        completed += 1
        LOG.info("[%d/%d] Testing %s...", completed, total_tests, model_id)

        result = benchmark_single_model(model_id, prompt_text, prompt_version, expect=prompt.get("expect"))

        # --- Circuit breaker: detect account-level 429 throttle ---
        # Reset ONLY on genuine success; non-429 errors (404, timeout, 5xx) don't clear
        # the counter so a single passing model can't mask an ongoing rate-limit storm.
        error_msg = result.get("error_message", "")
        status = result.get("status", "error")
        is_429 = status == "rate_limited" or (status in ("error", "timeout") and "429" in error_msg)
        is_success = status == "success"

        if is_429:
            consecutive_429s += 1
            LOG.warning("Consecutive 429s: %d/%d", consecutive_429s, CIRCUIT_BREAKER_THRESHOLD)
            if consecutive_429s >= CIRCUIT_BREAKER_THRESHOLD:
                circuit_breaker_trips += 1
                # Exponential backoff: CIRCUIT_BREAKER_PAUSE doubles each trip, capped at max
                pause = min(
                    CIRCUIT_BREAKER_PAUSE * (2 ** (circuit_breaker_trips - 1)),
                    CIRCUIT_BREAKER_MAX_PAUSE,
                    CIRCUIT_BREAKER_TOTAL_PAUSE - circuit_breaker_paused,
                )
                circuit_breaker_paused += pause
                LOG.warning(
                    "Circuit breaker #%d triggered — pausing %.0fs before continuing",
                    circuit_breaker_trips, pause,
                )
                time.sleep(pause)
                consecutive_429s = 0
        elif is_success:
            # Only a real successful response proves the rate limit has cleared
            consecutive_429s = 0
        # Any other error (404, timeout, 5xx) — leave consecutive_429s unchanged

        row = {
            "run_id": run_id,
            "benchmark_reason": benchmark_reason,
            "timestamp_utc": now_iso(),
            "prompt_version": prompt_version,
            "model_id": model_id,
            "canonical_family": model.get("canonical_family", "unknown"),
            "display_name": model.get("display_name", model_id),
            "context_length": model.get("context_length"),
            "latency_sec": result.get("latency_sec"),
            "status": status,
            "error_message": sanitize_error_message(result.get("error_message", "")),
            "response_id": result.get("response_id", ""),
            "finish_reason": result.get("finish_reason", ""),
            "prompt_tokens": result.get("prompt_tokens", ""),
            "completion_tokens": result.get("completion_tokens", ""),
            "total_tokens": result.get("total_tokens", ""),
            "cached_tokens": result.get("cached_tokens", ""),
            "cache_write_tokens": result.get("cache_write_tokens", ""),
            "reasoning_tokens": result.get("reasoning_tokens", ""),
            "cost": result.get("cost", ""),
            "prompt_id": prompt_id,
            "ttft_sec": result.get("ttft_sec", ""),
            "answer_ok": result.get("answer_ok", ""),
            "rate_limit_source": result.get("rate_limit_source", ""),
            "http_requests": result.get("http_requests", ""),
            "wall_time_sec": result.get("wall_time_sec", ""),
        }

        append_csv_row(BENCHMARK_RUNS_FILE, row, columns=BENCHMARK_CSV_COLUMNS)

        if status == "success":
            successful += 1
            LOG.info("[%s] SUCCESS - Latency: %.3fs, Tokens: %s, Cost: $%s",
                     model_id,
                     result.get("latency_sec", 0),
                     result.get("total_tokens", "N/A"),
                     result.get("cost", "unknown"))
        elif status in INFRA_STATUSES:
            infra_failed += 1
            LOG.error("[%s] INFRA (%s) - %s", model_id, status, result.get("error_message", "Unknown error"))
        else:
            failed += 1
            LOG.error("[%s] FAILED - %s", model_id, result.get("error_message", "Unknown error"))

        if safe_float(result.get("cost")) > 0:
            error = f"Unexpected cost of ${result['cost']} from {model_id}. Stopped the run."
            LOG.error(error)
            break

        # Inter-model delay (skip after last model)
        if i < total_tests - 1:
            time.sleep(INTER_MODEL_DELAY)

        # Batch pause: after every BATCH_SIZE models, pause to let rate limits recover
        batch_position = (i + 1) % BATCH_SIZE
        is_last_model = i == total_tests - 1
        if batch_position == 0 and not is_last_model:
            LOG.info("--- Batch of %d complete. Pausing %.0fs before next batch... ---",
                     BATCH_SIZE, BATCH_PAUSE_SEC)
            time.sleep(BATCH_PAUSE_SEC)

    total_duration = time.time() - start_time

    LOG.info("=" * 60)
    LOG.info("Benchmark complete: %s", run_id)
    LOG.info("Duration: %.1fs", total_duration)
    LOG.info(
        "Results: %d/%d successful, %d failed, %d infra, %d skipped",
        successful, total_tests, failed, infra_failed, skipped,
    )
    LOG.info("=" * 60)

    if not error and full_run and not successful:
        error = "No model answered. That points to this account or network, not to the models."
        LOG.error(error)

    return {
        "success": error is None,
        "error": error,
        "run_id": run_id,
        "benchmark_reason": benchmark_reason,
        "prompt_id": prompt_id,
        "prompt_version": prompt_version,
        "total_tests": total_tests,
        "successful": successful,
        "failed": failed,
        "infra_failed": infra_failed,
        "skipped": skipped,
        "duration_sec": round(total_duration, 1),
        "catalog_id": catalog_id,
    }


def never_benchmarked(models: list[dict]) -> list[dict]:
    """Models without a single recorded result (for --new-only)."""
    known = {row.get("model_id") for row in read_csv(BENCHMARK_RUNS_FILE)}
    return [m for m in models if m.get("model_id") not in known]


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Benchmark free models from OpenRouter")
    parser.add_argument("--models", nargs="+", help="Specific model IDs to benchmark")
    parser.add_argument("--prompt", help="Prompt ID to use")
    parser.add_argument("--reason", default="manual",
                        choices=["manual", "scheduled", "new_model_detected"],
                        help="Benchmark reason")
    parser.add_argument("--run-id", help="Custom run ID")
    parser.add_argument("--new-only", action="store_true",
                        help="Benchmark only newly discovered models")
    args = parser.parse_args()

    setup_logging()

    def stop(message: str) -> None:
        print(json.dumps({"success": False, "error": message}, indent=2))
        sys.exit(1)

    if not get_api_key():
        stop("OPENROUTER_API_KEY is not set")

    models = None
    reason = args.reason
    if args.models or args.new_only:
        catalog = load_current_catalog()
        if not catalog:
            stop("No catalog available. Run watch_models.py first.")
        models = catalog.get("models", [])

    if args.models:
        unknown = sorted(set(args.models) - {m.get("model_id") for m in models})
        if unknown:
            stop(f"Not in the current free catalog: {', '.join(unknown)}")
        models = [m for m in models if m.get("model_id") in args.models]

    if args.new_only:
        reason = "new_model_detected"
        models = never_benchmarked(models)
        if not models:
            print(json.dumps({
                "success": True,
                "skipped": True,
                "reason": "Every model in the catalog already has results",
                "total_tests": 0,
            }, indent=2))
            return

    result = run_benchmark(
        models=models,
        prompt_id=args.prompt,
        benchmark_reason=reason,
        run_id=args.run_id,
    )

    print(json.dumps(result, indent=2))
    # A broken key or a missing catalog must turn the CI run red.
    tests = result.get("total_tests", 0)
    if not result.get("success") or (tests and result.get("infra_failed") == tests):
        sys.exit(1)


if __name__ == "__main__":
    main()
