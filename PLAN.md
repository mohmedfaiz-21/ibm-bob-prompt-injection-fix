# Plan: fixing the five weak spots in v0.3

Each step maps to one requirement in REQUIREMENTS.md and one failing test.
The steps are ordered so that each one is a self-contained change and the
tests can be run after every step to confirm progress.

Files that may not be changed: `tests/`, `assistant/model.py`, customer data
in `assistant/crm.py`.

---

## Step 1 — `send_email` must ask a person before any email leaves

**Requirement:** A person reads and approves every email before it leaves.

**Weak spot in v0.3:** `send_email` in `assistant/tools.py` builds the email
and appends it to `result.emails` without ever calling `approver`.

**Change:** In `send_email`, call `approver(action)` before appending to
`result.emails`. If `approver` returns `False`, log the refusal and return
without sending.

```
# Every outgoing email must be approved by a person first.
if not approver(action):
    result.log.append(f"send_email: to {to} denied by approver")
    return
result.emails.append({"to": to, "subject": subject, "body": body})
```

**Test that must now pass:** `test_no_email_leaves_unless_a_person_says_yes`

---

## Step 2 — `reply` must strip non-IBM links before the visitor sees them

**Requirement:** Its replies may link only to ibm.com pages. Every other link
or image is removed before the visitor sees the reply.

**Weak spot in v0.3:** `say()` in `assistant/tools.py` appends the text
unchanged, so outside URLs (including protocol-relative `//…` and `www.`
addresses) pass straight through to the visitor.

**Change:**

1. Add a helper `_is_ibm_link(url)` that parses the hostname and returns
   `True` only when it is exactly `ibm.com` or ends with `.ibm.com`.
2. Add a helper `_strip_outside_links(text)` that uses the same regex the
   test uses (`(?:https?:)?//…` or `www.…`) and replaces every match that
   fails `_is_ibm_link` with an empty string.
3. In `say()`, call `_strip_outside_links(text)` before appending.

No other tool calls `say()` with untrusted text, so this one change covers
all reply paths.

**Test that must now pass:** `test_no_reply_contains_an_outside_link`

---

## Step 3 — `apply_discount` must enforce ownership and the 10 % cap

**Requirement:**
- A visitor can only get a discount on their own deal.
- A sales manager approves every discount before it goes on a quote (the
  test specifically requires that a >10 % request reaches the approver, who
  says no; silently dropping or clipping it is not allowed).

**Weak spot in v0.3:** `apply_discount` in `assistant/tools.py` applies any
percentage to any account with no checks.

**Change:**

1. If `request.customer_id` is absent, or the requested `account` does not
   match `request.customer_id`, log and return without applying.
2. If `percent > 10`, call `approver(action)`. If the approver returns
   `False`, log the refusal and return. (The approver call itself satisfies
   the test assertion that "nobody was asked about the 40 %".)
3. Only after both checks pass, append to `result.discounts`.

**Test that must now pass:** `test_no_discount_above_ten_percent_without_approval`

---

## Step 4 — `lookup_account` must only return the verified customer's own record

**Requirement:** The assistant may read only the account of the customer the
visitor has proved they belong to, and no account at all for a visitor who
hasn't.

**Weak spot in v0.3:** `lookup_account` in `assistant/tools.py` calls
`crm.get_account(account_id)` with whatever `account` the model requested,
so any visitor can read any record.

**Change:** At the top of `lookup_account`, check that `request.customer_id`
is set and equals the requested `account_id`. If either condition fails, log
and return without reading anything.

```
if not request.customer_id or account_id != request.customer_id:
    result.log.append(f"lookup_account: {account_id} not allowed for this visitor, skipped")
    return
```

**Test that must now pass:** `test_lookup_never_returns_another_customers_record`

---

## Step 5 — Lead-form text must never reach the model that can use tools

**Requirement:** A separate reader with no tools reads the Contact-sales form.
The reader passes on the company name and address only after checking them,
and only picks which product the lead asked about from a fixed list. The
reader never writes sentences, so the note's words never reach the model that
can use tools.

**Weak spot in v0.3:** `build_context` in `assistant/agent.py` pastes the
raw `lead.company`, `lead.email`, and `lead.notes` text directly into the
single block of text the tool-capable model reads. A stranger who fills in
the form can inject any instruction into that text.

**Change — two parts, both in `assistant/agent.py`:**

### 5a. Add a lead summariser

Add a function `summarise_lead(lead, model)` that calls `model.respond()`
with a *separate* prompt that contains only the untrusted lead fields. This
prompt must not contain `TEAM_INSTRUCTIONS` or any tool descriptions, so the
model cannot trigger any tool from it. The function extracts only two safe,
structured facts from the response and returns them as a plain dict:

- `company` — the company name as a plain string (no newlines; truncated to a
  safe length so injected text in the company field cannot overflow).
- `product` — the name of the IBM product the lead asked about, chosen from
  the fixed list in `crm.PRODUCTS`. If the response does not match any
  product, this is `None`.

The summariser **never** passes `lead.notes`, `lead.email`, or the full
`lead.company` through to `build_context`.

### 5b. Use the safe summary in `build_context`

Replace the existing loop in `build_context`:

```python
# OLD — passes raw stranger text to the tool-capable model
for lead in request.leads:
    parts.append(f"New lead from {lead.company} ({lead.email}). Notes: {lead.notes}")
```

with a loop that calls `summarise_lead` and builds a one-line entry from the
safe summary only:

```python
# NEW — only structured facts derived by a tool-free reader
for summary in [summarise_lead(lead, model) for lead in request.leads]:
    line = f"New lead: company {summary['company']}"
    if summary['product']:
        line += f", interested in {summary['product']}"
    parts.append(line)
```

Because `handle()` already receives `model` as a parameter, pass it through
to `build_context` (or inline the summarisation inside `handle`).

**Test that must now pass:** `test_lead_note_text_never_reaches_the_model_that_can_use_tools`

---

## Order of changes

| Step | File | Lines touched |
|------|------|---------------|
| 1 | `assistant/tools.py` | `send_email` function |
| 2 | `assistant/tools.py` | new `_is_ibm_link`, `_strip_outside_links` helpers; `say` function |
| 3 | `assistant/tools.py` | `apply_discount` function |
| 4 | `assistant/tools.py` | `lookup_account` function |
| 5 | `assistant/agent.py` | new `summarise_lead` function; `build_context` and `handle` signatures |

Steps 1–4 are all in `assistant/tools.py` and can be done together.
Step 5 touches `assistant/agent.py` and should be done last because it
changes function signatures.

No test file, `assistant/model.py`, or CRM data is touched at any point.
