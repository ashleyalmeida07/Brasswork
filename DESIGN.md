# Design

## How it works
`pipeline.py` reads `applications.jsonl` line by line. A line that is not JSON, not an object, or lacks an id,
a name, a contact or a requested area goes to `rejected.csv` with the reason and the run continues. A repeated
`application_id` is rejected too. People who apply again are matched by **name + date of birth** (names are
case-folded, extra spaces and zero-width characters removed); the latest `submitted_at` is current and older ones go to
`superseded.csv`. Email is not used for matching because two children in the data share a family email.
`rules.py` checks every requested area in plain code against the export date 2026-12-01: area open, age
(from date of birth; a guardian is needed below `guardian_below`), induction (valid through 12 months after completion)
and availability (windows converted to the makerspace's time zone, at least 60 minutes of overlap; a window ending at
00:00 means midnight). Missing time zone, no windows, or a date of birth that disagrees with `stated_age` give
`unclear`, not a guess. Then each current application is drafted, the rule reasons are added to `review_reasons`,
and files are written. The review app (FastAPI + SQLite) only reads those files and writes decisions.

## What goes to the model, and why
Only the two free-text fields, `experience` and `project_idea`, plus the list of open area ids and names.
Name, email, phone, date of birth, guardian, emergency contact, availability and rule results are **not** sent: the
note only needs the text, so personal data stays local, age and gender cannot colour the tags, and rules stay in code.
Repeated sentences are removed and very long text is cut (start and end kept) before sending. Empty text is never sent.
The applicant text is placed in tags and the prompt says to treat it as data, not instructions.

Code then checks the reply: tags must be in the allowed list, each evidence quote must be an exact substring of the
field, suggested areas must be open areas, and `needs_review` must be a boolean. Failed items are removed and a
reason is added. Code also forces `needs_review` for empty text, instructions aimed at the reviewer ("pre-approved",
"ignore the rules") and very long or repeated text, so a model that is fooled cannot clear them.
If the model fails or returns bad JSON, an offline draft is used and marked `offline-fallback` and needs review.

## What the tool leaves to a person
Every decision. The draft only suggests; the app has no code path that books, declines or asks for information
by itself. Cases flagged for a person: empty or non-English text, health/money/legal/family mentions, instructions
in the text, closed or unknown areas, age failures, anything `unclear`. Whether a missing induction, a failed
availability or a declined area is acceptable is left to staff, who see the rule results next to the draft.

## What it does not handle
- Offline keywords were tuned while looking at the 30 labelled samples, so their eval score is optimistic.
- No login or roles: the app is for one computer; the staff name is typed in.
- Repeat applicants whose name or date of birth differ between submissions are not matched.
- Availability repeats weekly and uses today's UTC offsets; daylight saving changes (e.g. London in summer) are not modelled.
- Languages other than English are only flagged, not translated. Capacity limits in `areas.json` are not used.
- Drafts are not re-run from the app; re-run the pipeline. Pipeline outputs are overwritten each run, decisions are not.
