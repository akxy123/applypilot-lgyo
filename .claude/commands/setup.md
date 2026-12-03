---
description: Guided ApplyPilot setup on your own Claude plan (no API keys)
---

You are setting up ApplyPilot for the person in this session. Work through the
steps below in order. Explain each step in one or two plain sentences before you
run anything, show the result, and stop to fix problems before moving on.

Ground rules for the whole setup:
- Ask for NO API keys of any kind (no Anthropic, OpenAI, Gemini, DeepSeek,
  CapSolver or other keys). Every AI step runs through Claude Code on the
  person's own Claude subscription. If they offer a key, tell them it is not
  needed and do not store it.
- Never print the contents of `~/.applypilot/.env`, `profile.json` or the
  resume back to the screen. Summarize instead.
- Do not submit any job application. The only apply run in this setup is a dry
  run, and never pass `--live` or `--no-hitl`.
- Ask before writing any file in `~/.applypilot/`, and show what you will write.

## 1. Prerequisites

Check each and report a short table (found / version / what to do if missing):
- Python 3.11 or newer: `python --version` (or `python3 --version`)
- Node.js 18 or newer: `node --version` (needed for the browser tools)
- Google Chrome or Chromium installed
- Claude Code: `claude --version`

If something is missing, give the official install link and wait until it is
installed before continuing.

## 2. Install ApplyPilot into a virtual environment

From the repository root:

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
# python-jobspy pins an exact numpy version that breaks pip's resolver, so it
# is installed without dependencies and its runtime dependencies are added:
python -m pip install --no-deps python-jobspy
python -m pip install beautifulsoup4 curl_cffi markdownify pydantic requests
```

If `curl_cffi` fails to install (no prebuilt wheel for this Python version or
platform), say so plainly: job-board discovery through JobSpy will not work
until it installs, but the rest of ApplyPilot will. Suggest a Python version
with a wheel (3.11 to 3.13) and retry.

Confirm with `applypilot --version`.

## 3. Claude plan login and billing safety

1. Run `claude auth status`. Confirm `loggedIn` is true, `authMethod` is
   `claude.ai` and a `subscriptionType` is shown. If not, ask them to run
   `claude` in a normal terminal and sign in with their Claude account, then
   check again.
2. Check whether `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`,
   `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`) is set in their shell,
   showing only whether it is set, never its value. If it is, explain that it
   would switch Claude Code to API billing; ApplyPilot already removes it from
   every Claude call it makes, but other tools would still use it. Offer to
   show them how to unset it for their shell and OS. Only change it if they
   agree.

## 4. Doctor

Run `applypilot doctor` and walk through anything not OK.

## 5. Profile, resume and searches

`applypilot init` is interactive, so it must run in a normal terminal, not
inside this session. Ask them to run it there and come back when it is done.
Tell them what it will ask for: their resume (text or PDF), contact details,
work authorization, pay expectations, target roles and locations. It does not
ask for any API key.

When they are back, run `applypilot doctor` again to confirm profile.json,
resume.txt and searches.yaml exist.

## 6. Skills allowlist

Explain: tailored resumes may only list skills from this list; anything else is
removed automatically. Ask them for their real skills, grouped if they like
(for example Sales, Tools, Languages). Offer to start from the skills in their
resume, but confirm every item with them. Then, with their approval, write
`~/.applypilot/skills_allowlist.json` in the format of
`src/applypilot/config/skills_allowlist.example.json`.

## 7. Red flags and salary floor

Show them the defaults in `src/applypilot/config/red_flags.example.yaml` in
plain words (postings that are skipped before any AI call, and postings kept
for manual review). Ask:
- their minimum acceptable annual pay (the salary floor; 0 to skip the rule);
- whether contract / 1099 roles should be skipped (default yes);
- any extra job titles to exclude.
With their approval, write only the changes to `~/.applypilot/red_flags.yaml`
(for example `skip: {pay_floor: {annual_minimum: 55000}}`).

## 8. Design roles (only if they apply for design roles)

Ask whether they apply for design roles (product, UX, UI, visual). If yes:
- ask for their portfolio URL (and, if it is password-protected, the password
  that forms should be given), and add them to profile.json as
  `personal.portfolio_url` / `personal.portfolio_password`;
- ask for their real case studies (title, one-line summary, optional link,
  a few keywords) and add them to profile.json as a `case_studies` list;
- turn on design support in `~/.applypilot/settings.yaml` with
  `design: {enabled: true}`, and ask which design titles and seniority levels
  to include or exclude.
Every write needs their approval.

## 9. Score threshold

Explain: every posting is scored 1 to 10, and only postings at or above the
threshold get a tailored package and can be applied to. Ask which threshold
they want (default 7; 8 is pickier and gives fewer packages) and, with their
approval, write it to `~/.applypilot/settings.yaml` as
`scoring: {min_score: 7}`, keeping any other settings already in the file.

## 10. Daily cap

Explain that ApplyPilot makes at most 15 tailored packages and 15 live
submissions per day (`llm.daily_cap` in settings.yaml), counted by their local
calendar day, so it stays within a Claude plan's usage limits, and that if
Claude reports the usage limit, ApplyPilot stops and prints when it resets.
Recommend keeping 15.

## 11. First run and one dry run

1. Run `applypilot run discover enrich score` and summarize what was found and
   scored (`applypilot status`).
2. Ask them for ONE posting URL they would like to try. Make sure it is in the
   database (if it is not, explain that it has to be discovered first, or pick
   one of today's top-scored postings with them).
3. Run `applypilot run tailor cover` so that posting has a package, then
   `applypilot check` and show its pre-submit result.
4. Run exactly one dry run: `applypilot apply --url <their URL> --limit 1`.
   This fills the form but never submits. Never add `--live`.
5. Tell them where to review the package (`~/.applypilot/presubmit_report.md`
   and the tailored resume and cover letter) and that `--live` is the only way
   anything is ever submitted.
