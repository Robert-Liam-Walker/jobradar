"""Remotive + RemoteOK public JSON feeds (remote software roles)."""
from datetime import datetime, timezone

from ..models import Job
from ..textutil import html_to_text
from . import get_json


def fetch_remotive() -> list[Job]:
    data = get_json("https://remotive.com/api/remote-jobs?category=software-dev")
    out = []
    for j in (data or {}).get("jobs", []):
        out.append(Job(source="remotive", company=j.get("company_name", ""), title=(j.get("title") or "").strip(),
                       url=j.get("url", ""), location=j.get("candidate_required_location", "") or "Remote",
                       remote=True, posted_at=(j.get("publication_date") or "")[:10],
                       description=html_to_text(j.get("description", "")), salary=j.get("salary", "") or "",
                       employment_type=j.get("job_type", "") or ""))
    return out


def fetch_remoteok() -> list[Job]:
    data = get_json("https://remoteok.com/api")
    out = []
    for j in data or []:
        if not isinstance(j, dict) or not j.get("position"):
            continue
        ep = j.get("epoch")
        posted = datetime.fromtimestamp(ep, tz=timezone.utc).date().isoformat() if ep else (j.get("date") or "")[:10]
        sal = ""
        if j.get("salary_min") or j.get("salary_max"):
            sal = f"${j.get('salary_min', '?')}-${j.get('salary_max', '?')}"
        out.append(Job(source="remoteok", company=j.get("company", ""), title=j["position"].strip(),
                       url=j.get("url", ""), location=j.get("location", "") or "Remote", remote=True,
                       posted_at=posted, description=html_to_text(j.get("description", "")), salary=sal,
                       extra={"tags": j.get("tags", [])}))
    return out
