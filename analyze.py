#!/usr/bin/env python3
"""
Analysis Module.

Aggregates raw benchmark results into a summary index with all required metrics:
  success_rate, error_rate, avg/median/p95 latency, prompt/completion/total tokens avg,
  tokens_per_sec, cost, run_coverage, last_seen, total_runs, and the sample size behind them.

Leaderboard and Pages show ONLY models present in the current free catalog. README, page and
JSON are written from one snapshot, and only after it passes snapshot_problems().
"""

from __future__ import annotations

import json
import math
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from common import (
    BENCHMARK_CSV_COLUMNS,
    BENCHMARK_RUNS_FILE,
    CURRENT_MODELS_FILE,
    INDEX_COLUMNS,
    INFRA_STATUSES,
    MODEL_INDEX_FILE,
    atomic_csv_write,
    atomic_text_write,
    get_logger,
    load_json,
    load_prompts,
    now_iso,
    read_csv,
    safe_float,
    safe_int,
    sanitize_error_message,
    setup_logging,
)
from pages import format_time, render_site, window_label
from watch_models import is_benchmarkable

LOG = get_logger("analyze")

MODEL_INDEX_FIELDS = list(INDEX_COLUMNS)

WINDOW_DAYS = 30
# Fewer attempts than this and a model is listed, but not ranked.
MIN_SAMPLE = 5
RECENT_RUNS = 20
# Below 20 samples the 95th percentile is just the slowest reply.
MIN_P95_SAMPLES = 20
# Small clock differences are fine; anything later is a broken timestamp.
CLOCK_SKEW = timedelta(minutes=5)

README_FILE = Path("README.md")
DOCS_DIR = Path("docs")
# Kept out of latest.json.
INTERNAL_KEYS = {"recent", "cost_total"}


def compute_percentile(values: list[float], percentile: float) -> float:
    """Nearest-rank percentile."""
    if not values:
        return 0.0
    return sorted(values)[max(math.ceil(len(values) * percentile / 100), 1) - 1]


def _parse_timestamp(value: str) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def filter_rows_by_window(rows: list[dict], window_days: int | None) -> list[dict]:
    """Rows from the last window_days (0 = all). Rows with a missing, broken or future time are dropped."""
    now = datetime.now(timezone.utc)
    oldest = now - timedelta(days=window_days) if window_days else datetime.min.replace(tzinfo=timezone.utc)
    return [
        row for row in rows
        if (ts := _parse_timestamp(row.get("timestamp_utc", ""))) and oldest <= ts <= now + CLOCK_SKEW
    ]


def last_measured(rows: list[dict]) -> datetime | None:
    """When a model was last really tested. Failures of our own account do not count."""
    times = [
        _parse_timestamp(r.get("timestamp_utc", ""))
        for r in filter_rows_by_window(rows, 0) if effective_status(r) not in INFRA_STATUSES
    ]
    return max(times, default=None)


def missed_weekdays(last: datetime, now: datetime) -> int:
    """Full weekdays that passed between two moments. Today does not count, its run may still come."""
    days = (now.date() - last.date()).days
    return sum((last + timedelta(days=n)).weekday() < 5 for n in range(1, days))


def effective_status(row: dict) -> str:
    """Rows written before v2 stored rate limits as plain errors."""
    status = (row.get("status") or "").strip()
    if status == "error" and (row.get("error_message") or "").startswith("429"):
        return "rate_limited"
    return status


def _version(row: dict) -> tuple[int, ...]:
    return tuple(safe_int(part) for part in (row.get("prompt_version") or "0").split("."))


def current_prompt_filters(rows: list[dict]):
    """Two row filters: same prompt text (major version) for timings, same answer check (full version)."""
    newest = max((_version(r) for r in rows), default=(0,))
    default_id = load_prompts().get("default_prompt_id")

    def same_text(row: dict) -> bool:
        return _version(row)[0] == newest[0] and (row.get("prompt_id") or default_id) == default_id

    def same_check(row: dict) -> bool:
        return same_text(row) and _version(row) == newest

    return same_text, same_check


def aggregate_model_metrics(
    rows: list[dict],
    min_runs: int = 1,
) -> list[dict]:
    grouped: dict = defaultdict(list)
    all_run_ids: set = set()
    for row in rows:
        model_id = (row.get("model_id") or "").strip()
        if not model_id:
            continue
        if row.get("run_id"):
            all_run_ids.add(row["run_id"])
        grouped[model_id].append(row)

    same_text, same_check = current_prompt_filters(rows)
    aggregated = []
    for model_id, model_rows in grouped.items():
        if len(model_rows) < min_runs:
            continue

        statuses = [effective_status(r) for r in model_rows]
        successes = statuses.count("success")
        rate_limited = statuses.count("rate_limited")
        infra = sum(1 for s in statuses if s in INFRA_STATUSES)
        # Unknown statuses count as model failures so they stay visible.
        failures = len(statuses) - successes - rate_limited - infra

        ok = [r for r, s in zip(model_rows, statuses) if s == "success"]
        # A reply cut at our token limit has no full reply time.
        timed = [r for r in ok if same_text(r) and r.get("finish_reason") != "length"
                 and safe_float(r.get("latency_sec")) > 0]
        latencies = [safe_float(r["latency_sec"]) for r in timed]
        ttfts = [safe_float(r.get("ttft_sec")) for r in timed if safe_float(r.get("ttft_sec")) > 0]
        tps = [safe_int(r.get("completion_tokens")) / safe_float(r["latency_sec"])
               for r in timed if safe_int(r.get("completion_tokens")) > 0]
        checked = [r["answer_ok"] for r in ok if same_check(r) and str(r.get("answer_ok", "")) in ("0", "1")]
        costs = [safe_float(r["cost"]) for r in ok if r.get("cost") not in (None, "")]

        def token_avg(column: str):
            values = [safe_int(r.get(column)) for r in ok if safe_int(r.get(column)) > 0]
            return round(statistics.mean(values)) if values else None

        def ratio(part: int, whole: int):
            return round(part / whole, 4) if whole else None

        timestamps = sorted(r["timestamp_utc"] for r in model_rows if r.get("timestamp_utc"))
        latest = model_rows[-1]
        run_ids = {r["run_id"] for r in model_rows if r.get("run_id")}

        aggregated.append({
            "model_id": model_id,
            "display_name": latest.get("display_name") or model_id,
            "canonical_family": latest.get("canonical_family", "unknown"),
            "context_length": latest.get("context_length"),
            "total_runs": len(model_rows),
            "successful_runs": successes,
            "failed_runs": failures,
            "rate_limited_runs": rate_limited,
            "infra_runs": infra,
            # Success: did the model answer when it was not rate limited?
            "success_rate": ratio(successes, successes + failures),
            "error_rate": ratio(failures, successes + failures),
            "rate_limited_rate": ratio(rate_limited, successes + failures + rate_limited),
            # Answered: what a free key actually experiences. Used for ranking.
            "answered_rate": ratio(successes, successes + failures + rate_limited),
            "correct_rate": ratio(checked.count("1"), len(checked)),
            "checked_runs": len(checked),
            "timing_samples": len(latencies),
            "ttft_sec_median": round(statistics.median(ttfts), 3) if ttfts else None,
            "run_coverage": ratio(len(run_ids), len(all_run_ids)),
            "latency_sec_avg": round(statistics.mean(latencies), 3) if latencies else None,
            "latency_sec_median": round(statistics.median(latencies), 3) if latencies else None,
            "latency_sec_p95": (
                round(compute_percentile(latencies, 95), 3) if len(latencies) >= MIN_P95_SAMPLES else None
            ),
            "latency_sec_min": round(min(latencies), 3) if latencies else None,
            "latency_sec_max": round(max(latencies), 3) if latencies else None,
            "prompt_tokens_avg": token_avg("prompt_tokens"),
            "completion_tokens_avg": token_avg("completion_tokens"),
            "total_tokens_avg": token_avg("total_tokens"),
            "tokens_per_sec_median": round(statistics.median(tps), 2) if tps else None,
            "cost_avg": round(statistics.mean(costs), 8) if costs else None,
            "cost_total": round(sum(costs), 8) if costs else None,
            "first_seen": timestamps[0] if timestamps else None,
            "last_seen": timestamps[-1] if timestamps else None,
        })

    aggregated.sort(key=_sort_key)
    return aggregated


def _number(value, default: float) -> float:
    return default if value in (None, "") else safe_float(value, default)


def _sample_size(row: dict) -> int:
    return sum(safe_int(row.get(k)) for k in ("successful_runs", "failed_runs", "rate_limited_runs"))


def _sort_key(row: dict) -> tuple:
    answered = row.get("answered_rate")
    if answered in (None, ""):
        answered = row.get("success_rate")
    return (
        -_number(answered, -1.0),
        _number(row.get("latency_sec_median"), 9999.0),
        -safe_int(row.get("successful_runs")),
    )


def generate_model_index(min_runs: int = 1, window_days: int | None = WINDOW_DAYS) -> dict:
    LOG.info("Loading benchmark data...")
    rows = read_csv(BENCHMARK_RUNS_FILE)
    LOG.info("Loaded %d benchmark records", len(rows))

    if not rows:
        LOG.warning("No benchmark data found")
        return {"success": False, "error": "No benchmark data found"}

    before = len(rows)
    rows = filter_rows_by_window(rows, window_days)
    LOG.info("Window filter (%s): %d -> %d rows", window_label(window_days), before, len(rows))

    LOG.info("Aggregating metrics (min_runs=%d)...", min_runs)
    aggregated = aggregate_model_metrics(rows, min_runs=min_runs)
    LOG.info("Aggregated %d models", len(aggregated))

    if not aggregated:
        LOG.warning("No models met minimum run threshold of %d", min_runs)
        return {"success": False, "error": "No models met minimum run threshold"}

    atomic_csv_write(MODEL_INDEX_FILE, aggregated, MODEL_INDEX_FIELDS)
    LOG.info("Model index saved: %s (%d models)", MODEL_INDEX_FILE, len(aggregated))

    return {
        "success": True,
        "index_path": str(MODEL_INDEX_FILE),
        "models_aggregated": len(aggregated),
        "total_records_analyzed": len(rows),
        "window_days": window_days,
        "generated_at": now_iso(),
    }


def get_summary_stats() -> dict:
    rows = read_csv(BENCHMARK_RUNS_FILE)
    if not rows:
        return {"success": False, "error": "No data"}

    model_ids = {r.get("model_id") for r in rows if r.get("model_id")}
    run_ids = {r.get("run_id") for r in rows if r.get("run_id")}
    statuses = [effective_status(r) for r in rows]
    successful = statuses.count("success")
    rate_limited = statuses.count("rate_limited")
    infra = sum(s in INFRA_STATUSES for s in statuses)
    failed = len(rows) - successful - rate_limited - infra
    latencies = [
        safe_float(r["latency_sec"]) for r, s in zip(rows, statuses) if s == "success" and r.get("latency_sec")
    ]

    return {
        "total_records": len(rows),
        "total_models": len(model_ids),
        "total_runs": len(run_ids),
        "successful": successful,
        "rate_limited": rate_limited,
        "failed": failed,
        "infra": infra,
        # Same definitions as the leaderboard.
        "answered_rate": round(successful / max(successful + failed + rate_limited, 1), 4),
        "success_rate": round(successful / max(successful + failed, 1), 4),
        "avg_latency_sec": round(statistics.mean(latencies), 3) if latencies else 0,
    }


def _catalog_model_is_live(model: dict) -> bool:
    """Re-apply discovery filters to persisted catalog rows (defense in depth)."""
    probe = {
        "id": model.get("model_id") or model.get("id", ""),
        "name": model.get("display_name") or model.get("name", ""),
        "pricing": model.get("pricing"),
        "architecture": model.get("architecture") or {
            "input_modalities": ["text"],
            "output_modalities": ["text"],
        },
        "supported_parameters": model.get("supported_parameters"),
        "disabled": model.get("disabled", False),
        "hidden": model.get("hidden", False),
    }
    ok, _ = is_benchmarkable(probe)
    return ok


def _load_catalog() -> dict:
    raw = load_json(CURRENT_MODELS_FILE) or {}
    return {m["model_id"]: m for m in raw.get("models", []) if m.get("model_id") and _catalog_model_is_live(m)}


def declared_capabilities(model: dict) -> list[str]:
    """What OpenRouter's catalog says the model supports. The benchmark does not test these."""
    parameters = set(model.get("supported_parameters") or [])
    inputs = set((model.get("architecture") or {}).get("input_modalities") or [])
    declared = {
        "tools": "tools" in parameters,
        "json": "structured_outputs" in parameters,
        "images": "image" in inputs,
        "open": model.get("is_open_weight") is True,
    }
    return [name for name, supported in declared.items() if supported]


def _sort_leaderboard_rows(rows: list[dict]) -> list[dict]:
    """Ranked models first; models without enough attempts go last."""
    return sorted(rows, key=lambda r: (_sample_size(r) < MIN_SAMPLE, *_sort_key(r)))


def recent_outcomes(rows: list[dict], limit: int = RECENT_RUNS) -> dict[str, list]:
    """Last outcomes per model, oldest first, for the pulse strip."""
    strips: dict = defaultdict(list)
    for row in rows:
        status = effective_status(row)
        if status in INFRA_STATUSES:
            continue
        kind = {"success": "ok", "rate_limited": "limited"}.get(status, "fail")
        strips[row.get("model_id", "")].append((row.get("timestamp_utc", "")[:10], kind))
    return {model_id: items[-limit:] for model_id, items in strips.items()}


def _optional(raw, cast=float):
    return None if raw in (None, "") else cast(float(raw))


def _leaderboard_entries(min_runs: int = 1, window_days: int | None = WINDOW_DAYS) -> list[dict]:
    if not MODEL_INDEX_FILE.exists():
        return []
    rows = read_csv(MODEL_INDEX_FILE)
    if not rows:
        return []

    catalog = _load_catalog()
    if not catalog:
        LOG.warning("No current catalog; refusing to publish a historical leaderboard")
        return []

    live_rows = [
        r for r in rows
        if r.get("model_id", "") in catalog and safe_int(r.get("total_runs")) >= min_runs
    ]
    strips = recent_outcomes(filter_rows_by_window(read_csv(BENCHMARK_RUNS_FILE), window_days))

    entries = []
    rank = 0
    for r in _sort_leaderboard_rows(live_rows):
        model_id = r.get("model_id", "?")
        cat = catalog.get(model_id, {})
        sample = _sample_size(r)
        ranked = sample >= MIN_SAMPLE
        rank += 1 if ranked else 0
        created = cat.get("created")
        entries.append({
            "rank": rank if ranked else None,
            "model_id": model_id,
            "name": re.sub(r"\s*\(free\)\s*$", "", r.get("display_name") or model_id),
            "context_length": _optional(cat.get("context_length") or r.get("context_length"), int),
            "answered_rate": _optional(r.get("answered_rate")),
            "success_rate": _optional(r.get("success_rate")),
            "rate_limited_rate": _optional(r.get("rate_limited_rate")),
            "correct_rate": _optional(r.get("correct_rate")),
            "ttft_sec": _optional(r.get("ttft_sec_median")),
            "latency_sec": _optional(r.get("latency_sec_median")),
            "latency_p95_sec": _optional(r.get("latency_sec_p95")),
            "tokens_per_sec": _optional(r.get("tokens_per_sec_median")),
            "answers": safe_int(r.get("successful_runs")),
            "attempts": sample,
            "timing_samples": safe_int(r.get("timing_samples")),
            "checked_runs": safe_int(r.get("checked_runs")),
            "capabilities": declared_capabilities(cat),
            "last_tested_at": r.get("last_seen") or None,
            "cost_total": safe_float(r.get("cost_total")),
            "released": datetime.fromtimestamp(int(created), tz=timezone.utc).strftime("%Y-%m") if created else None,
            "recent": strips.get(model_id, []),
        })
    return entries


def _pct(value) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def _sec(value) -> str:
    return "n/a" if value is None else f"{value:.2f}s"


def build_snapshot(min_runs: int = 1, window_days: int | None = WINDOW_DAYS) -> dict:
    """Everything README, page and JSON show, collected once so they cannot disagree."""
    catalog = load_json(CURRENT_MODELS_FILE) or {}
    return {
        "generated_at": datetime.now(timezone.utc),
        "measured_at": last_measured(filter_rows_by_window(read_csv(BENCHMARK_RUNS_FILE), window_days)),
        "catalog_checked_at": _parse_timestamp(catalog.get("last_checked_at") or catalog.get("timestamp") or ""),
        "window_days": window_days or 0,
        "min_sample": MIN_SAMPLE,
        "entries": _leaderboard_entries(min_runs=min_runs, window_days=window_days),
    }


def snapshot_problems(snapshot: dict) -> list[str]:
    """Reasons not to publish. An empty list means the snapshot is fine."""
    entries = snapshot["entries"]
    problems = []
    if not entries:
        problems.append("no current free model has results")
    if not snapshot["measured_at"]:
        problems.append("no valid measurement time")
    if not snapshot["catalog_checked_at"]:
        problems.append("no valid catalog check time")
    if len({e["model_id"] for e in entries}) != len(entries):
        problems.append("duplicate models")
    for e in entries:
        if e["answers"] > e["attempts"]:
            problems.append(f"{e['model_id']}: more answers than attempts")
        if e["cost_total"] > 0:
            problems.append(f"{e['model_id']}: was charged ${e['cost_total']}, so it is not free")
    return problems


def _markdown_text(value: str) -> str:
    """Model names come from OpenRouter. Show them as text, never as markup."""
    return re.sub(r"([\\`*_\[\]|~])", r"\\\1", value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_readme_leaderboard_block(snapshot: dict) -> str:
    lines = [
        "| # | Model | Answered | Without 429s | Rate limited | Check passed | First token | Total time | Output tok/s | Timed replies |",
        "|---|-------|---------:|-------------:|-------------:|-------------:|------------:|-----------:|-------------:|--------------:|",
    ]
    for e in snapshot["entries"]:
        tps = "n/a" if e["tokens_per_sec"] is None else f"{e['tokens_per_sec']:.0f}"
        lines.append(
            f"| {e['rank'] or 'new'} | [{_markdown_text(e['name'])}](https://openrouter.ai/{e['model_id']}) | "
            f"{_pct(e['answered_rate'])} ({e['answers']}/{e['attempts']}) | "
            f"{_pct(e['success_rate'])} | {_pct(e['rate_limited_rate'])} | {_pct(e['correct_rate'])} | "
            f"{_sec(e['ttft_sec'])} | {_sec(e['latency_sec'])} | {tps} | {e['timing_samples']} |"
        )

    return "\n".join([
        "<!-- LEADERBOARD_START -->",
        f"> Last measured **{format_time(snapshot['measured_at'])}**. {window_label(snapshot['window_days'])}, "
        f"current free catalog only. Models with fewer than {MIN_SAMPLE} attempts show as `new`.",
        "",
        *lines,
        "",
        "<!-- LEADERBOARD_END -->",
    ])


def render_readme(snapshot: dict, content: str) -> str:
    block = build_readme_leaderboard_block(snapshot)
    pattern = r"<!-- LEADERBOARD_START -->.*?<!-- LEADERBOARD_END -->"
    if re.search(pattern, content, re.DOTALL):
        return re.sub(pattern, lambda _: block, content, flags=re.DOTALL)
    return content + "\n\n## Live leaderboard\n\n" + block + "\n"


def render_json(snapshot: dict) -> str:
    def stamp(value: datetime) -> str:
        return value.isoformat(timespec="seconds")

    return json.dumps({
        "updated_at": stamp(snapshot["generated_at"]),
        "measured_at": stamp(snapshot["measured_at"]),
        "catalog_checked_at": stamp(snapshot["catalog_checked_at"]),
        "window_days": snapshot["window_days"],
        "min_attempts_to_rank": snapshot["min_sample"],
        "models": [{k: v for k, v in e.items() if k not in INTERNAL_KEYS} for e in snapshot["entries"]],
    }, indent=2) + "\n"


def publish(snapshot: dict, readme: bool = True, pages: bool = True) -> dict:
    """Write the public files. Everything is rendered first, so an error leaves the old ones in place."""
    problems = snapshot_problems(snapshot)
    if problems:
        return {"success": False, "error": "; ".join(problems)}

    files = {}
    if readme:
        files[README_FILE] = render_readme(snapshot, README_FILE.read_text(encoding="utf-8"))
    if pages:
        files[DOCS_DIR / "index.html"] = render_site(snapshot)
        files[DOCS_DIR / "latest.json"] = render_json(snapshot)
    for path, text in files.items():
        atomic_text_write(path, text)
        LOG.info("Published %s", path)
    return {"success": True, "files": [str(p) for p in files], "models": len(snapshot["entries"])}


def digest_text(count: int = 3) -> str:
    ranked = [e for e in _leaderboard_entries() if e["rank"]][:count]
    return "\n".join(
        # Slack treats these three as markup.
        f"• {e['name'].replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}: answered {e['answers']}/{e['attempts']}, {_sec(e['latency_sec'])}" for e in ranked
    ) or "No ranked models"


def _reclassify_historical_status(status: str, error_message: str) -> str:
    """Map old error rows that were really quota/auth into infra statuses."""
    if status in INFRA_STATUSES or status == "success":
        return status
    text = (error_message or "").lower()
    if "429" in text:
        return status or "error"
    if any(token in text for token in (
        "key limit exceeded",
        "limit exceeded",
        "insufficient credits",
        "quota",
        "credit",
        "usage limit",
        "[redacted-key-url]",
    )):
        return "quota"
    if "http 402" in text:
        return "quota"
    if "http 401" in text or "http 403" in text:
        return "auth"
    return status


def redact_raw_error_messages(path: Path | None = None) -> dict:
    """Sanitize secrets in error_message and reclassify infra failures. Metrics columns untouched."""
    path = path or BENCHMARK_RUNS_FILE
    if not path.exists():
        return {"success": False, "error": "raw file missing"}

    rows = read_csv(path)
    changed = 0
    reclassified = 0
    for row in rows:
        original = row.get("error_message", "") or ""
        cleaned = sanitize_error_message(original, max_len=max(200, len(original)))
        if cleaned != original:
            row["error_message"] = cleaned
            changed += 1

        old_status = row.get("status", "") or ""
        new_status = _reclassify_historical_status(old_status, cleaned or original)
        if new_status != old_status:
            row["status"] = new_status
            reclassified += 1

    fieldnames = list(BENCHMARK_CSV_COLUMNS)
    # Preserve unknown extra columns if present historically.
    if rows:
        for key in rows[0].keys():
            if key not in fieldnames:
                fieldnames.append(key)

    if changed or reclassified:
        atomic_csv_write(path, rows, fieldnames)

    LOG.info(
        "Redacted %d error_message cells and reclassified %d statuses in %s",
        changed, reclassified, path,
    )
    return {
        "success": True,
        "redacted": changed,
        "reclassified": reclassified,
        "rows": len(rows),
    }


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Analyze benchmark results")
    parser.add_argument("--min-runs", type=int, default=1, help="Minimum runs for aggregation (default: 1)")
    parser.add_argument(
        "--window-days",
        type=int,
        default=WINDOW_DAYS,
        help="Only aggregate rows from the last N days (0 = all history)",
    )
    parser.add_argument("--stats", action="store_true", help="Show summary statistics only")
    parser.add_argument("--update-readme", action="store_true", help="Refresh README leaderboard markers")
    parser.add_argument("--write-pages", action="store_true", help="Write docs/index.html for GitHub Pages")
    parser.add_argument("--skip-index", action="store_true", help="Skip regenerating model_index.csv")
    parser.add_argument(
        "--redact-raw-errors",
        action="store_true",
        help="Sanitize secrets in raw error_message column",
    )
    parser.add_argument(
        "--leaderboard-min-runs",
        type=int,
        default=1,
        help="Minimum total runs for a live model to appear on README/Pages",
    )
    parser.add_argument(
        "--check-fresh",
        action="store_true",
        help="Fail when a scheduled weekday passed without a new measurement",
    )
    parser.add_argument("--digest", action="store_true", help="Print the top ranked models as text")
    args = parser.parse_args()

    if args.digest:
        sys.stdout.reconfigure(encoding="utf-8")
        print(digest_text())
        return

    setup_logging()

    if args.stats:
        print(json.dumps(get_summary_stats(), indent=2))
        return

    if args.check_fresh:
        last = last_measured(read_csv(BENCHMARK_RUNS_FILE))
        missed = missed_weekdays(last, datetime.now(timezone.utc)) if last else None
        print(json.dumps({"last_measured": last.isoformat() if last else None, "missed_weekdays": missed}, indent=2))
        if missed != 0:
            sys.exit(1)
        return

    publishing = args.update_readme or args.write_pages
    if publishing and args.skip_index:
        parser.error("--skip-index would publish old numbers as new; drop it")

    result = {}
    if args.redact_raw_errors:
        result["redact"] = redact_raw_error_messages()

    if not args.skip_index:
        result["index"] = generate_model_index(min_runs=args.min_runs, window_days=args.window_days)

    if publishing and result["index"]["success"]:
        snapshot = build_snapshot(min_runs=args.leaderboard_min_runs, window_days=args.window_days)
        result["publish"] = publish(snapshot, readme=args.update_readme, pages=args.write_pages)

    print(json.dumps(result, indent=2))
    # A failed step must turn the CI run red, so the commit step never sees half-updated files.
    if not all(step["success"] for step in result.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
