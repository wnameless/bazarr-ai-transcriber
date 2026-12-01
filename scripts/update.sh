#!/usr/bin/env bash
# Update this checkout to a release tag and reinstall; roll back if the new version doesn't come up.
#   scripts/update.sh <tag> <status-file>
# Started by the service (detached, so it survives the restart it causes). Progress goes to
# <status-file> as JSON; the full output to <status-file>.log.
set -uo pipefail
tag=${1:?tag}
status=${2:?status file}
# Run from a private copy: the git checkout below replaces this very file, and bash reads a script
# as it goes. The copy also means this run finishes with the logic it started with; the new
# version's update.sh is used from the next update on (its install.sh is used right away).
if [ -z "${BAT_UPDATE_SRC:-}" ]; then
  BAT_UPDATE_SRC="$(cd "$(dirname "$0")/.." && pwd)"
  copy=$(mktemp "${TMPDIR:-/tmp}/bat-update.XXXXXX") && cp "$0" "$copy" && chmod +x "$copy" \
    && BAT_UPDATE_SRC="$BAT_UPDATE_SRC" exec "$copy" "$@"
fi
src=$BAT_UPDATE_SRC
case "$0" in "${TMPDIR:-/tmp}"/bat-update.*) trap 'rm -f "$0"' EXIT ;; esac
cfgdir="${XDG_CONFIG_HOME:-$HOME/.config}/bazarr-ai-transcriber"
exec >>"$status.log" 2>&1
echo "=== $(date '+%F %T') update to $tag in $src"

put() {  # put state message
  printf '{"state": "%s", "tag": "%s", "message": "%s", "time": %s}\n' "$1" "$tag" "${2//\"/\'}" "$(date +%s)" > "$status.tmp"
  mv "$status.tmp" "$status"
  echo "[$1] $2"
}
port() { grep -E '^PORT=' "$cfgdir/install.env" 2>/dev/null | cut -d= -f2 || echo 6769; }
healthy() {  # healthy <version> : the service answers and reports that version
  for _ in $(seq 1 60); do
    v=$(curl -fsS "http://127.0.0.1:$(port)/healthz" 2>/dev/null | sed -n 's/.*"version": *"\([^"]*\)".*/\1/p')
    [ -n "$v" ] && { [ -z "$1" ] || [ "$v" = "$1" ]; } && return 0
    sleep 2
  done
  return 1
}

cd "$src" || { put failed "source folder $src is gone"; exit 1; }
prev=$(git rev-parse HEAD)
prev_ref=$(git symbolic-ref -q --short HEAD || echo "$prev")
put running "downloading $tag"
git fetch --tags --force origin || { put failed "git fetch failed"; exit 1; }
git rev-parse -q --verify "refs/tags/$tag" >/dev/null || { put failed "tag $tag not found"; exit 1; }
put running "switching to $tag"
git -c advice.detachedHead=false checkout -q "refs/tags/$tag" || { put failed "git checkout failed"; exit 1; }
want=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' bazarr_ai_transcriber/__init__.py)

put running "installing $tag"
if ./install.sh --yes && healthy "$want"; then
  put done "updated to $tag"
  exit 0
fi

put running "$tag didn't start; rolling back"
git -c advice.detachedHead=false checkout -q "$prev_ref" || git checkout -q "$prev"
if ./install.sh --yes && healthy ""; then
  put failed "$tag failed to start, rolled back to the previous version (log: $status.log)"
else
  put failed "$tag failed and the rollback didn't come up either: run ./install.sh in $src (log: $status.log)"
fi
exit 1
