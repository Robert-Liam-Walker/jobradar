"""Community new-grad / internship lists published as JSON on GitHub.

SimplifyJobs and friends maintain these as public MIT-licensed repos with a
machine-readable listings.json, so this is a plain file read: no scraping, no
auth, no rate limits worth worrying about.

Caveat the judge should know about: these entries carry no job description,
only company/title/location/date. The prefilter's keyword bonus and years
check therefore contribute nothing, and postings are scored on title and
location alone. Their apply URLs point at the employer's real ATS.
"""
import json
import logging
from datetime import datetime, timezone

import requests

from ..models import Job

log = logging.getLogger("jobradar")

# repo -> raw listings.json. dev branch is where SimplifyJobs keeps these.
FEEDS = {
    "newgrad": "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    "intern2027": "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
    "intern2027b": "https://raw.githubusercontent.com/vanshb03/Summer2027-Internships/dev/.github/scripts/listings.json",
}


def _date(epoch) -> str:
    try:
        return datetime.fromtimestamp(int(epoch), tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError, OSError):
        return ""


def fetch(feeds: list[str] | None = None) -> list[Job]:
    want = feeds or list(FEEDS)
    out, seen = [], set()
    for name in want:
        url = FEEDS.get(name)
        if not url:
            log.warning("newgrad: unknown feed %r", name)
            continue
        try:
            r = requests.get(url, headers={"User-Agent": "jobradar/0.1"}, timeout=45)
            r.raise_for_status()
            rows = r.json()
        except (requests.RequestException, ValueError) as e:
            log.warning("newgrad %s failed: %s", name, e)
            continue
        kept = 0
        for x in rows if isinstance(rows, list) else []:
            # active=False is a closed listing; is_visible=False is one the
            # maintainers have pulled from the README.
            if not x.get("active") or x.get("is_visible") is False:
                continue
            link = (x.get("url") or "").strip()
            title = (x.get("title") or "").strip()
            if not link or not title or link in seen:
                continue
            seen.add(link)
            locs = x.get("locations") or []
            loc = "; ".join(str(l) for l in locs[:4]) if locs else ""
            bits = [f"Category: {x.get('category', '')}".strip(),
                    f"Degrees: {', '.join(x.get('degrees') or []) or 'not stated'}",
                    f"Sponsorship: {x.get('sponsorship', 'not stated')}",
                    f"Terms: {', '.join(x.get('terms') or []) or 'not stated'}",
                    "",
                    "(Community-maintained listing: no job description available. "
                    "Judge on title, employer and location; follow the URL for detail.)"]
            out.append(Job(
                source="newgrad",
                company=(x.get("company_name") or "").strip(),
                title=title,
                url=link,
                location=loc,
                remote=True if "remote" in loc.lower() else None,
                posted_at=_date(x.get("date_posted") or x.get("date_updated")),
                description="\n".join(bits),
                employment_type="Internship" if name.startswith("intern") else "New Grad",
                extra={"feed": name},
            ))
            kept += 1
        log.info("newgrad:%-14s %4d active of %d", name, kept, len(rows) if isinstance(rows, list) else 0)
    return out
