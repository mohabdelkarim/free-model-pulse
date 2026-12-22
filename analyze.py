#!/usr/bin/env python3
"""
Analysis Module.

Aggregates raw benchmark results into a summary index with all required metrics:
  success_rate, error_rate, avg/median/p95 latency, prompt/completion/total tokens avg,
  tokens_per_sec, avg_cost, availability, last_seen, total_runs.

Leaderboard and Pages show ONLY models present in the current free catalog.
"""

from __future__ import annotations

import csv
import json
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from common import (
    BENCHMARK_CSV_COLUMNS,
    BENCHMARK_RUNS_FILE,
    INDEX_COLUMNS,
    INFRA_STATUSES,
    MODEL_INDEX_FILE,
    get_logger,
    load_prompts,
    now_iso,
    read_csv,
    safe_float,
    safe_int,
    sanitize_error_message,
    setup_logging,
)
from pages import render_site

LOG = get_logger("analyze")

MODEL_INDEX_FIELDS = list(INDEX_COLUMNS)

WINDOW_DAYS = 30
# Fewer attempts than this and a model is listed, but not ranked.
MIN_SAMPLE = 5
RECENT_RUNS = 20


def compute_percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    index = min(int(len(sorted_vals) * percentile / 100), len(sorted_vals) - 1)
    return sorted_vals[index]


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
    if not window_days or window_days <= 0:
        return rows
    cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)
    kept = []
    for row in rows:
        ts = _parse_timestamp(row.get("timestamp_utc", ""))
        if ts is None or ts >= cutoff:
            kept.append(row)
    return kept


def effective_status(row: dict) -> str:
    """Rows written before v2 stored rate limits as plain errors."""
    status = (row.get("status") or "").strip()
    if status == "error" and (row.get("error_message") or "").startswith("429"):
        return "rate_limited"
    return status


def _major(row: dict) -> int:
    return safe_int((row.get("prompt_version") or "0").split(".")[0])


def speed_rows_filter(rows: list[dict]):
    """Only compare timings measured with the newest default prompt."""
    newest = max((_major(r) for r in rows), default=0)
    default_id = load_prompts().get("default_prompt_id")

    def comparable(row: dict) -> bool:
        return _major(row) == newest and (row.get("prompt_id") or default_id) == default_id

    return comparable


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

    comparable = speed_rows_filter(rows)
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
        timed = [r for r in ok if comparable(r) and safe_float(r.get("latency_sec")) > 0]
        latencies = [safe_float(r["latency_sec"]) for r in timed]
        ttfts = [safe_float(r.get("ttft_sec")) for r in timed if safe_float(r.get("ttft_sec")) > 0]
        tps = [safe_int(r.get("completion_tokens")) / safe_float(r["latency_sec"])
               for r in timed if safe_int(r.get("completion_tokens")) > 0]
        checked = [r["answer_ok"] for r in ok if str(r.get("answer_ok", "")) in ("0", "1")]
        costs = [safe_float(r.get("cost")) for r in ok]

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
            "ttft_sec_median": round(statistics.median(ttfts), 3) if ttfts else None,
            "availability": ratio(len(run_ids), len(all_run_ids)),
            "latency_sec_avg": round(statistics.mean(latencies), 3) if latencies else None,
            "latency_sec_median": round(statistics.median(latencies), 3) if latencies else None,
            "latency_sec_p95": round(compute_percentile(latencies, 95), 3) if latencies else None,
            "latency_sec_min": round(min(latencies), 3) if latencies else None,
            "latency_sec_max": round(max(latencies), 3) if latencies else None,
            "prompt_tokens_avg": token_avg("prompt_tokens"),
            "completion_tokens_avg": token_avg("completion_tokens"),
            "total_tokens_avg": token_avg("total_tokens"),
            "tokens_per_sec_avg": round(statistics.median(tps), 2) if tps else None,
            "cost_avg": round(statistics.mean(costs), 8) if costs else 0.0,
            "cost_total": round(sum(costs), 8) if costs else 0.0,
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

    if window_days:
        before = len(rows)
        rows = filter_rows_by_window(rows, window_days)
        LOG.info("Window filter %d days: %d -> %d rows", window_days, before, len(rows))

    LOG.info("Aggregating metrics (min_runs=%d)...", min_runs)
    aggregated = aggregate_model_metrics(rows, min_runs=min_runs)
    LOG.info("Aggregated %d models", len(aggregated))

    if not aggregated:
        LOG.warning("No models met minimum run threshold of %d", min_runs)
        return {"success": False, "error": "No models met minimum run threshold"}

    MODEL_INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)

    with open(MODEL_INDEX_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=MODEL_INDEX_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(aggregated)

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
    successful = [r for r in rows if r.get("status") == "success"]
    infra = [r for r in rows if r.get("status") in INFRA_STATUSES]
    latencies = [safe_float(r.get("latency_sec")) for r in successful if r.get("latency_sec")]

    return {
        "total_records": len(rows),
        "total_models": len(model_ids),
        "total_runs": len(run_ids),
        "successful": len(successful),
        "failed": len(rows) - len(successful) - len(infra),
        "infra": len(infra),
        "success_rate": round(len(successful) / len(rows), 4) if rows else 0,
        "avg_latency_sec": round(statistics.mean(latencies), 3) if latencies else 0,
    }


def _catalog_model_is_live(model: dict) -> bool:
    """Re-apply discovery filters to persisted catalog rows (defense in depth)."""
    from watch_models import is_benchmarkable

    probe = {
        "id": model.get("model_id") or model.get("id", ""),
        "name": model.get("display_name") or model.get("name", ""),
        "pricing": model.get("pricing") or {"prompt": "0", "completion": "0"},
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
    from common import CURRENT_MODELS_FILE

    catalog = {}
    if not CURRENT_MODELS_FILE.exists():
        return catalog
    try:
        raw = json.loads(CURRENT_MODELS_FILE.read_text(encoding="utf-8"))
        for m in raw.get("models", []):
            mid = m.get("model_id", "")
            if mid and _catalog_model_is_live(m):
                catalog[mid] = m
    except Exception as e:
        LOG.warning("Catalog parse error: %s", e)
    return catalog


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


def _leaderboard_entries(limit: int = 30, min_runs: int = 1) -> list[dict]:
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
    strips = recent_outcomes(read_csv(BENCHMARK_RUNS_FILE))

    entries = []
    rank = 0
    for r in _sort_leaderboard_rows(live_rows)[:limit]:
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
            "context_length": _optional(r.get("context_length") or cat.get("context_length"), int),
            "answered_rate": _optional(r.get("answered_rate")),
            "success_rate": _optional(r.get("success_rate")),
            "rate_limited_rate": _optional(r.get("rate_limited_rate")),
            "correct_rate": _optional(r.get("correct_rate")),
            "ttft_sec": _optional(r.get("ttft_sec_median")),
            "latency_sec": _optional(r.get("latency_sec_median")),
            "latency_p95_sec": _optional(r.get("latency_sec_p95")),
            "tokens_per_sec": _optional(r.get("tokens_per_sec_avg")),
            "attempts": sample,
            "released": datetime.fromtimestamp(int(created), tz=timezone.utc).strftime("%Y-%m") if created else None,
            "recent": strips.get(model_id, []),
        })
    return entries


def _pct(value) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def _sec(value) -> str:
    return "n/a" if value is None else f"{value:.2f}s"


def _updated_at_label() -> str:
    return datetime.now(timezone.utc).strftime("%Y %b %d %H:%M UTC")


def build_readme_leaderboard_block(min_runs: int = 1) -> str | None:
    entries = _leaderboard_entries(min_runs=min_runs)
    if not entries:
        return None

    lines = [
        "| # | Model | Answered | Success | Rate limited | Correct | First token | Total time | Output tok/s | Attempts |",
        "|---|-------|---------:|--------:|-------------:|--------:|------------:|-----------:|-------------:|---------:|",
    ]
    for e in entries:
        name = e["name"].replace("|", "/")
        tps = "n/a" if e["tokens_per_sec"] is None else f"{e['tokens_per_sec']:.0f}"
        lines.append(
            f"| {e['rank'] or 'new'} | [{name}](https://openrouter.ai/{e['model_id']}) | {_pct(e['answered_rate'])} | "
            f"{_pct(e['success_rate'])} | {_pct(e['rate_limited_rate'])} | {_pct(e['correct_rate'])} | "
            f"{_sec(e['ttft_sec'])} | {_sec(e['latency_sec'])} | {tps} | {e['attempts']} |"
        )

    return "\n".join([
        "<!-- LEADERBOARD_START -->",
        f"> Last updated **{_updated_at_label()}**. Last {WINDOW_DAYS} days, current free catalog only. "
        f"Models with fewer than {MIN_SAMPLE} attempts show as `new`.",
        "",
        *lines,
        "",
        "<!-- LEADERBOARD_END -->",
    ])


def update_readme_leaderboard(readme_path: Path | None = None, min_runs: int = 1) -> dict:
    readme_path = readme_path or Path("README.md")
    block = build_readme_leaderboard_block(min_runs=min_runs)
    if block is None:
        LOG.warning("No live leaderboard rows; skipping README update")
        return {"success": False, "error": "No leaderboard rows"}

    content = readme_path.read_text(encoding="utf-8")
    pattern = r"<!-- LEADERBOARD_START -->.*?<!-- LEADERBOARD_END -->"
    if re.search(pattern, content, re.DOTALL):
        new_content = re.sub(pattern, lambda _: block, content, flags=re.DOTALL)
    else:
        new_content = content + "\n\n## Live leaderboard\n\n" + block + "\n"

    readme_path.write_text(new_content, encoding="utf-8")
    LOG.info("README leaderboard updated")
    return {"success": True, "path": str(readme_path)}


def write_pages_leaderboard(docs_dir: Path | None = None, min_runs: int = 1) -> dict:
    docs_dir = docs_dir or Path("docs")
    docs_dir.mkdir(parents=True, exist_ok=True)
    entries = _leaderboard_entries(min_runs=min_runs)
    now = datetime.now(timezone.utc)
    out = docs_dir / "index.html"
    out.write_text(render_site(entries, now, WINDOW_DAYS, MIN_SAMPLE), encoding="utf-8")
    (docs_dir / "latest.json").write_text(
        json.dumps({
            "updated_at": now.isoformat(timespec="seconds"),
            "window_days": WINDOW_DAYS,
            "min_attempts_to_rank": MIN_SAMPLE,
            "models": [{k: v for k, v in e.items() if k != "recent"} for e in entries],
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    LOG.info("Pages leaderboard written: %s", out)
    return {"success": True, "path": str(out), "models": len(entries)}


def digest_text(count: int = 3) -> str:
    ranked = [e for e in _leaderboard_entries() if e["rank"]][:count]
    return "\n".join(
        f"• {e['name']}: answered {_pct(e['answered_rate'])}, {_sec(e['latency_sec'])}" for e in ranked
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

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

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

    result = {"index": None, "readme": None, "pages": None, "redact": None}
    if args.redact_raw_errors:
        result["redact"] = redact_raw_error_messages()

    if not args.skip_index:
        result["index"] = generate_model_index(min_runs=args.min_runs, window_days=args.window_days)

    if args.update_readme:
        result["readme"] = update_readme_leaderboard(min_runs=args.leaderboard_min_runs)

    if args.write_pages:
        result["pages"] = write_pages_leaderboard(min_runs=args.leaderboard_min_runs)

    if args.update_readme or args.write_pages or args.redact_raw_errors:
        print(json.dumps(result, indent=2))
    else:
        print(json.dumps(result["index"], indent=2))


if __name__ == "__main__":
    main()
