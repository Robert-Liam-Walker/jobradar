# jobradar application to-do

As of 2026-11-29. The source of truth is the `applications` table in `data/jobs.db` (nationwide) and `data/sap/jobs.db` (SAP search); the latest row per job is its current state.

Totals: nationwide 81 submitted, 113 held, 20 failed, 48 skipped. SAP search 16 submitted, 5 held, 2 failed.
Handshake-native submissions (not in the DB): CACI, Brooksource, Invictus, Capgemini, Nimble Robotics, CiceroAI, GLMX, Benjamin Moore (SAP System Analyst), Manhattan Associates (Technology Consultant). Also submitted: InterSystems, X Energy (Analyst II SAP), Mastercard, Garner Health.

## 0. From email (checked 2026-11-30)

- [ ] HPE screening questionnaire, Engineering Resolution Team Engineer Graduate: 6 questions, due Jan 11, 2027 (link in the 2026-11-27 HPE email)
- [ ] HPE screening questionnaire, Technology Consultant Graduate: 6 questions, due Jan 13, 2027 (2026-11-29 HPE email)
- [ ] Target: application not submitted; finish the Virtual Job Preview assessment in Target's Workday Candidate Home
- [ ] Citi: "A Task Awaits You" emails x2 (Technology Analyst + Tampa Summer Analyst intern); log into Citi Workday and check
- [ ] AVEVA Cloud Ops & Infrastructure Graduate: Cappfinity online assessment, due within 7 days of 2026-12-01 (by Dec 8)
- [ ] Lumentum SW Developer Support Intern: "Applicant Nationality Questionnaire" task in Lumentum Workday
- [ ] Q2 2027 Summer Internship - Product Operations: "Acknowledge Anti-Nepotism Policy" task in Q2 Workday
- [ ] U-Haul Software Development Intern: optional WOTC tax-credit survey (uhauljobs.com > Returning Applicants)
- Rejected 2026-12-01: Illumio Engineering Intern Security Platforms and SRE
- Rejected or closed: Boeing Mid-Level Cloud Engineer, X-energy Analyst II SAP, Datadog, Zocdoc, Endeavor AI; Heidelberg intern cancelled; Booz Allen Posture Construction Analyst closed
- HNTB "Returning New Grad" posting is for former HNTB interns only, so expect a no

## 0a. Invites (Handshake inbox + Gmail, checked 2026-12-01)

- [x] Aquatic Quantitative Researcher, Early Career (Chicago, $160-180K): submitted natively on Handshake 2026-12-01
- [ ] Amazon SDE (Embedded Systems) Early Career 2027 (job 10595839; recruiter invite on Handshake 11-30): amazon.jobs needs Liam to log in, then apply
- [ ] Epic Software Developer (Verona, apply by Dec 19): form filled in Chrome (epic.avature.net, both schools + all 3 jobs + resume); Liam sets the account password and clicks Next, then answers the remaining pages
- [ ] The Nuclear Company Summer 2027 Data Science Intern (Greenhouse 5383244008): via `jobradar apply --url` after the 12-01 batch
- [ ] Hunter Thompson, Accenture Federal Services recruiter, left a voicemail 2026-12-01 and wants a call this week; reply drafted in Gmail asking which role (likely SAP Basis Administrator, DC)
- Not a fit / closed: ZL Tech BDR, PMG marketing program, Navy CEC, API Intern abroad, Hillstone, CVS retail mgmt, LA Pension Planners, Florida Financial Advisors, Sunpower sales, IBM thermal modeling; bp, Newton, Harmony past deadline; FTI, Torq, Whova already applied
- Gmail had no other apply invitations (only confirmations, job-alert marketing, a staffing-firm TPM blast)

## 1. Needs Liam (can't be automated)

- [ ] Captchas after submit: Everbridge x2 (Solutions Consultant, Associate Solutions Consultant), Niural PEO Implementation Specialist, Deploy x2 (Lever), Brain Corp x2, Datalab USA SQL Developer, Decagon, Etched x2, Fantom x3, Gecko Robotics Test Release, Humble Robotics, Illumio intern, Magnet Forensics, Mercor x2, Metalenz, Nium, Options Technology, Orbital, Skydio, Swarm Aero x2, Voleon, Vultr Logistics, Waabi, ibotta
- [ ] Chicago Trading Company: email verification code
- [ ] West Monroe: Handshake-embedded form (address and other questions)
- [ ] Ramp Solutions Consultant Post Sales (Commercial, Mid-Market): no confirmation after submit; check email or the Ramp portal before redoing
- [ ] Weave Customer Implementation Specialist: "How did you hear" dropdown has no "Other"
- [ ] Veeva Associate SWE New Grad: needs a transcript upload
- [ ] ZettaSquared: wants a cover letter
- [ ] FSH Technologies: asks for a "Passphrase" (from the posting?)
- [ ] Commonwealth Fusion, ServiceRocket: citizenship/visa detail questions

## 2. Ready to retry (fixes are in; one command)

35 factual-only holds plus Conagra x3 and Huron. URLs are in `data/retry_urls.txt`; the commands are in `data/retry.sh`:

    .venv/bin/python -u -m jobradar apply --limit 50 --url $(cat data/retry_urls.txt)

Covers: CoreWeave, Anduril, SpaceX x2, CrowdStrike DevOps, Pebl, Kira x3, Hive, Empire State Realty, Datalab USA, Kairos Power, GoodRx, Qualtrics x2, REGENT, Contoro, Allen Control Systems, Nasdaq, GCM Grosvenor, Compeer, ACLU, PayPal intern, RELX/LexisNexis x2, SharkNinja, Further, Secureframe, Veeva, XPENG, Conagra x3, Huron.

Also likely fixed by the Workday discipline/degree fallbacks; not yet in the retry list: Allegion, Avis Budget, Boeing, Capital One x3, Citi, HNTB, Home Depot x2, Insperity, Q2, Micron (date field), KBR AWS DevOps (role description), Quora x2 (field of study).

Next session (2026-11-30 work): run `bash data/run_next.sh`. It re-runs the fixed holds (data/code_retry.txt = Greenhouse email-code/consent/C3.ai; data/wd_retry_ids.txt = 22 Workday holds incl. the 'Sign in with email' failures; data/sap_retry_ids.txt = J.D. Power, AtriCure, AFS Data Migration), then the next 50 from the queue.
- Do in regular Chrome via Claude in Chrome (Lever/Ashby reject the automated browser): data/lever_manual.txt (11: Hive, ESRT, Datalab x2, Veeva, Contoro, Bluesight, Ramp, Bandwidth, Fantom, Multiply Labs). Liam solves the captcha.
- Open fixes: Ashby Education History; Further salary checkboxes; Workday Skills field (Baird); Workday 'How did you hear' (Nexstar); Self Identify page not advancing (Huron, Prologis); Boeing unrecognized questions; AFS Greenhouse degree dropdown empty; second app at same Workday tenant 'could not open' (Conagra x2, Home Depot).

## 3. Decisions pending

- Essay questions ("why us", "tell us about a project"): skipped for good, Liam won't do AI-written essays. Those jobs are marked dismissed in the DB.
- [ ] Ashby structured "Education History" field isn't filled (Allen Control, Pebl, Secureframe); needs code
- [ ] Location dropdowns: Kayak and OpenAI didn't match "Houston"
- Skipped on purpose: impact.com (GCP networking question), Raft (relocation), Scout AI (prompt-injection question)

## 4. Failed (tooling)

- "email field never appeared" (Workday sign-in): AVEVA, Baker Hughes, CVS, HP Inc., Highmark, NVIDIA, eBay
- "could not work out the application form URL": ASM International, C3.ai, SambaNova
- Braze: demographic terms checkbox; Saronic x2: no form fields found

## 5. Skipped and why

- Required documents: Aven (SAT/ACT report), Revley and Delta Mobile (cover letters)
- Ineligible: Cloudflare intern (not returning to school)
- Overseas: all Cencora roles
- Closed: Crowe Handshake postings x2, Kyndryl, PostHog x2, Saronic
- Unsupported sites: Lutron (iCIMS), Micron, Google, Matroid, SG Cap, MathWorks, Education Analytics (Paylocity), jobs.sap.com (Cloudflare challenge)

## Notes

- Santa Clara: BS (full name Bachelor of Science in Computer Science and Engineering, BSCSE; never "BS in Engineering"/BSE). Degree fields get just "BS". GPA 3.245: 3.25 when two decimals, 3.2 when one.
- Recruiter replies and interview contacts aren't tracked here yet; check Gmail.
