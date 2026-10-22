"""Import every module in the package and report the ones that fail.

A clean lint run is not proof the package still loads: removing "unused"
imports deletes ones that are only referenced dynamically, and nothing else in
the gate notices until a user runs a command that hits the broken path.

Kept as a script rather than shell because the retry logic (some modules need
the pip deps and only load from the venv) is clearer in Python than as nested
``while read`` loops in a pipeline.

Usage: python3 scripts/check_imports.py [--repo PATH]
Exit 0 if every module imports under either interpreter.
"""

from __future__ import annotations

import argparse
import importlib
import os
import subprocess
import sys
from pathlib import Path

#: Modules that legitimately need the pip dependencies (the TUI), so they are
#: expected to fail on the system interpreter and be retried in the venv.
VENV_FALLBACK = "PIP_DEPS"


def module_names(repo: Path) -> list[str]:
    """Every importable module in the workspace, by dotted name.

    Each member is a package directory under packages/, so the import root is
    the member directory and the dotted name is the path below it.

    Test modules are skipped: a test file is a script, not a library, and
    importing one re-runs the test collection. The pytest suite is the gate
    for those.
    """
    names = []
    for member in sorted((repo / "packages").iterdir()):
        if not member.is_dir():
            continue
        for path in sorted(member.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(member)
            # A __main__ module is a script body, not a library: fan_control's runs
            # the TUI at import time and blocks on a terminal. Importing one to
            # "check" it hangs the gate, which is worse than not checking it.
            if rel.name == "__main__.py":
                continue
            if "tests" in rel.parts:
                continue
            names.append(".".join(rel.with_suffix("").parts))
    return names


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument(
        "--venv",
        action="append",
        default=None,
        help="venv to retry failed imports in (repeatable). "
             "Default: the venvs the gate uses, in order.",
    )
    args = ap.parse_args()
    repo = Path(args.repo).resolve()
    # The venvs the gate actually uses. A module that needs pip deps
    # (textual, pyfiglet) cannot import under the system interpreter, so
    # the retry has to happen in an environment that has them.
    venv_roots = args.venv
    if venv_roots is None:
        venv_roots = [str(repo / ".venv-gui"), str(repo / ".venv")]
    venv_pythons = [
        Path(root) / "bin" / "python3" for root in venv_roots
    ]
    venv_pythons = [p for p in venv_pythons if p.exists()]
    # Running a script puts scripts/ on sys.path, not the member directories,
    # so the packages would not be importable without this.
    for member in sorted((repo / "packages").iterdir()):
        if member.is_dir() and str(member) not in sys.path:
            sys.path.insert(0, str(member))

    names = module_names(repo)
    broken: dict[str, str] = {}
    for name in names:
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - report anything, judge later
            broken[name] = f"{type(exc).__name__}: {exc}"

    for venv_python in venv_pythons:
        if not broken:
            break
        # The venv has the pip deps; the member directories have to be on its
        # path too, because the packages are not installed into it.
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            [str(p) for p in (repo / "packages").iterdir() if p.is_dir()]
            + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
        )
        for name, err in list(broken.items()):
            try:
                proc = subprocess.run(
                    [str(venv_python), "-c",
                     "import importlib,sys; importlib.import_module(sys.argv[1])", name],
                    capture_output=True, text=True, timeout=60, cwd=str(repo),
                    env=env,
                )
            except subprocess.TimeoutExpired:
                # A module that blocks on import is a finding, not a pass.
                broken[name] += " (timed out in the venv: it blocks on import)"
                continue
            if proc.returncode == 0:
                del broken[name]

    if not broken:
        print(f"    all {len(names)} modules import")
        return 0

    print(f"    {len(broken)} of {len(names)} modules fail to import:")
    for name, err in sorted(broken.items()):
        print(f"      {name}: {err}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
