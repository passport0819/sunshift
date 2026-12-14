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

# program_of_1_9 <folder>: it is the program the install.sh of 1.9.x put in place (or had staged beside it): from 1.3
# on it held the program, its sun times and its version, and the program names hyprsunset. Another folder of that
# name, also one with a file called like one of these, or a link, is the user's own and stays.
program_of_1_9() {
  [[ -d $1 && ! -L $1 && -f $1/sunshift.py && -f $1/solar.py && -f $1/VERSION ]] &&
    grep -q -m1 hyprsunset -- "$1/sunshift.py" 2>/dev/null
}

# own_shortcuts: hypr/sunshift.lua is there and is not 1.9's. The line in hyprland.lua that loads it is then the
# user's too, so it is neither a leftover nor taken out.
own_shortcuts() { [[ -e $HYPR/sunshift.lua || -L $HYPR/sunshift.lua ]] && ! shortcuts_of_1_9; }

# shortcuts_of_1_9: hypr/sunshift.lua is the shortcut file the install.sh of 1.9.x wrote, by the note it starts with
# (the same from 1.3 to 1.9.4). Another file or a link of that name is the user's own and stays.
shortcuts_of_1_9() {
  local f=$HYPR/sunshift.lua first
  [[ -f $f && ! -L $f ]] || return 1
  IFS= read -r first 2>/dev/null < "$f" || [[ -n $first ]] || return 1
  [[ $first == "-- Written by Sunshift's install.sh, removed by uninstall.sh." ]]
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
