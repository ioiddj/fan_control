#!/usr/bin/env python3
"""Execute a notebook in place and fail loudly on any error.

Run in the analysis venv (`.venv-sci`). Kept as a script rather than a shell
one-liner so the gate has one obvious way to do this and so a cell that raises
cannot be mistaken for a cell that merely printed a traceback.
"""
from __future__ import annotations

import sys
from pathlib import Path

import nbformat
from nbclient import NotebookClient


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: run_notebook.py NOTEBOOK [WORKDIR]", file=sys.stderr)
        return 2
    nb_path = Path(sys.argv[1]).resolve()
    workdir = Path(sys.argv[2]).resolve()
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
    nbformat.write(nb, str(nb_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
