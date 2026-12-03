---
description: Guided ApplyPilot setup on your own Claude plan (no API keys)
---

You are setting up ApplyPilot for the person in this session. Work through the
steps below in order. Explain each step in one or two plain sentences before you
run anything, show the result, and stop to fix problems before moving on.

Say this first, plainly: ApplyPilot requires a paid Claude plan (Pro or Max).
Without one, no scoring, tailoring, cover letters or applying will work.

Ground rules for the whole setup:
- Do not assume anything about their machine. Check the operating system first
  and use the commands for it. Use forward slashes; they work in PowerShell,
  Git Bash and macOS shells.
- Each command may run in a fresh shell, so do not rely on an activated virtual
  environment: call the programs inside `.venv` by path, as shown below.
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
- A Claude Pro or Max plan (ask them to confirm)
- Git: `git --version`
- Python 3.11, 3.12 or 3.13:
  - Windows: `py --version`, or `python --version`. If `python` prints nothing
    or opens the Microsoft Store, Python is not installed: use the installer
    from python.org and tick "Add python.exe to PATH".
  - macOS: `python3 --version` (the version bundled with macOS is often too
    old; install from python.org or with Homebrew)
- Node.js 18 or newer: `node --version` (needed for the browser tools)
- Google Chrome
- Claude Code: `claude --version`

If something is missing, give the official install link and wait until it is
installed before continuing. A newly installed program may need the terminal
and Claude Code to be restarted before it is found.

## 2. Install ApplyPilot into a virtual environment

From the repository root. `PY` below means `.venv/Scripts/python` on Windows and
`.venv/bin/python` on macOS and Linux.

```bash
# Windows (use `python` instead of `py -3` if `py` is not available)
py -3 -m venv .venv
# macOS / Linux
python3 -m venv .venv

PY -m pip install --upgrade pip
PY -m pip install -e .
PY -m playwright install chromium
```

The last command downloads the browser used to read job postings and make PDFs.

If pip cannot install `curl_cffi` or `python-jobspy` (no prebuilt package for
this Python version or platform), say so plainly and recreate `.venv` with
Python 3.12 or 3.13.

Confirm with `.venv/Scripts/applypilot --version` (Windows) or
`.venv/bin/applypilot --version` (macOS / Linux). Every `applypilot` command in
the steps below means that program.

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

**`applypilot init` must run in a normal terminal, not inside this Claude Code
session.** It asks questions interactively and will hang or fail here. Give them
the exact lines to paste, with the real folder path filled in:

- Windows (PowerShell): `cd "<repo folder>"` then `.\.venv\Scripts\applypilot init`
- macOS / Linux (Terminal): `cd "<repo folder>"` then `./.venv/bin/applypilot init`

Tell them to have their resume ready as a plain-text `.txt` file (offer to help
make one from a PDF or Word file first). Ask them to come back when it is done.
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
4. Run `applypilot review` and ask them to read
   `~/.applypilot/review_for_ai.md` (their home folder, `.applypilot`) before
   any apply.
5. Run exactly one dry run:
   `applypilot apply --url <their URL> --limit 1 --workers 1`.
   A Chrome window opens and the form is filled, never submitted. A dry run
   never signs in or creates an account; Workday postings are always left for
   them to apply to by hand. Never add `--live`.
6. Tell them that, whenever you run `applypilot apply` for them, you will run it
   in the background, watch its output for `HUMAN REVIEW NEEDED`, and send a
   push notification naming the job and the reason so they can step in. Do that
   every time. Never try to solve or get around the check yourself.
7. Tell them that `--live` is the only way anything is ever submitted, and point
   them to the go-live steps in `QUICKSTART.md`.
