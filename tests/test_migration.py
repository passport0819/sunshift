"""The update from Sunshift 1.9.x: a real 1.9.3 install in a made-up home directory (its own install.sh, kept in
tests/legacy-1.9.3), then the check and the "Finish the update" script of this version, with fake desktop tools."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from common import PROGRAM_FILES, ROOT

DEFAULTS = ['PasswordlessSudo', 'ScreenRecording', 'RemoteSession', 'Reminder', 'NightLight', 'Dnd', 'StayAwake']
NEW_MENU = '''{
  "trigger.toggle": {"label":"Toggle"},
  "trigger.toggle.nightlight-on": {"label":"Nightlight On","when":"x","action":"omarchy-toggle-nightlight"},
  "trigger.toggle.nightlight-off": {"label":"Nightlight Off","when":"y","action":"omarchy-toggle-nightlight"},
}
'''
OLD_MENU = '{\n  "trigger.toggle.nightlight": {"label":"Nightlight","action":"omarchy-toggle-nightlight"}\n}\n'

TOOLS = {
    'omarchy': r'''
echo "$*" >> "$HOME/omarchy.log"
S="$HOME/.config/omarchy/shell.json"
edit() { jq "$@" "$S" > "$S.new" && mv "$S.new" "$S"; }
case "$1 $2" in
  "plugin list") echo '[{"id":"sunshift.panel"},{"id":"passport0819.sunshift"}]' ;;
  "plugin enable") [[ -e $S ]] || echo '{"bar":{"center":[{"id":"omarchy.indicators"},{"id":"omarchy.clock"}]}}' > "$S"; omarchy-shell || exit 1
    jq -e --arg id "$3" '[.. | objects | select(.id? == $id)] | length > 0' "$S" >/dev/null && exit 0
    if [[ ${4:-} == --after ]]; then jq -e --arg a "$5" 'any(.bar.center[]; .id == $a)' "$S" >/dev/null || exit 1
      edit --arg id "$3" --arg a "$5" '.bar.center |= ((map(.id) | index($a)) as $i | .[:$i + 1] + [{"id": $id}] + .[$i + 1:])'
    else edit --arg id "$3" '.bar.center += [{"id": $id}]'; fi ;;
  "plugin disable") edit --arg id "$3" '.bar.center |= map(select(.id != $id))' ;;
  "bar set") omarchy-shell || exit 1; edit --argjson v "$5" '.bar.center |= map(if .id == "omarchy.indicators" then .items = $v else . end)' ;;
esac''',
    # Busy for as many calls as the file says, like a bar that is loading a changed plugin.
    'omarchy-shell': 'n=$(cat "$HOME/busy" 2>/dev/null || echo 0); (( n == 0 )) || { echo $((n - 1)) > "$HOME/busy"; echo "not responding" >&2; exit 1; }',
    'hyprsunset': '',
    'hyprctl': '[[ $1 == binds ]] && { cat "$HOME/binds.json" 2>/dev/null || echo "[]"; }; [[ $1 == configerrors ]] && echo "no errors"; exit 0',
    'systemctl': 'echo "$*" >> "$HOME/systemctl.log"\n# The state is printed unless --quiet, as systemctl does.\nsay() { [[ $* == *--quiet* ]] || echo "$state"; }\n# Without the user\'s bus systemd can say nothing at all.\n[[ -e $HOME/no-bus ]] && { echo "Failed to connect to bus" >&2; exit 1; }\n[[ $* == *is-active*sunshift-setup* ]] && { [[ -e $HOME/setup-running ]] && { state=active; say "$@"; exit 0; }; state=inactive; say "$@"; exit 3; }\n# A service that systemd refuses to stop stays active.\n[[ $* == *stop*sunshift.service* ]] && rm -f "$HOME/service-active"\n[[ $* == *is-active*sunshift.service* ]] && { [[ -e $HOME/stop-fails || -e $HOME/service-active ]] && { state=active; say "$@"; exit 0; }; state=inactive; say "$@"; exit 3; }\n[[ $* == *stop*sunshift.service* && -e $HOME/stop-fails ]] && exit 1\nif [[ $* == *daemon-reload* && -e $HOME/systemctl-fails ]]; then exit 1; fi',
    'mv': 'echo "$*" >> "$HOME/mv.log"; exec /usr/bin/mv "$@"',
    'omarchy-toggle-nightlight': 'echo "Omarchy $*"',
    # Runs the command at once, in the foreground, with the options left out.
    'systemd-run': 'echo "$*" >> "$HOME/systemd-run.log"; while [[ $1 == -* ]]; do shift; done; "$@"',
}


def strip_comments(text):
    """What Omarchy's menu does to JSONC before it parses it (comments and trailing commas)."""
    out, i, string = [], 0, False
    while i < len(text):
        if string:
            out.append(text[i])
            if text[i] == '\\':
                i += 1
                out.append(text[i])
            elif text[i] == '"':
                string = False
        elif text.startswith('//', i):
            i = text.find('\n', i)
            if i < 0:
                break
            continue
        elif text.startswith('/*', i):
            i = text.index('*/', i) + 2
            continue
        else:
            string = text[i] == '"'
            out.append(text[i])
        i += 1
    return re.sub(r',(\s*[}\]])', r'\1', ''.join(out))


def omarchy_reads(text):
    """Omarchy's own, simpler rule (MenuModel.js): lines that start with // and trailing commas."""
    return json.loads(re.sub(r',(\s*[}\]])', r'\1', re.sub(r'^\s*//[^\n]*(\n|$)', '', text, flags=re.M)))


LEGACY = ROOT / 'tests/legacy-1.9.3'


def jq_sh(text):
    """What jq's @sh makes of a string: single quotes, and a quote inside as '\\''."""
    return "'" + text.replace("'", "'\\''") + "'"


# The first line of the shortcut file every install.sh from 1.3 to 1.9.4 wrote.
SHORTCUTS_1_9 = "-- Written by Sunshift's install.sh, removed by uninstall.sh.\n"


def launcher_1_9(data, older=False):
    """The command ~/.local/bin/sunshift as the install.sh of 1.9.2 to 1.9.4 wrote it, or (older) as 1.3 to 1.9.1 did."""
    if older:
        return f'#!/bin/sh\nexec /usr/bin/python3 {jq_sh(f"{data}/sunshift.py")} "$@"\n'
    code = f'import sys; sys.argv[0] = "sunshift"; sys.path.insert(0, {json.dumps(str(data))}); import sunshift; sunshift.main()'
    return f'#!/bin/sh\nexec /usr/bin/python3 -P -c {jq_sh(code)} "$@"\n'


def jq_panel_manifest():
    """The manifest.json 1.9.3's install.sh put into the panel folder: its own manifest with the panel's id."""
    return subprocess.run(['jq', '.id = "sunshift.panel"', str(LEGACY / 'manifest.json')], capture_output=True, text=True, check=True).stdout


SHIPPED = shutil.ignore_patterns('.git', '.github', '.claude', '.mcp.json', '.ruff_cache', '__pycache__', 'tests', 'docs')


def killing(tmp, tool, pattern, first=''):
    """A stand-in for tool in tmp/tools that ends the script calling it at once, as a power cut or kill -9 would, the
    first time its last argument matches pattern; first: what it does before that."""
    stub, flag = tmp / 'tools' / tool, tmp / f'killed-by-{tool}'
    stub.write_text(f'#!/bin/bash\nfor last; do :; done\nif [[ $last == {pattern} && ! -e "{flag}" ]]; then\n'
                    f'  : > "{flag}"\n  {first}\n  kill -9 $PPID; exit 1\nfi\nexec /usr/bin/{tool} "$@"\n')
    stub.chmod(0o755)
    return stub


class MigrationCase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix='sunshift-migration-')
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name)
        self.home = self.tmp / 'a home'
        self.config = self.home / '.config'
        tools = self.tmp / 'tools'
        tools.mkdir()
        for name, body in TOOLS.items():
            (tools / name).write_text(f'#!/bin/bash\n{body}\n')
            (tools / name).chmod(0o755)
        self.omarchy = self.tmp / 'omarchy'
        widgets = self.omarchy / 'shell/plugins/bar/widgets'
        widgets.mkdir(parents=True)
        (widgets / 'Indicators.qml').write_text('Item {\n  readonly property var defaultIndicatorEntries: ' + json.dumps(DEFAULTS) + '\n}\n')
        (self.omarchy / 'default/omarchy').mkdir(parents=True)
        (self.omarchy / 'default/omarchy/omarchy-menu.jsonc').write_text(NEW_MENU)
        (self.config / 'omarchy/extensions').mkdir(parents=True)
        (self.config / 'hypr').mkdir()
        self.shell = self.config / 'omarchy/shell.json'
        self.shell.write_text(json.dumps(dict(bar=dict(center=[dict(id='omarchy.indicators'), dict(id='omarchy.clock')]))))
        self.menu = self.config / 'omarchy/extensions/omarchy-menu.jsonc'
        self.lua = self.config / 'hypr/hyprland.lua'
        self.lua.write_text('require("default.hypr.omarchy")\n')
        self.sunset = self.config / 'hypr/hyprsunset.conf'
        self.sunset.write_text('profile { time = 7:00 }\n')
        self.data = self.home / '.local/share/sunshift'
        self.units = self.config / 'systemd/user'
        self.plugin = self.config / 'omarchy/plugins/passport0819.sunshift'
        self.stand_ins = ''
        self.environment = dict(PATH=f'{tools}:/usr/bin:/bin', HOME=str(self.home), WAYLAND_DISPLAY='test',
                                OMARCHY_PATH=str(self.omarchy), LC_ALL='C.UTF-8',
                                XDG_RUNTIME_DIR=str(self.tmp / 'run'))  # never the desktop's own status

    def legacy_source(self, where):
        """Sunshift 1.9.3 as its repository was: its installer, and a program and panel beside it."""
        shutil.copytree(LEGACY, where, ignore=shutil.ignore_patterns('__pycache__', '.claude'))
        # Only what share/ of 1.9.3 held: today's share/ has files 1.9 never installed (ctm.py, keys.py and others),
        # and the update must recognise 1.9's program folder by 1.9's files (release audit 14.12., A01).
        shutil.copytree(ROOT / 'share', where / 'share', ignore=shutil.ignore_patterns('__pycache__', '.ruff_cache', '.claude', 'ctm.py', 'i18n.py',
                                                                                        'indicator.py', 'keys.py', 'removal.py', 'run.py', 'protocols',
                                                                                        *PROGRAM_FILES[1:], 'laptop.py'))
        (where / 'share/VERSION').write_text('1.9.3\n')
        # The panel and manifest of 1.9.3 as released: the update knows 1.9's panel by its content, so a stand-in would
        # not be taken for it.

    def install_1_9(self, plugin=False):
        """./install.sh of 1.9.3 from a checkout, or (plugin) from the plugin's folder as its Set up button ran it."""
        source = self.plugin if plugin else self.tmp / 'checkout'
        self.legacy_source(source)
        if plugin:
            layout = json.loads(self.shell.read_text())
            layout['bar']['center'].append(dict(id='passport0819.sunshift'))
            self.shell.write_text(json.dumps(layout))
        done = subprocess.run([str(source / 'install.sh')], env=self.environment, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue((self.units / 'sunshift.service').exists())
        (self.home / 'service-active').write_text('')  # it runs
        self.as_released()

    def as_released(self):
        """The program of the made-up install is partly today's (legacy_source), so its files are not on the list of 1.9's
        releases; update() adds them as they are now, as if a release had held them. The list itself is tested on
        its own (ChangedProgramFiles)."""
        self.stand_ins = ''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(self.data)}\n'
                                 for p in self.data.rglob('*') if p.is_file() and p.suffix != '.pyc')

    def update(self):
        """`omarchy plugin add` or `omarchy plugin update`: the plugin's folder holds this version."""
        if self.plugin.exists():
            shutil.rmtree(self.plugin)
        shutil.copytree(ROOT, self.plugin, ignore=SHIPPED)
        with open(self.plugin / 'migration/program-of-1-9.sha256', 'a') as known:
            known.write(self.stand_ins)
        layout = json.loads(self.shell.read_text())
        if not any(entry.get('id') == 'passport0819.sunshift' for entry in layout['bar']['center']):
            layout['bar']['center'].append(dict(id='passport0819.sunshift'))
            self.shell.write_text(json.dumps(layout))

    def check(self, **env):
        done = subprocess.run(['bash', str(self.plugin / 'migration/check.sh')], env=self.environment | env, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        return done.stdout.strip()

    def finish(self, *args, **env):
        return subprocess.run(['bash', str(self.plugin / 'migration/finish-update.sh'), *args], env=self.environment | env,
                              capture_output=True, text=True, timeout=60)

    def finished(self, **env):
        done = self.finish(**env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def bar(self):
        return [entry['id'] for entry in json.loads(self.shell.read_text())['bar']['center']]

    def indicators(self):
        return next(e for e in json.loads(self.shell.read_text())['bar']['center'] if e['id'] == 'omarchy.indicators').get('items')

    def log(self, name):
        try:
            return (self.home / name).read_text().splitlines()
        except FileNotFoundError:
            return []

    def files(self, under=None):
        skip = ('systemctl.log', 'omarchy.log', 'mv.log', 'systemctl-fails', 'systemd-run.log', 'stop-fails', 'no-bus', 'setup-running', 'service-active', 'busy')
        return {str(p.relative_to(self.home)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (under or self.home).rglob('*') if p.is_file() and p.name not in skip}

    def outside_the_plugin(self):
        return {name: digest for name, digest in self.files().items() if not name.startswith('.config/omarchy/plugins/passport0819.sunshift/')}


class Check(MigrationCase):
    def test_a_fresh_install_has_nothing_to_finish(self):
        before = self.files()
        self.update()
        self.assertEqual(self.check(), '')
        self.assertEqual(self.outside_the_plugin(), {k: v for k, v in before.items()} | {'.config/omarchy/shell.json': self.files()['.config/omarchy/shell.json']})

    def test_the_service_of_1_9_is_found(self):
        for plugin in (False, True):
            with self.subTest(plugin=plugin):
                self.setUp()
                self.install_1_9(plugin)
                self.update()
                before = self.files()
                self.assertEqual(self.check(), 'service')
                self.assertEqual(self.files(), before)  # it only looks

    def test_a_service_that_still_runs_without_its_file_is_found(self):
        self.install_1_9()
        self.update()
        (self.units / 'sunshift.service').unlink()
        self.assertEqual(self.check(), 'service')
        (self.home / 'service-active').unlink()
        self.assertEqual(self.check(), 'leftovers')

    def test_each_leftover_alone_is_found(self):
        self.update()
        self.assertEqual(self.check(), '')
        places = [self.data / 'sunshift.py', self.home / '.local/bin/sunshift', self.config / 'hypr/sunshift.lua',
                  self.units / 'hyprsunset.service.d/sunshift.conf', self.home / '.local/state/sunshift/installed',
                  self.home / '.local/state/sunshift/install-backup/done', self.config / 'omarchy/plugins/sunshift.panel/manifest.json']
        for place in places:
            with self.subTest(place=place.name):
                place.parent.mkdir(parents=True, exist_ok=True)
                # Each as 1.9 wrote it: the update judges them by what they hold, not by their names.
                place.write_text(launcher_1_9(self.data) if place.name == 'sunshift' and place.parent.name == 'bin'
                                 else SHORTCUTS_1_9 if place.name == 'sunshift.lua'
                                 else 'hyprsunset' if place.name == 'sunshift.py'
                                 else (LEGACY / 'systemd/hyprsunset.service.d/sunshift.conf').read_text() if place.name == 'sunshift.conf'
                                 else jq_panel_manifest() if place.name == 'manifest.json' else '')
                if place.name == 'sunshift.py':  # the program folder counts only with what 1.9 always put into it
                    (place.parent / 'solar.py').write_text('')
                    (place.parent / 'VERSION').write_text('1.9.3\n')
                self.assertEqual(self.check(), 'leftovers')
                top = place
                while top.parent.name not in ('.config', '.local', 'hypr', 'user', 'share', 'bin', 'sunshift', 'plugins'):
                    top = top.parent
                shutil.rmtree(top) if top.is_dir() else top.unlink()
                if place.parent.name in ('hyprsunset.service.d', 'install-backup', 'sunshift.panel', 'sunshift') and place.parent.exists():
                    shutil.rmtree(place.parent)
                self.assertEqual(self.check(), '', place)
        # Its line in hyprland.lua, its rows in the menu file, and its place in the bar.
        self.lua.write_text('require("default.hypr.omarchy")\nrequire("hypr.sunshift") -- Sunshift\n')
        self.assertEqual(self.check(), 'leftovers')
        self.lua.write_text('require("default.hypr.omarchy")\n-- require("hypr.sunshift")\n')
        self.assertEqual(self.check(), '')
        self.menu.write_text('{\n  // sunshift:begin\n  // sunshift:end\n}\n')
        self.assertEqual(self.check(), 'leftovers')
        self.menu.unlink()
        layout = json.loads(self.shell.read_text())
        layout['bar']['center'].append(dict(id='sunshift.panel'))
        self.shell.write_text(json.dumps(layout))
        self.assertEqual(self.check(), 'leftovers')

    def test_both_launcher_forms_of_1_9_are_leftovers(self):
        self.update()
        command = self.home / '.local/bin/sunshift'
        command.parent.mkdir(parents=True)
        for older in (False, True):
            with self.subTest(older=older):
                # The folder as it was at install time, which need not be the one of today.
                command.write_text(launcher_1_9(self.tmp / "elsewhere's data/sunshift", older))
                self.assertEqual(self.check(), 'leftovers')

    def test_a_launcher_of_the_users_own_in_the_same_form_is_not_a_leftover(self):
        # Re-audit of the 13.12. review (Codex F-001): two lines that start a program of the user's own are not 1.9's.
        self.update()
        command = self.home / '.local/bin/sunshift'
        command.parent.mkdir(parents=True)
        for line in ("exec /usr/bin/python3 '/opt/my-tools/sunshift.py' \"$@\"",
                     "exec /usr/bin/python3 -c 'import sunshift; sunshift.main()' \"$@\""):
            with self.subTest(line=line):
                command.write_text(f'#!/bin/sh\n{line}\n')
                self.assertEqual(self.check(), '')

    def test_an_own_shortcut_file_keeps_the_line_that_loads_it(self):
        # Re-audit of the 13.12. review (Codex F-008): the line belongs to the file. With a file of the user's own
        # it is theirs too; without any file it loads nothing and is 1.9's leftover.
        self.update()
        self.lua.write_text('require("default.hypr.omarchy")\nrequire("hypr.sunshift")\n')
        self.assertEqual(self.check(), 'leftovers')
        (self.config / 'hypr/sunshift.lua').write_text('-- my own keys\n')
        self.assertEqual(self.check(), '')

    def test_a_foreign_folder_or_shortcut_file_named_sunshift_is_not_a_leftover(self):
        # Only what 1.9 put there counts: its program folder holds the program, its shortcut file starts with its
        # note. Anything else with these names is the user's own, and so is a link.
        self.update()
        own = self.home / 'own'
        own.mkdir()
        (own / 'sunshift.py').write_text('')
        (own / 'keys.lua').write_text(SHORTCUTS_1_9)
        for folder in (self.data, self.data.with_name('sunshift.new')):
            with self.subTest(folder=folder.name):
                folder.mkdir(parents=True)
                (folder / 'notes.txt').write_text('mine\n')
                self.assertEqual(self.check(), '')
                # Also with a program of the user's own under one of 1.9's file names (re-audit, Codex F-007).
                (folder / 'solar.py').write_text('print("sunrise")\n')
                (folder / 'sunshift.py').write_text('print("mine")\n')
                self.assertEqual(self.check(), '')
                shutil.rmtree(folder)
                folder.symlink_to(own)
                self.assertEqual(self.check(), '')
                folder.unlink()
        shortcuts = self.config / 'hypr/sunshift.lua'
        shortcuts.write_text('-- my own keys\n')
        self.assertEqual(self.check(), '')
        shortcuts.unlink()
        shortcuts.symlink_to(own / 'keys.lua')
        self.assertEqual(self.check(), '')

    def test_a_foreign_command_named_sunshift_is_not_a_leftover(self):
        # Only the launcher 1.9 wrote is its: any other file or link of that name is the user's.
        self.update()
        command = self.home / '.local/bin/sunshift'
        command.parent.mkdir(parents=True)
        own = self.home / 'own-tool'
        own.write_text('#!/bin/sh\necho my own tool\n')
        for name, make in (('own script', lambda: command.write_text('#!/bin/sh\necho my own tool\n')),
                           ('empty file', lambda: command.write_text('')),
                           ('launcher with a line added', lambda: command.write_text(launcher_1_9(self.data) + 'echo more\n')),
                           ('link to the launcher', lambda: (own.write_text(launcher_1_9(self.data)), command.symlink_to(own))),
                           ('link to an own script', lambda: command.symlink_to(own))):
            with self.subTest(name):
                command.unlink(missing_ok=True)
                own.write_text('#!/bin/sh\necho my own tool\n')
                make()
                self.assertEqual(self.check(), '')

    def test_settings_state_and_shortcuts_of_this_version_are_no_leftovers(self):
        self.update()
        for name in ('.config/sunshift/config.json', '.local/state/sunshift/pause.json', '.cache/sunshift/pycache/x',
                     '.config/hypr/sunshift_keys.lua'):
            (self.home / name).parent.mkdir(parents=True, exist_ok=True)
            (self.home / name).write_text('{}')
        self.lua.write_text('require("default.hypr.omarchy")\npcall(require, "hypr.sunshift_keys") -- Sunshift: Super + brightness keys\n')
        self.assertEqual(self.check(), '')


class Finish(MigrationCase):
    def test_everything_outside_the_plugin_is_as_before_the_install(self):
        for plugin in (False, True):
            with self.subTest(plugin=plugin):
                self.setUp()
                layout = json.loads(self.shell.read_text())
                layout['bar']['center'][0]['items'] = DEFAULTS
                self.shell.write_text(json.dumps(layout, indent=2) + '\n')  # as jq writes it
                self.menu.write_text('// mine {\n{\n  "mine": {"label":"Mine"},\n}\n')
                before = self.files()
                self.install_1_9(plugin)
                self.assertNotEqual(self.lua.read_text(), 'require("default.hypr.omarchy")\n')
                self.assertNotEqual(self.sunset.read_text(), 'profile { time = 7:00 }\n')
                self.assertNotIn('NightLight', self.indicators())
                self.update()
                shipped = self.files(self.plugin)
                out = self.finished()
                self.assertEqual(self.check(), '')
                after = self.outside_the_plugin()
                bar = after.pop('.config/omarchy/shell.json')
                after.pop('.local/state/sunshift/indicator.json')  # where Omarchy's night-light icon was, below
                self.assertEqual(after, {k: v for k, v in before.items() if k != '.config/omarchy/shell.json'}, out)
                self.assertNotEqual(bar, None)
                # In the bar: this plugin, not the panel of 1.9. Omarchy's night-light icon stays hidden, and its
                # place is remembered, so the panel's button puts it back there.
                self.assertEqual(self.bar(), ['omarchy.indicators', 'omarchy.clock', 'passport0819.sunshift'])
                self.assertEqual(self.indicators(), [n for n in DEFAULTS if n != 'NightLight'])
                self.assertEqual(self.remembered(), dict(entry='NightLight', index=4))
                # The plugin's own folder is untouched.
                self.assertEqual(self.files(self.plugin), shipped)
                # The service was stopped and disabled, and the plugin enabled once more at the end: that is what
                # hands Omarchy's own night light over to it.
                calls = self.log('systemctl.log')
                self.assertIn('--user stop sunshift.service', calls)
                self.assertFalse((self.home / 'service-active').exists())
                self.assertEqual(self.log('omarchy.log')[-1], 'plugin enable passport0819.sunshift')
                # The panel's button brings the icon back to where it was.
                self.show_icon()
                self.assertEqual(self.indicators(), DEFAULTS)
                self.assertIsNone(self.remembered())

    def test_a_copy_that_fails_midway_leaves_no_partial_file_and_the_next_run_restores_it(self):
        """Codex release audit 13.12., F-001: a disk that fills up while hyprsunset.conf is put back."""
        self.install_1_9()
        self.update()
        note = self.sunset.read_text()
        self.assertNotEqual(note, 'profile { time = 7:00 }\n')
        # A cp that writes half of the file into the place in the hyprsunset.conf family and then fails, like a full disk.
        cp = self.tmp / 'tools/cp'
        cp.write_text('#!/bin/bash\nfor last; do :; done\n'
                      'if [[ -e $HOME/cp-fails && $last == */hyprsunset.conf* ]]; then head -c 5 -- "${@: -2:1}" > "$last"; exit 1; fi\n'
                      'exec /usr/bin/cp "$@"\n')
        cp.chmod(0o755)
        (self.home / 'cp-fails').write_text('')
        done = self.finish()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        # The old file is still there, whole, and no half-written one lies in the folder.
        self.assertEqual(self.sunset.read_text(), note)
        self.assertEqual(sorted(p.name for p in self.sunset.parent.glob('hyprsunset.conf*')), ['hyprsunset.conf'])
        (self.home / 'cp-fails').unlink()
        self.finished()
        self.assertEqual(self.sunset.read_text(), 'profile { time = 7:00 }\n')
        self.assertEqual(sorted(p.name for p in self.sunset.parent.glob('hyprsunset.conf*')), ['hyprsunset.conf'])

    def killed_while_put_back(self, before):
        """Final review of 2.1, update-3: a run ended (power cut, kill -9) as hyprsunset.conf is put back left its
        temporary copy beside it for good, empty or whole."""
        self.install_1_9()
        self.update()
        cp = killing(self.tmp, 'cp', '*/hyprsunset.conf.sunshift-*', '' if before else '/usr/bin/cp "$@"')
        done = self.finish()
        self.assertEqual(done.returncode, 137, done.stdout + done.stderr)
        self.assertEqual(len(list(self.sunset.parent.glob('hyprsunset.conf.sunshift-*'))), 1, 'the copy is left behind')
        cp.unlink()
        self.finished()
        self.assertEqual(sorted(p.name for p in self.sunset.parent.glob('hyprsunset.conf*')), ['hyprsunset.conf'])
        self.assertEqual(self.sunset.read_text(), 'profile { time = 7:00 }\n')
        self.assertEqual(self.check(), '')

    def test_a_run_killed_before_hyprsunset_conf_is_copied_back_leaves_no_temporary_file(self):
        self.killed_while_put_back(before=True)

    def test_a_run_killed_after_hyprsunset_conf_is_copied_back_leaves_no_temporary_file(self):
        self.killed_while_put_back(before=False)

    def test_a_file_with_the_name_of_a_temporary_copy_is_left_alone(self):
        """Codex re-audit 13.12., F-011: the copy put back took a fixed name and removed a file of that name first."""
        self.install_1_9()
        self.update()
        own = self.sunset.with_name('hyprsunset.conf.sunshift-tmp')
        own.write_text('mine\n')
        self.finished()
        self.assertEqual(self.sunset.read_text(), 'profile { time = 7:00 }\n')
        self.assertEqual(own.read_text(), 'mine\n')
        self.assertEqual(sorted(p.name for p in self.sunset.parent.glob('hyprsunset.conf*')),
                         ['hyprsunset.conf', 'hyprsunset.conf.sunshift-tmp'])

    def remembered(self):
        try:
            return json.loads((self.home / '.local/state/sunshift/indicator.json').read_text())
        except FileNotFoundError:
            return None

    def show_icon(self):
        """The panel's button "Show Omarchy's night-light icon": the plugin's own program, as the panel runs it."""
        done = subprocess.run(['/usr/bin/python3', '-P', str(self.plugin / 'share/run.py'), 'indicator', 'show'],
                              env=self.environment, capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(done.stdout)['indicator'], 'shown', done.stdout + done.stderr)

    def test_an_indicator_with_settings_of_its_own_is_remembered_with_them(self):
        entry = dict(id='NightLight', size=2)
        layout = json.loads(self.shell.read_text())
        layout['bar']['center'][0]['items'] = ['Dnd', entry, 'StayAwake']
        self.shell.write_text(json.dumps(layout))
        self.install_1_9()
        self.assertEqual(self.indicators(), ['Dnd', 'StayAwake'])
        self.update()
        self.finished()
        self.assertEqual(self.indicators(), ['Dnd', 'StayAwake'])
        self.assertEqual(self.remembered(), dict(entry=entry, index=1))
        # Run again: nothing left to undo, and the memory stays as it was.
        self.finished()
        self.assertEqual(self.remembered(), dict(entry=entry, index=1))
        self.show_icon()
        self.assertEqual(self.indicators(), ['Dnd', entry, 'StayAwake'])

    def test_nothing_is_remembered_when_the_icon_is_already_back_or_was_never_hidden(self):
        # Put back by hand before the update was finished: nothing left to bring back.
        self.install_1_9()
        layout = json.loads(self.shell.read_text())
        layout['bar']['center'][0]['items'] = ['NightLight', 'Dnd']
        self.shell.write_text(json.dumps(layout))
        self.update()
        self.finished()
        self.assertEqual(self.indicators(), ['NightLight', 'Dnd'])
        self.assertIsNone(self.remembered())
        # No indicators in the bar at the install, so 1.9 hid nothing; a list made since is the user's.
        self.setUp()
        self.shell.write_text(json.dumps(dict(bar=dict(center=[dict(id='omarchy.clock')]))))
        self.install_1_9()
        layout = json.loads(self.shell.read_text())
        layout['bar']['center'].insert(0, dict(id='omarchy.indicators', items=['Dnd']))
        self.shell.write_text(json.dumps(layout))
        self.update()
        self.finished()
        self.assertEqual(self.indicators(), ['Dnd'])
        self.assertIsNone(self.remembered())

    def test_settings_state_and_cache_stay(self):
        # Unlike the uninstall.sh of 1.9.3, which removed the state: the plugin goes on using all three.
        self.install_1_9()
        kept = {'.config/sunshift/config.json': '{"night": 3000}', '.local/state/sunshift/pause.json': '{"until": -1}',
                '.local/state/sunshift/search-cache.json': '{}', '.local/state/sunshift/calendars/x/y': 'z',
                '.cache/sunshift/places.sqlite': 'index'}
        for name, text in kept.items():
            (self.home / name).parent.mkdir(parents=True, exist_ok=True)
            (self.home / name).write_text(text)
        self.update()
        self.finished()
        for name, text in kept.items():
            self.assertEqual((self.home / name).read_text(), text, name)
        state = self.home / '.local/state/sunshift'
        self.assertFalse((state / 'install-backup').exists())
        self.assertFalse((state / 'installed').exists())
        self.assertFalse(self.data.exists())
        self.assertFalse((self.home / '.local/bin/sunshift').exists())

    def test_it_can_be_run_again(self):
        self.install_1_9()
        self.update()
        self.finished()
        after = self.files()
        (self.home / 'systemctl.log').write_text('')
        out = self.finished()
        self.assertEqual(self.files(), after)
        self.assertIn('No install backup found', out)
        # No service files of 1.9 any more: systemd and the user's own hyprsunset are left alone.
        self.assertEqual([call for call in self.log('systemctl.log') if 'hyprsunset' in call or 'daemon-reload' in call], [])
        self.assertEqual(self.log('omarchy.log')[-1], 'plugin enable passport0819.sunshift')

    def test_takeover_alone_changes_nothing_but_enables_the_plugin(self):
        # A fresh install where Omarchy's own night light still answers the key: the same button, nothing to undo.
        # A command of the user's own that happens to be named sunshift stays too.
        self.update()
        (self.home / '.local/bin').mkdir(parents=True)
        (self.home / '.local/bin/sunshift').write_text('#!/bin/sh\necho my own tool\n')
        before = self.files()
        self.finished()
        self.assertEqual(self.files(), before)
        self.assertEqual(self.log('omarchy.log'), ['plugin enable passport0819.sunshift'])
        self.assertEqual([call for call in self.log('systemctl.log') if 'hyprsunset' in call or 'daemon-reload' in call], [])

    def test_a_foreign_command_named_sunshift_stays(self):
        self.install_1_9()
        command = self.home / '.local/bin/sunshift'
        command.write_text('#!/bin/sh\necho my own tool\n')
        self.update()
        out = self.finished()
        self.assertEqual(command.read_text(), '#!/bin/sh\necho my own tool\n')
        self.assertIn('is not the command Sunshift 1.9 made', out)
        self.assertFalse(self.data.exists())  # the rest of 1.9 is still taken away

    def test_a_foreign_folder_and_shortcut_file_named_sunshift_stay(self):
        self.install_1_9()
        shutil.rmtree(self.data)
        self.data.mkdir()
        (self.data / 'notes.txt').write_text('mine\n')
        (self.data / 'solar.py').write_text('print("sunrise")\n')
        shortcuts = self.config / 'hypr/sunshift.lua'
        shortcuts.write_text('-- my own keys\n')
        self.update()
        loads = 'require("hypr.sunshift")'
        self.assertIn(loads, self.lua.read_text())  # as 1.9 left it; with the user's own file it is theirs
        out = self.finished()
        self.assertIn(loads, self.lua.read_text())
        self.assertTrue((self.data / 'solar.py').exists())
        self.assertEqual((self.data / 'notes.txt').read_text(), 'mine\n')
        self.assertEqual(shortcuts.read_text(), '-- my own keys\n')
        self.assertIn(f'{self.data} is not the program Sunshift 1.9 installed', out)
        self.assertIn(f'{shortcuts} is not the shortcut file Sunshift 1.9 wrote', out)
        self.assertFalse((self.units / 'sunshift.service').exists())  # the rest of 1.9 is still taken away
        self.assertEqual(self.check(), '')

    def test_a_service_that_will_not_stop_is_reported_and_nothing_is_removed(self):
        # F-005 of the 1.8.1 audit: nothing is removed while the old process keeps running.
        self.install_1_9()
        self.update()
        before = self.files()
        (self.home / 'stop-fails').write_text('')
        done = self.finish()
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn('did not stop the service of Sunshift 1.9', done.stderr)
        # Review of U13: after an error the panel's button says "Try again", not "Finish the update"; the
        # message must name what the user sees, so it says it neutrally.
        self.assertIn('then try again', done.stderr)
        self.assertNotIn('Finish the update', done.stderr)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.check(), 'service')
        (self.home / 'stop-fails').unlink()
        self.finished()
        self.assertEqual(self.check(), '')

    def test_without_the_session_bus_nothing_is_changed(self):
        self.install_1_9()
        self.update()
        before = self.files()
        (self.home / 'no-bus').write_text('')
        done = self.finish()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('could not confirm', done.stderr)
        self.assertIn('Try again in your desktop session', done.stderr)
        self.assertEqual(self.files(), before)

    def test_a_bar_that_does_not_answer_is_said_and_mended_by_a_second_click(self):
        self.install_1_9()
        self.update()
        (self.home / 'busy').write_text('99')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='2')
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertTrue(done.stderr.strip().splitlines()[-1].startswith('Error: '), done.stderr)
        self.assertIn('Try again, or run: omarchy plugin enable', done.stderr)
        (self.home / 'busy').write_text('0')
        self.finished()
        self.assertEqual(self.check(), '')
        self.assertNotIn('sunshift.panel', self.bar())

    def test_a_hyprsunset_conf_changed_since_the_install_stays(self):
        self.install_1_9()
        self.sunset.write_text('profile { time = 6:00 }\n')
        self.update()
        self.finished()
        self.assertEqual(self.sunset.read_text(), 'profile { time = 6:00 }\n')

    def test_a_linked_hyprsunset_conf_that_an_older_1_9_wrote_through_is_explained(self):
        # Last audit of 2.2, migration-8: up to 1.9.1 the installer wrote its two lines through a link, and the update
        # then said that the file had been changed after Sunshift was installed.
        self.install_1_9()
        target = self.tmp / 'my-hyprsunset.conf'
        self.sunset.rename(target)
        self.sunset.symlink_to(target)
        note = target.read_text()
        self.assertIn('Temperature is managed by Sunshift', note)
        self.update()
        kept = self.sunset.with_name('hyprsunset.conf.before-sunshift')
        said = (f'Note: {self.sunset} is a link, and an older Sunshift wrote its two lines into the file it leads to, so that file stays as '
                f'it is. Your settings from before are in {kept}: copy them back into it.')
        for text in (self.finish('--preview').stdout, self.finished()):
            self.assertIn(said, text)
            self.assertNotIn('was changed after Sunshift was installed', text)
        self.assertEqual((target.read_text(), kept.read_text()), (note, 'profile { time = 7:00 }\n'))
        self.assertTrue(self.sunset.is_symlink())

    def test_the_shortcuts_of_this_version_stay(self):
        # Added with the panel's button before the update was finished: not Sunshift 1.9's line, so it stays.
        self.install_1_9()
        self.update()
        line = 'pcall(require, "hypr.sunshift_keys") -- Sunshift: Super + brightness keys\n'
        self.lua.write_text(self.lua.read_text() + line)
        (self.config / 'hypr/sunshift_keys.lua').write_text('-- keys\n')
        self.finished()
        self.assertEqual(self.lua.read_text().replace('\n\n', '\n'), 'require("default.hypr.omarchy")\n' + line)
        self.assertTrue((self.config / 'hypr/sunshift_keys.lua').exists())
        self.assertFalse((self.config / 'hypr/sunshift.lua').exists())

    def test_it_takes_no_arguments(self):
        self.update()
        done = self.finish('--purge')
        self.assertEqual(done.returncode, 2)
        self.assertEqual(self.log('omarchy.log'), [])

    def test_the_scripts_ship_with_the_plugin_and_nothing_of_the_installer_does(self):
        self.update()
        names = sorted(p.name for p in (self.plugin / 'migration').iterdir())
        self.assertEqual(names, ['changed.py', 'check.sh', 'cleanup.py', 'common.sh', 'finish-update.sh', 'menu.py', 'panels-of-1-9.sha256', 'program-of-1-9.sha256',
                                 'take-over.sh'])
        for gone in ('install.sh', 'uninstall.sh', 'installer', 'systemd', 'bin'):
            self.assertFalse((self.plugin / gone).exists(), gone)


if __name__ == '__main__':
    unittest.main()


def snapshot(top, skip=()):
    """Every file, folder and link under top: its kind, content, mode and link target."""
    seen = {}
    for path in sorted(Path(top).rglob('*')):
        name = str(path.relative_to(top))
        if any(name == s or name.startswith(s + '/') for s in skip):
            continue
        if path.is_symlink():
            seen[name] = ('link', str(path.readlink()))
        elif path.is_dir():
            seen[name] = ('dir', path.stat().st_mode & 0o7777)
        else:
            seen[name] = ('file', hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mode & 0o7777)
    return seen


# The logs the fake tools write, and the bar's file, which the plugin's own enable may change.
NOISE = ('omarchy.log', 'systemctl.log', 'mv.log', 'systemd-run.log', '.config/omarchy/shell.json', '.config/omarchy/plugins/passport0819.sunshift')


class Ownership(MigrationCase):
    """Release audit 14.12., A01: files of the user's own at the places of Sunshift 1.9 are not 1.9's, judged by what
    they hold; the update neither stops a service of theirs nor removes anything of theirs."""

    OWN = ['.config/systemd/user/sunshift.service', '.config/systemd/user/hyprsunset.service.d/sunshift.conf',
           '.config/omarchy/plugins/sunshift.panel/note.txt', '.config/omarchy/.sunshift.panel.new/note.txt',
           '.local/state/sunshift/install-backup/notes.txt']

    def put(self, name):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('custom file, no legacy installation\n')
        path.chmod(0o640)

    def test_own_files_at_the_places_of_1_9_stay_each_alone_and_together(self):
        for names in [[name] for name in self.OWN] + [self.OWN]:
            with self.subTest(names=names):
                self.setUp()
                self.update()
                for name in names:
                    self.put(name)
                before = snapshot(self.home, NOISE)
                self.assertEqual(self.check(), '', 'no install of 1.9, so nothing to finish')
                done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
                self.assertEqual(snapshot(self.home, NOISE), before, done.stdout + done.stderr)
                calls = [line for line in self.log('systemctl.log') if 'sunshift.service' in line and ('stop' in line or 'disable' in line)]
                self.assertEqual(calls, [], 'a service of the user\'s own gets no stop and no disable')

    def test_a_link_and_a_dangling_link_at_those_places_stay(self):
        self.update()
        target = self.tmp / 'elsewhere.service'
        target.write_text('[Unit]\nDescription=mine\n')
        self.units.mkdir(parents=True)
        (self.units / 'sunshift.service').symlink_to(target)
        backup = self.home / '.local/state/sunshift/install-backup'
        backup.mkdir(parents=True)
        (backup / 'gone').symlink_to(self.tmp / 'nowhere')
        before = snapshot(self.home, NOISE)
        self.assertEqual(self.check(), '')
        self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(snapshot(self.home, NOISE), before)
        self.assertEqual(target.read_text(), '[Unit]\nDescription=mine\n')

    def test_take_over_only_enables_the_plugin(self):
        self.update()
        for name in self.OWN:
            self.put(name)
        before = snapshot(self.home, NOISE)
        done = subprocess.run(['bash', str(self.plugin / 'migration/take-over.sh')], env=self.environment,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(snapshot(self.home, NOISE), before)
        self.assertEqual(self.log('omarchy.log'), ['plugin enable passport0819.sunshift'])
        self.assertEqual(self.log('systemctl.log'), [])

    def test_take_over_says_why_when_the_bar_does_not_answer(self):
        self.update()
        (self.home / 'busy').write_text('1000')
        done = subprocess.run(['bash', str(self.plugin / 'migration/take-over.sh')], env=self.environment | dict(SUNSHIFT_BAR_PATIENCE='0'),
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn('Error: the bar did not answer', done.stderr)

    def test_nested_links_and_unexpected_directories_survive_two_updates(self):
        """F-301: the clean-up followed links inside the old program folder and removed whole folders."""
        self.install_1_9()
        outside = self.tmp / 'shared'
        (self.data / 'vendor').rename(outside)
        (self.data / 'vendor').symlink_to(outside)
        marker = outside / 'astral/user.txt'
        marker.write_text('mine')
        folder = self.data / 'places/index-test.sqlite'
        folder.mkdir()
        (folder / 'note').write_text('keep')
        own = self.data / 'places/.index-notes'
        own.write_text('private')
        generated = self.data / 'places/index-0123456789ab.sqlite'
        generated.touch()
        self.update()
        for _ in range(2):
            self.finished()
            self.assertEqual(marker.read_text(), 'mine')
            self.assertTrue((outside / 'astral/sun.py').exists())
            self.assertEqual((folder / 'note').read_text(), 'keep')
            self.assertTrue((self.data / 'vendor').is_symlink())
            self.assertEqual(own.read_text(), 'private')
            self.assertFalse(generated.exists())

    def test_additions_inside_library_stay(self):
        self.install_1_9()
        marker = self.data / 'vendor/astral/notes.txt'
        marker.write_text('keep')
        self.update()
        self.finished()
        self.assertEqual(marker.read_text(), 'keep')
        self.assertFalse((marker.parent / 'sun.py').exists())

    def test_linked_places_and_installer_folders_keep_what_they_point_to(self):
        """F-301: a sub-folder that is a link is the user's, and so is every file behind it, whatever its name."""
        self.install_1_9()
        targets = {}
        for name in ('places', 'installer'):
            target = self.tmp / f'own {name}'
            (self.data / name).rename(target)
            (self.data / name).symlink_to(target)
            targets[name] = target
        (targets['places'] / 'index-0123456789ab.sqlite').write_text('index')
        (targets['places'] / '.index.lock').write_text('')
        before = {name: snapshot(target) for name, target in targets.items()}
        self.assertIn('places.tsv.gz', before['places'])
        self.assertIn('menu.py', before['installer'])
        self.update()
        for _ in range(2):
            self.finished()
            for name, target in targets.items():
                self.assertEqual(snapshot(target), before[name], name)
                self.assertTrue((self.data / name).is_symlink(), name)
        self.assertFalse((self.data / 'sunshift.py').exists())

    def test_a_plain_1_9_leaves_no_folder_and_no_note(self):
        self.install_1_9()
        # Compiled copies beside every module, as a 1.9 that ran left them (the tests' own environment may send them
        # elsewhere, so it is not passed on).
        subprocess.run(['/usr/bin/python3', '-m', 'compileall', '-q', str(self.data)], check=True, capture_output=True,
                       env=dict(PATH='/usr/bin:/bin', HOME=str(self.home)), timeout=60)
        self.assertTrue(list((self.data / '__pycache__').glob('sunshift.cpython-*.pyc')))
        self.assertTrue(list((self.data / 'vendor/astral/__pycache__').glob('sun.cpython-*.pyc')))
        self.update()
        text = self.finished()
        self.assertFalse(self.data.exists(), sorted(str(p) for p in self.data.rglob('*')) if self.data.exists() else '')
        self.assertNotIn('Note:', text)
        self.assertEqual(self.check(), '')

    def test_the_library_of_1_3_to_1_7_goes_too(self):
        """1.3 to 1.7.2 shipped the whole library, six modules more than 1.9 did."""
        self.install_1_9()
        for name in ('__main__.py', 'geocoder.py', 'location.py', 'moon.py', 'sidereal.py', 'table4.py'):
            (self.data / 'vendor/astral' / name).write_text('# astral\n')
        self.as_released()
        self.update()
        text = self.finished()
        self.assertFalse(self.data.exists())
        self.assertNotIn('Note:', text)

    @unittest.skipIf(os.geteuid() == 0, 'root may write into any folder')
    def test_a_cleanup_that_fails_is_finished_by_the_next_run(self):
        self.install_1_9()
        places = self.data / 'places'
        places.chmod(0o555)
        self.addCleanup(lambda: places.exists() and places.chmod(0o755))
        self.update()
        done = self.finish()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        last = done.stderr.strip().splitlines()[-1]
        self.assertTrue(last.startswith(f'Error: the files of Sunshift 1.9 in {self.data} could not all be removed.'), done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        self.assertIn(str(places), done.stderr)  # the line before says which file it was
        # What the folder is known by is still there, so the next run and the panel find it again.
        self.assertTrue((self.data / 'sunshift.py').exists())
        self.assertEqual(self.check(), 'leftovers')
        places.chmod(0o755)
        self.finished()
        self.assertFalse(self.data.exists())
        self.assertEqual(self.check(), '')

    def test_read_only_program_stops_before_touching_the_service(self):
        self.install_1_9()
        self.update()
        self.data.chmod(0o555)
        self.addCleanup(self.data.chmod, 0o755)
        for args in [('--preview',), ()]:
            done = self.finish(*args)
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn('could not be marked', done.stderr)
            self.assertTrue((self.units / 'sunshift.service').exists())
            self.assertTrue((self.home / 'service-active').exists())

    def test_no_file_goes_without_the_mark_that_lets_a_next_run_resume(self):
        # CodeRabbit on the F-006 fix: a mark that could not be written (a link in its place, or no free inode while
        # removing still works) let the files go all the same, and a run cut off after VERSION left a folder that no
        # later run knew as 1.9's. Without the mark nothing goes, and the error says why.
        self.install_1_9()
        (self.data / '.sunshift-1.9-removing').symlink_to(self.tmp / 'elsewhere')
        self.update()
        done = self.finish()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(f'Error: the files of Sunshift 1.9 in {self.data} could not be marked for removal, so they stay.', done.stderr)
        self.assertTrue((self.units / 'sunshift.service').exists())
        self.assertTrue((self.home / 'service-active').exists())
        for name in ('VERSION', 'solar.py', 'sunshift.py'):
            self.assertTrue((self.data / name).exists(), name)
        self.assertFalse((self.tmp / 'elsewhere').exists())

    def cut_off_after_version(self):
        """Finish the update, cut off (a power cut, kill -9) right after the program's VERSION went: the folder is no
        longer known by its three files (external review of 2.1, F-006)."""
        wrapper = self.tmp / 'cut-off.py'
        wrapper.write_text('import os, runpy, sys\nreal = os.unlink\n'
                           'def unlink(name, *args, **kwargs):\n    real(name, *args, **kwargs)\n'
                           "    if name == 'VERSION':\n        os.kill(os.getppid(), 9)\n        os._exit(137)\n"
                           'os.unlink = unlink\nsys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name="__main__")\n')
        flag, stub = self.tmp / 'cut-off-done', self.tmp / 'tools/python3'
        stub.write_text(f'#!/bin/bash\nif [[ ${{2:-}} == */cleanup.py && ${{3:-}} == "{self.data}" && ! -e "{flag}" ]]; then\n'
                        f'  : > "{flag}"\n  exec /usr/bin/python3 -I "{wrapper}" "${{@:2}}"\nfi\nexec /usr/bin/python3 "$@"\n')
        stub.chmod(0o755)
        self.install_1_9()
        self.update()
        done = self.finish()
        self.assertNotEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(flag.exists())
        self.assertFalse((self.data / 'VERSION').exists())
        self.assertTrue((self.data / 'sunshift.py').exists())

    def test_a_cleanup_cut_off_after_version_is_finished_by_the_next_run(self):
        self.cut_off_after_version()
        text = self.finished()
        self.assertNotIn('is not the program Sunshift 1.9 installed', text)
        self.assertFalse(self.data.exists(), sorted(str(p) for p in self.data.rglob('*')) if self.data.exists() else '')
        self.assertEqual(self.check(), '')

    def test_a_cleanup_cut_off_after_version_is_still_offered_by_the_panel(self):
        # Without every other leftover the panel goes by: the folder itself still asks for "Finish the update".
        self.cut_off_after_version()
        state = self.home / '.local/state/sunshift'
        shutil.rmtree(state / 'install-backup')
        (state / 'installed').unlink(missing_ok=True)
        (self.home / '.local/bin/sunshift').unlink()
        self.assertEqual(self.check(), 'leftovers')

    @unittest.skipIf(os.geteuid() == 0, 'root may read any folder')
    def test_a_closed_folder_of_the_users_own_stays(self):
        self.install_1_9()
        vendor = self.data / 'vendor'
        shutil.rmtree(vendor)
        vendor.mkdir()
        vendor.chmod(0o000)
        self.addCleanup(lambda: vendor.exists() and vendor.chmod(0o755))
        self.update()
        done = self.finish()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        self.assertTrue(vendor.is_dir())
        # The note names the folder and does not call its content the user's: nobody could look.
        self.assertIn(f'Note: {vendor} could not be opened, so it stays as it is', done.stdout)
        self.assertNotIn('did not put there', done.stdout)
        self.assertFalse((self.data / 'sunshift.py').exists())

    def test_a_closed_folder_of_1_9_stays_and_the_note_says_what_may_be_in_it(self):
        """Closed, 1.9's own folder cannot be told from one of the user's: it stays whole, the update finishes, and
        the output says that files of 1.9 may be left in it, beside a note on the user's own files."""
        self.install_1_9()
        places = self.data / 'places'
        (self.data / 'my-notes.txt').write_text('mine\n')
        places.chmod(0o000)
        self.addCleanup(lambda: places.exists() and places.chmod(0o755))
        self.update()
        done = self.finish()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f'Note: {places} could not be opened, so it stays as it is. Files of Sunshift 1.9 that may '
                      'be in it are not removed', done.stdout)
        self.assertIn(f'Note: {self.data} holds files Sunshift 1.9 did not put there', done.stdout)
        self.assertEqual((self.data / 'my-notes.txt').read_text(), 'mine\n')
        self.assertEqual(self.check(), '')
        places.chmod(0o755)
        self.assertTrue((places / 'places.tsv.gz').exists())

    def test_own_additions_in_1_9_folders_stay_and_ask_nothing_more(self):
        self.install_1_9()
        own = [self.data / 'my-notes.txt', self.data / 'places/mine.csv',
               self.home / '.local/state/sunshift/install-backup/notes.txt']
        for path in own:
            path.write_text('mine\n')
        (self.data / 'broken').symlink_to(self.tmp / 'nowhere')
        self.update()
        self.assertEqual(self.check(), 'service')
        text = self.finished()
        for path in own:
            self.assertEqual(path.read_text(), 'mine\n', path)
        self.assertTrue((self.data / 'broken').is_symlink())
        for gone in ('sunshift.py', 'solar.py', 'VERSION', 'vendor', 'places/places.tsv.gz'):
            self.assertFalse((self.data / gone).exists(), gone)
        backup = self.home / '.local/state/sunshift/install-backup'
        self.assertEqual(sorted(p.name for p in backup.iterdir()), ['notes.txt'])
        self.assertIn('holds files Sunshift 1.9 did not put there', text)
        self.assertFalse((self.units / 'sunshift.service').exists())
        # Nothing of 1.9 is left, so the panel asks no more (no endless "Finish the update").
        self.assertEqual(self.check(), '')

    def test_own_files_in_the_panel_folder_of_1_9_stay(self):
        self.install_1_9()
        panel = self.config / 'omarchy/plugins/sunshift.panel'
        self.assertTrue((panel / 'Panel.qml').exists())
        (panel / 'mine.qml').write_text('Item {}\n')
        self.update()
        self.finished()
        self.assertEqual(sorted(p.name for p in panel.iterdir()), ['mine.qml'])
        self.assertEqual(self.check(), '')

    def test_a_service_in_another_folder_is_1_9s_only_when_its_command_names_that_folder(self):
        # Last audit of 2.2, migration-5: only the folder in the start command changed, to a checkout of the user's own, still counted as
        # 1.9's, and the service was removed. An install in another folder (XDG_DATA_HOME was set) is known by the
        # command it left, which holds the same folder.
        self.install_1_9()
        self.update()
        unit, command = self.units / 'sunshift.service', self.home / '.local/bin/sunshift'
        own = self.tmp / "it's my checkout/sunshift"
        moved = unit.read_text().replace(str(self.data), str(own))
        self.assertNotEqual(moved, unit.read_text())
        unit.write_text(moved)
        self.assertNotEqual(self.check(), 'service')
        for older in (True, False):
            with self.subTest(older=older):
                command.write_text(launcher_1_9(own, older))
                self.assertEqual(self.check(), 'service')
        command.write_text(launcher_1_9(self.data))
        text = self.finished()
        self.assertEqual(unit.read_text(), moved)
        self.assertIn(f'Note: {unit} does not start the program of Sunshift 1.9', text)
        self.assertEqual([c for c in self.log('systemctl.log') if 'stop sunshift' in c or 'disable sunshift' in c], [])
        self.assertEqual(self.check(), '')

    def test_a_service_of_1_9_in_a_folder_with_a_quote_is_found_and_removed(self):
        # External review of 2.1, F-008: the installer of 1.9 writes a " in the folder as \" into the start command,
        # which the check did not take for 1.9's. The service was then left running beside the bar's Sunshift, and
        # enabled with its program gone. The other characters systemd reads specially are escaped too.
        for folder in ('da"ta', 'da\\ta %h $x'):
            with self.subTest(folder=folder):
                self.setUp()
                self.environment['XDG_DATA_HOME'] = str(self.home / folder)
                self.data = self.home / folder / 'sunshift'
                self.install_1_9()
                self.update()
                self.assertEqual(self.check(), 'service')
                self.finished()
                self.assertFalse((self.units / 'sunshift.service').exists())
                self.assertFalse((self.home / 'service-active').exists(), 'the stop was sent')
                self.assertIn('--user disable sunshift.service', self.log('systemctl.log'))
                self.assertFalse(self.data.exists())
                self.assertEqual(self.check(), '')


class Interrupted(MigrationCase):
    """Release audit 14.12., A02: a step that fails ends with an error the panel shows, the install backup stays, the
    module stays while its line does, and a second run after the cause is mended finishes the update."""

    def setUp(self):
        super().setUp()
        self.install_1_9()
        self.update()
        self.module = self.lua.with_name('sunshift.lua')
        self.backup = self.home / '.local/state/sunshift/install-backup'

    def stub_python(self, failing):
        stub = self.tmp / 'tools/python3'
        stub.write_text(f'#!/bin/bash\nif [[ "$2" == {failing} ]]; then echo "disk full" >&2; exit 1; fi\nexec /usr/bin/python3 "$@"\n')
        stub.chmod(0o755)
        self.addCleanup(lambda: stub.unlink(missing_ok=True))
        return stub

    def test_the_line_in_hyprland_lua_that_cannot_be_taken_out(self):
        stub = self.stub_python('unrequire')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("Error: Sunshift's line could not be taken out", done.stderr)
        self.assertIn('install backup stays', done.stderr)
        self.assertNotIn('The update is finished', done.stdout)
        self.assertIn('require("hypr.sunshift")', self.lua.read_text())
        self.assertTrue(self.module.exists(), 'the module stays while the line that loads it does')
        self.assertTrue((self.backup / 'done').exists())
        self.assertEqual(self.check(), 'leftovers')
        # Mended: the second run finishes, and a third changes nothing.
        stub.unlink()
        self.finished()
        self.assertNotIn('hypr.sunshift"', self.lua.read_text())
        self.assertFalse(self.module.exists())
        self.assertEqual(self.check(), '')
        before = snapshot(self.home, NOISE)
        self.finished()
        self.assertEqual(snapshot(self.home, NOISE), before)

    def test_the_menu_file_that_cannot_be_written(self):
        stub = self.stub_python('remove')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1)
        self.assertIn("Error: Sunshift's rows could not be taken out of", done.stderr)
        self.assertIn('// sunshift:begin', self.menu.read_text())
        self.assertTrue((self.backup / 'done').exists())
        stub.unlink()
        self.finished()
        # Sunshift 1.9 made this file, so it goes with its rows.
        self.assertFalse(self.menu.exists() and 'sunshift:begin' in self.menu.read_text())
        self.assertEqual(self.check(), '')

    def test_a_menu_block_without_its_end_mark_changes_nothing(self):
        text = self.menu.read_text()
        self.menu.write_text(re.sub(r'// sunshift:end[^\n]*\n', '', text))
        broken = self.menu.read_text()
        self.assertNotEqual(broken, text)
        before = snapshot(self.home, NOISE)
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1)
        self.assertIn('have no end mark', done.stderr)
        self.assertEqual(snapshot(self.home, NOISE), before, 'found before anything changed')
        self.assertFalse([line for line in self.log('systemctl.log') if 'stop' in line], 'the service of 1.9 runs on')
        self.menu.write_text(text)
        self.finished()
        self.assertEqual(self.check(), '')

    def test_a_hyprland_lua_that_cannot_be_written_changes_nothing(self):
        self.lua.parent.chmod(0o555)
        self.lua.chmod(0o444)
        self.addCleanup(self.lua.parent.chmod, 0o755)
        before = snapshot(self.home, NOISE)
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1)
        self.assertIn('cannot be written', done.stderr)
        self.assertEqual(snapshot(self.home, NOISE), before)
        self.lua.parent.chmod(0o755)
        self.lua.chmod(0o644)
        self.finished()
        self.assertEqual(self.check(), '')

    def test_a_bar_that_does_not_answer_keeps_the_error(self):
        (self.home / 'busy').write_text('1000')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1)
        self.assertIn('Error: the bar did not answer', done.stderr.splitlines()[-1])
        (self.home / 'busy').write_text('0')
        self.finished()
        self.assertEqual(self.check(), '')

    def systemd_told(self):
        return [call for call in self.log('systemctl.log') if 'daemon-reload' in call or 'hyprsunset.service' in call]

    def test_a_run_that_failed_after_the_service_files_went_still_tells_systemd(self):
        """A second run finds no service file of 1.9 any more; systemd must still read its files anew and hyprsunset
        run as it did before 1.9. Told once: a third run leaves both alone."""
        told = ['--user daemon-reload', '--user restart hyprsunset.service']
        # A cp that fails while hyprsunset.conf is put back: after the service files went, before systemd is told.
        cp = self.tmp / 'tools/cp'
        cp.write_text('#!/bin/bash\nfor last; do :; done\n'
                      '[[ -e $HOME/cp-fails && $last == */hyprsunset.conf* ]] && exit 1\nexec /usr/bin/cp "$@"\n')
        cp.chmod(0o755)
        (self.home / 'cp-fails').write_text('')
        (self.home / 'systemctl.log').write_text('')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('could not be put back', done.stderr)
        self.assertFalse((self.units / 'sunshift.service').exists())
        self.assertFalse((self.units / 'hyprsunset.service.d').exists())
        self.assertEqual(self.systemd_told(), [])
        self.assertEqual(self.check(), 'leftovers')
        # Mended, but a later step fails: systemd is told in this run.
        (self.home / 'cp-fails').unlink()
        stub = self.stub_python('unrequire')
        (self.home / 'systemctl.log').write_text('')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("Sunshift's line could not be taken out", done.stderr)
        self.assertEqual(self.systemd_told(), told)
        # The run that finishes does not tell it again, and nothing of the mark is left.
        stub.unlink()
        (self.home / 'systemctl.log').write_text('')
        self.finished()
        self.assertEqual(self.systemd_told(), [])
        self.assertEqual(self.check(), '')
        self.assertFalse(self.backup.exists())

    def test_without_an_install_backup_a_second_run_tells_systemd_too(self):
        shutil.rmtree(self.backup)
        self.sunset.unlink()
        # The run is killed right after the service files went: rmdir is the step after them.
        rmdir = self.tmp / 'tools/rmdir'
        rmdir.write_text('#!/bin/bash\n[[ -e $HOME/cut-off && $* == *hyprsunset.service.d* ]] && kill -KILL $PPID\nexec /usr/bin/rmdir "$@"\n')
        rmdir.chmod(0o755)
        (self.home / 'cut-off').write_text('')
        (self.home / 'systemctl.log').write_text('')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertFalse((self.units / 'sunshift.service').exists())
        self.assertEqual(self.systemd_told(), [])
        (self.home / 'cut-off').unlink()
        self.finished()
        self.assertEqual(self.systemd_told(), ['--user daemon-reload', '--user restart hyprsunset.service'])
        self.assertEqual(self.check(), '')
        self.assertFalse(self.backup.exists(), 'the folder made for the mark goes with it')

    def test_copies_put_beside_hyprsunset_conf_are_not_made_twice(self):
        """A run that fails after the saved versions were put beside hyprsunset.conf leaves them there; the next run
        must not put the same versions there again under new names."""
        install = self.tmp / 'checkout/install.sh'
        for hour in (8, 9):
            self.sunset.write_text(f'profile {{ time = {hour}:00 }}\n')
            done = subprocess.run([str(install)], env=self.environment, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.update()
        self.assertTrue((self.backup / 'hyprsunset.conf.latest').exists())
        self.assertEqual(len(list(self.backup.glob('hyprsunset.conf.earlier.*'))), 1)

        def beside():
            return sorted(p.read_text() for p in self.sunset.parent.glob('hyprsunset.conf.before-sunshift*'))
        versions = ['profile { time = 7:00 }\n', 'profile { time = 8:00 }\n']
        stub = self.stub_python('unrequire')
        first = self.sunset.with_name('hyprsunset.conf.before-sunshift')
        for run in range(2):
            done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertEqual(beside(), versions)
            (second,) = (p for p in self.sunset.parent.glob('hyprsunset.conf.before-sunshift*') if p != first)
            # The note on a version is the whole line, with the path to its end (one path begins with the other).
            # The version of an earlier update is still in the backup in the second run, so its note comes again.
            self.assertIn(f'Note: a {self.sunset} saved by an earlier update is in {second}.\n', done.stdout)
            # The one from before Sunshift is named by the run that put it there; after it the backup holds the
            # newest version in its place.
            before = f'Note: the {self.sunset} you had before Sunshift is in {first}; your newer one is put back.\n'
            (self.assertIn if run == 0 else self.assertNotIn)(before, done.stdout)
        stub.unlink()
        self.finished()
        self.assertEqual(beside(), versions)
        self.assertEqual(self.sunset.read_text(), 'profile { time = 9:00 }\n')
        self.assertEqual(self.check(), '')

    def test_a_daemon_reload_that_failed_is_asked_for_again_by_the_next_run(self):
        """Final review of 2.1, update-1: the mark for the next run went also when systemd did not answer, so a run
        that failed after that never asked again, and the note was the only trace of it."""
        (self.home / 'systemctl-fails').write_text('')
        stub = self.stub_python('unrequire')  # a later step fails
        (self.home / 'systemctl.log').write_text('')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("Note: systemd did not answer; run 'systemctl --user daemon-reload' in your desktop session.\n", done.stdout)
        self.assertIn('--user daemon-reload', self.systemd_told())
        self.assertTrue((self.backup / 'units-removed').exists())
        (self.home / 'systemctl-fails').unlink()
        stub.unlink()
        (self.home / 'systemctl.log').write_text('')
        self.finished()
        self.assertEqual(self.systemd_told(), ['--user daemon-reload', '--user restart hyprsunset.service'])
        self.assertEqual(self.check(), '')
        self.assertFalse(self.backup.exists())

    def test_a_newer_file_that_stays_beside_a_changed_one_is_not_said_to_be_put_back(self):
        """Final review of 2.1, update-2: changed after the last install, hyprsunset.conf stays and the newer saved
        file goes beside it; the first note still said "your newer one is put back"."""
        self.sunset.write_text('profile { time = 8:00 }\n')
        done = subprocess.run([str(self.tmp / 'checkout/install.sh')], env=self.environment, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.update()
        self.sunset.write_text('profile { time = 9:00 }\n')
        out = self.finished()
        first = self.sunset.with_name('hyprsunset.conf.before-sunshift')
        self.assertIn(f'Note: the {self.sunset} you had before Sunshift is in {first}.\n', out)
        self.assertNotIn('your newer one is put back', out)
        self.assertIn('was changed after Sunshift was installed, so it stays as it is', out)
        self.assertEqual(self.sunset.read_text(), 'profile { time = 9:00 }\n')
        self.assertEqual(first.read_text(), 'profile { time = 7:00 }\n')
        (other,) = self.sunset.parent.glob('hyprsunset.conf.before-sunshift.*')
        self.assertEqual(other.read_text(), 'profile { time = 8:00 }\n')

    def test_a_run_killed_while_a_copy_is_put_beside_leaves_no_empty_copy(self):
        """Final review of 2.1, update-3: killed as a copy beside hyprsunset.conf is begun (its name taken, nothing in
        it yet), a run left an empty hyprsunset.conf.before-sunshift.XXXXXX for good, which looks like an earlier
        configuration that was empty."""
        install = self.tmp / 'checkout/install.sh'
        for hour in (8, 9):
            self.sunset.write_text(f'profile {{ time = {hour}:00 }}\n')
            done = subprocess.run([str(install)], env=self.environment, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.update()
        cp = killing(self.tmp, 'cp', '*/hyprsunset.conf.before-sunshift.*', ': > "$last"')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 137, done.stdout + done.stderr)
        self.assertIn('', [p.read_text() for p in self.sunset.parent.glob('hyprsunset.conf.before-sunshift.*')], 'left empty')
        cp.unlink()
        self.finished()
        copies = sorted(self.sunset.parent.glob('hyprsunset.conf.before-sunshift*'))
        self.assertEqual(sorted(p.read_text() for p in copies), ['profile { time = 7:00 }\n', 'profile { time = 8:00 }\n'])
        self.assertEqual(self.sunset.read_text(), 'profile { time = 9:00 }\n')
        self.assertEqual(self.check(), '')

    def test_a_run_killed_while_the_first_copy_is_put_beside_leaves_no_empty_copy(self):
        """The same for the first copy, under the bare name hyprsunset.conf.before-sunshift: the cleanup knew only the
        names with a random ending, so the empty file stayed for good and the next copy took a random name instead
        (review of the 2.1 texts, 16.12.)."""
        install = self.tmp / 'checkout/install.sh'
        for hour in (8, 9):
            self.sunset.write_text(f'profile {{ time = {hour}:00 }}\n')
            done = subprocess.run([str(install)], env=self.environment, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.update()
        cp = killing(self.tmp, 'cp', '*/hyprsunset.conf.before-sunshift', ': > "$last"')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 137, done.stdout + done.stderr)
        self.assertEqual(self.sunset.with_name('hyprsunset.conf.before-sunshift').read_text(), '', 'left empty')
        cp.unlink()
        self.finished()
        copies = sorted(self.sunset.parent.glob('hyprsunset.conf.before-sunshift*'))
        self.assertEqual(sorted(p.read_text() for p in copies), ['profile { time = 7:00 }\n', 'profile { time = 8:00 }\n'])
        self.assertEqual(self.sunset.read_text(), 'profile { time = 9:00 }\n')
        self.assertEqual(self.check(), '')

    def test_a_copy_that_cannot_be_made_does_not_remove_one_of_an_earlier_run(self):
        """Only the copies of this run go when one of them fails, not one a run before it left there."""
        install = self.tmp / 'checkout/install.sh'
        for hour in (8, 9):
            self.sunset.write_text(f'profile {{ time = {hour}:00 }}\n')
            done = subprocess.run([str(install)], env=self.environment, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.update()
        # As a run before left it: the version from before Sunshift lies beside the file already.
        first = self.sunset.with_name('hyprsunset.conf.before-sunshift')
        first.write_text('profile { time = 7:00 }\n')
        cp = self.tmp / 'tools/cp'
        cp.write_text('#!/bin/bash\nfor last; do :; done\n[[ $last == */hyprsunset.conf.before-sunshift* ]] && exit 1\nexec /usr/bin/cp "$@"\n')
        cp.chmod(0o755)
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('could not be put beside', done.stderr)
        self.assertEqual(first.read_text(), 'profile { time = 7:00 }\n')
        self.assertEqual([p.name for p in self.sunset.parent.glob('hyprsunset.conf.before-sunshift*')], [first.name])


class MenuPutBack(MigrationCase):
    """Codex release review 15.12., F-004: a menu file that held only comments got braces and Sunshift's rows from
    1.9; the update takes the rows out and puts the file back as it was. That copy was written straight over the
    file, and a run cut off there left no rows for the next run to go by, which then removed the last whole copy."""

    def test_a_copy_that_fails_leaves_the_file_whole_and_the_next_run_puts_it_back(self):
        mine = '// my notes for the menu\n'
        self.menu.parent.mkdir(parents=True, exist_ok=True)
        self.menu.write_text(mine)
        self.install_1_9()
        self.assertIn('// sunshift:begin', self.menu.read_text())
        backup = self.home / '.local/state/sunshift/install-backup'
        self.assertEqual((backup / 'omarchy-menu.jsonc').read_text(), mine)
        self.update()
        # cp writes half of the file and fails (a full disk).
        stub = self.tmp / 'tools/cp'
        stub.write_text('#!/bin/bash\nif [[ ${*: -2:1} == */install-backup/omarchy-menu.jsonc ]]; then '
                        'printf "// my" > "${*: -1}"; echo "No space left on device" >&2; exit 1; fi\nexec /usr/bin/cp "$@"\n')
        stub.chmod(0o755)
        self.addCleanup(lambda: stub.unlink(missing_ok=True))
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('could not be put back', done.stderr)
        self.assertNotIn('// sunshift:begin', self.menu.read_text())
        self.assertIn(mine, self.menu.read_text(), 'whole: the comments and the braces, not half a copy')
        self.assertEqual([f.name for f in self.menu.parent.iterdir()], [self.menu.name], 'no half copy left beside it')
        self.assertEqual((backup / 'omarchy-menu.jsonc').read_text(), mine)
        stub.unlink()
        self.finished()
        self.assertEqual(self.menu.read_text(), mine)
        self.assertEqual(self.check(), '')


    def linked_menu(self):
        """The menu file as a link into dotfiles, reachable when 1.9 was installed: its rows went into the target."""
        dotfiles = self.tmp / 'dotfiles'
        dotfiles.mkdir()
        (dotfiles / 'omarchy-menu.jsonc').write_text(self.MINE)
        self.menu.parent.mkdir(parents=True, exist_ok=True)
        self.menu.symlink_to(dotfiles / 'omarchy-menu.jsonc')
        self.install_1_9()
        self.assertIn('// sunshift:begin', (dotfiles / 'omarchy-menu.jsonc').read_text())
        self.update()
        return dotfiles

    MINE = '{\n  "mine": {"label":"Mine"},\n}\n'

    def stops_and_changes_nothing(self, says, skip=()):
        before = snapshot(self.home, NOISE + skip)
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(says, done.stderr)
        self.assertEqual(snapshot(self.home, NOISE + skip), before)
        self.assertFalse([line for line in self.log('systemctl.log') if 'stop' in line or 'disable' in line])

    def test_a_linked_menu_whose_target_is_away_changes_nothing(self):
        # External review of 2.1, F-007: a link whose target was away (a drive not mounted) counted as no menu file:
        # the update removed the backup and the command and said it was done, and once the drive was back the menu
        # had 1.9's rows again, pointing at a command that was gone.
        dotfiles = self.linked_menu()
        dotfiles.rename(self.tmp / 'away')
        self.stops_and_changes_nothing('links to a file that cannot be reached right now')
        (self.tmp / 'away').rename(dotfiles)
        self.finished()
        self.assertEqual((dotfiles / 'omarchy-menu.jsonc').read_text(), self.MINE)
        self.assertTrue(self.menu.is_symlink())

    def test_a_menu_link_gone_for_good_has_a_way_out_without_a_backup(self):
        # Review of the F-007 fix: without an install backup a link that leads nowhere stopped every run, and the
        # message named only "make it reachable". It names the other way out, and taking the link away lets the
        # update finish.
        dotfiles = self.linked_menu()
        dotfiles.rename(self.tmp / 'away')
        shutil.rmtree(self.home / '.local/state/sunshift/install-backup')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('or remove the link if that file is gone for good', done.stderr)
        self.menu.unlink()
        self.finished()
        self.assertEqual(self.check(), '')
        self.assertEqual(self.check(), '')

    @unittest.skipIf(os.geteuid() == 0, 'root reads a file without read permission')
    def test_an_unreadable_menu_changes_nothing(self):
        # External review of 2.1, F-007: grep's "cannot read" counted as "no rows", and the backup went.
        self.menu.parent.mkdir(parents=True, exist_ok=True)
        self.menu.write_text(self.MINE)
        self.install_1_9()
        self.assertIn('// sunshift:begin', self.menu.read_text())
        self.update()
        rows = self.menu.read_text()
        self.menu.chmod(0)
        self.addCleanup(lambda: self.menu.chmod(0o644))
        self.stops_and_changes_nothing(f'Error: {self.menu} cannot be read, so nothing was changed.',
                                       ('.config/omarchy/extensions/omarchy-menu.jsonc',))
        self.menu.chmod(0o644)
        self.assertEqual(self.menu.read_text(), rows)
        self.finished()
        self.assertEqual(self.menu.read_text(), self.MINE)
        self.assertEqual(self.check(), '')

    def test_a_menu_link_that_led_nowhere_already_at_the_install_does_not_stop_it(self):
        # The counter case: 1.9 wrote nothing through a link to nowhere and saved nothing for it.
        self.menu.parent.mkdir(parents=True, exist_ok=True)
        self.menu.symlink_to(self.tmp / 'nowhere.jsonc')
        self.install_1_9()
        self.update()
        self.finished()
        self.assertTrue(self.menu.is_symlink())
        self.assertFalse((self.tmp / 'nowhere.jsonc').exists())
        self.assertEqual(self.check(), '')

    def killed_while_put_back(self, first):
        """Final review of 2.1, update-3: as with hyprsunset.conf, a run cut off as it put the menu file back left its
        copy beside it for good, empty or whole."""
        mine = '// my notes for the menu\n'
        self.menu.parent.mkdir(parents=True, exist_ok=True)
        self.menu.write_text(mine)
        self.install_1_9()
        self.update()
        stub = killing(self.tmp, 'cp', '*/omarchy-menu.jsonc.*.sunshift-new', first)
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 137, done.stdout + done.stderr)
        self.assertEqual(len(list(self.menu.parent.glob('omarchy-menu.jsonc.*.sunshift-new'))), 1, 'the copy is left behind')
        stub.unlink()
        self.finished()
        self.assertEqual([f.name for f in self.menu.parent.iterdir()], [self.menu.name])
        self.assertEqual(self.menu.read_text(), mine)
        self.assertEqual(self.check(), '')

    def test_a_run_killed_before_the_menu_file_is_copied_back_leaves_no_copy(self):
        self.killed_while_put_back('')

    def test_a_run_killed_after_the_menu_file_is_copied_back_leaves_no_copy(self):
        self.killed_while_put_back('/usr/bin/cp "$@"')


class OwnRowsInTheMenu(MigrationCase):
    """Last audit of 2.2, migration-4: a row the user added or changed between Sunshift's marks in the menu file went
    with the block, and with the file when 1.9 had made it. The whole file is now kept beside it first."""

    def own_row(self, link=False):
        if link:
            self.menu.symlink_to(self.tmp / 'my-menu.jsonc')
            (self.tmp / 'my-menu.jsonc').write_text('{\n  "x": {"label":"X"},\n}\n')
        self.install_1_9()
        self.update()
        text = self.menu.read_text().replace('  // sunshift:end', '  "mine": {"label":"Mine"},\n  // sunshift:end')
        self.assertIn('"mine"', text)
        self.menu.write_text(text)
        return text

    def test_the_whole_file_is_kept_and_named(self):
        for link in (False, True):
            with self.subTest(link=link):
                self.setUp()
                text = self.own_row(link)
                real = self.menu.resolve()
                kept = real.with_name(real.name + '.before-sunshift-2')
                preview = self.finish('--preview').stdout
                self.assertIn(f'Would: Keep your changed version of {real} as {kept}\n', preview)
                self.assertFalse(kept.exists())
                done = self.finished()
                self.assertEqual(kept.read_text(), text)
                self.assertIn(f"Note: lines between Sunshift's marks in {self.menu} were your own, and they go with Sunshift's rows. "
                              f'The file as it was is kept as {kept}.', done)
                self.assertEqual(self.menu.exists(), link)
                if link:
                    self.assertTrue(self.menu.is_symlink())
                    self.assertEqual(real.read_text(), '{\n  "x": {"label":"X"},\n}\n')
                self.assertEqual(self.check(), '')

    def test_a_run_cut_off_is_finished_with_one_copy(self):
        text = self.own_row()
        stub = self.tmp / 'tools/python3'
        stub.write_text('#!/bin/bash\n[[ $2 == remove ]] && { kill -9 $PPID; exit 1; }\nexec /usr/bin/python3 "$@"\n')
        stub.chmod(0o755)
        self.assertEqual(self.finish().returncode, 137)
        stub.unlink()
        self.assertEqual(self.menu.read_text(), text)
        self.finished()
        self.assertEqual([(p.name, p.read_text()) for p in self.menu.parent.iterdir()], [('omarchy-menu.jsonc.before-sunshift-2', text)])
        self.assertEqual(self.check(), '')

    def test_a_copy_that_cannot_be_made_changes_nothing(self):
        self.own_row()
        self.menu.parent.chmod(0o555)
        self.addCleanup(self.menu.parent.chmod, 0o755)
        before = snapshot(self.home, NOISE + ('service-active',))
        done = self.finish()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f'Error: your changes to {self.menu} could not be kept as {self.menu}.before-sunshift-2, so nothing was changed.', done.stderr)
        self.assertEqual(snapshot(self.home, NOISE + ('service-active',)), before)
        self.assertEqual(self.log('systemctl.log')[-1], '--user start sunshift.service')

    def test_the_rows_as_1_9_wrote_them_leave_no_copy(self):
        self.install_1_9()
        self.update()
        self.assertNotIn('Note:', self.finished())
        self.assertEqual(list(self.menu.parent.iterdir()), [])


class MenuEncoding(MigrationCase):
    """Independent grading of 2.1: a menu file with a byte that is not UTF-8 (a comment saved as Latin-1, say) made
    menu.py stop with a traceback, and "Finish the update" then said Sunshift's rows had no end mark, which was not
    true and could not be fixed by editing them. The file is read as it is written: other bytes pass through."""

    def test_rows_in_a_file_with_a_latin_1_comment_go_and_the_comment_stays(self):
        self.menu.parent.mkdir(parents=True, exist_ok=True)
        self.menu.write_text('{\n}\n')
        self.install_1_9()
        self.assertIn('// sunshift:begin', self.menu.read_text())
        self.menu.write_bytes(self.menu.read_bytes() + b'// caf\xe9 au lait\n')
        self.update()
        out = self.finished()
        self.assertNotIn('no end mark', out)
        self.assertNotIn(b'sunshift:begin', self.menu.read_bytes())
        self.assertIn(b'// caf\xe9 au lait\n', self.menu.read_bytes())

    def test_menu_py_reads_and_writes_the_bytes_as_they_are(self):
        menu = self.tmp / 'menu.jsonc'
        # As 1.9 put its block in: a line break before it, and its last line takes the next line break with it.
        menu.write_bytes(b'{\n  // caf\xe9\n  // sunshift:begin\n  "x": 1,\n  // sunshift:end (and this line break)\n\n}\n')
        tool = [sys.executable, '-P', str(ROOT / 'migration/menu.py')]
        removable = subprocess.run([*tool, 'removable', str(menu)], env=self.environment, capture_output=True, text=True)
        self.assertEqual((removable.returncode, removable.stderr), (0, ''))
        removed = subprocess.run([*tool, 'remove', str(menu)], env=self.environment, capture_output=True, text=True)
        self.assertEqual((removed.returncode, removed.stderr), (0, ''))
        self.assertEqual(menu.read_bytes(), b'{\n  // caf\xe9\n}\n')


class ChangedMeanwhile(MigrationCase):
    """Last audit of 2.2, migration-2: a file of the user's own that is saved between Sunshift's look at it and its
    replacement keeps the newer version. The update says so and the next run finishes it."""

    MINE = '// my notes for the menu\n'

    def setUp(self):
        super().setUp()
        self.menu.write_text(self.MINE)
        self.install_1_9()
        self.update()

    def stops(self, path, newer):
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stderr.splitlines()[-1], f'Error: {path} was changed by something else just now, so it was left as it is. '
                         f'The install backup stays in {self.home}/.local/state/sunshift/install-backup. Try again.')
        self.assertEqual(path.read_text(), newer)
        self.assertEqual([p.name for p in path.parent.iterdir() if p.name.startswith(path.name) and p != path], [])
        self.assertTrue((self.home / '.local/state/sunshift/install-backup/done').exists())

    def test_a_save_while_menu_py_writes(self):
        stub, wrapper = self.tmp / 'tools/python3', self.tmp / 'saved-meanwhile.py'
        wrapper.write_text('import os, runpy, sys\nreal, path = os.fsync, sys.argv[3]\n'
                           "def fsync(descriptor):\n    open(path, 'a').write('-- newer\\n')\n    real(descriptor)\n"
                           'os.fsync = fsync\nsys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name="__main__")\n')
        for word, path in (('unrequire', self.lua), ('remove', self.menu)):
            with self.subTest(word=word):
                stub.write_text(f'#!/bin/bash\n[[ $2 == {word} ]] && exec /usr/bin/python3 "{wrapper}" "$@"\nexec /usr/bin/python3 "$@"\n')
                stub.chmod(0o755)
                self.stops(path, path.read_text() + '-- newer\n')
        stub.unlink()
        self.finished()
        self.assertEqual(self.lua.read_text().splitlines()[-1], '-- newer')
        self.assertNotIn('sunshift', self.lua.read_text() + self.menu.read_text())
        self.assertEqual(self.menu.read_text(), self.MINE + '{\n}\n-- newer\n')
        self.assertEqual(self.check(), '')

    def test_a_save_while_a_file_is_put_back(self):
        stub = self.tmp / 'tools/cp'
        for path in (self.sunset, self.menu):
            with self.subTest(path=path.name):
                stub.write_text(f'#!/bin/bash\n/usr/bin/cp "$@" || exit\n[[ ${{*: -1}} != *.before-sunshift && ${{*: -1}} == "{path}".* ]] && echo "// newer" >> "{path}"\nexit 0\n')
                stub.chmod(0o755)
                newer = path.read_text() + '// newer\n' if path == self.sunset else self.MINE + '{\n}\n// newer\n'
                self.stops(path, newer)
                stub.unlink()
        text = self.finished()
        self.assertIn(f'Note: {self.sunset} was changed after Sunshift was installed, so it stays as it is.', text)
        self.assertEqual(self.sunset.with_name('hyprsunset.conf.before-sunshift').read_text(), 'profile { time = 7:00 }\n')
        self.assertEqual(self.menu.read_text(), self.MINE + '{\n}\n// newer\n')
        self.assertEqual(self.check(), '')


class LuaText(MigrationCase):
    """Release audit 14.12., A14: the line inside Lua text (long strings and long comments of any level) is text; the
    real line right after it is taken out, and a module of a similar name stays."""

    def test_only_the_real_line_goes(self):
        self.update()
        for opening, closing in (('[[', ']]'), ('[=[', ']=]'), ('[==[', ']==]'), ('--[[', ']]'), ('--[=[', ']=]')):
            with self.subTest(opening=opening):
                literal = f'local note = {opening}\nrequire("hypr.sunshift")\n{closing}\n'
                similar = 'require("hypr.sunshift_keys")\nrequire("hypr.sunshiftx")\n'
                self.lua.write_text(literal + similar)
                self.assertEqual(self.check(), '', 'text alone is no leftover')
                self.finished()
                self.assertEqual(self.lua.read_text(), literal + similar)
                self.lua.write_text(literal + 'require("hypr.sunshift")\n' + similar)
                self.assertEqual(self.check(), 'leftovers')
                self.finished()
                self.assertEqual(self.lua.read_text().rstrip('\n'), (literal + similar).rstrip('\n'))

    def test_a_line_inside_a_quoted_string_spanning_brackets_is_code_after_it(self):
        self.update()
        self.lua.write_text('local s = "[[" -- not a long string\nrequire("hypr.sunshift")\n')
        self.assertEqual(self.check(), 'leftovers')


class OwnShortcutsOf19(MigrationCase):
    """Release audit 14.12., A15 for the shortcut file of 1.9: lines of the user's own added to it keep the file and
    the line that loads it."""

    def test_own_lines_keep_the_file(self):
        self.install_1_9()
        module = self.lua.with_name('sunshift.lua')
        module.write_text(module.read_text() + 'o.bind("SUPER + K", "mine", "kitty")\n')
        mine = module.read_text()
        self.update()
        self.assertEqual(self.check(), 'service')
        text = self.finished()
        self.assertIn('holds lines of your own', text)
        self.assertEqual(module.read_text(), mine)
        self.assertIn('require("hypr.sunshift")', self.lua.read_text())
        self.assertEqual(self.check(), '')

    def test_keys_in_a_kept_file_that_lose_their_command_are_named(self):
        # Last audit of 2.2, migration-6: the file stayed, but not the command its keys of 1.9 run, and nothing said so.
        module = self.lua.with_name('sunshift.lua')
        note = (f'Note: the shortcuts in {module} that run the command of Sunshift 1.9 do nothing any more, because that command goes. '
                'You can delete those lines; the panel can add the Super + brightness keys again.')
        self.install_1_9()
        module.write_text(module.read_text() + 'o.bind("SUPER + K", "mine", "kitty")\n')
        self.update()
        self.assertIn(note, self.finish('--preview').stdout)
        self.assertIn(note, self.finished())
        self.assertFalse((self.home / '.local/bin/sunshift').exists())
        # Not of a file without such keys, nor when the command is the user's own and stays.
        for text, command in (('-- my own keys\n', None), (None, '#!/bin/sh\necho mine\n')):
            with self.subTest(text=text):
                self.setUp()
                module = self.lua.with_name('sunshift.lua')
                self.install_1_9()
                module.write_text(text or module.read_text() + '-- mine\n')
                if command:
                    (self.home / '.local/bin/sunshift').write_text(command)
                self.update()
                self.assertNotIn('do nothing any more', self.finished())

    def test_own_lines_that_call_or_name_sunshift_keep_the_file(self):
        # Codex release review 15.12., F-001: every line with the word Sunshift counted as 1.9's own, and so did
        # every comment, so the update deleted the file with a key or note the user had added.
        self.install_1_9()
        module = self.lua.with_name('sunshift.lua')
        written = module.read_text()
        command = re.search(r'''"('[^"]*/sunshift') toggle"''', written)[1]
        for mine in (f'o.bind("SUPER + F9", "Sunshift: reading", "{command} profile reading")\n',
                     '-- my key for Sunshift below\n', '-- a note of my own\n',
                     written.splitlines()[1].replace('SUPER + ALT + N', 'SUPER + ALT + M') + '\n'):
            with self.subTest(mine=mine):
                module.write_text(written + mine)
                done = subprocess.run(['python3', str(ROOT / 'migration/menu.py'), 'own-lines', str(module)], env=self.environment)
                self.assertEqual(done.returncode, 0)
        # Re-audit 15.12.: the folder of the night-light command changed to one of the user's own.
        folder = re.search(r'local first = \{ "([^"]*)", omarchy', written)[1]
        self.assertTrue(folder.endswith('/sunshift/omarchy-bin'), folder)
        for other in ('/opt/my-tools/bin', folder + '-mine', '/srv/moved/sunshift/omarchy-bin'):
            with self.subTest(other=other):
                module.write_text(written.replace(folder, other))
                done = subprocess.run(['python3', str(ROOT / 'migration/menu.py'), 'own-lines', str(module)], env=self.environment)
                self.assertEqual(done.returncode, 0)
        module.write_text(written + '-- my key for Sunshift below\n')
        self.update()
        self.assertIn('holds lines of your own', self.finished())
        self.assertEqual(module.read_text(), written + '-- my key for Sunshift below\n')
        self.assertIn('require("hypr.sunshift")', self.lua.read_text())

    def test_a_file_that_cannot_be_read_to_the_end_stays(self):
        # Codex re-audit 15.12., F-012: a line in another text encoding made the check fail, and a failed check
        # counted as "no line of the user's own", so the update deleted the file and the line that loads it.
        self.install_1_9()
        module = self.lua.with_name('sunshift.lua')
        mine = module.read_bytes() + 'o.bind("SUPER + K", "für mich", "kitty")\n'.encode('latin-1')
        module.write_bytes(mine)
        done = subprocess.run(['python3', str(ROOT / 'migration/menu.py'), 'own-lines', str(module)], env=self.environment)
        self.assertEqual(done.returncode, 0)
        self.update()
        self.assertIn('holds lines of your own', self.finished())
        self.assertEqual(module.read_bytes(), mine)
        self.assertIn('require("hypr.sunshift")', self.lua.read_text())

    def test_hyprland_lua_in_another_encoding_still_loses_only_sunshifts_line(self):
        # Codex re-audit 15.12., F-013: a comment that is not UTF-8 made the look for Sunshift's line fail; the line
        # stayed, the shortcut file behind it went, and the update said it had finished.
        self.install_1_9()
        module = self.lua.with_name('sunshift.lua')
        note = '-- Tasten für mich\n'.encode('latin-1')
        self.lua.write_bytes(note + self.lua.read_bytes())
        self.update()
        self.assertEqual(self.check(), 'service')
        self.finished()
        self.assertFalse(module.exists())
        self.assertTrue(self.lua.read_bytes().startswith(note), 'its other bytes are as they were')
        self.assertNotIn(b'hypr.sunshift"', self.lua.read_bytes())

    @unittest.skipIf(os.geteuid() == 0, 'root reads every file')
    def test_hyprland_lua_that_cannot_be_read_changes_nothing(self):
        self.install_1_9()
        module = self.lua.with_name('sunshift.lua')
        self.update()
        mode = self.lua.stat().st_mode & 0o7777
        before = snapshot(self.home, NOISE)
        self.lua.chmod(0)
        self.addCleanup(self.lua.chmod, mode)
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.lua.chmod(mode)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('cannot be read, so nothing was changed', done.stderr)
        self.assertTrue(module.exists())
        self.assertEqual(snapshot(self.home, NOISE), before)
        self.finished()
        self.assertFalse(module.exists())
        self.assertNotIn('hypr.sunshift"', self.lua.read_text())

    @unittest.skipIf(os.geteuid() == 0, 'root reads every file')
    def test_hyprland_lua_unreadable_after_the_line_went_keeps_the_shortcut_file(self):
        # Codex re-audit (GPT-6.3 Astra) 15.12., F-013 partial: the last look after taking the line out took "could
        # not read" (2) for "the line is gone", and the shortcut file was deleted without knowing that.
        self.install_1_9()
        module = self.lua.with_name('sunshift.lua')
        self.update()
        mode = self.lua.stat().st_mode & 0o7777
        self.addCleanup(self.lua.chmod, mode)
        wrapper = self.tmp / 'wrapper'
        wrapper.mkdir()
        (wrapper / 'python3').write_text('#!/bin/bash\n/usr/bin/python3 "$@"; rc=$?\n'
                                         'if [[ $rc == 0 && $2 == unrequire ]]; then chmod 0 "$3"; fi\nexit $rc\n')
        (wrapper / 'python3').chmod(0o755)
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0', PATH=f'{wrapper}:{self.environment["PATH"]}')
        self.lua.chmod(mode)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('could not be taken out of', done.stderr)
        self.assertTrue(module.exists())
        self.finished()
        self.assertFalse(module.exists())
        self.assertNotIn('hypr.sunshift"', self.lua.read_text())

    def test_hyprland_lua_as_a_link_whose_target_is_gone_changes_nothing(self):
        # Codex re-audit (GPT-6.3 Astra) 15.12., F-013 partial: a link that points nowhere for the moment looked like
        # no hyprland.lua at all, the shortcut file went, and once the target was back it loaded a missing file.
        self.install_1_9()
        module = self.lua.with_name('sunshift.lua')
        self.update()
        real = self.config / 'hypr/real-hyprland.lua'
        self.lua.rename(real)
        self.lua.symlink_to(self.config / 'hypr/away/hyprland.lua')
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('cannot be read', done.stderr)
        self.assertTrue(module.exists())
        self.lua.unlink()
        self.lua.symlink_to(real)
        self.finished()
        self.assertFalse(module.exists())
        self.assertNotIn('hypr.sunshift"', real.read_text())

    def test_every_form_1_9_wrote_is_its_own(self):
        # The file as 1.9.3 writes it here, with the keys taken (its two notes instead), and as 1.3 wrote it.
        self.install_1_9()
        module = self.lua.with_name('sunshift.lua')
        written = module.read_text().splitlines()
        self.assertIn('SUPER + ALT + N', written[1])
        taken = [written[0], '-- Super + Alt + N was already used when Sunshift was installed.', written[2],
                 '-- Super + brightness keys were already used when Sunshift was installed.', '', *written[5:]]
        first = [*written[:2], '', *written[written.index('') + 1:]]
        for lines in (written, taken, first):
            module.write_text('\n'.join(lines) + '\n')
            done = subprocess.run(['python3', str(ROOT / 'migration/menu.py'), 'own-lines', str(module)], env=self.environment)
            self.assertEqual(done.returncode, 1, lines)

    def test_the_file_as_1_9_wrote_it_goes(self):
        self.install_1_9()
        self.update()
        self.finished()
        self.assertFalse(self.lua.with_name('sunshift.lua').exists())


class RemovedBeforeFinish(MigrationCase):
    """migration-1: `omarchy plugin remove` before "Finish the update" leaves Sunshift 1.9 as it was. DETAILS names
    the way out, the uninstall.sh of 1.9 in the old program folder, and warns of deleting the state folder before it:
    both are run here, so that neither sentence is a guess."""
    def removed_unfinished(self):
        self.install_1_9(plugin=True)
        self.update()
        self.assertEqual(self.check(), 'service')
        shutil.rmtree(self.plugin)  # what `omarchy plugin remove` does to the folder

    def uninstall(self):
        return subprocess.run([str(self.data / 'uninstall.sh')], env=self.environment, capture_output=True, text=True, timeout=60)

    def test_1_9_stays_whole(self):
        self.removed_unfinished()
        for left in (self.units / 'sunshift.service', self.config / 'hypr/sunshift.lua', self.home / '.local/bin/sunshift',
                     self.data / 'uninstall.sh', self.home / '.local/state/sunshift/install-backup/hyprsunset.conf',
                     self.home / 'service-active'):
            self.assertTrue(left.exists(), left)
        self.assertNotEqual(self.sunset.read_text(), 'profile { time = 7:00 }\n')  # still Sunshift's note

    def test_the_uninstaller_of_1_9_puts_the_earlier_files_back(self):
        self.removed_unfinished()
        done = self.uninstall()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.sunset.read_text(), 'profile { time = 7:00 }\n')
        for gone in (self.units / 'sunshift.service', self.config / 'hypr/sunshift.lua', self.home / '.local/bin/sunshift',
                     self.home / 'service-active', self.data):
            self.assertFalse(gone.exists(), gone)
        # As its own first lines say: the settings stay, the state folder goes.
        self.assertFalse((self.home / '.local/state/sunshift').exists())

    def test_sunshift_installed_again_finishes_the_update(self):
        # Last audit of 2.2, promises-2: the way out DETAILS names first, as it keeps what the user changed since.
        self.removed_unfinished()
        self.sunset.write_text('profile { time = 6:00 }\n')
        self.update()
        self.assertEqual(self.check(), 'service')
        self.finished()
        self.assertEqual(self.check(), '')
        self.assertEqual(self.sunset.read_text(), 'profile { time = 6:00 }\n')
        self.assertEqual(self.sunset.with_name('hyprsunset.conf.before-sunshift').read_text(), 'profile { time = 7:00 }\n')

    def test_the_state_folder_deleted_first_loses_the_earlier_file(self):
        # Why DETAILS puts its warning before the `rm -rf`: the backup in the state folder is the only copy.
        self.removed_unfinished()
        shutil.rmtree(self.home / '.local/state/sunshift')
        done = self.uninstall()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertFalse(self.sunset.exists())


class ChangedFilesOf1_9(MigrationCase):
    """Marketplace review of 2.0 (14.12.): "Finish the update" took files of 1.9 by their path alone. A service, a
    drop-in or a panel folder of 1.9 that the user changed since is theirs now: it is neither deleted nor replaced (a
    service that starts the old program ends with it, and its file is kept under another name), and the output names it. What is still as 1.9 wrote it goes."""

    def setUp(self):
        super().setUp()
        self.install_1_9()
        self.update()
        self.unit = self.units / 'sunshift.service'
        self.dropin = self.units / 'hyprsunset.service.d/sunshift.conf'
        self.panel = self.config / 'omarchy/plugins/sunshift.panel'

    def stopped_or_disabled(self):
        return [line for line in self.log('systemctl.log') if 'sunshift.service' in line and ('stop' in line or 'disable' in line)]

    def test_files_as_1_9_wrote_them_go(self):
        self.assertEqual(self.check(), 'service')
        text = self.finished()
        for path in (self.unit, self.dropin, self.panel / 'Panel.qml', self.panel / 'manifest.json'):
            self.assertFalse(path.exists(), path)
        self.assertNotIn('was changed', text)
        self.assertEqual(self.check(), '')

    def moved_aside(self, changed, text, name='sunshift.service.before-sunshift-2'):
        """The changed service was stopped and disabled, and its file is kept under a name systemd does not read."""
        aside = self.unit.with_name(name)
        self.assertFalse(os.path.lexists(self.unit))
        self.assertEqual(aside.read_text(), changed)
        self.assertIn(f'Note: {self.unit} was changed since Sunshift 1.9 wrote it. Its program goes, so the service ends, '
                      f'and your version is kept as {aside}.', text)
        self.assertEqual(self.stopped_or_disabled(), ['--user stop sunshift.service', '--user disable sunshift.service'])
        self.assertFalse((self.home / 'service-active').exists())
        self.assertFalse(self.data.exists())
        self.assertEqual(self.check(), '')

    def test_a_changed_service_that_starts_the_program_of_1_9_is_stopped_and_kept_aside(self):
        # Last audit of 2.2, migration-1: it stayed enabled and running while its program was deleted, so the bar's own Sunshift found the
        # screens taken, and the service failed at every later login.
        for old, new in ((r'\Z', 'Nice=5\n'), ('TimeoutStopSec=6\n', ''), ('Restart=on-failure', 'Restart=always\nEnvironment=MY_OWN=1'),
                         ('ExecStart=.*', 'ExecStart=\nExecStart = /usr/bin/env python3 "%h/.local/share/sunshift/sunshift.py" daemon --resume'),
                         ('ExecStart=.*', 'ExecStart=%h/.local/bin/sunshift daemon'),
                         # Through another command, with a prefix, as a variable, over two lines (second look, update-1).
                         ('ExecStart=.*', 'ExecStart=/usr/bin/nice -n 10 %h/.local/bin/sunshift daemon'),
                         ('ExecStart=.*', 'ExecStart=/bin/sh -c "sleep 5; exec %h/.local/bin/sunshift daemon"'),
                         ('ExecStart=.*', 'ExecStart=-%h/.local/bin/sunshift daemon'),
                         ('ExecStart=.*', 'Environment=MODE=daemon\nExecStart=/usr/bin/python3 %h/.local/share/sunshift/sunshift.py ${MODE}'),
                         # systemd's escape for a letter of the path
                         ('ExecStart=.*', lambda _: 'ExecStart=/usr/bin/python3 "%h/.local/share/sun\\x73hift/sunshift.py" daemon'),
                         ('ExecStart=.*', 'ExecStart=/usr/bin/python3 ${HOME}/.local/share/sunshift/sunshift.py daemon'),
                         ('ExecStart=.*', lambda _: 'ExecStart=/usr/bin/python3 \\\n  %h/.local/share/sunshift/sunshift.py daemon')):
            with self.subTest(old=old, new=new):
                self.setUp()
                changed = re.sub(old, new, self.unit.read_text())
                self.unit.write_text(changed)
                self.assertEqual(self.check(), 'service')
                preview = self.finish('--preview').stdout
                self.assertIn('Would: Stop the background service of Sunshift 1.9', preview)
                self.assertIn(f'Would: Keep your changed version of {self.unit} as {self.unit}.before-sunshift-2\n', preview)
                self.assertIn(f'Would: Remove {self.unit}\n', preview)
                self.assertEqual(self.unit.read_text(), changed)
                self.moved_aside(changed, self.finished())

    def test_a_changed_service_that_is_a_link_is_kept_as_the_link(self):
        target = self.tmp / 'dotfiles.service'
        changed = self.unit.read_text() + 'Nice=5\n'
        target.write_text(changed)
        self.unit.unlink()
        self.unit.symlink_to(target)
        self.moved_aside(changed, self.finished())
        self.assertTrue(self.unit.with_name('sunshift.service.before-sunshift-2').is_symlink())

    def test_a_changed_service_takes_a_free_name_and_a_second_run_finds_its_own(self):
        changed = self.unit.read_text() + 'Nice=5\n'
        self.unit.write_text(changed)
        taken = self.unit.with_name('sunshift.service.before-sunshift-2')
        taken.write_text('mine\n')
        # Cut off (kill -9) right before the service's file goes: its copy is there, and so is the file.
        stub = killing(self.tmp, 'rm', '*/sunshift.service')
        self.assertEqual(self.finish().returncode, 137)
        stub.unlink()
        self.assertEqual(self.unit.read_text(), changed)
        self.assertEqual(self.check(), 'service')
        (self.home / 'systemctl.log').unlink()
        (self.home / 'service-active').write_text('')
        self.moved_aside(changed, self.finished(), 'sunshift.service.before-sunshift-2.1')
        self.assertEqual(taken.read_text(), 'mine\n')
        self.assertEqual(len(list(self.units.glob('sunshift.service*'))), 2)

    def test_a_service_saved_anew_after_it_was_kept_is_not_removed(self):
        self.unit.write_text(self.unit.read_text() + 'Nice=5\n')
        newer = self.unit.read_text() + '# saved by an editor just now\n'
        (self.tmp / 'newer').write_text(newer)
        stub = self.tmp / 'tools/python3'
        # changed.py runs after the service was kept and before it goes.
        stub.write_text(f'#!/bin/bash\n[[ "$*" == *changed.py* ]] && mv "{self.tmp}/newer" "{self.unit}"\nexec /usr/bin/python3 "$@"\n')
        stub.chmod(0o755)
        done = self.finish()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f'{self.unit} was changed by something else just now', done.stderr)
        self.assertEqual(self.unit.read_text(), newer)

    def test_a_run_after_one_that_was_cut_off_still_says_where_the_service_is(self):
        # Second look, update-5: the note was only in the first run, whose words the user may never have seen.
        self.unit.write_text(self.unit.read_text() + 'Nice=5\n')
        stub = killing(self.tmp, 'rm', '*/hypr/sunshift.lua')
        self.assertEqual(self.finish().returncode, 137)
        stub.unlink()
        self.assertFalse(self.unit.exists())
        self.assertIn(f'Note: your version of {self.unit} from an earlier run is kept as {self.unit}.before-sunshift-2.', self.finished())

    def test_a_changed_service_that_cannot_be_kept_or_stopped_changes_nothing(self):
        self.unit.write_text(self.unit.read_text() + 'Nice=5\n')
        before = snapshot(self.home, NOISE + ('service-active', 'stop-fails'))
        (self.home / 'stop-fails').write_text('')
        done = self.finish()
        self.assertEqual(done.returncode, 1)
        self.assertIn('systemd did not stop the service', done.stderr)
        self.assertEqual(snapshot(self.home, NOISE + ('service-active', 'stop-fails')), before)
        (self.home / 'stop-fails').unlink()
        (self.home / 'service-active').write_text('')
        self.units.chmod(0o555)
        self.addCleanup(self.units.chmod, 0o755)
        done = self.finish()
        self.units.chmod(0o755)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f'Error: your changes to {self.unit} could not be kept as {self.unit}.before-sunshift-2, so nothing was changed.', done.stderr)
        self.assertEqual(snapshot(self.home, NOISE + ('service-active', 'stop-fails')), before)
        self.assertEqual(self.log('systemctl.log')[-1], '--user start sunshift.service')
        self.assertFalse(any('disable' in line for line in self.stopped_or_disabled()))

    def test_a_service_that_starts_something_else_is_the_users_and_stays(self):
        # Also one that starts a program of the user's own in the folder 1.9 used.
        # Or one that only reads the old program.
        for command in ('/usr/bin/python3 %h/src/sunshift/share/sunshift.py daemon', '/usr/bin/true', '/usr/bin/sha256sum %h/.local/share/sunshift/sunshift.py', '/usr/bin/python3 %h/.local/share/sunshift/sunshift.py.old'):
            with self.subTest(command=command):
                self.setUp()
                changed = re.sub('ExecStart=.*', f'ExecStart={command}', self.unit.read_text())
                self.unit.write_text(changed)
                self.assertEqual(self.check(), 'leftovers')
                text = self.finished()
                self.assertEqual(self.unit.read_text(), changed)
                self.assertIn(f'Note: {self.unit} does not start the program of Sunshift 1.9, so it is neither stopped nor removed.', text)
                self.assertEqual(self.stopped_or_disabled(), [], "no stop and no disable of a service that is the user's")
                # It runs: a Sunshift of the user's own would keep the bar's from starting (second look, update-6).
                self.assertIn(f'Note: {self.unit} is running. If it runs a Sunshift of your own, the one in the bar cannot start beside it', text)
                self.assertNotIn('from the bar alone', text)
                self.assertFalse(self.dropin.exists(), 'what is still as 1.9 wrote it goes')
                self.assertFalse((self.panel / 'Panel.qml').exists())
        self.setUp()
        shutil.rmtree(self.data)
        self.data.mkdir()
        (self.data / 'sunshift.py').write_text('print("my own")\n')
        changed = self.unit.read_text() + 'Nice=5\n'
        self.unit.write_text(changed)
        self.finished()
        self.assertEqual(self.unit.read_text(), changed)
        self.assertEqual(self.stopped_or_disabled(), [])

    def test_a_dropin_changed_since_stays_and_is_named(self):
        changed = self.dropin.read_text() + 'Environment=MY_OWN=1\n'
        self.dropin.write_text(changed)
        text = self.finished()
        self.assertEqual(self.dropin.read_text(), changed)
        self.assertIn(f'Note: {self.dropin} is not the file Sunshift 1.9 wrote, or was changed since, so it stays.', text)
        self.assertFalse(self.unit.exists(), 'the unchanged service goes')
        self.assertEqual(self.check(), '')

    def test_a_panel_file_changed_since_keeps_the_whole_panel_folder(self):
        for name in ('Panel.qml', 'manifest.json'):
            with self.subTest(name=name):
                self.setUp()
                before = {p.name: p.read_bytes() for p in self.panel.iterdir()}
                path = self.panel / name
                path.write_bytes(path.read_bytes() + (b'\n// mine\n' if name == 'Panel.qml' else b'\n'))
                before[name] = path.read_bytes()
                text = self.finished()
                self.assertEqual({p.name: p.read_bytes() for p in self.panel.iterdir()}, before)
                self.assertIn(f'Note: {self.panel} holds a panel that was changed since Sunshift 1.9 put it there, so it stays.', text)
                self.assertFalse(self.unit.exists(), 'the unchanged service goes')
                self.assertEqual(self.check(), '', 'a panel that stays is no reason to offer the update again')

    def test_a_panel_folder_with_files_added_loses_only_the_files_of_1_9(self):
        (self.panel / 'Mine.qml').write_text('Item {}\n')
        text = self.finished()
        self.assertEqual(sorted(p.name for p in self.panel.iterdir()), ['Mine.qml'])
        self.assertIn('holds files Sunshift 1.9 did not put there', text)

    def test_a_staged_panel_changed_since_stays(self):
        staged = self.config / 'omarchy/.sunshift.panel.new'
        shutil.copytree(self.panel, staged)
        (staged / 'Panel.qml').write_text('Item {}\n')
        text = self.finished()
        self.assertEqual((staged / 'Panel.qml').read_text(), 'Item {}\n')
        self.assertTrue((staged / 'manifest.json').exists())
        self.assertIn(f'Note: {staged} holds a panel that was changed since Sunshift 1.9 staged it, so it stays.', text)
        self.assertEqual(self.check(), '')

    def test_every_panel_of_a_release_of_1_9_is_known(self):
        # The list in migration/ holds the panel and manifest of each release that wrote a panel folder; the one the
        # installer test uses is among them.
        known = (ROOT / 'migration/panels-of-1-9.sha256').read_text()
        for name, count in (('Panel.qml', 19), ('manifest.json', 21)):  # 1.3.0 to 1.9.4; some releases share a panel
            self.assertEqual(len(re.findall(rf'^[0-9a-f]{{64}}  {re.escape(name)}$', known, re.M)), count)
        # Last audit of 2.2, migration-7: the panels of 1.3 to 1.7.3 were missing, so an untouched one was called changed.
        tags = subprocess.run(['git', 'tag', '-l', 'v1.[3-7].*'], cwd=ROOT, capture_output=True, text=True).stdout.split()
        for tag in tags:
            for name in ('Panel.qml', 'manifest.json'):
                file = subprocess.run(['git', 'show', f'{tag}:panel/sunshift.panel/{name}'], cwd=ROOT, capture_output=True, check=True).stdout
                self.assertIn(f'{hashlib.sha256(file).hexdigest()}  {name}\n', known, tag)
        panel = hashlib.sha256((LEGACY / 'Panel.qml').read_bytes()).hexdigest()
        self.assertIn(f'{panel}  Panel.qml', known)


class ChangedProgramFiles(MigrationCase):
    """Last audit of 2.2, migration-3 and promises-1: a file of the old program the user had changed was deleted with it,
    without a word. It is kept now, in a folder of its own beside the program folder, and the output says so."""

    def setUp(self):
        super().setUp()
        self.install_1_9()
        self.kept = self.data.with_name('sunshift-changed-files')
        self.changed = {}
        for name in ('sunshift.py', 'omarchy-bin/omarchy-toggle-nightlight', 'vendor/astral/sun.py'):
            path = self.data / name
            path.write_text(path.read_text() + '# mine\n')
            self.changed[name] = path.read_text()
        self.update()

    def held(self, folder=None):
        folder = folder or self.kept
        return {str(p.relative_to(folder)): p.read_text() for p in folder.rglob('*') if not p.is_dir()}

    NOTE = 'Note: files of the program of Sunshift 1.9 that you changed are in {}. Nothing uses them any more.'

    def test_changed_files_are_kept_and_named(self):
        index = self.data / 'places/index-0123456789ab.sqlite'
        index.write_text('made by the program')
        (self.data / '__pycache__').mkdir(exist_ok=True)
        (self.data / '__pycache__/solar.cpython-314.pyc').write_text('compiled')
        before = snapshot(self.tmp, skip=('a home/systemctl.log', 'a home/omarchy.log'))
        preview = self.finish('--preview')
        self.assertEqual((preview.returncode, preview.stderr), (0, ''))
        self.assertEqual({line for line in preview.stdout.splitlines() if 'Keep' in line},
                         {f'Would: Keep your changed version of {self.data}/{name} as {self.kept}/{name}' for name in self.changed})
        self.assertEqual(snapshot(self.tmp, skip=('a home/systemctl.log', 'a home/omarchy.log')), before)
        text = self.finished()
        self.assertEqual(self.held(), self.changed)
        self.assertTrue(os.access(self.kept / 'omarchy-bin/omarchy-toggle-nightlight', os.X_OK))
        self.assertIn(self.NOTE.format(self.kept), text)
        self.assertFalse(self.data.exists())
        self.assertEqual(self.check(), '')

    def test_a_link_in_place_of_a_file_is_kept_as_a_link_that_still_leads_there(self):
        for number, target in enumerate((self.tmp / 'mine.py', Path('../../../mine.py'))):
            with self.subTest(target=target):
                if number:
                    self.setUp()
                own = self.tmp / 'mine.py' if target.is_absolute() else self.home / 'mine.py'
                own.write_text('mine\n')
                (self.data / 'solar.py').unlink()
                (self.data / 'solar.py').symlink_to(target)
                self.finished()
                self.assertTrue((self.kept / 'solar.py').is_symlink())
                self.assertEqual((self.kept / 'solar.py').resolve(), own)
                self.assertEqual(self.held(), self.changed | {'solar.py': 'mine\n'})

    def test_a_link_through_another_link_and_back_leads_to_the_same_file(self):
        # `..` after a link is the folder above what that link leads to, not the one the name stands in.
        (self.tmp / 'deep/in').mkdir(parents=True)
        (self.tmp / 'alias').symlink_to(self.tmp / 'deep/in')
        (self.tmp / 'deep/mine.py').write_text('mine\n')
        (self.data / 'solar.py').unlink()
        (self.data / 'solar.py').symlink_to(f'{self.tmp}/alias/../mine.py')
        self.finished()
        self.assertEqual((self.kept / 'solar.py').read_text(), 'mine\n')

    def test_names_that_are_taken_stay_and_the_staged_program_is_looked_at_too(self):
        (self.kept / 'vendor').mkdir(parents=True)
        (self.kept / 'sunshift.py').write_text('of my own\n')
        staged = self.data.with_name('sunshift.new')
        shutil.copytree(self.data, staged)
        (staged / 'sunshift.py').write_text('# hyprsunset, staged\n')
        preview = self.finish('--preview').stdout
        for name, place in ((self.data, 'sunshift.py.1'), (staged, 'sunshift.py.2')):
            self.assertIn(f'Would: Keep your changed version of {name}/sunshift.py as {self.kept}/{place}\n', preview)
        self.finished()
        self.assertEqual(self.held(), self.changed | {'sunshift.py': 'of my own\n', 'sunshift.py.1': self.changed['sunshift.py'],
                                                      'sunshift.py.2': '# hyprsunset, staged\n'})
        self.assertFalse(staged.exists())

    def test_a_file_in_place_of_the_folder_leads_to_another_name(self):
        self.kept.write_text('mine\n')
        self.assertIn(self.NOTE.format(f'{self.kept}.1'), self.finished())
        self.assertEqual(self.kept.read_text(), 'mine\n')
        self.assertEqual(self.held(self.kept.with_name('sunshift-changed-files.1')), self.changed)

    def test_a_file_that_cannot_be_kept_stops_the_run_before_anything_is_removed(self):
        (self.kept / 'vendor').mkdir(parents=True)  # the first two files find their place, the third does not
        (self.kept / 'vendor/astral').write_text('in the way\n')
        before = snapshot(self.home, NOISE + ('service-active',))
        done = self.finish()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f'Error: your changes to {self.data} could not be kept as {self.kept}, so nothing was changed.', done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        self.assertEqual(snapshot(self.home, NOISE + ('service-active',)), before)
        self.assertEqual(self.log('systemctl.log')[-1], '--user start sunshift.service')
        shutil.rmtree(self.kept)
        self.finished()
        self.assertEqual(self.held(), self.changed)
        self.assertEqual(self.check(), '')

    def test_a_run_cut_off_while_the_program_goes_is_finished_with_every_file_kept_once(self):
        # The first run ends before the program's files go, and the second as they do.
        stub = self.tmp / 'tools/python3'
        for number in range(2):
            stub.write_text(f'#!/bin/bash\nif [[ $* == */cleanup.py* && $* == *"{self.data} "* ]]; then\n'
                            f'  (( {number} )) && rm "{self.data}/VERSION" "{self.data}/omarchy-bin/omarchy-toggle-nightlight"\n'
                            '  kill -9 $PPID; exit 1\nfi\nexec /usr/bin/python3 "$@"\n')
            stub.chmod(0o755)
            self.assertEqual(self.finish().returncode, 137)
            self.assertTrue((self.data / 'sunshift.py').exists())
            self.assertEqual(self.check(), 'leftovers')
        stub.unlink()
        self.assertIn(self.NOTE.format(self.kept), self.finished())
        self.assertEqual(self.held(), self.changed)
        self.assertFalse(self.data.exists())
        self.assertEqual(self.check(), '')

    def test_the_list_names_every_file_that_is_removed_and_knows_the_ones_of_1_9_3(self):
        listed = re.findall(r'^([0-9a-f]{64})  (\S+)$', (ROOT / 'migration/program-of-1-9.sha256').read_text(), re.M)
        names = subprocess.run(['bash', '-c', '. migration/common.sh; printf "%s\\n" "${PROGRAM_FILES[@]}"'], cwd=ROOT, env=self.environment,
                               capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual({name for _, name in listed}, {n for n in names if '*' not in n and n != '.sunshift-1.9-removing'})
        self.assertEqual(len([1 for _, name in listed if name == 'VERSION']), 21)  # one for each release
        # What of 1.9.3 is in this repository, as its installer put it in place.
        legacy = {'omarchy-bin/omarchy-toggle-nightlight': LEGACY / 'bin/omarchy-toggle-nightlight', 'installer/common.sh': LEGACY / 'installer/common.sh',
                  'installer/menu.py': LEGACY / 'installer/menu.py', 'places/places.tsv.gz': ROOT / 'share/places/places.tsv.gz',
                  'vendor/astral/sun.py': ROOT / 'share/vendor/astral/sun.py'}
        for name, path in legacy.items():
            self.assertIn((hashlib.sha256(path.read_bytes()).hexdigest(), name), listed)
        self.assertIn((hashlib.sha256(b'1.9.3\n').hexdigest(), 'VERSION'), listed)

    def test_the_list_is_what_its_own_command_makes(self):
        text = (ROOT / 'migration/program-of-1-9.sha256').read_text()
        tags = subprocess.run(['git', 'tag', '-l', 'v1.*'], cwd=ROOT, capture_output=True, text=True).stdout.split()
        if len(tags) != 21:
            self.skipTest('the tags of 1.3.0 to 1.9.4 are not in this copy of the repository')
        command = '\n'.join(line[4:] for line in text.splitlines() if line.startswith('#   '))
        made = subprocess.run(['bash', '-c', command], cwd=ROOT, capture_output=True, text=True, check=True, timeout=60).stdout
        self.assertEqual(made, ''.join(line + '\n' for line in text.splitlines() if not line.startswith('#')))


class Preview(MigrationCase):
    """FEAT-001: `finish-update.sh --preview` runs the same rules as the real run but writes nothing, and names what the
    real run then removes, puts back and changes."""

    LOGS = ('omarchy.log', 'systemctl.log', 'mv.log', 'systemd-run.log')

    def everything(self):
        """Every path under the home folder, folders and links too."""
        return {str(p.relative_to(self.home)) for p in self.home.rglob('*')}

    def previewed(self, done):
        """The paths a preview says it would remove."""
        return {line[len('Would: Remove '):] for line in done.stdout.splitlines() if line.startswith('Would: Remove ')}

    def preview(self, **env):
        done = self.finish('--preview', **env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done

    def test_a_preview_changes_no_file_and_calls_nothing_that_changes(self):
        for plugin in (False, True):
            with self.subTest(plugin=plugin):
                self.setUp()
                self.install_1_9(plugin)
                self.update()
                before = snapshot(self.tmp, skip=[f'a home/{name}' for name in self.LOGS])
                calls = {name: self.log(name) for name in self.LOGS}  # the installer's own calls are in them
                done = self.preview()
                self.assertEqual(snapshot(self.tmp, skip=[f'a home/{name}' for name in self.LOGS]), before)
                self.assertTrue((self.home / 'service-active').exists(), 'the service of 1.9 runs on')
                self.assertEqual(self.log('omarchy.log'), calls['omarchy.log'])
                self.assertEqual(self.log('mv.log'), calls['mv.log'])
                self.assertEqual(self.log('systemd-run.log'), calls['systemd-run.log'])
                asked = self.log('systemctl.log')[len(calls['systemctl.log']):]
                self.assertTrue(asked, 'the service is asked about')
                self.assertEqual([c for c in asked if re.search(r'\b(stop|disable|restart|daemon-reload|start|enable)\b', c)], [])
                self.assertIn('Would: Stop the background service of Sunshift 1.9', done.stdout)
                self.assertIn('Would: Enable Sunshift in the bar once more', done.stdout)

    def test_a_preview_names_what_the_real_run_removes(self):
        # The same install, once previewed and once finished: what vanished is what the preview named, no more, no less.
        for plugin in (False, True):
            for menu_before in (None, '// mine {\n{\n  "mine": {"label":"Mine"},\n}\n'):
                with self.subTest(plugin=plugin, menu=menu_before is not None):
                    self.setUp()
                    if menu_before is not None:
                        self.menu.write_text(menu_before)
                    self.install_1_9(plugin)
                    self.update()
                    present = self.everything()
                    named = self.previewed(self.preview())
                    self.assertEqual(self.everything(), present)
                    self.finished()
                    # The fake systemctl's marker that the service runs goes when it is stopped; no file of Sunshift's.
                    gone = {str(self.home / p) for p in present - self.everything() - {'service-active'}}
                    self.assertTrue(gone, 'the real run removes something')
                    self.assertEqual(named, gone)

    def test_a_preview_names_the_files_it_puts_back_and_takes_out(self):
        self.menu.write_text('// mine {\n{\n  "mine": {"label":"Mine"},\n}\n')
        self.install_1_9()
        self.update()
        out = self.preview().stdout
        self.assertIn(f'Would: Take Sunshift\'s rows out of {self.menu}', out)
        self.assertIn(f'Would: Take the line that loads Sunshift\'s shortcut file out of {self.lua}', out)
        self.assertIn(f'Would: Put back {self.sunset} as it was before Sunshift 1.9', out)
        self.assertIn('Would: Tell systemd that the service files are gone', out)
        self.assertIn('Would: Reload Hyprland\'s settings', out)
        self.assertNotIn(f'Would: Remove {self.menu}\n', out)  # the user's own rows stay in it
        self.assertNotIn(f'Would: Remove {self.lua}\n', out)

    def test_a_menu_file_that_1_9_made_is_named_as_removed(self):
        self.install_1_9()
        self.update()
        self.assertIn(f'Would: Remove {self.menu}\n', self.preview().stdout)

    def test_what_stays_is_said_with_the_notes_of_the_real_run(self):
        self.install_1_9()
        command = self.home / '.local/bin/sunshift'
        command.write_text('#!/bin/sh\necho my own tool\n')
        self.sunset.write_text('profile { time = 6:00 }\n')
        self.update()
        done = self.preview()
        self.assertNotIn(f'Would: Remove {command}', done.stdout)
        self.assertIn(f'Note: {command} is not the command Sunshift 1.9 made, so it stays.', done.stdout)
        self.assertNotIn(f'Would: Put back {self.sunset}', done.stdout)
        self.assertIn(f'Note: {self.sunset} was changed after Sunshift was installed, so it stays as it is.', done.stdout)
        self.assertEqual(command.read_text(), '#!/bin/sh\necho my own tool\n')

    def test_a_folder_with_files_of_the_users_own_is_not_named_as_removed(self):
        self.install_1_9()
        (self.data / 'notes.txt').write_text('mine\n')
        self.update()
        named = self.previewed(self.preview())
        self.assertNotIn(str(self.data), named)
        self.assertNotIn(str(self.data / 'notes.txt'), named)
        self.assertIn(str(self.data / 'sunshift.py'), named)
        self.finished()
        self.assertEqual([p.name for p in self.data.iterdir()], ['notes.txt'])

    def test_a_preview_stops_where_the_real_run_would_and_changes_nothing(self):
        self.install_1_9()
        self.update()
        text = self.menu.read_text()
        self.menu.write_text(re.sub(r'// sunshift:end[^\n]*\n', '', text))
        before = snapshot(self.tmp, skip=[f'a home/{name}' for name in self.LOGS])
        done = self.finish('--preview')
        self.assertEqual(done.returncode, 1)
        self.assertIn('have no end mark', done.stderr)
        self.assertEqual(snapshot(self.tmp, skip=[f'a home/{name}' for name in self.LOGS]), before)
        self.assertEqual(self.finish().returncode, 1)  # the real run stops at the same place, for the same reason

    def test_a_service_that_cannot_be_asked_stops_the_preview_like_the_real_run(self):
        self.install_1_9()
        self.update()
        (self.home / 'no-bus').write_text('')
        done = self.finish('--preview')
        self.assertEqual(done.returncode, 1)
        self.assertIn('could not confirm that the service of Sunshift 1.9 stopped', done.stderr)

    def test_a_preview_needs_no_install_backup_and_no_1_9(self):
        self.update()
        done = self.preview()
        self.assertEqual(self.previewed(done), set())
        self.assertIn('Would: Enable Sunshift in the bar once more', done.stdout)

    def test_a_preview_takes_no_other_option(self):
        self.update()
        for args in (('--preview', '--purge'), ('--preview', '--preview'), ('--previw',)):
            with self.subTest(args=args):
                done = self.finish(*args)
                self.assertEqual(done.returncode, 2)
                self.assertIn('Usage: finish-update.sh [--preview]', done.stderr)
        self.assertEqual(self.log('omarchy.log'), [])

    def gone_by_the_run(self):
        """Finish for real and say what vanished from the home folder (without the fake systemctl's marker file)."""
        present = self.everything()
        self.finished()
        return {str(self.home / p) for p in present - self.everything() - {'service-active'}}

    def test_the_copies_a_preview_names_are_the_copies_the_run_makes(self):
        install = self.tmp / 'checkout/install.sh'
        self.install_1_9()
        for hour in (8, 9):
            self.sunset.write_text(f'profile {{ time = {hour}:00 }}\n')
            done = subprocess.run([str(install)], env=self.environment, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.update()
        done = self.preview()
        copies = re.findall(r'^Would: Copy (.*) to (.*), so that no saved version is lost$', done.stdout, re.M)
        self.assertEqual(len(copies), 2, done.stdout)
        self.assertEqual(len({target for _, target in copies}), 2, 'two copies do not share a name')
        self.assertEqual(list(self.sunset.parent.glob('hyprsunset.conf.before-sunshift*')), [])  # none was made
        self.assertIn(f'Would: Put back {self.sunset} as it was before Sunshift 1.9', done.stdout)
        named = self.previewed(done)
        self.assertEqual(self.gone_by_the_run(), named)
        self.assertEqual(len(list(self.sunset.parent.glob('hyprsunset.conf.before-sunshift*'))), 2)
        self.assertEqual(self.sunset.read_text(), 'profile { time = 9:00 }\n')

    def test_a_preview_after_a_run_that_failed_names_what_is_left_for_the_next_one(self):
        self.install_1_9()
        self.update()
        stub = self.tmp / 'tools/python3'
        stub.write_text('#!/bin/bash\nif [[ "$2" == unrequire ]]; then echo "disk full" >&2; exit 1; fi\nexec /usr/bin/python3 "$@"\n')
        stub.chmod(0o755)
        done = self.finish(SUNSHIFT_BAR_PATIENCE='0')
        self.assertEqual(done.returncode, 1, done.stdout)
        stub.unlink()
        named = self.previewed(self.preview())
        self.assertTrue(named)
        self.assertEqual(self.gone_by_the_run(), named)
        self.assertEqual(self.check(), '')

    def test_the_panel_of_1_9_in_the_bar_is_named(self):
        self.install_1_9()
        self.update()
        self.assertIn('sunshift.panel', self.bar())
        out = self.preview().stdout
        self.assertIn('Would: Take the panel of Sunshift 1.9 out of the bar', out)
        self.finished()
        self.assertNotIn('sunshift.panel', self.bar())

    def test_the_shortcut_file_of_the_users_own_and_its_line_are_not_named(self):
        self.install_1_9()
        (self.config / 'hypr/sunshift.lua').write_text('-- my own keys\n')
        self.update()
        done = self.preview()
        self.assertNotIn('Take the line that loads', done.stdout)
        self.assertNotIn(f'Would: Remove {self.config / "hypr/sunshift.lua"}', done.stdout)
        self.assertIn('Note: ' + str(self.config / 'hypr/sunshift.lua') + ' is not the shortcut file Sunshift 1.9 wrote', done.stdout)
