import logging
import time
from datetime import datetime

import requests

from ..models import Job
from ..textutil import html_to_text
from . import UA

log = logging.getLogger("jobradar")


def _date(s: str) -> str:
    try:
        return datetime.strptime(" ".join((s or "").split()), "%B %d, %Y").date().isoformat()
    except ValueError:
        return ""


def fetch(queries: list[str], max_per_query: int = 200) -> list[Job]:
    seen = {}
    for q in queries:
        for offset in range(0, max_per_query, 100):
            try:
                d = requests.get("https://www.amazon.jobs/en/search.json", headers=UA, timeout=30, params={
                    "base_query": q, "loc_query": "United States", "country": "USA",
                    "result_limit": 100, "offset": offset, "sort": "recent"}).json()
            except Exception as e:
                log.warning("amazon %r: %s", q, e)
                break
            jobs = d.get("jobs") or []
            for j in jobs:
                jid = j.get("id_icims")
                if not jid or jid in seen:
                    continue
                desc = "\n\n".join(p for p in (html_to_text(j.get("description") or ""),
                                               "Basic qualifications:\n" + html_to_text(j.get("basic_qualifications") or ""),
                                               "Preferred qualifications:\n" + html_to_text(j.get("preferred_qualifications") or "")) if p.strip())
                seen[jid] = Job(source="amazon", company=j.get("company_name") or "Amazon", title=(j.get("title") or "").strip(),
                                url="https://www.amazon.jobs" + j.get("job_path", ""), location=j.get("normalized_location") or j.get("location") or "",
                                posted_at=_date(j.get("posted_date")), description=desc,
                                extra={"apply_url": j.get("url_next_step")})
            if len(jobs) < 100:
                break
            time.sleep(0.5)
    return list(seen.values())
