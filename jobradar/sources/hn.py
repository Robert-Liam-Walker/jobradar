"""Hacker News monthly 'Who is hiring?' thread via the Algolia API. Each
top-level comment is one posting; the conventional first line is
'Company | Role | Location | ...'."""
import re

from ..models import Job
from ..textutil import html_to_text
from . import get_json

API = "https://hn.algolia.com/api/v1"


def fetch() -> list[Job]:
    q = "%22Ask%20HN%3A%20Who%20is%20hiring%22"
    s = get_json(f"{API}/search_by_date?query={q}&tags=story,author_whoishiring&hitsPerPage=1")
    if not s or not s.get("hits"):
        return []
    story = s["hits"][0]
    sid = story["objectID"]
    month = story["title"].split("(")[-1].rstrip(")")
    out, page = [], 0
    while True:
        c = get_json(f"{API}/search_by_date?tags=comment,story_{sid}&hitsPerPage=100&page={page}")
        if not c:
            break
        for h in c.get("hits", []):
            if str(h.get("parent_id")) != str(sid):
                continue
            text = html_to_text(h.get("comment_text", ""))
            if not text:
                continue
            first = text.split("\n", 1)[0]
            fields = [f.strip() for f in first.split("|")]
            company = fields[0][:80] if fields else "HN"
            title = fields[1][:120] if len(fields) > 1 else first[:120]
            loc = " | ".join(f for f in fields[2:6] if re.search(r"remote|onsite|hybrid|,|\b[A-Z]{2}\b", f, re.I))[:120]
            out.append(Job(source="hn", company=company, title=title,
                           url=f"https://news.ycombinator.com/item?id={h['objectID']}",
                           location=loc, remote=("remote" in first.lower()) or None,
                           posted_at=(h.get("created_at") or "")[:10], description=text,
                           extra={"thread": month}))
        if page + 1 >= c.get("nbPages", 0):
            break
        page += 1
    return out
