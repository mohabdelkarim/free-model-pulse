"""Render the static GitHub Pages site. No build step, works without JavaScript."""

from __future__ import annotations

import json
from datetime import datetime
from html import escape

SITE_URL = "https://mohabdelkarim.github.io/free-model-pulse/"
REPO_URL = "https://github.com/mohabdelkarim/free-model-pulse"
TITLE = "Free Model Pulse: availability and speed of free OpenRouter models"
DESCRIPTION = (
    "Free text models on OpenRouter, tested through the public API: how often they answer, "
    "how often they are rate limited, and how fast they are."
)
OUTCOME_LABELS = {"ok": "answered", "limited": "rate limited", "fail": "failed"}

# (heading, entry key, formatter name, lower is better)
COLUMNS = [
    ("Answered", "answered_rate", "pct", False),
    ("Without 429s", "success_rate", "pct", False),
    ("Rate limited", "rate_limited_rate", "pct", True),
    ("Check passed", "correct_rate", "pct", False),
    ("First token", "ttft_sec", "sec", True),
    ("Total time", "latency_sec", "sec", True),
    ("Tokens/s", "tokens_per_sec", "int", False),
    ("Context", "context_length", "ctx", False),
]

# The evidence behind a number, shown next to it.
SAMPLES = {
    "answered_rate": lambda e: f"{e['answers']}/{e['attempts']}",
    "correct_rate": lambda e: f"{round(e['correct_rate'] * e['checked_runs'])}/{e['checked_runs']}",
    "ttft_sec": lambda e: f"n={e['timing_samples']}",
    "latency_sec": lambda e: f"n={e['timing_samples']}",
    "tokens_per_sec": lambda e: f"n={e['timing_samples']}",
}

CAPABILITIES = {"tools": "Tools", "json": "JSON schema", "images": "Image input", "open": "Open weights"}
CONTEXT_CHOICES = [(32_000, "32k"), (128_000, "128k"), (256_000, "256k"), (1_000_000, "1M")]

FORMATS = {
    "pct": lambda v: f"{v * 100:.0f}%",
    "sec": lambda v: f"{v:.2f}s",
    "int": lambda v: f"{v:.0f}",
    "ctx": lambda v: f"{v / 1e6:.0f}M" if v >= 1e6 else f"{v // 1000}k" if v >= 1000 else str(v),
}


def format_time(value: datetime) -> str:
    return value.strftime("%d %b %Y, %H:%M UTC")


def window_label(days: int | None) -> str:
    return f"Last {days} days" if days else "All history"

CSS = """
:root{--bg:#fff;--ink:#1a1a1a;--muted:#666;--line:#e2e2e2;--strong:#1a1a1a;--link:#0b57b7;--hover:#f6f6f6;
--field:#808080;--ok:#2f7d49;--limited:#946800;--fail:#b8453e}
@media (prefers-color-scheme:dark){:root{--bg:#121212;--ink:#e6e6e6;--muted:#999;--line:#2c2c2c;--strong:#777;
--link:#7fb0f0;--hover:#1b1b1b;--field:#8a8a8a;--ok:#55a872;--limited:#d3a94a;--fail:#d0655e}}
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
.tools{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center;margin:20px 0 8px}
[hidden]{display:none!important}
.tools label{display:inline-flex;align-items:center;gap:6px;min-height:28px}
input,select{font:inherit;color:inherit}
input[type=search],select{background:var(--bg);border:1px solid var(--field);border-radius:3px;padding:5px 8px}
input[type=search]{width:240px;max-width:100%}
input[type=checkbox]{width:16px;height:16px;margin:0;accent-color:var(--link)}
.text{font:inherit;color:var(--link);background:none;border:0;padding:4px 0;cursor:pointer}
.text:hover{text-decoration:underline}
.bar{display:flex;flex-wrap:wrap;gap:4px 24px;justify-content:space-between;align-items:baseline;color:var(--muted);font-size:12px}
.bar p{margin:4px 0}
.legend{display:flex;gap:14px}
.legend i{display:inline-block;width:5px;margin-right:5px}
#empty{padding:28px 0;border-bottom:1px solid var(--line)}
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
td small{display:block;font-size:11px;color:var(--muted)}
.rank{color:var(--muted);width:1%}
.model{text-align:left}
tbody th{font-weight:600}
.id{display:flex;gap:8px;align-items:baseline;max-width:300px;min-height:24px;font:inherit;font-size:12px;font-weight:400;
color:var(--muted);background:none;border:0;padding:2px 0;cursor:pointer;text-align:left}
.id code{font:12px/1.4 ui-monospace,SFMono-Regular,Consolas,monospace;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.id span{color:var(--link)}.id:hover span{text-decoration:underline}
.caps{display:block;font-size:12px;font-weight:400;color:var(--muted)}
.runs{text-align:left}
.strip{display:flex;gap:1px;align-items:flex-end;height:12px}
.strip i{width:3px}
i.ok{height:12px}i.limited{height:8px}i.fail{height:4px}
.ok{background:var(--ok)}.limited{background:var(--limited)}.fail{background:var(--fail)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
h2{font-size:14px;margin:36px 0 8px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 20px;margin:0;max-width:90ch}
dt{font-weight:600}dd{margin:0}
footer{margin-top:28px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}
@media (max-width:1060px){
main{padding:16px 12px 32px}
.wrap{overflow:visible}
table,thead,tbody{display:block}
thead tr{display:flex;flex-wrap:wrap;gap:0 16px;align-items:center;padding:4px 0;border-bottom:1px solid var(--strong)}
thead tr::before{content:"Sort by";font-size:12px;color:var(--muted)}
thead th{border:0;padding:0}
thead th.rank,thead th.model,thead th.runs{display:none}
thead button{min-height:40px;padding:0 2px}
tbody tr{display:grid;grid-template-columns:repeat(4,1fr);gap:10px 12px;padding:14px 0;border-bottom:1px solid var(--line)}
tbody tr:hover>*{background:none}
tbody th,tbody td{border:0;padding:0;text-align:left;white-space:normal;min-width:0}
tbody td.rank{display:none}
tbody th,tbody td.runs{grid-column:1/-1}
tbody td[data-label]::before{content:attr(data-label);display:block;font-size:11px;color:var(--muted)}
.id{max-width:100%;min-height:40px;align-items:center}
.tools label,.text{min-height:40px}
dl{display:block}dd{margin-bottom:8px}
}
@media (max-width:520px){tbody tr{column-gap:8px}input[type=search]{width:100%}.tools label:first-child{width:100%}}
@media (max-width:350px){tbody tr{grid-template-columns:repeat(2,1fr)}}
"""

JS = """
const $=id=>document.getElementById(id),body=document.querySelector('tbody'),original=[...body.rows];
const q=$('q'),ctx=$('ctx'),caps=[...document.querySelectorAll('[data-cap]')];
const buttons=[...document.querySelectorAll('thead button')],firstSort=document.querySelector('th[aria-sort]');
let sort=null;
function saveUrl(){
  const p=new URLSearchParams(),on=caps.filter(c=>c.checked).map(c=>c.dataset.cap);
  if(q.value.trim())p.set('q',q.value.trim());
  if(on.length)p.set('supports',on.join(','));
  if(ctx.value)p.set('context',ctx.value);
  if(sort){p.set('sort',sort.key);p.set('dir',sort.dir===1?'asc':'desc');}
  history.replaceState(null,'',(p.size?'?'+p:location.pathname)+location.hash);
}
function applyFilters(){
  const text=q.value.trim().toLowerCase(),on=caps.filter(c=>c.checked).map(c=>c.dataset.cap);
  let shown=0;
  original.forEach(r=>{
    const has=r.dataset.caps.split(' '),size=+r.querySelector('[data-key=context_length]').dataset.v;
    const ok=r.dataset.search.includes(text)&&on.every(c=>has.includes(c))&&size>=+ctx.value;
    r.hidden=!ok;shown+=ok;
  });
  const active=text||on.length||ctx.value;
  $('count').textContent=active?`${shown} of ${original.length} models`:`${original.length} models`;
  $('empty').hidden=shown>0;$('clear').hidden=!active&&!sort;
}
function applySort(){
  document.querySelectorAll('th[aria-sort]').forEach(o=>o.removeAttribute('aria-sort'));
  let rows=original;
  if(sort){
    const {key,dir}=sort,value=r=>r.querySelector(`[data-key="${key}"]`).dataset.v;
    buttons.find(b=>b.dataset.key===key).parentElement.setAttribute('aria-sort',dir===1?'ascending':'descending');
    rows=[...original].sort((a,b)=>{
      const x=value(a),y=value(b);
      if(x===''||y==='')return (x==='')-(y==='');
      return (x-y)*dir;
    });
  }else firstSort.setAttribute('aria-sort','descending');
  rows.forEach(r=>body.append(r));
}
function update(){applySort();applyFilters();saveUrl();}
if(q){
  const p=new URLSearchParams(location.search),on=(p.get('supports')||'').split(',');
  q.value=p.get('q')||'';
  caps.forEach(c=>c.checked=on.includes(c.dataset.cap));
  ctx.value=p.get('context')||'';if(ctx.selectedIndex<0)ctx.value='';
  if(buttons.some(b=>b.dataset.key===p.get('sort')))sort={key:p.get('sort'),dir:p.get('dir')==='asc'?1:-1};
  $('tools').hidden=false;
  applySort();applyFilters();
  q.oninput=ctx.onchange=update;caps.forEach(c=>c.onchange=update);
  buttons.forEach(b=>b.onclick=()=>{
    const now=b.parentElement.getAttribute('aria-sort'),best=b.dataset.low==='1'?1:-1;
    sort={key:b.dataset.key,dir:now===(best===1?'ascending':'descending')?-best:best};
    update();
  });
  document.querySelectorAll('.reset').forEach(b=>b.onclick=()=>{
    q.value=ctx.value='';caps.forEach(c=>c.checked=false);sort=null;update();q.focus();
  });
}
document.querySelectorAll('[data-copy]').forEach(b=>b.onclick=async()=>{
  const label=b.querySelector('span');
  try{await navigator.clipboard.writeText(b.dataset.copy);label.textContent='Copied';}
  catch{label.textContent='Copy failed';}
  $('status').textContent=label.textContent+': '+b.dataset.copy;
  setTimeout(()=>label.textContent='Copy',1500);
});
const hours=(Date.now()-Date.parse($('measured').dateTime))/36e5;
// The longest normal gap is Friday to Monday; past that a scheduled run is missing.
const ago=(n,unit)=>new Intl.RelativeTimeFormat('en').format(-Math.round(n),unit);
$('age').textContent=` (${hours<1?'less than an hour ago':hours<48?ago(hours,'hour'):ago(hours/24,'day')})`
  +(hours>84?'. A scheduled run is overdue, so treat these numbers as old':'');
"""

ICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
    "%3Cpath d='M2 17h8l4-10 6 19 3-9h7' fill='none' stroke='%23888' stroke-width='3'/%3E%3C/svg%3E"
)


def _cell(entry: dict, heading: str, key: str, fmt: str) -> str:
    value = entry.get(key)
    if value is None:
        text = "n/a"
    else:
        text = FORMATS[fmt](value)
        if key in SAMPLES:
            text += f"<small>{SAMPLES[key](entry)}</small>"
    raw = "" if value is None else value
    return f'<td role="cell" data-key="{key}" data-v="{raw}" data-label="{heading}">{text}</td>'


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
    declared = entry["capabilities"]
    caps = f'<span class="caps">{", ".join(CAPABILITIES[c] for c in declared)}</span>' if declared else ""
    return (
        f'<tr role="row" data-search="{search}" data-caps="{" ".join(declared)}">'
        f'<td role="cell" class="rank">{entry["rank"] or "new"}</td>'
        f'<th role="rowheader" scope="row" class="model"><a href="https://openrouter.ai/{model_id}">{name}</a>'
        f'<button type="button" class="id" data-copy="{model_id}" aria-label="Copy model ID {model_id}">'
        f'<code>{model_id}</code><span>Copy</span></button>{caps}</th>'
        f'{cells}<td role="cell" class="runs">{_strip(entry.get("recent") or [])}</td></tr>'
    )


def _head(heading: str, key: str, low: bool) -> str:
    # The page starts sorted by the first column.
    order = ' aria-sort="descending"' if key == COLUMNS[0][1] else ""
    return (
        f'<th role="columnheader" scope="col"{order}>'
        f'<button type="button" data-key="{key}" data-low="{int(low)}">{heading}</button></th>'
    )


def render_site(snapshot: dict) -> str:
    entries = snapshot["entries"]
    measured = snapshot["measured_at"]
    window = window_label(snapshot["window_days"])
    heads = "".join(_head(heading, key, low) for heading, key, _, low in COLUMNS)
    rows = "\n".join(_row(e) for e in entries)
    filters = "".join(
        f'<label><input type="checkbox" data-cap="{key}">{label}</label>' for key, label in CAPABILITIES.items()
    )
    contexts = "".join(f'<option value="{size}">{label} or more</option>' for size, label in CONTEXT_CHOICES)
    structured = json.dumps({
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "Free Model Pulse",
        "description": DESCRIPTION,
        "url": SITE_URL,
        "license": "https://opensource.org/license/mit",
        "dateModified": measured.date().isoformat(),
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
<script type="application/ld+json">{structured}</script>
<style>{CSS}</style>
</head>
<body>
<main>
<header>
<h1>Free Model Pulse</h1>
<nav><a href="#method">Method</a><a href="latest.json">JSON</a><a href="{REPO_URL}">GitHub</a></nav>
</header>
<p>Availability and speed of the free text models on OpenRouter, measured with real API requests. Runs are scheduled on weekdays.</p>
<p class="muted">{window}. Last measured <time id="measured" datetime="{measured.isoformat(timespec="seconds")}">{format_time(measured)}</time><span id="age"></span>. Model list checked {format_time(snapshot["catalog_checked_at"])}.</p>
<div class="tools" id="tools" hidden>
<label><span class="sr">Search by name or model ID</span><input id="q" type="search" placeholder="Name or model ID"></label>
{filters}
<label>Context <select id="ctx"><option value="">Any</option>{contexts}</select></label>
<button type="button" class="text reset" id="clear" hidden>Clear</button>
</div>
<div class="bar">
<p id="count" role="status">{len(entries)} models</p>
<div class="legend" aria-hidden="true">
<span><i class="ok"></i>Answered</span><span><i class="limited"></i>Rate limited</span><span><i class="fail"></i>Failed</span>
</div>
</div>
<div class="wrap">
<table role="table">
<caption class="sr">Free models ranked by how often they answered</caption>
<thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col" class="rank">#</th><th role="columnheader" scope="col" class="model">Model</th>{heads}<th role="columnheader" scope="col" class="runs">Recent runs</th></tr></thead>
<tbody role="rowgroup">
{rows}
</tbody>
</table>
</div>
<p id="empty" hidden>No model matches. Remove a filter, or <button type="button" class="text reset">show all models</button>.</p>
<p id="status" class="sr" role="status"></p>
<h2 id="method">Method</h2>
<dl>
<dt>Answered</dt><dd>Share of all runs that returned a reply, rate limits included. Sets the ranking. 17/17 means 17 replies in 17 runs, not a promise of 100%.</dd>
<dt>Without 429s</dt><dd>The same, leaving out rate limited runs. High here but low in Answered means the model works when you get through.</dd>
<dt>Rate limited</dt><dd>Runs that still got HTTP 429 after retries. Limits on the benchmark account are excluded.</dd>
<dt>Check passed</dt><dd>Replies to the counting prompt that were complete and exact. It does not measure quality.</dd>
<dt>Speed</dt><dd>Medians for the current prompt, last attempt only. n is the number of timed replies; with a small n, expect the number to move.</dd>
<dt>Ranking</dt><dd>Needs at least {snapshot["min_sample"]} runs; until then a model is marked new.</dd>
<dt>Filters</dt><dd>Tools, JSON schema, image input, open weights and context are what OpenRouter declares. They are not tested here.</dd>
<dt>Free limits</dt><dd>OpenRouter allows 20 free requests a minute and 50 a day, or 1,000 a day once you have bought 10 credits. The limit is shared by all free models. This benchmark uses an account with purchased credits. <a href="https://openrouter.ai/docs/api/reference/limits">OpenRouter's limits</a>, checked 1 Jan 2027.</dd>
</dl>
<footer>
<p>Measures availability and speed, not model quality. Not affiliated with OpenRouter.</p>
</footer>
</main>
<script>{JS}</script>
</body>
</html>
"""
