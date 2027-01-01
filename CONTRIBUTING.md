# Contributing

Thanks for taking an interest in Free Model Pulse.

## Ground rules

1. Keep commits under your own GitHub identity only.
2. Do not add Co authored by trailers for bots or AI agents.
3. Prefer small, focused pull requests.
4. Run `ruff check .` and `pytest tests/ -v` before opening a PR

## Local setup

```bash
git clone https://github.com/mohabdelkarim/free-model-pulse.git
cd free-model-pulse
pip install -r requirements-dev.txt
cp .env.example .env
```

Add your `OPENROUTER_API_KEY` to `.env`, then:

```bash
python watch_models.py
python benchmark.py
python analyze.py --min-runs 1 --update-readme --write-pages
```

## What to change

1. Discovery logic lives in `watch_models.py`.
2. Benchmarks live in `benchmark.py`.
3. Aggregation and published tables live in `analyze.py`.
4. The site is rendered by `pages.py`.
5. Shared helpers live in `common.py`.
6. `prompts.json`: raise the first version number when a prompt text changes, the second when only its check or the token limit changes.
7. Dependencies: edit the `.in` files, then lock them again:

```bash
uv pip compile --universal --python-version 3.11 --generate-hashes requirements.in -o requirements.txt
uv pip compile --universal --python-version 3.11 --generate-hashes requirements-dev.in -c requirements.txt -o requirements-dev.txt
```

## Pull requests

1. Describe the why in a few sentences.
2. Link related issues when they exist.
3. Keep secrets out of the repo.

## Issues

Use the bug report template for failures. Include workflow run links when CI is involved.
