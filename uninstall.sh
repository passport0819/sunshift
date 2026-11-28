#!/bin/bash
# Remove Sunshift and put back what install.sh changed.
#
# Your Sunshift settings (~/.config/sunshift) and its state (~/.local/state/sunshift)
# are kept, so a later install picks up where you left off. Pass --purge to
# remove them too.

set -euo pipefail

SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CONFIG_HOME=${XDG_CONFIG_HOME:-$HOME/.config}
STATE_ROOT=${XDG_STATE_HOME:-$HOME/.local/state}/sunshift
DATA=${XDG_DATA_HOME:-$HOME/.local/share}/sunshift
BIN=$HOME/.local/bin
UNITS=$CONFIG_HOME/systemd/user
PLUGIN=$CONFIG_HOME/omarchy/plugins/sunshift.panel
HYPR=$CONFIG_HOME/hypr
MENU=$CONFIG_HOME/omarchy/extensions/omarchy-menu.jsonc
SHELL_JSON=$CONFIG_HOME/omarchy/shell.json
BACKUP=$STATE_ROOT/install-backup
REQUIRE_LINE='require("hypr.sunshift") -- added by Sunshift'
OVERRIDE=$CONFIG_HOME/omarchy/bin-overrides/omarchy-toggle-nightlight
OVERRIDE_MARK="Sunshift's stand-in for Omarchy's night-light command"

# shellcheck source=installer/common.sh
. "$SRC/installer/common.sh"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
purge=false
[[ ${1:-} == --purge ]] && purge=true
[[ -e $BACKUP/done ]] || echo "No install backup found in $BACKUP; removing Sunshift's own files only."

# restore <file> <name>: put the saved copy back, or remove the file if there was none
restore() {
  if [[ -e $BACKUP/$2 ]]; then
    mkdir -p "$(dirname "$1")"
    cp -p -- "$BACKUP/$2" "$1"
  elif [[ -e $BACKUP/$2.absent ]]; then
    rm -f -- "$1"
  fi
}

say "Stopping the Sunshift service"
systemctl --user disable --now sunshift.service 2>/dev/null || true
rm -f -- "$UNITS/sunshift.service" "$UNITS/hyprsunset.service.d/sunshift.conf"
rmdir -- "$UNITS/hyprsunset.service.d" 2>/dev/null || true
restore "$HYPR/hyprsunset.conf" hyprsunset.conf
# Without the user's systemd bus (su, ssh) these fail; the rest must still be removed (Fable R-010).
systemctl --user daemon-reload || echo "Note: systemd did not answer; run 'systemctl --user daemon-reload' in your desktop session."
if [[ -e $BACKUP/hyprsunset-was-active || ! -e $BACKUP/done ]]; then
  systemctl --user restart hyprsunset.service || true
else
  systemctl --user stop hyprsunset.service || true
fi

say "Removing Sunshift from the bar"
if [[ -e $SHELL_JSON ]] && ! jq empty "$SHELL_JSON" >/dev/null 2>&1; then
  # A broken bar file: asking again does not mend it, so ask once and go on.
  omarchy plugin disable sunshift.panel >/dev/null 2>&1 || true
else
  patiently omarchy plugin disable sunshift.panel || true
fi
rm -rf -- "$PLUGIN"
omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true

# Bring Quattro's night-light indicator back to where it was.
if [[ -e $BACKUP/indicator-items.json && -e $SHELL_JSON ]]; then
  saved=$(cat "$BACKUP/indicator-items.json")
  [[ $saved == null || -z $saved ]] && saved=$(indicator_defaults)
  current=$(jq -c '[.. | objects | select(.id? == "omarchy.indicators")][0] | if . == null then null else (.items // null) end' "$SHELL_JSON" 2>/dev/null) ||
    { current=null; echo "Note: $SHELL_JSON could not be read, so the night-light indicator was not put back. Add \"NightLight\" under omarchy.indicators there."; }
  if [[ $current != null ]] && jq -e --argjson saved "$saved" '($saved | index("NightLight")) != null and index("NightLight") == null' <<<"$current" >/dev/null; then
    items=$(jq -c --argjson saved "$saved" '($saved | index("NightLight")) as $at | .[:$at] + ["NightLight"] + .[$at:]' <<<"$current")
    patiently omarchy bar set omarchy.indicators items "$items" --json || echo "Could not restore the night-light indicator; add it back under omarchy.indicators in $SHELL_JSON."
  fi
fi

say "Giving the menu and Omarchy's night-light command back to Omarchy"
# Only version 1.2 left a stand-in here; later ones keep it with the program.
if grep -qF "$OVERRIDE_MARK" "$OVERRIDE" 2>/dev/null; then
  rm -f -- "$OVERRIDE"
  restore "$OVERRIDE" omarchy-toggle-nightlight
fi
rm -f -- "$HYPR/sunshift.lua"
if [[ -e $HYPR/hyprland.lua ]]; then
  # Also a line that lost its final newline or was indented (Neon F-007, Fable R-009).
  python3 - "$HYPR/hyprland.lua" "$REQUIRE_LINE" <<'EOF'
import os, sys, tempfile
path, line = sys.argv[1:]
real = os.path.realpath(path)
text = open(real).read()
lines = text.split('\n')
at = [i for i, one in enumerate(lines) if one.strip() == line]
if at:
    i = at[-1]
    del lines[i]
    # install.sh added a blank line before its own line; take it away again.
    if i > 0 and lines[i - 1] == '' and lines[i:] in ([], ['']):
        del lines[i - 1]
    # Written next to the file and moved in, so a link stays a link and a crash leaves it whole.
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(real))
    with os.fdopen(handle, 'w') as out:
        out.write('\n'.join(lines))
    os.chmod(temporary, os.stat(real).st_mode & 0o7777)
    os.replace(temporary, real)
EOF
fi

if [[ -e $MENU ]] && grep -q '// sunshift:begin' "$MENU"; then
  python3 "$SRC/installer/menu.py" remove "$MENU"
  # Sunshift made the file, or added the braces to one that had none.
  if [[ -e $BACKUP/omarchy-menu.jsonc.absent && $(tr -d '[:space:]' < "$MENU") == '{}' ]]; then
    rm -f -- "$MENU"
  elif [[ -e $BACKUP/omarchy-menu.jsonc ]] && { cmp -s "$MENU" <(cat "$BACKUP/omarchy-menu.jsonc"; printf '{\n}\n') ||
                                                  cmp -s "$MENU" <(cat "$BACKUP/omarchy-menu.jsonc"; printf '\n{\n}\n'); }; then
    cp -p -- "$BACKUP/omarchy-menu.jsonc" "$(readlink -f -- "$MENU")"
  fi
fi
hyprctl reload >/dev/null 2>&1 || true

say "Removing the program"
rm -rf -- "$DATA"
rm -f -- "$BIN/sunshift"
if $purge; then
  rm -rf -- "$CONFIG_HOME/sunshift" "$STATE_ROOT"
  say "Sunshift and its settings are removed."
else
  rm -rf -- "$BACKUP"
  rmdir -- "$STATE_ROOT" 2>/dev/null || true
  say "Sunshift is removed. Your settings stay in $CONFIG_HOME/sunshift (remove with --purge)."
fi
