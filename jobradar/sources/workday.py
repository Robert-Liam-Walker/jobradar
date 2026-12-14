"""Workday CXS job board API. The list endpoint is paged (20/page); each
posting's description needs a second GET, so details are only fetched for URLs
not already stored."""
import logging
import re
import time
from datetime import date, timedelta

import requests

from ..models import Job
from ..textutil import html_to_text
from . import UA

log = logging.getLogger("jobradar")
H = {**UA, "Content-Type": "application/json", "Accept": "application/json"}


# myworkdayjobs.com rate-limits per client across all tenants: 8 parallel
# boards drew 429s on most requests (2026-12-07 run). Space every request
# globally and back off on 429 instead of dropping the board.
import threading
_gate = threading.Lock()
_last = [0.0]
MIN_GAP = 1.5


_strikes = [0]      # consecutive 429s across all boards
_blocked = [False]  # set once Cloudflare keeps challenging; stops the run's Workday calls


class _Blocked:
    status_code = 429
    ok = False

    def raise_for_status(self):
        raise requests.HTTPError("429 workday fetch stopped: Cloudflare is challenging this client")

    def json(self):
        return {}


def _request(method: str, url: str, **kw):
    """The 429 here is a Cloudflare bot challenge (cf-mitigated: challenge), not
    a quota with a Retry-After. Retrying into it keeps the flag alive, so wait
    once, and after 3 challenges in a row give up on Workday for this run."""
    for attempt in range(2):
        if _blocked[0]:
            return _Blocked()
        with _gate:
            wait = MIN_GAP - (time.monotonic() - _last[0])
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.monotonic()
        r = requests.request(method, url, headers=H, timeout=30, **kw)
        if r.status_code != 429:
            _strikes[0] = 0
            return r
        _strikes[0] += 1
        if _strikes[0] >= 3:
            if not _blocked[0]:
                log.warning("workday: 3 Cloudflare challenges in a row, skipping the remaining Workday boards this run")
            _blocked[0] = True
            return r
        with _gate:   # hold the gate so every thread pauses, not just this one
            time.sleep(120)
            _last[0] = time.monotonic()
    return r


def _posted_on(s: str) -> str:
    s = (s or "").lower()
    if "today" in s:
        return date.today().isoformat()
    if "yesterday" in s:
        return (date.today() - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*day", s)
    if m:
        return (date.today() - timedelta(days=int(m.group(1)))).isoformat()
    return ""


def fetch(tenant: str, wd: str, site: str, company: str, queries: list[str], max_pages: int = 3,
          known_urls: set | None = None) -> list[Job]:
    base = f"https://{tenant}.{wd}.myworkdayjobs.com"
    listing = {}
    for q in queries:
        for page in range(max_pages):
            body = {"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": q}
            try:
                r = _request("POST", f"{base}/wday/cxs/{tenant}/{site}/jobs", json=body)
                r.raise_for_status()
                data = r.json()
            except Exception as e:
                log.warning("workday %s: %s", tenant, e)
                break
            posts = data.get("jobPostings") or []
            for p in posts:
                path = p.get("externalPath")
                if path:
                    listing[path] = p
            if len(posts) < 20:
                break
            time.sleep(0.3)
    out = []
    for path, p in listing.items():
        url = f"{base}/en-US/{site}{path}"
        title = (p.get("title") or "").strip()
        loc = p.get("locationsText", "") or ""
        posted = _posted_on(p.get("postedOn"))
        if known_urls and url in known_urls:
            out.append(Job(source="workday", company=company, title=title, url=url, location=loc, posted_at=posted))
            continue
        desc = ""
        try:
            r = _request("GET", f"{base}/wday/cxs/{tenant}/{site}{path}")
            if r.ok:
                info = r.json().get("jobPostingInfo") or {}
                desc = html_to_text(info.get("jobDescription", ""))
                loc = info.get("location") or loc
                if info.get("additionalLocations"):
                    loc += " / " + " / ".join(info["additionalLocations"])
                posted = (info.get("startDate") or "")[:10] or posted
            time.sleep(0.25)
        except Exception as e:
            log.warning("workday detail %s: %s", url, e)
        out.append(Job(source="workday", company=company, title=title, url=url, location=loc,
                       remote=("remote" in loc.lower()) or None, posted_at=posted, description=desc))
    return out
