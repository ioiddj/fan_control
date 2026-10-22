#!/usr/bin/env python3
"""Check that the EC write path exists exactly once.

Why this is a gate
------------------
The EC cooling register is shared between fan1 and fan3, so the write path is
safety-critical: a level write of 0 stops the CPU fan (ISS-010). There used
to be **two** implementations of it —

* ``fan_control.hardware.apply_fans`` (the control surface), which wrote the
  off-fan's ``cur_state=0`` *after* the on-fan's duty, and
* the vendored ``scripts/fan_enforcer.py`` (the daemon), which refused the
  mixed posture and kept the CPU fan cooling.

Both were "correct" against their own tests, and together they meant
``fanctl apply`` with the GPU-off profile could stop the CPU fan while the
daemon that existed to prevent exactly that would not. Two copies of a
safety-critical write path is a defect that no unit test can catch, because
each copy is tested against itself — so it is checked here instead.

What must hold
--------------
1. Exactly one module writes the cooling register.
2. The compatibility script holds no logic.
3. The unit runs the package module, not a vendored copy.

Usage: scripts/check_ec_path.py [--repo DIR]
"""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path

#: The one module allowed to write the shared cooling register.
OWNER = Path("packages/fan-control/fan_control/ec.py")

#: The compatibility script that must hold no logic.
SHIM = Path("scripts/fan_enforcer.py")

#: The unit that must run the package module.
UNIT = Path("scripts/fan-enforcer.service")

#: Callables that write a file. A call to one of these, with a path that
#: mentions the register, is a write to the shared register.
WRITE_FUNCS = {"write_int", "write_text", "write_str", "_rw", "_write_int"}


def _func_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _mentions_register(node: ast.AST) -> bool:
    """True when the expression mentions the register's file name.

    The name may appear as a bare ``"cur_state"`` or inside a full sysfs path,
    so the test is a substring rather than an equality.
    """
    for sub in ast.walk(node):
        if (
            isinstance(sub, ast.Constant)
            and isinstance(sub.value, str)
            and "cur_state" in sub.value
        ):
            return True
    return False


def writes_register(path: Path) -> bool:
    """True when this file writes the shared cooling register.

    The check is on the *syntax*, not the text: a mention of ``cur_state`` in
    a docstring is documentation, and a mention in a read is a read. What
    matters is a call to a writing function with the register in the path —
    including the two-step form, where the path is bound to a name first and
    the name is then written.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return False

    tainted: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _mentions_register(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    tainted.add(target.id)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _func_name(node)
        if name not in WRITE_FUNCS and not name.endswith("write_text"):
            continue
        for arg in node.args:
            if _mentions_register(arg):
                return True
            if isinstance(arg, ast.Name) and arg.id in tainted:
                return True
    return False


def python_sources(repo: Path) -> list[Path]:
    """Every first-party Python file, tests excluded."""
    out: list[Path] = []
    for base in (repo / "packages", repo / "scripts"):
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(repo)
            parts = set(rel.parts)
            if "tests" in parts or "__pycache__" in parts:
                continue
            out.append(rel)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    args = ap.parse_args()
    repo = Path(args.repo).resolve()

    problems: list[str] = []

    # 1. Exactly one owner of the register.
    owners: list[str] = []
    for rel in python_sources(repo):
        if writes_register(repo / rel):
            owners.append(str(rel))
    if not owners:
        problems.append(
            "no module writes the cooling register at all — the write path "
            "cannot have been deleted"
        )
    for other in owners:
        if Path(other) != OWNER:
            problems.append(
                f"{other} also writes the shared cooling register; "
                f"{OWNER} must be the only implementation"
            )

    # 2. The compatibility script holds no logic.
    shim = repo / SHIM
    if not shim.is_file():
        problems.append(f"{SHIM} is missing")
    else:
        text = shim.read_text(encoding="utf-8", errors="replace")
        for marker in ("def apply_once", "def resolve_intents", "cur_state"):
            if marker in text:
                problems.append(
                    f"{SHIM} contains '{marker}' — it must delegate, not "
                    f"reimplement the write path"
                )

    # 3. The unit runs the package module.
    unit = repo / UNIT
    if not unit.is_file():
        problems.append(f"{UNIT} is missing")
    else:
        text = unit.read_text(encoding="utf-8", errors="replace")
        exec_lines = [
            line.strip() for line in text.splitlines()
            if line.strip().startswith("ExecStart=")
        ]
        if not exec_lines:
            problems.append(f"{UNIT} has no ExecStart line")
        for line in exec_lines:
            if "fan_control.enforce" not in line:
                problems.append(
                    f"{UNIT} does not run the package module: {line}"
                )
            if "fan_enforcer.py" in line:
                problems.append(
                    f"{UNIT} still runs a vendored copy of the daemon: {line}"
                )
        if not re.search(r"^Environment=FAN_DESIRED_STATE=", text, re.M):
            problems.append(
                f"{UNIT} does not pin FAN_DESIRED_STATE, so the daemon may "
                f"read a file that is not in force"
            )

    if problems:
        print("EC write path check FAILED:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print(f"one EC write path: {OWNER} (the daemon runs the package module)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
