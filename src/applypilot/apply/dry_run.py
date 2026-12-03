"""Rules that keep a dry run free of side effects on the employer's side.

A dry run fills the form and stops. It must not submit, create an account,
sign in, send email or change an existing application, and it reports what it
filled field by field.
"""

from __future__ import annotations

# Tools removed from the apply agent during a dry run.
BLOCKED_TOOLS = ("mcp__gmail__send_email",)

_LOGIN_START = "\n5. Login wall?"
_LOGIN_END = "\n6. Upload resume."

LOGIN_STEP = """
5. Login or account wall? (DRY RUN) Do NOT sign in, do NOT use any social or SSO login button, and do NOT
   create, register or activate an account. If the form can be filled without an account ("Apply manually",
   "Continue as guest"), do that. Otherwise write the field report, say exactly what the wall asks for, and
   output RESULT:FAILED:account_required."""

RULES = """

== DRY RUN RULES (these override every instruction above) ==
- Never click the final Submit / Send application button.
- Never create or register an account, never sign in, never reset a password.
- Never send an email. If the posting is apply-by-email only, stop with RESULT:FAILED:email_only.
- Never update, resubmit or withdraw an existing application.
- Never ask for human help to get past a login: report it instead.
- Before your RESULT line, write a field report, one line per field you saw, in this form:
  FIELD | <label> | filled, left blank or blocked | <value entered, or why not>
  Then one line: WALL | none, or what login / account / captcha wall appeared and where.
  Then one line: SALARY | <the pay question asked, or "none asked"> | <what you entered, or would answer under the SALARY rules>
- A dry run still reports what a real one would: the POSTING_LOCATION line from the live page, and a COMMITMENT line
  for every attestation, commitment and defaulted answer you filled in or would have to give.
"""


def apply_dry_run_rules(prompt: str) -> str:
    """Return the apply prompt with the login step replaced and the rules appended."""
    start = prompt.find(_LOGIN_START)
    end = prompt.find(_LOGIN_END)
    if start == -1 or end == -1 or end < start:
        raise ValueError("apply prompt has no recognisable login step; refusing to run a dry run with it")
    return prompt[:start] + LOGIN_STEP + prompt[end:] + RULES
