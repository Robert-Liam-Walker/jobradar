"""USAJOBS public API: every federal posting, official and rate-limit friendly.

Needs a free API key from https://developer.usajobs.gov/APIRequest/. Put it in
.env (git-ignored) as USAJOBS_API_KEY, with the registered email as
USAJOBS_EMAIL; the API requires that email as the User-Agent.

WhoMayApply=public keeps out the postings only current federal employees can
apply to, which would otherwise be a large share of the results.
"""
import logging
import os

import requests

from ..models import Job
from ..textutil import html_to_text

log = logging.getLogger("jobradar")
API = "https://data.usajobs.gov/api/search"


def configured() -> bool:
    return bool(os.environ.get("USAJOBS_API_KEY"))


def _headers() -> dict:
    return {
        "Host": "data.usajobs.gov",
        "User-Agent": os.environ.get("USAJOBS_EMAIL", "jobradar@example.com"),
        "Authorization-Key": os.environ.get("USAJOBS_API_KEY", ""),
    }


def _salary(f: dict) -> str:
    rem = (f.get("PositionRemuneration") or [{}])[0]
    lo, hi = rem.get("MinimumRange"), rem.get("MaximumRange")
    if not lo and not hi:
        return ""
    unit = (rem.get("RateIntervalCode") or "").replace("PA", "/yr").replace("PH", "/hr")
    return f"${lo}-${hi} {unit}".strip()


def _to_job(item: dict) -> Job | None:
    f = item.get("MatchedObjectDescriptor") or {}
    url = f.get("PositionURI") or f.get("ApplyURI", [""])[0]
    title = (f.get("PositionTitle") or "").strip()
    if not url or not title:
        return None
    det = (f.get("UserArea") or {}).get("Details") or {}
    # JobSummary is the "Summary" section; QualificationSummary carries the
    # years/skills language the prefilter and judge actually need.
    desc = "\n\n".join(x for x in [det.get("JobSummary") or "", f.get("QualificationSummary") or ""] if x)
    locs = [l.get("LocationName", "") for l in (f.get("PositionLocation") or [])]
    loc = f.get("PositionLocationDisplay") or "; ".join(locs[:4])
    grades = det.get("LowGrade"), det.get("HighGrade")
    if any(grades):
        desc = f"Grade: GS-{grades[0]} to GS-{grades[1]}\n\n{desc}"
    return Job(
        source="usajobs",
        company=f.get("OrganizationName") or f.get("DepartmentName") or "US Federal Government",
        title=title,
        url=url,
        location=loc,
        remote=True if "remote" in (loc or "").lower() else None,
        posted_at=(f.get("PublicationStartDate") or "")[:10],
        description=html_to_text(desc),
        salary=_salary(f),
        employment_type=(f.get("PositionSchedule") or [{}])[0].get("Name", ""),
        extra={"agency": f.get("DepartmentName", "")},
    )


def fetch(series: list[str], locations: list[str] | None = None, max_pages: int = 5,
          queries: list[str] | None = None) -> list[Job]:
    """Pull by federal occupational series, which is far more precise than
    keyword search: 2210 is IT Management (sysadmin, network, infosec,
    applications software, systems analysis), 0854 Computer Engineering, 1550
    Computer Science. A bare Keyword search returns radiologists.

    `locations` empty means nationwide, which is the right default: the whole
    IT series is only a few hundred postings, RemoteIndicator returns nothing
    useful, and federal remote roles say so in the location field, so the
    prefilter does a better job of the location call than the API does.
    """
    if not configured():
        log.warning("usajobs: no USAJOBS_API_KEY set, skipping")
        return []
    out, seen = [], set()
    passes: list[dict] = [{}] if not locations else [{"LocationName": loc} for loc in locations]
    base: list[dict] = []
    if series:
        base.append({"JobCategoryCode": ";".join(series)})
    for q in (queries or []):
        base.append({"Keyword": q})
    for filt in base or [{}]:
        for extra in passes:
            for page in range(1, max_pages + 1):
                params = {"ResultsPerPage": 500, "Page": page, "WhoMayApply": "public", **filt, **extra}
                try:
                    r = requests.get(API, headers=_headers(), params=params, timeout=45)
                    r.raise_for_status()
                    sr = (r.json() or {}).get("SearchResult") or {}
                except (requests.RequestException, ValueError) as e:
                    log.warning("usajobs %s %s page %d failed: %s", filt, extra, page, e)
                    break
                items = sr.get("SearchResultItems") or []
                for it in items:
                    j = _to_job(it)
                    if j and j.url not in seen:
                        seen.add(j.url)
                        out.append(j)
                if len(items) < 500:
                    break
    return out
