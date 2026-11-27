"""SAP SuccessFactors career sites (the `/search/?q=&startrow=N` table layout
used by employers such as Hawaiian Electric). Twenty-five rows per page, each
posting's full text on its own page. Paced like the other HTML sources."""
import html
import logging
import re
import time
from datetime import datetime

import requests

from ..models import Job
from ..textutil import html_to_text

log = logging.getLogger("jobradar")
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128 Safari/537.36",
    "Accept": "text/html,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
PAGE = 25
ROW_RE = re.compile(r'<tr class="data-row">(.*?)</tr>', re.S)
LINK_RE = re.compile(r'<a href="([^"]+)" class="jobTitle-link">(.*?)</a>', re.S)
LOC_RE = re.compile(r'<span class="jobLocation">\s*(.*?)\s*</span>', re.S)
DATE_RE = re.compile(r'<span class="jobDate[^"]*">\s*(.*?)\s*</span>', re.S)
TOTAL_RE = re.compile(r"Results\s*<b>[^<]*</b>\s*of\s*<b>(\d+)</b>")
DESC_RE = re.compile(r'class="jobdescription">(.*?)(?=<div class="job-actions|jobDisplayShareButtons|<div class="jobFooter|Nearest Major Market|<footer|</section>)', re.S)


def _get(session, url, timeout=30):
    for attempt in range(3):
        try:
            r = session.get(url, headers=UA, timeout=timeout)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.RequestException(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r.text
        except requests.RequestException as e:
            if attempt == 2:
                log.warning("successfactors GET %s failed: %s", url, e)
                return None
            time.sleep(10 * (attempt + 1))


def _date(s: str) -> str:
    for fmt in ("%b %d, %Y", "%d %b %Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def fetch(base: str, company: str, max_pages: int = 20, max_details: int = 150,
          known_urls: set | None = None) -> list[Job]:
    base = base.rstrip("/")
    session = requests.Session()
    rows: dict[str, dict] = {}
    total = None
    for page in range(max_pages):
        text = _get(session, f"{base}/search/?q=&sortColumn=referencedate&sortDirection=desc&startrow={page * PAGE}")
        if not text:
            break
        if total is None:
            tm = TOTAL_RE.search(text)
            total = int(tm.group(1)) if tm else None
        found = 0
        for row in ROW_RE.findall(text):
            lm = LINK_RE.search(row)
            if not lm:
                continue
            url = base + html.unescape(lm.group(1))
            if url in rows:
                continue
            found += 1
            loc = LOC_RE.search(row)
            dt = DATE_RE.search(row)
            rows[url] = {
                "title": html.unescape(re.sub(r"\s+", " ", lm.group(2))).strip(),
                "location": html.unescape(re.sub(r"\s+", " ", loc.group(1))).strip() if loc else "",
                "posted_at": _date(html.unescape(dt.group(1))) if dt else "",
            }
        if found == 0 or (total is not None and len(rows) >= total):
            break
        time.sleep(0.8)

    out, fetched = [], 0
    for url, it in rows.items():
        desc = ""
        if not (known_urls and url in known_urls) and fetched < max_details:
            page = _get(session, url)
            fetched += 1
            time.sleep(0.8)
            if page:
                dm = DESC_RE.search(page)
                desc = html_to_text(dm.group(1)) if dm else ""
        out.append(Job(
            source="successfactors", company=company, title=it["title"], url=url, location=it["location"],
            remote=("remote" in it["location"].lower()) or None, posted_at=it["posted_at"], description=desc,
        ))
    if fetched >= max_details:
        log.info("successfactors %s: detail cap (%d) hit, the rest fill in on later runs", company, max_details)
    return out
