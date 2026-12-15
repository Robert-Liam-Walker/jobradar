"""Have Claude read postings against the candidate and return verdicts.

Two backends:
  claude-cli     drives `claude -p` (Claude Code, headless) with --json-schema,
                 so it runs on your Claude Code login with no API key.
  anthropic-api  uses the Anthropic SDK with structured output; needs
                 ANTHROPIC_API_KEY (or an `ant auth login` profile).
"""
import json
import logging
import os
import subprocess
import textwrap
import threading
from concurrent.futures import ThreadPoolExecutor

from .textutil import truncate

log = logging.getLogger("jobradar")

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "verdict": {"type": "string", "enum": ["apply", "maybe", "skip"]},
                    "fit_score": {"type": "integer", "minimum": 0, "maximum": 100},
                    "reasoning": {"type": "string"},
                    "match_points": {"type": "array", "items": {"type": "string"}},
                    "red_flags": {"type": "array", "items": {"type": "string"}},
                    "tailoring_tip": {"type": "string"},
                },
                "required": ["id", "verdict", "fit_score", "reasoning", "match_points", "red_flags", "tailoring_tip"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}

SYSTEM = textwrap.dedent("""\
    You are a job-application screener working for one candidate. You read job
    postings and decide which ones deserve the candidate's time. Recruiters use
    AI to screen applications; you are the same filter pointed the other way.

    Verdicts:
      apply  - the candidate plausibly gets an interview: meets most hard
               requirements (years, core stack, degree) and the seniority is right.
      maybe  - borderline: one real gap, or the posting is too vague to tell.
      skip   - clear mismatch on seniority, location, stack, clearance, or role type.

    Be calibrated and a little strict. Most postings are a skip; a typical batch
    has zero to two applies. Do not assume citizenship, visa status, or clearance.

    {location_policy}

    Count experience the way a recruiter will, not the way the resume's job
    titles read. The <about_candidate> block says how many years of each KIND of
    work the candidate actually has; use those numbers. Never credit total
    industry years against a requirement for years of a specific discipline: a
    posting asking for N years of software engineering must be measured against
    the candidate's software engineering years alone. A requirement the
    candidate misses by a year is a maybe; missing it by two or more is a skip.

    The preferences name a target track and a reach track. Target-track roles
    are what the candidate is genuinely competitive for; judge them on their
    merits and this is where applies should come from. Reach-track roles are a
    stretch: they can earn a maybe when the posting is really open to the
    candidate's level, but use the word "reach" in the reasoning and list the
    experience gap in red_flags. Only mark a reach-track posting apply when its
    stated requirements match the candidate's real years of that kind of work.

    fit_score is 0-100 for how well the candidate matches the requirements
    (independent of the preference constraints). reasoning is 2-4 concrete
    sentences naming the specific requirements met or missed. match_points and
    red_flags are short bullet phrases. tailoring_tip is one sentence on what to
    emphasise in the resume or cover letter if applying (may be empty for skips).
    Return one verdict per posting, using each posting's id exactly.
    """)

DEFAULT_LOCATION_POLICY = textwrap.dedent("""\
    Location is NOT a screening criterion. The candidate will work anywhere in
    the United States, on-site or remote, and will relocate. Judge only what the
    employer's posting actually says about the job itself. Specifically:
      - Never downgrade a verdict because of the city, state, or commute, and
        never list the location as a red flag.
      - Do not infer an unstated preference for a local candidate. Employers
        often want someone already nearby without saying so; that is their
        problem to raise, not a reason to screen the posting out here.
      - A stated on-site requirement, a return-to-office policy, or "no
        relocation assistance" is not a blocker either.
      - The only location fact that still matters is the country: a role based
        outside the United States is a skip.""")


def system_prompt(jcfg: dict) -> str:
    policy = (jcfg.get("location_policy") or "").strip() or DEFAULT_LOCATION_POLICY
    policy = textwrap.indent(policy, "    ").strip()
    return SYSTEM.replace("{location_policy}", policy)


def _profile_block(profile: dict) -> str:
    return (
        "<candidate_resume>\n" + profile["resume"].strip() + "\n</candidate_resume>\n\n"
        "<about_candidate>\n" + profile["about"] + "\n</about_candidate>\n\n"
        "<candidate_preferences>\n" + profile["preferences"] + "\n</candidate_preferences>\n"
    )


def _postings_block(jobs: list[dict], max_chars: int) -> str:
    parts = []
    for j in jobs:
        parts.append(
            f'<posting id="{j["id"]}">\n'
            f"Company: {j['company']}\nTitle: {j['title']}\nLocation: {j['location'] or 'not stated'}\n"
            f"Remote: {'yes' if j.get('remote') else 'unknown' if j.get('remote') is None else 'no'}\n"
            f"Posted: {j['posted_at'] or 'unknown'}\nSalary: {j['salary'] or 'not stated'}\nSource: {j['source']}\n\n"
            f"{truncate(j['description'] or '(no description available)', max_chars)}\n</posting>"
        )
    return "\n\n".join(parts)


def _user_prompt(profile: dict, jobs: list[dict], max_chars: int) -> str:
    return (
        _profile_block(profile)
        + f"\nRead the following {len(jobs)} posting(s) and return a verdict for each.\n\n"
        + _postings_block(jobs, max_chars)
    )


# --- backend failures ------------------------------------------------------

class CliFailure(RuntimeError):
    """The backend itself failed, not this particular batch.

    A usage limit, an expired login or a bad model name makes every following
    call fail the same way, so these are counted separately from a batch that
    merely came back unparseable: enough of them in a row aborts the run.
    """


def _proc_output(r) -> str:
    """Usage-limit and auth errors come back on stdout, so an error message
    built from stderr alone is empty exactly when it matters most."""
    parts = []
    if r.stderr and r.stderr.strip():
        parts.append("stderr: " + r.stderr.strip())
    if r.stdout and r.stdout.strip():
        parts.append("stdout: " + r.stdout.strip())
    return " | ".join(parts)[-800:] if parts else "(no output on stdout or stderr)"


# --- backend: claude-cli ---------------------------------------------------

def _judge_batch_cli(profile, jobs, jcfg) -> list[dict]:
    prompt = _user_prompt(profile, jobs, jcfg["max_description_chars"])
    # Prompt goes over stdin (Windows caps argv at ~32K chars); schema and system prompt are small.
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(VERDICT_SCHEMA),
           "--system-prompt", system_prompt(jcfg), "--model", jcfg["cli_model"], "--effort", jcfg["cli_effort"],
           "--tools", "", "--no-session-persistence"]
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "ANTHROPIC_API_KEY")}  # allow nesting inside a Claude Code session
    # Windows needs the shell to resolve `claude.cmd`; on macOS/Linux shell=True
    # with an argument list runs bare `claude` and silently drops every flag.
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                           shell=(os.name == "nt"), env=env, timeout=600)
    except subprocess.TimeoutExpired as e:
        raise CliFailure("claude timed out after 600s") from e
    if r.returncode != 0:
        raise CliFailure(f"claude exited {r.returncode}: {_proc_output(r)}")
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError as e:
        # Not a batch problem: the CLI printed something that isn't the JSON
        # envelope at all (a login prompt, an update notice, a limit message).
        raise CliFailure(f"claude returned unparseable output: {_proc_output(r)}") from e
    data = out.get("structured_output")
    if data is None:
        data = json.loads(out.get("result", "{}"))
    return data["verdicts"]


# --- backend: anthropic-api ------------------------------------------------

def _judge_batch_api(profile, jobs, jcfg) -> list[dict]:
    import anthropic
    client = anthropic.Anthropic()
    # Server-side refusal fallbacks are enabled by default for Opus 5 (safety
    # classifier declines re-run on a fallback model inside the same call).
    try:
        resp = client.beta.messages.create(
            model=jcfg["api_model"],
            max_tokens=16000,
            system=system_prompt(jcfg),
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
            messages=[{"role": "user", "content": _user_prompt(profile, jobs, jcfg["max_description_chars"])}],
        )
    except anthropic.APIStatusError as e:
        # Auth, rate limit and overload are account-wide; every following batch
        # hits the same wall, so they abort the run rather than retry forever.
        if e.status_code in (401, 403, 429, 529):
            raise CliFailure(f"anthropic API {e.status_code}: {str(e)[-400:]}") from e
        raise
    except (anthropic.APIConnectionError, anthropic.AuthenticationError) as e:
        raise CliFailure(f"anthropic API unreachable: {str(e)[-400:]}") from e
    if resp.stop_reason == "refusal":
        raise RuntimeError("model refused the batch")
    text = next(b.text for b in resp.content if b.type == "text")
    return json.loads(text)["verdicts"]


LOCAL_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["apply", "maybe", "skip"]},
        "fit_score": {"type": "integer"},
        "reasoning": {"type": "string"},
    },
    "required": ["verdict", "fit_score", "reasoning"],
}

LOCAL_SYSTEM = textwrap.dedent("""\
    You screen job postings for one candidate. Be generous: the candidate would
    rather apply to a borderline role than miss it.

    Candidate facts: US citizen. About 4 years of industry experience (CGI
    Federal build/release and production support, SAP technology consulting,
    a software engineering internship) plus an MS in Computer Science in
    progress (May 2027). No security clearance, but eligible as a US citizen.

    Wanted role families. The first one is the top priority:
      - PRIORITY: prior art search analyst, patent search analyst, patent
        analyst, patent researcher, IP analyst, patent technical specialist at
        patent search / IP services firms, law firms or corporate IP teams.
        Always apply to these unless they require a law degree, bar admission,
        or 3+ years of patent experience.
      - cloud, SRE, DevOps, platform, infrastructure, systems, release, build,
        operations and production engineering
      - application support, production support, systems analyst, systems
        administrator, IT systems engineer
      - sales engineer, solutions engineer, solutions consultant, pre-sales,
        customer engineer (technical demo/POC roles on the sales team)
      - software engineer roles open to new grads or up to about 3 years
      - hardware, embedded, firmware, FPGA/ASIC, design verification, hardware
        validation and hardware test roles open to new grads (he has a B.S. in
        Computer Science and Engineering)

    apply  - a wanted role family at entry to mid level. A posting asking for up
             to 5 years of experience is still an apply. "US citizen" or
             "US person" requirements are fine. Missing a listed tool is fine.
    maybe  - a wanted family that asks for 5-6 years, or an adjacent role that is
             a stretch.
    skip   - senior/staff/principal/lead/manager titles, 6+ years required, an
             ACTIVE clearance required before starting, outside the United
             States, or a different discipline: electrical power, RF/analog, mechanical,
             data science, ML research, account executive or other quota-carrying
             sales, marketing, recruiting.

    Hardware is a wanted family, not a different discipline. His B.S. is in
    Computer Science and Engineering, which counts as a Computer Engineering
    degree. Never skip a posting for being hardware, embedded, firmware,
    FPGA/ASIC, verification or validation work; judge it on level and years
    like any other wanted role. Internships and co-ops for Summer 2027 are
    wanted too.

    Location inside the United States never matters. fit_score is 0-100.
    reasoning is one or two short sentences.""")


def _judge_batch_ollama(profile, jobs, jcfg) -> list[dict]:
    import requests
    url = jcfg.get("local_url", "http://localhost:11434").rstrip("/") + "/api/chat"
    prof = "Candidate resume:\n" + truncate(profile["resume"], 3500)
    if jcfg.get("local_use_preferences"):
        prof += ("\n\nCandidate preferences for this search (these override the role families and the location rule above):\n"
                 + truncate(profile["preferences"], 3500))
    out = []
    for j in jobs:
        posting = (f"Company: {j['company']}\nTitle: {j['title']}\nLocation: {j['location'] or 'not stated'}\n\n"
                   + truncate(j['description'] or '(no description)', int(jcfg.get("local_description_chars", 4000))))
        try:
            r = requests.post(url, timeout=300, json={
                "model": jcfg.get("local_model", "qwen2.5:7b"), "stream": False, "format": LOCAL_SCHEMA,
                "options": {"temperature": 0, "num_ctx": 8192},
                "messages": [{"role": "system", "content": LOCAL_SYSTEM},
                             {"role": "user", "content": prof + "\n\nPosting:\n" + posting}]})
            r.raise_for_status()
        except requests.RequestException as e:
            raise CliFailure(f"ollama unreachable: {e}") from e
        v = json.loads(r.json()["message"]["content"])
        out.append({"id": j["id"], "verdict": v["verdict"], "fit_score": max(0, min(100, int(v["fit_score"]))),
                    "reasoning": v["reasoning"], "match_points": [], "red_flags": [], "tailoring_tip": ""})
    return out


BACKENDS = {"claude-cli": _judge_batch_cli, "anthropic-api": _judge_batch_api, "ollama": _judge_batch_ollama}

# Backend-level failures in a row before the run gives up. Two is within
# the noise of a flaky call; three means the login or the model is gone.
ABORT_AFTER = 3


def judge(profile: dict, jobs: list[dict], jcfg: dict, on_batch=None) -> dict:
    """Judge jobs in batches. Returns a stats dict (see keys below).

    A batch that comes back bad is logged and skipped so a nightly run never
    dies on one posting. A backend that is down is different: when
    ABORT_AFTER batches in a row fail at the backend level (usage limit,
    expired login, bad model) the run stops launching batches instead of
    firing hundreds of calls that will all fail identically. The caller gets
    the counts it needs to report an incomplete run and exit non-zero.

    on_batch(total_so_far, new_verdicts) is called on the calling thread as each
    batch lands, so the caller can persist incrementally instead of holding a
    whole run in memory."""
    fn = BACKENDS[jcfg["backend"]]
    bs = max(1, int(jcfg["batch_size"]))
    batches = [jobs[i:i + bs] for i in range(0, len(jobs), bs)]
    results: dict[str, dict] = {}
    valid_ids = {j["id"] for j in jobs}
    abort = threading.Event()

    stats = {
        "batches": len(batches), "batches_ok": 0, "batches_failed": 0, "batches_skipped": 0,
        "batches_short": 0, "postings_failed": 0, "postings_skipped": 0, "postings_dropped": 0,
        "aborted": False, "last_error": "",
    }

    lock = threading.Lock()
    streak = [0]  # consecutive backend failures, in completion order

    def note_backend_failure(err: str) -> None:
        """Trip the abort from the worker thread. Doing this in the ordered
        consumer instead let the workers race ahead during a real outage: 16
        batches failed before a 3-failure threshold was noticed, because a
        failing call returns in 0.3s and the consumer only sees them in order."""
        with lock:
            streak[0] += 1
            if streak[0] >= ABORT_AFTER and not abort.is_set():
                abort.set()
                stats["aborted"] = True
                log.error("%d backend failures in a row - aborting before the remaining "
                          "batches burn the same way. Last error: %s", streak[0], err)

    def run(batch):
        ids = [j["id"] for j in batch]
        if abort.is_set():  # a doomed batch: don't pay for the call
            return "skipped", ids, [], ""
        try:
            verdicts = fn(profile, batch, jcfg)
        except CliFailure as e:
            log.error("judge batch failed at the backend (%d postings): %s", len(ids), e)
            note_backend_failure(str(e))
            return "backend-failed", ids, [], str(e)
        except Exception as e:  # noqa: BLE001
            log.error("judge batch failed (%s): %s", ids, e)
            with lock:
                streak[0] = 0  # a bad batch is not evidence the backend is down
            return "failed", ids, [], str(e)
        with lock:
            streak[0] = 0
        return "ok", ids, verdicts, ""

    with ThreadPoolExecutor(max_workers=max(1, int(jcfg["parallel"]))) as ex:
        for status, ids, verdicts, err in ex.map(run, batches):
            if status == "skipped":
                stats["batches_skipped"] += 1
                stats["postings_skipped"] += len(ids)
                continue
            if status == "ok":
                stats["batches_ok"] += 1
            else:
                stats["batches_failed"] += 1
                stats["postings_failed"] += len(ids)
                stats["last_error"] = err
                continue
            fresh = [v for v in verdicts if v.get("id") in valid_ids and v["id"] not in results]
            for v in fresh:
                results[v["id"]] = v
            # A batch can succeed and still come back short - the model returns
            # five verdicts for six postings. Those ids keep verdict=NULL, so
            # they have to be counted as lost or the run looks complete.
            dropped = [i for i in ids if i not in results]
            if dropped:
                stats["batches_short"] += 1
                stats["postings_dropped"] += len(dropped)
                log.warning("batch returned %d verdicts for %d postings; no verdict for %s",
                            len(ids) - len(dropped), len(ids), dropped)
            if on_batch:
                on_batch(len(results), fresh)

    stats["verdicts"] = results
    return stats
