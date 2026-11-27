import json
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import requests

from ..models import Job
from ..textutil import html_to_text
from . import UA

log = logging.getLogger("jobradar")
BASE = "https://www.google.com/about/careers/applications/jobs/results"
DATA_RE = re.compile(r"AF_initDataCallback\(\{key: 'ds:1', hash: '\d+', data:(.*?), sideChannel: \{\}\}\);</script>", re.S)


def _txt(x):
    return html_to_text(x[1]) if isinstance(x, list) and len(x) > 1 and x[1] else ""


def fetch(queries: list[str], levels=("EARLY", "MID"), max_pages: int = 5) -> list[Job]:
    seen = {}
    for q in queries:
        for page in range(1, max_pages + 1):
            params = [("q", q), ("location", "United States"), ("page", page)] + [("target_level", l) for l in levels]
            try:
                t = requests.get(f"{BASE}?{urlencode(params)}", headers=UA, timeout=30).text
                m = DATA_RE.search(t)
                data = json.loads(m.group(1)) if m else None
            except Exception as e:
                log.warning("google %r page %d: %s", q, page, e)
                break
            rows = (data or [[]])[0] or []
            for r in rows:
                jid, title = r[0], r[1]
                if jid in seen:
                    continue
                locs = [l[0] for l in (r[9] or []) if l]
                posted = ""
                if isinstance(r[12], list) and r[12] and r[12][0]:
                    posted = datetime.fromtimestamp(r[12][0], tz=timezone.utc).date().isoformat()
                desc = "\n\n".join(p for p in (_txt(r[10]), "Responsibilities:\n" + _txt(r[3]), "Minimum qualifications:\n" + _txt(r[19]) if len(r) > 19 else "", _txt(r[4])) if p)
                seen[jid] = Job(source="google", company=r[7] or "Google", title=title.strip(),
                                url=f"{BASE}/{jid}", location=" / ".join(locs),
                                remote=any("remote" in l.lower() for l in locs) or None, posted_at=posted,
                                description=desc, extra={"apply_url": r[2]})
            if len(rows) < 20:
                break
            time.sleep(0.5)
    return list(seen.values())
