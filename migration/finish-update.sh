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
# It can be run again: what is already undone is left alone. Only what 1.9 wrote is changed or removed, judged by what
# it holds (migration/common.sh); a file or folder of the user's own at the same place stays, and what the user changed
# in 1.9's own stays too, or is kept under another name where it cannot stay in use. What would fail later
# (a menu block without its end mark, a hyprland.lua that cannot be written) is found before anything changes, and a
# step that fails stops the update with an error the panel shows: the install backup stays, and running it again once
# the cause is mended finishes it (release audit 14.12., A01, A02).

set -euo pipefail

SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

# shellcheck source=migration/common.sh
. "$SRC/common.sh"

# One option, --preview (the panel's "Show what will change"): the same script with the same decisions, but every step
# that would change something says "Would: <what>" instead and nothing is written, stopped or started. What the real
# run would stop at, the preview stops at too, with the same error. No other option: a typing mistake must not start it.
case ${1:-} in
  -h|--help) echo "Usage: finish-update.sh [--preview]"; exit 0 ;;
  --preview) PREVIEW=yes; shift ;;
esac
(( $# == 0 )) || { echo "Usage: finish-update.sh [--preview]" >&2; exit 2; }
if [[ -n $PREVIEW ]]; then
  say() { :; }  # its headings say what is being done, and nothing is
else
  one_at_a_time "${BASH_SOURCE[0]}" "$@"
fi
[[ -e $BACKUP/done ]] || echo "No install backup found in $BACKUP; removing the files of Sunshift 1.9 only."
# The service files of 1.9: without them systemd and hyprsunset's own service are left as they are. A run that ended
# after it removed them and before it told systemd left a mark in the install backup, so this one tells it.
units_removed=$BACKUP/units-removed
had_units=false
# A sunshift.service the user changed since still starts the program that goes below: it is stopped and disabled like
# 1.9's own, and its file is kept beside it.
changed_service=false
if unit_changed_1_9; then changed_service=true; fi
if unit_of_1_9 || $changed_service || dropin_of_1_9 || [[ ! -L $BACKUP && -f $units_removed && ! -L $units_removed ]]; then had_units=true; fi
# A sunshift.service that starts something else is a service of the user's own: it gets no stop, disable or removal.
own_service=false
if [[ -e $UNITS/sunshift.service || -L $UNITS/sunshift.service ]] && ! unit_of_1_9 && ! $changed_service; then own_service=true; fi

# Before anything changes: the steps below that change the user's own files must be able to succeed.
keep_line=false
if own_shortcuts; then keep_line=true; fi
# menu_rows: 0 when the menu file holds Sunshift's rows, 1 when it does not or there is none, 2 when that cannot be
# told: a file that cannot be read, or a link whose target cannot be reached right now (a drive not mounted) where 1.9
# reached it and wrote its rows (it saved that file), or where no backup says. Such a link is no "no file": once the
# target is back, it would bring the rows back, pointing at a command that is gone (external review of 2.1, F-007).
menu_rows() {
  if [[ -L $MENU && ! -e $MENU ]]; then
    [[ -e $BACKUP/omarchy-menu.jsonc || -L $BACKUP/omarchy-menu.jsonc || ! -e $BACKUP/done ]] && return 2
    return 1
  fi
  [[ -e $MENU ]] || return 1
  local found=0
  grep -q '// sunshift:begin' -- "$MENU" 2>/dev/null || found=$?
  return $(( found > 1 ? 2 : found ))
}
rows=0
menu_rows || rows=$?
if [[ $rows -eq 2 && -L $MENU && ! -e $MENU ]]; then
  echo "Error: $MENU links to a file that cannot be reached right now, so nothing was changed. Make it reachable (mount it, say), or remove the link if that file is gone for good, then try again." >&2
  exit 1
elif [[ $rows -eq 2 ]]; then
  echo "Error: $MENU cannot be read, so nothing was changed. Make it readable, then try again." >&2
  exit 1
fi
if [[ $rows -eq 0 ]] && ! python3 "$SRC/menu.py" removable "$MENU"; then
  echo "Error: Sunshift's rows in $MENU have no end mark, or are there more than once, so nothing was changed. Remove the rows between '// sunshift:begin' and '// sunshift:end' yourself, then try again." >&2
  exit 1
fi
lua=$HYPR/hyprland.lua
# Whether hyprland.lua loads Sunshift's shortcut file: 0 yes, 1 no. Anything else is no answer (the file cannot be
# read, python3 is missing): then nothing is changed, or the shortcut file would go while its line stays behind and
# Hyprland reports an error at every start (Codex re-audit 15.12., F-013). A link whose target is gone for the moment
# counts as a file that cannot be read, not as no file: once the target is back it would load the deleted file.
loads=1
if [[ -e $lua || -L $lua ]] && ! $keep_line; then
  loads=0
  python3 "$SRC/menu.py" required "$lua" 2>/dev/null || loads=$?
  if [[ $loads -gt 1 ]]; then
    echo "Error: $lua cannot be read, so nothing was changed. Make it readable, then try again." >&2
    exit 1
  fi
fi
if [[ $loads -eq 0 ]]; then
  target=$(readlink -f -- "$lua")
  if [[ ! -w $target || ! -w $(dirname -- "$target") ]]; then
    echo "Error: $lua cannot be written, so Sunshift's line could not be taken out of it and nothing was changed. Make it writable, then try again." >&2
    exit 1
  fi
fi

# changed_meanwhile <file>: something else saved a file of the user's between the look at it and its replacement
changed_meanwhile() {
  echo "Error: $1 was changed by something else just now, so it was left as it is. The install backup stays in $BACKUP. Try again." >&2
  exit 1
}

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
    if ! cp -pP -- "$BACKUP/$2" "$tmp"; then
      rm -f -- "$tmp"
      echo "Error: $1 could not be put back; the saved copy stays in $BACKUP/$2." >&2
      exit 1
    fi
    # Still only Sunshift's note, or saved by something else while the copy was made?
    if ! holds_note; then rm -f -- "$tmp"; changed_meanwhile "$1"; fi
    if ! mv -f -- "$tmp" "$1"; then
      rm -f -- "$tmp"
      echo "Error: $1 could not be put back; the saved copy stays in $BACKUP/$2." >&2
      exit 1
    fi
  elif [[ -e $BACKUP/$2.absent ]]; then
    rm -f -- "$1"
  fi
}

# Check both trees before stopping the service. Recheck at creation in case the folder changed.
mark_error() {
  echo "Error: the files of Sunshift 1.9 in $1 could not be marked for removal, so they stay. Make that folder writable and take away anything named $PROGRAM_MARK in it, then try again." >&2
  exit 1
}
check_mark() {
  local marker=$1/$PROGRAM_MARK
  if [[ ! -w $1 || ! -x $1 || -L $marker || ( -e $marker && ( ! -f $marker || ! -w $marker ) ) ]]; then
    mark_error "$1"
  fi
}
for folder in "$DATA" "$DATA.new"; do
  if program_of_1_9 "$folder"; then check_mark "$folder"; fi
done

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
was_running=false own_runs=false
if $own_service; then
  echo "Note: $UNITS/sunshift.service does not start the program of Sunshift 1.9, so it is neither stopped nor removed."
  if [[ $(systemctl --user is-active sunshift.service 2>/dev/null) == active ]]; then
    own_runs=true
    echo "Note: $UNITS/sunshift.service is running. If it runs a Sunshift of your own, the one in the bar cannot start beside it. To end it: systemctl --user disable --now sunshift.service"
  fi
  state=inactive
else
  state=$(systemctl --user is-active sunshift.service 2>/dev/null) || true
  [[ $state == active ]] && was_running=true
  # Without 1.9's file only a service that still runs is 1.9's (it runs until the next login); nothing else is asked
  # to stop.
  if unit_of_1_9 || $changed_service || [[ $state != inactive && $state != failed ]]; then
    if [[ -n $PREVIEW ]]; then
      # Only a service that runs is stopped; one whose state cannot be told stays "not stopped", as in the real run.
      case $state in
        active|activating|deactivating|reloading|refreshing) plan "Stop the background service of Sunshift 1.9"; state=inactive ;;
      esac
    else
      systemctl --user stop sunshift.service 2>/dev/null || true
      state=$(systemctl --user is-active sunshift.service 2>/dev/null) || true
    fi
  fi
fi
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
# A run cut off (a power cut, kill -9) as it put hyprsunset.conf back or began a copy beside it left that file behind,
# and no later run took it away (final review of 2.1, update-3; the first copy's bare name too, review of the texts). Only the names this script makes, only plain files,
# and only what is sure to be such a leftover: an empty file, or a temporary copy that holds a saved version. A file of
# the user's own stays, and so does a whole copy beside it, which put_beside below takes as made.
saved_versions=()
for version in "$BACKUP/hyprsunset.conf" "$latest" "$BACKUP"/hyprsunset.conf.earlier.*; do
  if [[ -f $version && ! -L $version ]]; then saved_versions+=("$version"); fi
done
holds_a_saved_version() {
  local version
  for version in "${saved_versions[@]}"; do cmp -s -- "$1" "$version" && return 0; done
  return 1
}
for left in "$conf".sunshift-??????; do
  if [[ -f $left && ! -L $left ]] && { [[ ! -s $left ]] || holds_a_saved_version "$left"; }; then drop "$left"; fi
done
for left in "$conf".before-sunshift "$conf".before-sunshift.??????; do
  if [[ -f $left && ! -L $left && ! -s $left ]] && ! holds_a_saved_version "$left"; then drop "$left"; fi
done
# The copies beside it are made first, while nothing is removed yet, and each one is checked: one that cannot be made
# stops the update, the copies made so far go, and every saved file stays (marketplace review of 1.9.2, #16856).
made=()
notes=()
was_made() {
  local name
  for name in "${made[@]}"; do [[ $name == "$1" ]] && return 0; done
  return 1
}
# put_beside <saved> <note before the copy's name> <note after it>: a copy of a saved hyprsunset.conf next to it, under a name
# not yet taken
put_beside() {
  local beside=$conf.before-sunshift there
  # A run that ended after its copies were made left them there, and the saved files stay until the end: the same
  # version is not put there a second time. Such a copy is not one of this run's, so a failure below leaves it.
  for there in "$beside" "$beside".*; do
    if [[ -e $there || -L $there ]] && same_as_saved "$there" "$1"; then
      notes+=("$2$there$3")
      return 0
    fi
  done
  # A free name, without making a file of it first: an empty one would be left behind if the run were cut off. In a
  # preview no copy is made, so the names it has chosen count as taken too.
  if [[ -e $beside || -L $beside ]] || was_made "$beside"; then
    beside=$(mktemp -u -- "$conf.before-sunshift.XXXXXX") || beside=
  fi
  if [[ -n $PREVIEW ]]; then
    plan "Copy $1 to $beside, so that no saved version is lost"
  elif [[ -z $beside ]] || ! cp -pP -- "$1" "$beside" 2>/dev/null; then
    [[ -z $beside ]] || rm -f -- "$beside"
    (( ${#made[@]} == 0 )) || rm -f -- "${made[@]}"
    stop_here "a copy of $1 could not be put beside $conf" "Every saved file stays in $BACKUP. Make $HYPR writable, then try again."
  fi
  made+=("$beside")
  notes+=("$2$beside$3")
}
if $has_latest && [[ -e $BACKUP/hyprsunset.conf || -L $BACKUP/hyprsunset.conf ]] && ! same_as_saved "$latest"; then
  # The newer one is put back only while hyprsunset.conf holds Sunshift's note (or is that newer one already); else
  # the file stays, and the note below says where the newer one went (final review of 2.1, update-2).
  ending=.
  if holds_note || same_as_saved "$conf" "$latest"; then ending='; your newer one is put back.'; fi
  put_beside "$BACKUP/hyprsunset.conf" "Note: the $conf you had before Sunshift is in " "$ending"
fi
# Versions saved by earlier updates and replaced by a newer one lie beside it too, after the one from before Sunshift (Fable on 1.9.2).
for earlier in "$BACKUP"/hyprsunset.conf.earlier.*; do
  [[ -e $earlier || -L $earlier ]] || continue
  put_beside "$earlier" "Note: a $conf saved by an earlier update is in " "."
done
written_through=
if [[ -L $conf && -e $saved && ! -L $saved ]] && cmp -s -- "$conf" <(hyprsunset_note); then
  # Up to 1.9.1 the installer wrote its note through a link of the user's: only they can say where the file belongs.
  put_beside "$saved" "" ""
  written_through=${notes[-1]}
  unset 'notes[-1]'
elif ! holds_note && [[ -e $saved || -L $saved ]] && ! same_as_saved "$conf" "$saved"; then
  put_beside "$saved" "Note: $conf was changed after Sunshift was installed, so it stays as it is. The file you had before is in " "."
fi
# keep_aside <file> <name>: the user's version of a file that goes below is kept beside it, under that name or the next
# free one (then in $aside). As a second name of the same file (a hard link): whole at every moment, whenever a run is
# cut off, and a name that already holds the same is one of an earlier run.
keep_aside() {
  local number=0
  aside=$2
  while [[ -e $aside || -L $aside ]] && ! same_as_saved "$aside" "$1"; do aside=$2.$((++number)); done
  if [[ -n $PREVIEW ]]; then
    plan "Keep your changed version of $1 as $aside"
  elif [[ ! -e $aside && ! -L $aside ]]; then
    ln -P -- "$1" "$aside" 2>/dev/null || not_kept "$1" "$aside"
    made+=("$aside")
  fi
}
# not_kept <what was changed> <where>: as stop_here, after the copies made so far are gone again
not_kept() {
  (( ${#made[@]} == 0 )) || rm -f -- "${made[@]}"
  if $was_running && ! systemctl --user start sunshift.service 2>/dev/null; then
    echo "Error: your changes to $1 could not be kept as $2, so nothing was changed, but the service of Sunshift 1.9 did not start again. Start it with 'systemctl --user start sunshift.service'." >&2
    exit 1
  fi
  echo "Error: your changes to $1 could not be kept as $2, so nothing was changed. Make that folder writable, then try again." >&2
  exit 1
}
if $changed_service; then
  keep_aside "$UNITS/sunshift.service" "$UNITS/sunshift.service.before-sunshift-2"
  kept_service=$aside
fi
# Only the answer "no line of the user's own" (exit 1) lets the block go without a copy of the file.
own=1
if [[ $rows -eq 0 ]]; then
  own=0
  python3 "$SRC/menu.py" own-rows "$MENU" || own=$?
fi
if [[ $own -ne 1 ]]; then
  # Beside the file itself, where the menu file is a link to it.
  real=$(readlink -f -- "$MENU")
  keep_aside "$real" "$real.before-sunshift-2"
  kept_menu=$aside
fi
# Files of the old program the user changed: into a folder of their own beside it, where no clean-up in the docs comes by.
kept_files=$DATA-changed-files number=0
while [[ -L $kept_files || ( -e $kept_files && ! -d $kept_files ) ]]; do kept_files=$DATA-changed-files.$((++number)); done
programs=()
for folder in "$DATA" "$DATA.new"; do
  if program_of_1_9 "$folder" || program_being_removed "$folder"; then programs+=("$folder"); fi
done
if (( ${#programs[@]} > 0 )) && ! python3 -I "$SRC/changed.py" ${PREVIEW:+--preview} "$SRC/program-of-1-9.sha256" "$kept_files" "${programs[@]}"; then
  not_kept "$DATA" "$kept_files"
fi
(( ${#notes[@]} == 0 )) || printf '%s\n' "${notes[@]}"
if [[ -n $written_through ]]; then
  echo "Note: $conf is a link, and an older Sunshift wrote its two lines into the file it leads to, so that file stays as it is. Your settings from before are in $written_through: copy them back into it."
fi
if $changed_service; then
  echo "Note: $UNITS/sunshift.service was changed since Sunshift 1.9 wrote it. Its program goes, so the service ends, and your version is kept as $kept_service."
elif [[ ! -e $UNITS/sunshift.service && ! -L $UNITS/sunshift.service ]]; then
  # A run before this one was cut off, or failed, after it had kept the service: its words may not have been seen.
  for kept in "$UNITS"/sunshift.service.before-sunshift-2*; do
    [[ -e $kept || -L $kept ]] || continue
    echo "Note: your version of $UNITS/sunshift.service from an earlier run is kept as $kept."
  done
fi
if [[ $own -ne 1 ]]; then
  echo "Note: lines between Sunshift's marks in $MENU were your own, and they go with Sunshift's rows. The file as it was is kept as $kept_menu."
fi
if [[ -d $kept_files ]]; then
  echo "Note: files of the program of Sunshift 1.9 that you changed are in $kept_files. Nothing uses them any more."
fi
# The mark for a next run, before the first service file goes (see had_units above). It lies in the install backup
# and goes with it; without a backup the folder is made for it, which the mark then says, so that the folder goes
# with the mark. Where it cannot be written, the update goes on.
if [[ -z $PREVIEW ]] && $had_units && [[ ! -L $BACKUP && ! -e $units_removed ]]; then
  if [[ -d $BACKUP ]]; then
    : > "$units_removed" || true
  elif mkdir -p -- "$BACKUP"; then
    echo made > "$units_removed" || true
  fi
fi 2>/dev/null
if $changed_service && [[ -z $PREVIEW ]] && ! same_as_saved "$UNITS/sunshift.service" "$kept_service"; then changed_meanwhile "$UNITS/sunshift.service"; fi
if unit_of_1_9 || $changed_service; then
  [[ -n $PREVIEW ]] || systemctl --user disable sunshift.service 2>/dev/null || true
  drop "$UNITS/sunshift.service"
fi
dropin=$UNITS/hyprsunset.service.d/sunshift.conf
if dropin_of_1_9; then
  drop "$dropin"
elif [[ -e $dropin || -L $dropin ]]; then
  echo "Note: $dropin is not the file Sunshift 1.9 wrote, or was changed since, so it stays."
fi
if [[ -n $PREVIEW ]]; then
  # The folder goes when nothing but the file of 1.9 is in it (rmdir takes an empty folder only).
  dropins=$UNITS/hyprsunset.service.d
  if [[ -d $dropins && ! -L $dropins ]]; then
    others=$(ls -A -- "$dropins" 2>/dev/null) || others=x
    if dropin_of_1_9; then others=$(printf '%s\n' "$others" | grep -vxF sunshift.conf || true); fi
    [[ -n $others ]] || plan "Remove $dropins"
  fi
else
  rmdir -- "$UNITS/hyprsunset.service.d" 2>/dev/null || true
fi
if $has_latest && [[ -z $PREVIEW ]]; then
  rm -f -- "$BACKUP/hyprsunset.conf" "$BACKUP/hyprsunset.conf.absent"
  mv -f -- "$latest" "$BACKUP/hyprsunset.conf"
fi
if holds_note && [[ -n $PREVIEW ]]; then
  # What restore does, and the removal after it: the saved file goes back, a file that was none is removed, and a file
  # that is still only Sunshift's note goes.
  if [[ -e $saved || -L $saved ]]; then
    if [[ ! -L $saved ]] && cmp -s -- "$saved" <(hyprsunset_note); then
      plan "Remove $conf"
    else
      plan "Put back $conf as it was before Sunshift 1.9"
    fi
  elif [[ -e $BACKUP/hyprsunset.conf.absent ]]; then
    drop "$conf"
  elif [[ ! -L $conf ]] && cmp -s -- "$conf" <(hyprsunset_note); then
    drop "$conf"
  fi
elif holds_note; then
  restore "$conf" hyprsunset.conf
  # Without a backup the note is still there, and it is Sunshift's own file.
  if [[ ! -L $conf ]] && cmp -s -- "$conf" <(hyprsunset_note); then rm -f -- "$conf"; fi
fi
if $had_units && [[ -n $PREVIEW ]]; then
  plan "Tell systemd that the service files are gone"
  if [[ -e $BACKUP/hyprsunset-was-active || ! -e $BACKUP/done ]]; then
    plan "Start hyprsunset's own service again, as it ran before Sunshift 1.9"
  else
    plan "Stop hyprsunset's own service, as it was before Sunshift 1.9"
  fi
elif $had_units; then
  # Once the service is confirmed stopped, a systemd that stops answering does not stop the update (Fable R-010).
  # Not told, the mark stays: a run that stops before the install backup goes leaves it, so the next run asks systemd
  # again. Once the backup is gone (a run that finished, or one the bar stopped at its very last step), the note below
  # asks the user to run daemon-reload (final review of 2.1, update-1).
  reloaded=true
  systemctl --user daemon-reload || { reloaded=false; echo "Note: systemd did not answer; run 'systemctl --user daemon-reload' in your desktop session."; }
  # hyprsunset as it ran before Sunshift 1.9: as a service of its own, or not at all. Sunshift starts one itself when
  # none runs.
  if [[ -e $BACKUP/hyprsunset-was-active || ! -e $BACKUP/done ]]; then
    systemctl --user restart hyprsunset.service || true
  else
    systemctl --user stop hyprsunset.service || true
  fi
  # Told: a next run need not tell it again.
  if $reloaded && [[ ! -L $BACKUP && -f $units_removed && ! -L $units_removed ]]; then
    mark=$(cat -- "$units_removed" 2>/dev/null) || mark=
    rm -f -- "$units_removed"
    if [[ $mark == made ]]; then rmdir -- "$BACKUP" 2>/dev/null || true; fi
  fi
fi

# The panel install.sh put in place (sunshift.panel). The plugin itself keeps its place; where only the old panel is in
# the bar, the plugin takes its place first.
if panel_of_1_9 "$PLUGIN" || placed sunshift.panel; then
  say "Removing the panel of Sunshift 1.9 from the bar"
  if [[ -n $PREVIEW ]]; then
    if placed sunshift.panel; then
      if ! placed "$PLUGIN_ID"; then plan "Put Sunshift in the bar in the place of the panel of Sunshift 1.9"; fi
      plan "Take the panel of Sunshift 1.9 out of the bar"
    fi
  elif placed sunshift.panel && ! placed "$PLUGIN_ID"; then
    patiently omarchy plugin enable "$PLUGIN_ID" --after sunshift.panel || true
  fi
  if [[ -n $PREVIEW ]]; then
    :
  elif [[ -e $SHELL_JSON ]] && ! jq empty "$SHELL_JSON" >/dev/null 2>&1 || ! panel_of_1_9 "$PLUGIN"; then
    # A broken bar file, or a panel whose folder is gone (Omarchy does not know it then; Neon on 1.9.2, F-009):
    # asking again does not mend it, so ask once and go on.
    omarchy plugin disable sunshift.panel >/dev/null 2>&1 || true
  else
    patiently omarchy plugin disable sunshift.panel || true
  fi
  if panel_unchanged_1_9 "$PLUGIN"; then
    remove_known "$PLUGIN" Panel.qml manifest.json
  elif panel_of_1_9 "$PLUGIN"; then
    echo "Note: $PLUGIN holds a panel that was changed since Sunshift 1.9 put it there, so it stays."
  fi
  [[ -n $PREVIEW ]] || omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true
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
    if [[ -n $PREVIEW ]]; then
      plan "Remember where Omarchy's night-light icon was, in $memory"
    elif mkdir -p -- "$STATE_ROOT" && tmp=$(mktemp "$STATE_ROOT/.tmp-XXXXXX") &&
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
# The shortcut file only when it is the one 1.9 wrote: one of the user's own with that name, or one with lines of the
# user's added, stays, as the command does below. The line that loads it goes first, and the file only once the line
# is gone: the other way round Hyprland would fail to load a file that is no longer there (release audit 14.12., A02).
if $keep_line; then
  echo "Note: $HYPR/sunshift.lua is not the shortcut file Sunshift 1.9 wrote, or holds lines of your own, so it stays, and so does the line in hyprland.lua that loads it."
  if launcher_of_1_9 && grep -qF '/.local/bin/sunshift' -- "$HYPR/sunshift.lua" 2>/dev/null; then
    echo "Note: the shortcuts in $HYPR/sunshift.lua that run the command of Sunshift 1.9 do nothing any more, because that command goes. You can delete those lines; the panel can add the Super + brightness keys again."
  fi
elif [[ -e $lua || -L $lua ]]; then
  loads=0
  python3 "$SRC/menu.py" required "$lua" || loads=$?
  if [[ $loads -gt 1 ]]; then
    echo "Error: $lua cannot be read any more, so Sunshift's line and its shortcut file stay. The install backup stays in $BACKUP. Make it readable, then try again." >&2
    exit 1
  fi
  if [[ $loads -eq 0 ]]; then
    changed_hypr=true
    # Also a line that lost its final newline, was indented or edited (Neon F-007, Fable R-009).
    # A step after the first change that fails stops here: nothing more is changed, and the install backup stays.
    # The shortcut file goes only once a last look finds the line gone (1); "could not read it" (2) is no answer.
    gone=0 taken=0
    if [[ -n $PREVIEW ]]; then
      plan "Take the line that loads Sunshift's shortcut file out of $lua"
      gone=1
    else
      python3 "$SRC/menu.py" unrequire "$lua" || taken=$?
      [[ $taken -ne 3 ]] || changed_meanwhile "$lua"
      if [[ $taken -eq 0 ]]; then python3 "$SRC/menu.py" required "$lua" || gone=$?; fi
    fi
    if [[ $gone -ne 1 ]]; then
      echo "Error: Sunshift's line could not be taken out of $lua. The install backup stays in $BACKUP. Mend that, then try again." >&2
      exit 1
    fi
  fi
fi
if shortcuts_of_1_9 && ! $keep_line; then
  changed_hypr=true
  drop "$HYPR/sunshift.lua"
fi

rows=0
menu_rows || rows=$?
if [[ $rows -eq 2 ]]; then
  echo "Error: $MENU cannot be read or reached any more, so Sunshift's rows stay in it. The install backup stays in $BACKUP. Make it readable, then try again." >&2
  exit 1
fi
# The menu file as it is, or in a preview as it will be once the rows are out.
menu_text() {
  if [[ -n $PREVIEW && $rows -eq 0 ]]; then python3 "$SRC/menu.py" removed "$MENU"; else cat -- "$MENU"; fi
}
if [[ $rows -eq 0 && -n $PREVIEW ]]; then
  plan "Take Sunshift's rows out of $MENU"
elif [[ $rows -eq 0 ]]; then
  taken=0
  python3 "$SRC/menu.py" remove "$MENU" || taken=$?
  [[ $taken -ne 3 ]] || changed_meanwhile "$MENU"
  if [[ $taken -ne 0 ]] || grep -q '// sunshift:begin' "$MENU"; then
    echo "Error: Sunshift's rows could not be taken out of $MENU. The install backup stays in $BACKUP. Remove the rows between '// sunshift:begin' and '// sunshift:end' yourself, then try again." >&2
    exit 1
  fi
fi
# What 1.9 left around its rows, by its install backup. Looked at in every run, not only in the one that took the rows
# out: a run cut off right after that finds no rows the next time, and the backup, which goes at the end, was then
# the last copy of the file as it was (Codex release review 15.12., F-004).
# only_braces_added: the menu file is the saved one and the braces 1.9 added below it
only_braces_added() {
  [[ -e $BACKUP/omarchy-menu.jsonc ]] && { cmp -s <(menu_text) <(cat "$BACKUP/omarchy-menu.jsonc"; printf '{\n}\n') ||
                                             cmp -s <(menu_text) <(cat "$BACKUP/omarchy-menu.jsonc"; printf '\n{\n}\n'); }
}
if [[ -e $MENU ]]; then
  # A copy a run cut off left beside the real file (below): empty, or the saved one (final review of 2.1, update-3).
  for left in "$(readlink -f -- "$MENU")".??????.sunshift-new; do
    if [[ -f $left && ! -L $left ]] && { [[ ! -s $left ]] || cmp -s -- "$left" "$BACKUP/omarchy-menu.jsonc"; }; then drop "$left"; fi
  done
  # Sunshift made the file, or added the braces to one that had none.
  # A link is the user's (Sunshift makes a plain file): it stays, also when only the braces are left (F-004).
  if [[ ! -L $MENU && -e $BACKUP/omarchy-menu.jsonc.absent && $(menu_text | tr -d '[:space:]') == '{}' ]]; then
    drop "$MENU"
  elif only_braces_added; then
    if [[ -n $PREVIEW ]]; then
      plan "Put back $MENU as it was before Sunshift 1.9"
    else
      # Through a copy beside it, moved into place: the file is whole at every moment, as it was or as it will be.
      real=$(readlink -f -- "$MENU")
      if copy=$(mktemp "$real.XXXXXX.sunshift-new") && cp -p -- "$BACKUP/omarchy-menu.jsonc" "$copy" &&
        { only_braces_added || { rm -f -- "$copy"; changed_meanwhile "$MENU"; }; } && mv -f -- "$copy" "$real"; then :
      else
        rm -f -- "${copy:-}"
        echo "Error: $MENU could not be put back; the saved copy stays in $BACKUP/omarchy-menu.jsonc." >&2
        exit 1
      fi
    fi
  fi
fi
# Only when a shortcut file or its line went: a reload nobody needs would only make the screen flicker.
if $changed_hypr; then
  if [[ -n $PREVIEW ]]; then plan "Reload Hyprland's settings"; else hyprctl reload >/dev/null 2>&1 || true; fi
fi

say "Removing the program of Sunshift 1.9"
# With it the program and panel an update cut off had staged (Fable on 1.9.2). The plugin's own folder is not touched.
# A folder of that name that does not hold 1.9's program is the user's own and stays.
for folder in "$DATA" "$DATA.new"; do
  if program_of_1_9 "$folder"; then
    # Marked before the first file goes, never through a link: without the mark a run cut off after VERSION left a
    # folder no later run knew as 1.9's. A mark that cannot be written (a link in its place, or no free inode while
    # removing still works) keeps every file (CodeRabbit on the F-006 fix).
    # (A preview leaves no mark: it writes nothing.)
    check_mark "$folder"
    if [[ -z $PREVIEW && ! -e $folder/$PROGRAM_MARK ]]; then
      (set -C; : > "$folder/$PROGRAM_MARK") 2>/dev/null || mark_error "$folder"
    fi
    remove_known "$folder" "${PROGRAM_FILES[@]}"
  elif program_being_removed "$folder"; then
    remove_known "$folder" "${PROGRAM_FILES[@]}"  # a run cut off as it removed them
  elif [[ -e $folder || -L $folder ]]; then
    echo "Note: $folder is not the program Sunshift 1.9 installed, so it stays."
  fi
done
staged=$CONFIG_HOME/omarchy/.sunshift.panel.new
if panel_unchanged_1_9 "$staged"; then
  remove_known "$staged" Panel.qml manifest.json
elif panel_of_1_9 "$staged"; then
  echo "Note: $staged holds a panel that was changed since Sunshift 1.9 staged it, so it stays."
elif [[ -e $staged || -L $staged ]]; then
  echo "Note: $staged is not a panel Sunshift 1.9 staged, so it stays."
fi
# The command only when it is the one 1.9 wrote: a file or link of the user's own with that name stays (review of
# 13.12., Codex F-001).
if launcher_of_1_9; then
  drop "$BIN/sunshift"
elif [[ -e $BIN/sunshift || -L $BIN/sunshift ]]; then
  echo "Note: $BIN/sunshift is not the command Sunshift 1.9 made, so it stays."
fi
# Of the state only what the installer kept there: the install backup (its files are put back above) and the marks of
# the panel's Set up. A running pause, the calendars and the saved searches stay for the plugin.
# The backup goes last, once every step above has succeeded; files in it that 1.9 did not put there stay.
for folder in "$BACKUP" "$BACKUP.old"; do
  if backup_of_1_9 "$folder"; then remove_known "$folder" "${BACKUP_FILES[@]}"; fi
done
drop "$STATE_ROOT/installed" "$STATE_ROOT/setup.log"

if [[ -n $PREVIEW ]]; then
  plan "Enable Sunshift in the bar once more, so that it takes over the night-light key from Omarchy"
  exit 0
fi

# Enabled once more: the plugin now also holds a service, and enabling it is what makes Omarchy hand its own night
# light (the key, the menu entries, the indicator) over to it. Its place in the bar stays.
if patiently omarchy plugin enable "$PLUGIN_ID"; then
  if $own_runs; then say "The update is finished."; else say "The update is finished. Sunshift now runs from the bar alone."; fi
else
  echo "Error: the bar did not answer, so Omarchy's own night light is still in charge of the night-light key. Try again, or run: omarchy plugin enable $PLUGIN_ID" >&2
  exit 1
fi
