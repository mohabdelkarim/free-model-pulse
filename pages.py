"""Render the static GitHub Pages site. No build step, works without JavaScript."""

from __future__ import annotations

import json
from datetime import datetime
from html import escape

SITE_URL = "https://mohabdelkarim.github.io/free-model-pulse/"
REPO_URL = "https://github.com/mohabdelkarim/free-model-pulse"
TITLE = "Free Model Pulse: which free OpenRouter models answer right now"
DESCRIPTION = (
    "Every free LLM on OpenRouter, tested each weekday with a plain free API key: "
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
    ("Output tok/s", "tokens_per_sec", "int", False),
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
:root{--bg:#f6f7f9;--surface:#fff;--ink:#151a23;--muted:#586173;--line:#dfe3ea;--link:#1d4fd0;
--ok:#12875a;--limited:#d28a00;--fail:#cf3a43}
@media (prefers-color-scheme:dark){:root{--bg:#10141c;--surface:#171d28;--ink:#e8ecf3;--muted:#9ca7ba;
--line:#2a3342;--link:#8fb0ff;--ok:#34c08a;--limited:#f0b03f;--fail:#f26d74}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 "IBM Plex Sans",system-ui,sans-serif}
main{max-width:1180px;margin:0 auto;padding:40px 20px 64px}
a{color:var(--link)}
:focus-visible{outline:2px solid var(--link);outline-offset:2px}
h1{font-size:clamp(1.8rem,4vw,2.6rem);line-height:1.15;margin:0 0 10px;letter-spacing:-.01em}
p{max-width:68ch}
.lede,.muted{color:var(--muted)}
.pick{background:var(--surface);border:1px solid var(--line);border-left:5px solid var(--ok);
border-radius:6px;padding:16px 20px;margin:24px 0}
.pick h2{margin:0;font-size:1.35rem}
.pick p{margin:6px 0 0}
code{font-family:"IBM Plex Mono",ui-monospace,Consolas,monospace;font-size:.85rem;overflow-wrap:anywhere}
button,input{font:inherit;color:inherit;background:var(--surface);border:1px solid var(--line);border-radius:6px}
button{cursor:pointer;padding:3px 10px}
input{padding:8px 12px;width:min(340px,100%)}
.tools{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;margin:20px 0 12px}
.legend{display:flex;gap:16px;font-size:.9rem;color:var(--muted)}
.legend i{display:inline-block;width:6px;height:14px;margin-right:6px;vertical-align:-2px}
.wrap{background:var(--surface);border:1px solid var(--line);border-radius:6px;overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:.92rem;font-variant-numeric:tabular-nums}
th,td{padding:10px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
thead th{font-weight:600;color:var(--muted);vertical-align:bottom;white-space:normal}
thead button{border:0;background:none;padding:0;font-weight:600;text-align:inherit}
th[aria-sort] button{color:var(--ink);text-decoration:underline}
.model{text-align:left;white-space:normal;min-width:230px}
tbody th{font-weight:600}
tbody th .id{display:block;font-weight:400;color:var(--muted)}
.strip{display:flex;gap:2px;margin:6px 0 0;height:16px}
.strip i{width:5px;border-radius:1px}
.ok{background:var(--ok)}.limited{background:var(--limited);height:65%;align-self:flex-end}
.fail{background:var(--fail);height:35%;align-self:flex-end}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
footer{margin-top:28px;font-size:.92rem;color:var(--muted)}
@media (max-width:760px){
.wrap{background:none;border:0;overflow:visible}
table,tbody,tr,td,tbody th{display:block}
thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
tr{background:var(--surface);border:1px solid var(--line);border-radius:6px;margin-bottom:12px;
display:grid;grid-template-columns:repeat(3,1fr);padding:6px}
td,tbody th{border:0;text-align:left;padding:6px 8px;white-space:normal}
tbody th{grid-column:1/-1;min-width:0}
td.rank{grid-column:1/-1;color:var(--muted);padding-bottom:0}
td[data-label]::before{content:attr(data-label);display:block;font-size:.75rem;color:var(--muted)}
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
  try{await navigator.clipboard.writeText(b.dataset.copy);b.textContent='Copied';}
  catch{b.textContent='Copy failed';}
});
"""

ICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
    "%3Crect width='32' height='32' rx='6' fill='%23151a23'/%3E"
    "%3Cpath d='M3 17h7l3-9 6 17 3-8h7' fill='none' stroke='%2334c08a' stroke-width='3'/%3E%3C/svg%3E"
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
        f'<span class="id"><code>{model_id}</code></span>{_strip(entry.get("recent") or [])}</th>'
        f"{cells}</tr>"
    )


def _pick(entries: list[dict]) -> str:
    best = next((e for e in entries if e["rank"] == 1), None)
    if not best:
        return ""
    model_id = escape(best["model_id"], quote=True)
    speed = "" if best["latency_sec"] is None else f" Typical full response: {best['latency_sec']:.2f}s."
    return (
        '<section class="pick" aria-label="Most dependable free model">'
        f"<h2>Most dependable right now: {escape(best['name'])}</h2>"
        f"<p>Answered {best['answered_rate'] * 100:.0f}% of {best['attempts']} attempts.{speed}</p>"
        f'<p><code>{model_id}</code> <button type="button" data-copy="{model_id}">Copy model ID</button></p>'
        "</section>"
    )


def render_site(entries: list[dict], updated: datetime, window_days: int, min_sample: int) -> str:
    heads = "".join(
        f'<th scope="col"><button type="button" data-key="{key}" data-low="{int(low)}">{heading}</button></th>'
        for heading, key, _, low in COLUMNS
    )
    rows = "\n".join(_row(e) for e in entries) or (
        f'<tr><td colspan="{len(COLUMNS) + 2}">No benchmark data yet. Check back after the next run.</td></tr>'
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
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono&family=IBM+Plex+Sans:wght@400;600&display=swap">
<script type="application/ld+json">{structured}</script>
<style>{CSS}</style>
</head>
<body>
<main>
<h1>Which free models actually answer?</h1>
<p class="lede">Every free model on OpenRouter, asked the same question each weekday with a plain free API key.
Last {window_days} days.</p>
<p class="muted">Updated {updated.strftime("%Y %b %d %H:%M UTC")}</p>
{_pick(entries)}
<div class="tools">
<label><span class="sr">Filter models</span><input id="q" type="search" placeholder="Filter by name or ID"></label>
<div class="legend" aria-hidden="true">
<span><i class="ok"></i>answered</span><span><i class="limited"></i>rate limited</span><span><i class="fail"></i>failed</span>
</div>
</div>
<div class="wrap">
<table>
<caption class="sr">Free models ranked by how often they answered</caption>
<thead><tr><th scope="col">Rank</th><th scope="col" class="model">Model and last runs</th>{heads}</tr></thead>
<tbody>
{rows}
</tbody>
</table>
</div>
<footer>
<p><strong>Answered</strong> counts every attempt, including rate limits, and decides the ranking.
<strong>Success</strong> leaves rate limits out. <strong>Correct</strong> checks the reply itself.
Models with fewer than {min_sample} attempts are marked new and not ranked. Speed comes from the current prompt only,
so it shows n/a until a model has answered it. This measures availability and speed, not intelligence.</p>
<p><a href="latest.json">Data as JSON</a> or <a href="{REPO_URL}">source and full history on GitHub</a>.
Not affiliated with OpenRouter.</p>
</footer>
</main>
<script>{JS}</script>
</body>
</html>
"""
