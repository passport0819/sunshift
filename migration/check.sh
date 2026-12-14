#!/bin/bash
# Asked by Sunshift's service in the bar when it starts: is an install of Sunshift 1.9.x still on this computer?
# Prints one word, or nothing when there is none:
#   service    its background service is still set up (it may be running): the bar's own Sunshift does not start
#              beside it, and the panel offers "Finish the update"
#   leftovers  only files of it are left (the program, the shortcut file, rows in the menu file, the install backup):
#              Sunshift runs, and the panel offers "Finish the update" to take them away
# Only looks, never changes anything.
set -uo pipefail
SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=migration/common.sh
. "$SRC/common.sh"

if [[ -e $UNITS/sunshift.service || -L $UNITS/sunshift.service ]]; then
  echo service
  exit 0
fi
# A service whose file is gone can still run until the next login.
if command -v systemctl >/dev/null 2>&1; then
  case $(systemctl --user is-active sunshift.service 2>/dev/null) in
    active|activating|reloading|refreshing) echo service; exit 0 ;;
  esac
fi
for left in "$UNITS/hyprsunset.service.d/sunshift.conf" "$PLUGIN" "$BACKUP" "$STATE_ROOT/installed"; do
  if [[ -e $left || -L $left ]]; then
    echo leftovers
    exit 0
  fi
done
# The command, the program folder and the shortcut file only by their content: one of the user's own with that name
# is no leftover (review of 13.12., Codex F-001, and the same for the two others).
if launcher_of_1_9 || program_of_1_9 "$DATA" || program_of_1_9 "$DATA.new" || shortcuts_of_1_9; then
  echo leftovers
  exit 0
fi
if [[ -f $HYPR/hyprsunset.conf && ! -L $HYPR/hyprsunset.conf ]] && cmp -s -- "$HYPR/hyprsunset.conf" <(hyprsunset_note); then
  echo leftovers
  exit 0
fi
if [[ -e $MENU ]] && grep -q '// sunshift:begin' "$MENU" 2>/dev/null; then
  echo leftovers
  exit 0
fi
if [[ -e $HYPR/hyprland.lua ]] && ! own_shortcuts && python3 "$SRC/menu.py" required "$HYPR/hyprland.lua" 2>/dev/null; then
  echo leftovers
  exit 0
fi
if placed sunshift.panel; then
  echo leftovers
fi
exit 0
