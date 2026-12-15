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
CATEGORY_RE = re.compile(r"^Category:\s*(.+)$", re.I | re.M)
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


VAGUE_LOC_RE = re.compile(r"\b(\d+\s+locations|locations|multiple|various|remote|nationwide|anywhere)\b", re.I)


def _place_in(key: str, text: str) -> bool:
    """Substring match that must begin at a word boundary. Keys that start with
    punctuation or a space (", hi", " hi,") are matched verbatim."""
    k = key.lower()
    if not k[:1].isalnum():
        return k in text
    return re.search(r"(?<![a-z0-9])" + re.escape(k), text) is not None


def _vague_location(loc: str) -> bool:
    """A location field that does not pin the posting to one place: empty,
    "7 Locations", "Remote", or just a country. "USA - Maryland Heights, MO"
    is not vague, it names somewhere else."""
    return not loc.strip() or bool(VAGUE_LOC_RE.search(loc)) or bool(US_ONLY_RE.match(loc))


def score(job: dict, rules: dict) -> tuple[int, bool, str]:
    title = " " + (job.get("title") or "").lower() + " "
    loc = (job.get("location") or "").lower()
    desc = (job.get("description") or "").lower()
    reasons, pts = [], 0

    age = _age_days(job.get("posted_at") or "")
    if age is not None and age > rules["max_age_days"]:
        return 0, False, f"stale ({age}d old)"

    # Community new-grad feeds label each listing with a discipline. That is a
    # far cleaner signal than the title ("Summer 2027 Engineering Intern" says
    # nothing), so reject the disciplines outright when the label is present.
    cm = CATEGORY_RE.search(job.get("description") or "")
    if cm:
        cat = cm.group(1).strip().lower()
        # The label is maintainer-applied and sometimes wrong ("Software
        # Engineer New Grad" filed under Hardware), so a target-track title
        # overrides it: the title is the more reliable of the two signals.
        on_track = any(k.lower() in title for k in rules.get("title_priority", []))
        if not on_track and any(c.lower() == cat for c in rules.get("category_reject", [])):
            return 0, False, f"category rejected ({cat})"

    inc = [k for k in rules["title_include"] if k.lower() in title]
    if rules["title_include"] and not inc:
        return 0, False, "title not in target list"
    pts += 40
    reasons.append(f"title:{inc[0]}" if inc else "title:any")

    # Two-track ranking: cloud/SRE/infra titles are what the candidate is
    # competitive for, pure-SWE titles are reaches. Both pass, but the bonus and
    # penalty sort the target track to the front of the judge queue.
    prio = [k for k in rules.get("title_priority", []) if k.lower() in title]
    reach = [k for k in rules.get("title_reach", []) if k.lower() in title]
    if prio:
        pts += rules.get("title_priority_bonus", 20)
        reasons.append(f"track:target({prio[0].strip()})")
    elif reach:
        pts -= rules.get("title_reach_penalty", 25)
        reasons.append(f"track:reach({reach[0].strip()})")
        # Senior on top of a reach title: ~1.5 years of software engineering
        # against a senior SWE bar. Measured over 81 judged postings this
        # produced zero apply and zero maybe verdicts, so it is a reject, not a
        # penalty. Set title_reach_senior_reject: false to go back to scoring.
        if any(k.lower() in title for k in rules.get("title_senior_terms", [])):
            if rules.get("title_reach_senior_reject", True):
                return 0, False, "senior title on the reach track"
            pts -= rules.get("title_senior_penalty", 15)
            reasons.append("reach:senior")

    # Title families a recruiter has actually responded to get a small extra
    # bonus on top of the track bonus, so they are judged first.
    traction = [k for k in rules.get("title_traction", []) if k.lower() in title]
    # The responses were all for entry and mid level roles, so a senior title
    # keeps its track score but does not get the extra bonus.
    if traction and not any(k.lower() in title for k in rules.get("title_senior_terms", [])):
        pts += rules.get("title_traction_bonus", 10)
        reasons.append(f"traction({traction[0].strip()})")

    # Exempt phrases are blanked before the exclude check, so "architect" does
    # not reject "Forward Deployed Architect" while "staff" still rejects
    # "Staff Solutions Architect".
    ex_title = title
    for k in rules.get("title_exclude_exempt", []):
        ex_title = ex_title.replace(k.lower(), " ")
    exc = [k for k in rules["title_exclude"] if k.lower() in ex_title]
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
    if rules.get("locations_only"):
        if non_us and not looks_us and rules["reject_non_us"]:
            return 0, False, f"non-US location ({loc[:40]})"
        # A place-bound search (one state, one metro): the location field must
        # name the target area. Multi-site postings often only list it in the
        # text, so locations_desc_ok gets a second look at the description, at
        # a lower score because "Hawaii" in a paragraph is weaker evidence than
        # "Honolulu, HI" in the location field. Place names must start at a
        # word boundary: a plain substring test made "Shiloh, IL" match "hilo".
        ok = [k for k in rules["locations_ok"] if _place_in(k, loc)]
        if ok:
            pts += 25
            reasons.append(f"loc:{ok[0].strip()}")
        else:
            # The text fallback only applies when the location field does not
            # already name somewhere else: "Fort Meade, MD" with "Hawaii" in
            # the boilerplate is not a Hawaii job, "7 Locations" might be.
            dok = [k for k in rules.get("locations_desc_ok", []) if _place_in(k, desc)] if _vague_location(loc) else []
            if not dok:
                return 0, False, f"location outside target area ({loc[:40] or 'unknown'})"
            pts += 15
            reasons.append(f"loc:in-text:{dok[0].strip()}")
        return _finish(job, rules, desc, age, pts, reasons)
    if non_us and not looks_us and rules["reject_non_us"]:
        # "Remote - Poland" and the Ashby isRemote flag on an India office both land here
        return 0, False, f"non-US location ({loc[:40]})"
    flat = rules.get("location_points_flat")
    if flat is not None:
        # Location is not a preference any more: everything that survived the
        # non-US check scores the same, so the queue is ordered by fit alone.
        pts += int(flat)
        reasons.append("loc:any-us")
    elif ok:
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

    return _finish(job, rules, desc, age, pts, reasons)


def _finish(job: dict, rules: dict, desc: str, age, pts: int, reasons: list) -> tuple[int, bool, str]:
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
