# Free Model Pulse

Availability and speed of the free models on OpenRouter, tested every weekday through the public API.

[Live leaderboard](https://mohabdelkarim.github.io/free-model-pulse/) | [JSON](https://mohabdelkarim.github.io/free-model-pulse/latest.json)

[![Benchmark](https://github.com/mohabdelkarim/free-model-pulse/actions/workflows/benchmark.yml/badge.svg)](https://github.com/mohabdelkarim/free-model-pulse/actions/workflows/benchmark.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

## Leaderboard

<!-- LEADERBOARD_START -->
> Last updated **2027 Jan 01 12:54 UTC**. Last 30 days, current free catalog only. Models with fewer than 5 attempts show as `new`.

| # | Model | Answered | Success | Rate limited | Correct | First token | Total time | Output tok/s | Attempts |
|---|-------|---------:|--------:|-------------:|--------:|------------:|-----------:|-------------:|---------:|
| 1 | [NVIDIA: Nemotron 3.5 Super VL](https://openrouter.ai/nvidia/nemotron-3.5-super-vl:free) | 100% | 100% | 0% | 100% | 0.45s | 7.06s | 107 | 17 |
| 2 | [NVIDIA: Nemotron 3 Nano Omni](https://openrouter.ai/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free) | 100% | 100% | 0% | 100% | 0.58s | 8.06s | 100 | 17 |
| 3 | [NVIDIA: Nemotron 3.5 Lightning](https://openrouter.ai/nvidia/nemotron-3.5-lightning:free) | 100% | 100% | 0% | 100% | 0.34s | 20.46s | 65 | 17 |
| 4 | [Recursive: Flint 1.1](https://openrouter.ai/recursive/flint-v1.1:free) | 100% | 100% | 0% | 100% | 0.98s | 23.42s | 26 | 16 |
| 5 | [NVIDIA: Nemotron 3 Ultra](https://openrouter.ai/nvidia/nemotron-3-ultra-550b-a55b:free) | 88% | 88% | 0% | 100% | 0.53s | 5.78s | 109 | 17 |
| 6 | [Particle AI: Particle-1](https://openrouter.ai/particle-ai/particle-1:free) | 86% | 100% | 14% | 100% | 0.54s | 2.71s | 87 | 7 |
| 7 | [LiquidAI: LFM3-1.7B](https://openrouter.ai/liquid/lfm-3-1.7b:free) | 82% | 88% | 6% | n/a | n/a | n/a | n/a | 17 |
| 8 | [Google: Gemma 4 26B A4B](https://openrouter.ai/google/gemma-4-26b-a4b-it:free) | 24% | 100% | 76% | 100% | 0.67s | 5.39s | 44 | 17 |
| 9 | [Google: Gemma 4 31B](https://openrouter.ai/google/gemma-4-31b-it:free) | 24% | 100% | 76% | 100% | 0.91s | 7.11s | 33 | 17 |
| 10 | [Z.ai: GLM 5.3](https://openrouter.ai/z-ai/glm-5.3:free) | 11% | 100% | 89% | n/a | n/a | n/a | n/a | 9 |
| new | [Prime Intellect: INTELLECT-4](https://openrouter.ai/prime-intellect/intellect-4:free) | 50% | 100% | 50% | 100% | 0.32s | 1.83s | 284 | 4 |

<!-- LEADERBOARD_END -->

---

## Quick tour

Pick a model with several attempts. Compare **First token** with **Total time**, then check the rate-limit column before choosing it for a live application.

<details>
<summary>Preview Free Model Pulse</summary>

![Free Model Pulse interface](.github/tour.jpg)

</details>

For an app where a fast first token matters, see how [Citefolio](https://github.com/mohabdelkarim/citefolio) streams its answers.

## Why

OpenRouter offers many **free LLMs**, and its model pages show provider uptime. What your own requests get can be very different, because free capacity is often rate limited. This repo measures that from the outside and keeps the full history.

```
 Weekdays, discovery             Weekdays, benchmark
   ┌──────────────┐             ┌────────────────────────┐
   │ fetch models │────────────▶│ ask every model        │
   │ detect churn │             │ time first and last    │
   │ commit list  │             │ token, check answer    │
   └──────────────┘             │ publish README + site  │
                                └────────────────────────┘
```

Schedules are set for 12:00 UTC (discovery) and 00:00 UTC (benchmark), Monday to Friday. GitHub often starts scheduled jobs hours late, so check the "Last updated" time.

---

## Data Files

```
data/
├── catalog/current_free_models.json     latest list of free models
├── catalog/free_models_history.jsonl    catalog changelog
├── raw/benchmark_runs.csv               one row per model per run
└── derived/model_index.csv              30 day metrics, regenerated each run
docs/latest.json                         the leaderboard as JSON
```

Raw rows are never deleted and measured values are not rewritten. New columns are added at the end, and error text is redacted.

---

## Quick Start

Needs Python 3.11 or newer.

### 1. Clone and install

```bash
git clone https://github.com/mohabdelkarim/free-model-pulse.git
cd free-model-pulse
pip install -r requirements.txt
```

### 2. Set your API key

```bash
cp .env.example .env
# Add: OPENROUTER_API_KEY=sk-or-...
```

### 3. Run locally

```bash
# Discover what is free right now
python watch_models.py

# Benchmark all of them
python benchmark.py

# Generate leaderboard, refresh README, write Pages
python analyze.py --min-runs 1 --update-readme --write-pages
```

### 4. Deploy to GitHub Actions

Add this secret to your repo (Slack webhooks `SLACK_WEBHOOK_AI_PIPELINES` and `SLACK_WEBHOOK_ALERTS` are optional):

| Secret | Value |
|--------|-------|
| `OPENROUTER_API_KEY` | `sk-or-...` |

That is it. Both workflows start running automatically.

Live Pages mirror: https://mohabdelkarim.github.io/free-model-pulse/

---

## GitHub Actions Workflows

| Workflow | When | What |
|----------|------|------|
| `ci.yml` | pull requests and code changes on `main` | lint and unit tests |
| `model-watch.yml` | weekdays | refresh the free model list |
| `benchmark.yml` | weekdays | test, discover, benchmark, publish, commit |

`benchmark.yml` has a `dry_run` option that benchmarks without committing.

---

## Metrics Explained

All numbers cover the last **30 days**.

| Metric | What it means |
|--------|---------------|
| **Answered** | Share of all attempts that returned a reply, rate limits included. Decides the ranking. |
| **Success** | Same, with rate limited attempts left out. |
| **Rate limited** | Share of attempts that ended in HTTP 429 after retries. Limits on our own account are excluded. |
| **Correct** | Share of replies that contain the expected answer. |
| **First token** | Median seconds until the model starts replying. |
| **Total time** | Median seconds for the full reply. Retry waits are not included. |
| **Output tok/s** | Median generated tokens (reasoning included) divided by total time. |
| **new** | Fewer than 5 attempts, so not ranked yet. |

Speed and correctness only compare runs of the current prompt (`prompts.json`, version 2). Older runs still count for availability.

> **This is operational data, not a quality ranking.** A slow model can be smarter than a fast one.

---

## Limitations

1. One prompt, a few attempts per weekday: a small sample.
2. Measured from GitHub Actions runners, so your network latency will differ.
3. The benchmark account has purchased OpenRouter credits, which raises the daily free request limit. A brand new account gets far fewer requests per day.
4. The free catalog **changes without notice**.

---

## Environment Variables

Set them in the shell or in a `.env` file.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `OPENROUTER_API_KEY` | Yes | (required) | Your OpenRouter key |
| `OPENROUTER_SITE_URL` | | (none) | Sent to OpenRouter as the referrer |
| `BENCHMARK_TIMEOUT_SEC` | | `120` | Limit for one full reply |
| `BENCHMARK_MAX_RETRIES` | | `3` | Attempts on rate limit or server error |

---

## License

MIT. See [LICENSE](LICENSE).

## Scheduled publishing

Scheduled Git writes require the repository secret `PUSH_TOKEN`. The workflow checks the account, primary verified email, remote and branch before publishing through the GitHub CLI. A missing or mismatched credential stops publication. Checkout credentials are never reused for pushes.

For a fork, review the repository and owner checks in the workflow and `.github/owner-git.sh` before enabling scheduled writes. Use a token limited to the intended repository with Contents read/write and Email addresses read. Grant issue or pull request permissions only if you use those features.
