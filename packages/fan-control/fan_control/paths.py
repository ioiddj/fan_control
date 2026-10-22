"""Locate the repository root from inside an installed package.

A package that lives at ``packages/<member>/<import_name>/`` cannot reach the
repository root by counting parent directories: the depth depends on where the
package was installed, and an installed copy has no repository at all. The
root is therefore found by walking up and looking for the marker that only
the repository root has.

The marker is a directory named ``packages`` next to a ``pyproject.toml``.
"""

from __future__ import annotations

from pathlib import Path


def repo_root(start: Path | None = None) -> Path:
    """Return the repository root, walking up from *start*.

    Falls back to the parent of the package directory when there is no
    repository to be found, which is the case for an installed copy: the
    caller then gets a path that does not exist, and the caller's own
    "is it there?" check reports it honestly rather than silently pointing
    somewhere plausible.
    """
    here = (start or Path(__file__)).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "packages").is_dir():
            return parent
    # Not running from a checkout: the package's own parent directory.
    return here.parents[1]
