from datetime import datetime, timezone

from ..models import Job
from ..textutil import html_to_text
from . import get_json


def fetch(slug: str, company: str | None = None) -> list[Job]:
    data = get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not isinstance(data, list):
        return []
    out = []
    for j in data:
        cats = j.get("categories") or {}
        loc = cats.get("location", "") or ", ".join(cats.get("allLocations") or [])
        parts = [j.get("descriptionPlain", "")]
        for lst in j.get("lists") or []:
            parts.append(lst.get("text", ""))
            parts.append(html_to_text(lst.get("content", "")))
        parts.append(j.get("additionalPlain", ""))
        ts = j.get("createdAt")
        posted = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).date().isoformat() if ts else ""
        wp = (j.get("workplaceType") or "").lower()
        out.append(Job(
            source="lever", company=company or slug, title=(j.get("text") or "").strip(),
            url=j.get("hostedUrl", ""), location=loc,
            remote=True if wp == "remote" else (False if wp in ("onsite", "on-site") else None),
            posted_at=posted, description="\n".join(p for p in parts if p),
            employment_type=cats.get("commitment", ""),
        ))
    return out
