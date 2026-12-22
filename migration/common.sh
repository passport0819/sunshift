#!/bin/bash
# Where Sunshift 1.9.x was installed, shared by check.sh and finish-update.sh (sourced, not run). Taken from the
# installer of 1.9.3, so the update undoes exactly what that installer did.

# These are read by the scripts that source this file.
# shellcheck disable=SC2034
CONFIG_HOME=${XDG_CONFIG_HOME:-$HOME/.config}
DATA=${XDG_DATA_HOME:-$HOME/.local/share}/sunshift
STATE_ROOT=${XDG_STATE_HOME:-$HOME/.local/state}/sunshift
# The status, in memory: the session's runtime folder, else the user's own one as systemd makes it, else none (the
# same choice as share/sunshift.py).
if [[ ${XDG_RUNTIME_DIR:-} == /* ]]; then
  RUNTIME=$XDG_RUNTIME_DIR/sunshift
elif [[ -d /run/user/$(id -u) && -O /run/user/$(id -u) ]]; then
  RUNTIME=/run/user/$(id -u)/sunshift
else
  RUNTIME=
fi
BIN=$HOME/.local/bin
UNITS=$CONFIG_HOME/systemd/user
PLUGINS=$CONFIG_HOME/omarchy/plugins
PLUGIN=$PLUGINS/sunshift.panel  # the panel the install.sh of 1.9.x put in place
PLUGIN_ID=passport0819.sunshift  # the id of the whole repository as a plugin
HYPR=$CONFIG_HOME/hypr
MENU=$CONFIG_HOME/omarchy/extensions/omarchy-menu.jsonc
SHELL_JSON=$CONFIG_HOME/omarchy/shell.json
BACKUP=$STATE_ROOT/install-backup

# placed <id>: the bar settings hold this widget
placed() { jq -e --arg id "$1" '[.. | objects | select(.id? == $id)] | length > 0' "$SHELL_JSON" >/dev/null 2>&1; }

# The note the install.sh of 1.9.x wrote into hyprsunset.conf. The earlier file is put back only while it still holds
# exactly this note.
hyprsunset_note() {
  printf '%s\n' '# Temperature is managed by Sunshift.' \
    '# Your previous settings are saved in ~/.local/state/sunshift/install-backup.'
}

# same_as_saved <file> [saved]: it is what the install backup holds for hyprsunset.conf (or the given saved copy); a
# link only as the same link
same_as_saved() {
  local saved=${2:-$BACKUP/hyprsunset.conf}
  [[ -e $saved || -L $saved ]] || return 1
  if [[ -L $1 || -L $saved ]]; then
    [[ -L $1 && -L $saved && $(readlink -- "$1") == "$(readlink -- "$saved")" ]]
  else
    cmp -s -- "$1" "$saved"
  fi
}

# launcher_of_1_9: ~/.local/bin/sunshift is the command the install.sh of 1.9.x wrote, by its content. Another file or a
# link of that name is the user's own and stays. Two forms: 1.3 to 1.9.1 ran the program as a script, 1.9.2 to 1.9.4
# import it. The folder written into it is not compared: it was the one of the install, which may differ from today's.
launcher_of_1_9() {
  local f=$BIN/sunshift first second more
  [[ -f $f && ! -L $f ]] && (( $(stat -c %s -- "$f" 2>/dev/null || echo 4096) < 4096 )) || return 1
  { IFS= read -r first && IFS= read -r second && ! IFS= read -r more && [[ -z $more ]]; } 2>/dev/null < "$f" || return 1
  [[ $first == '#!/bin/sh' ]] || return 1
  # Each form whole, up to the folder: two lines that start a program of the user's own are not 1.9's.
  [[ $second == "exec /usr/bin/python3 -P -c 'import sys; sys.argv[0] = \"sunshift\"; sys.path.insert(0, \""*"\"); import sunshift; sunshift.main()' \"\$@\"" ||
     $second == "exec /usr/bin/python3 '"*"/sunshift/sunshift.py' \"\$@\"" ]]
}

# launcher_folder: the program folder written into that command, in either of its forms (jq quoted it with @sh, the
# newer form as JSON within)
launcher_folder() {
  launcher_of_1_9 || return 1
  local second quote="'\\''"
  second=$(sed -n 2p -- "$BIN/sunshift")
  second=${second//"$quote"/"'"}
  if [[ $second == 'exec /usr/bin/python3 -P -c '* ]]; then
    second=${second#*'sys.path.insert(0, '}
    jq -r . <<<"${second%'); import sunshift; '*}" 2>/dev/null
  else
    second=${second#*"python3 '"}
    printf '%s\n' "${second%"/sunshift.py' "*}"
  fi
}

# program_of_1_9 <folder>: it is the program the install.sh of 1.9.x put in place (or had staged beside it): from 1.3
# on it held the program, its sun times and its version, and the program names hyprsunset. Another folder of that
# name, also one with a file called like one of these, or a link, is the user's own and stays.
program_of_1_9() {
  [[ -d $1 && ! -L $1 && -f $1/sunshift.py && -f $1/solar.py && -f $1/VERSION ]] &&
    grep -q -m1 hyprsunset -- "$1/sunshift.py" 2>/dev/null
}

# The mark finish-update.sh leaves in such a folder before its first file goes, removed with the last one: a run cut off
# (a power cut, kill -9) while the three files above went one by one is finished by the next run, and the panel still
# offers it (external review of 2.1, F-006).
PROGRAM_MARK=.sunshift-1.9-removing
# program_being_removed <folder>: a folder, not a link, that holds that mark as a plain file
program_being_removed() { [[ -d $1 && ! -L $1 && -f $1/$PROGRAM_MARK && ! -L $1/$PROGRAM_MARK ]]; }

# Every check below decides by what a file holds, never by its name alone: a file or folder of the user's own at one
# of these places is not 1.9's, and check.sh and finish-update.sh use the same rules (release audit 14.12., A01).

# The service file every install.sh from 1.3 to 1.9.4 wrote, but for its ExecStart line (the folder in it is the one
# of that install).
unit_text() {
  printf '%s\n' '[Unit]' 'Description=Sunshift automatic screen color temperature' \
    '# Wants, not Requires: Sunshift restarts hyprsunset itself and must not be restarted with it.' \
    'Wants=hyprsunset.service' 'After=hyprsunset.service graphical-session.target' 'PartOf=graphical-session.target' \
    'ConditionEnvironment=WAYLAND_DISPLAY' '' '[Service]' 'Type=simple' 'Restart=on-failure' 'RestartSec=3' \
    'TimeoutStopSec=6' '' '[Install]' 'WantedBy=graphical-session.target'
}
# bare <text>: without quotes and backslashes, so that a path compares the same however it was quoted
bare() { printf '%s' "${1//[\"\'\\]/}"; }
# unit_starts_1_9: the one start command of sunshift.service runs the program of 1.9: the sunshift.py in today's
# program folder or in the one its command names (another than today's when XDG_DATA_HOME was set for the install), or
# that command itself, also through another command (nice, sh -c). Read as systemd reads it: a backslash at the end
# goes on in the next line, %h and ${HOME} are the home folder, %% and $$ are one sign, and a sign such as - may stand
# first. A command that only reads the program (nothing behind it, where `daemon` stands) does not run it. A sunshift.py in any other folder is the user's (a checkout, say), and so is one in these folders that is not
# 1.9's.
unit_starts_1_9() {
  local line folder
  line=$(sed -e ':a' -e '/\\$/{N;s/\\\n/ /;ba' -e '}' -- "$UNITS/sunshift.service" 2>/dev/null |
    grep -E '^[[:space:]]*ExecStart[[:space:]]*=[[:space:]]*[^[:space:]]') || return 1
  [[ $line != *$'\n'* ]] || return 1
  line=${line#*=} line=${line#"${line%%[![:space:]]*}"} line=${line#"${line%%[!-@:+\!|]*}"}
  line=${line//%%/$'\1'} line=${line//%h/"$HOME"} line=${line//$'\1'/%} line=${line//\$\$/$'\1'}
  line=${line//\$\{HOME\}/"$HOME"} line=${line//\$HOME\//"$HOME"/} line=${line//$'\1'/\$}
  printf -v line %b "$line"  # \x20 and the like
  line=" $(bare "$line") "
  for folder in "$DATA" "$(launcher_folder)"; do
    [[ -n $folder && $line == *" $(bare "$folder")/sunshift.py "?* ]] || continue
    [[ ! -e $folder/sunshift.py ]] || program_of_1_9 "$folder" || program_being_removed "$folder" || continue
    return 0
  done
  launcher_of_1_9 && [[ $line == *" $(bare "$BIN/sunshift") "?* ]]
}
# unit_of_1_9: sunshift.service is the one every install.sh from 1.3 to 1.9.4 wrote, as written: the same lines, and
# a start command that runs its program (the folder in it may be quoted, with systemd's backslash escapes: 1.9 wrote a
# " in the folder as \", external review of 2.1, F-008).
unit_of_1_9() {
  local f=$UNITS/sunshift.service
  [[ -f $f && ! -L $f ]] || return 1
  [[ $(grep -c '^ExecStart=' -- "$f" 2>/dev/null) == 1 ]] &&
    grep -qE '^ExecStart=/usr/bin/python3 ("([^"\\]|\\.)*/sunshift\.py"|[^ "]*/sunshift\.py) daemon$' -- "$f" 2>/dev/null &&
    ! grep -qE '^ExecStart=.*(%h|\$\{?HOME)' -- "$f" 2>/dev/null &&  # 1.9 wrote the folder out
    cmp -s <(grep -v '^ExecStart=' -- "$f" 2>/dev/null) <(unit_text) && unit_starts_1_9
}
# unit_changed_1_9: a sunshift.service with a line added, changed or taken out (or a link to such a file) that still
# starts the program of 1.9. It ends with that program, but the file is the user's now: finish-update.sh keeps it under
# another name (marketplace review of 2.0, 14.12.). Any other sunshift.service is a service of the user's own.
unit_changed_1_9() { ! unit_of_1_9 && unit_starts_1_9; }

# The drop-in for hyprsunset's service, the same from 1.3 to 1.9.4.
dropin_text() {
  printf '%s\n' '[Service]' 'ExecStart=' 'ExecStart=/usr/bin/hyprsunset --identity' 'Restart=on-failure' 'RestartSec=2'
}
dropin_of_1_9() {
  local f=$UNITS/hyprsunset.service.d/sunshift.conf
  [[ -f $f && ! -L $f ]] && cmp -s -- "$f" <(dropin_text)
}

# panel_of_1_9 <folder>: the bar panel install.sh put in place (or had staged): a folder, not a link, whose manifest
# names the panel sunshift.panel.
panel_of_1_9() {
  [[ -d $1 && ! -L $1 && -f $1/manifest.json ]] && jq -e '.id == "sunshift.panel"' "$1/manifest.json" >/dev/null 2>&1
}

# sha_known <file> <name>: the file is, byte for byte, the Panel.qml or manifest.json of a release of 1.9 (or 1.8.x) that
# wrote a panel folder (migration/panels-of-1-9.sha256). A link is not.
sha_known() {
  local sum
  [[ -f $1 && ! -L $1 ]] && sum=$(sha256sum -- "$1" 2>/dev/null) || return 1
  grep -qx -- "${sum%% *}  $2" "$(dirname "${BASH_SOURCE[0]}")/panels-of-1-9.sha256" 2>/dev/null
}

# panel_unchanged_1_9 <folder>: panel_of_1_9, and its manifest and its Panel.qml (when there is one) are still as the
# installer wrote them. A panel the user changed is theirs: finish-update.sh leaves the whole folder, and check.sh does
# not offer the update for it (marketplace review of 2.0, 14.12.). Files added beside them do not count here: they are
# no reason to keep the two files of 1.9, as the folder then stays anyway.
panel_unchanged_1_9() {
  panel_of_1_9 "$1" && sha_known "$1/manifest.json" manifest.json &&
    { [[ ! -e $1/Panel.qml && ! -L $1/Panel.qml ]] || sha_known "$1/Panel.qml" Panel.qml; }
}

# What install.sh of 1.3 to 1.9.4 kept in the install backup, and the mark finish-update.sh leaves there between
# removing the service files of 1.9 and telling systemd (units-removed).
BACKUP_FILES=('done' hyprsunset.conf hyprsunset.conf.absent hyprsunset.conf.latest 'hyprsunset.conf.earlier.*'
  hyprsunset-was-active indicator-items.json indicators.absent nightlight-hidden omarchy-menu.jsonc
  omarchy-menu.jsonc.absent hyprland.lua hyprland.lua.absent units-removed)

# backup_of_1_9 <folder>: an install backup of 1.9, by the files it holds; a folder with none of them is not.
backup_of_1_9() {
  [[ -d $1 && ! -L $1 ]] || return 1
  local name file
  for name in "${BACKUP_FILES[@]}"; do
    for file in "$1"/$name; do
      [[ -e $file || -L $file ]] && return 0
    done
  done
  return 1
}

# What install.sh of 1.3 to 1.9.4 put into the program folder (share/ of that version and the command beside it), and
# what the program made there itself.
PROGRAM_FILES=(places.py places/areas.tsv.gz places/countries.tsv places/places.tsv.gz places/postcodes.tsv.gz
  places/SOURCE.json 'places/index-*.sqlite' 'places/index-*.sqlite-*' 'places/.index*'
  vendor/SOURCE.json vendor/astral/__init__.py vendor/astral/julian.py vendor/astral/sun.py
  # 1.3 to 1.7.2 shipped the whole library
  vendor/astral/__main__.py vendor/astral/geocoder.py vendor/astral/location.py vendor/astral/moon.py
  vendor/astral/sidereal.py vendor/astral/table4.py
  vendor/astral-3.2.dist-info/LICENSE omarchy-bin/omarchy-toggle-nightlight uninstall.sh
  installer/common.sh installer/menu.py
  # Last, what program_of_1_9 knows the folder by: a run that failed before them is finished by the next one, and after
  # them the mark that knows it while they go.
  VERSION solar.py sunshift.py "$PROGRAM_MARK")

# remove_known <folder> <name or pattern>...: removes these files from the folder, their compiled copies, and each
# folder once it is empty (migration/cleanup.py). Only single files, never a whole folder, and never through a link:
# anything else in it is the user's and stays, and so does the folder, with a note. A file that cannot be removed
# stops the update; the line before the error names it. A folder in it that cannot be opened does not: it may be the
# user's, so it stays whole, and a note says that files of 1.9 may be left in it.
remove_known() {
  python3 -I "$(dirname "${BASH_SOURCE[0]}")/cleanup.py" ${PREVIEW:+--preview} "$@" || {
    echo "Error: the files of Sunshift 1.9 in $1 could not all be removed. Make that folder and the folders in it writable, then try again." >&2
    exit 1
  }
}

# own_shortcuts: hypr/sunshift.lua is there and is not 1.9's. The line in hyprland.lua that loads it is then the
# user's too, so it is neither a leftover nor taken out.
own_shortcuts() { [[ -e $HYPR/sunshift.lua || -L $HYPR/sunshift.lua ]] && ! shortcuts_of_1_9; }

# shortcuts_of_1_9: hypr/sunshift.lua is the shortcut file the install.sh of 1.9.x wrote, by the note it starts with
# (the same from 1.3 to 1.9.4), and holds no line of the user's own (release audit 14.12., A15). Another file, one with
# lines added, or a link of that name is the user's own and stays.
shortcuts_of_1_9() {
  local f=$HYPR/sunshift.lua first
  [[ -f $f && ! -L $f ]] || return 1
  IFS= read -r first 2>/dev/null < "$f" || [[ -n $first ]] || return 1
  [[ $first == "-- Written by Sunshift's install.sh, removed by uninstall.sh." ]] || return 1
  # Only the answer "no line of the user's own" (exit 1) makes it 1.9's: a check that could not run (no python3,
  # a signal) leaves the file alone (F-012).
  local answer=0
  python3 "$(dirname "${BASH_SOURCE[0]}")/menu.py" own-lines "$f" 2>/dev/null || answer=$?
  [[ $answer -eq 1 ]] || return 1
  # Python itself ends with 1 on an error it did not catch; own-lines catches the ones reading can raise.
}

# The preview of finish-update.sh ("finish-update.sh --preview", the panel's "Show what will change"): the same script,
# the same decisions, but every step that would change something says "Would: <what>" instead, and nothing is written.
# PREVIEW is set (to "yes") by finish-update.sh; empty is a real run. Both go through the helpers below, so the rule
# for what is removed lives in one place (migration/cleanup.py, the checks above, and these).
PREVIEW=
# plan <text>: one line of the preview
plan() { printf 'Would: %s\n' "$*"; }
# drop <path>...: remove the files and links that are there, or in a preview say that they would go. Single files and
# links only, never a folder.
drop() {
  local path
  for path in "$@"; do
    if [[ -n $PREVIEW ]]; then
      [[ -e $path || -L $path ]] && plan "Remove $path"
    else
      rm -f -- "$path"
    fi
  done
  return 0
}

say() { printf '\033[1m%s\033[0m\n' "$*"; }

# one_at_a_time <script> [arguments]: the install.sh and uninstall.sh of 1.9.x and this update work on the same
# folders, so only one of them runs at a time (Neon on 1.9.2, F-003). The script is run once more under the lock
# those scripts use, in the session's runtime folder; flock keeps the lock itself (-o), so nothing the script starts,
# such as the bar, holds it on. Without that folder or flock: no lock.
one_at_a_time() {
  [[ -z ${SUNSHIFT_SETUP_LOCKED:-} ]] || return 0
  local folder=${RUNTIME%/sunshift} code=0
  [[ -n $folder ]] && command -v flock >/dev/null && mkdir -p -- "$folder" 2>/dev/null || return 0
  SUNSHIFT_SETUP_LOCKED=1 flock -n -o -E 75 "$folder/sunshift-setup.lock" /bin/bash "$@" || code=$?
  if (( code == 75 )); then
    echo "Error: Sunshift is being installed, updated or removed right now, so nothing was changed. Wait until that has finished, then run this again." >&2
    exit 1
  fi
  exit "$code"
}

# Where Omarchy may live, the session's own choice first.
OMARCHY_DIRS=("${OMARCHY_PATH:-/usr/share/omarchy}" /usr/share/omarchy "$HOME/.local/share/omarchy")

# omarchy_file <path inside Omarchy>: the first one that exists, or nothing
omarchy_file() {
  local dir
  for dir in "${OMARCHY_DIRS[@]}"; do
    if [[ -e $dir/$1 ]]; then
      printf '%s\n' "$dir/$1"
      return
    fi
  done
}

# The indicators Quattro shows when the user has no list of their own, as JSON.
indicator_defaults() {
  local file found=
  file=$(omarchy_file shell/plugins/bar/widgets/Indicators.qml)
  if [[ -n $file ]]; then
    found=$(grep -oP 'defaultIndicatorEntries:\s*\[\K[^\]]*' "$file" |
      jq -Rsc 'split(",") | map(gsub("[\"[:space:]]"; "")) | map(select(length > 0))' 2>/dev/null || true)
  fi
  [[ $found == \[\"* ]] || found='["PasswordlessSudo","ScreenRecording","RemoteSession","Reminder","NightLight","Dnd","StayAwake"]'
  printf '%s\n' "$found"
}

# indicator_items <shell.json> [fallback JSON]: the items of Quattro's indicators as JSON. "null" when the bar
# file has no such entry, the fallback (default "null") when the entry has no list of its own. As Quattro reads it
# (Indicators.qml): "items", else the older "indicators", and an empty list is no list (Carbon on 1.9.2, F-005).
indicator_items() {
  jq -c --argjson fallback "${2:-null}" '
    def list($key): if (.[$key] | type) == "array" and (.[$key] | length) > 0 then .[$key] else null end;
    [.. | objects | select(.id? == "omarchy.indicators")][0] |
    if . == null then null else (list("items") // list("indicators") // $fallback) end' "$1"
}

# An entry of that list is a name, or an object with the name as "id" and settings of its own.
INDICATOR_NAME='def name: if type == "object" then (.id // "") else . end;'

# patiently <command...>: the bar does not answer while it loads a changed panel, so ask again for a while.
# All bar steps of one run share that while: a hung bar costs a minute in all, then each step asks only once.
patiently() {
  : "${BAR_DEADLINE:=$((SECONDS + ${SUNSHIFT_BAR_PATIENCE:-60}))}"
  until "$@" >/dev/null 2>&1; do
    (( SECONDS < BAR_DEADLINE )) || return 1
    sleep 0.3
  done
}
