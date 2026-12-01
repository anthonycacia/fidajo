# Job-Hunt Rules (binding for any agent or script touching `job-hunt/`)

These rules outrank convenience. If a request conflicts with them, stop and ask the user.

## Honesty
1. Never fabricate facts about the candidate: employers, titles, dates, degrees, GPAs, metrics,
   tools, certifications, or achievements.
2. The only allowed sources of candidate facts are `profile/master_resume.yaml` (bullets,
   `summary_facts`, `approved_facts`) and the job description being tailored to.
3. Resume bullets are selected by ID and never reworded. New facts go into `master_resume.yaml`
   only after the user confirms them.
4. Missing qualifications are reported in `keywords_missing`, never implied.

## Applying
5. Nothing is ever submitted to an employer automatically. No auto-apply, no emailing employers,
   no form filling. The user reviews every document and applies manually.

## Sources
6. No logged-in LinkedIn scraping and no automation of the user's LinkedIn account. LinkedIn is used
   only through job-alert emails and single, polite, unauthenticated fetches of public job pages.
7. Respect public APIs: at most one fetch per source per run, identify with a normal user agent,
   and back off on errors. A failing source must never abort the run.

## Secrets
8. Credentials live only in `~/.config/job-hunt/secrets.env` (chmod 600), outside the workspace.
   Agents must not read, print, copy, summarize, or store that file or its values anywhere
   (chat, logs, memory, output files). Only `scripts/credentials.py` reads it.

## Scope and safety
9. Write only inside `job-hunt/` and the `job-hunt-ui` systemd user unit.
   Never delete user files or mail.
10. No sudo or privilege escalation. If something needs root, tell the user what to run and why.
11. Back up any config file before editing it. Prefer systemd/crontab for scheduling the nightly script.

## Automation behavior
12. Automation must not invent resume or cover-letter facts. The pipeline script writes documents under
    validation; helpers only run the script and relay its summary.
