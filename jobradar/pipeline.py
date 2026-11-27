"""fetch -> prefilter -> judge orchestration."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import db
from .config import load_companies
from .prefilter import score as prefilter_score
from .sources import amazon, ashby, google, greenhouse, hn, lever, neogov, newgrad_github, remote_boards, successfactors, usajobs, workday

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
                                                                 scfg["workday_queries_light"] if m.get("light") else scfg["workday_queries"],
                                                                 2 if m.get("light") else scfg["workday_max_pages"], known))
                  for t, m in (companies.get("workday") or {}).items()]
    if want("neogov"):
        tasks += [(f"neogov:{a}", lambda a=a, m=m: neogov.fetch(a, m.get("name", a), m.get("host", "www.governmentjobs.com"),
                                                                scfg["neogov_max_pages"], scfg["neogov_max_details"], known,
                                                                m.get("location", "")))
                  for a, m in (companies.get("neogov") or {}).items()]
    if want("successfactors"):
        tasks += [(f"successfactors:{k}", lambda k=k, m=m: successfactors.fetch(m["base"], m.get("name", k),
                                                                                scfg["successfactors_max_pages"],
                                                                                scfg["successfactors_max_details"], known))
                  for k, m in (companies.get("successfactors") or {}).items()]
    if want("hn") and scfg.get("hn"):
        tasks.append(("hn", hn.fetch))
    if want("remotive") and scfg.get("remotive"):
        tasks.append(("remotive", remote_boards.fetch_remotive))
    if want("remoteok") and scfg.get("remoteok"):
        tasks.append(("remoteok", remote_boards.fetch_remoteok))
    if want("usajobs") and scfg.get("usajobs") and usajobs.configured():
        tasks.append(("usajobs", lambda: usajobs.fetch(scfg["usajobs_series"], scfg["usajobs_locations"],
                                                       scfg["usajobs_max_pages"])))
    if want("google") and scfg.get("google", True):
        tasks.append(("google", lambda: google.fetch(scfg.get("google_queries") or scfg["workday_queries"])))
    if want("amazon") and scfg.get("amazon", True):
        tasks.append(("amazon", lambda: amazon.fetch(scfg.get("amazon_queries") or scfg["workday_queries"])))
    if want("newgrad") and scfg.get("newgrad"):
        tasks.append(("newgrad", lambda: newgrad_github.fetch(scfg.get("newgrad_feeds"))))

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
        return {"judged": 0, "apply": 0, "maybe": 0, "skip": 0, "requested": 0, "unjudged": 0,
                "postings_failed": 0, "batches_failed": 0, "batches_skipped": 0,
                "aborted": False, "last_error": ""}
    log.info("judging %d postings via %s (%d per call, %d parallel)", len(jobs), jcfg["backend"],
             jcfg["batch_size"], jcfg["parallel"])
    model = {"claude-cli": jcfg["cli_model"], "ollama": jcfg.get("local_model", "qwen2.5:7b")}.get(jcfg["backend"], jcfg["api_model"])

    counts = {"judged": 0, "apply": 0, "maybe": 0, "skip": 0}

    def persist(n, fresh):
        """Write each batch as it lands. A long run that dies partway keeps the
        verdicts it already paid for, and a rerun picks up the rest."""
        for v in fresh:
            con.execute(
                "UPDATE jobs SET verdict=?, fit_score=?, reasoning=?, match_points=?, red_flags=?, "
                "tailoring_tip=?, judged_at=?, judge_model=? WHERE id=?",
                (v["verdict"], int(v["fit_score"]), v["reasoning"], json.dumps(v.get("match_points", [])),
                 json.dumps(v.get("red_flags", [])), v.get("tailoring_tip", ""), db.now(), model, v["id"]))
            counts["judged"] += 1
            counts[v["verdict"]] = counts.get(v["verdict"], 0) + 1
        con.commit()
        log.info("  ...%d/%d verdicts", n, len(jobs))

    st = judge(profile, jobs, jcfg, on_batch=persist)
    lost = st["postings_failed"] + st["postings_skipped"] + st["postings_dropped"]
    counts.update({
        "requested": len(jobs),
        "unjudged": len(jobs) - counts["judged"],
        "postings_failed": lost,
        "batches_failed": st["batches_failed"],
        "batches_skipped": st["batches_skipped"],
        "aborted": st["aborted"],
        "last_error": st["last_error"],
    })
    if lost:
        log.error("%d of %d postings went unjudged (%d failed batches, %d skipped after abort, "
                  "%d dropped by short batches). They keep verdict=NULL, so rerunning judge "
                  "picks them up.", lost, len(jobs), st["batches_failed"], st["batches_skipped"],
                  st["postings_dropped"])
    return counts
