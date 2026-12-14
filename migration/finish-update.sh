#!/bin/bash
# The panel's "Finish the update" button, after an update from Sunshift 1.9.x: undo what the install.sh of that
# version changed outside the plugin's folder, so that Sunshift runs from the bar alone.
#
# This is the uninstall.sh of 1.9.3 with four differences: your settings (~/.config/sunshift), Sunshift's state
# (~/.local/state/sunshift, but not the install backup in it) and the index of the place list (~/.cache/sunshift)
# stay, because the plugin goes on using them; the plugin's own folder and its place in the bar stay; Quattro's
# night-light indicator stays hidden, with its place remembered for the panel's button; and at the end the plugin is
# enabled once more, which lets it take the place of Omarchy's own night light.
#
# It can be run again: what is already undone is left alone.

set -euo pipefail

SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

# shellcheck source=migration/common.sh
. "$SRC/common.sh"

# No options: a typing mistake must not start it.
case ${1:-} in
  -h|--help) echo "Usage: finish-update.sh"; exit 0 ;;
esac
(( $# == 0 )) || { echo "Usage: finish-update.sh" >&2; exit 2; }
one_at_a_time "${BASH_SOURCE[0]}" "$@"
[[ -e $BACKUP/done ]] || echo "No install backup found in $BACKUP; removing the files of Sunshift 1.9 only."
# The service files of 1.9: without them systemd and hyprsunset's own service are left as they are.
had_units=false
if [[ -e $UNITS/sunshift.service || -e $UNITS/hyprsunset.service.d/sunshift.conf ]]; then had_units=true; fi

# restore <file> <name>: put the saved copy back (a link as the link), or remove the file if there was none
restore() {
  if [[ -e $BACKUP/$2 || -L $BACKUP/$2 ]]; then
    mkdir -p "$(dirname "$1")"
    # Copied under a temporary name and moved over the file in one step: a copy that fails halfway (full disk) leaves
    # the file as it was, never a partial one that the next run would take for the user's own (release audit 13.12.,
    # Codex F-001). A copy or move that fails stops here, before the state folder with the backup goes (marketplace
    # review of 1.9.2).
    # A new name of its own, so no file already there is touched (release re-audit 13.12., F-011).
    local tmp
    tmp=$(mktemp -- "$1.sunshift-XXXXXX") || { echo "Error: $1 could not be put back; the saved copy stays in $BACKUP/$2." >&2; exit 1; }
    if ! cp -pP -- "$BACKUP/$2" "$tmp" || ! mv -f -- "$tmp" "$1"; then
      rm -f -- "$tmp"
      echo "Error: $1 could not be put back; the saved copy stays in $BACKUP/$2." >&2
      exit 1
    fi
  elif [[ -e $BACKUP/$2.absent ]]; then
    rm -f -- "$1"
  fi
}

say "Stopping the background service of Sunshift 1.9"
# The Set up of a 1.9 panel runs as a unit of its own and starts the service at its end: undone halfway, it could start
# it again after the check below (review 05.12., F-008).
case $(systemctl --user is-active sunshift-setup.service 2>/dev/null) in
  active|activating|reloading|refreshing)
    echo "Error: Sunshift 1.9 is being set up right now, so nothing was changed. Wait until that has finished, then try again." >&2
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
    echo "Error: systemd did not stop the service of Sunshift 1.9, so nothing was changed. Run 'systemctl --user stop sunshift.service', then try again." >&2
    exit 1 ;;
  *)
    # Without systemd and without the service's file there is no service of 1.9 that could still run.
    if command -v systemctl >/dev/null 2>&1 || $had_units; then
      echo "Error: systemd could not confirm that the service of Sunshift 1.9 stopped, so nothing was changed. Try again in your desktop session." >&2
      exit 1
    fi ;;
esac
# stop_here <why> [what to do]: nothing changed; the service runs again if it ran (Codex on 1.9.2, F-010)
stop_here() {
  if $was_running && ! systemctl --user start sunshift.service 2>/dev/null; then
    echo "Error: $1, so nothing was changed, but the service of Sunshift 1.9 did not start again. Start it with 'systemctl --user start sunshift.service'." >&2
    exit 1
  fi
  echo "Error: $1, so nothing was changed. ${2:-Try again once that is mended.}" >&2
  exit 1
}
# hyprsunset.conf is put back only while it still holds Sunshift's note: a file changed since the install is the user's
# and stays. The backup goes at the end, so the earlier file is put beside it (marketplace review of 1.9.1, #16856).
conf=$HYPR/hyprsunset.conf
# An update of 1.9.x saved the user's newest file: that one is put back, and the file from before Sunshift lies
# beside it, so neither is lost (review of 1.9.2).
latest=$BACKUP/hyprsunset.conf.latest
saved=$BACKUP/hyprsunset.conf
has_latest=false
if [[ -e $latest || -L $latest ]]; then has_latest=true; saved=$latest; fi
# A link in its place is the user's: Sunshift never puts one there.
holds_note() { [[ ! -e $conf && ! -L $conf ]] || { [[ ! -L $conf ]] && cmp -s -- "$conf" <(hyprsunset_note); }; }
# The copies beside it are made first, while nothing is removed yet, and each one is checked: one that cannot be made
# stops the update, the copies made so far go, and every saved file stays (marketplace review of 1.9.2, #16856).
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
    stop_here "a copy of $1 could not be put beside $conf" "Every saved file stays in $BACKUP. Make $HYPR writable, then try again."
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
if $had_units; then
  # Once the service is confirmed stopped, a systemd that stops answering does not stop the update (Fable R-010).
  systemctl --user daemon-reload || echo "Note: systemd did not answer; run 'systemctl --user daemon-reload' in your desktop session."
  # hyprsunset as it ran before Sunshift 1.9: as a service of its own, or not at all. Sunshift starts one itself when
  # none runs.
  if [[ -e $BACKUP/hyprsunset-was-active || ! -e $BACKUP/done ]]; then
    systemctl --user restart hyprsunset.service || true
  else
    systemctl --user stop hyprsunset.service || true
  fi
fi

# The panel install.sh put in place (sunshift.panel). The plugin itself keeps its place; where only the old panel is in
# the bar, the plugin takes its place first.
if [[ -e $PLUGIN ]] || placed sunshift.panel; then
  say "Removing the panel of Sunshift 1.9 from the bar"
  if placed sunshift.panel && ! placed "$PLUGIN_ID"; then
    patiently omarchy plugin enable "$PLUGIN_ID" --after sunshift.panel || true
  fi
  if [[ -e $SHELL_JSON ]] && ! jq empty "$SHELL_JSON" >/dev/null 2>&1 || [[ ! -e $PLUGIN ]]; then
    # A broken bar file, or a panel whose folder is gone (Omarchy does not know it then; Neon on 1.9.2, F-009):
    # asking again does not mend it, so ask once and go on.
    omarchy plugin disable sunshift.panel >/dev/null 2>&1 || true
  else
    patiently omarchy plugin disable sunshift.panel || true
  fi
  rm -rf -- "$PLUGIN"
  omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true
fi

# Quattro's night-light indicator, which Sunshift 1.9 hid, stays hidden: Sunshift's own icon shows the state, and
# Sunshift 2 changes the bar's indicators only when asked. Its entry and place are remembered as the panel's button
# "Hide Omarchy's night-light icon" remembers them (share/indicator.py), so "Show Omarchy's night-light icon" puts it
# back where it was. The same condition under which the uninstall.sh of 1.9.3 put it back: not for a list the user
# made later, when the bar had no indicators at the install and Sunshift hid nothing since (Neon on 1.9.2, F-007).
if [[ -e $BACKUP/indicator-items.json && -e $SHELL_JSON ]] && [[ ! -e $BACKUP/indicators.absent || -e $BACKUP/nightlight-hidden ]]; then
  saved=$(cat "$BACKUP/indicator-items.json")
  [[ $saved == null || -z $saved ]] && saved=$(indicator_defaults)
  current=$(indicator_items "$SHELL_JSON" "$(indicator_defaults)" 2>/dev/null) || current=null
  memory=$STATE_ROOT/indicator.json
  if [[ $current != null && ! -e $memory ]] && jq -e --argjson saved "$saved" "$INDICATOR_NAME"' ($saved | map(name) | index("NightLight")) != null and (map(name) | index("NightLight")) == null' <<<"$current" >/dev/null; then
    # The saved entry itself, with its own settings if it had any, and its place in the list of that time.
    if mkdir -p -- "$STATE_ROOT" && tmp=$(mktemp "$STATE_ROOT/.tmp-XXXXXX") &&
      jq -n --argjson saved "$saved" "$INDICATOR_NAME"' ($saved | map(name) | index("NightLight")) as $at | {entry: $saved[$at], index: $at}' > "$tmp" &&
      mv -f -- "$tmp" "$memory"; then :
    else
      rm -f -- "${tmp:-}"
      echo "Note: could not remember where Omarchy's night-light icon was; Show Omarchy's night-light icon in the panel puts it after the indicators that come before it in Omarchy's own order."
    fi
  fi
fi

say "Giving the menu, the shortcuts and Omarchy's night-light command back to Omarchy"
changed_hypr=false
# The shortcut file only when it is the one 1.9 wrote: one of the user's own with that name stays, as the command does
# below.
keep_line=false
if shortcuts_of_1_9; then
  changed_hypr=true
  rm -f -- "$HYPR/sunshift.lua"
elif own_shortcuts; then
  keep_line=true
  echo "Note: $HYPR/sunshift.lua is not the shortcut file Sunshift 1.9 wrote, so it stays, and so does the line in hyprland.lua that loads it."
fi
if [[ -e $HYPR/hyprland.lua ]] && ! $keep_line; then
  if python3 "$SRC/menu.py" required "$HYPR/hyprland.lua"; then changed_hypr=true; fi
  # Also a line that lost its final newline, was indented or edited (Neon F-007, Fable R-009).
  python3 "$SRC/menu.py" unrequire "$HYPR/hyprland.lua" ||
    echo "Note: could not take Sunshift's line out of $HYPR/hyprland.lua; remove the line that requires hypr.sunshift yourself."
fi

if [[ -e $MENU ]] && grep -q '// sunshift:begin' "$MENU"; then
  if python3 "$SRC/menu.py" remove "$MENU"; then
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
# Only when a shortcut file or its line went: a reload nobody needs would only make the screen flicker.
if $changed_hypr; then hyprctl reload >/dev/null 2>&1 || true; fi

say "Removing the program of Sunshift 1.9"
# With it the program and panel an update cut off had staged (Fable on 1.9.2). The plugin's own folder is not touched.
# A folder of that name that does not hold 1.9's program is the user's own and stays.
for folder in "$DATA" "$DATA.new"; do
  if program_of_1_9 "$folder"; then
    rm -rf -- "$folder"
  elif [[ -e $folder || -L $folder ]]; then
    echo "Note: $folder is not the program Sunshift 1.9 installed, so it stays."
  fi
done
rm -rf -- "$CONFIG_HOME/omarchy/.sunshift.panel.new"
# The command only when it is the one 1.9 wrote: a file or link of the user's own with that name stays (review of
# 13.12., Codex F-001).
if launcher_of_1_9; then
  rm -f -- "$BIN/sunshift"
elif [[ -e $BIN/sunshift || -L $BIN/sunshift ]]; then
  echo "Note: $BIN/sunshift is not the command Sunshift 1.9 made, so it stays."
fi
# Of the state only what the installer kept there: the install backup (its files are put back above) and the marks of
# the panel's Set up. A running pause, the calendars and the saved searches stay for the plugin.
rm -rf -- "$BACKUP" "$BACKUP.old"
rm -f -- "$STATE_ROOT/installed" "$STATE_ROOT/setup.log"

# Enabled once more: the plugin now also holds a service, and enabling it is what makes Omarchy hand its own night
# light (the key, the menu entries, the indicator) over to it. Its place in the bar stays.
if patiently omarchy plugin enable "$PLUGIN_ID"; then
  say "The update is finished. Sunshift now runs from the bar alone."
else
  echo "Error: the bar did not answer, so Omarchy's own night light is still in charge of the night-light key. Try again, or run: omarchy plugin enable $PLUGIN_ID" >&2
  exit 1
fi
