"""ApplyPilot first-time setup wizard.

Interactive flow that creates ~/.applypilot/ with:
  - resume.txt (and optionally resume.pdf)
  - profile.json
  - searches.yaml
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt

from applypilot.config import (
    APP_DIR,
    FILES_DIR,
    PROFILE_PATH,
    RESUME_PATH,
    RESUME_PDF_PATH,
    SEARCH_CONFIG_PATH,
    ensure_dirs,
)

console = Console()


# ---------------------------------------------------------------------------
# Resume
# ---------------------------------------------------------------------------

def _setup_resume() -> None:
    """Prompt for resume file and copy into APP_DIR."""
    console.print(Panel("[bold]Step 1: Resume[/bold]\nPoint to your master resume file (.txt or .pdf)."))

    while True:
        path_str = Prompt.ask("Resume file path")
        src = Path(path_str.strip().strip('"').strip("'")).expanduser().resolve()

        if not src.exists():
            console.print(f"[red]File not found:[/red] {src}")
            continue

        suffix = src.suffix.lower()
        if suffix not in (".txt", ".pdf"):
            console.print("[red]Unsupported format.[/red] Provide a .txt or .pdf file.")
            continue

        if suffix == ".txt":
            shutil.copy2(src, RESUME_PATH)
            console.print(f"[green]Copied to {RESUME_PATH}[/green]")
        elif suffix == ".pdf":
            shutil.copy2(src, RESUME_PDF_PATH)
            console.print(f"[green]Copied to {RESUME_PDF_PATH}[/green]")

            # Also ask for a plain-text version for LLM consumption
            txt_path_str = Prompt.ask(
                "Plain-text version of your resume (.txt)",
                default="",
            )
            if txt_path_str.strip():
                txt_src = Path(txt_path_str.strip().strip('"').strip("'")).expanduser().resolve()
                if txt_src.exists():
                    shutil.copy2(txt_src, RESUME_PATH)
                    console.print(f"[green]Copied to {RESUME_PATH}[/green]")
                else:
                    console.print("[yellow]File not found, skipping plain-text copy.[/yellow]")
        break


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------

def _setup_profile() -> dict:
    """Walk through profile questions and return a nested profile dict."""
    console.print(Panel("[bold]Step 2: Profile[/bold]\nTell ApplyPilot about yourself. This powers scoring, tailoring, and auto-fill."))

    profile: dict = {}

    # -- Personal --
    console.print("\n[bold cyan]Personal Information[/bold cyan]")
    profile["personal"] = {
        "full_name": Prompt.ask("Full name"),
        "email": Prompt.ask("Email address"),
        "phone": Prompt.ask("Phone number", default=""),
        "city": Prompt.ask("City"),
        "province_state": Prompt.ask("State or province", default=""),
        "postal_code": Prompt.ask("Postal / ZIP code", default=""),
        "address": Prompt.ask("Street address", default=""),
        "country": Prompt.ask("Country"),
        "linkedin_url": Prompt.ask("LinkedIn URL", default=""),
        "password": Prompt.ask("Job site password (used for login walls during auto-apply)", password=True, default=""),
    }

    full_name = profile["personal"]["full_name"].split()
    profile["personal"]["preferred_name"] = Prompt.ask("Preferred first name",
                                                       default=full_name[0] if full_name else "")

    # -- Work Authorization --
    console.print("\n[bold cyan]Work Authorization[/bold cyan]")
    profile["work_authorization"] = {
        "legally_authorized_to_work": "Yes" if Confirm.ask(
            "Are you legally authorized to work in your target country?") else "No",
        "require_sponsorship": "Yes" if Confirm.ask("Will you now or in the future need sponsorship?") else "No",
    }

    # -- Compensation --
    console.print("\n[bold cyan]Compensation[/bold cyan]")
    console.print("[dim]All optional: press Enter to skip. Without a target, forms get \"Negotiable\" "
                  "or the middle of the posted range.[/dim]")
    target_base = Prompt.ask("Target base salary (yearly number)", default="").strip()
    target_ote = Prompt.ask("Target OTE, total on-target earnings (yearly number)", default="").strip()
    floor_base = Prompt.ask("Lowest base you would accept (skips postings that top out below it)", default="").strip()
    profile["compensation"] = {
        "target_base": target_base,
        "target_ote": target_ote,
        "floor_base": floor_base,
        "salary_expectation": target_base,
        "salary_currency": Prompt.ask("Currency", default="USD"),
    }

    # -- Experience --
    console.print("\n[bold cyan]Experience[/bold cyan]")
    profile["experience"] = {
        "years_of_experience_total": Prompt.ask("Years of professional experience", default=""),
        "education_level": Prompt.ask("Highest education (e.g. Bachelor's, Master's, PhD, Self-taught)", default=""),
        "current_job_title": Prompt.ask("Current/most recent job title", default=""),
        "target_role": Prompt.ask("Role you are looking for (e.g. Product Designer)", default=""),
    }

    # -- Skills Boundary --
    console.print("\n[bold cyan]Skills[/bold cyan] (comma-separated; only skills you really have)")
    core = Prompt.ask("Core skills (e.g. UX Research, Negotiation)", default="")
    tools = Prompt.ask("Tools & software (e.g. Figma, Salesforce)", default="")
    spoken = Prompt.ask("Languages you speak", default="English")
    profile["skills_boundary"] = {
        key: [v.strip() for v in value.split(",") if v.strip()]
        for key, value in (("skills", core), ("tools", tools), ("languages", spoken))
    }

    # -- Resume Facts (preserved truths for tailoring) --
    console.print("\n[bold cyan]Resume Facts[/bold cyan]")
    console.print("[dim]These are preserved exactly during resume tailoring — the AI will never change them.[/dim]")
    companies = Prompt.ask("Companies to always keep (comma-separated)", default="")
    projects = Prompt.ask("Projects to always keep (comma-separated)", default="")
    school = Prompt.ask("School name(s) to preserve", default="")
    metrics = Prompt.ask("Real metrics to preserve (e.g. '99.9% uptime, 50k users')", default="")
    profile["resume_facts"] = {
        "preserved_companies": [s.strip() for s in companies.split(",") if s.strip()],
        "preserved_projects": [s.strip() for s in projects.split(",") if s.strip()],
        "preserved_school": school.strip(),
        "real_metrics": [s.strip() for s in metrics.split(",") if s.strip()],
    }

    # -- EEO Voluntary --
    profile["eeo_voluntary"] = _ask_demographics()

    # -- Availability --
    profile["availability"] = {
        "earliest_start_date": Prompt.ask("Earliest start date", default="Immediately"),
    }

    # Save
    PROFILE_PATH.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
    console.print(f"\n[green]Profile saved to {PROFILE_PATH}[/green]")
    return profile


def _ask_demographics() -> dict:
    """The user's own answers to the demographic questions on application forms."""
    console.print("\n[bold cyan]Demographic questions[/bold cyan]")
    console.print("[dim]Forms ask these. Type your true answer, which is what gets sent. "
                  "Press Enter to leave one blank.[/dim]")
    return {
        key: Prompt.ask(question, default="").strip()
        for key, question in (
            ("gender", "Gender"),
            ("race_ethnicity", "Race/ethnicity"),
            ("hispanic_latino", "Hispanic or Latino? (Yes/No)"),
            ("veteran_status", "Veteran status (e.g. I am not a protected veteran)"),
            ("disability_status", "Disability status (e.g. No, I do not have a disability)"),
        )
    }


# ---------------------------------------------------------------------------
# Search config
# ---------------------------------------------------------------------------

def _setup_searches() -> None:
    """Generate a searches.yaml from user input."""
    console.print(Panel("[bold]Step 3: Job Search Config[/bold]\nDefine what you're looking for."))

    location = Prompt.ask("Target location (e.g. 'Remote', 'Canada', 'New York, NY')", default="Remote")
    distance_str = Prompt.ask("Search radius in miles (0 for remote-only)", default="0")
    try:
        distance = int(distance_str)
    except ValueError:
        distance = 0

    roles_raw = Prompt.ask(
        "Target job titles (comma-separated, e.g. 'Backend Engineer, Full Stack Developer')"
    )
    roles = [r.strip() for r in roles_raw.split(",") if r.strip()]

    if not roles:
        console.print("[yellow]No roles provided. Using a default set.[/yellow]")
        roles = ["Software Engineer"]

    # Build YAML content
    lines = [
        "# ApplyPilot search configuration",
        "# Edit this file to refine your job search queries.",
        "",
        "defaults:",
        f'  location: "{location}"',
        f"  distance: {distance}",
        "  hours_old: 72",
        "  results_per_site: 50",
        "",
        "locations:",
        f'  - location: "{location}"',
        f"    remote: {str(distance == 0).lower()}",
        "",
        "queries:",
    ]
    for i, role in enumerate(roles):
        lines.append(f'  - query: "{role}"')
        lines.append(f"    tier: {min(i + 1, 3)}")

    SEARCH_CONFIG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    console.print(f"[green]Search config saved to {SEARCH_CONFIG_PATH}[/green]")


# ---------------------------------------------------------------------------
# AI Features
# ---------------------------------------------------------------------------

def _setup_ai_features() -> None:
    """AI scoring/tailoring runs on the user's Claude subscription via Claude Code."""
    console.print(Panel(
        "[bold]Step 4: AI Features[/bold]\n"
        "Scoring, resume tailoring and cover letters run through Claude Code on\n"
        "your own Claude subscription. No API keys are needed or asked for."
    ))
    from applypilot.claude_code import auth_status, auth_vars_present

    if not shutil.which("claude"):
        console.print(
            "[yellow]Claude Code CLI not found.[/yellow] Install it from "
            "[bold]https://claude.ai/code[/bold], run [bold]claude[/bold] once and sign in."
        )
        return
    status = auth_status()
    plan = status.get("subscriptionType") or status.get("planTier")
    if status.get("loggedIn") and status.get("authMethod") == "claude.ai" and plan:
        console.print(f"[green]Claude Code is logged in on your {plan} plan.[/green]")
    else:
        console.print("[yellow]Claude Code is not logged in on a Claude subscription.[/yellow] "
                      "Run [bold]claude[/bold] and sign in with your Claude account.")
    leaked = auth_vars_present()
    if leaked:
        console.print(f"[yellow]{', '.join(leaked)} is set in your shell.[/yellow] ApplyPilot removes it "
                      "from every Claude call, but unset it so nothing bills an API account.")


# ---------------------------------------------------------------------------
# Auto-Apply
# ---------------------------------------------------------------------------

def _setup_auto_apply() -> None:
    """Configure autonomous job application (requires Claude Code CLI)."""
    console.print(Panel(
        "[bold]Step 5: Auto-Apply (optional)[/bold]\n"
        "ApplyPilot can autonomously fill and submit job applications\n"
        "using Claude Code as the browser agent."
    ))

    if not Confirm.ask("Enable autonomous job applications?", default=True):
        console.print("[dim]You can apply manually using the tailored resumes ApplyPilot generates.[/dim]")
        return

    # Check for Claude Code CLI
    if shutil.which("claude"):
        console.print("[green]Claude Code CLI detected.[/green]")
    else:
        console.print(
            "[yellow]Claude Code CLI not found on PATH.[/yellow]\n"
            "Install it from: [bold]https://claude.ai/code[/bold]\n"
            "Auto-apply won't work until Claude Code is installed."
        )


# ---------------------------------------------------------------------------
# Optional documents
# ---------------------------------------------------------------------------

_OPTIONAL_FILE_KEYS = [
    ("profile_photo",  "Profile photo / headshot", [".jpg", ".jpeg", ".png", ".webp"]),
    ("id_document",    "Government-issued ID scan", [".pdf", ".jpg", ".jpeg", ".png"]),
    ("passport",       "Passport scan",             [".pdf", ".jpg", ".jpeg", ".png"]),
]


def _setup_optional_files(profile: dict) -> None:
    """Optionally copy documents into ~/.applypilot/files/ and record paths in profile."""
    console.print(Panel(
        "[bold]Step 6: Optional Documents (skip if not needed)[/bold]\n"
        "Profile photo, ID, passport, certificates — some applications ask for these.\n"
        "Files are copied to [cyan]~/.applypilot/files/[/cyan] for use by the apply agent."
    ))

    if not Confirm.ask("Do you have any optional documents to add?", default=False):
        console.print("[dim]Skipped. Add files to ~/.applypilot/files/ and update profile.json later.[/dim]")
        return

    files: dict[str, str] = profile.get("files", {})
    FILES_DIR.mkdir(parents=True, exist_ok=True)

    # Known file types
    for key, label, allowed_exts in _OPTIONAL_FILE_KEYS:
        if not Confirm.ask(f"Add {label}?", default=False):
            continue
        while True:
            path_str = Prompt.ask(f"{label} file path")
            src = Path(path_str.strip().strip('"').strip("'")).expanduser().resolve()
            if not src.exists():
                console.print(f"[red]File not found:[/red] {src}")
                continue
            if src.suffix.lower() not in allowed_exts:
                console.print(f"[red]Unsupported format.[/red] Use one of: {', '.join(allowed_exts)}")
                continue
            dest = FILES_DIR / f"{key}{src.suffix.lower()}"
            shutil.copy2(src, dest)
            files[key] = f"~/.applypilot/files/{dest.name}"
            console.print(f"[green]Copied to {dest}[/green]")
            break

    # Free-form: certificates / other documents
    while Confirm.ask("Add another document (certificate, portfolio, etc.)?", default=False):
        doc_label = Prompt.ask("Short label for this document (e.g. 'aws_cert', 'portfolio')")
        key = doc_label.strip().lower().replace(" ", "_")
        while True:
            path_str = Prompt.ask("File path")
            src = Path(path_str.strip().strip('"').strip("'")).expanduser().resolve()
            if not src.exists():
                console.print(f"[red]File not found:[/red] {src}")
                continue
            dest = FILES_DIR / f"{key}{src.suffix.lower()}"
            shutil.copy2(src, dest)
            files[key] = f"~/.applypilot/files/{dest.name}"
            console.print(f"[green]Copied to {dest}[/green]")
            break

    if files:
        profile["files"] = files
        PROFILE_PATH.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
        console.print("[green]Document paths saved to profile.json[/green]")


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------

def run_wizard() -> None:
    """Run the full interactive setup wizard."""
    console.print()
    console.print(
        Panel.fit(
            "[bold green]ApplyPilot Setup Wizard[/bold green]\n\n"
            "This will create your configuration at:\n"
            f"  [cyan]{APP_DIR}[/cyan]\n\n"
            "You can re-run this anytime with [bold]applypilot init[/bold].",
            border_style="green",
        )
    )

    ensure_dirs()
    console.print(f"[dim]Created {APP_DIR}[/dim]\n")

    # Step 1: Resume
    _setup_resume()
    console.print()

    # Step 2: Profile
    profile = _setup_profile()
    console.print()

    # Step 3: Search config
    _setup_searches()
    console.print()

    # Step 4: AI features (optional LLM)
    _setup_ai_features()
    console.print()

    # Step 5: Auto-apply (Claude Code detection)
    _setup_auto_apply()
    console.print()

    # Step 6: Optional documents (profile photo, ID, certs)
    _setup_optional_files(profile)
    console.print()

    # Done — show tier status
    from applypilot.config import get_tier, TIER_LABELS, TIER_COMMANDS

    tier = get_tier()

    tier_lines: list[str] = []
    for t in range(1, 4):
        label = TIER_LABELS[t]
        cmds = ", ".join(f"[bold]{c}[/bold]" for c in TIER_COMMANDS[t])
        if t <= tier:
            tier_lines.append(f"  [green]✓ Tier {t} — {label}[/green]  ({cmds})")
        elif t == tier + 1:
            tier_lines.append(f"  [yellow]→ Tier {t} — {label}[/yellow]  ({cmds})")
        else:
            tier_lines.append(f"  [dim]✗ Tier {t} — {label}  ({cmds})[/dim]")

    unlock_hint = ""
    if tier == 1:
        unlock_hint = "\n[dim]To unlock Tier 2: install Claude Code and sign in with your Claude account.[/dim]"
    elif tier == 2:
        unlock_hint = "\n[dim]To unlock Tier 3: install Claude Code CLI + Chrome.[/dim]"

    console.print(
        Panel.fit(
            "[bold green]Setup complete![/bold green]\n\n"
            f"[bold]Your tier: Tier {tier} — {TIER_LABELS[tier]}[/bold]\n\n"
            + "\n".join(tier_lines)
            + unlock_hint,
            border_style="green",
        )
    )
