#!/usr/bin/env bash
# Mirror this fossil checkout into a plain git repository.
#
# Why this exists: the project is developed under fossil (single-file repo,
# no daemon, no server), but most people who will read or run this code arrive
# from the scientific Python ecosystem, where `git clone` is the reflex. Telling
# them to learn fossil is a barrier for no benefit — the history they need is
# already portable, and `fossil git export` writes it out losslessly.
#
# The mirror is written OUTSIDE this checkout on purpose. A `.git` directory
# alongside `.fslckout` is a dual-VCS tree: history silently splits between the
# two, and which one wins depends on which tool you happened to run. Keep the
# mirror somewhere else and treat it as a read-only artifact.
#
# Usage:
#   scripts/git-mirror.sh [MIRROR_DIR]        default: ../fan_control.git
#   scripts/git-mirror.sh --publish URL ...  also push to a remote
#
# Re-run after new fossil check-ins; the export is incremental.

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MIRROR="${1:-$ROOT/../fan_control.git}"

log() { printf '  %s\n' "$*"; }
die() { printf 'git-mirror: %s\n' "$*" >&2; exit 1; }

# ── preflight ───────────────────────────────────────────────────────────────
command -v fossil >/dev/null || die "fossil not found (needed to export from this checkout)"
command -v git   >/dev/null || die "git not found"

[[ -f "$ROOT/.fslckout" ]] || die "not a fossil checkout: $ROOT/.fslckout is missing"

# Refuse to write the mirror inside the fossil checkout — that is the dual-VCS
# tree this script exists to avoid.
case "$(readlink -f "$MIRROR")/" in
  "$(readlink -f "$ROOT")/"*)
    die "refusing to put a git mirror inside the fossil checkout ($ROOT).
     A .git beside .fslckout splits history between the two.
     Choose a path outside, e.g. scripts/git-mirror.sh ~/fan_control.git"
    ;;
esac

# A mirror needs a worktree to be clonable by others. fossil writes .git only.
if [[ -d "$MIRROR/.git" && ! -f "$MIRROR/.git" ]]; then
  log "existing mirror found, exporting incrementally"
else
  log "creating mirror at $MIRROR"
fi
mkdir -p "$MIRROR"

# ── export ──────────────────────────────────────────────────────────────────
log "exporting fossil check-ins -> git"
( cd "$ROOT" && fossil git export "$MIRROR" >/dev/null )

# fossil writes a bare-ish .git; add a worktree so `git clone` works normally.
if [[ ! -f "$MIRROR/.git/HEAD" ]]; then
  die "export did not produce a git repository at $MIRROR/.git"
fi
# Populate the working tree from the mirror so a plain `cp`/`git clone` of this
# directory is usable. Harmless if already populated.
( cd "$MIRROR" && git checkout -f master >/dev/null 2>&1 ) || true

# ── optional publish ────────────────────────────────────────────────────────
if [[ "${1:-}" == "--publish" ]]; then :; fi
if [[ "${2:-}" == "--publish" || "${2:-}" == "" && "${PUBLISH_URL:-}" != "" ]]; then
  URL="${PUBLISH_URL:-${3:-}}"
  [[ -n "$URL" ]] || die "--publish needs a URL"
  log "pushing to $URL"
  git -C "$MIRROR" remote add origin "$URL" 2>/dev/null || true
  git -C "$MIRROR" push -u origin master
  log "published: $URL"
fi

# ── report ──────────────────────────────────────────────────────────────────
COMMITS="$(git -C "$MIRROR" rev-list --count HEAD 2>/dev/null || echo '?')"
HEAD_SHA="$(git -C "$MIRROR" rev-parse --short HEAD 2>/dev/null || echo '?')"
log "done: $COMMITS commits, HEAD $HEAD_SHA"
log "others can now:  git clone $MIRROR"
