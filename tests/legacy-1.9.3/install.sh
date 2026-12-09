#!/bin/bash
# Install Sunshift for the current user on Omarchy (Quattro shell).
#
# Run it again to update: program files are replaced, settings are kept, and
# changes to your own files are only made once, except hyprsunset.conf: a version
# you changed since is saved before Sunshift's note goes back. Undo everything with
# ./uninstall.sh, which puts back what is saved under
# ~/.local/state/sunshift/install-backup.

set -euo pipefail

SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

# shellcheck source=tests/legacy-1.9.3/installer/common.sh
. "$SRC/installer/common.sh"
COMMANDS=$DATA/omarchy-bin

fail() { echo "sunshift install: $*" >&2; exit 1; }

# No options: a typing mistake must not start an install.
case ${1:-} in
  -h|--help) echo "Usage: ./install.sh"; exit 0 ;;
esac
(( $# == 0 )) || { echo "Usage: ./install.sh" >&2; exit 2; }

# Cloned to the program folder itself (next to Omarchy's own clone): the update below would delete the sources
# it is still reading from (Fable R-003). Stop before anything is touched.
src_real=$(realpath -e -- "$SRC"); data_real=$(realpath -m -- "$DATA")
if [[ $src_real == "$data_real" || $src_real == "$data_real"/* ]]; then
  fail "these sources are in $DATA, the folder the program is installed into, and would be deleted. Move or clone them somewhere else (for example ~/sunshift) and run ./install.sh from there."
fi

for tool in python3 jq omarchy omarchy-shell hyprsunset systemctl hyprctl; do
  command -v "$tool" >/dev/null || fail "$tool is missing. Sunshift needs Omarchy with its Quattro shell."
done
[[ -n ${WAYLAND_DISPLAY:-} ]] || fail "run this inside your Omarchy desktop session, not over SSH or a TTY."
one_at_a_time "${BASH_SOURCE[0]}" "$@"
# Written again only at the very end: an install cut off halfway (a power cut during the panel's Set up) is offered
# again by the panel (review of 1.9.2, F-007).
rm -f -- "$STATE_ROOT/installed"

# ---------------------------------------------------------------- backups
# An uninstall up to 1.9.1 left the backup behind, with the program gone and hyprsunset.conf put back: it holds the
# files of an install undone since, so it is put aside and the files are saved afresh (Codex on 1.9.2, F-009). An update
# cut off while it swapped the program leaves the new one in $DATA.new, and Sunshift's note in hyprsunset.conf: its
# backup is still the right one (F-011).
conf=$HYPR/hyprsunset.conf
if [[ -e $BACKUP/done && ! -e $DATA && ! -e $DATA.new ]] && ! { [[ -f $conf && ! -L $conf ]] && cmp -s -- "$conf" <(hyprsunset_note); }; then
  rm -rf -- "$BACKUP.old"
  mv -- "$BACKUP" "$BACKUP.old"
fi
# Saved once, before Sunshift touches anything, so uninstall.sh can put it back.
if [[ ! -e $BACKUP/done ]]; then
  say "Saving the files Sunshift changes"
  mkdir -p "$BACKUP"
  save() {  # save <file> <name>: copy it, or note that it did not exist
    if [[ -e $1 ]]; then cp -p -- "$1" "$BACKUP/$2"; else : > "$BACKUP/$2.absent"; fi
  }
  # A link (dotfiles) is saved as the link, so its target is never touched (review of 1.9.2, F-003).
  if [[ -L $HYPR/hyprsunset.conf ]]; then
    cp -P -- "$HYPR/hyprsunset.conf" "$BACKUP/hyprsunset.conf"
  else
    save "$HYPR/hyprsunset.conf" hyprsunset.conf
  fi
  # A link to nowhere is neither a file to copy nor "no file": it is left alone below (Neon on 1.9.2, F-004).
  if [[ ! -L $MENU || -e $MENU ]]; then save "$MENU" omarchy-menu.jsonc; fi
  save "$HYPR/hyprland.lua" hyprland.lua
  systemctl --user is-active --quiet hyprsunset.service && : > "$BACKUP/hyprsunset-was-active"
  # Where Quattro's own night-light indicator sat, so it can come back to the same place.
  # A fresh Omarchy has no shell.json yet: "null" means the defaults, so uninstall.sh puts them back (Neon F-014).
  if [[ -e $SHELL_JSON ]]; then
    indicator_items "$SHELL_JSON" > "$BACKUP/indicator-items.json" || true
    # No indicators in the bar at all: there is nothing to bring back later, unless an update hides it (below).
    if no_indicators "$SHELL_JSON"; then : > "$BACKUP/indicators.absent"; fi
  else
    echo null > "$BACKUP/indicator-items.json"
  fi
  date -Is > "$BACKUP/done"
fi

# ---------------------------------------------------------------- program
say "Installing the program"
had_program=false
[[ -e $DATA ]] && had_program=true
mkdir -p "$(dirname "$DATA")" "$BIN"
rm -rf -- "$DATA.new"
cp -r -- "$SRC/share" "$DATA.new"
chmod -R u+w -- "$DATA.new"  # also from a read-only copy of the sources
find "$DATA.new" -name __pycache__ -prune -exec rm -rf {} +
# An index of the place list built in the sources belongs to them; the program builds its own on first use.
rm -f -- "$DATA.new"/places/index-*.sqlite "$DATA.new"/places/.index*
install -D -m 0755 "$SRC/bin/omarchy-toggle-nightlight" "$DATA.new/omarchy-bin/omarchy-toggle-nightlight"
# The way back stays even when the sources are gone, as after `omarchy plugin remove passport0819.sunshift`.
install -m 0755 "$SRC/uninstall.sh" "$DATA.new/uninstall.sh"
install -D -m 0644 -t "$DATA.new/installer" "$SRC/installer/common.sh" "$SRC/installer/menu.py"
rm -rf -- "$DATA"
mv -- "$DATA.new" "$DATA"
# Compiled once here: every key press and every look of the panel starts Python anew. The command imports the
# program instead of running it as a script, so its compiled form is used too (a script is compiled on every start);
# -P keeps the current folder out of the search path, as running the script did. Without the compiled files (a
# read-only folder) everything still works, only slower to start.
/usr/bin/python3 -m compileall -q -- "$DATA" > /dev/null || true
# The folder is written into the command and the service, so both find it without XDG_DATA_HOME. Sunshift's own files
# replace a link in their place instead of writing into its target (Fable review of 1.9.2).
rm -f -- "$BIN/sunshift"
printf '#!/bin/sh\nexec /usr/bin/python3 -P -c %s "$@"\n' "$(jq -rn --arg dir "$DATA" \
  '"import sys; sys.argv[0] = \"sunshift\"; sys.path.insert(0, \($dir | tojson)); import sunshift; sunshift.main()" | @sh')" > "$BIN/sunshift"
chmod 0755 "$BIN/sunshift"

# ---------------------------------------------------------------- services
say "Starting the Sunshift service"
mkdir -p "$UNITS/hyprsunset.service.d"
# systemd reads backslash, quote, % and $ specially, also inside quotes.
program=$DATA/sunshift.py
program=${program//\\/\\\\}
program=${program//\"/\\\"}
program=${program//%/%%}
program=${program//\$/\$\$}
unit=$(< "$SRC/systemd/sunshift.service")
rm -f -- "$UNITS/sunshift.service"
printf '%s\n' "${unit//%h\/.local\/share\/sunshift\/sunshift.py/"\"$program\""}" > "$UNITS/sunshift.service"
install -m 0644 "$SRC/systemd/hyprsunset.service.d/sunshift.conf" "$UNITS/hyprsunset.service.d/sunshift.conf"
# hyprsunset's own schedule would fight Sunshift; the original stays in the backup.
mkdir -p "$HYPR"
# A file changed since the first install is the user's newest: it is saved as hyprsunset.conf.latest, the copy
# uninstall.sh puts back, as the note replaces it here (Fable review of 1.9.2). The file from before Sunshift stays in
# the backup and is never replaced by a later one: uninstall.sh puts it beside (review of 1.9.2). A link is saved as the
# link and replaced, never written through (F-003).
conf=$HYPR/hyprsunset.conf
latest=$BACKUP/hyprsunset.conf.latest
if [[ -L $conf && -f $BACKUP/hyprsunset.conf && ! -L $BACKUP/hyprsunset.conf ]] && cmp -s -- "$conf" <(hyprsunset_note); then
  # Up to 1.9.1 a linked file was saved as its content and the note written through the link: the link holds
  # Sunshift's note, not a change of the user's, and the backup holds the settings from before.
  echo "Note: $conf is a link to a file that an earlier Sunshift wrote its note into. Sunshift's own file takes the link's place; your settings from before are saved, and uninstall.sh puts them back. The linked file still holds the note: put your settings back there yourself if you keep it."
elif { [[ -L $conf ]] || { [[ -e $conf ]] && ! cmp -s -- "$conf" <(hyprsunset_note); }; } && ! same_as_saved "$conf" && ! same_as_saved "$conf" "$latest"; then
  # One saved by an earlier update is kept, not replaced: uninstall.sh puts it beside (Fable on 1.9.2).
  if [[ -e $latest || -L $latest ]]; then mv -f -- "$latest" "$(mktemp -- "$BACKUP/hyprsunset.conf.earlier.XXXXXX")"; fi
  cp -pP -- "$conf" "$latest.new"
  mv -f -- "$latest.new" "$latest"
  echo "Note: $conf was changed since Sunshift was installed. That version is saved, and uninstall.sh puts it back."
fi
rm -f -- "$conf"
hyprsunset_note > "$conf"
systemctl --user daemon-reload
systemctl --user restart hyprsunset.service
systemctl --user enable sunshift.service
systemctl --user restart sunshift.service
if grep -v '^[[:space:]]*--' "$HYPR/autostart.lua" 2>/dev/null | grep -q 'hyprsunset'; then
  echo "Note: $HYPR/autostart.lua also starts hyprsunset. Remove that line, Sunshift starts it itself."
fi

# ---------------------------------------------------------------- bar
say "Adding Sunshift to the bar"
mkdir -p "$PLUGINS"
if from_plugin; then
  # The bar panel is the copy `omarchy plugin add` made, and nothing is written into it: `omarchy plugin update`
  # only goes on while that folder is unchanged. The bar caches the panel's code, so an update restarts it.
  widget=$PLUGIN_ID
  updating=$had_program
  [[ $(realpath -e -- "$SRC") == $(realpath -e -- "$CLONE") ]] ||
    cmp -s -- "$SRC/Panel.qml" "$CLONE/Panel.qml" ||
    echo "Note: the bar panel comes from $CLONE and may be older than this program; update it with: omarchy plugin update $PLUGIN_ID"
else
  widget=sunshift.panel
  updating=false
  [[ -e $PLUGIN ]] && updating=true
  # Copied first and then put in place at once, because the bar loads what it finds.
  # The copy waits next to the plugin folder, on the same file system, so the move is one step (Neon F-011).
  staged=$CONFIG_HOME/omarchy/.sunshift.panel.new
  rm -rf -- "$staged"
  mkdir -p -- "$staged"
  cp -- "$SRC/Panel.qml" "$staged/Panel.qml"
  # The same panel under its own name, so `omarchy plugin add` still works on this computer.
  jq '.id = "sunshift.panel"' "$SRC/manifest.json" > "$staged/manifest.json"
  chmod -R u+w -- "$staged"
  rm -rf -- "$PLUGIN"
  mv -- "$staged" "$PLUGIN"
fi
patiently omarchy-shell shell rescanPlugins || true
for _ in $(seq 40); do
  omarchy plugin list --json | jq -e --arg id "$widget" 'any(.[]; .id == $id)' >/dev/null && break
  sleep 0.05
done
# Sunshift takes the night light's place: next to Quattro's indicators, left of the
# clock. An update leaves the icon wherever it already is in the bar, also when it moves from
# the panel of an earlier ./install.sh to the one of `omarchy plugin add`.
if placed "$widget"; then
  patiently omarchy plugin enable "$widget" || bar_note=true
else
  enable() {
    { placed sunshift.panel && omarchy plugin enable "$widget" --after sunshift.panel; } ||
      omarchy plugin enable "$widget" --after omarchy.indicators ||
      omarchy plugin enable "$widget" --after omarchy.tray ||
      omarchy plugin enable "$widget" --section right
  }
  patiently enable || bar_note=true
fi
if [[ $widget == "$PLUGIN_ID" && -e $PLUGIN ]]; then
  # A second icon from an earlier ./install.sh.
  patiently omarchy plugin disable sunshift.panel || true
  rm -rf -- "$PLUGIN"
  patiently omarchy-shell shell rescanPlugins || true
fi
if ${bar_note:-false}; then
  # Under load the bar answers late, though the icon is often in its settings already.
  if placed "$widget"; then
    echo "Note: The bar is still busy. The Sunshift icon is saved and appears once the bar has loaded."
  else
    echo "Note: The bar is still busy. If the Sunshift icon does not appear, add it with: omarchy plugin enable $widget"
  fi
fi

# Quattro's night-light indicator would show Sunshift's warm hours as "night light on".
# No items list means Quattro's defaults; read them from Quattro so none go missing.
defaults=$(indicator_defaults)
items=$(indicator_items "$SHELL_JSON" "$defaults" 2>/dev/null || echo null)
if [[ $items != null ]] && jq -e "$INDICATOR_NAME"' map(name) | index("NightLight") != null' <<<"$items" >/dev/null; then
  rest=$(jq -c "$INDICATOR_NAME"' map(select(name != "NightLight"))' <<<"$items")
  if [[ $rest == '[]' ]]; then
    # Quattro reads an empty list as its defaults: all indicators would appear, the night light among them.
    echo "Note: Quattro's night-light indicator is the only one in your bar, so it stays (an empty list would bring back all of Quattro's indicators). It shows Sunshift's warm hours as night light on."
  # Noted, so uninstall.sh brings back only what Sunshift hid (Neon on 1.9.2, F-007).
  elif patiently omarchy bar set omarchy.indicators items "$rest" --json; then
    [[ ! -d $BACKUP ]] || : > "$BACKUP/nightlight-hidden"
  else
    echo "Note: could not hide Quattro's night-light indicator. Run ./install.sh again."
  fi
fi

# ---------------------------------------------------------------- shortcut, menu, command
say "Setting up Super+Alt+N, Super+brightness keys, the menu's night light and Omarchy's night-light command"
lua() { jq -rn --arg text "$1" '$text | @json'; }  # quoted for Lua
command=$(jq -rn --arg path "$BIN/sunshift" '$path | @sh')
shortcut="o.bind(\"SUPER + ALT + N\", \"Sunshift: pause / resume\", $(lua "$command toggle"))"
# The desktop's shortcuts, read once. Without an answer that can be read (Hyprland 0.56.0 gave invalid JSON) the
# shortcuts are set as if they were free, and the user is told.
binds=$(hyprctl binds -j 2>/dev/null) || binds=''
if ! jq -e 'type == "array"' <<<"$binds" >/dev/null 2>&1; then
  echo "Note: could not read the shortcuts of your desktop, so Sunshift cannot tell whether its own are already used there."
  binds='[]'
fi
# taken <modmask> <key pattern>: another shortcut than Sunshift's own is on these keys. Hyprland 0.57.1 reports the
# bare key ("N"); a key given with its modifiers ("SUPER + ALT + N") is read by its last part (Carbon on 1.9.2, F-001).
taken() {
  jq -e --argjson mask "$1" --arg key "$2" 'any(.[]; .modmask == $mask and ((.key // "") | sub("^.* \\+ "; "") | test($key; "i"))
    and (.description // "" | startswith("Sunshift") | not))' <<<"$binds" >/dev/null 2>&1
}
# 72 is Super + Alt.
if taken 72 '^N$'; then
  echo "Note: Super + Alt + N is already used on your desktop, so Sunshift sets no shortcut."
  shortcut='-- Super + Alt + N was already used when Sunshift was installed.'
fi
brighter="o.bind(\"SUPER + XF86MonBrightnessUp\", \"Sunshift: brighter\", $(lua "$command brightness up"), { locked = true, repeating = true })"
darker="o.bind(\"SUPER + XF86MonBrightnessDown\", \"Sunshift: darker\", $(lua "$command brightness down"), { locked = true, repeating = true })"
# Omarchy's own brightness-up key stays as it is; Sunshift listens to it as well, so pressing it at full
# brightness ends the dimming (the screen cannot get brighter, so Sunshift would not notice otherwise).
listen="o.bind(\"XF86MonBrightnessUp\", \"Sunshift: end the dimming at full brightness\", $(lua "$command brightness key"), { locked = true })"
# 64 is Super alone.
if taken 64 '^XF86MonBrightness(Up|Down)$'; then
  echo "Note: Super + brightness keys are already used on your desktop, so Sunshift sets no brightness shortcut."
  brighter='-- Super + brightness keys were already used when Sunshift was installed.'
  darker=''
fi
rm -f -- "$HYPR/sunshift.lua"
cat > "$HYPR/sunshift.lua" <<EOF
-- Written by Sunshift's install.sh, removed by uninstall.sh.
$shortcut
-- Super + brightness keys dim the picture below the screen's own minimum (Sunshift's brightness slider).
$brighter
$darker
$listen

-- Omarchy's own night-light script would set the temperature behind Sunshift's back, so
-- omarchy-toggle-nightlight reaches Sunshift instead. This folder holds only that command;
-- Omarchy's commands stay in front of everything else, as Omarchy arranges them.
do
  local found, paths = pcall(require, "default.hypr.paths")
  local omarchy = found and paths.omarchy_path or os.getenv("OMARCHY_PATH") or "/usr/share/omarchy"
  local first = { $(lua "$COMMANDS"), omarchy .. "/bin" }
  local seen, kept = {}, {}
  for _, entry in ipairs(first) do
    seen[entry] = true
    table.insert(kept, entry)
  end
  for entry in (os.getenv("PATH") or "/usr/local/bin:/usr/bin"):gmatch("[^:]+") do
    if not seen[entry] then table.insert(kept, entry) end
  end
  hl.env("PATH", table.concat(kept, ":"))
end
EOF
if [[ ! -e $HYPR/hyprland.lua ]]; then
  echo "Note: $HYPR/hyprland.lua does not exist, so nothing loads Sunshift's shortcuts and night-light command. Add this line to your Hyprland configuration: $REQUIRE_LINE"
elif ! python3 "$SRC/installer/menu.py" required "$HYPR/hyprland.lua"; then
  printf '\n%s\n' "$REQUIRE_LINE" >> "$HYPR/hyprland.lua"
fi

mkdir -p "$(dirname "$MENU")"
if [[ -L $MENU && ! -e $MENU ]]; then
  # Writing through it would make a file in the user's dotfiles that nobody asked for (Neon on 1.9.2, F-004).
  echo "Note: $MENU is a link to a file that does not exist, so Sunshift leaves the menu alone. Create that file and run ./install.sh again for the menu's night-light entries."
else
  python3 "$SRC/installer/menu.py" add "$MENU" "$BIN/sunshift" "$COMMANDS/omarchy-toggle-nightlight" \
    "$(omarchy_file default/omarchy/omarchy-menu.jsonc)" || case $? in
    3) echo "Note: $MENU already changes the night-light entries, so Sunshift leaves the menu alone." ;;
    4) echo "Note: $MENU is not a menu file Sunshift understands, so it leaves the menu alone." ;;
    *) fail "could not change $MENU." ;;
  esac
fi

hyprctl reload >/dev/null || true
if errors=$(hyprctl configerrors 2>/dev/null) && [[ -n ${errors//[[:space:]]/} && $errors != *"no errors"* ]]; then
  echo "Hyprland reports config errors after the change:" >&2
  echo "$errors" >&2
fi

if $updating; then
  # The bar caches plugin code until it restarts (rescanPlugins is not enough).
  say "Restarting the bar to load the new panel"
  omarchy restart shell >/dev/null 2>&1 || echo "Restart the bar yourself: omarchy restart shell"
fi

mkdir -p "$STATE_ROOT"
cp -- "$SRC/share/VERSION" "$STATE_ROOT/installed"
say "Sunshift is installed."
echo "Click the sun or moon icon in the bar to choose your location and schedule."
echo "Programs that are already open find Omarchy's night-light command in its new place after you log in again."
echo "Undo everything with: $DATA/uninstall.sh"
