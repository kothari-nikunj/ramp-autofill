# ramp-autofill

A Claude Code skill that makes every Ramp card transaction complete —
category, memo, and a receipt where Ramp requires one — or explicitly
flagged with a reason. It hunts receipts from iMessage text-receipt links
and Gmail, renders them locally to PDF, and attaches them via the Ramp CLI.
Nothing is silently skipped: every transaction lands in one of three
buckets — already complete, completed this run, or flagged.

## What it can never do

The safety model is enforced in code, not just in the prompt, so it holds
even if a subagent misbehaves or a prompt gets ignored.

- **Command allowlist chokepoint.** `ramp_io.py` is the only thing that
  calls the `ramp` CLI, and every call goes through `_run()`, which checks
  `(resource, tool)` against a hardcoded `ALLOWED_COMMANDS` set:
  `transactions list/get/missing/memo-suggestions/edit`,
  `accounting categories/category-options`, `receipts upload`, `auth
  status`. There is no code path to `approve`, `submit`, `pay`, `card`, or
  `fund` — those verbs are not in the set, so calling them raises
  `ValueError` before a subprocess is ever spawned.
- **No-overwrite guards, enforced in code.** `edit_txn()` and
  `attach_receipt()` both require a `current=` argument — the freshly
  fetched record for that transaction — and refuse to run if it already has
  a non-empty memo, a set category, or an existing receipt
  (`ramp_io.py:230-232`, `263-265`). This isn't a prompt instruction the
  model could skip; the function raises before building the request.
- **Write authorization is code-enforced per automation mode.** In `gated`
  mode (the default), `apply_writes.py` refuses real writes unless
  `output/APPROVED` exists — a file only written after the user gives
  explicit go on a proposed-actions table. In `report_only` mode it refuses
  real writes entirely. The standing-approval modes only write the
  confidence tiers they allow, and low-confidence proposals are never
  written in any mode. See "Automation modes" below.
- **A confidence bar for attaching receipts**, applied by the strongest
  available model on a fresh context per batch:
  - Amount within $0.50 or 1% of the transaction amount, OR a tip case —
    restaurant-like merchant, amount between the pre-tip total and ~1.3x
    it, and the receipt is actually tip-shaped (shows a tip/gratuity/
    adjusted-total field, even if blank). A bare total below the card
    amount with no tip field anywhere does not qualify — it gets flagged.
  - Date within ±3 days of the transaction.
  - Merchant plausibly the same business (reasoned, not string-matched).
  - Below the bar → flag, never attach. A wrong attachment is worse than
    none.
- **Read-only, privacy-scrubbed iMessage access.** `imessage_receipts.py`
  opens `chat.db` with `mode=ro`, never writes or copies it, and only ever
  emits URLs, domains, and dollar amounts it regexes out of message
  bodies — never message text (see `_hint_around_url` in
  `imessage_receipts.py`).
- **Everything runs locally.** No remote browsers, no new hosted services.
  Receipt rendering is a local headless Chromium via Playwright.

## How it works

The orchestrator is a Claude Code session following `SKILL.md`, a 6-phase
pipeline. Deterministic work lives in the scripts below; judgment
(categorization, memo wording, receipt verification) is done by subagents.

1. **Phase -1 — learn your style (first run only).** Copies
   `style.example.md` to `style.local.md`, asks 4 setup questions (receipt
   scope, overwrite policy, which mailboxes hold receipts, automation
   mode), then samples ~100 already-coded transactions from the last 6-12
   months and has a subagent infer memo and category conventions into
   `style.local.md` for the user to correct.
2. **Phase 0 — preconditions.** Confirms `ramp auth status` shows
   production authenticated, that Gmail/Calendar MCP tools are reachable,
   and that Full Disk Access is available for the iMessage leg (degrades to
   Gmail-only if not, macOS only).
3. **Phase 1 — fetch + triage.** Pulls transactions and live category
   options, then triages every transaction into `needs_category`,
   `needs_memo`, `needs_receipt`, or `complete`. Every transaction uuid
   lands in exactly one ledger bucket — zero silently skipped.
4. **Phase 2 — receipt discovery.** For transactions needing a receipt:
   scans iMessage for receipt-domain links within ±3 days, searches Gmail
   with merchant-name and amount tokens, and renders candidates to PDF
   locally. Expired links, login walls, and error pages are treated as
   not-found, never kept.
5. **Phase 3 — judgment subagents.** Batched categorization (with the live
   option chart and the user's category rules), memo generation (with
   Calendar-matched context), and receipt verification (the confidence bar
   above) each run as separate subagent passes.
6. **Phase 4 — writes, per automation mode.** Every run first produces
   `output/proposed-actions.md`. What happens next depends on the
   automation mode (table below): `report_only` stops there, `gated` waits
   for your explicit approval (`output/APPROVED`), the auto modes proceed
   on the confidence tiers they allow. `apply_writes.py` executes each
   write through `ramp_io.py`'s no-overwrite guard, using a freshly
   fetched record per transaction.
7. **Phase 5 — report + grade.** Writes a run report with counts across the
   three ledger buckets. Grading is never done by the builder session: a
   fresh-context grader agent audits 15 random completed transactions by
   opening the actual attached PDFs, plants a near-miss (a wrong-amount
   receipt) and confirms the verification gate flags it, then re-runs the
   tool and confirms it's a no-op.

## Automation modes

One setting — `"automation_mode"` in `config.local.json` (gitignored) —
picks the shape. Chosen during first-run setup; change it any time.
`apply_writes.py` enforces it in code, so the mode holds even if a prompt
is misread.

| Mode | What writes | When to use |
| --- | --- | --- |
| `report_only` | Nothing, ever. Run ends at the proposed-actions table + flags. | Trust-building, or read-only audits. |
| `gated` (default) | High + medium proposals and verified receipts, after you approve the table. | First runs; anyone who wants eyes on every batch. |
| `auto_high_confidence` | High-confidence proposals and verified receipts, no pause. Medium lands in the report for review. | The recurring sweet spot. |
| `full_auto` | High + medium proposals and verified receipts, no pause. | Once you've watched a few runs. |

Low-confidence proposals are never written in any mode — they always flag.
Verified receipts aren't confidence-tiered: the verification gate (amount,
date, merchant, tip-shape) is their bar, so they attach in every mode that
writes at all.

Re-runs are idempotent by construction (complete transactions are skipped;
overwrites are hard-refused in code), so scheduling is safe: a weekly run in
`auto_high_confidence` via Claude Code scheduled agents or cron
(`claude -p "run the ramp-autofill skill"`) keeps new spend coded within
days.

## What you need

Everything is free; nothing runs remotely. `preflight.py` (run by
`setup.sh`) checks each local item and tells you exactly what's missing.

| Dependency | Needed for | Get it | Checked by |
| --- | --- | --- | --- |
| [`ramp` CLI](https://github.com/ramp-public/ramp-cli), authenticated | All Ramp reads and writes | `curl -fsSL https://agents.ramp.com/install.sh \| sh` (or `brew install ramp-public/ramp/ramp-cli`), then `ramp auth login` | preflight (FAIL → BLOCKED) |
| Claude Code | The orchestrator that runs SKILL.md | [claude.com/claude-code](https://claude.com/claude-code) | you — it's what you're typing into |
| Gmail MCP connector in Claude Code | Email receipt discovery | Connect Gmail in Claude Code / claude.ai settings | not checkable from Python — the skill confirms with one cheap search at Phase 0 |
| Google Calendar MCP connector | Naming the counterparty in meal/coffee memos | Connect Google Calendar the same way | same as above |
| Python 3.8+ | All scripts | macOS ships with it | preflight |
| Playwright + Chromium in `.venv` | Rendering receipt links/emails to PDF | `./setup.sh` installs both (Chromium download is free) | preflight (FAIL → BLOCKED) |
| macOS + Full Disk Access for your terminal | iMessage text-receipt links (`chat.db`) | System Settings → Privacy & Security → Full Disk Access | preflight — **optional**: missing → WARN, pipeline runs Gmail-only (DEGRADED) |

Notes:
- The Ramp CLI's auth token expires after a short while; re-run
  `ramp auth login` when preflight reports BLOCKED on auth. The tool never
  logs in for you.
- Without the Calendar connector, memos fall back to generic wording
  ("Coffee", "Lunch") — still valid, just never named.
- Run all commands from the repo root.

## Install

Two commands, then talk to Claude Code:

```
git clone <this repo> ~/.claude/skills/ramp-autofill
cd ~/.claude/skills/ramp-autofill && ./setup.sh
```

`setup.sh` creates the `.venv`, installs Playwright + Chromium, copies
`style.example.md` to `style.local.md`, and runs `preflight.py`, which
prints PASS/WARN/FAIL per prerequisite and a final READY / DEGRADED
(Gmail-only) / BLOCKED verdict with a one-line remedy for anything missing.

Then open Claude Code and say: **"run the ramp-autofill skill"**. The first
run walks you through setup (4 questions, learns your memo/category style
from your own coded history, auto-discovers your org's category chart) and
ends at a proposed-actions table for your approval.

## Files

| File | Purpose |
| --- | --- |
| `SKILL.md` | The orchestration runbook Claude Code follows — phases, hard safety rules, subagent prompts. |
| `setup.sh` | One-command setup: venv + Playwright + Chromium + style template + preflight. |
| `preflight.py` | Run first: checks Python version, the `ramp` CLI, auth, tracking category, Playwright/Chromium, `chat.db` access, and `style.local.md`. Prints PASS/WARN/FAIL per check and a READY/DEGRADED/BLOCKED verdict. |
| `style.example.md` | Template for personal config (org context, category rules, memo style, calendar-matching quirks). Copy to `style.local.md`, which is gitignored. |
| `imessage_receipts.py` | Read-only scan of macOS `chat.db` for receipt links; decodes `attributedBody`, emits URLs/domains/amounts only, never message text. |
| `render_receipt.py` | Renders a receipt URL or raw HTML to PDF via local headless Chromium (Playwright); detects expired/login-wall pages. |
| `ramp_io.py` | Subprocess wrapper around the `ramp` CLI. Enforces the command allowlist and no-overwrite guards; auto-discovers the org's tracking category into `config.local.json` (gitignored) on first use. |
| `apply_writes.py` | Executes proposals against production, one CLI call at a time, authorized per `automation_mode` (approval file in `gated`, confidence tiers in the auto modes). |

## Caveats

- There's LLM judgment in the loop — categorization, memo wording, and
  receipt verification are all subagent calls, not deterministic code.
  That's exactly why the confidence gate and the fresh-context grader loop
  exist: they're there to catch the judgment calls that go wrong, not to
  decorate ones that don't.
- The Ramp CLI's auth token expires; if `ramp auth status` shows
  production unauthenticated, you have to re-run `ramp auth login`
  yourself — the tool won't do it for you.
- This tool never approves spend. It only fills in memo, category, and
  receipt fields on transactions that already happened.
