#!/usr/bin/env bash
# One command that says "this change is ready for a human to review".
# Agents run it before they report work as done (HS-403); CI runs the same file.
# Replace the example steps with this repository's real ones. Keep it fast and deterministic.
set -euo pipefail

cd "$(dirname "$0")/.."

step() { printf '\n== %s\n' "$*"; }

if [ -z "${SLOP2SHIP_SANDBOX:-}" ]; then  # the sandbox has no network: its image holds the packages
  step "install"
  if [ -f package-lock.json ]; then npm ci --ignore-scripts; fi
  if [ -f requirements.txt ]; then python3 -m pip install --quiet -r requirements.txt; fi
fi

step "lint"
if [ -f package.json ] && grep -q '"lint"' package.json; then npm run lint; fi

step "type check and build"
if [ -f tsconfig.json ]; then npx tsc --noEmit; fi

step "tests"
if [ -f package.json ] && grep -q '"test"' package.json; then npm test; fi
if [ -d tests ] && ls tests/test_*.py >/dev/null 2>&1; then python3 -m pytest -q; fi

step "infrastructure synth (no deploy)"
if [ -f cdk.json ]; then npx cdk synth --quiet; fi

step "done"
