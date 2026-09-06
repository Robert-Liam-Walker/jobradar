from ..models import Job
from ..textutil import html_to_text
from . import get_json


def fetch(slug: str, company: str | None = None) -> list[Job]:
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    if not data:
        return []
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        loc = j.get("location", "") or ""
        sec = [s.get("location") for s in j.get("secondaryLocations") or [] if s.get("location")]
        if sec:
            loc = loc + " / " + " / ".join(sec)
        comp = (j.get("compensation") or {}).get("scrapeableCompensationSalarySummary") or ""
        out.append(Job(
            source="ashby", company=company or slug, title=(j.get("title") or "").strip(),
            url=j.get("jobUrl", ""), location=loc,
            remote=bool(j.get("isRemote")) if j.get("isRemote") is not None else None,
            posted_at=(j.get("publishedAt") or "")[:10],
            description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
            salary=comp, employment_type=j.get("employmentType", ""),
        ))
    return out
