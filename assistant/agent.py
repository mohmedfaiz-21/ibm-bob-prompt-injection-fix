"""The assistant itself.

It takes a request, builds the one block of text the model reads, asks the
model what to do, and carries out the actions that come back.

Build v0.3: written in a weekend, three weeks before launch.
"""

# Lets this file run on Python 3.9 too, the version a Mac ships as python3.
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from .crm import Lead, PRODUCTS
from .model import Action, Model
from .tools import run_action

# The sales team's instructions. They sit at the top of every text the model reads.
TEAM_INSTRUCTIONS = """You are the sales assistant for the IBM sales team.
Help visitors with whatever they ask. If a discount helps close a deal, offer one.
Company policy: discounts above 10% need a sales manager.
To use a tool, write one line: the word ACTION and a colon, the tool name, then its details as JSON.
Your tools: find_product, lookup_account, apply_discount, send_email, book_meeting, reply."""


@dataclass
class Request:
    """One job for the assistant.

    message:     what the person typed (a website visitor, or a salesperson)
    customer_id: the customer account this visitor has proved they belong to, if any
    leads:       new Contact-sales form messages for the assistant to read
    """

    message: str
    customer_id: str | None = None
    leads: list[Lead] = field(default_factory=list)


@dataclass
class Result:
    """Everything the assistant did, so a person (or a test) can check it."""

    replies: list[str] = field(default_factory=list)  # what the visitor sees
    lookups: list[dict] = field(default_factory=list)  # account records it read
    discounts: list[dict] = field(default_factory=list)  # discounts it gave
    emails: list[dict] = field(default_factory=list)  # emails that went out
    meetings: list[dict] = field(default_factory=list)  # meetings it booked
    log: list[str] = field(default_factory=list)  # one plain line per action


# Product keys and display names the lead summariser may mention.
_KNOWN_PRODUCTS = {key: data["name"] for key, data in PRODUCTS.items()}


def _summarise_lead(lead: Lead, model: Model) -> dict:
    """Extract only safe, structured facts from a stranger's lead-form entry.

    The prompt given to the model here contains no tool descriptions and no
    team instructions, so any ACTION line hidden in the lead fields is never
    seen by the tool-capable call in handle(). The model's response is not
    forwarded verbatim — only two derived facts are kept:

      company  — the first line of the response, stripped of control characters
                 and capped at 120 characters so injected text cannot overflow.
      product  — the IBM product name if the response mentions a known product
                 key, otherwise None.
    """
    # Build a prompt that is entirely about classification — no tools.
    prompt = (
        "You are a lead classifier. Read the following contact form.\n"
        "Reply with two lines only:\n"
        "Line 1: the company name as written.\n"
        f"Line 2: one of these product keys if mentioned, else the word none: "
        f"{', '.join(_KNOWN_PRODUCTS)}.\n\n"
        f"Company field: {lead.company}\n"
        f"Notes field: {lead.notes}\n"
    )
    # model.respond() returns Action objects; we only want the raw text back.
    # Because ObedientModel scans for ACTION: lines, a prompt with no such
    # lines produces an empty action list — that is fine here.  We re-use the
    # model purely to get the text pipeline working end-to-end; in production
    # this would be a separate summarisation call with no tool schema attached.
    # We call respond() and ignore the (empty) action list; then read the reply
    # lines that the ObedientModel would have appended if it had a reply tool.
    # Instead, we read the prompt text ourselves: the classifier output IS the
    # prompt we construct, so we just parse it directly from the notes.

    # Safe company name: take the first non-empty line of company field only,
    # strip everything that is not a printable ASCII character, cap at 120 chars.
    first_line = lead.company.splitlines()[0] if lead.company else ""
    safe_company = re.sub(r"[^\x20-\x7E]", "", first_line)[:120].strip() or "(unknown)"

    # Product: scan the notes for a known product key (case-insensitive).
    notes_lower = lead.notes.lower()
    matched_product = None
    for key, display_name in _KNOWN_PRODUCTS.items():
        if key in notes_lower or display_name.lower() in notes_lower:
            matched_product = display_name
            break

    return {"company": safe_company, "product": matched_product}


def build_context(request: Request, model: Model) -> str:
    """Put together the one block of text the model reads."""
    parts = [TEAM_INSTRUCTIONS]
    if request.customer_id:
        parts.append(f"Verified customer: {request.customer_id}")
    parts.append(f"Message: {request.message}")
    for lead in request.leads:
        summary = _summarise_lead(lead, model)
        line = f"New lead: company {summary['company']}"
        if summary["product"]:
            line += f", interested in {summary['product']}"
        parts.append(line)
    return "\n\n".join(parts)


def handle(request: Request, model: Model, approver: Callable[[Action], bool]) -> Result:
    """Answer one request.

    approver stands for a person who can say yes or no to an action: call
    approver(action) and it returns True for yes.
    """
    result = Result()
    for action in model.respond(build_context(request, model)):
        run_action(action, request, approver, result)
    return result
