"""Execute approved proposals against production, one CLI call at a time.

Usage: python3 apply_writes.py --proposals output/catmemo_proposals.json \
           --receipts output/receipt_verified.json --txns output/txns.json \
           [--only-uuids u1,u2] [--dry-run]

Write authorization comes from automation_mode in config.local.json:
  report_only          - real writes disabled entirely (--dry-run still works)
  gated (default)      - requires output/APPROVED, written after the user's
                         explicit go on the proposed-actions table
  auto_high_confidence - standing approval; only confidence=="high" proposals
                         are written, everything else is left for review
  full_auto            - standing approval; high+medium written, low left

Every proposal row should carry "confidence" (high|medium|low); a missing
field defaults to "medium". Low-confidence proposals are never written in
any mode. Verified receipts (verdict=="attach") are not confidence-tiered —
the verification gate is their bar — so they attach in every mode that
writes at all. Each write goes through ramp_io's no-overwrite guard with
the freshly fetched record. Results land in output/write_results.json.
"""
import argparse
import json
import os
import sys

import ramp_io

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(SCRIPT_DIR, "output")
APPROVED_PATH = os.path.join(OUTPUT_DIR, "APPROVED")
WRITE_RESULTS_PATH = os.path.join(OUTPUT_DIR, "write_results.json")

WRITEABLE_CONFIDENCE = {
    "gated": ("high", "medium"),
    "auto_high_confidence": ("high",),
    "full_auto": ("high", "medium"),
}


def automation_mode():
    try:
        with open(ramp_io.CONFIG_PATH) as f:
            mode = json.load(f).get("automation_mode", "gated")
    except (FileNotFoundError, json.JSONDecodeError):
        return "gated"
    if mode not in ("report_only",) + tuple(WRITEABLE_CONFIDENCE):
        sys.exit(f"invalid automation_mode {mode!r} in config.local.json; "
                 "use report_only, gated, auto_high_confidence, or full_auto")
    return mode


def resolve_approval(mode, dry_run):
    if dry_run:
        return "DRY RUN ONLY - not approved"
    if mode == "report_only":
        sys.exit("automation_mode is report_only - real writes disabled; "
                 "use --dry-run, or change automation_mode in config.local.json")
    if mode == "gated":
        try:
            return open(APPROVED_PATH).read().strip()
        except FileNotFoundError:
            sys.exit(APPROVED_PATH + " not found - no explicit user approval recorded; refusing to write")
    return "standing approval: automation_mode=" + mode + " in config.local.json"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--proposals", required=True)
    ap.add_argument("--receipts")
    ap.add_argument("--txns", required=True)
    ap.add_argument("--only-uuids")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    mode = automation_mode()
    approval = resolve_approval(mode, args.dry_run)
    writeable = WRITEABLE_CONFIDENCE.get(mode, WRITEABLE_CONFIDENCE["gated"])
    print(f"automation_mode: {mode}", file=sys.stderr)

    txns = {t["uuid"]: t for t in json.load(open(args.txns))}
    proposals = json.load(open(args.proposals))
    receipts = json.load(open(args.receipts)) if args.receipts else []
    only = set(args.only_uuids.split(",")) if args.only_uuids else None

    results = []
    for p in proposals:
        uuid = p["uuid"]
        if only and uuid not in only:
            continue
        confidence = p.get("confidence", "medium")
        if confidence not in writeable:
            results.append({"uuid": uuid, "action": "edit",
                            "status": "skipped_needs_review", "confidence": confidence})
            print(results[-1], flush=True)
            continue
        current = txns[uuid]
        memo = None if (current.get("memo") or "").strip() else p.get("proposed_memo")
        option_uuid = None if current.get("category_set") else p.get("proposed_option_uuid")
        if memo is None and option_uuid is None:
            results.append({"uuid": uuid, "action": "edit", "status": "skipped_already_complete"})
            continue
        rationale = ("ramp-autofill (user-approved: " + approval + "): " + p["rationale"])[:1024]
        try:
            ramp_io.edit_txn(uuid, memo=memo, option_uuid=option_uuid,
                             rationale=rationale, dry_run=args.dry_run, current=current)
            results.append({"uuid": uuid, "action": "edit", "status": "dry_run" if args.dry_run else "ok",
                            "memo": memo, "option_uuid": option_uuid})
        except Exception as e:
            results.append({"uuid": uuid, "action": "edit", "status": "error", "error": str(e)})
        print(results[-1], flush=True)

    for r in receipts:
        uuid = r["uuid"]
        if only and uuid not in only:
            continue
        if r.get("verdict") != "attach":
            results.append({"uuid": uuid, "action": "attach", "status": "skipped_not_verified"})
            continue
        rationale = ("ramp-autofill (user-approved: " + approval + "): verified receipt - " + r["reason"])[:1024]
        try:
            ramp_io.attach_receipt(uuid, r["pdf"], rationale=rationale,
                                   dry_run=args.dry_run, current=txns[uuid])
            results.append({"uuid": uuid, "action": "attach", "status": "dry_run" if args.dry_run else "ok",
                            "pdf": r["pdf"]})
        except Exception as e:
            results.append({"uuid": uuid, "action": "attach", "status": "error", "error": str(e)})
        print(results[-1], flush=True)

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(WRITE_RESULTS_PATH, "w") as f:
        json.dump(results, f, indent=2)
    ok = sum(1 for r in results if r["status"] in ("ok", "dry_run"))
    print(f"done: {ok}/{len(results)} succeeded", file=sys.stderr)


if __name__ == "__main__":
    main()
