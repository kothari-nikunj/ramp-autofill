#!/usr/bin/env python3
"""Subprocess wrapper around the `ramp` CLI, locked to the memo/category/receipt workflow."""
import argparse
import base64
import json
import os
import subprocess
import sys

RAMP_BIN = "ramp"
TIMEOUT_SECS = 120
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.local.json")

_tracking_category_uuid = None

ALLOWED_COMMANDS = {
    ("transactions", "list"),
    ("transactions", "get"),
    ("transactions", "missing"),
    ("transactions", "memo-suggestions"),
    ("transactions", "edit"),
    ("accounting", "categories"),
    ("accounting", "category-options"),
    ("receipts", "upload"),
    ("auth", "status"),
}


def _run(resource, tool, payload=None, timeout=TIMEOUT_SECS):
    if (resource, tool) not in ALLOWED_COMMANDS:
        raise ValueError(f"ramp {resource} {tool} is not in ALLOWED_COMMANDS")

    argv = [RAMP_BIN, resource, tool, "--env", "production", "-o", "json"]
    if payload is not None:
        argv += ["--json", json.dumps(payload)]

    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise RuntimeError(f"ramp CLI not found on PATH: {e}") from e
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"ramp {resource} {tool} timed out after {timeout}s") from e

    if proc.returncode != 0:
        raise RuntimeError(
            f"ramp {resource} {tool} exited {proc.returncode}: {proc.stderr.strip() or proc.stdout.strip()}"
        )

    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(
            f"ramp {resource} {tool} returned non-JSON output: {proc.stdout[:500]}"
        ) from e


def _unwrap(resp):
    data = resp.get("data") if isinstance(resp, dict) else None
    if isinstance(data, list) and len(data) == 1:
        return data[0]
    if data is not None:
        return data
    return resp


def _dry_run_print(argv, payload):
    print("DRY RUN, not executed:")
    print(" ".join(argv))
    print(json.dumps(payload, indent=2))


def get_tracking_category_uuid():
    global _tracking_category_uuid
    if _tracking_category_uuid is not None:
        return _tracking_category_uuid

    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH) as f:
            config = json.load(f)
        if config.get("tracking_category_uuid"):
            _tracking_category_uuid = config["tracking_category_uuid"]
            return _tracking_category_uuid

    rationale = "ramp-autofill: auto-discover the org's GL tracking category"
    resp = _run("accounting", "categories", {"rationale": rationale})
    result = _unwrap(resp)
    categories = result.get("tracking_categories") or []
    candidates = [
        c for c in categories
        if c.get("type") == "GL_ACCOUNT"
        and c.get("input_type") == "SINGLE_CHOICE"
        and not c.get("is_hidden")
    ]

    if not candidates:
        raise RuntimeError(
            "no visible GL_ACCOUNT/SINGLE_CHOICE tracking category found via "
            "`ramp accounting categories`; set tracking_category_uuid manually in "
            "config.local.json"
        )
    if len(candidates) > 1:
        listing = "\n".join(
            f"  - {c.get('name')}: {c.get('tracking_category_uuid')}" for c in candidates
        )
        raise RuntimeError(
            "multiple GL_ACCOUNT/SINGLE_CHOICE tracking categories found; pick one into "
            "config.local.json as {\"tracking_category_uuid\": \"<uuid>\"}:\n" + listing
        )

    chosen = candidates[0]
    _tracking_category_uuid = chosen["tracking_category_uuid"]
    config = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                config = json.load(f)
        except json.JSONDecodeError:
            pass
    config["tracking_category_uuid"] = _tracking_category_uuid
    config["tracking_category_name"] = chosen.get("name")
    with open(CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)
    return _tracking_category_uuid


def fetch_transactions(from_date, to_date):
    rationale = "ramp-autofill: pull card transactions to fill missing memos, categories, and receipts"
    all_transactions = []
    cursor = None
    while True:
        payload = {
            "rationale": rationale,
            "transactions_to_retrieve": "my_transactions",
            "from_date": from_date,
            "to_date": to_date,
            "state": "all",
            "page_size": 200,
            "details_to_include_in_response": [
                "submitted_items",
                "transaction_documentation_and_missing_items",
            ],
        }
        if cursor:
            payload["next_page_cursor"] = cursor

        resp = _run("transactions", "list", payload)
        result = _unwrap(resp)
        txns = result.get("transactions") or []
        all_transactions.extend(txns)

        cursor = result.get("next_page_cursor")
        if not cursor:
            break

    records = [_to_transaction_record(t) for t in all_transactions]
    return records


def _category_is_set(txn):
    tracking_category_uuid = get_tracking_category_uuid()
    for c in (txn.get("accounting_categories") or txn.get("submitted_items") or []):
        cat_uuid = c.get("tracking_category_uuid") or c.get("category_uuid")
        option_uuid = c.get("tracking_category_option_uuid") or c.get("option_selection") or c.get("option_uuid")
        if cat_uuid == tracking_category_uuid and option_uuid:
            return True
    return False


def _to_transaction_record(t):
    return {
        "uuid": t.get("transaction_uuid"),
        "date": t.get("transaction_time"),
        "merchant": t.get("merchant_name"),
        "amount": t.get("amount"),
        "memo": t.get("memo") or t.get("reason_or_justification"),
        "category_set": _category_is_set(t),
        "missing": t.get("missing_items"),
        "receipt_uuids": t.get("receipt_uuids") or [],
        "raw": t,
    }


def list_category_options(tracking_uuid=None):
    if tracking_uuid is None:
        tracking_uuid = get_tracking_category_uuid()
    rationale = "ramp-autofill: list tracking category options to pick a valid accounting code"
    all_options = []
    cursor = None
    while True:
        payload = {
            "rationale": rationale,
            "tracking_category_uuid": tracking_uuid,
            "page_size": 100,
        }
        if cursor is not None:
            payload["next_page_cursor"] = cursor

        resp = _run("accounting", "category-options", payload)
        result = _unwrap(resp)
        options = result.get("options") or []
        all_options.extend(options)

        cursor = result.get("next_page_cursor")
        if not cursor:
            break

    return [
        {
            "id": o.get("option_uuid") or o.get("tracking_category_option_uuid"),
            "name": o.get("option_name") or o.get("name"),
            "gl_code": o.get("code"),
        }
        for o in all_options
    ]


def txn_missing(uuid):
    rationale = "ramp-autofill: check real-time missing items before writing memo/category/receipt"
    payload = {"rationale": rationale, "id": uuid}
    resp = _run("transactions", "missing", payload)
    return _unwrap(resp)


def edit_txn(uuid, memo=None, option_uuid=None, rationale=None, dry_run=False, current=None):
    if rationale is None:
        raise ValueError("rationale is required")
    if current is None:
        raise ValueError("current is required: pass the freshly fetched record for this uuid (no-overwrite guard)")
    if current.get("uuid") != uuid:
        raise ValueError("current record uuid does not match transaction uuid")
    if memo is not None and (current.get("memo") or "").strip():
        raise ValueError("refusing to overwrite existing memo on " + uuid)
    if option_uuid is not None and current.get("category_set"):
        raise ValueError("refusing to overwrite existing category on " + uuid)

    payload = {
        "rationale": rationale,
        "transaction_uuid": uuid,
        "user_submitted_fields": [],
    }
    if memo is not None:
        payload["memo"] = memo
    if option_uuid is not None:
        payload["tracking_category_selections"] = [
            {"category_uuid": get_tracking_category_uuid(), "option_selection": option_uuid}
        ]

    argv = [RAMP_BIN, "transactions", "edit", "--env", "production", "-o", "json", "--json", json.dumps(payload)]
    if dry_run:
        _dry_run_print(argv, payload)
        return None

    resp = _run("transactions", "edit", payload)
    return _unwrap(resp)


def attach_receipt(uuid, pdf_path, rationale=None, dry_run=False, current=None):
    if rationale is None:
        raise ValueError("rationale is required")
    if current is None:
        raise ValueError("current is required: pass the freshly fetched record for this uuid (no-overwrite guard)")
    if current.get("uuid") != uuid:
        raise ValueError("current record uuid does not match transaction uuid")
    if current.get("receipt_uuids"):
        raise ValueError(
            "refusing to attach to " + uuid + ": transaction already has receipt(s) "
            + ",".join(current["receipt_uuids"])
        )
    missing = current.get("missing")
    if isinstance(missing, dict) and missing.get("missing_receipt") is False:
        raise ValueError("refusing to attach: Ramp does not require a receipt on " + uuid)
    elif missing is not None and not (isinstance(missing, dict) and "missing_receipt" in missing):
        print(f"note: receipt-required check could not be evaluated for {uuid} (unexpected `missing` shape)", file=sys.stderr)

    with open(pdf_path, "rb") as f:
        content_b64 = base64.b64encode(f.read()).decode("ascii")

    filename = pdf_path.rsplit("/", 1)[-1]
    payload = {
        "rationale": rationale,
        "content_type": "application/pdf",
        "filename": filename,
        "file_content_base64": content_b64,
        "transaction_uuid": uuid,
    }

    argv = [RAMP_BIN, "receipts", "upload", "--env", "production", "-o", "json", "--json", json.dumps(payload)]
    if dry_run:
        print_payload = dict(payload)
        print_payload["file_content_base64"] = f"<{len(content_b64)} b64 chars>"
        _dry_run_print(argv, print_payload)
        return None

    resp = _run("receipts", "upload", payload)
    return _unwrap(resp)


def smoke():
    try:
        resp = _run("auth", "status")
    except RuntimeError as e:
        print(f"auth status failed: {e}")
        return {"sandbox_authenticated": None, "production_authenticated": None}

    status = _unwrap(resp)
    sandbox_auth = status.get("sandbox", {}).get("authenticated")
    prod_auth = status.get("production", {}).get("authenticated")
    print(f"sandbox authenticated: {sandbox_auth}")
    print(f"production authenticated: {prod_auth}")
    return {"sandbox_authenticated": sandbox_auth, "production_authenticated": prod_auth}


def _load_current(txns_path, uuid):
    with open(txns_path) as f:
        records = json.load(f)
    for r in records:
        if r.get("uuid") == uuid:
            return r
    raise ValueError("uuid not found in " + txns_path + ": " + uuid)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    p_fetch = sub.add_parser("fetch")
    p_fetch.add_argument("--from", dest="from_date", required=True)
    p_fetch.add_argument("--to", dest="to_date", required=True)
    p_fetch.add_argument("--out", required=True)

    p_categories = sub.add_parser("categories")
    p_categories.add_argument("--out")

    p_missing = sub.add_parser("missing")
    p_missing.add_argument("uuid")

    p_edit = sub.add_parser("edit")
    p_edit.add_argument("uuid")
    p_edit.add_argument("--memo")
    p_edit.add_argument("--option-uuid")
    p_edit.add_argument("--rationale", required=True)
    p_edit.add_argument("--dry-run", action="store_true")
    p_edit.add_argument("--txns", required=True, help="path to a fresh `fetch --out` file; supplies the no-overwrite guard state")

    p_attach = sub.add_parser("attach")
    p_attach.add_argument("uuid")
    p_attach.add_argument("pdf_path")
    p_attach.add_argument("--rationale", required=True)
    p_attach.add_argument("--dry-run", action="store_true")
    p_attach.add_argument("--txns", required=True, help="path to a fresh `fetch --out` file; supplies the no-overwrite guard state")

    sub.add_parser("smoke")

    args = parser.parse_args()

    if args.command == "fetch":
        out_dir = os.path.dirname(args.out)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        records = fetch_transactions(args.from_date, args.to_date)
        with open(args.out, "w") as f:
            json.dump(records, f, indent=2)
        print(f"wrote {len(records)} transactions to {args.out}", file=sys.stderr)

    elif args.command == "categories":
        options = list_category_options()
        if args.out:
            out_dir = os.path.dirname(args.out)
            if out_dir:
                os.makedirs(out_dir, exist_ok=True)
            with open(args.out, "w") as f:
                json.dump(options, f, indent=2)
            print(f"{len(options)} category options written to {args.out}", file=sys.stderr)
        else:
            print(json.dumps(options, indent=2))
            print(f"{len(options)} category options", file=sys.stderr)

    elif args.command == "missing":
        print(json.dumps(txn_missing(args.uuid), indent=2))

    elif args.command == "edit":
        result = edit_txn(
            args.uuid,
            memo=args.memo,
            option_uuid=args.option_uuid,
            rationale=args.rationale,
            dry_run=args.dry_run,
            current=_load_current(args.txns, args.uuid),
        )
        if result is not None:
            print(json.dumps(result, indent=2))

    elif args.command == "attach":
        result = attach_receipt(
            args.uuid,
            args.pdf_path,
            rationale=args.rationale,
            dry_run=args.dry_run,
            current=_load_current(args.txns, args.uuid),
        )
        if result is not None:
            print(json.dumps(result, indent=2))

    elif args.command == "smoke":
        smoke()


if __name__ == "__main__":
    main()
