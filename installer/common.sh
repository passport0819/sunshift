#!/bin/bash
# Shared by install.sh and uninstall.sh (sourced, not run).

# These are read by install.sh and uninstall.sh, which source this file.
# shellcheck disable=SC2034
CONFIG_HOME=${XDG_CONFIG_HOME:-$HOME/.config}
DATA=${XDG_DATA_HOME:-$HOME/.local/share}/sunshift
STATE_ROOT=${XDG_STATE_HOME:-$HOME/.local/state}/sunshift
CACHE=${XDG_CACHE_HOME:-$HOME/.cache}/sunshift  # the index of the place list, made from the shipped lists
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
PLUGIN=$PLUGINS/sunshift.panel  # the panel ./install.sh puts in place
PLUGIN_ID=passport0819.sunshift  # the id of the whole repository as a plugin
CLONE=$PLUGINS/$PLUGIN_ID      # where `omarchy plugin add` puts it
HYPR=$CONFIG_HOME/hypr
MENU=$CONFIG_HOME/omarchy/extensions/omarchy-menu.jsonc
SHELL_JSON=$CONFIG_HOME/omarchy/shell.json
BACKUP=$STATE_ROOT/install-backup
REQUIRE_LINE='require("hypr.sunshift") -- added by Sunshift'

# Added with `omarchy plugin add`: that copy is the bar panel, and `omarchy plugin update` keeps it current.
from_plugin() { jq -e '.id == $id' --arg id "$PLUGIN_ID" "$CLONE/manifest.json" >/dev/null 2>&1; }

# placed <id>: the bar settings hold this widget
placed() { jq -e --arg id "$1" '[.. | objects | select(.id? == $id)] | length > 0' "$SHELL_JSON" >/dev/null 2>&1; }

# The note install.sh writes into hyprsunset.conf. uninstall.sh puts the earlier file back only while it still holds
# exactly this note.
hyprsunset_note() {
  printf '%s\n' '# Temperature is managed by Sunshift.' \
    '# Your previous settings are saved in ~/.local/state/sunshift/install-backup.'
}

# same_as_saved <file>: it is what the install backup holds for hyprsunset.conf; a link only as the same link
same_as_saved() {
  local saved=$BACKUP/hyprsunset.conf
  if [[ -L $1 || -L $saved ]]; then
    [[ -L $1 && -L $saved && $(readlink -- "$1") == "$(readlink -- "$saved")" ]]
  else
    cmp -s -- "$1" "$saved"
  fi
}

say() { printf '\033[1m%s\033[0m\n' "$*"; }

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
# file has no such entry, the fallback (default "null") when the entry has no list of its own.
indicator_items() {
  jq -c --argjson fallback "${2:-null}" '[.. | objects | select(.id? == "omarchy.indicators")][0] | if . == null then null else (.items // $fallback) end' "$1"
}

# patiently <command...>: the bar does not answer while it loads a changed panel, so ask again for a while.
# All bar steps of one run share that while: a hung bar costs a minute in all, then each step asks only once.
patiently() {
  : "${BAR_DEADLINE:=$((SECONDS + ${SUNSHIFT_BAR_PATIENCE:-60}))}"
  until "$@" >/dev/null 2>&1; do
    (( SECONDS < BAR_DEADLINE )) || return 1
    sleep 0.3
  done
}
