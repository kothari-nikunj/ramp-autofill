#!/usr/bin/env python3
"""Extract receipt links from macOS iMessage chat.db (read-only)."""
import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime

CHAT_DB_PATH = os.path.expanduser("~/Library/Messages/chat.db")
APPLE_EPOCH_OFFSET = 978307200  # seconds between Unix epoch and Apple epoch (2001-01-01 UTC)

RECEIPT_DOMAINS = {
    "toasttab.com", "squareup.com", "square.link", "getsqr.co", "clover.com",
    "cash.app", "chowbus.com", "doordash.com", "flo.io", "ubr.to", "uber.com",
    "lyft.com", "resy.com", "opentable.com", "grubhub.com", "ubereats.com",
}

URL_RE = re.compile(r"https?://[^\s<>\"']+")
AMOUNT_RE = re.compile(r"\$\d[\d,]*\.?\d*")
TRAILING_PUNCT = ".,;:!?)]}'\""

START_PATTERN = b"\x01\x2b"
END_PATTERN = b"\x86\x84"


def _date_to_apple_ns(date_str, end_of_day=False):
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    if end_of_day:
        dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    dt = dt.astimezone()  # naive local datetime -> aware, DST-correct for that date
    unix_secs = dt.timestamp()
    apple_secs = unix_secs - APPLE_EPOCH_OFFSET
    return int(apple_secs * 1_000_000_000)


def _apple_ns_to_iso_local(date_ns):
    unix_secs = date_ns / 1_000_000_000 + APPLE_EPOCH_OFFSET
    return datetime.fromtimestamp(unix_secs).astimezone().isoformat()


def extract_text_from_attributed_body(blob):
    candidates = []
    search_start = 0
    n = len(blob)

    while search_start < n:
        start = blob.find(START_PATTERN, search_start)
        if start == -1:
            break
        segment_start = start + 2
        if segment_start >= n:
            break

        end = blob.find(END_PATTERN, segment_start)
        if end == -1:
            search_start = segment_start
            continue

        segment = bytearray(blob[segment_start:end])
        if segment and segment[0] == len(segment) - 1:
            del segment[0]

        try:
            s = segment.decode("utf-8")
            trimmed = s.lstrip("".join(chr(c) for c in range(0, 32)) + "\x7f")
            if trimmed:
                candidates.append(trimmed)
        except UnicodeDecodeError:
            pass

        search_start = end + 2

    if candidates:
        return max(candidates, key=len)

    start = blob.find(START_PATTERN)
    if start == -1:
        return None
    segment_start = start + 2
    end = blob.find(END_PATTERN, segment_start)
    if end == -1:
        return None
    segment = blob[segment_start:end]
    s = segment.decode("utf-8", errors="replace")
    result = s.lstrip("".join(chr(c) for c in range(0, 32)) + "\x7f")
    return result if result else None


def _extract_urls(text):
    urls = []
    for m in URL_RE.finditer(text):
        url = m.group(0).rstrip(TRAILING_PUNCT)
        if url:
            urls.append(url)
    return urls


def _domain_of(url):
    m = re.match(r"https?://([^/]+)", url)
    if not m:
        return ""
    host = m.group(1).split("@")[-1].split(":")[0].lower()
    return host


def _domain_matches_allowlist(domain):
    return any(domain == d or domain.endswith("." + d) for d in RECEIPT_DOMAINS)


def _is_receipt_url(url):
    domain = _domain_of(url)
    if _domain_matches_allowlist(domain):
        return True
    path = url.split("://", 1)[-1].split("/", 1)[-1] if "/" in url.split("://", 1)[-1] else ""
    return "receipt" in path.lower()


def _hint_around_url(text, url, max_len=40):
    # Privacy rule: never emit message text. Domain only.
    return _domain_of(url)[:max_len]


def _scan(from_date, to_date, receipt_only):
    cutoff_from = _date_to_apple_ns(from_date, end_of_day=False)
    cutoff_to = _date_to_apple_ns(to_date, end_of_day=True)

    conn = sqlite3.connect("file:" + CHAT_DB_PATH + "?mode=ro", uri=True)
    cur = conn.cursor()
    cur.execute(
        """
        SELECT m.ROWID, h.id, m.is_from_me, m.date, m.text, m.attributedBody, m.cache_roomnames
        FROM message m
        LEFT JOIN handle h ON m.handle_id = h.ROWID
        WHERE m.date >= ? AND m.date <= ?
        AND (m.text IS NOT NULL OR m.attributedBody IS NOT NULL)
        AND (m.associated_message_type IS NULL OR m.associated_message_type = 0)
        AND (m.item_type IS NULL OR m.item_type = 0)
        ORDER BY m.date ASC
        """,
        (cutoff_from, cutoff_to),
    )

    scanned = 0
    results = []

    for rowid, handle, is_from_me, date_ns, text, attributed_body, cache_roomnames in cur:
        if is_from_me == 1:
            continue
        scanned += 1

        if text and len(text) > 1:
            body = text
        elif attributed_body is not None:
            body = extract_text_from_attributed_body(attributed_body)
        else:
            body = None

        if not body:
            continue

        urls = _extract_urls(body)
        if not urls:
            continue

        if not receipt_only:
            kept_urls = urls
        else:
            kept_urls = [u for u in urls if _is_receipt_url(u)]
            if not kept_urls:
                continue

        amounts = AMOUNT_RE.findall(body)
        hint = _hint_around_url(body, kept_urls[0])

        results.append({
            "ts": _apple_ns_to_iso_local(date_ns),
            "handle": handle or "",
            "urls": kept_urls,
            "amounts": amounts,
            "hint": hint,
        })

    conn.close()
    return results, scanned


def find_receipt_messages(from_date, to_date, receipt_only=True):
    messages, _scanned = _scan(from_date, to_date, receipt_only)
    return messages


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--from", dest="from_date", required=True)
    parser.add_argument("--to", dest="to_date", required=True)
    parser.add_argument("--all-links", action="store_true")
    args = parser.parse_args()

    if not os.path.exists(CHAT_DB_PATH):
        print("chat.db unreadable (no Full Disk Access, or not macOS) — continuing Gmail-only", file=sys.stderr)
        print(json.dumps([]))
        sys.exit(0)

    try:
        messages, scanned = _scan(args.from_date, args.to_date, receipt_only=not args.all_links)
    except sqlite3.OperationalError:
        print("chat.db unreadable (no Full Disk Access, or not macOS) — continuing Gmail-only", file=sys.stderr)
        print(json.dumps([]))
        sys.exit(0)

    print(json.dumps(messages, indent=2))
    print(
        f"scanned={scanned} messages, kept={len(messages)} "
        f"{'link' if args.all_links else 'receipt'} messages",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
