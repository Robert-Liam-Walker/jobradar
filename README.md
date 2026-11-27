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
  A list of paths also works; the first one that exists is used, so one config
  serves two machines.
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

## Searches

A search is one profile + prefilter + company list + database. The default
search is `config.yaml` / `companies.yaml` / `data/`. Any other search NAME is
`config.NAME.yaml`, `companies.NAME.yaml` (falls back to `companies.yaml`) and
`data/NAME/`, so two searches never share verdicts or applied/dismissed marks.
`python -m jobradar searches` lists them. Every command takes `--search NAME`
(or `JOBRADAR_SEARCH=NAME` in the environment); the dashboard shows one tab per
search.

`config.NAME.yaml` may start with `inherit: true` to build on `config.yaml`
instead of the built-in defaults, so a second search only has to state what
differs (preferences, prefilter rules, sources). Lists replace wholesale,
dictionaries merge key by key.

### The Hawaii search

`config.hawaii.yaml` + `companies.hawaii.yaml`: any job in the State of Hawaii
a CS master's candidate could realistically be hired for.

```
python -m jobradar --search hawaii run --open
python -m jobradar --search hawaii schedule install --time 02:30   # its own nightly task
python -m jobradar web --open      # default tab + hawaii tab
```

What makes it different from the nationwide search:

- No `title_include` list, so every posting in Hawaii goes to Claude unless
  the title names something he cannot be hired into (`title_exclude`: licensed
  medical, legal, trades, hourly retail, leadership). IT titles carry the
  priority bonus so they are judged first.
- `locations_only: true`: the location field must name Hawaii (`locations_ok`
  substrings), or the description must (`locations_desc_ok`, scored lower).
  Everything else is dropped before the judge.
- `judge.location_policy` replaces the "location does not matter" paragraph of
  the judge's system prompt with Hawaii-only rules.
- Sources: Workday boards searched by place name (Workday's search box matches
  location text, so `workday_queries: [Hawaii, Honolulu, ...]` pulls just the
  Hawaii postings from Booz Allen, Leidos, KBR, GDIT, CACI, Kamehameha Schools,
  Servco, Target, ...), USAJOBS filtered to `Hawaii` across every occupational
  series, the community new-grad feeds, plus two sources the default search
  does not use:
  - `neogov`: civil-service boards on governmentjobs.com / schooljobs.com
    (State of Hawaii, City & County of Honolulu, University of Hawaii). The
    site throttles bursts, so requests are paced and each run fetches full text
    for at most `neogov_max_details` new postings; the rest are stored with
    their summary and filled in on a later run.
  - `successfactors`: SAP SuccessFactors career sites in the `/search/?q=`
    table layout (Hawaiian Electric).

Employers on other applicant systems (Hawaiian Airlines / Alaska on iCIMS,
Bank of Hawaii on Oracle Cloud, HMSA on ADP, Matson on Jobvite, Hawaii Pacific
Health, Queen's) are not covered yet.

## How it decides

1. `prefilter.py`: title must contain a target phrase (when `title_include`
   is non-empty) and none of the excluded ones; location must match
   `locations_ok` (or the posting says it is remote; with `locations_only`
   there is no remote fallback);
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

## Auto-apply

```
cp applicant.example.yaml applicant.yaml   # fill in facts and policies (git-ignored)
.venv/bin/python -m playwright install chromium
python -m jobradar apply --dry-run          # fill forms, never submit
python -m jobradar apply                    # submit
```

`apply` works through postings with verdict `apply` and status `new` on
Greenhouse, Lever and Ashby, best fit first, up to `run.max_per_run`. For each
form it reads every field, fills contact details and links from `facts`, and
has Claude (`claude -p`) pick options for dropdown, radio, checkbox and yes/no
questions from `policies`. Claude never writes prose.

A form is submitted only when every required field is covered. It is held,
not submitted, when it has a required short-answer question, a required field
whose fact is blank, a question the policies do not settle (clearance,
relatives at the company), a required upload other than the resume, a
sensitive field (SSN, date of birth, bank details), or a captcha challenge.
Optional free-text questions are left blank unless `run.hold_on_optional_text`
is true. Demographic questions follow `policies.eeo`.

Every attempt is appended to `data/apply/log.jsonl` with the answers used and a
screenshot under `data/apply/shots/`. Held postings also go to
`data/apply/held.md` with the questions still to write and the answers already
prepared. Submitted postings are marked `applied` in the dashboard. Held and
submitted postings are not retried unless `--retry` is given. `--ids` and
`--url` target specific postings; `--headless` hides the browser.

Some Greenhouse forms email an 8-character code after Submit. With
`GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD` (a Google app password, not the
account password) in `.env`, `apply` reads the code over IMAP, enters it and
submits; without them those postings are held. Greenhouse work history and
education come from `history.employment` / `history.education` in
`applicant.yaml`, and `apply` clicks "Add another" until every entry has a row.

## Vault (personal files across machines)

`applicant.yaml`, `.env` and the Workday account passwords are git-ignored.
`python -m jobradar vault lock` encrypts them into `vault/*.enc` (committed)
with the key in `.vault.key` (git-ignored, created on first lock). On another
machine, put the same key in `.vault.key` (or `JOBRADAR_VAULT_KEY`) and run
`python -m jobradar vault unlock`. Unlock merges `.env` and the Workday
accounts with what is already there instead of overwriting.
