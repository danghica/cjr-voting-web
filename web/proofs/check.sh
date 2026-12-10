#!/bin/sh
set -eu
proof_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
LEAN=${LEAN:-lean}
case "$("$LEAN" --version)" in
  *"version 4.24.0,"*) ;;
  *) echo 'Lean 4.24.0 is required for this proof check.' >&2; exit 1 ;;
esac
proof_build=$(mktemp -d "${TMPDIR:-/tmp}/cjr-admin-read.XXXXXX")
trap 'rm -rf "$proof_build"' EXIT HUP INT TERM
"$LEAN" "$proof_dir/AdminRead.lean" -o "$proof_build/AdminRead.olean"
LEAN_PATH="$proof_build${LEAN_PATH:+:$LEAN_PATH}" "$LEAN" "$proof_dir/AuditAdminRead.lean"
