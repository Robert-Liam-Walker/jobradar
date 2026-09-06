"""Job sources. Each module exposes fetch(...) -> list[Job]. All of these are
public, unauthenticated endpoints that companies expose on purpose for their
job boards; nothing here scrapes LinkedIn/Indeed."""
import logging
import time

import requests

log = logging.getLogger("jobradar")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) jobradar/0.1 (personal job search)"}


def get_json(url, timeout=30, retries=2, **kw):
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, headers=UA, timeout=timeout, **kw)
            if r.status_code == 429 and attempt < retries:
                time.sleep(3 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            if attempt >= retries:
                log.warning("GET %s failed: %s", url, e)
                return None
            time.sleep(1.5)
