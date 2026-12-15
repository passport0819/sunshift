#!/bin/bash
# The panel's "Let Sunshift take over" button, on a computer where Sunshift 1.9 left nothing: Omarchy's own night
# light still answers its key, menu and icon. The plugin is enabled once more, which makes Omarchy hand them over.
# Nothing else is changed or removed: tidying up after 1.9 is finish-update.sh's, and only when check.sh finds
# something of 1.9 (release audit 14.12., A01).
set -euo pipefail
SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=migration/common.sh
. "$SRC/common.sh"
case ${1:-} in
  -h|--help) echo "Usage: take-over.sh"; exit 0 ;;
esac
(( $# == 0 )) || { echo "Usage: take-over.sh" >&2; exit 2; }
one_at_a_time "${BASH_SOURCE[0]}" "$@"
if patiently omarchy plugin enable "$PLUGIN_ID"; then
  say "Sunshift now answers Omarchy's night-light key, menu and icon."
else
  echo "Error: the bar did not answer, so Omarchy's own night light is still in charge of the night-light key. Try again, or run: omarchy plugin enable $PLUGIN_ID" >&2
  exit 1
fi
