#!/usr/bin/env bash
# One gate for the whole project. Run before any commit.
#
# The previous gate list named specific files, so lint debt accumulated in
# everything it did not mention: 37 findings were sitting in the package with
# nothing checking them, including a NameError that broke a shipped entry
# point at startup. This runs the whole package every time instead.
#
# Usage: scripts/check.sh [--quick]
#   --quick   skip shellcheck and mypy (the slow, optional gates)
set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"

VENV="$REPO/.venv"
# The lint/type venv lives in a sibling checkout; override to point elsewhere.
TOOLS="${TOOLS_VENV:-/home/user/workspace/verizon-router/.venv}"
MAXLEN=110

QUICK=0
[ "${1:-}" = "--quick" ] && QUICK=1

pass=0
step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }
ok()   { printf '    \033[32mok\033[0m   %s\n' "$1"; pass=$((pass + 1)); }
fail() { printf '    \033[31mFAIL\033[0m %s\n' "$1"; exit 1; }

# ── tests ────────────────────────────────────────────────────────────────────
step "pytest"
if [ -x "$VENV/bin/pytest" ]; then
  "$VENV/bin/pytest" tests/ -q || fail "pytest"
  ok "pytest"
else
  fail "no pytest at $VENV/bin/pytest"
fi

# ── lint, whole package ──────────────────────────────────────────────────────
step "flake8 (whole package + tests)"
if [ -x "$TOOLS/bin/flake8" ]; then
  # shellcheck disable=SC2086
  "$TOOLS/bin/flake8" fan_control tests scripts --max-line-length="$MAXLEN" \
    --extend-exclude=.venv,build,dist,fanviz || fail "flake8"
  ok "flake8"
else
  printf '    \033[33mskip\033[0m flake8 (not at %s)\n' "$TOOLS/bin/flake8"
fi

# ── every module must still import ───────────────────────────────────────────
# Autoflake and unused-import removal can delete an import that is only used
# dynamically. A clean lint run is not proof the package still loads.
step "import check"
if /usr/bin/python3 scripts/check_imports.py --repo "$REPO"; then
  ok "imports"
else
  fail "some modules do not import"
fi

if [ "$QUICK" -eq 0 ]; then
  # ── types ──────────────────────────────────────────────────────────────────
  step "mypy (headless core)"
  if [ -x "$TOOLS/bin/mypy" ]; then
    # shellcheck disable=SC2086
    "$TOOLS/bin/mypy" fan_control/intent.py fan_control/states.py \
      fan_control/surface.py --ignore-missing-imports || fail "mypy"
    ok "mypy"
  else
    printf '    \033[33mskip\033[0m mypy\n'
  fi

  # ── shell ──────────────────────────────────────────────────────────────────
  step "shellcheck + bash -n"
  if command -v shellcheck >/dev/null 2>&1; then
    for s in scripts/*.sh; do
      bash -n "$s" || fail "bash -n $s"
      # shellcheck disable=SC2086
      shellcheck -S warning "$s" || fail "shellcheck $s"
    done
    ok "shell scripts"
  else
    printf '    \033[33mskip\033[0m shellcheck (not installed)\n'
  fi
fi

printf '\n\033[32mall gates passed\033[0m (%d checked)\n' "$pass"
