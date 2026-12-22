"""Render the static GitHub Pages site. No build step, works without JavaScript."""

from __future__ import annotations

import json
from datetime import datetime
from html import escape

SITE_URL = "https://mohabdelkarim.github.io/free-model-pulse/"
REPO_URL = "https://github.com/mohabdelkarim/free-model-pulse"
TITLE = "Free Model Pulse: availability and speed of free OpenRouter models"
DESCRIPTION = (
    "Every free LLM on OpenRouter, tested each weekday through the public API: "
    "how often it answers, how often it is rate limited, and how fast it is."
)
OUTCOME_LABELS = {"ok": "answered", "limited": "rate limited", "fail": "failed"}

# (heading, entry key, formatter name, lower is better)
COLUMNS = [
    ("Answered", "answered_rate", "pct", False),
    ("Success", "success_rate", "pct", False),
    ("Rate limited", "rate_limited_rate", "pct", True),
    ("Correct", "correct_rate", "pct", False),
    ("First token", "ttft_sec", "sec", True),
    ("Total time", "latency_sec", "sec", True),
    ("Tokens/s", "tokens_per_sec", "int", False),
    ("Context", "context_length", "ctx", False),
    ("Attempts", "attempts", "int", False),
]

FORMATS = {
    "pct": lambda v: f"{v * 100:.0f}%",
    "sec": lambda v: f"{v:.2f}s",
    "int": lambda v: f"{v:.0f}",
    "ctx": lambda v: f"{v // 1000}k" if v >= 1000 else str(v),
}

CSS = """
:root{--bg:#fff;--ink:#1a1a1a;--muted:#666;--line:#e2e2e2;--strong:#1a1a1a;--link:#0b57b7;--hover:#f6f6f6;
--ok:#3a8a55;--limited:#c99a2e;--fail:#b8453e}
@media (prefers-color-scheme:dark){:root{--bg:#121212;--ink:#e6e6e6;--muted:#999;--line:#2c2c2c;--strong:#777;
--link:#7fb0f0;--hover:#1b1b1b;--ok:#55a872;--limited:#d3a94a;--fail:#d0655e}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 20px 48px}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--link);outline-offset:1px}
header{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:4px 24px;
border-bottom:1px solid var(--strong);padding-bottom:10px}
h1{font-size:18px;margin:0}
nav{display:flex;gap:18px}
p{margin:12px 0;max-width:80ch}
.muted{color:var(--muted)}
.tools{display:flex;flex-wrap:wrap;gap:8px 24px;align-items:center;justify-content:space-between;margin:20px 0 8px}
input{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:3px;
padding:5px 8px;width:260px;max-width:100%}
.legend{display:flex;gap:14px;color:var(--muted);font-size:12px}
.legend i{display:inline-block;width:8px;height:8px;margin-right:5px}
.wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{padding:7px 6px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
thead th{font-size:12px;font-weight:600;color:var(--muted);border-bottom-color:var(--strong);vertical-align:bottom}
thead button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer}
thead button:hover{color:var(--ink)}
th[aria-sort] button{color:var(--ink)}
th[aria-sort=ascending] button::after{content:" \\2191"}
th[aria-sort=descending] button::after{content:" \\2193"}
tbody tr:hover>*{background:var(--hover)}
.rank{color:var(--muted);width:1%}
.model{text-align:left}
tbody th{font-weight:600}
.id{display:block;font:12px/1.4 ui-monospace,SFMono-Regular,Consolas,monospace;color:var(--muted);
background:none;border:0;padding:0;cursor:copy;text-align:left;max-width:230px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.runs{text-align:left}
.strip{display:flex;gap:1px}
.strip i{width:3px;height:12px}
.ok{background:var(--ok)}.limited{background:var(--limited)}.fail{background:var(--fail)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
h2{font-size:14px;margin:36px 0 8px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 20px;margin:0;max-width:90ch}
dt{font-weight:600}dd{margin:0}
footer{margin-top:28px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}
@media (max-width:1120px){[data-label=Context],[data-key=context_length],th:has(>[data-key=context_length]){display:none}}
@media (max-width:760px){
main{padding:16px 12px 32px}
.rank{display:none}
.model{position:sticky;left:0;background:var(--bg);white-space:normal;min-width:170px;max-width:170px;padding-left:0}
.id{display:none}
dl{display:block}dd{margin-bottom:8px}
}
"""

JS = """
const body=document.querySelector('tbody');
document.querySelectorAll('thead button').forEach(btn=>btn.onclick=()=>{
  const th=btn.parentElement,key=btn.dataset.key,low=btn.dataset.low==='1';
  const dir=th.getAttribute('aria-sort')===(low?'ascending':'descending')?(low?-1:1):(low?1:-1);
  document.querySelectorAll('th[aria-sort]').forEach(o=>o.removeAttribute('aria-sort'));
  th.setAttribute('aria-sort',dir===1?'ascending':'descending');
  [...body.rows].sort((a,b)=>{
    const x=a.querySelector(`[data-key="${key}"]`).dataset.v,y=b.querySelector(`[data-key="${key}"]`).dataset.v;
    if(x===''||y==='')return (x==='')-(y==='');
    return (x-y)*dir;
  }).forEach(r=>body.append(r));
});
const q=document.getElementById('q');
if(q)q.oninput=()=>{const t=q.value.trim().toLowerCase();
  [...body.rows].forEach(r=>r.hidden=!r.dataset.search.includes(t));};
document.querySelectorAll('[data-copy]').forEach(b=>b.onclick=async()=>{
  const id=b.dataset.copy;
  try{await navigator.clipboard.writeText(id);b.textContent='Copied';}
  catch{b.textContent='Copy failed';}
  setTimeout(()=>b.textContent=id,1200);
});
"""

ICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
    "%3Cpath d='M2 17h8l4-10 6 19 3-9h7' fill='none' stroke='%23888' stroke-width='3'/%3E%3C/svg%3E"
)


def _cell(entry: dict, heading: str, key: str, fmt: str) -> str:
    value = entry.get(key)
    text = "n/a" if value is None else FORMATS[fmt](value)
    raw = "" if value is None else value
    return f'<td data-key="{key}" data-v="{raw}" data-label="{heading}">{text}</td>'


def _strip(recent: list) -> str:
    if not recent:
        return ""
    ticks = "".join(
        f'<i class="{kind}" title="{escape(day)}: {OUTCOME_LABELS[kind]}"></i>' for day, kind in recent
    )
    kinds = [kind for _, kind in recent]
    summary = ", ".join(f"{kinds.count(k)} {label}" for k, label in OUTCOME_LABELS.items())
    return f'<span class="strip" role="img" aria-label="Last {len(recent)} runs: {summary}">{ticks}</span>'


def _row(entry: dict) -> str:
    model_id = escape(entry["model_id"], quote=True)
    name = escape(entry["name"])
    search = escape(f"{entry['name']} {entry['model_id']}".lower(), quote=True)
    cells = "".join(_cell(entry, h, k, f) for h, k, f, _ in COLUMNS)
    return (
        f'<tr data-search="{search}"><td class="rank">{entry["rank"] or "new"}</td>'
        f'<th scope="row" class="model"><a href="https://openrouter.ai/{model_id}">{name}</a>'
        f'<button type="button" class="id" data-copy="{model_id}" title="Copy model ID">{model_id}</button></th>'
        f'{cells}<td class="runs">{_strip(entry.get("recent") or [])}</td></tr>'
    )


def render_site(entries: list[dict], updated: datetime, window_days: int, min_sample: int) -> str:
    heads = "".join(
        f'<th scope="col"><button type="button" data-key="{key}" data-low="{int(low)}">{heading}</button></th>'
        for heading, key, _, low in COLUMNS
    )
    rows = "\n".join(_row(e) for e in entries) or (
        f'<tr><td colspan="{len(COLUMNS) + 3}">No benchmark data yet. Check back after the next run.</td></tr>'
    )
    structured = json.dumps({
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "Free Model Pulse",
        "description": DESCRIPTION,
        "url": SITE_URL,
        "license": "https://opensource.org/license/mit",
        "dateModified": updated.date().isoformat(),
    })
    stamp = updated.strftime("%d %b %Y, %H:%M UTC")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{TITLE}</title>
<meta name="description" content="{DESCRIPTION}">
<link rel="canonical" href="{SITE_URL}">
<link rel="icon" href="{ICON}">
<meta property="og:type" content="website">
<meta property="og:title" content="{TITLE}">
<meta property="og:description" content="{DESCRIPTION}">
<meta property="og:url" content="{SITE_URL}">
<meta property="og:image" content="{SITE_URL}og.png">
<meta name="twitter:card" content="summary_large_image">
<script type="application/ld+json">{structured}</script>
<style>{CSS}</style>
</head>
<body>
<main>
<header>
<h1>Free Model Pulse</h1>
<nav><a href="#method">Method</a><a href="latest.json">JSON</a><a href="{REPO_URL}">GitHub</a></nav>
</header>
<p>Availability and speed of the free models on OpenRouter, tested every weekday through the public API.</p>
<p class="muted">{len(entries)} models, last {window_days} days. Updated {stamp}.</p>
<div class="tools">
<label><span class="sr">Filter models</span><input id="q" type="search" placeholder="Filter models"></label>
<div class="legend" aria-hidden="true">
<span><i class="ok"></i>Answered</span><span><i class="limited"></i>Rate limited</span><span><i class="fail"></i>Failed</span>
</div>
</div>
<div class="wrap">
<table>
<caption class="sr">Free models ranked by how often they answered</caption>
<thead><tr><th scope="col" class="rank">#</th><th scope="col" class="model">Model</th>{heads}<th scope="col" class="runs">Recent runs</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>
</div>
<h2 id="method">Method</h2>
<dl>
<dt>Answered</dt><dd>Share of all attempts that returned a reply, rate limits included. Sets the ranking.</dd>
<dt>Success</dt><dd>The same, leaving out rate limited attempts.</dd>
<dt>Rate limited</dt><dd>Attempts that still got HTTP 429 after retries. Limits on the benchmark account are excluded.</dd>
<dt>Correct</dt><dd>Replies that contain the expected answer.</dd>
<dt>Speed</dt><dd>Medians for the current prompt. n/a means the model has not answered it yet.</dd>
<dt>Ranking</dt><dd>Needs at least {min_sample} attempts; until then a model is marked new.</dd>
</dl>
<footer>
<p>Measures availability and speed, not model quality. Not affiliated with OpenRouter.</p>
</footer>
</main>
<script>{JS}</script>
</body>
</html>
"""
