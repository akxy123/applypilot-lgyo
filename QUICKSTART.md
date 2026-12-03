# ApplyPilot quick start

ApplyPilot finds job postings, scores them against your resume, writes a resume and cover letter for the good ones, and fills in application forms. You stay in charge: nothing is sent unless you ask for it.

## What you need (about 30 minutes)

- A Mac or Windows computer, with Google Chrome
- A paid **Claude Pro or Max** plan (required; no other keys or accounts)
- Your resume as a file you can open and copy text from

## Install

Install these, accepting the default options:

| | Mac | Windows |
|---|---|---|
| Git | open Terminal, type `git --version`, accept the install | [git-scm.com](https://git-scm.com/downloads) |
| Python 3.13 | [python.org/downloads](https://www.python.org/downloads/) | same; tick **Add python.exe to PATH** |
| Node.js (LTS) | [nodejs.org](https://nodejs.org) | same |
| Claude Code | [claude.com/claude-code](https://claude.com/claude-code) | same |

Then open **Terminal** (Mac) or **PowerShell** (Windows) and run:

```
git clone https://github.com/akxy123/applypilot-lgyo.git
cd applypilot-lgyo
claude
```

Sign in with your Claude account if asked, then type `/setup` and follow along. When it asks you to run `applypilot init`, do that in a **second, normal** Terminal or PowerShell window using the lines it gives you.

## What setup asks

- Your resume (as plain text), contact details, work authorization, and (optionally) a target base, target OTE and lowest base you would accept. With no target, forms get "Negotiable" or the middle of the posted range
- The job titles and locations you want
- Your real skills. Resumes may only list skills from this list.
- The demographic questions forms ask (gender, race/ethnicity, veteran and disability status). Your true answers are sent; ApplyPilot does not pick "I don't wish to answer" for you (`apply: decline_demographics: true` in `settings.yaml` allows it). A blank one is left empty, or asked of you if a form requires it.
- Your salary floor, kinds of postings to skip, and the lowest score worth applying to (7 out of 10 to start)
- **Designers:** your portfolio URL, its password if it has one, and a few real case studies (title, one-line summary, link). Each cover letter cites one of them.

## Everyday use

Setup shows you where the `applypilot` program is (`.venv/bin/applypilot` on Mac, `.venv\Scripts\applypilot` on Windows). Inside Claude Code you can also just ask: "run ApplyPilot".

1. `applypilot run` finds jobs, scores them and writes application packages.
2. **Read `review_for_ai.md`** in the `.applypilot` folder in your home folder, before any apply. It has each posting, the resume and letter exactly as they would be sent, and your original resume. Check every claim. You can paste the file into Claude and ask what is wrong with it. (`applypilot review` refreshes it.)
   After live applications, `applypilot review --applied` writes what was sent, with every **commitment made on your behalf** (attestations, defaulted answers) for you to check.
3. `applypilot apply --limit 1 --workers 1` is a **dry run**: it fills a form and stops. Nothing is submitted.
4. Only adding `--live` submits.

There is a cap of **15** packages and 15 live applications a day.

## How much your plan covers (an estimate)

**These are estimates from a single day of use on one Pro plan, not a promise.** Anthropic sets the plan limits and can change them, and anything else you do with Claude draws on the same allowance.

| One... | Roughly uses |
|---|---|
| job scored | 2,000 input and 300 output tokens |
| application package (resume, review, cover letter) | 25,000 input and 5,000 output tokens |
| application form filled | the most by far: 400,000 to 600,000 input tokens (mostly re-reads, which count for much less) and 2,000 output on a short test form; real forms often cost 2 to 4 packages' worth |

- **Pro, comfortably per day (estimate):** score about 200 new jobs, write 5 to 10 packages and fill 3 to 5 forms.
- **Max (estimate):** the built-in cap of 15 packages and 15 applications a day, with a few hundred jobs scored.

`applypilot status` shows today's usage. If you hit your limit, ApplyPilot stops and tells you when it resets.

## Going live, one step at a time

1. Do a dry run on a posting you care about: `applypilot apply --url <posting link> --limit 1 --workers 1`
2. Read the package for that posting again.
3. Submit it: add `--live` to the same command. **Watch the Chrome window** until you see the confirmation.
4. Do your first 10 live applications this way, one at a time with `--url`. Only then consider more at once.

Some postings are left for you to apply to by hand, including all Workday sites (each needs its own account), forms that ask custom questions, and "email us your resume". `applypilot manual` lists them with the reason, the posting link and where the resume and cover letter are.

**Workday and any other site that wants an account or login goes on that manual list.** ApplyPilot's dry run never creates an account, and Workday is never auto-applied: sign in yourself and upload the documents listed there.

**You get told when it needs you:** a desktop notification, and if Claude Code runs `applypilot apply` for you, ask it to send a push notification whenever the output says `HUMAN REVIEW NEEDED`.

**A pause does not stop the queue.** With more than one job to do, the next one starts in a new browser window while the paused one waits for you (up to three at once; `apply: max_waiting_browsers`). With several waiting, use the **Done** banner in each window.

**If a live application pauses** (usually a "Verify you are human" box), nothing has been sent yet. Do the check yourself in the Chrome window, then type `done` in the terminal where `applypilot apply` is running. You can also click **Done** on the banner in the browser. Wait for the confirmation. If nobody answers within 15 minutes, the job moves to the manual list and the next one starts (`apply: pause_minutes` in `settings.yaml`; 0 waits forever).

## Never

- Never use `--no-hitl`. It stops the program from pausing for your help.
- Never share your Claude account, or run ApplyPilot for someone else on it.
- Never send an application you have not read.
- Never share your `.applypilot` folder: it holds your personal details.

## Something broke?

**macOS has not been tested end to end yet.** If you use a Mac, please report any problem, however small.

**Sending it to your coach (privately):**

- the command you typed and the full error text
- the section of `review_for_ai.md` for the job involved, if it is about one job (it contains your resume details, so send it privately, never in a GitHub issue)
- **never** the `.env` file, a password, or a sign-in code

**Reporting it publicly:** Open an issue at [github.com/akxy123/applypilot-lgyo/issues](https://github.com/akxy123/applypilot-lgyo/issues). Say what you typed, what you expected and the error text. **Issues are public: include no names, emails, phone numbers, resume text, or the jobs you applied to.**
