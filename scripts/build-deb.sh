#!/usr/bin/env bash
# Build the Debian package for fan-control.
#
# Why this script exists: the package ships the whole repository tree to
# /opt/fan-control and installs from it, so the layout is part of the
# package contract. When the tree moves, this script and the postinst have to
# move with it, and a hand-run dpkg-deb is how they silently drift apart.
#
# The payload is the repository tree (minus build artefacts and VCS data),
# because the postinst installs from it and the system unit runs out of it.
#
# Usage:
#   scripts/build-deb.sh                 # build dist/fan-control_<version>_all.deb
#   scripts/build-deb.sh --out-dir /tmp  # somewhere else
#   scripts/build-deb.sh --install       # build, then install it
set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(awk -F'"' '/^version = /{print $2; exit}' "$REPO/packages/fan-control/pyproject.toml")"
PKG="fan-control"
OUT_DIR="$REPO/dist"
INSTALL=0

while [ $# -gt 0 ]; do
    case "$1" in
        --out-dir) OUT_DIR="$2"; shift 2 ;;
        --install) INSTALL=1; shift ;;
        -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "build-deb: unknown option: $1" >&2; exit 2 ;;
    esac
done

command -v dpkg-deb >/dev/null || { echo "build-deb: dpkg-deb not installed" >&2; exit 1; }

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
ROOT="$STAGE/root"
mkdir -p "$ROOT/DEBIAN" "$ROOT/opt/$PKG"

# The payload is the repo tree, minus things that must not ship: VCS data,
# build artefacts, and the venvs.
tar -C "$REPO" -cf - \
    --exclude='.git' --exclude='.fslckout' --exclude='*.fossil' \
    --exclude='.venv' --exclude='.venv-gui' --exclude='.venv-sci' \
    --exclude='.mypy_cache' --exclude='.pytest_cache' --exclude='.projectcenter' \
    --exclude='build' --exclude='dist' --exclude='__pycache__' \
    --exclude='*.egg-info' --exclude='nuitka-crash-report.xml' \
    . | tar -C "$ROOT/opt/$PKG" -xf -

cat > "$ROOT/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-3.0, gir1.2-xapp-1.0, python3-xapp, python3-cairo, python3-venv, python3-pip, systemd, udev, sudo
Maintainer: Fan Control <fan-control@example.invalid>
Description: Dell/Alienware m15 R2 fan control GUI, TUI and CLI
 Shared EC model, safety policy, profile storage and boot-hold enforcer.
EOF

# The postinst installs the workspace members from the shipped tree. It is
# NOT the workspace root: the root is a virtual workspace with no
# distribution of its own, so installing it would install nothing.
#
# The members are installed together, in one pip invocation, because
# fan-control depends on fanviz and neither is published to PyPI: pip
# resolves the dependency inside the invocation, and a separate invocation
# for fanviz would be too late.
cat > "$ROOT/DEBIAN/postinst" <<EOF
#!/bin/sh
set -e
BASE=/opt/$PKG
cd "\$BASE"
python3 -m venv --system-site-packages "\$BASE/.venv"
"\$BASE/.venv/bin/python" -m pip install --upgrade pip
"\$BASE/.venv/bin/python" -m pip install \\
    "\$BASE/packages/fanviz" \\
    "\$BASE/packages/fan-control" \\
    "\$BASE/packages/data-collect"
"\$BASE/scripts/install.sh"
EOF
chmod 0755 "$ROOT/DEBIAN/postinst"

mkdir -p "$OUT_DIR"
DEB="$OUT_DIR/${PKG}_${VERSION}_all.deb"
rm -f "$DEB"
dpkg-deb --root-owner-group --build "$ROOT" "$DEB" >/dev/null
echo "build-deb: wrote $DEB"

if [ "$INSTALL" -eq 1 ]; then
    echo "build-deb: installing $DEB"
    sudo apt-get install -y "$DEB"
fi
