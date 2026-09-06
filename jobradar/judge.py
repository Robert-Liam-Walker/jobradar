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
               requirements (years, core stack, degree), the seniority is right,
               and the location/remote policy fits the stated preferences.
      maybe  - borderline: one real gap, or the posting is too vague to tell.
      skip   - clear mismatch on seniority, location, stack, clearance, or role type.

    Be calibrated and a little strict. Most postings are a skip; a typical batch
    has zero to two applies. Never mark apply for a role whose location or
    remote policy violates the preferences, however good the fit. Treat years
    of experience literally: the candidate has roughly four years of industry
    work plus an in-progress MS. A "5+ years" requirement is a maybe at best;
    "8+" is a skip. Do not assume citizenship, visa status, or clearance.

    fit_score is 0-100 for how well the candidate matches the requirements
    (independent of the preference constraints). reasoning is 2-4 concrete
    sentences naming the specific requirements met or missed. match_points and
    red_flags are short bullet phrases. tailoring_tip is one sentence on what to
    emphasise in the resume or cover letter if applying (may be empty for skips).
    Return one verdict per posting, using each posting's id exactly.
    """)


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


# --- backend: claude-cli ---------------------------------------------------

def _judge_batch_cli(profile, jobs, jcfg) -> list[dict]:
    prompt = _user_prompt(profile, jobs, jcfg["max_description_chars"])
    # Prompt goes over stdin (Windows caps argv at ~32K chars); schema and system prompt are small.
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(VERDICT_SCHEMA),
           "--system-prompt", SYSTEM, "--model", jcfg["cli_model"], "--effort", jcfg["cli_effort"],
           "--tools", "", "--no-session-persistence"]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}  # allow nesting inside a Claude Code session
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                       shell=True, env=env, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"claude exited {r.returncode}: {r.stderr[-800:]}")
    out = json.loads(r.stdout)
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
    resp = client.beta.messages.create(
        model=jcfg["api_model"],
        max_tokens=16000,
        system=SYSTEM,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
        messages=[{"role": "user", "content": _user_prompt(profile, jobs, jcfg["max_description_chars"])}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("model refused the batch")
    text = next(b.text for b in resp.content if b.type == "text")
    return json.loads(text)["verdicts"]


BACKENDS = {"claude-cli": _judge_batch_cli, "anthropic-api": _judge_batch_api}


def judge(profile: dict, jobs: list[dict], jcfg: dict, on_batch=None) -> dict[str, dict]:
    """Judge jobs in batches. Returns {job_id: verdict_dict}. Failed batches are
    logged and skipped so a nightly run never dies on one bad call."""
    fn = BACKENDS[jcfg["backend"]]
    bs = max(1, int(jcfg["batch_size"]))
    batches = [jobs[i:i + bs] for i in range(0, len(jobs), bs)]
    results: dict[str, dict] = {}
    valid_ids = {j["id"] for j in jobs}

    def run(batch):
        try:
            return fn(profile, batch, jcfg)
        except Exception as e:  # noqa: BLE001
            log.error("judge batch failed (%s): %s", [j["id"] for j in batch], e)
            return []

    with ThreadPoolExecutor(max_workers=max(1, int(jcfg["parallel"]))) as ex:
        for verdicts in ex.map(run, batches):
            for v in verdicts:
                if v.get("id") in valid_ids:
                    results[v["id"]] = v
            if on_batch:
                on_batch(len(results))
    return results
