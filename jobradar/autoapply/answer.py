import time
import json
import os
import re
import subprocess
import textwrap

TEXT_KINDS = ("text", "textarea", "typeahead")
CHOICE_KINDS = ("select", "combobox", "radio", "checkbox", "yesno")

TEXT_RULES = [
    (r"legal first name|legal given name", "legal_first_name"),
    (r"legal last name|legal surname|legal family name", "legal_last_name"),
    (r"legal (full )?name", "legal_name"),
    (r"preferred (first )?name|nickname|name you go by|goes by", "preferred_name"),
    (r"pronoun", "pronouns"),
    (r"^if\b|\(n/a if not|enter n/a|respond with \W?n/a", "na"),
    (r"related to|relatives?\b|family members?|know anyone (who )?works|relationships? with", "related_to_employee"),
    (r"field of study|discipline|\bmajor\b|area of study", "field_of_study"),
    (r"visa (type|status)|immigration status|citizenship status", "visa_status"),
    (r"\bgpa\b|grade point", "gpa"),
    (r"sponsorship", "needs_sponsorship"),
    (r"(legally )?authori[sz]ed to work", "authorized_to_work"),
    (r"outstanding offers?|offer deadlines?", "outstanding_offers"),
    (r"locations? .*seeking employment|locations? .*willing to work|where .*willing to (work|relocate)", "locations_seeking"),
    (r"first name|given name|^first$", "first_name"),
    (r"last name|family name|surname|^last$", "last_name"),
    (r"full name|^name\b|your name", "full_name"),
    (r"e-?mail", "email"),
    (r"phone|mobile", "phone"),
    (r"linkedin", "linkedin"),
    (r"github", "github"),
    (r"portfolio|personal (web)?site|website|blog|other (web)?site", "website"),
    (r"zip|postal", "postal_code"),
    (r"street|address line 1|^address\b|mailing address|home address|residential address", "address_line1"),
    (r"^city$|^city\b(?!.*state)", "city"),
    (r"^state\b|province", "state"),
    (r"current( or (previous|prior|former|most recent|last))? (company|employer)|most recent (company|employer)|^company$", "current_company"),
    (r"current( or (previous|prior|former|most recent|last))? (job )?title|current role|most recent (job )?title|^title$", "current_title"),
    (r"how did you (hear|find|learn)|where did you (hear|find)|referral source", "how_heard"),
    (r"on target earnings|\bote\b", "ote"),
    (r"salary|compensation|pay expectation|desired (base|pay)", "salary_expectation"),
    (r"start date(?! (month|year))|available to start|earliest start|when (can|could) you start|availability to start", "start_date"),
    (r"^(current )?(location|city)|where are you (currently )?(located|based|living)|current location|city.*state|location \(city\)", "location"),
    (r"school|university|college", "school"),
    (r"degree", "degree"),
    (r"graduat", "graduation"),
]
HOW_HEARD_ALTS = ["Company website", "Company careers", "Careers page", "Career site", "Website", "Job board", "Online", "Other"]
SKIP_TEXT = re.compile(r"twitter|\bx \(formerly|^custom$|middle name|suffix|address line 2|apartment|suite", re.I)
CHOICE_RULES = [(r"^country\b|country code|^country\*?$", ("country",)), (r"^state\b|province", ("state", "state_code"))]
SENSITIVE = re.compile(
    r"social security|\bssn\b|date of birth|birth ?date|\bdob\b|driver'?s licen[cs]e (number|no\b|#|id)|licen[cs]e number|bank account|routing number|"
    r"passport number|credit card|mother'?s maiden", re.I)
DEMOGRAPHIC = [
    (r"hispanic|latin[oa]", "hispanic"),
    (r"\bgender\b|\bsex\b", "gender"),
    (r"\brace\b|ethnicity|racial", "race"),
    (r"veteran", "veteran"),
    (r"disabilit", "disability"),
]
DECLINE = re.compile(r"decline|prefer not|rather not|not want to|don.?t wish|do not wish|not to (answer|disclose|self)|not specified|undeclared|choose not|wish not", re.I)


TRUTH_PATTERNS = {
    "veteran": r"\bnot\b.*\bveteran|\bno[nt]?[- ]?veteran|^no\b|^i am not\b",
    "disability": r"^no\b|\bdo not have\b|\bdon.?t have\b|^i do not\b",
}


def demographic_choice(label: str, options: list[str], truths: dict):
    lab = label.lower()
    for pat, key in DEMOGRAPHIC:
        if not re.search(pat, lab) or not options:
            continue
        dec = [o for o in options if DECLINE.search(o)]
        real = [o for o in options if not DECLINE.search(o)]
        pick = None
        if key == "race" and len(real) > 2:
            parts = [str(x).casefold() for x in (truths or {}).get("race_components") or []]
            multi = [o for o in real if any(o.strip().casefold().startswith(p) for p in parts)]
            if len(multi) == len(parts) and truths.get("_multi"):
                return multi
        want = str((truths or {}).get(key) or "").strip().casefold()
        if want:
            exact = [o for o in real if o.strip().casefold() == want]
            hit = exact or [o for o in real if o.strip().casefold().startswith(want) or re.search(r"\b" + re.escape(want) + r"\b", o.casefold())]
            if not hit and key in TRUTH_PATTERNS:
                hit = [o for o in real if re.search(TRUTH_PATTERNS[key], o.strip(), re.I)]
            if hit:
                pick = min(hit, key=len)
        if pick:
            return pick
        return min(dec, key=len) if dec else None
    return None


RESUME = re.compile(r"resume|cv\b|curriculum", re.I)

SCHEMA = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "action": {"type": "string", "enum": ["fact", "factual", "choose", "skip", "short_answer", "unsure"]},
                    "fact": {"type": "string"},
                    "text": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id", "action", "fact", "options", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["answers"],
    "additionalProperties": False,
}

SYSTEM = textwrap.dedent("""\
    You fill out a job application form for one candidate. You never write
    prose answers. For each question you return exactly one action:

      fact          a text field whose answer is one of the candidate's facts;
                    put the fact's key in "fact".
      choose        a select, radio, checkbox, combobox or yes/no question;
                    put the chosen option text(s) in "options", copied exactly
                    from the question's option list. One option unless the
                    question is a checkbox group that allows several.
      skip          an optional question best left blank.
      factual       a text field whose answer is a short factual reply you can
                    derive from the facts and policies, even though no single
                    fact key holds it: a number of years of experience with
                    a tool or area (from the experience policy; round down,
                    never inflate; 0 when he has none), "N/A" for an
                    "if yes, explain" follow-up whose trigger does not apply,
                    "No" / "None" for relatives, conflicts, clearance level,
                    certifications he does not hold, field of study, hours or
                    schedule availability, willingness to relocate or work
                    on-site, a comma-separated list of languages or tools he
                    actually uses. A text field that asks a yes/no question
                    (are you open to, willing to, able to, at least 18,
                    authorized, comfortable with, do you have) is factual:
                    answer "Yes" or "No" by the same rules as a choice
                    question. A text field asking which tools, systems, ERPs,
                    languages or platforms he has experience with is factual:
                    list the ones in the facts, resume and policies. A text
                    field asking when he can start is factual: the start_date
                    fact. Put the exact text in "text" (at most one
                    short sentence). Never use this for opinions, motivation
                    or anything descriptive.
      short_answer  a text field that needs a written, open-ended answer
                    (why this company, why you, describe a project, what
                    excites you, cover letter text).
      unsure        last resort only: a choice question where every option
                    would state something false about a credential or fact
                    the policies explicitly say he does not have.

    The candidate is an ordinary applicant with no unusual circumstances.
    For screening questions about special situations, pick the ordinary
    answer that keeps the application eligible (usually No); for
    eligibility questions, answer Yes. Follow the screening_default policy.
    Never hold an application over a logistics, access, availability or
    willingness question. He has a car, a driver's license, a phone, a
    computer, home internet, a mailing address and a passport; he can
    travel any amount, relocate anywhere, commute, work any schedule or
    shift, work on-site, start on any date, attend any interview or
    assessment, and pass a background check and drug screen. If the form
    asks whether he has, can get or is willing to do something of this kind
    and the facts do not mention it, the answer is Yes: pick the option that
    keeps him eligible. Follow the say_yes policy. The only questions
    answered No or None are the ones where a policy states the fact
    outright (certifications, clearance held, sponsorship, CPA, relatives,
    government employment, years of experience): answer those truthfully
    from the policy and never claim a credential he does not hold. A choice
    question that no fact or policy settles still gets the best eligible
    option, not unsure. Voluntary demographic
    questions (gender, race, ethnicity, veteran, disability, orientation)
    follow the eeo policy. Required consent or acknowledgement checkboxes for
    privacy notices may be checked. Marketing or "contact me about future
    jobs" opt-ins are optional: skip them. Leave "fact" and "text" as "" and
    "options" as [] when they do not apply.
""")


def _proc_output(r) -> str:
    # claude -p --output-format json reports its own failures inside the JSON
    # ("result", "api_error_status"); the tail of the raw blob is only usage
    # counters, so pull the message out first.
    try:
        j = json.loads(r.stdout)
        msg = " ".join(str(j[k]) for k in ("api_error_status", "subtype", "result") if j.get(k))
        if msg.strip():
            return msg[:400]
    except Exception:
        pass
    return " | ".join(p.strip() for p in (r.stderr, r.stdout) if p and p.strip())[-800:]


def ask_claude(questions: list[dict], facts: dict, applicant: dict, job: dict, model: str) -> list[dict]:
    facts = {k: v for k, v in facts.items() if v not in (None, "") and k not in ("start_date_iso",)}
    payload = {
        "job": {"company": job.get("company"), "title": job.get("title")},
        "facts": facts,
        "policies": applicant.get("policies") or {},
        "questions": [{k: q[k] for k in ("id", "kind", "label", "required", "options")} for q in questions],
    }
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
           "--system-prompt", SYSTEM, "--model", model, "--tools", "", "--no-session-persistence"]
    # This backend is meant to run on the Claude Code login. An ANTHROPIC_API_KEY
    # in the environment takes precedence over the login, and a stale one makes
    # every call fail with 401, so it is not passed to the child.
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "ANTHROPIC_API_KEY")}
    r = subprocess.run(cmd, input=json.dumps(payload, indent=1), capture_output=True, text=True, encoding="utf-8",
                       shell=(os.name == "nt"), env=env, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"claude exited {r.returncode}: {_proc_output(r)}")
    out = json.loads(r.stdout)
    data = out.get("structured_output")
    if data is None:
        data = json.loads(out.get("result", "{}"))
    return data["answers"]


def _salary_range(applicant: dict, title: str) -> tuple[int, int]:
    sal = applicant.get("salary") or {}
    for rule in sal.get("by_title") or []:
        if re.search(rule["match"], title or "", re.I):
            return tuple(rule["range"])
    return tuple(sal.get("default") or (0, 0))


def _money(n: int, plain: bool) -> str:
    return str(n) if plain else f"${n:,}"


def salary_text(lo: int, hi: int, q: dict) -> str:
    label = q.get("clean_label", q["label"]).lower()
    plain = "comma" in label or q.get("itype") == "number"
    if re.search(r"beginning|begin|minimum|\bmin\b|lowest|low end|lower", label):
        return _money(lo, plain)
    if re.search(r"end of|maximum|\bmax\b|highest|high end|upper", label):
        return _money(hi, plain)
    if plain:
        return str(lo)
    return f"{_money(lo, False)} - {_money(hi, False)}"


def job_facts(applicant: dict, job: dict, questions: list[dict]) -> dict:
    facts = dict(applicant.get("facts") or {})
    labels = [_clean(q["label"]).lower() for q in questions]
    if any(re.search(r"preferred (first )?name|nickname|name you go by|goes by", l) for l in labels):
        facts["first_name"] = facts.get("legal_first_name") or facts.get("first_name")
        facts["last_name"] = facts.get("legal_last_name") or facts.get("last_name")
        facts["full_name"] = facts.get("legal_name") or facts.get("full_name")
    lo, hi = _salary_range(applicant, job.get("title") or "")
    if lo:
        facts["salary_range"] = (lo, hi)
        facts["salary_expectation"] = f"${lo:,} - ${hi:,}"
        olo, ohi = int(round(lo * 1.3, -4)), int(round(hi * 1.3, -4))
        facts["ote_range"] = (olo, ohi)
        facts["ote"] = f"${olo:,} - ${ohi:,}"
    sd = applicant.get("start_date") or {}
    text = f"{job.get('title') or ''}\n{job.get('description') or ''}"
    may = bool(sd.get("may_when")) and re.search(sd["may_when"], text, re.I)
    facts["start_date"] = sd.get("may" if may else "default", "")
    facts["start_date_iso"] = sd.get("may_iso" if may else "default_iso", "")
    return facts


def fact_value(key: str, q: dict, facts: dict):
    if key in ("salary_expectation", "ote") and facts.get(key + "_range" if key == "ote" else "salary_range"):
        lo, hi = facts["ote_range"] if key == "ote" else facts["salary_range"]
        return salary_text(lo, hi, q)
    if key == "needs_sponsorship" and re.search(r"n/a|not applicable|indicate all|list (all|the)|separate each", q.get("clean_label", q["label"]), re.I):
        return "N/A"
    if key == "start_date" and q.get("itype") == "date":
        return facts.get("start_date_iso") or None
    v = facts.get(key)
    if v is None and "." in key:  # nested fact such as demographics.gender
        v = facts
        for part in key.split("."):
            v = v.get(part) if isinstance(v, dict) else None
    return v or None


def _clean(label: str) -> str:
    return re.sub(r"[*✱]", "", label or "").strip()


def _rule(rules, label):
    lab = _clean(label).lower()
    for pat, key in rules:
        if re.search(pat, lab):
            return key
    return None


def _match_option(options: list[str], want: str) -> str | None:
    w = want.strip().casefold()
    for o in options:
        if o.strip().casefold() == w:
            return o
    hits = [o for o in options if o.strip().casefold().startswith(w)]
    return min(hits, key=len) if hits else None


HISTORY_FIELDS = {
    "company-name": "company", "title": "title", "school": "school", "degree": "degree", "discipline": "discipline",
    "start-date-month": "start_month", "start-date-year": "start_year", "end-date-month": "end_month", "end-date-year": "end_year",
    "start-month": "start_month", "start-year": "start_year", "end-month": "end_month", "end-year": "end_year",
}


def history_field(q: dict, applicant: dict):
    m = re.match(r"^([a-z-]+?)(--?)(\d+)$", q.get("name") or "")
    if not m or m.group(1) not in HISTORY_FIELDS:
        return None
    section = "education" if m.group(2) == "--" or m.group(1) in ("school", "degree", "discipline") else "employment"
    entries = (applicant.get("history") or {}).get(section) or []
    if isinstance(entries, dict):
        entries = [entries]
    i = int(m.group(3))
    entry = entries[i] if i < len(entries) else {}
    key = HISTORY_FIELDS[m.group(1)]
    if key == "school":
        q["prefer"] = entry.get("school_prefer")
    if entry.get(f"{key}_alts"):
        q["alts"] = list(entry[f"{key}_alts"])
        q["strict"] = key == "degree"
    return f"{section}[{i}]", key, entry.get(key)


def plan(questions: list[dict], applicant: dict, job: dict, model: str, hold_on_optional_text: bool = False) -> dict:
    facts = job_facts(applicant, job, questions)
    fills, holds, short, blank, llm_q = {}, [], [], [], []
    for q in questions:
        label = _clean(q["label"])
        q["clean_label"] = label
        if SENSITIVE.search(label):
            holds.append(f"sensitive field: {label}")
            continue
        if q["kind"] == "file":
            if RESUME.search(label) or RESUME.search(q.get("name", "")):
                fills[q["id"]] = "__resume__"
            elif q["required"]:
                holds.append(f"required file upload: {label}")
            continue
        hist = history_field(q, applicant)
        if hist:
            section, key, v = hist
            if v:
                fills[q["id"]] = v
            elif q["required"]:
                holds.append(f"missing history.{section}.{key} for required field: {label}")
            continue
        if q["kind"] == "checkbox" and q["options"] and all(o.lower() == "current role" for o in q["options"]):
            continue
        if q["kind"] in ("combobox", "typeahead") and _rule(TEXT_RULES, label) == "location":
            q["kind"], q["fact"], q["prefer"] = "typeahead", "location", facts.get("state")
            q["alts"] = [x for x in (facts.get("state"), facts.get("state_code"), facts.get("country"), "United States of America", "USA", "US") if x]
            if facts.get("city"):
                fills[q["id"]] = facts["city"]
            elif q["required"]:
                holds.append(f"missing fact 'city' for required field: {label}")
            continue
        if q["kind"] in ("combobox", "typeahead") and _rule(TEXT_RULES, label) == "degree":
            ed = ((applicant.get("history") or {}).get("education") or [{}])[0]
            if ed.get("degree_alts"):
                fills[q["id"]], q["alts"], q["strict"] = ed["degree"], list(ed["degree_alts"]), True
                continue
        if q["kind"] in TEXT_KINDS:
            if SKIP_TEXT.search(label):
                continue
            if re.fullmatch(r"\s*(today'?s\s+)?(signature\s+)?date\s*", label, re.I):
                fills[q["id"]] = time.strftime("%m/%d/%Y")
                continue
            key = _rule(TEXT_RULES, label)
            if key:
                q["fact"] = key
                v = fact_value(key, q, facts)
                if v:
                    fills[q["id"]] = v
                    if key == "how_heard":
                        q["alts"] = HOW_HEARD_ALTS
                elif q["required"]:
                    holds.append(f"missing fact '{key}' for required field: {label}")
                continue
            llm_q.append(q)
            continue
        if q["kind"] in CHOICE_KINDS and not re.search(r"sponsor|authori", label, re.I):
            dem = demographic_choice(label, q["options"], {**(facts.get("demographics") or {}), "_multi": q["kind"] == "checkbox"})
            if dem:
                fills[q["id"]] = (dem if isinstance(dem, list) else [dem]) if q["kind"] == "checkbox" else dem
                continue
        keys = _rule(CHOICE_RULES, label)
        opt = None
        for key in keys or ():
            if facts.get(key):
                opt = _match_option(q["options"], facts[key])
                if opt:
                    break
        if opt:
            fills[q["id"]] = opt
            continue
        if keys and q["kind"] in ("combobox", "typeahead") and facts.get(keys[0]):
            fills[q["id"]] = facts[keys[0]]
            q["alts"] = [facts[k] for k in keys[1:] if facts.get(k)]
            continue
        llm_q.append(q)

    if llm_q:
        by_id = {q["id"]: q for q in llm_q}
        llm_facts = {k: v for k, v in facts.items() if not k.endswith("_range")}
        answers = {a["id"]: a for a in ask_claude(llm_q, llm_facts, applicant, job, model)}
        for qid, q in by_id.items():
            a = answers.get(qid) or {"action": "unsure", "fact": "", "options": []}
            label, act = q["clean_label"], a["action"]
            if q["kind"] in TEXT_KINDS:
                v = fact_value(a["fact"], q, facts) if act == "fact" else None
                if act == "factual" and (a.get("text") or "").strip():
                    v = a["text"].strip()
                if not v and act == "short_answer" and 0 < len((a.get("text") or "").strip()) <= 120:
                    # The model sometimes labels a one-line factual reply as a
                    # short answer; a reply this short is not an essay.
                    v = a["text"].strip()
                if not v and act == "fact" and a.get("fact") in {str(x) for x in facts.values() if isinstance(x, (str, int, float))}:
                    v = a["fact"]  # the value itself was returned in place of its key
                if not v and act == "choose" and a.get("options"):
                    # A dropdown whose options did not load is scraped as a text
                    # field; the model still answers it as a choice.
                    v = a["options"][0]
                if os.environ.get("JOBRADAR_DEBUG"):
                    print(f"plan: {q['kind']} {label[:70]!r} -> {act} {a.get('text') or a.get('options') or a.get('fact')!r}", flush=True)
                if v:
                    fills[qid] = v
                elif act == "fact" and q["required"]:
                    holds.append(f"missing fact '{a['fact']}' for required field: {label}")
                elif act == "skip" and not q["required"]:
                    pass
                else:
                    (short if q["required"] or hold_on_optional_text else blank).append(label)
                continue
            if act == "choose":
                chosen = [o for o in a["options"] if o in q["options"]]
                if chosen and (q["kind"] == "checkbox" or len(chosen) == 1):
                    fills[qid] = chosen if q["kind"] == "checkbox" else chosen[0]
                    continue
                act = "unsure"
            if act == "skip" and not q["required"]:
                continue
            if q["required"]:
                holds.append(f"unanswered required question: {label}")

    if short:
        holds.extend(f"short answer: {s}" for s in short)
    answered = [{"label": q["clean_label"], "kind": q["kind"], "value": "(resume file)" if fills.get(q["id"]) == "__resume__" else fills[q["id"]]}
                for q in questions if q["id"] in fills]
    return {"fills": fills, "holds": holds, "short_answers": short, "left_blank": blank, "answered": answered}
