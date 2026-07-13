#!/bin/sh
# One-command setup: venv + Playwright + Chromium + preflight.
set -e
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv .venv
  else
    python3 -m venv .venv
  fi
fi

if ! .venv/bin/python -c "import playwright" >/dev/null 2>&1; then
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python .venv/bin/python playwright
  else
    .venv/bin/pip install --quiet playwright
  fi
fi
.venv/bin/python -m playwright install chromium

if [ ! -f style.local.md ]; then
  cp style.example.md style.local.md
  echo "created style.local.md from template (Claude Code fills it in on first run)"
fi

python3 preflight.py
