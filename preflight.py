#!/usr/bin/env python3
"""Preflight checks for ramp-autofill: PASS/WARN/FAIL per step, then a READY/DEGRADED/BLOCKED verdict."""
import os
import sqlite3
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CHAT_DB_PATH = os.path.expanduser("~/Library/Messages/chat.db")

RAMP_INSTALL_HINT = (
    "install the ramp CLI: curl -fsSL https://agents.ramp.com/install.sh | sh "
    "(or brew install ramp-public/ramp/ramp-cli) — https://github.com/ramp-public/ramp-cli"
)

blocked = False
degraded = False


def report(status, label, remedy=None):
    line = f"{status}  {label}"
    if remedy and status != "PASS":
        line += f" — {remedy}"
    print(line)


def check_python_version():
    global blocked
    if sys.version_info >= (3, 8):
        report("PASS", f"Python {sys.version_info.major}.{sys.version_info.minor}")
    else:
        report("FAIL", f"Python {sys.version_info.major}.{sys.version_info.minor}", "need Python >= 3.8")
        blocked = True


def check_dirs():
    for name in ("output", "receipts"):
        path = os.path.join(SCRIPT_DIR, name)
        existed = os.path.isdir(path)
        os.makedirs(path, exist_ok=True)
        report("PASS", f"{name}/ {'exists' if existed else 'created'}")


def check_ramp_cli():
    global blocked
    import shutil
    if shutil.which("ramp"):
        report("PASS", "ramp CLI on PATH")
    else:
        report("FAIL", "ramp CLI on PATH", RAMP_INSTALL_HINT)
        blocked = True


def check_ramp_auth():
    global blocked
    import ramp_io
    status = ramp_io.smoke()
    if status.get("production_authenticated") is True:
        report("PASS", "ramp production auth")
    else:
        report("FAIL", "ramp production auth", "run: ramp auth login")
        blocked = True


def check_tracking_category():
    global blocked
    import ramp_io
    try:
        ramp_io.get_tracking_category_uuid()
        report("PASS", "tracking category discovered")
    except RuntimeError as e:
        report("FAIL", "tracking category discovered", str(e))
        blocked = True


def check_playwright():
    global blocked
    venv_python = os.path.join(SCRIPT_DIR, ".venv", "bin", "python")
    remedy = "run: .venv/bin/python -m playwright install chromium"
    if not os.path.exists(venv_python):
        report("FAIL", "playwright / chromium", remedy)
        blocked = True
        return

    snippet = (
        "from playwright.sync_api import sync_playwright\n"
        "with sync_playwright() as p:\n"
        "    b = p.chromium.launch(headless=True)\n"
        "    b.close()\n"
    )
    try:
        proc = subprocess.run(
            [venv_python, "-c", snippet], capture_output=True, text=True, timeout=30
        )
    except subprocess.TimeoutExpired:
        report("FAIL", "playwright / chromium", remedy)
        blocked = True
        return

    if proc.returncode == 0:
        report("PASS", "playwright / chromium")
    else:
        report("FAIL", "playwright / chromium", remedy)
        blocked = True


def check_chat_db():
    global degraded
    remedy = "no Full Disk Access or non-macOS → Gmail-only (DEGRADED)"
    try:
        conn = sqlite3.connect("file:" + CHAT_DB_PATH + "?mode=ro", uri=True)
        conn.execute("SELECT count(*) FROM message")
        conn.close()
        report("PASS", "chat.db readable")
    except sqlite3.OperationalError:
        report("WARN", "chat.db readable", remedy)
        degraded = True


def check_style_local():
    path = os.path.join(SCRIPT_DIR, "style.local.md")
    if os.path.exists(path):
        report("PASS", "style.local.md exists")
    else:
        report("WARN", "style.local.md exists", "run Phase -1")


def main():
    check_python_version()
    if blocked:
        print("BLOCKED")
        sys.exit(1)

    check_dirs()

    check_ramp_cli()
    if blocked:
        print("BLOCKED")
        sys.exit(1)

    check_ramp_auth()
    if blocked:
        print("BLOCKED")
        sys.exit(1)

    check_tracking_category()
    if blocked:
        print("BLOCKED")
        sys.exit(1)

    check_playwright()
    if blocked:
        print("BLOCKED")
        sys.exit(1)

    check_chat_db()
    check_style_local()

    print("REMINDER: the orchestrator must confirm Gmail + Google Calendar MCP "
          "with one cheap search each — not checkable from this script.")

    if degraded:
        print("DEGRADED (Gmail-only)")
    else:
        print("READY")


if __name__ == "__main__":
    main()
