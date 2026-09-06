"""fetch -> prefilter -> judge orchestration."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import db
from .config import load_companies
from .prefilter import score as prefilter_score
from .sources import ashby, greenhouse, hn, lever, remote_boards, workday

log = logging.getLogger("jobradar")


def fetch_all(cfg: dict, con, only: set[str] | None = None) -> dict:
    """Pull every configured board. Returns stats. `only` restricts to source names."""
    companies = load_companies()
    scfg = cfg["sources"]
    known = db.known_urls(con)
    tasks = []

    def want(src):
        return not only or src in only

    if want("greenhouse"):
        tasks += [(f"greenhouse:{s}", lambda s=s, m=m: greenhouse.fetch(s, m.get("name"))) for s, m in (companies.get("greenhouse") or {}).items()]
    if want("lever"):
        tasks += [(f"lever:{s}", lambda s=s, m=m: lever.fetch(s, m.get("name"))) for s, m in (companies.get("lever") or {}).items()]
    if want("ashby"):
        tasks += [(f"ashby:{s}", lambda s=s, m=m: ashby.fetch(s, m.get("name"))) for s, m in (companies.get("ashby") or {}).items()]
    if want("workday"):
        tasks += [(f"workday:{t}", lambda t=t, m=m: workday.fetch(t, m["wd"], m["site"], m.get("name", t),
                                                                 scfg["workday_queries"], scfg["workday_max_pages"], known))
                  for t, m in (companies.get("workday") or {}).items()]
    if want("hn") and scfg.get("hn"):
        tasks.append(("hn", hn.fetch))
    if want("remotive") and scfg.get("remotive"):
        tasks.append(("remotive", remote_boards.fetch_remotive))
    if want("remoteok") and scfg.get("remoteok"):
        tasks.append(("remoteok", remote_boards.fetch_remoteok))

    stats = {"boards": len(tasks), "fetched": 0, "new": 0, "failed": []}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fn): name for name, fn in tasks}
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                jobs = [j for j in fut.result() if j.url and j.title]
            except Exception as e:  # noqa: BLE001
                log.warning("%s failed: %s", name, e)
                stats["failed"].append(name)
                continue
            new = db.upsert_jobs(con, jobs)
            con.commit()
            stats["fetched"] += len(jobs)
            stats["new"] += new
            log.info("%-28s %4d postings, %3d new", name, len(jobs), new)
    return stats


def prefilter_new(cfg: dict, con, all_rows: bool = False) -> dict:
    rules = cfg["prefilter"]
    where = "" if all_rows else "WHERE prefilter_pass IS NULL"
    rows = con.execute(f"SELECT * FROM jobs {where}").fetchall()
    passed = 0
    for r in rows:
        pts, ok, reason = prefilter_score(dict(r), rules)
        passed += ok
        con.execute("UPDATE jobs SET prefilter_score=?, prefilter_pass=?, prefilter_reason=? WHERE id=?",
                    (pts, int(ok), reason, r["id"]))
    con.commit()
    return {"scored": len(rows), "passed": passed}


def judge_pending(cfg: dict, con, profile: dict, limit: int | None = None, ids: list[str] | None = None) -> dict:
    from .judge import judge
    jcfg = cfg["judge"]
    if ids:
        q = f"SELECT * FROM jobs WHERE id IN ({','.join('?' * len(ids))})"
        rows = con.execute(q, ids).fetchall()
    else:
        limit = limit or jcfg["max_per_run"]
        rows = con.execute("SELECT * FROM jobs WHERE prefilter_pass=1 AND verdict IS NULL "
                           "ORDER BY prefilter_score DESC, first_seen DESC LIMIT ?", (limit,)).fetchall()
    jobs = [dict(r) for r in rows]
    if not jobs:
        return {"judged": 0, "apply": 0, "maybe": 0, "skip": 0}
    log.info("judging %d postings via %s (%d per call, %d parallel)", len(jobs), jcfg["backend"],
             jcfg["batch_size"], jcfg["parallel"])
    model = jcfg["cli_model"] if jcfg["backend"] == "claude-cli" else jcfg["api_model"]

    def progress(n):
        log.info("  ...%d/%d verdicts", n, len(jobs))

    verdicts = judge(profile, jobs, jcfg, on_batch=progress)
    counts = {"judged": 0, "apply": 0, "maybe": 0, "skip": 0}
    for jid, v in verdicts.items():
        con.execute(
            "UPDATE jobs SET verdict=?, fit_score=?, reasoning=?, match_points=?, red_flags=?, tailoring_tip=?, "
            "judged_at=?, judge_model=? WHERE id=?",
            (v["verdict"], int(v["fit_score"]), v["reasoning"], json.dumps(v.get("match_points", [])),
             json.dumps(v.get("red_flags", [])), v.get("tailoring_tip", ""), db.now(), model, jid))
        counts["judged"] += 1
        counts[v["verdict"]] = counts.get(v["verdict"], 0) + 1
    con.commit()
    return counts
