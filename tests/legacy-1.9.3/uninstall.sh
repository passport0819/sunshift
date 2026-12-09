#!/bin/bash
# Remove Sunshift and put back what install.sh changed.
#
# Your Sunshift settings (~/.config/sunshift) are kept, so a later install picks up
# where you left off. Pass --purge to remove them too. Its state (~/.local/state/sunshift:
# a running pause, the online searches, calendars) goes either way.

set -euo pipefail

SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

# shellcheck source=tests/legacy-1.9.3/installer/common.sh
. "$SRC/installer/common.sh"

# Anything but --purge must not start a removal: --help or a typing mistake would otherwise take Sunshift away.
purge=false
case ${1:-} in
  -h|--help) echo "Usage: ./uninstall.sh [--purge]"; exit 0 ;;
esac
if (( $# == 1 )) && [[ $1 == --purge ]]; then
  purge=true
elif (( $# > 0 )); then
  echo "Usage: ./uninstall.sh [--purge]" >&2
  exit 2
fi
one_at_a_time "${BASH_SOURCE[0]}" "$@"
[[ -e $BACKUP/done ]] || echo "No install backup found in $BACKUP; removing Sunshift's own files only."

# restore <file> <name>: put the saved copy back (a link as the link), or remove the file if there was none
restore() {
  if [[ -e $BACKUP/$2 || -L $BACKUP/$2 ]]; then
    mkdir -p "$(dirname "$1")"
    rm -f -- "$1"
    # A copy that fails stops here, before the state folder with the backup goes (marketplace review of 1.9.2).
    cp -pP -- "$BACKUP/$2" "$1" || { echo "Error: $1 could not be put back; the saved copy stays in $BACKUP/$2." >&2; exit 1; }
  elif [[ -e $BACKUP/$2.absent ]]; then
    rm -f -- "$1"
  fi
}

say "Stopping the Sunshift service"
# The panel's Set up runs as a unit of its own and starts the service at its end: undone halfway, it could start it
# again after the check below (review 05.12., F-008).
case $(systemctl --user is-active sunshift-setup.service 2>/dev/null) in
  active|activating|reloading|refreshing)
    echo "Error: Sunshift is being set up right now, so nothing was removed. Wait until the setup has finished, then run this uninstall again." >&2
    exit 1 ;;
esac
# Stopped first, disabled only then: a service that is still active after the stop would go on running the old
# program, so nothing is removed or disabled then (F-005 of the 1.8.1 audit). Only "inactive" or "failed" counts as
# stopped: without the user's systemd bus (su, ssh) there is no answer, and the service may still run in the desktop
# session (marketplace review of 1.9.0, #16856).
was_running=false
[[ $(systemctl --user is-active sunshift.service 2>/dev/null) == active ]] && was_running=true
systemctl --user stop sunshift.service 2>/dev/null || true
state=$(systemctl --user is-active sunshift.service 2>/dev/null) || true
case $state in
  inactive|failed) ;;
  active|activating|deactivating|reloading|refreshing)
    echo "Error: systemd did not stop the Sunshift service, so nothing was removed. Run 'systemctl --user stop sunshift.service', then this uninstall again." >&2
    exit 1 ;;
  *)
    echo "Error: systemd could not confirm that the Sunshift service stopped, so nothing was removed. Run this uninstall in your desktop session." >&2
    exit 1 ;;
esac
# Online searches next, after the service stopped (it reads the saved searches too) and before anything is removed:
# every online search holds online-search.lock (shared) while it runs, saves under search-cache.lock and waits its turn at OpenStreetMap under nominatim.lock. Taken here exclusively
# and held to the end, a search in progress ends first, and one that waited finds its lock file gone and asks and saves
# nothing (Codex on 1.9.2, F-002). A search still running after 30 seconds (hanging or stopped) stops the uninstall
# before anything is removed, so the same command works again later; removed under it, the search could still send
# its typed text, and no process is ended, as another one with the file open could be anything (F-007, F-008, F-009).
# stop_here <why> [what to do]: nothing removed; the service runs again if it ran (Codex on 1.9.2, F-010)
stop_here() {
  if $was_running && ! systemctl --user start sunshift.service 2>/dev/null; then
    echo "Error: $1, so nothing was removed, but the Sunshift service did not start again. Start it with 'systemctl --user start sunshift.service'." >&2
    exit 1
  fi
  echo "Error: $1, so nothing was removed. ${2:-Run this uninstall again once that is mended.}" >&2
  exit 1
}
if command -v flock >/dev/null 2>&1 && [[ -d $STATE_ROOT ]]; then
  # Sunshift never puts a link there; opened, it could write into another file (Fable on 1.9.2).
  for lock in online-search.lock search-cache.lock nominatim.lock; do
    [[ ! -L $STATE_ROOT/$lock ]] || stop_here "$STATE_ROOT/$lock is a link, not Sunshift's own lock file" "Remove that link, then run this uninstall again."
  done
  { : >>"$STATE_ROOT/online-search.lock"; } 2>/dev/null || stop_here "the online searches' lock file in $STATE_ROOT cannot be made"
  for lock in online-search.lock search-cache.lock nominatim.lock; do
    [[ -e $STATE_ROOT/$lock ]] || continue
    { exec {held}<"$STATE_ROOT/$lock"; } 2>/dev/null || stop_here "$STATE_ROOT/$lock cannot be opened"
    flock -w 30 "$held" || stop_here "an online place search is still running" "Run this uninstall again once it has ended."
  done
fi
# The night-light key or the bar's menu can start the service again while the wait above lasts: it is stopped once
# more, and one that runs on stops the uninstall before anything is removed (review of 1.9.2).
systemctl --user stop sunshift.service 2>/dev/null || true
case $(systemctl --user is-active sunshift.service 2>/dev/null) in
  inactive|failed) ;;
  *) stop_here "the Sunshift service was started again and did not stop" "Run 'systemctl --user stop sunshift.service', then this uninstall again." ;;
esac
# Put back only while it still holds Sunshift's note: a file changed since the install is the user's and stays. The
# backup goes at the end, so the earlier file is put beside it (marketplace review of 1.9.1, #16856).
conf=$HYPR/hyprsunset.conf
# An update saved the user's newest file (install.sh): that one is put back, and the file from before Sunshift lies
# beside it, so neither is lost (review of 1.9.2).
latest=$BACKUP/hyprsunset.conf.latest
saved=$BACKUP/hyprsunset.conf
has_latest=false
if [[ -e $latest || -L $latest ]]; then has_latest=true; saved=$latest; fi
# A link in its place is the user's: Sunshift never puts one there.
holds_note() { [[ ! -e $conf && ! -L $conf ]] || { [[ ! -L $conf ]] && cmp -s -- "$conf" <(hyprsunset_note); }; }
# The copies beside it are made first, while nothing is removed yet, and each one is checked: one that cannot be made
# stops the uninstall, the copies made so far go, and every saved file stays (marketplace review of 1.9.2, #16856).
made=()
notes=()
# put_beside <saved> <note before the copy's name> <note after it>: a copy of a saved hyprsunset.conf next to it, under a name
# not yet taken
put_beside() {
  local beside=$conf.before-sunshift
  if [[ -e $beside || -L $beside ]]; then
    beside=$(mktemp -- "$conf.before-sunshift.XXXXXX") && rm -f -- "$beside" || beside=
  fi
  if [[ -z $beside ]] || ! cp -pP -- "$1" "$beside" 2>/dev/null; then
    [[ -z $beside ]] || rm -f -- "$beside"
    (( ${#made[@]} == 0 )) || rm -f -- "${made[@]}"
    stop_here "a copy of $1 could not be put beside $conf" "Every saved file stays in $BACKUP. Make $HYPR writable, then run this uninstall again."
  fi
  made+=("$beside")
  notes+=("$2$beside$3")
}
if $has_latest && [[ -e $BACKUP/hyprsunset.conf || -L $BACKUP/hyprsunset.conf ]] && ! same_as_saved "$latest"; then
  put_beside "$BACKUP/hyprsunset.conf" "Note: the $conf you had before Sunshift is in " "; your newer one is put back."
fi
# Versions saved by earlier updates and replaced by a newer one lie beside it too, after the one from before Sunshift (Fable on 1.9.2).
for earlier in "$BACKUP"/hyprsunset.conf.earlier.*; do
  [[ -e $earlier || -L $earlier ]] || continue
  put_beside "$earlier" "Note: a $conf saved by an earlier update is in " "."
done
if ! holds_note && [[ -e $saved || -L $saved ]] && ! same_as_saved "$conf" "$saved"; then
  put_beside "$saved" "Note: $conf was changed after Sunshift was installed, so it stays as it is. The file you had before is in " "."
fi
(( ${#notes[@]} == 0 )) || printf '%s\n' "${notes[@]}"
systemctl --user disable sunshift.service 2>/dev/null || true
rm -f -- "$UNITS/sunshift.service" "$UNITS/hyprsunset.service.d/sunshift.conf"
rmdir -- "$UNITS/hyprsunset.service.d" 2>/dev/null || true
if $has_latest; then
  rm -f -- "$BACKUP/hyprsunset.conf" "$BACKUP/hyprsunset.conf.absent"
  mv -f -- "$latest" "$BACKUP/hyprsunset.conf"
fi
if holds_note; then
  restore "$conf" hyprsunset.conf
  # Without a backup the note is still there, and it is Sunshift's own file.
  if [[ ! -L $conf ]] && cmp -s -- "$conf" <(hyprsunset_note); then rm -f -- "$conf"; fi
fi
# Once the service is confirmed stopped, a systemd that stops answering does not stop the removal (Fable R-010).
systemctl --user daemon-reload || echo "Note: systemd did not answer; run 'systemctl --user daemon-reload' in your desktop session."
if [[ -e $BACKUP/hyprsunset-was-active || ! -e $BACKUP/done ]]; then
  systemctl --user restart hyprsunset.service || true
else
  systemctl --user stop hyprsunset.service || true
fi

say "Removing Sunshift from the bar"
widgets=()
# Only what is there: asking Omarchy to disable an unknown plugin fails, and that would be asked again for a minute
# (Antigravity F-001).
{ [[ -e $PLUGIN ]] || placed sunshift.panel; } && widgets+=(sunshift.panel)
# Also after `omarchy plugin remove passport0819.sunshift`, when the bar may still hold its place.
{ from_plugin || placed "$PLUGIN_ID"; } && widgets+=("$PLUGIN_ID")
for widget in "${widgets[@]}"; do
  if [[ -e $SHELL_JSON ]] && ! jq empty "$SHELL_JSON" >/dev/null 2>&1 || [[ $widget == "$PLUGIN_ID" && ! -e $CLONE ]] ||
     [[ $widget == sunshift.panel && ! -e $PLUGIN ]]; then
    # A broken bar file, or a panel whose folder is gone (Omarchy does not know it then; Neon on 1.9.2, F-009):
    # asking again does not mend it, so ask once and go on.
    omarchy plugin disable "$widget" >/dev/null 2>&1 || true
  else
    patiently omarchy plugin disable "$widget" || true
  fi
done
rm -rf -- "$PLUGIN"
omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true

# Bring Quattro's night-light indicator back to where it was. Not into a list the user made later, when the bar had no
# indicators at the install and Sunshift hid nothing since (Neon on 1.9.2, F-007).
if [[ -e $BACKUP/indicator-items.json && -e $SHELL_JSON ]] && [[ ! -e $BACKUP/indicators.absent || -e $BACKUP/nightlight-hidden ]]; then
  saved=$(cat "$BACKUP/indicator-items.json")
  [[ $saved == null || -z $saved ]] && saved=$(indicator_defaults)
  current=$(indicator_items "$SHELL_JSON" 2>/dev/null) ||
    { current=null; echo "Note: $SHELL_JSON could not be read, so the night-light indicator was not put back. Add \"NightLight\" under omarchy.indicators there."; }
  if [[ $current != null ]] && jq -e --argjson saved "$saved" "$INDICATOR_NAME"' ($saved | map(name) | index("NightLight")) != null and (map(name) | index("NightLight")) == null' <<<"$current" >/dev/null; then
    # The saved entry itself, with its own settings if it had any.
    items=$(jq -c --argjson saved "$saved" "$INDICATOR_NAME"' ($saved | map(name) | index("NightLight")) as $at | .[:$at] + [$saved[$at]] + .[$at:]' <<<"$current")
    patiently omarchy bar set omarchy.indicators items "$items" --json || echo "Could not restore the night-light indicator; add it back under omarchy.indicators in $SHELL_JSON."
  fi
fi

say "Giving the menu and Omarchy's night-light command back to Omarchy"
rm -f -- "$HYPR/sunshift.lua"
if [[ -e $HYPR/hyprland.lua ]]; then
  # Also a line that lost its final newline, was indented or edited (Neon F-007, Fable R-009).
  python3 "$SRC/installer/menu.py" unrequire "$HYPR/hyprland.lua" ||
    echo "Note: could not take Sunshift's line out of $HYPR/hyprland.lua; remove the line that requires hypr.sunshift yourself."
fi

if [[ -e $MENU ]] && grep -q '// sunshift:begin' "$MENU"; then
  if python3 "$SRC/installer/menu.py" remove "$MENU"; then
    # Sunshift made the file, or added the braces to one that had none.
    # A link is the user's (Sunshift makes a plain file): it stays, also when only the braces are left (F-004).
    if [[ ! -L $MENU && -e $BACKUP/omarchy-menu.jsonc.absent && $(tr -d '[:space:]' < "$MENU") == '{}' ]]; then
      rm -f -- "$MENU"
    elif [[ -e $BACKUP/omarchy-menu.jsonc ]] && { cmp -s "$MENU" <(cat "$BACKUP/omarchy-menu.jsonc"; printf '{\n}\n') ||
                                                    cmp -s "$MENU" <(cat "$BACKUP/omarchy-menu.jsonc"; printf '\n{\n}\n'); }; then
      cp -p -- "$BACKUP/omarchy-menu.jsonc" "$(readlink -f -- "$MENU")" ||
        { echo "Error: $MENU could not be put back; the saved copy stays in $BACKUP/omarchy-menu.jsonc." >&2; exit 1; }
    fi
  else
    echo "Note: could not take Sunshift's rows out of $MENU. Remove the block between '// sunshift:begin' and '// sunshift:end' yourself."
  fi
fi
hyprctl reload >/dev/null 2>&1 || true

say "Removing the program"
# With them the program and panel an update cut off had staged (Fable on 1.9.2).
rm -rf -- "$DATA" "$DATA.new" "$CACHE" "$CONFIG_HOME/omarchy/.sunshift.panel.new"
if [[ $RUNTIME == /* ]]; then rm -rf -- "$RUNTIME"; fi
rm -f -- "$BIN/sunshift"
# The copy of `omarchy plugin add`, as `omarchy plugin remove passport0819.sunshift` would take it away. Last, because this
# script may run from it.
if from_plugin; then
  if clone_untouched; then
    rm -rf -- "$CLONE"
    omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true
  else
    echo "Note: $CLONE holds changes of your own, so it stays (it is off the bar). Remove it with: omarchy plugin remove $PLUGIN_ID"
  fi
fi
# The state goes also without --purge: without the service nothing removes online searches after 30 days, and a pause
# or hold would come back with a later install (review of 1.9.2, F-002). The searches' locks are held since the start.
rm -rf -- "$STATE_ROOT"
if $purge; then
  rm -rf -- "$CONFIG_HOME/sunshift"
  say "Sunshift and its settings are removed."
else
  say "Sunshift is removed. Your settings stay in $CONFIG_HOME/sunshift; delete that folder if you do not want them."
fi
