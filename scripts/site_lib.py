"""Static-site helpers for the FieldBrief demo page. Standard library only.

Every number on the page comes from the repo's committed output (docs/*.json,
evals/baseline_*.json) or from deterministic synthetic series derived from the
golden-set labels. Nothing invents client metrics.
"""
from __future__ import annotations

import html
import shutil
from pathlib import Path

PORTFOLIO = "https://www.draketalley.ai"
AUTHOR = "Drake Talley"
OG_BASE = "https://drake-talley-fieldbrief.vercel.app"
esc = html.escape

CSS = """
:root{
  --bg:#05070c;--bg-2:#070b14;--panel:#0a0f1a;--panel-2:#0d1422;
  --border:#1a2236;--border-2:#24304a;--fg:#e9eef8;--muted:#98a3ba;--soft:#c9d2e4;
  --accent:#6d9bff;--accent-d:#1548cf;--bad:#e0707a;--ok:#6cc59a;--warn:#d9a24b;
  --font: "IBM Plex Sans", "Segoe UI", sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, Menlo, Consolas, monospace;
}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%;scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 var(--font);
  background-image:
    radial-gradient(1200px 600px at 80% -10%, rgba(109,155,255,.07), transparent 55%),
    linear-gradient(180deg, #060910 0%, var(--bg) 28%, var(--bg) 100%);
  background-attachment:fixed}
a{color:var(--accent)}a:hover{color:#fff}
code,pre,.mono{font-family:var(--mono)}
.wrap{max-width:1120px;margin:0 auto;padding:0 20px}
.skip{position:absolute;left:-999px;top:auto;width:1px;height:1px;overflow:hidden}
.skip:focus{left:16px;top:12px;width:auto;height:auto;padding:8px 12px;background:var(--accent-d);color:#fff;z-index:20;border-radius:6px}

nav{border-bottom:1px solid var(--border);backdrop-filter:saturate(1.2) blur(8px);background:rgba(5,7,12,.82);position:sticky;top:0;z-index:10}
nav .wrap{display:flex;gap:16px;align-items:center;justify-content:space-between;min-height:56px;font-size:14px}
nav .l{display:flex;gap:16px;flex-wrap:wrap;align-items:center}
nav a{color:var(--muted);text-decoration:none}nav a:hover{color:var(--fg)}
nav .brand{color:var(--fg);font-weight:600;letter-spacing:-.01em}

.hero{padding:24px 0 6px}
.brand-lockup{margin-bottom:10px;display:flex;flex-wrap:wrap;gap:10px 14px;align-items:baseline}
.story{margin:8px 0 20px;padding:0}
.story__head{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:baseline;margin:0 0 10px}
.story__title{font:12px/1.4 var(--mono);color:var(--accent);letter-spacing:.04em;text-transform:uppercase;margin:0}
.story__note{font-size:12px;color:var(--muted);margin:0}
.story__grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:0}
.story__cell{border:1px solid var(--border);border-radius:10px;padding:12px 14px;background:var(--panel);min-width:0}
.story__cell h3{margin:0 0 6px;font:11px/1.3 var(--mono);color:var(--accent);letter-spacing:.03em;text-transform:uppercase;font-weight:600}
.story__cell p{margin:0;font-size:13.5px;line-height:1.45;color:var(--soft)}
.story__roles{margin:10px 0 0;font-size:13px;color:var(--muted)}
.story__roles strong{color:var(--fg);font-weight:600}
.kicker{font:12px/1.4 var(--mono);color:var(--accent);letter-spacing:.04em;text-transform:uppercase}
.brand-mark{font-size:clamp(22px,3.2vw,28px);line-height:1.1;margin:0;letter-spacing:-.02em;font-weight:650;color:var(--fg)}
.title-tech{font-size:clamp(22px,3.6vw,34px);line-height:1.22;margin:0 0 12px;letter-spacing:-.02em;font-weight:650;color:var(--fg);max-width:980px}
.lede{font-size:15.5px;color:var(--muted);max-width:760px;margin:0 0 16px}
.btns{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:10px 16px;border:1px solid var(--border);
  border-radius:8px;text-decoration:none;color:var(--fg);font-size:14px;background:var(--panel);cursor:pointer;font-family:var(--font)}
.btn:hover{border-color:var(--accent);color:#fff}.btn:disabled{opacity:.45;cursor:not-allowed}
.btn.p{background:var(--accent-d);border-color:var(--accent-d);color:#fff}.btn.p:hover{filter:brightness(1.08)}
.btn.is-active{border-color:var(--accent);color:#fff;background:#0f1730}

.sim-label{display:inline-flex;align-items:center;gap:8px;font:12px var(--mono);color:var(--warn);border:1px solid #3a321f;
  background:#14100a;padding:4px 10px;border-radius:999px;margin:0 0 14px}
.sim-label i{width:6px;height:6px;border-radius:50%;background:var(--warn);display:inline-block}

.console{border:1px solid var(--border);border-radius:14px;background:linear-gradient(180deg,var(--panel) 0%, var(--bg-2) 100%);
  overflow:hidden;margin:8px 0 28px;box-shadow:0 0 0 1px rgba(109,155,255,.04)}
.console__bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;
  padding:12px 14px;border-bottom:1px solid var(--border);background:rgba(0,0,0,.22)}
.console__bar-left{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.console__status{font:12.5px/1.4 var(--mono);color:var(--muted);min-height:1.4em}
.console__status[data-tone="ok"]{color:var(--ok)}
.console__status[data-tone="bad"]{color:var(--bad)}
.console__status[data-tone="accent"]{color:var(--accent)}
.console__body{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.15fr);gap:0}
.console__col{padding:14px;border-right:1px solid var(--border);min-width:0}
.console__col:last-child{border-right:0}
.console__col h3{margin:0 0 10px;font-size:13px;font-weight:600;color:var(--muted);letter-spacing:.04em;text-transform:uppercase}

.sample-picker{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:14px}
.sample-chip{text-align:left;padding:10px 12px;border:1px solid var(--border);border-radius:10px;background:var(--panel-2);
  color:var(--fg);cursor:pointer;font-family:var(--font)}
.sample-chip:hover{border-color:var(--border-2)}.sample-chip.is-active{border-color:var(--accent);background:#0f1730}
.sample-chip__asset{display:block;font-weight:650;font-size:14px}
.sample-chip__dx{display:block;font-size:12px;color:var(--accent);margin-top:2px;text-transform:capitalize}
.sample-chip__meta{display:block;font:11px var(--mono);color:var(--muted);margin-top:4px}

.pipe{display:flex;flex-direction:column;gap:6px}
.pipe-step{display:grid;grid-template-columns:28px 1fr;gap:10px;padding:8px 10px;border:1px solid transparent;border-radius:8px}
.pipe-step.is-active{border-color:var(--border-2);background:#0f1730}
.pipe-step.is-done .pipe-step__idx{background:var(--ok);color:#04140c;border-color:var(--ok)}
.pipe-step.is-active .pipe-step__idx{background:var(--accent);color:#061018;border-color:var(--accent)}
.pipe-step__idx{width:28px;height:28px;border-radius:50%;border:1px solid var(--border);display:flex;align-items:center;
  justify-content:center;font:12px var(--mono);color:var(--muted)}
.pipe-step__label{font-size:14px;font-weight:600}
.pipe-step__detail{font-size:12px;color:var(--muted);margin-top:2px}

.chart-wrap{border:1px solid var(--border);border-radius:10px;background:#070b12;padding:8px;margin-bottom:10px;overflow:hidden}
.chart-wrap svg{display:block;width:100%;height:auto}
.chart-cap{font-size:12px;color:var(--muted);margin:0 0 12px}

.metrics{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-bottom:12px}
.metric{border:1px solid var(--border);border-radius:10px;padding:10px 12px;background:var(--panel-2)}
.metric__name{font:11px var(--mono);color:var(--accent);letter-spacing:.02em;margin-bottom:4px}
.metric__v{font-size:22px;font-weight:650;letter-spacing:-.02em;line-height:1.1}
.metric__k{font-size:12px;color:var(--muted);margin-top:4px}
.metric__plain{font-size:12px;color:var(--muted);margin-top:6px;line-height:1.4}
.metric__s{font:10px var(--mono);color:var(--warn);margin-top:6px}
.compare-plain,.gate__plain{font-size:12px;color:var(--muted);margin:8px 0 0;line-height:1.4}
.arch-flow{font-size:12.5px;line-height:1.55;white-space:pre-wrap;word-break:break-word}

.seg{display:inline-flex;border:1px solid var(--border);border-radius:8px;overflow:hidden}
.seg .btn{border:0;border-radius:0;border-right:1px solid var(--border);padding:8px 12px}
.seg .btn:last-child{border-right:0}

.draft{border:1px solid var(--border);border-radius:10px;padding:14px;background:var(--panel-2)}
.draft--empty{color:var(--muted);font-size:14px}
.draft__head{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px}
.draft__wo,.draft__pri{font:12px var(--mono);padding:2px 8px;border-radius:999px;border:1px solid var(--border-2);color:var(--soft)}
.draft__pri{color:var(--bad);border-color:#4a2a30}
.draft__title{margin:0 0 8px;font-size:17px;letter-spacing:-.01em}
.draft__summary{margin:0 0 10px;color:var(--soft);font-size:14px}
.draft__actions{margin:0 0 10px;padding-left:18px;font-size:14px}
.draft__actions li{margin:4px 0}
.draft__cites{font-size:13px;color:var(--muted);margin-bottom:10px}
.draft__cites code{font-size:12px;background:#0a0f1a;padding:2px 6px;border-radius:4px;border:1px solid var(--border);color:var(--accent)}
.draft__escalate{border:1px solid #4a3a1a;background:#161208;color:var(--warn);padding:8px 10px;border-radius:8px;font-size:13px;margin-bottom:12px}
.draft__claims{display:flex;flex-direction:column;gap:8px;margin-bottom:12px}
.claim{display:grid;grid-template-columns:18px 1fr;gap:10px;align-items:start;font-size:13px;color:var(--soft);cursor:pointer}
.claim input{margin-top:3px}
.draft__btns{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.decision-badge{font:12px var(--mono);padding:4px 8px;border-radius:6px}
.decision-badge--approve{color:var(--ok);border:1px solid #2a4a3a}
.decision-badge--reject{color:var(--warn);border:1px solid #4a3a1a}

.gate{padding:12px 14px;border-radius:10px;border:1px solid var(--border);background:var(--panel-2);margin-top:12px}
.gate--idle{color:var(--muted);font-size:13px}
.gate--pass{border-color:#2a4a3a;background:#0b1612}
.gate--fail{border-color:#4a2a30;background:#160b0e}
.gate__title{font:13px var(--mono);font-weight:600;margin-bottom:4px}
.gate--pass .gate__title{color:var(--ok)}.gate--fail .gate__title{color:var(--bad)}
.gate__meta{font-size:13px;color:var(--muted)}

.compare{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:8px}
.compare-card{border:1px solid var(--border);border-radius:10px;padding:12px;background:var(--panel-2)}
.compare-card h4{margin:0 0 8px;font-size:13px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.bar-row{display:grid;grid-template-columns:minmax(90px,140px) 1fr 52px;gap:8px;align-items:center;width:100%;
  background:transparent;border:1px solid transparent;border-radius:6px;padding:6px;color:var(--fg);cursor:pointer;font-family:var(--font)}
.bar-row:hover,.bar-row.is-active{border-color:var(--border-2);background:#0f1730}
.bar-row__label{font:12px var(--mono);text-align:left;color:var(--soft)}
.bar-row__track{height:10px;background:#0f1730;border-radius:4px;overflow:hidden}
.bar-row__fill{display:block;height:100%;background:var(--accent);border-radius:4px}
.bar-row.is-active .bar-row__fill{background:var(--ok)}
.bar-row__val{font:12px var(--mono);text-align:right;color:var(--muted)}

.pill{display:inline-block;font:11px var(--mono);padding:2px 8px;border:1px solid #2a3552;border-radius:999px;color:var(--warn);vertical-align:middle;white-space:nowrap}
section{padding:40px 0;border-top:1px solid var(--border)}
h2{font-size:clamp(22px,3vw,28px);margin:0 0 8px;letter-spacing:-.02em;font-weight:650}
.sub{color:var(--muted);margin:0 0 16px;max-width:720px}
p{margin:10px 0}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));margin:16px 0}
.stat{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:14px}
.stat .n{font:11px var(--mono);color:var(--accent);margin-bottom:4px}
.stat .v{font-size:28px;font-weight:650;letter-spacing:-.02em;line-height:1.1}
.stat .k{color:var(--muted);font-size:13px;margin-top:6px;line-height:1.35}
.stat .s{font:11px var(--mono);color:var(--warn);margin-top:8px}
.card{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:16px;margin:14px 0}
.tbl{overflow-x:auto;margin:14px 0;border:1px solid var(--border);border-radius:10px;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;font-size:14px;min-width:480px}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid var(--border);vertical-align:top}
th{background:var(--panel);color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.04em}
tr:last-child td{border-bottom:0}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
pre{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:14px 16px;overflow-x:auto;font-size:13px;line-height:1.55;margin:14px 0}
code{font-size:.92em;background:#0d1424;padding:1px 5px;border-radius:4px}pre code{background:none;padding:0}
.map-list{display:grid;gap:10px;margin:14px 0}
.map-item{border-left:2px solid var(--accent);padding:4px 0 4px 12px}
.map-item strong{display:block;font-size:14px;margin-bottom:2px}
.map-item span{color:var(--muted);font-size:14px}
footer{border-top:1px solid var(--border);padding:28px 0 48px;color:var(--muted);font-size:14px}
ul.tight{padding-left:18px;margin:8px 0}ul.tight li{margin:6px 0}

@media(max-width:860px){
  .console__body{grid-template-columns:1fr}
  .console__col{border-right:0;border-bottom:1px solid var(--border)}
  .console__col:last-child{border-bottom:0}
  .compare{grid-template-columns:1fr}
  .sample-picker{grid-template-columns:1fr}
  .story__grid{grid-template-columns:1fr 1fr}
}
@media(max-width:520px){
  .story__grid{grid-template-columns:1fr}
}
@media(max-width:700px){
  .grid{grid-template-columns:repeat(2,1fr);gap:8px}
  .metrics{grid-template-columns:1fr 1fr}
  .stat .v,.metric__v{font-size:20px}
  .brand-mark{font-size:20px}
  .title-tech{font-size:20px}
  .hero{padding:18px 0 4px}
  nav .wrap{min-height:48px;padding-top:8px;padding-bottom:8px;align-items:flex-start}
  nav .brand-text{display:none}
  nav .l{gap:10px;font-size:12px;max-width:70%;justify-content:flex-end}
  nav .l a.nav-hide-sm{display:none}
  .console__bar{flex-direction:column;align-items:stretch}
  .console__bar-left{flex-direction:column;align-items:stretch}
  .console__bar-left .btn,.seg{width:100%}
  .seg .btn{flex:1;justify-content:center}
  .btns .btn{flex:1 1 auto}
  .bar-row{grid-template-columns:1fr 48px;gap:4px 8px}
  .bar-row__label{grid-column:1/-1}
  table{min-width:100%}
  body{overflow-x:hidden}
}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}html{scroll-behavior:auto}}
"""


def pill(text: str = "Synthetic data") -> str:
    return f'<span class="pill">{esc(text)}</span>'


def stat(value, name, plain: str = "", synthetic: bool = True) -> str:
    """value, metric name, one-line plain meaning."""
    s = '<div class="s">Synthetic data</div>' if synthetic else ""
    plain_html = f'<div class="k">{esc(plain)}</div>' if plain else ""
    return (
        f'<div class="stat"><div class="n">{esc(str(name))}</div>'
        f'<div class="v">{esc(str(value))}</div>{plain_html}{s}</div>'
    )


def stats(items, synthetic: bool = True) -> str:
    """items: (value, name) or (value, name, plain_meaning)."""
    parts = []
    for it in items:
        if len(it) == 2:
            parts.append(stat(it[0], it[1], "", synthetic))
        else:
            parts.append(stat(it[0], it[1], it[2], synthetic))
    return '<div class="grid">' + "".join(parts) + "</div>"


def table(headers, rows, numeric=()) -> str:
    th = "".join(f'<th class="{"n" if i in numeric else ""}">{h}</th>' for i, h in enumerate(headers))
    body = ""
    for r in rows:
        body += "<tr>" + "".join(
            f'<td class="{"n" if i in numeric else ""}">{c}</td>' for i, c in enumerate(r)
        ) + "</tr>"
    return f'<div class="tbl"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def code(text: str) -> str:
    return f"<pre><code>{esc(text)}</code></pre>"


def section(id_: str, heading: str, body: str, sub: str = "", synthetic: bool = False) -> str:
    p = " " + pill() if synthetic else ""
    s = f'<p class="sub">{sub}</p>' if sub else ""
    return f'<section id="{id_}"><h2>{heading}{p}</h2>{s}{body}</section>'


def page(*, title: str, desc: str, body: str, head_extra: str = "") -> str:
    gh = "https://github.com/cdtalley/FieldBrief"
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} | {AUTHOR}</title>
<meta name="description" content="{esc(desc)}">
<meta name="theme-color" content="#05070c">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:type" content="website">
<meta property="og:url" content="{OG_BASE}/">
<meta property="og:image" content="{OG_BASE}/og.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{esc(title)}">
<meta name="twitter:description" content="{esc(desc)}">
<meta name="twitter:image" content="{OG_BASE}/og.png">
<link rel="canonical" href="{OG_BASE}/">
<link rel="icon" href="favicon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>{CSS}</style>
{head_extra}
</head>
<body>
<a class="skip" href="#console">Skip to interactive demo</a>
<nav><div class="wrap">
  <a class="brand" href="{PORTFOLIO}"><span class="brand-text">{AUTHOR}</span><span class="brand-text"> · </span>FieldBrief</a>
  <div class="l">
    <a href="#client-story">Client story</a>
    <a href="#console">Console</a>
    <a class="nav-hide-sm" href="#results">Metrics</a>
    <a class="nav-hide-sm" href="#arch">Architecture</a>
    <a href="#build">For your team</a>
    <a href="{gh}">GitHub</a>
    <a href="{PORTFOLIO}">draketalley.ai</a>
  </div>
</div></nav>
{body}
<footer><div class="wrap">
Built by {AUTHOR}. Every result on this page comes from running the code in
<a href="{gh}">FieldBrief</a> on <strong>synthetic data</strong>; no client data is involved.
This page is generated at deploy time by <code>scripts/build_site.py</code> from committed output in <code>docs/</code> and <code>evals/</code>.
&middot; <a href="{PORTFOLIO}">draketalley.ai</a>
</div></footer>
</body></html>"""


_GLYPHS = {
    "F": ["11111", "1....", "1....", "1111.", "1....", "1....", "1...."],
}


def _favicon_ico() -> bytes:
    """16x16 dark-theme favicon (ICO) matching the page palette. Stdlib only."""
    import struct

    w = h = 16
    bg, accent = (10, 15, 26), (109, 155, 255)
    glyph = _GLYPHS["F"]
    rows = []
    for y in range(h):
        pixels = []
        for x in range(w):
            gx, gy = (x - 3) // 2, (y - 1) // 2
            on = 3 <= x < 13 and 1 <= y < 15 and 0 <= gy < 7 and 0 <= gx < 5 and glyph[gy][gx] == "1"
            r, g, b = accent if on else bg
            pixels.append(bytes((b, g, r, 255)))
        rows.append(b"".join(pixels))
    header = struct.pack("<IIIHHIIIIII", 40, w, h * 2, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
    pixels_bgra = b"".join(reversed(rows))
    and_mask = b"\x00" * ((((w + 31) // 32) * 4) * h)
    dib = header + pixels_bgra + and_mask
    direction = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", w % 256, h % 256, 0, 0, 1, 32, len(dib), 22)
    return direction + entry + dib


def write_site(out: Path, html_text: str, copy: list[Path] | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    og = Path(__file__).resolve().parent.parent / "docs" / "og.png"
    if og.exists():
        shutil.copy(og, out / "og.png")
    (out / "index.html").write_text(html_text, encoding="utf-8")
    (out / "favicon.ico").write_bytes(_favicon_ico())
    (out / "img").mkdir(exist_ok=True)
    for src in copy or []:
        shutil.copy(src, out / "img" / Path(src).name)
