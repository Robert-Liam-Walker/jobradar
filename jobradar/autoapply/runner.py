import json
import logging
import re
import random
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

import yaml

from .. import config, db
from ..config import load_companies
from ..profile import _resolve
import os

from . import answer, forms, mailcode, workday

log = logging.getLogger("jobradar")

APPLICANT_PATH = config.ROOT / "applicant.yaml"
REQUIRED_POLICIES = ("work_authorization", "sponsorship")
_CHROME_CANDIDATES = [
    Path("/Applications/Google Chrome.app"),
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
]
CHROME = next((p for p in _CHROME_CANDIDATES if p.exists()), _CHROME_CANDIDATES[0])

TABLE = """
CREATE TABLE IF NOT EXISTS applications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT, url TEXT, at TEXT, outcome TEXT, reason TEXT
);
"""


HARDWARE_TITLES = re.compile(r"hardware|firmware|embedded|fpga|asic|\brtl\b|silicon|design verification|verification engineer|validation engineer|hardware test", re.I)
HARDWARE_SHARE = 0.15


def is_hardware(job: dict) -> bool:
    return bool(HARDWARE_TITLES.search(job.get("title") or ""))


def applicant_for(job: dict, applicant: dict) -> dict:
    if not is_hardware(job):
        return applicant
    import copy
    a = copy.deepcopy(applicant)
    for ed in (a.get("history") or {}).get("education") or []:
        ed.update(ed.pop("hardware", None) or {})
    return a


SHORTENERS = ("go.vansh.nyc", "bit.ly", "lnkd.in", "tinyurl.com", "grnh.se")


def resolve_url(url: str) -> str:
    if urlparse(url).netloc.lower() not in SHORTENERS:
        return url
    try:
        return requests.get(url, allow_redirects=True, timeout=20, headers={"User-Agent": "Mozilla/5.0"}).url
    except requests.RequestException:
        return url


HIGH_END = {
    "google", "alphabet", "amazon", "aws", "meta", "facebook", "apple", "microsoft", "netflix", "nvidia", "openai", "anthropic",
    "spacex", "tesla", "stripe", "databricks", "airbnb", "uber", "linkedin", "palantir", "anduril", "waymo", "deepmind",
    "jane street", "janestreet", "citadel", "two sigma", "twosigma", "hudson river trading", "hudsonrivertrading", "hrt",
    "jump trading", "jumptrading", "drw", "imc", "imc trading", "optiver", "susquehanna", "sig", "de shaw", "deshaw",
    "scale ai", "scaleai", "figma", "notion", "ramp", "plaid", "robinhood", "coinbase", "snowflake", "roblox", "discord",
    "perplexity", "xai", "cursor", "anysphere", "mistral", "cohere", "character.ai", "characterai", "bytedance", "tiktok",
    "salesforce", "adobe", "datadog", "cloudflare", "doordash", "instacart", "pinterest", "reddit", "dropbox", "airtable",
    "vercel", "rippling", "brex", "chime", "affirm", "lyft", "zoox", "nuro", "cruise", "aurora", "skydio", "shield ai",
}
USED_CODES: set = set()
MAX_PER_COMPANY = 2


def _company_from_url(url: str) -> str | None:
    parts = [p for p in urlparse(url).path.split("/") if p]
    q = urlparse(url).query
    m = re.search(r"for=([\w-]+)", q)
    return m.group(1) if m else (parts[0] if parts else None)


def _url_key(url: str) -> str:
    u = urlparse(url or "")
    return (u.netloc + u.path).rstrip("/").lower()


def load_applicant() -> dict:
    if not APPLICANT_PATH.exists():
        raise FileNotFoundError(f"{APPLICANT_PATH} not found: copy applicant.example.yaml and fill it in")
    return yaml.safe_load(APPLICANT_PATH.read_text(encoding="utf-8")) or {}


def missing_policies(applicant: dict) -> list[str]:
    pol = applicant.get("policies") or {}
    return [k for k in REQUIRED_POLICIES if not str(pol.get(k) or "").strip()]


def out_dir() -> Path:
    d = config.data_dir() / "apply"
    (d / "shots").mkdir(parents=True, exist_ok=True)
    return d


ESSAY = re.compile(r"^short answer:.*(\bwhy\b|interest|excite|tell us|describe|share a project|passionate|what have you built|looking for in a role|standout|impressive|cover letter|proud)", re.I)


def _record(con, job: dict, outcome: str, reason: str, detail: dict) -> None:
    d = out_dir()
    rec = {"at": db.now(), "job_id": job.get("id"), "company": job.get("company"), "title": job.get("title"),
           "url": job.get("url"), "outcome": outcome, "reason": reason, **detail}
    with open(d / "log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if outcome == "held":
        lines = [f"## {job.get('company')} - {job.get('title')}", f"- held {rec['at']}: {reason}",
                 f"- posting: {job.get('url')}", f"- form: {detail.get('form_url')}"]
        if detail.get("short_answers"):
            lines.append("- short-answer questions to write:")
            lines += [f"  - {s}" for s in detail["short_answers"]]
        other = [h for h in detail.get("holds", []) if not h.startswith("short answer:")]
        if other:
            lines.append("- other blockers:")
            lines += [f"  - {h}" for h in other]
        if detail.get("answered"):
            lines.append("- prepared answers:")
            lines += [f"  - {a['label']}: {a['value']}" for a in detail["answered"]]
        with open(d / "held.md", "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n\n")
    if job.get("id"):
        con.execute("INSERT INTO applications(job_id, url, at, outcome, reason) VALUES (?,?,?,?,?)",
                    (job["id"], job.get("url"), rec["at"], outcome, reason))
        if outcome == "submitted":
            con.execute("UPDATE jobs SET status='applied', status_at=?, notes=trim(coalesce(notes,'') || ' auto-applied') WHERE id=?",
                        (rec["at"], job["id"]))
        if outcome == "held" and job.get("company") and ESSAY.search(reason):
            con.execute("UPDATE jobs SET status='dismissed', status_at=?, notes=trim(coalesce(notes,'') || ' essay question, skipped') "
                        "WHERE company=? AND status NOT IN ('applied','dismissed')", (rec["at"], job["company"]))
        con.commit()


def _norm_company(name: str) -> str:
    return re.sub(r"\s*\(.*?\)\s*", " ", (name or "").lower()).strip()


TIER_SCHEMA = {"type": "object", "properties": {"tier": {"type": "string", "enum": ["high", "mid", "low"]}}, "required": ["tier"]}
TIER_PROMPT = ("Classify the employer {name!r} for a job seeker. high = Big Tech, top AI labs, elite quant/trading firms, "
               "or famous highly selective startups (Google, Meta, OpenAI, Jane Street, Stripe). mid = established companies "
               "of any industry with a real hiring pipeline: mid-size and large tech firms, enterprises, banks, insurers, "
               "consulting firms, energy, healthcare, government contractors, well-funded growth-stage startups. "
               "low = small or early-stage startups, unknown companies, staffing agencies. Answer with the tier only.")


def _llm_tier(name: str, url: str) -> str:
    try:
        r = requests.post(url.rstrip("/") + "/api/generate", timeout=60, json={
            "model": "qwen2.5:7b", "prompt": TIER_PROMPT.format(name=name), "stream": False,
            "format": TIER_SCHEMA, "options": {"temperature": 0}})
        return json.loads(r.json()["response"])["tier"]
    except Exception:
        return ""


def company_tiers(con, names=None, classify=False) -> dict:
    path = config.data_dir() / "company_tiers.json"
    cache = json.loads(path.read_text()) if path.exists() else {}
    url = config.load_config()["judge"].get("local_url", "http://localhost:11434")
    changed = False
    for raw in names or []:
        c = _norm_company(raw)
        if c in cache:
            continue
        if c in HIGH_END or c.split(" ")[0] in HIGH_END:
            cache[c] = "high"
            changed = True
        elif classify:
            cache[c] = _llm_tier(raw, url) or "mid"
            changed = True
    if changed:
        path.write_text(json.dumps(cache, indent=1, sort_keys=True))
    return {c: ("high" if (c in HIGH_END or c.split(" ")[0] in HIGH_END) else t) for c, t in cache.items()}


TIER_ORDER = {"mid": 0, "high": 1, "low": 2}
PRIORITY_TITLES = re.compile(r"prior.?art|patent (search|analyst|research|engineer|technical|specialist)|patent searcher|\bip analyst|intellectual property analyst", re.I)


def _url_key(url: str) -> str:
    """Posting URL reduced to host + path so the same posting matches across
    locale prefixes, query strings and trailing slashes."""
    u = urlparse(url or "")
    path = re.sub(r"^/[a-z]{2}-[A-Z]{2}(?=/)", "", u.path).rstrip("/")
    host = u.netloc.lower()
    if host == "boards.greenhouse.io":
        host = "job-boards.greenhouse.io"
    return (host + path).lower()


def _submitted_url_keys() -> set:
    """Postings submitted with `apply --url`: those have no job id, so they are
    only in log.jsonl and the applications table never sees them. Without this
    the queue re-submits them once a fetch stores the same posting (C5MI,
    2026-12-08)."""
    keys = set()
    try:
        with open(out_dir() / "log.jsonl", encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("outcome") == "submitted":
                    keys.update(_url_key(rec.get(k)) for k in ("url", "form_url") if rec.get(k))
    except OSError:
        pass
    return keys


def select_jobs(con, ids=None, limit=None, retry=False) -> list[dict]:
    con.executescript(TABLE)
    if ids:
        rows = con.execute(f"SELECT * FROM jobs WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
        return [dict(r) for r in rows]
    done = "" if retry else ("AND id NOT IN (SELECT job_id FROM applications WHERE outcome IN ('submitted','held','skipped','closed')) "
                             "AND id NOT IN (SELECT job_id FROM applications WHERE outcome='failed' GROUP BY job_id HAVING COUNT(*) >= 2)")
    q = f"SELECT * FROM jobs WHERE verdict='apply' AND status='new' {done} ORDER BY fit_score DESC, first_seen DESC"
    sent = {(r[0] or "", r[1] or "") for r in con.execute(
        "SELECT lower(company), lower(title) FROM jobs WHERE id IN (SELECT job_id FROM applications WHERE outcome='submitted')")}
    per_company = {}
    for (c,) in con.execute("SELECT lower(company) FROM jobs WHERE id IN (SELECT job_id FROM applications WHERE outcome='submitted')"):
        per_company[c or ""] = per_company.get(c or "", 0) + 1
    rows = [dict(x) for x in con.execute(q).fetchall()]
    tiers = company_tiers(con, {r["company"] for r in rows})
    for r in rows:
        r["tier"] = tiers.get(_norm_company(r["company"]), "mid")
    # Order: patent titles, then the response-weighted titles from
    # prefilter.title_traction, then everything else. Postings the current
    # prefilter rejects (stale, non-US, excluded) go to the back of each group.
    terms = (config.load_config().get("prefilter") or {}).get("title_traction") or []
    traction = re.compile("|".join(re.escape(t) for t in terms), re.I) if terms else None

    def _rank(r):
        t = r["title"] or ""
        group = 0 if PRIORITY_TITLES.search(t) else 1 if (traction and traction.search(t)) else 2
        return (group, 0 if r.get("prefilter_pass") else 1, TIER_ORDER[r["tier"]], -(r["fit_score"] or 0))
    rows.sort(key=_rank)
    hw_quota = max(1, round(limit * HARDWARE_SHARE)) if limit else None
    out, hw, seen, this_run = [], [], set(sent), set()
    sent_urls = set() if retry else _submitted_url_keys()
    for r in rows:
        if limit and len(out) >= limit and len(hw) >= hw_quota:
            break
        if _url_key(r["url"]) in sent_urls:
            continue
        company = (r["company"] or "").lower()
        key = (company, (r["title"] or "").lower())
        if key in seen or per_company.get(company, 0) >= MAX_PER_COMPANY or company in this_run:
            continue
        r["url"] = resolve_url(r["url"])
        if not forms.platform_of(r["url"], r.get("source")):
            if not retry:
                _record(con, r, "skipped", f"unsupported site: {urlparse(r['url']).netloc}", {})
            continue
        bucket = hw if is_hardware(r) else out
        if limit and len(bucket) >= (hw_quota if bucket is hw else limit):
            continue
        seen.add(key)
        this_run.add(company)
        bucket.append(r)
    if not limit:
        return out + hw
    hw = hw[:hw_quota]
    out = out[:limit - len(hw)]
    step = max(1, (len(out) + len(hw)) // max(1, len(hw)))
    for i, h in enumerate(hw):
        out.insert(min(len(out), i * step + step - 1), h)
    return out


def _open_form(page, url: str) -> None:
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(1.5)


def apply_one(page, con, job: dict, applicant: dict, companies: dict, opts: dict) -> str:
    platform = forms.platform_of(job["url"], job.get("source"))
    if not platform:
        _record(con, job, "skipped", "unsupported site", {})
        return "skipped"
    form_url = forms.application_url(job["url"], platform, job.get("company"), companies)
    if not form_url:
        _record(con, job, "failed", "could not work out the application form URL", {"platform": platform})
        return "failed"
    shot = str(out_dir() / "shots" / f"{(job.get('id') or 'url')}-{int(time.time())}.png")
    detail = {"platform": platform, "form_url": form_url, "screenshot": shot}
    if platform == "workday":
        mail = (os.environ.get("GMAIL_ADDRESS"), os.environ.get("GMAIL_APP_PASSWORD"))
        started = mailcode.now()
        outcome, reason, wdetail = workday.apply(page, job, applicant, opts, mail if all(mail) else None, shot)
        if outcome == "failed" and "confirmation" in reason and all(mail) and mailcode.find_confirmation(
                *mail, since=started, company=job.get("company") or workday.tenant_of(job["url"])):
            outcome, reason = "submitted", "confirmed by email"
        if outcome == "closed" and job.get("id"):
            con.execute("UPDATE jobs SET status='dismissed', status_at=? WHERE id=?", (db.now(), job["id"]))
        _record(con, job, outcome, reason, wdetail)
        return outcome
    try:
        _open_form(page, form_url)
        if platform == "greenhouse":
            hist = applicant.get("history") or {}
            forms.expand_history(page, len(hist.get("employment") or []), len(hist.get("education") or []))
        questions = forms.extract(page, platform)
    except Exception as e:
        _record(con, job, "failed", f"form did not load: {e}", detail)
        return "failed"
    if not questions:
        page.screenshot(path=shot, full_page=True)
        body = page.inner_text("body") if page.locator("body").count() else ""
        if re.search(r"page not found|no longer (accepting|available|open)|position (has been )?(closed|filled)|job not found", body, re.I):
            _record(con, job, "closed", "posting no longer open", detail)
            if job.get("id"):
                con.execute("UPDATE jobs SET status='dismissed', status_at=? WHERE id=?", (db.now(), job["id"]))
            return "closed"
        _record(con, job, "failed", "no form fields found", detail)
        return "failed"
    try:
        p = answer.plan(questions, applicant, job, opts["model"], opts["hold_on_optional_text"])
    except Exception as e:
        _record(con, job, "failed", f"answer planning failed: {e}", detail)
        return "failed"
    detail.update({"holds": p["holds"], "short_answers": p["short_answers"], "left_blank": p["left_blank"],
                   "answered": p["answered"]})
    if p["holds"]:
        page.screenshot(path=shot, full_page=True)
        _record(con, job, "held", p["holds"][0] + (f" (+{len(p['holds']) - 1} more)" if len(p["holds"]) > 1 else ""), detail)
        return "held"

    by_id = {q["id"]: q for q in questions}
    fill_errors = []
    for qid, value in p["fills"].items():
        q = by_id[qid]
        try:
            forms.fill(page, q, value, opts["resume"])
        except Exception as e:
            fill_errors.append(f"{q['clean_label']}: {str(e).splitlines()[0][:700]}")
    try:
        seen = {(q["label"], q.get("name")) for q in questions}
        later = [q for q in forms.extract(page, platform) if (q["label"], q.get("name")) not in seen]
        if later:
            p2 = answer.plan(later, applicant, job, opts["model"], opts["hold_on_optional_text"])
            detail["answered"] += p2["answered"]
            detail["holds"] += p2["holds"]
            by2 = {q["id"]: q for q in later}
            for qid, value in p2["fills"].items():
                try:
                    forms.fill(page, by2[qid], value, opts["resume"])
                except Exception as e:
                    fill_errors.append(f"{by2[qid]['clean_label']}: {str(e).splitlines()[0][:700]}")
            if p2["holds"]:
                page.screenshot(path=shot, full_page=True)
                _record(con, job, "held", p2["holds"][0], detail)
                return "held"
    except Exception as e:
        fill_errors.append(f"follow-up questions: {str(e).splitlines()[0][:700]}")
    detail["fill_errors"] = fill_errors
    page.screenshot(path=shot, full_page=True)
    if fill_errors:
        _record(con, job, "held", f"could not fill {len(fill_errors)} field(s): {fill_errors[0]}", detail)
        return "held"
    detail["history_check"] = hc = forms.check_history(page, applicant)
    print(f"history check: employment section={hc['employment_section']} education section={hc['education_section']} "
          f"missing={hc['missing'] or 'none'}", flush=True)
    if hc["missing"] and not opts["dry_run"]:
        _record(con, job, "held", f"history check failed, missing {', '.join(hc['missing'])}", detail)
        return "held"
    if opts["dry_run"]:
        _record(con, job, "dry_run", "filled, not submitted", detail)
        if opts.get("pause"):
            print(f"paused before submit: {form_url}  (close the browser window to continue)", flush=True)
            try:
                page.wait_for_event("close", timeout=0)
            except Exception:
                pass
        return "dry_run"

    submitted_at = mailcode.now()
    detail["consents_checked"] = forms.accept_demographic_consent(page)
    try:
        forms.submit(page)
    except Exception as e:
        _record(con, job, "failed", f"submit click failed: {e}", detail)
        return "failed"
    result = forms.wait_for_result(page)
    if result == "captcha" and "lever.co" in (form_url or ""):
        _record(con, job, "held", "Lever captcha: Lever rejects captchas solved in the automated browser, apply in regular Chrome", detail)
        return "held"
    if result == "captcha" and opts.get("captcha_wait") and not opts.get("headless"):
        print(f"CAPTCHA waiting up to {opts['captcha_wait']}s for you to solve it in the browser: {form_url}", flush=True)
        try:
            page.bring_to_front()
        except Exception:
            pass
        result = forms.wait_for_result(page, timeout=opts["captcha_wait"])
        if result in ("captcha", "unknown") and not forms.captcha_challenge(page):
            try:
                forms.submit(page)
            except Exception:
                pass
            result = forms.wait_for_result(page)
        detail["captcha_waited"] = True
    if result == "verification" and os.environ.get("GMAIL_ADDRESS") and os.environ.get("GMAIL_APP_PASSWORD"):
        code = mailcode.fetch_code(os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"], submitted_at,
                                   company=job.get("company") or _company_from_url(job["url"]), used=USED_CODES)
        detail["verification_code_found"] = bool(code)
        if code:
            try:
                forms.enter_code(page, code)
                page.screenshot(path=shot.replace(".png", "-code.png"), full_page=True)
                forms.submit(page)
                result = forms.wait_for_result(page, ignore_verification=True)
            except Exception as e:
                _record(con, job, "failed", f"entering verification code failed: {e}", detail)
                return "failed"
    page.screenshot(path=shot.replace(".png", "-after.png"), full_page=True)
    mail = (os.environ.get("GMAIL_ADDRESS"), os.environ.get("GMAIL_APP_PASSWORD"))
    if result in ("unknown", "captcha") and all(mail):
        if mailcode.find_confirmation(*mail, since=submitted_at, company=job.get("company") or _company_from_url(job["url"])):
            result = "confirmed"
            detail["confirmed_by"] = "email"
    if result == "confirmed":
        _record(con, job, "submitted", "confirmation shown", detail)
        return "submitted"
    if result == "verification":
        _record(con, job, "held", "email verification code required after submit", detail)
        return "held"
    if result == "captcha":
        _record(con, job, "held", "captcha challenge after submit", detail)
        return "held"
    detail["errors"] = forms.field_errors(page)
    _record(con, job, "failed", "no confirmation after submit" + (f": {detail['errors'][0]}" if detail["errors"] else ""), detail)
    return "failed"


def run(ids=None, urls=None, limit=None, dry_run=False, headless=None, retry=False, console=None, pause=False) -> dict:
    from playwright.sync_api import sync_playwright

    applicant = load_applicant()
    pol = applicant.get("run") or {}
    missing = missing_policies(applicant)
    if missing and not dry_run:
        raise ValueError(f"fill in policies.{', policies.'.join(missing)} in {APPLICANT_PATH} before submitting")
    opts = {
        "model": pol.get("model", "sonnet"),
        "hold_on_optional_text": bool(pol.get("hold_on_optional_text", False)),
        "captcha_wait": int(pol.get("captcha_wait", 600)),
        "dry_run": dry_run or pause,
        "pause": pause,
        "resume": str(_resolve(applicant.get("resume_pdf") or config.load_config()["profile"]["resume_pdf"])),
    }
    headless = pol.get("headless", False) if headless is None else headless
    opts["headless"] = headless
    limit = limit or pol.get("max_per_run", 10)
    companies = load_companies()
    counts = {}
    with db.connect() as con:
        con.executescript(TABLE)
        jobs = [{"id": None, "url": resolve_url(u), "company": None, "title": None, "source": None} for u in urls] if urls \
            else select_jobs(con, ids, limit, retry)
        if urls and not retry:
            done = {_url_key(r[0]) for r in con.execute("SELECT url FROM applications WHERE outcome='submitted'")}
            done |= {_url_key(r[0]) for r in con.execute("SELECT j.url FROM jobs j JOIN applications a ON a.job_id=j.id WHERE a.outcome='submitted'")}
            for j in [j for j in jobs if _url_key(j["url"]) in done]:
                (console.print if console else print)(f"already submitted, skipping: {j['url']}")
                jobs.remove(j)
        if not jobs:
            return {"total": 0}
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                str(out_dir() / "browser-wd"), headless=headless,
                channel="chrome" if CHROME.exists() and not headless else None,
                no_viewport=not headless, viewport={"width": 1280, "height": 1000} if headless else None,
                args=["--disable-blink-features=AutomationControlled"] + ([] if headless else ["--start-maximized"]),
                ignore_default_args=["--enable-automation"])
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            for i, job in enumerate(jobs):
                label = f"{job.get('company') or ''} {job.get('title') or ''}".strip() or job["url"]
                try:
                    outcome = apply_one(page, con, job, applicant_for(job, applicant), companies, opts)
                except Exception as e:
                    outcome = "failed"
                    try:
                        _record(con, job, "failed", f"error: {str(e).splitlines()[0][:200]}", {})
                    except Exception:
                        pass
                    try:
                        page.close()
                    except Exception:
                        pass
                    page = ctx.new_page()
                counts[outcome] = counts.get(outcome, 0) + 1
                if console:
                    console.print(f"[{i + 1}/{len(jobs)}] {outcome:9} {label}")
                if i + 1 < len(jobs):
                    time.sleep(random.uniform(*pol.get("pause_seconds", [8, 20])))
            ctx.close()
    counts["total"] = len(jobs)
    return counts
