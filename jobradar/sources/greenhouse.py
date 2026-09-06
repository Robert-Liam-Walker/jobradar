from ..models import Job
from ..textutil import html_to_text
from . import get_json


def fetch(slug: str, company: str | None = None) -> list[Job]:
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    if not data:
        return []
    out = []
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "") or ""
        out.append(Job(
            source="greenhouse",
            company=company or j.get("company_name") or slug,
            title=(j.get("title") or "").strip(),
            url=j.get("absolute_url", ""),
            location=loc,
            remote=("remote" in loc.lower()) or None,
            posted_at=(j.get("first_published") or j.get("updated_at") or "")[:10],
            description=html_to_text(j.get("content", "")),
            extra={"departments": [d.get("name") for d in j.get("departments", [])]},
        ))
    return out
