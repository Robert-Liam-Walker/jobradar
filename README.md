# jobradar

A job search engine that runs on your own machine. It pulls live postings from
the hiring systems companies actually post on (Greenhouse, Lever, Ashby,
Workday), plus Hacker News "Who is hiring" and two remote boards, throws out the
obvious mismatches with cheap rules, and has Claude read every remaining
posting against your resume and preferences. Claude writes a verdict (apply /
maybe / skip), a fit score, the concrete reasons, and a tailoring tip. The
good ones land in a local dashboard and an HTML report.

Nothing scrapes LinkedIn or Indeed, so nothing gets blocked. The judge runs
through `claude -p` on your Claude Code login, so no API key is required.

## Setup

```
pip install -r requirements.txt
```

Edit `config.yaml`:

- `profile.resume_pdf`: path to your resume PDF (text is extracted with pymupdf).
- `profile.about` / `profile.preferences`: plain English. The judge treats
  `preferences` as ground truth for location, seniority, and role type.
- `prefilter`: title include/exclude lists, location rules, keyword bonuses.

Edit `companies.yaml` to add or remove boards. `python -m jobradar companies
probe greenhouse <slug>` checks a slug before you add it. Slugs are usually the
last path segment of the company's job board URL
(`boards.greenhouse.io/<slug>`, `jobs.lever.co/<slug>`, `jobs.ashbyhq.com/<slug>`,
`<tenant>.wd5.myworkdayjobs.com/<site>`).

## Use

```
python -m jobradar run --open      # fetch, prefilter, judge, open the report
python -m jobradar web --open      # dashboard: filter, read reasoning, mark applied/dismissed
python -m jobradar schedule install --time 02:00   # nightly Task Scheduler entry
```

`run` only judges postings it has not judged before, so the nightly job costs
roughly (new postings that pass the prefilter) / `judge.batch_size` Claude calls.

## How it decides

1. `prefilter.py`: title must contain a target phrase and none of the excluded
   ones; location must match `locations_ok` (or the posting says it is remote);
   non-US locations and "8+ years" requirements are dropped; postings older than
   `max_age_days` are ignored. Survivors get a 0-100 score used to order the
   judge queue.
2. `judge.py`: batches of postings go to Claude with the resume, the about
   text, and the preferences. The system prompt tells it to be calibrated and a
   little strict (most postings are a skip) and to never mark apply when the
   location or remote policy violates the preferences. Output is schema-enforced
   JSON, stored per posting in `data/jobs.db`.

## Switching the judge to the API

Set `judge.backend: anthropic-api` and export `ANTHROPIC_API_KEY`. That path
uses `claude-opus-5` with structured output and server-side refusal fallbacks.
