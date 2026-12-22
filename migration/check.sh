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

if unit_of_1_9 || unit_changed_1_9; then
  echo service
  exit 0
fi
# A service whose file is gone can still run until the next login. A file of that name that starts something else is a
# service of the user's own: it is neither looked at nor stopped (release audit 14.12., A01).
if [[ ! -e $UNITS/sunshift.service && ! -L $UNITS/sunshift.service ]] && command -v systemctl >/dev/null 2>&1; then
  case $(systemctl --user is-active sunshift.service 2>/dev/null) in
    active|activating|reloading|refreshing) echo service; exit 0 ;;
  esac
fi
if dropin_of_1_9 || panel_unchanged_1_9 "$PLUGIN" || panel_unchanged_1_9 "$CONFIG_HOME/omarchy/.sunshift.panel.new" ||
  backup_of_1_9 "$BACKUP" || backup_of_1_9 "$BACKUP.old" || [[ -f $STATE_ROOT/installed ]]; then
  echo leftovers
  exit 0
fi
# Also the command, the program folder and the shortcut file only by their content: one of the user's own with that name
# is no leftover (review of 13.12., Codex F-001, and the same for the two others).
if launcher_of_1_9 || program_of_1_9 "$DATA" || program_of_1_9 "$DATA.new" || program_being_removed "$DATA" ||
  program_being_removed "$DATA.new" || shortcuts_of_1_9; then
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
