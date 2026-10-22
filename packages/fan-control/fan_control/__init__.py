"""fan_control — fan control TUI + GTK3 GUI."""

from importlib import metadata as _metadata

# Single source of truth: the package manifest. This used to be a literal
# that had drifted from the one in ctl.py. The fallback covers running from a
# source checkout where the distribution is not installed.
try:
    __version__ = _metadata.version("fan-control")
except _metadata.PackageNotFoundError:  # pragma: no cover - source checkout
    __version__ = "0.0.0+unknown"
