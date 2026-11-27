"""Terminal + static HTML report of what Claude said to apply to."""
import html
import json
from datetime import datetime

from rich.console import Console
from rich.table import Table

from . import config


def report_path():
    return config.data_dir() / "report.html"


def shortlist(con, verdicts=("apply", "maybe"), include_handled=False, days: int | None = None):
    q = f"SELECT * FROM jobs WHERE verdict IN ({','.join('?' * len(verdicts))})"
    args = list(verdicts)
    if not include_handled:
        q += " AND status = 'new'"
    if days:
        q += " AND judged_at >= datetime('now', ?)"
        args.append(f"-{days} days")
    q += " ORDER BY CASE verdict WHEN 'apply' THEN 0 ELSE 1 END, fit_score DESC, judged_at DESC"
    return [dict(r) for r in con.execute(q, args)]


def print_table(rows, console: Console | None = None, title="Shortlist"):
    console = console or Console()
    t = Table(title=title, show_lines=False)
    t.add_column("id", style="dim", no_wrap=True)
    t.add_column("v", no_wrap=True)
    t.add_column("fit", justify="right", no_wrap=True)
    t.add_column("company", no_wrap=True, max_width=22, overflow="ellipsis")
    t.add_column("title", no_wrap=True, max_width=48, overflow="ellipsis")
    t.add_column("location", no_wrap=True, max_width=28, overflow="ellipsis")
    t.add_column("posted", no_wrap=True)
    for r in rows:
        v = r["verdict"]
        style = "bold green" if v == "apply" else "yellow" if v == "maybe" else "dim"
        t.add_row(r["id"], f"[{style}]{v}[/]", str(r["fit_score"] or ""), r["company"], r["title"],
                  r["location"] or "", (r["posted_at"] or "")[:10])
    console.print(t)


def _card(r: dict) -> str:
    mp = json.loads(r.get("match_points") or "[]")
    rf = json.loads(r.get("red_flags") or "[]")
    li = lambda xs: "".join(f"<li>{html.escape(x)}</li>" for x in xs)  # noqa: E731
    return f"""
<article class="card {r['verdict']}">
  <header>
    <span class="badge {r['verdict']}">{r['verdict']}</span>
    <span class="fit">{r['fit_score']}</span>
    <a class="title" href="{html.escape(r['url'])}" target="_blank" rel="noopener">{html.escape(r['title'])}</a>
    <span class="company">{html.escape(r['company'])}</span>
  </header>
  <div class="meta">{html.escape(r['location'] or 'location n/a')} · posted {html.escape(r['posted_at'] or '?')} · {html.escape(r['source'])}{(' · ' + html.escape(r['salary'])) if r.get('salary') else ''} · id {r['id']}</div>
  <p class="why">{html.escape(r['reasoning'] or '')}</p>
  <div class="cols">
    <div><b>Matches</b><ul>{li(mp)}</ul></div>
    <div><b>Red flags</b><ul>{li(rf)}</ul></div>
  </div>
  {('<p class="tip"><b>Tailor:</b> ' + html.escape(r['tailoring_tip']) + '</p>') if r.get('tailoring_tip') else ''}
</article>"""


def write_html(rows, stats: dict | None = None, path=None) -> str:
    path = path or report_path()
    label = "jobradar" if config.search() == config.DEFAULT_SEARCH else f"jobradar · {config.search()}"
    applies = [r for r in rows if r["verdict"] == "apply"]
    maybes = [r for r in rows if r["verdict"] == "maybe"]
    gen = datetime.now().strftime("%Y-%m-%d %H:%M")
    stat_line = ""
    if stats:
        stat_line = " · ".join(f"{k}: {v}" for k, v in stats.items() if not isinstance(v, (list, dict)))
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(label)} report</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{{--bg:#0f1115;--fg:#e6e6e6;--mut:#9aa0a6;--card:#171a21;--line:#262a33;--ap:#3fb950;--mb:#d29922;--sk:#8b949e}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,Segoe UI,Roboto,sans-serif}}
main{{max-width:960px;margin:0 auto;padding:24px 16px}}
h1{{font-size:22px;margin:0 0 4px}} .sub{{color:var(--mut);margin-bottom:20px}}
h2{{font-size:17px;margin:28px 0 10px;color:var(--mut);text-transform:uppercase;letter-spacing:.06em}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:0 0 12px}}
.card.apply{{border-left:4px solid var(--ap)}} .card.maybe{{border-left:4px solid var(--mb)}}
header{{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}}
.badge{{font-size:11px;font-weight:700;text-transform:uppercase;padding:2px 7px;border-radius:999px;color:#000}}
.badge.apply{{background:var(--ap)}} .badge.maybe{{background:var(--mb)}}
.fit{{font-weight:700;color:var(--mut)}} .title{{font-weight:600;color:#8ab4f8;text-decoration:none;font-size:16px}}
.title:hover{{text-decoration:underline}} .company{{color:var(--mut)}}
.meta{{color:var(--mut);font-size:13px;margin:4px 0 8px}} .why{{margin:0 0 8px}}
.cols{{display:grid;grid-template-columns:1fr 1fr;gap:12px;font-size:14px}} .cols ul{{margin:4px 0 0;padding-left:18px}}
.tip{{margin:8px 0 0;font-size:14px;color:#c9d1d9}} @media(max-width:640px){{.cols{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>{html.escape(label)}</h1>
<div class="sub">generated {gen} · {len(applies)} apply · {len(maybes)} maybe{(' · ' + stat_line) if stat_line else ''}</div>
<h2>Apply</h2>{''.join(_card(r) for r in applies) or '<p class="sub">nothing new</p>'}
<h2>Maybe</h2>{''.join(_card(r) for r in maybes) or '<p class="sub">nothing new</p>'}
</main></body></html>"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(doc, encoding="utf-8")
    return str(path)
