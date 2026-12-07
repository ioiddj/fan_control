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

# One runner for the whole suite. It has to be a venv created with
# --system-site-packages, because PyGObject/XApp/cairo are apt packages while
# pytest and the TUI deps are pip installs. Two interpreters meant two runners
# and two ways for a test to pass in CI and fail on the machine.
#
#   python3 -m venv --system-site-packages .venv-gui
#   .venv-gui/bin/pip install -e ".[dev]" pytest-asyncio
#
# DISPLAY is unset for the whole gate: conftest starts a private Xvfb so no test
# can reach the operator's session, or another agent's GUI work.
VENV="$REPO/.venv-gui"
# The lint/type venv lives in a sibling checkout; override to point elsewhere.
TOOLS="${TOOLS_VENV:-/home/user/workspace/verizon-router/.venv}"
MAXLEN=110

QUICK=0
[ "${1:-}" = "--quick" ] && QUICK=1

pass=0
step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }
ok()   { printf '    \033[32mok\033[0m   %s\n' "$1"; pass=$((pass + 1)); }
fail() { printf '    \033[31mFAIL\033[0m %s\n' "$1"; exit 1; }

# ── tests: headless suite, then GUI suite on a private Xvfb ─────────────────
# The members run in the venv that can actually run them. fan-control,
# fanviz and data-collect share the GUI venv; fanlab needs numpy/scipy/pandas
# and lives in .venv-sci (the system scipy is numpy-1.x-compiled and cannot run
# against numpy 2.x), so it is run separately, with its own interpreter.
MAIN_TESTS="packages/fan-control/tests packages/fanviz/tests packages/data-collect/tests tests"
# A venv may carry pytest as an importable module without a console script
# (pip skips installing the script when the requirement is already satisfied
# by system site-packages), so fall back to `python -m pytest` rather than
# declaring the suite unrunnable.
PYTEST=""
if [ -x "$VENV/bin/pytest" ]; then
  PYTEST=("$VENV/bin/pytest")
elif [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c "import pytest" 2>/dev/null; then
  PYTEST=("$VENV/bin/python" -m pytest)
fi
step "pytest (headless suite, no display)"
if [ ${#PYTEST[@]} -gt 0 ]; then
  env -u DISPLAY "${PYTEST[@]}" $MAIN_TESTS -q -m "not gui" \
    || fail "pytest (headless)"
  ok "pytest (headless)"
else
  fail "no pytest at $VENV/bin/pytest - see the header of this script"
fi

step "pytest (GUI suite, private Xvfb)"
if command -v Xvfb >/dev/null 2>&1; then
  env -u DISPLAY "${PYTEST[@]}" $MAIN_TESTS -q -m gui \
    || fail "pytest (gui)"
  ok "pytest (gui)"
else
  printf '    \033[33mskip\033[0m GUI suite (install xvfb)\n'
fi

# ── analysis stack, in its own venv ─────────────────────────────────────────
# The scientific dependencies live in a SEPARATE venv on purpose. The system
# scipy 1.11.4 is compiled against numpy 1.x and cannot run against the
# installed numpy 2.5.3, so analysis code must not share the GUI venv (or the
# system interpreter). If this venv is absent the analysis tests are SKIPPED
# with a visible reason rather than silently passing.
SCIVENV="$REPO/.venv-sci"
SCIPYTEST=""
if [ -x "$SCIVENV/bin/pytest" ]; then
  SCIPYTEST=("$SCIVENV/bin/pytest")
elif [ -x "$SCIVENV/bin/python" ] && "$SCIVENV/bin/python" -c "import pytest" 2>/dev/null; then
  SCIPYTEST=("$SCIVENV/bin/python" -m pytest)
fi
step "pytest (analysis stack, .venv-sci)"
if [ ${#SCIPYTEST[@]} -gt 0 ]; then
  "${SCIPYTEST[@]}" packages/fanlab/tests -q || fail "analysis pytest"
  ok "pytest (analysis)"
else
  printf '    \033[33mskip\033[0m analysis tests (%s absent; see packages/fanlab/README.md)\n' "$SCIVENV"
fi

# The notebook must execute, not merely parse. A notebook that has never run is
# not a result, and its claims are exactly the thing that goes stale silently.
step "notebook executes (packages/fanlab/fan_study.ipynb)"
if [ -x "$SCIVENV/bin/python" ] && "$SCIVENV/bin/python" -c "import nbclient" 2>/dev/null; then
  if "$SCIVENV/bin/python" scripts/run_notebook.py --no-write \
       packages/fanlab/fan_study.ipynb "$REPO" >/dev/null 2>&1; then
    ok "notebook"
  else
    fail "notebook did not execute cleanly"
  fi
else
  printf '    \033[33mskip\033[0m notebook (nbclient absent in %s)\n' "$SCIVENV"
fi

# ── lint, whole workspace ────────────────────────────────────────────────────
# A venv may carry flake8 as an importable module without a console script,
# so fall back to `python -m flake8` rather than skipping the gate.
FLAKE8=()
if [ -x "$TOOLS/bin/flake8" ]; then
  FLAKE8=("$TOOLS/bin/flake8")
elif [ -x "$TOOLS/bin/python" ] && "$TOOLS/bin/python" -c "import flake8" 2>/dev/null; then
  FLAKE8=("$TOOLS/bin/python" -m flake8)
elif command -v flake8 >/dev/null 2>&1; then
  FLAKE8=(flake8)
fi
step "flake8 (whole workspace + tests)"
if [ ${#FLAKE8[@]} -gt 0 ]; then
  # shellcheck disable=SC2086
  "${FLAKE8[@]}" packages tests scripts --max-line-length="$MAXLEN" \
    --extend-exclude=.venv,build,dist || fail "flake8"
  ok "flake8"
else
  printf '    \033[33mskip\033[0m flake8 (not at %s)\n' "$TOOLS/bin/flake8"
fi

# ── every module must still import ───────────────────────────────────────────
# Autoflake and unused-import removal can delete an import that is only used
# dynamically. A clean lint run is not proof the package still loads.
step "import check"
if /usr/bin/python3 scripts/check_imports.py --repo "$REPO" --venv "$VENV" --venv "$REPO/.venv" --venv "$SCIVENV"; then
  ok "imports"
else
  fail "some modules do not import"
fi

# ── one EC write path ────────────────────────────────────────────────────────
# The cooling register is shared between the CPU and GPU fans, so a level
# write of 0 stops the CPU fan. There used to be two implementations of that
# write path — the control surface and a vendored daemon script — and they
# disagreed. No unit test can catch that, because each copy was tested
# against itself.
step "one EC write path (no second implementation)"
if /usr/bin/python3 scripts/check_ec_path.py --repo "$REPO"; then
  ok "single EC write path"
else
  fail "the EC write path is not single"
fi

if [ "$QUICK" -eq 0 ]; then
  # ── types ──────────────────────────────────────────────────────────────────
  step "mypy (headless core)"
  if [ -x "$TOOLS/bin/mypy" ]; then
    # shellcheck disable=SC2086
    "$TOOLS/bin/mypy" packages/fan-control/fan_control/intent.py \
      packages/fan-control/fan_control/states.py \
      packages/fan-control/fan_control/surface.py --ignore-missing-imports || fail "mypy"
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
