#!/bin/bash
# The panel's "Let Sunshift take over" button: Omarchy's own night light still answers its key, menu and icon. The
# plugin is enabled once more, which makes Omarchy hand them over. Nothing else is changed.
set -euo pipefail
PLUGIN_ID=passport0819.sunshift
case ${1:-} in
  -h|--help) echo "Usage: take-over.sh"; exit 0 ;;
esac
(( $# == 0 )) || { echo "Usage: take-over.sh" >&2; exit 2; }
# The bar does not answer while it loads a changed panel, so ask again for a while.
deadline=$((SECONDS + ${SUNSHIFT_BAR_PATIENCE:-60}))
# One ask that never comes back must not hold the panel's button up (review of 2.5, F-010).
left() { local rest=$((deadline - SECONDS)); echo $((rest > 1 ? rest : 1)); }
until timeout -k 2 "$(left)" omarchy plugin enable "$PLUGIN_ID" >/dev/null 2>&1; do
  if (( SECONDS >= deadline )); then
    echo "Error: the bar did not answer, so Omarchy's own night light is still in charge of the night-light key. Try again, or run: omarchy plugin enable $PLUGIN_ID" >&2
    exit 1
  fi
  sleep 0.3
done
echo "Sunshift now answers Omarchy's night-light key, menu and icon."
