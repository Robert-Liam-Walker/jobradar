"""Cheap, deterministic screening so Claude only reads plausible postings.
Returns (score, passed, reason). Rules come from config.yaml -> prefilter."""
import re
from datetime import date, datetime

NON_US_MARKERS = [
    "london", "united kingdom", " uk", "england", "dublin", "ireland", "berlin", "munich", "germany",
    "paris", "france", "amsterdam", "netherlands", "stockholm", "sweden", "oslo", "norway", "copenhagen",
    "denmark", "helsinki", "finland", "zurich", "switzerland", "vienna", "austria", "madrid", "barcelona",
    "spain", "lisbon", "portugal", "milan", "rome", "italy", "warsaw", "krakow", "poland", "prague",
    "czech", "budapest", "hungary", "bucharest", "romania", "athens", "greece", "tel aviv", "israel",
    "toronto", "vancouver", "montreal", "ottawa", "canada", "mexico city", "mexico", "sao paulo",
    "brazil", "buenos aires", "argentina", "bogota", "colombia", "santiago", "chile", "lima", "peru",
    "bangalore", "bengaluru", "hyderabad", "pune", "chennai", "mumbai", "delhi", "gurgaon", "noida",
    "india", "singapore", "tokyo", "japan", "seoul", "korea", "beijing", "shanghai", "shenzhen", "china",
    "hong kong", "taipei", "taiwan", "sydney", "melbourne", "australia", "auckland", "new zealand",
    "dubai", "uae", "riyadh", "saudi", "cairo", "egypt", "lagos", "nigeria", "nairobi", "kenya",
    "johannesburg", "cape town", "south africa", "manila", "philippines", "jakarta", "indonesia",
    "kuala lumpur", "malaysia", "bangkok", "thailand", "vietnam", "ho chi minh", "hanoi", "emea", "apac",
    "latam", "europe", "uk/", "eu ", "brussels", "belgium", "luxembourg", "tallinn", "estonia", "riga",
    "vilnius", "lithuania", "kyiv", "ukraine", "istanbul", "turkey", "karachi", "pakistan", "dhaka",
]
US_COUNTRY_RE = re.compile(r"\b(us|usa|u\.s\.a?|united states( of america)?)\b", re.I)
US_ONLY_RE = re.compile(r"^\W*(us|usa|u\.s\.a?|united states( of america)?|north america)\W*$", re.I)
US_STATE_RE = re.compile(r"(,|\s|^)\s*(A[LKZR]|C[AOT]|D[EC]|FL|GA|HI|I[DLNA]|K[SY]|LA|M[EDAINSOT]|N[EVHJMYCD]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[TA]|W[AVIY])(\b|$)")
US_STATE_NAMES = ["alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware",
                  "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky",
                  "louisiana", "maine", "maryland", "massachusetts", "michigan", "minnesota", "mississippi",
                  "missouri", "montana", "nebraska", "nevada", "new hampshire", "new jersey", "new mexico",
                  "new york", "north carolina", "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania",
                  "rhode island", "south carolina", "south dakota", "tennessee", "utah", "vermont", "virginia",
                  "washington", "wisconsin", "wyoming", "san francisco", "seattle", "chicago", "boston", "denver",
                  "atlanta", "los angeles", "san jose", "sunnyvale", "palo alto", "mountain view", "menlo park",
                  "redwood city", "santa clara", "bellevue", "redmond", "nyc", "brooklyn", "cambridge",
                  "pittsburgh", "philadelphia", "phoenix", "salt lake", "portland", "miami", "raleigh", "durham",
                  "ann arbor", "minneapolis", "st. louis", "nashville", "charlotte", "detroit", "hawthorne",
                  "irvine", "san diego", "oakland", "berkeley", "reston", "arlington", "mclean", "bethesda",
                  "washington dc", "washington, d.c."]
REMOTE_DESC_RE = re.compile(r"\b(fully remote|remote[- ](first|friendly|ok|eligible|position|role|work)|100% remote|work from (home|anywhere)|remote \(us|remote - us|us[- ]remote|remote within the (us|united states))\b", re.I)
YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|to|–)?\s*(\d{1,2})?\s*\+?\s*(?:years?|yrs?)[^.\n]{0,40}?experience", re.I)


def _age_days(posted_at: str) -> int | None:
    if not posted_at:
        return None
    try:
        return (date.today() - datetime.fromisoformat(posted_at[:10]).date()).days
    except ValueError:
        return None


def _min_years(desc: str) -> int | None:
    best = None
    for m in YEARS_RE.finditer(desc):
        lo = int(m.group(1))
        if lo > 25:
            continue
        best = lo if best is None else min(best, lo)
    return best


def score(job: dict, rules: dict) -> tuple[int, bool, str]:
    title = " " + (job.get("title") or "").lower() + " "
    loc = (job.get("location") or "").lower()
    desc = (job.get("description") or "").lower()
    reasons, pts = [], 0

    age = _age_days(job.get("posted_at") or "")
    if age is not None and age > rules["max_age_days"]:
        return 0, False, f"stale ({age}d old)"

    inc = [k for k in rules["title_include"] if k.lower() in title]
    if rules["title_include"] and not inc:
        return 0, False, "title not in target list"
    pts += 40
    reasons.append(f"title:{inc[0]}")

    exc = [k for k in rules["title_exclude"] if k.lower() in title]
    if exc:
        return 0, False, f"title excluded ({exc[0].strip()})"

    if any(k.lower() in loc for k in rules["locations_reject"]):
        return 0, False, "location rejected"
    raw_loc = job.get("location") or ""
    ok = [k for k in rules["locations_ok"] if k.lower() in loc]
    strict = rules.get("require_location_match", True)
    non_us = any(m in loc for m in NON_US_MARKERS)
    looks_us = bool(US_COUNTRY_RE.search(raw_loc) or US_STATE_RE.search(raw_loc)
                    or any(s in loc for s in US_STATE_NAMES))
    if non_us and not looks_us and rules["reject_non_us"]:
        # "Remote - Poland" and the Ashby isRemote flag on an India office both land here
        return 0, False, f"non-US location ({loc[:40]})"
    if ok:
        pts += 25
        reasons.append(f"loc:{ok[0].strip()}")
    elif job.get("remote"):
        pts += 20
        reasons.append("loc:remote-flag")
    elif not loc:
        pts += 5
        reasons.append("loc:unknown")
    elif US_ONLY_RE.match(raw_loc):
        pts += 15
        reasons.append("loc:us-anywhere")
    elif non_us and not looks_us:
        reasons.append("loc:non-us?")
    elif strict and not REMOTE_DESC_RE.search(desc):
        return 0, False, f"location outside preferences ({loc[:40]})"
    else:
        pts += 5
        reasons.append("loc:other,desc-remote" if strict else "loc:other")

    yrs = _min_years(desc)
    if yrs is not None and yrs >= rules["min_years_reject"]:
        return 0, False, f"requires {yrs}+ years"
    if yrs is not None:
        reasons.append(f"{yrs}+yrs")

    hits = [k for k in rules["keywords_bonus"] if k.lower() in desc]
    pts += min(25, 3 * len(hits))
    if hits:
        reasons.append(f"kw:{len(hits)}")
    if age is not None and age <= 7:
        pts += 10
        reasons.append("fresh")
    if re.search(r"\b(ts/sci|top secret|active (security )?clearance)\b", desc):
        pts -= 30
        reasons.append("clearance")

    passed = pts >= rules["min_score"]
    return pts, passed, ", ".join(reasons)
