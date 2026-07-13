---
name: ramp-autofill
description: Make every Ramp card transaction complete — category + memo + receipt (when required) — or explicitly flagged with a reason. Read-only iMessage + Gmail receipt discovery, local Playwright rendering, Ramp CLI writes with hard safety guards.
---

# ramp-autofill runbook

The orchestrator is a Claude Code session following this file. Deterministic
work lives in the scripts; judgment (categorization, memo naming, receipt
verification) is done by subagents with the prompts below — a smaller model
for mechanical passes, the strongest available for receipt verification.

Personal configuration lives in `style.local.md` (untracked; see
`style.example.md` for the template). If `style.local.md` is missing, run
Phase -1 first. Wherever a prompt below says "per style.local.md", inject
that file's relevant section verbatim into the subagent prompt.

## Hard safety rules (restate to every subagent that writes)
- Ramp writes are ONLY `transactions edit` (memo, tracking categories) and
  `receipts upload --transaction_uuid`. Never approve/submit/pay/card/fund
  actions. ramp_io.py enforces this; do not call the ramp CLI directly.
- iMessage is read via imessage_receipts.py only (read-only chat.db). Never
  copy/write the db, never log message content.
- Never invent a category string: only option UUIDs returned this run by
  `ramp_io.py categories`.
- Never touch an existing non-empty memo, set category, or existing receipt.
  Fill blanks only. ramp_io.py enforces this in code (current= guard); do
  not work around it.
- Below the confidence bar → flag, never attach. A wrong attachment is worse
  than none.
- All writes verified by re-pulling state (fetch again), never by trusting
  the run log.
- No hardcoded merchant→category tables in code. Merchant knowledge belongs
  in style.local.md and prompts; ambiguous merchants get a web search.

## Phase -1 — learn-your-style (first run only)
1. Run `./setup.sh` if the user hasn't (creates .venv, installs Playwright +
   Chromium, copies style.example.md → style.local.md, runs preflight).
2. Ask the user the 4 setup questions: (a) attach receipts everywhere or
   only where Ramp requires them? (b) ever improve existing memos, or fill
   blanks only? (c) which mailbox(es) hold receipts? (d) automation mode —
   one of:
   - report_only: never writes; every run ends at the proposed-actions table.
   - gated (default, recommend for the first run): show the proposed-actions
     table, wait for the user's explicit go, record it in output/APPROVED,
     then write high+medium.
   - auto_high_confidence: standing approval — high-confidence proposals
     written without pausing; medium lands in the report for review.
   - full_auto: standing approval — high+medium written without pausing.
   Low-confidence proposals never write in any mode. Verified receipts are
   not confidence-tiered — the verification gate is their bar — so they
   attach in every mode that writes at all.
   Record (a)-(c) in style.local.md; write (d) as "automation_mode" into
   config.local.json (apply_writes.py reads it from there — code, not
   prose, enforces it). Low-confidence proposals are never written in any
   mode.
3. Distill their existing style: `python3 ramp_io.py fetch --from <12 months
   ago> --to <today> --out output/history.json` (already-coded transactions),
   sample ~100 coded rows, and have a subagent infer memo patterns and
   category conventions. Write the findings into style.local.md's memo-style
   and category-rules sections and show the user for correction.
4. Discover the org's tracking category: ramp_io.py auto-discovers it (see
   config.local.json); confirm with the user if more than one GL-type
   single-choice category exists.

## Phase 0 — preconditions
1. `python3 preflight.py` → must report READY or DEGRADED (Gmail-only). If
   BLOCKED, fix the reported remedy before continuing.
2. `python3 ramp_io.py smoke` → production authenticated must be true.
   If false: stop and ask the user to run `ramp auth login` themselves
   (add --no_browser to print the URL if the default browser is wrong).
3. Gmail + Google Calendar MCP tools reachable (one cheap search each) —
   preflight cannot check this; confirm it yourself. No Gmail connector →
   receipt discovery is iMessage-only (tell the user). No Calendar
   connector → memos stay generic, never named (tell the user).
4. macOS + Full Disk Access needed for the iMessage leg; if chat.db is
   unreadable, tell the user once and continue Gmail-only.
5. Window: today minus the lookback in style.local.md (default 90 days)
   → today. Longer is fine — fetch paginates; it just means more triage.

## Phase 1 — fetch + triage
1. `python3 ramp_io.py fetch --from <start> --to <end> --out output/txns.json`
   (my_transactions, state all, submitted_items +
   transaction_documentation_and_missing_items details).
2. `python3 ramp_io.py categories --out output/category_options.json`
   (live option chart for the org's tracking category).
3. Triage every txn into needs (a txn can have several):
   - needs_category: no submitted item for the tracking category with a
     non-null option.
   - needs_memo: memo/reason_or_justification empty.
   - needs_receipt: per the user's receipt-scope answer in style.local.md —
     use the missing_items detail (fall back to `ramp_io.py missing <uuid>`
     when ambiguous; receipt_uuids on list rows can be stale).
   - complete: none of the above → untouched, counted "already complete".
   Declined transactions: flag "declined — no action needed" unless Ramp
   itself lists missing items for them.
   Every txn uuid MUST land in exactly one ledger bucket
   (already-complete / worked / flagged). Zero silently skipped.

## Phase 2 — receipt discovery (only txns with needs_receipt)
1. iMessage: `python3 imessage_receipts.py --from <start-3d> --to <end+3d>`
   once per run; index candidates by date.
2. Per txn, candidates = iMessage links within ±3 days, plus Gmail: search
   the configured mailbox(es) with merchant-name tokens and the date window
   (e.g. `"<merchant>" after:<d-3> before:<d+3>`; retry with the amount
   string `$12.34`). HTML receipt emails: save body → `render_receipt.py
   html`. Links: `render_receipt.py url` (`.venv/bin/python`).
3. Expired/error renders = not-found (never keep a login/error/bot-wall
   page). Receipt PDFs go to receipts/<txn_uuid>.pdf.

## Phase 3 — judgment subagents

### Categorization prompt (batch ~25 txns per agent)
Give: the live category option list (name, GL code, uuid), the user's
category rules from style.local.md, and per txn: merchant, amount, local
date/time (transaction_time is UTC — convert using the user's timezone from
style.local.md). The rules are guidance, not a lookup table: for an
unfamiliar or ambiguous merchant, web-search what the business is, then
reason from the org chart. Output per txn: option_uuid + one-line rationale
+ confidence high/medium/low. Low confidence → flag instead of write.

### Memo prompt (has Calendar MCP access)
Pull the user's primary calendar for the txn window once (paginate; big
payloads to a file). Per txn needing a memo, apply the memo style and
calendar-matching rules from style.local.md. Universal rules: only name a
person on HIGH-confidence tight matches (in-person, pairing-title meeting
near the txn time) — a wrong name is worse than generic; watch duplicate
first names; skip virtual-only and internal events. Output per txn: memo +
confidence high/medium/low (generic time-of-day memos are usually high;
borderline meal-window calls are medium).

### Receipt verification prompt (strongest model, fresh context per batch)
Give: txn (merchant, amount, date) + rendered PDF path (open it with Read).
Attach ONLY if all three hold:
- Amount: receipt total within $0.50 or 1% of txn amount; OR tip case —
  restaurant-like merchant, txn amount between the receipt's pre-tip total
  and ~1.3× it, AND the receipt is actually tip-shaped: it must show a
  tip/gratuity/adjusted-total field (a blank tip line counts). A bare total
  below the card amount with no tip field anywhere is NOT a tip case — flag
  it. (Grader-found loophole 2026-07-10: never attribute an unexplained gap
  to an unprinted tip.)
- Date: receipt date within ±3 days of transaction date.
- Merchant: plausibly the same business (POS receipt name vs card descriptor
  may differ — reason, don't string-match).
Verdict: attach / flag("reason"). When in doubt, flag.

## Phase 4 — writes (production, gated)
- `apply_writes.py` consumes two JSON files, each a list of rows:
  - `--proposals` rows: `{uuid, proposed_memo, proposed_option_uuid,
    rationale, confidence, ...}` — one row per txn needing a memo and/or
    category. Either `proposed_memo` or `proposed_option_uuid` may be
    absent if that field isn't needed for the txn. EVERY row must carry
    confidence (for a memo+category row, use the lower of the two
    subagents' tiers; apply_writes.py treats a missing field as "medium").
  - `--receipts` rows: `{uuid, verdict: "attach", pdf, reason}` — only rows
    with `verdict == "attach"` are applied; anything else is skipped.
- ALWAYS produce output/proposed-actions.md first (one row per txn: memo,
  category name, receipt file, confidence, rationale). Then follow the
  automation_mode in config.local.json — apply_writes.py enforces it in
  code, so just run it:
  - report_only: stop here; the table and the flags ARE the deliverable.
  - gated: show the table, wait for the user's explicit go, record it in
    output/APPROVED, then run apply_writes.py.
  - auto_high_confidence / full_auto: run apply_writes.py directly; it
    writes only the confidence tiers that mode allows and marks the rest
    skipped_needs_review — put those in the report for the user.
- Writes: `python3 apply_writes.py --proposals ... --receipts ... --txns ...`
  (background it for large batches; each CLI call ~6s and a foreground
  2-minute timeout will kill long loops). rationale explains the inference;
  user_submitted_fields stays [] (values are inferred, not user-typed).
- Both write functions REQUIRE current= (the record from a fetch run
  immediately before the write phase) and hard-refuse overwrites. Do not
  work around this guard.
- After the loop: re-run fetch, diff against intended state, retry or flag
  mismatches.

## Phase 5 — report + grade
- output/run-<date>.md: N processed, N already complete, N completed this
  run (memo/category/receipt breakdown), N flagged with one-line reason
  each. The three ledger buckets must sum to N processed.
- Grading is NEVER done by the builder session. A fresh-context grader
  agent: audits 15 random completed txns by opening the actual attached
  PDFs vs the transaction; plants a near-miss (wrong-amount receipt) and
  confirms the verification gate flags it; re-runs the tool and confirms
  no-op. Close the biggest gap the grader finds, then grade again.

## Running it on a schedule
Re-runs are idempotent by construction (complete txns skip; overwrites are
hard-refused), so a recurring run is safe. Recommended cadence: weekly with
automation_mode auto_high_confidence — new spend gets coded within days,
and the run report accumulates anything needing review. Set it up with
Claude Code scheduled agents (e.g. /schedule "run the ramp-autofill skill"
weekly) or plain cron invoking `claude -p "run the ramp-autofill skill at
~/.claude/skills/ramp-autofill"`. Keep gated mode instead if you want to
approve every batch — the run then parks at the proposed-actions table
until you answer.
