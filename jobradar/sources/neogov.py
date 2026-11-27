"""NEOGOV agency boards (governmentjobs.com / schooljobs.com): state, county
and university civil-service postings. The public careers page loads its list
through an XHR endpoint that returns HTML fragments, ten postings per page;
each posting's full text lives on its own page.

The site rate-limits bursts (connections start timing out after roughly thirty
rapid requests), so every call is paced and retried with a long backoff, and
the number of detail pages fetched per run is capped. Rows that were stored
with only the list summary are refetched on a later run because the pipeline
passes `known_urls` for full-text rows only.
"""
import logging
import re
import threading
import time
from datetime import date, timedelta

import requests

from ..models import Job
from ..textutil import html_to_text

log = logging.getLogger("jobradar")
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128 Safari/537.36",
    "Accept": "text/html,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
LIST_PAUSE = 1.2
DETAIL_PAUSE = 1.5
# Every agency lives on the same backend, so the boards fetched in parallel by
# the pipeline share one request slot; otherwise three threads trip the limit.
_SLOT = threading.Lock()

ITEM_SPLIT = '<li class="list-item" data-job-id="'
LINK_RE = re.compile(r'class="item-details-link"[^>]*href="([^"]+)"[^>]*>\s*(.*?)\s*</a>', re.S)
META_RE = re.compile(r'<ul class="list-meta">(.*?)</ul>', re.S)
META_LI_RE = re.compile(r"<li[^>]*>(.*?)</li>", re.S)
ENTRY_RE = re.compile(r'<div class="list-entry">(.*?)</div>', re.S)
POSTED_RE = re.compile(r'class="list-entry-starts">.*?<span>\s*Posted\s+([^<]+?)\s*</span>', re.S)
LOCATION_TERM_RE = re.compile(r'term-description">\s*Location\s*</div>.*?<p>(.*?)</p>', re.S)
DETAIL_RE = re.compile(r'<div id="details-info"[^>]*>(.*?)(?=<div id="details-[a-z]+"|<div class="tab-pane|</section>)', re.S)


def _get(session: requests.Session, url: str, xhr: bool = False, timeout: int = 30, pause: float = DETAIL_PAUSE):
    headers = {**UA, "X-Requested-With": "XMLHttpRequest"} if xhr else UA
    for attempt in range(3):
        try:
            with _SLOT:
                r = session.get(url, headers=headers, timeout=timeout)
                time.sleep(pause)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.RequestException(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r.text
        except requests.RequestException as e:
            if attempt == 2:
                log.warning("neogov GET %s failed: %s", url, e)
                return None
            wait = 20 * (attempt + 1)
            log.info("neogov: %s (%s), backing off %ds", url, e, wait)
            time.sleep(wait)


def _posted(text: str) -> str:
    """'Posted 2 days ago' / '1 week ago' / '3 months ago' -> ISO date (approximate)."""
    t = (text or "").lower()
    m = re.search(r"(\d+)\s*(day|week|month|hour|minute)", t)
    if "today" in t or "just now" in t or "hour" in t or "minute" in t:
        return date.today().isoformat()
    if not m:
        return ""
    n, unit = int(m.group(1)), m.group(2)
    days = n * {"day": 1, "week": 7, "month": 30}.get(unit, 1)
    return (date.today() - timedelta(days=days)).isoformat()


def _strip(s: str) -> str:
    return re.sub(r"\s+", " ", html_to_text(s)).strip()


def _parse_meta(body: str) -> dict:
    """The list-meta block differs per agency: the State lists an island, then
    'See Position Description'; Honolulu lists 'Full-Time Permanent - $6,221.00
    Monthly' and no location at all. Sort each item by what it looks like."""
    mm = META_RE.search(body)
    out = {"location": "", "salary": "", "category": "", "department": "", "employment_type": ""}
    if not mm:
        return out
    for raw in META_LI_RE.findall(mm.group(1)):
        t = _strip(raw)
        low = t.lower()
        if not t or "see position description" in low:
            continue
        if low.startswith("category:"):
            out["category"] = t.split(":", 1)[1].strip()
        elif low.startswith("department:"):
            out["department"] = t.split(":", 1)[1].strip()
        elif "$" in t or re.search(r"\b(hourly|monthly|annually|per (hour|month|year))\b", low):
            parts = [x.strip() for x in t.split(" - ", 1)]
            if len(parts) == 2 and "$" not in parts[0]:
                out["employment_type"], out["salary"] = parts
            else:
                out["salary"] = t
        elif re.search(r"\b(full[- ]time|part[- ]time|temporary|permanent|contract|seasonal)\b", low) and not out["location"]:
            out["employment_type"] = t
        elif not out["location"]:
            out["location"] = t
    return out


def fetch(agency: str, company: str, host: str = "www.governmentjobs.com", max_pages: int = 60,
          max_details: int = 120, known_urls: set | None = None, default_location: str = "") -> list[Job]:
    session = requests.Session()
    base = f"https://{host}"
    items: dict[str, dict] = {}
    for page in range(1, max_pages + 1):
        html_page = _get(session, f"{base}/careers/home/index?agency={agency}&sort=PostingDate&isDescendingSort=true&page={page}",
                         xhr=True, pause=LIST_PAUSE)
        if not html_page:
            break
        found = 0
        for chunk in html_page.split(ITEM_SPLIT)[1:]:
            body = chunk.split('<div class="share-container"', 1)[0]
            lm = LINK_RE.search(body)
            if not lm:
                continue
            url = base + lm.group(1).split("?")[0]
            if url in items:
                continue
            found += 1
            meta = _parse_meta(body)
            em = ENTRY_RE.search(body)
            pm = POSTED_RE.search(body)
            items[url] = {
                **meta, "title": _strip(lm.group(2)),
                "summary": _strip(em.group(1)) if em else "",
                "posted_at": _posted(pm.group(1)) if pm else "",
            }
        if found == 0:
            break

    out, fetched = [], 0
    for url, it in items.items():
        header = "\n".join(x for x in [
            f"Category: {it['category']}" if it["category"] else "",
            f"Department: {it['department']}" if it["department"] else "",
            f"Salary: {it['salary']}" if it["salary"] else "",
        ] if x)
        desc = ""
        if not (known_urls and url in known_urls) and fetched < max_details:
            page = _get(session, url)
            fetched += 1
            if page:
                dm = DETAIL_RE.search(page)
                desc = html_to_text(dm.group(1)) if dm else ""
                if not it["location"]:
                    lm2 = LOCATION_TERM_RE.search(page)
                    if lm2:
                        it["location"] = _strip(lm2.group(1))
        location = it["location"] or default_location
        if not desc and not (known_urls and url in known_urls):
            desc = it["summary"]
        full = (header + "\n\n" + desc).strip() if desc else header
        out.append(Job(
            source="neogov", company=company, title=it["title"], url=url, location=location,
            remote=None, posted_at=it["posted_at"], description=full, salary=it["salary"],
            employment_type=it["employment_type"], extra={"agency": agency, "category": it["category"]},
        ))
    if fetched >= max_details:
        log.info("neogov %s: detail cap (%d) hit, the rest fill in on later runs", agency, max_details)
    return out
