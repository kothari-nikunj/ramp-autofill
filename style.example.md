# style.local.md template — copy to style.local.md and fill in.
# style.local.md is gitignored; it holds YOUR org context and taste.
# Phase -1 of SKILL.md fills most of this automatically from your own
# already-coded Ramp history, then asks you to correct it.

## Setup answers
- Receipt scope: [all transactions | only where Ramp requires a receipt]
- Overwrite policy: [fill blanks only (recommended) | may upgrade generic memos]
- Mailboxes: [which Gmail account(s) hold your receipts]
- Write gating: [pause for explicit approval before production writes (recommended)]
- Home timezone: [e.g. America/Los_Angeles — Ramp transaction_time is UTC]

## Org context
- [Company, your role, card/spend-program names worth knowing]
- Tracking category: [auto-discovered into config.local.json; note the
  display name here, and any auto-set categories to ignore (e.g. "Vendor")]

## Category rules
# Guidance for the categorization prompt, NOT a code lookup table.
# Derived from your own coded history in Phase -1; edit freely. Examples:
- [Restaurants / cafes → <your meals category>; team meals → <other category>]
- [SaaS / software → <your software category>]
- [Rideshare / parking → <your ground-transport category>]

## Memo style
# Patterns the memo prompt should imitate, derived from your history. Examples:
- [Meal with a calendar-matched person → "Coffee with <First name>"]
- [No match → bare "Coffee"/"Lunch"/"Dinner" by local time of day]
- [SaaS → "<Merchant> subscription"]

## Calendar matching quirks
- [What your 1:1 pairing titles look like, e.g. "You / X", "X <> You"]
- [Event types to skip: virtual-only, internal, commute, holds]
- [Known duplicate first names to disambiguate]

## Known merchants (context, not a lookup table)
- [Merchants a stranger couldn't identify, e.g. side-project SaaS]
