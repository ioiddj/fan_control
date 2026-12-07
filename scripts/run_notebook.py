#!/usr/bin/env python3
"""Execute a notebook and fail loudly on any error.

Run in the analysis venv (`.venv-sci`). Kept as a script rather than a shell
one-liner so the gate has one obvious way to do this and so a cell that raises
cannot be mistaken for a cell that merely printed a traceback.

By default the executed notebook is written back in place. Pass ``--no-write``
to execute without changing the file — that is what the check gate uses, so a
green run never dirties the working tree with fresh cell outputs.
"""
from __future__ import annotations

import sys
from pathlib import Path

import nbformat
from nbclient import NotebookClient


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--no-write"]
    no_write = "--no-write" in sys.argv[1:]
    if len(args) < 2:
        print("usage: run_notebook.py [--no-write] NOTEBOOK WORKDIR", file=sys.stderr)
        return 2
    nb_path = Path(args[0]).resolve()
    workdir = Path(args[1]).resolve()
    nb = nbformat.read(str(nb_path), as_version=4)
    # normalize() returns (changes, notebook) in this nbformat version, but has
    # returned the bare notebook in others. Select the NotebookNode, never by
    # position alone — picking index 0 yields an int here.
    normalised = nbformat.validator.normalize(nb)
    nb = next(x for x in normalised if hasattr(x, "cells"))
    client = NotebookClient(
        nb,
        timeout=600,
        kernel_name="python3",
        resources={"metadata": {"path": str(workdir)}},
    )
    try:
        client.execute()
    except Exception as exc:  # noqa: BLE001 - any failure is a gate failure
        print(f"notebook execution failed: {exc}", file=sys.stderr)
        return 1
    if not no_write:
        nbformat.write(nb, str(nb_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
