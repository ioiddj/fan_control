"""Locate the repository root from inside the collector package.

The collector lives at ``packages/data-collect/data_collect/`` in a checkout
and somewhere else entirely once installed, so the root cannot be found by
counting parent directories. It is found by walking up and looking for the
marker that only the repository root has.

The marker is a directory named ``packages`` next to a ``pyproject.toml``.
"""

from __future__ import annotations

from pathlib import Path


def repo_root(start: Path | None = None) -> Path:
    """Return the repository root, walking up from *start*.

    Falls back to the parent of the package directory when there is no
    repository to be found, which is the case for an installed copy.
    """
    here = (start or Path(__file__)).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "packages").is_dir():
            return parent
    return here.parents[1]
