#!/usr/bin/env python3
"""
Shared utilities for free-model-pulse.

Provides:
- Path management for data directories
- Atomic file operations (write to temp, then rename)
- CSV append helpers with header safety
- JSON/JL file helpers
- Environment variable access
- Structured logging helpers
"""

import csv
import hashlib
import json
import logging
import os
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


def read_env_file(path: Path | None = None) -> dict[str, str]:
    path = path or Path(__file__).with_name(".env")
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def load_env(path: Path | None = None) -> None:
    """Load settings from .env. Variables already set in the environment win.

    The API key stays out of the environment: only get_api_key() reads it.
    """
    for key, value in read_env_file(path).items():
        if key != "OPENROUTER_API_KEY":
            os.environ.setdefault(key, value)


def get_api_key(path: Path | None = None) -> str:
    return os.getenv("OPENROUTER_API_KEY") or read_env_file(path).get("OPENROUTER_API_KEY", "")


load_env()

DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
CATALOG_DIR = DATA_DIR / "catalog"
RAW_DIR = DATA_DIR / "raw"
DERIVED_DIR = DATA_DIR / "derived"

CURRENT_MODELS_FILE = CATALOG_DIR / "current_free_models.json"
HISTORY_FILE = CATALOG_DIR / "free_models_history.jsonl"
BENCHMARK_RUNS_FILE = RAW_DIR / "benchmark_runs.csv"
MODEL_INDEX_FILE = DERIVED_DIR / "model_index.csv"

BENCHMARK_CSV_COLUMNS = [
    "run_id",
    "benchmark_reason",
    "timestamp_utc",
    "prompt_version",
    "model_id",
    "canonical_family",
    "display_name",
    "context_length",
    "latency_sec",
    "status",
    "error_message",
    "response_id",
    "finish_reason",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cached_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
    "cost",
    # Added with benchmark v2. New columns go at the end so old files migrate in place.
    "prompt_id",
    "ttft_sec",
    "answer_ok",
    "rate_limit_source",
    "http_requests",
    "wall_time_sec",
]

INDEX_COLUMNS = [
    "model_id",
    "display_name",
    "canonical_family",
    "context_length",
    "total_runs",
    "successful_runs",
    "failed_runs",
    "rate_limited_runs",
    "infra_runs",
    "success_rate",
    "error_rate",
    "rate_limited_rate",
    "answered_rate",
    "correct_rate",
    "checked_runs",
    "timing_samples",
    "ttft_sec_median",
    "run_coverage",
    "latency_sec_avg",
    "latency_sec_median",
    "latency_sec_p95",
    "latency_sec_min",
    "latency_sec_max",
    "prompt_tokens_avg",
    "completion_tokens_avg",
    "total_tokens_avg",
    "tokens_per_sec_median",
    "cost_avg",
    "cost_total",
    "first_seen",
    "last_seen",
]

RETRY_DELAY_BASE = 2
MAX_RETRY_DELAY = 60

# Infra / account failures — recorded, but excluded from model success_rate.
INFRA_STATUSES = frozenset({"quota", "auth"})
MODEL_FAILURE_STATUSES = frozenset({"error", "timeout"})


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    numeric_level = getattr(logging, log_level, logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    logger = logging.getLogger("free_model_pulse")
    logger.setLevel(numeric_level)
    logger.handlers.clear()
    logger.addHandler(handler)
    logger.propagate = False

    return logger


def get_logger(name: str = "free_model_pulse") -> logging.Logger:
    """Child loggers inherit the handler and level that setup_logging() installs."""
    root = "free_model_pulse"
    return logging.getLogger(name if name == root else f"{root}.{name}")


LOG = get_logger()


def get_run_id() -> str:
    return f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def safe_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def safe_int(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(float(value))
    except (ValueError, TypeError):
        return default


@contextmanager
def atomic_open(path: Path, newline: str | None = "\n"):
    """Write to a temporary file and swap it in, so readers never see half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as f:
            yield f
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)
    except BaseException:
        Path(temp_path).unlink(missing_ok=True)
        raise


def atomic_text_write(path: Path, text: str) -> None:
    with atomic_open(path) as f:
        f.write(text)


def atomic_json_write(path: Path, data: dict) -> None:
    with atomic_open(path) as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def atomic_csv_write(path: Path, rows: list[dict], columns: list[str]) -> None:
    with atomic_open(path, newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def load_json(path: Path) -> Optional[dict]:
    """None when the file does not exist. A file that is there but broken is an error."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"Cannot read {path}: {exc}") from exc


def save_json(path: Path, data: dict) -> None:
    atomic_json_write(path, data)


def append_jsonl(path: Path, record: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    line = json.dumps(record, ensure_ascii=False) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def ensure_csv_header(path: Path, columns: list[str]) -> bool:
    """Ensure CSV header exists. Never wipe existing rows on mismatch."""
    path = Path(path)
    if path.exists() and path.stat().st_size > 0:
        try:
            with open(path, "r", newline="", encoding="utf-8") as f:
                reader = csv.reader(f)
                header = next(reader, None)
        except (csv.Error, IOError) as exc:
            raise ValueError(f"Cannot read CSV header from {path}: {exc}") from exc

        if header == columns:
            return False
        if header and header == columns[: len(header)]:
            # Schema grew at the end: add empty columns, keep every existing value.
            atomic_csv_write(path, read_csv(path), columns)
            return False
        raise ValueError(
            f"CSV header mismatch in {path}: got {header!r}, expected {list(columns)!r}. "
            "Refusing to overwrite existing data."
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
    return True


def append_csv_row(
    path: Path,
    row: dict[str, Any],
    columns: list[str] | None = None,
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = list(columns) if columns is not None else list(row.keys())
    ensure_csv_header(path, fieldnames)

    ordered = {col: row.get(col, "") for col in fieldnames}
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writerow(ordered)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return list(reader)


def load_prompts() -> dict:
    prompt_file = os.getenv("BENCHMARK_PROMPT_FILE", "prompts.json")
    path = Path(prompt_file)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"version": "unknown", "prompts": [], "default_prompt_id": None}


def sanitize_error_message(message: str, max_len: int = 200) -> str:
    """Strip secrets / key URLs before persisting error text to public data."""
    import re

    text = message or ""
    text = re.sub(
        r"https?://openrouter\.ai/workspaces/[^\s\"']+/keys/[A-Za-z0-9_-]+",
        "[redacted-key-url]",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"sk-or-[A-Za-z0-9_-]+", "[redacted-key]", text)
    text = re.sub(r"\b[a-f0-9]{32,}\b", "[redacted-hex]", text, flags=re.IGNORECASE)
    text = re.sub(r"\buser_[A-Za-z0-9]{10,}\b", "[redacted-user]", text)
    return text[:max_len]


def get_api_headers() -> dict:
    headers = {}
    api_key = get_api_key()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    site_url = os.getenv("OPENROUTER_SITE_URL")
    if site_url:
        headers["HTTP-Referer"] = site_url
    if site_url or os.getenv("OPENROUTER_SITE_EMAIL"):
        headers["X-Title"] = "Free Model Pulse"
    return headers


def compute_backoff_delay(attempt: int, retry_after: Optional[int] = None) -> float:
    if retry_after and retry_after > 0:
        return min(retry_after, MAX_RETRY_DELAY)
    delay = RETRY_DELAY_BASE * (2 ** attempt)
    jitter = delay * 0.1 * (int(hashlib.md5(str(time.time()).encode()).hexdigest()[:2], 16) % 10)
    return min(delay + jitter, MAX_RETRY_DELAY)


def html_escape(value: Any) -> str:
    import html

    return html.escape("" if value is None else str(value), quote=True)


ensure_csv = ensure_csv_header
