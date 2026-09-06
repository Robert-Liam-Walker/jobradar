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
                r = requests.post(f"{base}/wday/cxs/{tenant}/{site}/jobs", headers=H, json=body, timeout=30)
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
            r = requests.get(f"{base}/wday/cxs/{tenant}/{site}{path}", headers=H, timeout=30)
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
