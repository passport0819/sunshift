#!/bin/bash
# Shared by install.sh and uninstall.sh (sourced, not run).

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

# patiently <command...>: the bar does not answer while it loads a changed panel, so ask again for a while.
# All bar steps of one run share that while: a hung bar costs a minute in all, then each step asks only once.
patiently() {
  : "${BAR_DEADLINE:=$((SECONDS + ${SUNSHIFT_BAR_PATIENCE:-60}))}"
  until "$@" >/dev/null 2>&1; do
    (( SECONDS < BAR_DEADLINE )) || return 1
    sleep 0.3
  done
}
