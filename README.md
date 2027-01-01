# Free Model Pulse

Availability and speed of the free text models on OpenRouter, measured with real API requests. Runs are scheduled on weekdays; the leaderboard shows when the last one finished.

[Live leaderboard](https://mohabdelkarim.github.io/free-model-pulse/) | [JSON](https://mohabdelkarim.github.io/free-model-pulse/latest.json)

[![Benchmark](https://github.com/mohabdelkarim/free-model-pulse/actions/workflows/benchmark.yml/badge.svg)](https://github.com/mohabdelkarim/free-model-pulse/actions/workflows/benchmark.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

## Leaderboard

<!-- LEADERBOARD_START -->
> Last measured **01 Jan 2027, 12:54 UTC**. Last 30 days, current free catalog only. Models with fewer than 5 attempts show as `new`.

| # | Model | Answered | Without 429s | Rate limited | Check passed | First token | Total time | Output tok/s | Timed replies |
|---|-------|---------:|-------------:|-------------:|-------------:|------------:|-----------:|-------------:|--------------:|
| 1 | [NVIDIA: Nemotron 3.5 Super VL](https://openrouter.ai/nvidia/nemotron-3.5-super-vl:free) | 100% (16/16) | 100% | 0% | 100% | 0.45s | 7.06s | 107 | 2 |
| 2 | [NVIDIA: Nemotron 3 Nano Omni](https://openrouter.ai/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free) | 100% (16/16) | 100% | 0% | 100% | 0.58s | 8.06s | 100 | 2 |
| 3 | [NVIDIA: Nemotron 3.5 Lightning](https://openrouter.ai/nvidia/nemotron-3.5-lightning:free) | 100% (16/16) | 100% | 0% | 100% | 0.34s | 20.46s | 65 | 2 |
| 4 | [Recursive: Flint 1.1](https://openrouter.ai/recursive/flint-v1.1:free) | 100% (16/16) | 100% | 0% | 100% | 0.98s | 23.42s | 26 | 2 |
| 5 | [NVIDIA: Nemotron 3 Ultra](https://openrouter.ai/nvidia/nemotron-3-ultra-550b-a55b:free) | 88% (14/16) | 88% | 0% | 100% | 0.53s | 5.78s | 109 | 2 |
| 6 | [Particle AI: Particle-1](https://openrouter.ai/particle-ai/particle-1:free) | 86% (6/7) | 100% | 14% | 100% | 0.54s | 2.71s | 87 | 1 |
| 7 | [LiquidAI: LFM3-1.7B](https://openrouter.ai/liquid/lfm-3-1.7b:free) | 81% (13/16) | 87% | 6% | n/a | n/a | n/a | n/a | 0 |
| 8 | [Google: Gemma 4 26B A4B](https://openrouter.ai/google/gemma-4-26b-a4b-it:free) | 25% (4/16) | 100% | 75% | 100% | 0.67s | 5.39s | 44 | 1 |
| 9 | [Google: Gemma 4 31B](https://openrouter.ai/google/gemma-4-31b-it:free) | 25% (4/16) | 100% | 75% | 100% | 0.91s | 7.11s | 33 | 1 |
| 10 | [Z.ai: GLM 5.3](https://openrouter.ai/z-ai/glm-5.3:free) | 11% (1/9) | 100% | 89% | n/a | n/a | n/a | n/a | 0 |
| new | [Prime Intellect: INTELLECT-4](https://openrouter.ai/prime-intellect/intellect-4:free) | 50% (2/4) | 100% | 50% | 100% | 0.32s | 1.83s | 284 | 1 |

<!-- LEADERBOARD_END -->

---

## Quick tour

Filter by what you need (tools, JSON schema, image input, open weights, context size), then pick a model with several attempts. The address bar keeps your filters and sorting, so you can share the link. Compare **First token** with **Total time**, then check the rate-limit column before choosing it for a live application.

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

Schedules are set for 12:23 UTC (discovery) and 00:17 UTC (benchmark), Monday to Friday. GitHub often starts scheduled jobs hours late, so check the "Last measured" time.

### What stops a bad publish

- **Free means free.** A model is tested only when OpenRouter lists its prompt and completion price and every price is exactly zero. Missing, negative or unreadable prices do not count as free. Any reported charge stops the run.
- **A broken list is refused.** An empty list, or one that lost more than half its models, does not replace the last good one. If the drop is real, run the workflow with `force` (discovery) or `force_catalog` (benchmark).
- **All or nothing.** README, page and JSON come from one snapshot. If analysis fails, none of them change and the run turns red.
- **Old data looks old.** The time shown is when models were last measured, not when the page was built. Discovery fails if a scheduled weekday passed without a measurement.
- **Results survive a failed push.** They are attached to the workflow run as `unpublished-results`.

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

`latest.json` has three times: `measured_at` (last real test), `catalog_checked_at` (last look at the model list) and `updated_at` (when the file was written). `capabilities` is what OpenRouter declares, not something tested here. `released` is the month OpenRouter listed the model.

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

Versions are locked. To work on the code, install `requirements-dev.txt` instead.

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

# Or only the models that have no results yet
python benchmark.py --new-only

# Generate leaderboard, refresh README, write Pages
python analyze.py --min-runs 1 --update-readme --write-pages
```

### 4. Run it on GitHub Actions

Add this secret to your repo (Slack webhooks `SLACK_WEBHOOK_AI_PIPELINES` and `SLACK_WEBHOOK_ALERTS` are optional):

| Secret | Value |
|--------|-------|
| `OPENROUTER_API_KEY` | `sk-or-...` |

Then follow [Scheduled runs](#scheduled-runs). Without that step a fork skips both workflows.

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
| **Answered** | Share of all attempts that returned a reply, rate limits included, with the counts. Decides the ranking. |
| **Without 429s** | Same, with rate limited attempts left out (`success_rate` in the JSON). |
| **Rate limited** | Share of attempts that ended in HTTP 429 after retries. Limits on our own account are excluded. |
| **Check passed** | Share of replies to the counting prompt that were complete and exact. |
| **First token** | Median seconds until the model starts replying. |
| **Total time** | Median seconds for the full reply. Retry waits are not included. |
| **Output tok/s** | Median generated tokens (reasoning included) divided by total time. |
| **Timed replies** | How many replies the three speed numbers rest on. With only a few, expect them to move. |
| **new** | Fewer than 5 attempts, so not ranked yet. |

An attempt is one model in one run, after up to 3 requests. The raw data has the number of requests (`http_requests`) and the time including waits (`wall_time_sec`) for runs from 2027 on. A reply that is cut off before it ends counts as a failure. The 95th percentile appears in the data from 20 timed replies.

Speed only compares runs with the same prompt text (first number of the version in `prompts.json`). **Check passed** only compares runs with the same check (full version). Older runs still count for availability.

> **This is operational data, not a quality ranking.** A slow model can be smarter than a fast one.

---

## Limitations

1. One prompt, a few attempts per weekday: a small sample.
2. Measured from GitHub Actions runners, so your network latency will differ.
3. The benchmark account has purchased OpenRouter credits, which raises the daily free request limit. OpenRouter allows 20 free requests a minute and 50 a day, or 1,000 a day after buying 10 credits, shared by all free models ([limits](https://openrouter.ai/docs/api/reference/limits), checked 1 January 2027).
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

## Scheduled runs

The scheduled workflows run only in this repository. They commit under my account with a `PUSH_TOKEN` secret, and nothing is pushed if the token is missing or belongs to someone else.

To use them in a fork, put your own repository, login and name in the `if:` lines of the workflows and in `.github/owner-git.sh`. Then add a `PUSH_TOKEN` that can write to the repository and read your email addresses.
