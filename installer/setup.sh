#!/bin/bash
# The panel's "Set up Sunshift" button, after `omarchy plugin add`: runs ./install.sh from this folder in a
# service of its own, because install.sh may restart the bar and would be taken down with it as a child of the
# bar. What it prints goes to ~/.local/state/sunshift/setup.log, its last line "exit <code>".
set -euo pipefail
SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=installer/common.sh
. "$SRC/installer/common.sh"
mkdir -p "$STATE_ROOT"
# install.sh needs the desktop session; a user service does not have all of it.
pass=()
for name in WAYLAND_DISPLAY HYPRLAND_INSTANCE_SIGNATURE XDG_RUNTIME_DIR XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME OMARCHY_PATH PATH; do
  [[ -n ${!name:-} ]] && pass+=("--setenv=$name")
done
# shellcheck disable=SC2016  # "$1" and "$2" belong to the inner bash
exec systemd-run --user --collect --quiet --expand-environment=no --unit=sunshift-setup "${pass[@]}" \
  /bin/bash -c 'rm -f -- "$2"; "$1" > "$2" 2>&1; echo "exit $?" >> "$2"' sunshift-setup "$SRC/install.sh" "$STATE_ROOT/setup.log"
