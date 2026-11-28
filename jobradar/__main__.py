import argparse
import json
import logging
import os
import sys
import webbrowser

from rich.console import Console
from rich.logging import RichHandler

from . import config, db, pipeline, report
from .config import companies_path, load_companies, load_config, save_companies
from .profile import build_profile

# Piped output (Task Scheduler log, `| tail`) gets an 80-col default that mangles the table; widen it.
console = Console(width=None if sys.stdout.isatty() else 150)


def cmd_fetch(a, cfg):
    with db.connect() as con:
        s = pipeline.fetch_all(cfg, con, set(a.source) if a.source else None)
    console.print(f"[bold]fetched[/] {s['fetched']} postings from {s['boards']} boards, {s['new']} new"
                  + (f", failed: {s['failed']}" if s["failed"] else ""))
    return s


def cmd_prefilter(a, cfg):
    with db.connect() as con:
        s = pipeline.prefilter_new(cfg, con, all_rows=a.all)
    console.print(f"[bold]prefiltered[/] {s['scored']} postings, {s['passed']} passed")
    return s


def cmd_judge(a, cfg):
    profile = build_profile(cfg)
    with db.connect() as con:
        s = pipeline.judge_pending(cfg, con, profile, limit=a.limit, ids=a.ids or None)
    console.print(f"[bold]judged[/] {s['judged']}/{s.get('requested', s['judged'])}: "
                  f"[green]{s['apply']} apply[/], [yellow]{s['maybe']} maybe[/], {s['skip']} skip")
    if s.get("postings_failed"):
        console.print(f"[bold red]INCOMPLETE[/] {s['postings_failed']} postings unjudged across "
                      f"{s.get('batches_failed', 0)} failed batches"
                      + (" (aborted early)" if s.get("aborted") else "")
                      + f"; last error: {s.get('last_error') or 'unknown'}")
        console.print("they still have verdict=NULL - rerun `judge` to pick them up")
    return s


def cmd_report(a, cfg):
    with db.connect() as con:
        rows = report.shortlist(con, verdicts=("apply",) if a.apply_only else ("apply", "maybe"),
                                include_handled=a.all, days=a.days)
        path = report.write_html(rows)
    report.print_table(rows, console)
    console.print(f"html: {path}")
    if a.open:
        webbrowser.open(path)


def cmd_run(a, cfg):
    started = db.now()
    f = cmd_fetch(a, cfg)
    p = cmd_prefilter(argparse.Namespace(all=False), cfg)
    j = cmd_judge(argparse.Namespace(limit=a.limit, ids=None), cfg)
    with db.connect() as con:
        rows = report.shortlist(con, days=1)
        path = report.write_html(rows, {"fetched": f["fetched"], "new": f["new"], "judged": j["judged"]})
        con.execute("INSERT INTO runs(started_at, finished_at, fetched, new, prefiltered, judged, apply, log) VALUES (?,?,?,?,?,?,?,?)",
                    (started, db.now(), f["fetched"], f["new"], p["passed"], j["judged"], j["apply"], json.dumps(f["failed"])))
    if rows:
        report.print_table(rows, console, title="New verdicts this run")
    console.print(f"report: {path}")
    if a.open:
        webbrowser.open(path)
    return j


def cmd_status(a, cfg):
    with db.connect() as con:
        tot = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        pf = con.execute("SELECT COUNT(*) FROM jobs WHERE prefilter_pass=1").fetchone()[0]
        pend = con.execute("SELECT COUNT(*) FROM jobs WHERE prefilter_pass=1 AND verdict IS NULL").fetchone()[0]
        v = dict(con.execute("SELECT verdict, COUNT(*) FROM jobs WHERE verdict IS NOT NULL GROUP BY verdict").fetchall())
        st = dict(con.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())
        src = con.execute("SELECT source, COUNT(*) FROM jobs GROUP BY source ORDER BY 2 DESC").fetchall()
        last = con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    console.print(f"[bold]search:[/] {config.search()}  ({config.config_path()}, {db.db_path()})")
    console.print(f"postings: {tot} total, {pf} passed prefilter, {pend} awaiting judge")
    console.print(f"verdicts: {v}   status: {st}")
    console.print("sources: " + ", ".join(f"{s}={n}" for s, n in src))
    if last:
        console.print(f"last run: {last['started_at']} -> fetched {last['fetched']}, new {last['new']}, judged {last['judged']}, apply {last['apply']}")


def cmd_show(a, cfg):
    with db.connect() as con:
        r = con.execute("SELECT * FROM jobs WHERE id=?", (a.id,)).fetchone()
    if not r:
        console.print("no such id"); return
    r = dict(r)
    for k in ("id", "company", "title", "location", "posted_at", "salary", "url", "source", "status",
              "prefilter_score", "prefilter_reason", "verdict", "fit_score", "reasoning", "match_points",
              "red_flags", "tailoring_tip", "judge_model"):
        console.print(f"[bold]{k:16}[/] {r.get(k)}")
    if a.full:
        console.print("\n" + (r["description"] or ""))


def cmd_mark(a, cfg):
    with db.connect() as con:
        for jid in a.ids:
            con.execute("UPDATE jobs SET status=?, status_at=? WHERE id=?", (a.status, db.now(), jid))
    console.print(f"marked {len(a.ids)} as {a.status}")


def cmd_open(a, cfg):
    with db.connect() as con:
        for jid in a.ids:
            r = con.execute("SELECT url FROM jobs WHERE id=?", (jid,)).fetchone()
            if r:
                webbrowser.open(r["url"])


def cmd_companies(a, cfg):
    comp = load_companies()
    if a.action == "list":
        console.print(f"[dim]{companies_path()}[/]")
        for src, d in comp.items():
            console.print(f"[bold]{src}[/] ({len(d)}): " + ", ".join(sorted(d)))
        return
    if a.action in ("add", "probe"):
        src, slug = a.source, a.slug
        from .sources import ashby, greenhouse, lever, workday
        if src == "greenhouse":
            jobs = greenhouse.fetch(slug)
        elif src == "lever":
            jobs = lever.fetch(slug)
        elif src == "ashby":
            jobs = ashby.fetch(slug)
        elif src == "workday":
            if not (a.wd and a.site):
                console.print("workday needs --wd wdN --site SiteName"); return
            jobs = workday.fetch(slug, a.wd, a.site, a.name or slug, ["software engineer"], 1)
        else:
            console.print("source must be greenhouse|lever|ashby|workday"); return
        console.print(f"{src}:{slug} -> {len(jobs)} postings" + (f", e.g. {jobs[0].title!r} ({jobs[0].location})" if jobs else ""))
        if a.action == "add" and jobs:
            entry = {"name": a.name or slug}
            if src == "workday":
                entry.update({"wd": a.wd, "site": a.site})
            comp.setdefault(src, {})[slug] = entry
            save_companies(comp)
            console.print(f"added to {companies_path()}")
        return
    if a.action == "remove":
        if comp.get(a.source, {}).pop(a.slug, None) is not None:
            save_companies(comp); console.print("removed")
        else:
            console.print("not found")


def cmd_web(a, cfg):
    from .web import serve
    port = a.port or cfg["web"]["port"]
    url = f"http://127.0.0.1:{port}/?search={config.search()}"
    console.print(f"dashboard: {url}  (Ctrl+C to stop)  tabs: {', '.join(config.list_searches())}")
    if a.open:
        webbrowser.open(url)
    serve(port)


def cmd_searches(a, cfg):
    for name in config.list_searches():
        mark = "*" if name == config.search() else " "
        path = db.db_path(name)
        n = "no data yet"
        if path.exists():
            with db.connect(name) as con:
                tot = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
                ap = con.execute("SELECT COUNT(*) FROM jobs WHERE verdict='apply' AND status='new'").fetchone()[0]
                n = f"{tot} postings, {ap} apply"
        console.print(f"{mark} [bold]{name:12}[/] {config.config_path(name).name:22} {n}")


def cmd_apply(a, cfg):
    from .autoapply import runner
    try:
        s = runner.run(ids=a.ids, urls=a.url, limit=a.limit, dry_run=a.dry_run,
                       headless=True if a.headless else None, retry=a.retry, console=console, pause=a.pause)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[bold red]{e}[/]")
        return {"postings_failed": 1}
    if not s.get("total"):
        console.print("nothing to apply to (verdict=apply, status=new, Greenhouse/Lever/Ashby, not tried before)")
        return s
    console.print(f"[bold]apply[/] {s['total']} postings: " + ", ".join(f"{k}={v}" for k, v in s.items() if k != "total"))
    console.print(f"log: {runner.out_dir() / 'log.jsonl'}   held: {runner.out_dir() / 'held.md'}")
    return s


LOGIN_PAGES = {
    "google": "https://www.google.com/about/careers/applications/signin",
    "amazon": "https://account.amazon.jobs/en-US/login",
    "microsoft": "https://jobs.careers.microsoft.com/global/en/profile",
    "meta": "https://www.metacareers.com/login/",
}


def cmd_login(a, cfg):
    from playwright.sync_api import sync_playwright
    from .autoapply import runner
    sites = a.sites or list(LOGIN_PAGES)
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(runner.out_dir() / "browser-wd"), headless=False,
            channel="chrome" if runner.CHROME.exists() else None, viewport={"width": 1280, "height": 1000},
            args=["--disable-blink-features=AutomationControlled"], ignore_default_args=["--enable-automation"])
        for i, site in enumerate(sites):
            page = ctx.pages[0] if i == 0 and ctx.pages else ctx.new_page()
            page.goto(LOGIN_PAGES[site])
        console.print(f"sign in on each tab ({', '.join(sites)}), then close the browser window")
        while ctx.pages:
            try:
                ctx.pages[0].wait_for_event("close", timeout=0)
            except Exception:
                break
        ctx.close()
    console.print("saved; apply will reuse these sessions")


def cmd_vault(a, cfg):
    from . import vault
    done = vault.lock() if a.action == "lock" else vault.unlock()
    console.print(f"{a.action}ed: {', '.join(done) or 'nothing'}")


def cmd_schedule(a, cfg):
    from . import schedule
    if a.action == "install":
        console.print(schedule.install(a.time))
    elif a.action == "remove":
        console.print(schedule.remove())
    else:
        console.print(schedule.status())


def main(argv=None):
    p = argparse.ArgumentParser(prog="jobradar", description="Local job search engine: ATS APIs -> prefilter -> Claude verdicts.")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--search", default=os.environ.get("JOBRADAR_SEARCH"),
                   help="named search to operate on (config.NAME.yaml, data/NAME/); default is config.yaml")
    sp = p.add_subparsers(dest="cmd", required=True)

    s = sp.add_parser("run", help="fetch + prefilter + judge + report (the nightly job)")
    s.add_argument("--source", nargs="*", help="restrict fetch to these sources")
    s.add_argument("--limit", type=int, help="max postings to judge this run")
    s.add_argument("--open", action="store_true", help="open the HTML report when done")
    s.set_defaults(fn=cmd_run)

    s = sp.add_parser("fetch", help="pull postings from all boards into the DB")
    s.add_argument("--source", nargs="*", help="greenhouse lever ashby workday neogov successfactors usajobs newgrad hn remotive remoteok")
    s.set_defaults(fn=cmd_fetch)

    s = sp.add_parser("prefilter", help="score unscored postings with the cheap rules")
    s.add_argument("--all", action="store_true", help="re-score everything (after editing rules)")
    s.set_defaults(fn=cmd_prefilter)

    s = sp.add_parser("judge", help="have Claude read prefiltered postings")
    s.add_argument("--limit", type=int)
    s.add_argument("--ids", nargs="*", help="(re)judge specific job ids")
    s.set_defaults(fn=cmd_judge)

    s = sp.add_parser("report", help="print the shortlist and write data/report.html")
    s.add_argument("--apply-only", action="store_true")
    s.add_argument("--all", action="store_true", help="include applied/dismissed")
    s.add_argument("--days", type=int, help="only verdicts from the last N days")
    s.add_argument("--open", action="store_true")
    s.set_defaults(fn=cmd_report)

    s = sp.add_parser("status", help="DB counts and last run"); s.set_defaults(fn=cmd_status)
    s = sp.add_parser("searches", help="list the configured searches"); s.set_defaults(fn=cmd_searches)
    s = sp.add_parser("show", help="print one posting with its verdict")
    s.add_argument("id"); s.add_argument("--full", action="store_true", help="include the full description")
    s.set_defaults(fn=cmd_show)
    s = sp.add_parser("mark", help="set status on postings")
    s.add_argument("status", choices=["applied", "dismissed", "saved", "new"]); s.add_argument("ids", nargs="+")
    s.set_defaults(fn=cmd_mark)
    s = sp.add_parser("open", help="open posting URLs in the browser"); s.add_argument("ids", nargs="+"); s.set_defaults(fn=cmd_open)

    s = sp.add_parser("companies", help="list/add/probe/remove company boards")
    s.add_argument("action", choices=["list", "add", "probe", "remove"])
    s.add_argument("source", nargs="?"); s.add_argument("slug", nargs="?")
    s.add_argument("--name"); s.add_argument("--wd"); s.add_argument("--site")
    s.set_defaults(fn=cmd_companies)

    s = sp.add_parser("web", help="local dashboard"); s.add_argument("--port", type=int); s.add_argument("--open", action="store_true")
    s.set_defaults(fn=cmd_web)

    s = sp.add_parser("apply", help="auto-apply to apply verdicts on Greenhouse/Lever/Ashby; holds forms with short-answer questions")
    s.add_argument("--ids", nargs="*", help="apply to these job ids instead of the queue")
    s.add_argument("--url", nargs="*", help="apply to these posting URLs directly (no DB row)")
    s.add_argument("--limit", type=int, help="max postings this run (default run.max_per_run)")
    s.add_argument("--dry-run", action="store_true", help="fill the forms but never click submit")
    s.add_argument("--pause", action="store_true", help="fill each form, never submit, and keep the window open until you close it")
    s.add_argument("--headless", action="store_true", help="no visible browser window")
    s.add_argument("--retry", action="store_true", help="include postings already submitted or held")
    s.set_defaults(fn=cmd_apply)

    s = sp.add_parser("login", help="open the apply browser to sign in once to Google/Amazon/Microsoft/Meta careers")
    s.add_argument("sites", nargs="*", choices=["google", "amazon", "microsoft", "meta"])
    s.set_defaults(fn=cmd_login)

    s = sp.add_parser("vault", help="lock = encrypt applicant.yaml, .env and Workday accounts into vault/; unlock = decrypt them here")
    s.add_argument("action", choices=["lock", "unlock"])
    s.set_defaults(fn=cmd_vault)

    s = sp.add_parser("schedule", help="nightly Task Scheduler entry")
    s.add_argument("action", choices=["install", "remove", "status"]); s.add_argument("--time", default="02:00")
    s.set_defaults(fn=cmd_schedule)

    a = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252; verdicts contain unicode
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(message)s",
                        handlers=[RichHandler(console=console, show_path=False, show_time=True, markup=False)])
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    config.set_search(a.search)
    try:
        cfg = load_config()
    except FileNotFoundError as e:
        console.print(f"[bold red]{e}[/]  (known searches: {', '.join(config.list_searches())})")
        return 2
    s = a.fn(a, cfg)
    # A run that silently drops postings must not look like a clean run: the
    # nightly scheduled task and any wrapper script key off the exit code.
    if isinstance(s, dict) and s.get("postings_failed"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
