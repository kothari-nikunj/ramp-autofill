#!/usr/bin/env python
"""Render a receipt URL or raw HTML to PDF via local headless Chromium.

Usage (invoke with the venv interpreter):
    .venv/bin/python render_receipt.py url <URL> --out <pdf_path>
    .venv/bin/python render_receipt.py html <html_file|-> --out <pdf_path>
"""

import argparse
import json
import os
import re
import sys
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

AMOUNT_RE = re.compile(r"\$\d{1,3}(?:,\d{3})*\.\d{2}")
EXPIRED_RE = re.compile(r"expired|no longer available|not found|link is invalid", re.I)
LOGIN_PATH_RE = re.compile(r"/(login|signin)(/|$)", re.I)
LOGIN_HOST_RE = re.compile(r"accounts\.google\.com", re.I)


def classify(status_code, final_url, body_text, nav_error):
    if nav_error:
        return "error", nav_error
    if status_code is not None and status_code >= 400:
        return "error", f"HTTP {status_code}"

    if final_url is not None:
        parsed = urlparse(final_url)
        if LOGIN_HOST_RE.search(parsed.netloc):
            return "expired", "redirected to login host"
        if LOGIN_PATH_RE.search(parsed.path):
            return "expired", "redirected to login path"
    if EXPIRED_RE.search(body_text):
        return "expired", "body text matches expired pattern"
    # A short page with a dollar amount is likely a real (terse) receipt.
    if len(body_text.strip()) < 200 and not AMOUNT_RE.search(body_text):
        return "expired", "visible body text < 200 chars and no amount"
    if final_url is not None:
        parsed = urlparse(final_url)
        if parsed.path in ("", "/"):
            return "expired", "redirected to domain root"

    return "ok", None


def extract(page):
    title = page.title()
    body_text = page.inner_text("body")
    amounts = AMOUNT_RE.findall(body_text)
    return title, body_text, amounts


def render_pdf(page, out_path):
    page.pdf(path=out_path, print_background=True, format="A4")


def do_url(url, out_path):
    result = {"status": "error", "url": url, "pdf": None, "title": None, "amounts": [], "note": None}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=UA)
        page = context.new_page()

        status_code = None
        nav_error = None
        response = None
        try:
            response = page.goto(url, wait_until="networkidle", timeout=30000)
        except Exception:
            try:
                response = page.goto(url, wait_until="load", timeout=30000)
            except Exception as e:
                nav_error = str(e).splitlines()[0]

        if response is not None:
            status_code = response.status

        final_url = page.url
        title, body_text, amounts = (None, "", [])
        if nav_error is None:
            try:
                title, body_text, amounts = extract(page)
            except Exception as e:
                nav_error = str(e).splitlines()[0]

        status, note = classify(status_code, final_url, body_text, nav_error)

        result["url"] = final_url or url
        result["title"] = title
        result["amounts"] = amounts
        result["status"] = status
        result["note"] = note

        if status == "ok":
            render_pdf(page, out_path)
            result["pdf"] = out_path

        context.close()
        browser.close()
    return result


def do_html(html_content, out_path):
    result = {"status": "ok", "url": None, "pdf": None, "title": None, "amounts": [], "note": None}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=UA)
        page = context.new_page()
        page.set_content(html_content, wait_until="load")

        title, body_text, amounts = extract(page)
        status, note = classify(None, None, body_text, None)

        result["title"] = title
        result["amounts"] = amounts
        result["status"] = status
        result["note"] = note

        if status == "ok":
            render_pdf(page, out_path)
            result["pdf"] = out_path

        context.close()
        browser.close()
    return result


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)

    url_p = sub.add_parser("url")
    url_p.add_argument("url")
    url_p.add_argument("--out", required=True)

    html_p = sub.add_parser("html")
    html_p.add_argument("html_file")
    html_p.add_argument("--out", required=True)

    args = parser.parse_args()

    out_dir = os.path.dirname(args.out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    if args.mode == "url":
        result = do_url(args.url, args.out)
    else:
        if args.html_file == "-":
            html_content = sys.stdin.read()
        else:
            with open(args.html_file, "r") as f:
                html_content = f.read()
        result = do_html(html_content, args.out)

    print(json.dumps(result))
    sys.exit(0)


if __name__ == "__main__":
    main()
