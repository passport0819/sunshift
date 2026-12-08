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

# clone_untouched: the copy of `omarchy plugin add` is as git made it: nothing edited, no file of the user's own, no
# commit of their own. Anything else, or no answer from git, counts as the user's (Carbon on 1.9.2, F-001).
clone_untouched() {
  local changes known=(--remotes) own
  [[ -e $CLONE/.git ]] || return 1
  # Files git ignores count too, such as a config.json of their own; only Python's compiled leftovers do not (Codex on
  # 1.9.2, F-001). Every file on its own line, so nothing of theirs hides in an ignored folder such as __pycache__.
  changes=$(git -C "$CLONE" status --porcelain --ignored --untracked-files=all 2>/dev/null) || return 1
  changes=$(grep -v -E '^!! (.*/)?__pycache__/[^/]*\.pyc$' <<<"$changes") || true
  [[ -z $changes ]] || return 1
  # Files git was told to overlook (skip-worktree, assume-unchanged) may hold edits that `git status` does not show
  # (Fable on 1.9.2): every file must be an ordinary one.
  changes=$(git -C "$CLONE" ls-files -v 2>/dev/null) || return 1
  ! grep -q -v '^H ' <<<"$changes" || return 1
  # Work put away with `git stash` is theirs as well (Carbon again, F-002).
  ! git -C "$CLONE" rev-parse --verify --quiet refs/stash >/dev/null 2>&1 || return 1
  # Commits of their own: any commit here, on whatever branch or on none, that came from no remote. What
  # `omarchy plugin update` fetched last counts as the remote's: it moves this copy on without moving the branch it
  # follows. Where git knows of no remote at all, every commit counts as theirs.
  if git -C "$CLONE" rev-parse --verify --quiet 'FETCH_HEAD^{commit}' >/dev/null 2>&1; then known+=(FETCH_HEAD); fi
  own=$(git -C "$CLONE" rev-list --count HEAD --branches --not "${known[@]}" 2>/dev/null) || return 1
  [[ $own == 0 ]]
}

# placed <id>: the bar settings hold this widget
placed() { jq -e --arg id "$1" '[.. | objects | select(.id? == $id)] | length > 0' "$SHELL_JSON" >/dev/null 2>&1; }

# The note install.sh writes into hyprsunset.conf. uninstall.sh puts the earlier file back only while it still holds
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

say() { printf '\033[1m%s\033[0m\n' "$*"; }

# one_at_a_time <script> [arguments]: install.sh, the panel's Set up (which runs install.sh) and uninstall.sh work on
# the same folders, so only one of them runs at a time (Neon on 1.9.2, F-003). The script is run once more under a
# lock in the session's runtime folder (outside the state folder, which uninstall.sh removes); flock keeps the lock
# itself (-o), so nothing the script starts, such as the bar, holds it on. Without that folder or flock: no lock.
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

# no_indicators <shell.json>: the bar file can be read and holds no indicators widget at all
no_indicators() { jq -e '[.. | objects | select(.id? == "omarchy.indicators")] | length == 0' "$1" >/dev/null 2>&1; }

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
