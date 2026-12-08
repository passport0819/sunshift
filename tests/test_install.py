"""install.sh and uninstall.sh in a made-up home directory, with fake desktop tools."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from common import ROOT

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


def systemd_words(line):
    """Split an ExecStart= line the way systemd does (quotes, backslashes, %% and $$)."""
    words, word, quoted, i = [], None, False, 0
    while i < len(line):
        c = line[i]
        if c in '%$' and line[i + 1:i + 2] == c:
            word, i = (word or '') + c, i + 2
            continue
        if c in '%$':
            raise AssertionError(f'unescaped {c} in {line!r}')
        if c == '\\':
            word, i = (word or '') + line[i + 1], i + 2
            continue
        if c == '"':
            quoted, word = not quoted, word or ''
        elif c == ' ' and not quoted:
            if word is not None:
                words.append(word)
            word = None
        else:
            word = (word or '') + c
        i += 1
    if word is not None:
        words.append(word)
    return words


class InstallCase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix='sunshift-install-')
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name)
        self.home = self.tmp / 'a home'
        self.config = self.home / '.config'
        tools = self.tmp / 'tools'
        tools.mkdir()
        for name, body in TOOLS.items():
            (tools / name).write_text(f'#!/bin/bash\n{body}\n')
            (tools / name).chmod(0o755)
        # A copy of the sources, so a test can never write into the repository.
        self.src = self.tmp / 'src'
        shutil.copytree(ROOT, self.src, ignore=shutil.ignore_patterns('.git', '.claude', '.mcp.json', '.ruff_cache', '__pycache__', 'tests', 'docs'))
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
        (self.config / 'hypr/hyprland.lua').write_text('require("default.hypr.omarchy")\n')
        (self.config / 'hypr/hyprsunset.conf').write_text('profile { time = 7:00 }\n')
        self.data = self.home / '.local/share/sunshift'
        self.environment = dict(PATH=f'{tools}:/usr/bin:/bin', HOME=str(self.home), WAYLAND_DISPLAY='test',
                                OMARCHY_PATH=str(self.omarchy), LC_ALL='C.UTF-8',
                                XDG_RUNTIME_DIR=str(self.tmp / 'run'))  # never the desktop's own status

    def run_script(self, name, *args, **env):
        done = subprocess.run([str(self.src / name), *args], env=self.environment | env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def run_failing(self, name, *args):
        """Run a script that is expected to stop; returns the finished process."""
        return subprocess.run([str(self.src / name), *args], env=self.environment, capture_output=True, text=True, timeout=60)

    def install(self, **env):
        return self.run_script('install.sh', **env)

    def uninstall(self, *args, **env):
        return self.run_script('uninstall.sh', *args, **env)

    def menu_items(self):
        return json.loads(strip_comments(self.menu.read_text()))

    def indicators(self):
        return next(e for e in json.loads(self.shell.read_text())['bar']['center'] if e['id'] == 'omarchy.indicators').get('items')

    def files(self):
        skip = ('systemctl.log', 'omarchy.log', 'mv.log', 'systemctl-fails', 'systemd-run.log', 'stop-fails', 'no-bus', 'setup-running', 'service-active')
        return {str(p.relative_to(self.home)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.home.rglob('*') if p.is_file() and p.name not in skip}


class Program(InstallCase):
    def test_service_starts_what_was_installed(self):
        self.install()
        self.check_service(self.data)

    def test_service_with_another_data_folder(self):
        data = self.tmp / 'my 100% data'
        self.install(XDG_DATA_HOME=str(data))
        self.check_service(data / 'sunshift')
        self.assertFalse(self.data.exists())
        # The command works without the variable too, as under systemd.
        done = subprocess.run([str(self.home / '.local/bin/sunshift'), '--version'], env=self.environment, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_service_with_quotes_and_backslashes_in_the_folder(self):
        data = self.tmp / 'odd \\ "name" $HOME'
        self.install(XDG_DATA_HOME=str(data))
        self.check_service(data / 'sunshift')

    def test_the_command_starts_from_compiled_files(self):
        # Every press of a key and every look of the panel starts Python anew: compiled once at install, the program
        # is not compiled again each time (Neon review I-002). The main file is imported for that, not run as a script.
        self.install()
        cache = {p.name.split('.')[0] for p in (self.data / '__pycache__').glob('*.pyc')}
        self.assertLessEqual({'sunshift', 'solar', 'places'}, cache)
        command = (self.home / '.local/bin/sunshift').read_text()
        self.assertIn('import sunshift', command)

    def test_the_command_with_quotes_in_the_folder(self):
        data = self.tmp / "it's \\ \"odd\" $HOME"
        self.install(XDG_DATA_HOME=str(data))
        done = subprocess.run([str(self.home / '.local/bin/sunshift'), '--version'], env=self.environment,
                              capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertTrue(done.stdout.startswith('Sunshift '))

    def test_the_command_takes_no_module_from_the_current_folder(self):
        # Run as a script, Python looks first in the script's folder; started from -c, in the current one.
        self.install()
        here = self.tmp / 'here'
        here.mkdir()
        (here / 'solar.py').write_text('raise SystemExit("the wrong solar")\n')
        done = subprocess.run([str(self.home / '.local/bin/sunshift'), '--version'], env=self.environment, cwd=here,
                              capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        wrong = subprocess.run([str(self.home / '.local/bin/sunshift'), 'nonsense'], env=self.environment,
                               capture_output=True, text=True)
        self.assertIn('usage: sunshift ', wrong.stderr)

    def check_service(self, data):
        self.assertTrue((data / 'sunshift.py').is_file())
        unit = (self.config / 'systemd/user/sunshift.service').read_text()
        line = re.search(r'^ExecStart=(.*)$', unit, re.M)[1]
        self.assertEqual(systemd_words(line), ['/usr/bin/python3', f'{data}/sunshift.py', 'daemon'])

    def test_version_is_installed(self):
        self.install()
        done = subprocess.run([str(self.home / '.local/bin/sunshift'), '--version'], env=self.environment, capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.strip(), 'Sunshift ' + (ROOT / 'share/VERSION').read_text().strip())


class Menu(InstallCase):
    HEADS = dict(
        missing=None,
        empty='',
        plain='{\n  "mine": {"label":"Mine"},\n}\n',
        line='// Custom entries (format: {"key": {...}})\n{\n  "mine": {"label":"Mine"},\n}\n',
        block='/* like { this } // or "that */\n{\n  "mine": {"label":"Mine"},\n}\n',
        both='\n  // a {\n  /* b { */ // c {\n{ "mine": {"label":"// no { comment"} }\n',
        one_line='{ "mine": {"label":"Mine"} }\n',
        braces='{}',
        only_comment='// nothing here yet {}\n',
        comment_without_line_end='// local settings',
    )

    # Menu files for which the added braces have to go again when Sunshift leaves: only uninstall.sh knows how
    # (it compares with the saved copy), so these run through the real scripts.
    WITH_SCRIPTS = ('missing', 'empty', 'plain', 'only_comment', 'comment_without_line_end')

    def menu_py(self, *args):
        done = subprocess.run([sys.executable, str(self.src / 'installer/menu.py'), *args], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def add_rows(self):
        self.menu_py('add', str(self.menu), str(self.home / '.local/bin/sunshift'), str(self.data / 'omarchy-bin/omarchy-toggle-nightlight'),
                     str(self.omarchy / 'default/omarchy/omarchy-menu.jsonc'))

    def check_entries(self, text, items):
        if text and '"mine"' in text:
            self.assertIn('mine', items)
        for row in ('trigger.toggle.nightlight-on', 'trigger.toggle.nightlight-off'):
            self.assertTrue(items[row]['action'].endswith('/.local/bin/sunshift\' toggle'), items[row])
            self.assertIn('--status', items[row]['when'])
        self.assertNotIn('trigger.toggle.nightlight', items)

    def check_entries_are_added_and_removed_again(self, name):
        text = self.HEADS[name]
        if text is None:
            self.menu.unlink(missing_ok=True)
        else:
            self.menu.write_text(text)
        before = self.menu.read_bytes() if text is not None else None
        through_scripts = name in self.WITH_SCRIPTS
        if through_scripts:
            self.install()
        else:
            self.add_rows()
        items = self.menu_items()
        self.check_entries(text, items)
        if name not in ('block', 'both'):  # Omarchy itself does not know /* comments */
            self.assertEqual(omarchy_reads(self.menu.read_text()), items)
        if through_scripts:
            self.install()
        else:
            self.add_rows()
        self.assertEqual(self.menu_items(), items)
        self.assertEqual(self.menu.read_text().count('sunshift:begin'), 1)
        if through_scripts:
            self.uninstall()
        else:
            self.menu_py('remove', str(self.menu))
        if before is None:
            self.assertFalse(self.menu.exists())
        else:
            self.assertEqual(self.menu.read_bytes(), before)

    # One test per kind of menu file, each in a home of its own, so they can run side by side (P9).
    for _name in HEADS:
        locals()[f'test_entries_are_added_and_removed_again_{_name}'] = \
            lambda self, name=_name: self.check_entries_are_added_and_removed_again(name)
    del _name

    def test_linked_menu_file_stays_linked(self):
        elsewhere = self.tmp / 'dotfiles/omarchy-menu.jsonc'
        elsewhere.parent.mkdir()
        elsewhere.write_text('{\n  "mine": {"label":"Mine"},\n}\n')
        self.menu.symlink_to(elsewhere)
        # os.replace cannot move across file systems: the new file must be made beside the real one.
        guard = self.tmp / 'guard.py'
        guard.write_text('import os, runpy, sys\nreal = os.replace\n'
                         'def replace(a, b):\n'
                         '    assert os.path.dirname(os.path.realpath(a)) == os.path.dirname(os.path.realpath(b)), (a, b)\n'
                         '    real(a, b)\n'
                         'os.replace = replace\nsys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name="__main__")\n')
        done = subprocess.run([sys.executable, str(guard), str(self.src / 'installer/menu.py'), 'add', str(self.menu), 'sunshift', 'status', ''],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.menu.is_symlink())
        self.assertIn('trigger.toggle.nightlight-on', self.menu_items())
        self.assertEqual(list(self.tmp.glob('**/*.sunshift-new')), [])

    def test_a_menu_link_to_nowhere_is_left_alone(self):
        # Neon on 1.9.2 (F-004): a dotfiles link whose target does not exist yet. install.sh made the target, and
        # uninstall.sh removed the user's link and left "{}" in the dotfiles.
        target = self.tmp / 'dotfiles/omarchy-menu.jsonc'
        target.parent.mkdir()
        self.menu.symlink_to(target)
        out = self.install()
        self.assertIn('leaves the menu alone', out)
        self.assertTrue(self.menu.is_symlink())
        self.assertFalse(target.exists())
        self.uninstall()
        self.assertTrue(self.menu.is_symlink())
        self.assertEqual(os.readlink(self.menu), str(target))
        self.assertEqual(list(target.parent.iterdir()), [])

    def test_a_menu_file_linked_after_the_install_keeps_its_link(self):
        self.menu.unlink(missing_ok=True)
        self.install()
        target = self.tmp / 'dotfiles/omarchy-menu.jsonc'
        target.parent.mkdir()
        shutil.move(self.menu, target)
        self.menu.symlink_to(target)
        self.uninstall()
        self.assertTrue(self.menu.is_symlink())
        self.assertNotIn('sunshift', target.read_text())

    def load_menu_module(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('menu_under_test', self.src / 'installer/menu.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_the_temporary_menu_file_has_a_random_name_and_is_removed_on_failure(self):
        # F-016 of the 1.8.1 audit: a fixed name could be taken over beforehand, or be left behind.
        menu = self.load_menu_module()
        target = self.tmp / 'menu.jsonc'
        target.write_text('old')
        target.chmod(0o640)
        trap = self.tmp / 'menu.jsonc.sunshift-new'
        trap.write_text('planted')
        menu.write(str(target), 'new')
        self.assertEqual(target.read_text(), 'new')
        self.assertEqual(target.stat().st_mode & 0o7777, 0o640)
        self.assertEqual(trap.read_text(), 'planted')
        self.assertEqual(sorted(p.name for p in self.tmp.glob('menu.jsonc*')), ['menu.jsonc', 'menu.jsonc.sunshift-new'])
        real, seen = menu.os.replace, []

        def failing(a, b):
            seen.append(a)
            raise OSError('disk full')
        menu.os.replace = failing
        try:
            with self.assertRaises(OSError):
                menu.write(str(target), 'lost')
        finally:
            menu.os.replace = real
        self.assertNotEqual(seen[0], str(trap))
        self.assertEqual(target.read_text(), 'new')
        self.assertEqual(sorted(p.name for p in self.tmp.glob('menu.jsonc*')), ['menu.jsonc', 'menu.jsonc.sunshift-new'])

    def test_a_new_menu_file_follows_the_umask(self):
        menu = self.load_menu_module()
        target = self.tmp / 'fresh.jsonc'
        old = os.umask(0o022)
        try:
            menu.write(str(target), 'x')
        finally:
            os.umask(old)
        self.assertEqual(target.stat().st_mode & 0o7777, 0o644)

    def test_row_conditions_follow_the_status(self):
        self.install()
        items = self.menu_items()
        fake = self.home / '.local/bin/sunshift'
        for status, on, off in (('{"paused": false, "temperature": 4000, "error": null}', False, True),
                                ('{"paused": true, "temperature": 6500, "error": null}', True, False),
                                ('{"stopped": true, "error": null}', True, False)):
            fake.write_text(f"#!/bin/bash\necho '{status}'\n")
            for row, shown in (('on', on), ('off', off)):
                with self.subTest(status=status, row=row):
                    done = subprocess.run(['bash', '-c', items[f'trigger.toggle.nightlight-{row}']['when']], env=self.environment)
                    self.assertEqual(done.returncode == 0, shown)

    def test_older_omarchy_with_one_entry(self):
        (self.omarchy / 'default/omarchy/omarchy-menu.jsonc').write_text(OLD_MENU)
        self.install()
        self.assertEqual([k for k in self.menu_items() if 'nightlight' in k], ['trigger.toggle.nightlight'])

    def test_update_replaces_the_entry_of_version_1_2(self):
        self.menu.write_text('{\n  // sunshift:begin (removed by Sunshift uninstall.sh)\n'
                             '  "trigger.toggle.nightlight": {"icon":"x","label":"Sunshift pause / resume","action":"sunshift toggle"},\n'
                             '  // sunshift:end\n  "mine": {"label":"Mine"},\n}\n')
        self.install()
        self.assertEqual(set(self.menu_items()), {'trigger.toggle.nightlight-on', 'trigger.toggle.nightlight-off', 'mine'})

    def test_own_night_light_entry_is_left_alone(self):
        text = '{\n  "trigger.toggle.nightlight-on": {"label":"Mine"},\n}\n'
        self.menu.write_text(text)
        self.assertIn('leaves the menu alone', self.install())
        self.assertEqual(self.menu.read_text(), text)

    def test_entry_in_a_comment_does_not_count(self):
        self.menu.write_text('{\n  // "trigger.toggle.nightlight-on": {"label":"Example"},\n}\n')
        self.install()
        self.assertIn('trigger.toggle.nightlight-on', self.menu_items())

    def test_menu_without_an_object_is_left_alone(self):
        self.menu.write_text('[]\n')
        self.assertIn('menu', self.install())
        self.assertEqual(self.menu.read_text(), '[]\n')


class Bar(InstallCase):
    def in_bar(self):
        return [e['id'] for e in json.loads(self.shell.read_text())['bar']['center']].count('sunshift.panel')

    def test_busy_bar_is_waited_for(self):
        (self.home / 'busy').write_text('4')
        self.install()
        self.assertEqual(self.in_bar(), 1)
        self.assertEqual((self.home / 'busy').read_text().strip(), '0')

    def test_update_while_the_bar_is_busy(self):
        self.install()
        (self.home / 'busy').write_text('4')
        self.install()
        self.assertEqual(self.in_bar(), 1)

    def test_uninstall_while_the_bar_is_busy(self):
        self.install()
        (self.home / 'busy').write_text('4')
        self.uninstall()
        self.assertEqual(self.indicators(), DEFAULTS)

    def test_silent_bar_does_not_stop_the_rest(self):
        (self.home / 'busy').write_text('100000')
        self.assertIn('omarchy plugin enable sunshift.panel', self.install(SUNSHIFT_BAR_PATIENCE='1'))
        self.assertTrue((self.config / 'hypr/sunshift.lua').exists())
        self.assertIn('trigger.toggle.nightlight-on', self.menu_items())

    def test_a_slow_bar_with_the_icon_saved_gets_a_calm_note(self):
        # Under load the bar answers late, but the icon is already in its settings (G3, 27.11.).
        self.install()
        (self.home / 'busy').write_text('100000')
        out = self.install(SUNSHIFT_BAR_PATIENCE='1')
        self.assertNotIn('does not answer', out)
        self.assertIn('The bar is still busy. The Sunshift icon is saved and appears once the bar has loaded.', out)
        self.assertNotIn('omarchy plugin enable sunshift.panel', out)

    def test_the_bar_is_asked_for_a_minute_by_default(self):
        # The shared deadline the helper sets on its first call.
        script = 'source "$1"; unset SUNSHIFT_BAR_PATIENCE BAR_DEADLINE; patiently true; echo "$((BAR_DEADLINE - SECONDS))"'
        run = subprocess.run(['bash', '-c', script, 'bash', str(ROOT / 'installer/common.sh')], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn(int(run.stdout), (59, 60))

    def test_the_minute_is_shared_by_all_bar_steps(self):
        # A hung bar costs one minute in all, not one per step (Antigravity F-003, 27.11.): once it is used up,
        # each later step asks only once.
        script = 'source "$1"; SUNSHIFT_BAR_PATIENCE=1; patiently false; SECONDS=100; ' \
                 'n=0; count() { n=$((n + 1)); return 1; }; patiently count; echo $n'
        run = subprocess.run(['bash', '-c', script, 'bash', str(ROOT / 'installer/common.sh')], capture_output=True, text=True)
        self.assertEqual(run.stdout.strip(), '1')

    def test_night_light_comes_back_to_its_place(self):
        self.install()
        self.assertEqual(self.indicators(), [d for d in DEFAULTS if d != 'NightLight'])
        self.uninstall()
        self.assertEqual(self.indicators(), DEFAULTS)

    def test_uninstall_finishes_with_a_broken_bar_file(self):
        # A damaged shell.json must not stop the uninstaller halfway (F-002).
        self.install()
        self.shell.write_text('{broken json')
        (self.home / 'omarchy.log').write_text('')
        out = self.uninstall()
        self.assertIn('night-light indicator', out)
        # Asked once, not again and again for 20 s: asking again does not mend a broken file (P9).
        self.assertEqual((self.home / 'omarchy.log').read_text().splitlines(), ['plugin disable sunshift.panel'])
        self.assertFalse((self.config / 'hypr/sunshift.lua').exists())
        self.assertFalse((self.home / '.local/bin/sunshift').exists())
        self.assertFalse(self.data.exists())

    def test_own_indicator_list(self):
        layout = json.loads(self.shell.read_text())
        layout['bar']['center'][0]['items'] = ['Dnd', 'NightLight', 'Reminder']
        self.shell.write_text(json.dumps(layout))
        self.install()
        self.assertEqual(self.indicators(), ['Dnd', 'Reminder'])
        self.uninstall()
        self.assertEqual(self.indicators(), ['Dnd', 'NightLight', 'Reminder'])

    def set_indicators(self, **entry):
        layout = json.loads(self.shell.read_text())
        layout['bar']['center'][0].update(entry)
        self.shell.write_text(json.dumps(layout))

    def entry(self):
        return next(e for e in json.loads(self.shell.read_text())['bar']['center'] if e['id'] == 'omarchy.indicators')

    def test_night_light_as_the_only_indicator_stays(self):
        # Carbon on 1.9.2 (F-005): Quattro reads an empty list as "the defaults", so hiding the only indicator
        # brought back all seven, night light included.
        self.set_indicators(items=['NightLight'])
        self.assertIn('only one', self.install())
        self.assertEqual(self.indicators(), ['NightLight'])
        self.uninstall()
        self.assertEqual(self.indicators(), ['NightLight'])

    def test_an_empty_list_means_the_defaults_as_in_quattro(self):
        self.set_indicators(items=[])
        self.install()
        self.assertEqual(self.indicators(), [d for d in DEFAULTS if d != 'NightLight'])
        self.uninstall()
        self.assertEqual(self.indicators(), DEFAULTS)

    def test_the_older_indicators_field_counts(self):
        # Quattro still reads "indicators" when there are no "items"; Sunshift wrote the defaults over that list.
        self.set_indicators(indicators=['Dnd', 'NightLight'])
        self.install()
        self.assertEqual(self.indicators(), ['Dnd'])
        self.uninstall()
        self.assertEqual(self.indicators(), ['Dnd', 'NightLight'])

    def test_indicators_with_settings_of_their_own_count(self):
        # An entry may be {"id": "NightLight", ...}: it was not seen, so it stayed, and came back as a plain name.
        mine = [dict(id='NightLight', tint=True), 'Dnd']
        self.set_indicators(items=mine)
        self.install()
        self.assertEqual(self.indicators(), ['Dnd'])
        self.uninstall()
        self.assertEqual(self.indicators(), mine)

    def bar_without_indicators(self):
        self.shell.write_text(json.dumps(dict(bar=dict(center=[dict(id='omarchy.clock')]))))

    def add_indicators(self, **entry):
        layout = json.loads(self.shell.read_text())
        layout['bar']['center'].insert(0, dict(id='omarchy.indicators', **entry))
        self.shell.write_text(json.dumps(layout))

    def test_indicators_added_later_without_night_light_stay_without(self):
        # Neon on 1.9.2 (F-007): no indicators in the bar at the install, so Sunshift hid nothing; uninstall.sh put
        # NightLight into the list the user made later.
        self.bar_without_indicators()
        self.install()
        self.add_indicators(items=['Dnd', 'StayAwake'])
        self.uninstall()
        self.assertEqual(self.indicators(), ['Dnd', 'StayAwake'])

    def test_night_light_hidden_by_an_update_comes_back(self):
        self.bar_without_indicators()
        self.install()
        self.add_indicators()
        self.install()
        self.assertEqual(self.indicators(), [d for d in DEFAULTS if d != 'NightLight'])
        self.uninstall()
        self.assertEqual(self.indicators(), DEFAULTS)

    def test_a_backup_of_an_earlier_version_still_brings_night_light_back(self):
        # Installed before 1.9.2: no note of what was hidden. NightLight comes back as before.
        self.install()
        backup = self.home / '.local/state/sunshift/install-backup'
        for name in ('nightlight-hidden', 'indicators.absent'):
            (backup / name).unlink(missing_ok=True)
        self.install()
        self.uninstall()
        self.assertEqual(self.indicators(), DEFAULTS)

    def test_omarchy_path_is_found_without_the_variable(self):
        script = f'. "{self.src}/installer/common.sh"; OMARCHY_DIRS=("{self.tmp}/nowhere" "{self.omarchy}"); indicator_defaults'
        environment = {k: v for k, v in self.environment.items() if k != 'OMARCHY_PATH'}
        done = subprocess.run(['bash', '-c', script], env=environment, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(done.stdout), DEFAULTS)
        listed = subprocess.run(['bash', '-c', f'. "{self.src}/installer/common.sh"; printf "%s\\n" "${{OMARCHY_DIRS[@]}}"'],
                                env=environment, capture_output=True, text=True, check=True)
        self.assertIn('/usr/share/omarchy', listed.stdout.splitlines())


class Odd(InstallCase):
    def test_read_only_sources(self):
        for path in [self.src, *self.src.rglob('*')]:
            if not path.is_symlink():
                path.chmod(path.stat().st_mode & ~0o222)
        self.addCleanup(lambda: [p.chmod(p.stat().st_mode | 0o200) for p in [self.src, *self.src.rglob('*')] if not p.is_symlink()])
        self.install()
        self.install()
        self.assertTrue((self.data / 'omarchy-bin/omarchy-toggle-nightlight').exists())

    def test_braces_in_the_data_folder(self):
        data = self.tmp / 'data {x}'
        self.install(XDG_DATA_HOME=str(data))
        items = self.menu_items()
        self.assertIn('data {x}/sunshift/omarchy-bin', items['trigger.toggle.nightlight-on']['when'])


class Shortcut(InstallCase):
    def lua(self):
        return (self.config / 'hypr/sunshift.lua').read_text()

    def run_lua(self, path='/usr/bin:/bin', bind='function(keys, text, command) print("bind|" .. keys .. "|" .. command) end'):
        """Run sunshift.lua with stand-ins for Omarchy's Lua functions; returns shortcuts and PATH."""
        script = '''
o = { bind = ''' + bind + ''',
      rebind = function(keys) print("rebind|" .. keys) end }
hl = { env = function(name, value) print(name .. "|" .. value) end }
'''
        (self.tmp / 'run.lua').write_text(script + self.lua())
        if not shutil.which('lua'):
            self.skipTest('lua is not installed')
        done = subprocess.run([shutil.which('lua'), str(self.tmp / 'run.lua')], env=self.environment | dict(PATH=path),
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return [line.split('|') for line in done.stdout.splitlines()]

    def test_network_shortcut_stays_with_omarchy(self):
        self.install()
        self.assertNotIn('CTRL + N', self.lua())
        binds = [line for line in self.run_lua() if line[0] != 'PATH']
        command = f"'{self.home}/.local/bin/sunshift'"
        self.assertEqual(binds, [['bind', 'SUPER + ALT + N', f'{command} toggle'],
                                 ['bind', 'SUPER + XF86MonBrightnessUp', f'{command} brightness up'],
                                 ['bind', 'SUPER + XF86MonBrightnessDown', f'{command} brightness down'],
                                 ['bind', 'XF86MonBrightnessUp', f'{command} brightness key']])

    def test_brightness_keys_options(self):
        """Locked: they work on the lock screen. Only Super + keys repeat: holding the plain key runs Sunshift once."""
        self.install()
        options = 'function(keys, text, command, opts) print("bind|" .. keys .. "|" .. tostring(opts and opts.locked) .. "|" .. tostring(opts and opts.repeating)) end'
        binds = {line[1]: line[2:] for line in self.run_lua(bind=options) if line[0] == 'bind'}
        self.assertEqual(binds['XF86MonBrightnessUp'], ['true', 'nil'])
        self.assertEqual(binds['SUPER + XF86MonBrightnessUp'], ['true', 'true'])
        self.assertEqual(binds['SUPER + XF86MonBrightnessDown'], ['true', 'true'])

    def test_taken_shortcut_is_left_alone(self):
        (self.home / 'binds.json').write_text(json.dumps([dict(modmask=72, key='n', description='Notes')]))
        self.assertIn('Super + Alt + N is already used', self.install())
        self.assertEqual([line[1] for line in self.run_lua() if line[0] != 'PATH'],
                         ['SUPER + XF86MonBrightnessUp', 'SUPER + XF86MonBrightnessDown', 'XF86MonBrightnessUp'])

    def test_taken_brightness_keys_are_left_alone(self):
        (self.home / 'binds.json').write_text(json.dumps([dict(modmask=64, key='XF86MonBrightnessDown', description='Mine')]))
        self.assertIn('Super + brightness keys are already used', self.install())
        # Omarchy's own brightness key stays; Sunshift only listens to it as well.
        self.assertEqual([line[1] for line in self.run_lua() if line[0] != 'PATH'], ['SUPER + ALT + N', 'XF86MonBrightnessUp'])

    def test_taken_shortcuts_are_seen_with_the_modifiers_in_the_key(self):
        # Carbon on 1.9.2 (F-001): Omarchy's own keybindings menu expects Hyprland to report some binds with the whole
        # combination as the key. Hyprland 0.57.1 was measured to give the bare key; both are understood.
        (self.home / 'binds.json').write_text(json.dumps([
            dict(modmask=72, key='SUPER + ALT + N', description='Notes'),
            dict(modmask=64, key='SUPER + XF86MonBrightnessDown', description='Mine')]))
        out = self.install()
        self.assertIn('Super + Alt + N is already used', out)
        self.assertIn('Super + brightness keys are already used', out)
        self.assertEqual([line[1] for line in self.run_lua() if line[0] != 'PATH'], ['XF86MonBrightnessUp'])

    def test_unreadable_shortcuts_are_said(self):
        # Hyprland 0.56.0 gave invalid JSON for its binds: the shortcuts are set as before, but not silently.
        (self.home / 'binds.json').write_text('[{"modmask": 72, "key": "N" "description": }]')
        self.assertIn('could not read the shortcuts', self.install())
        self.assertEqual(len([line for line in self.run_lua() if line[0] == 'bind']), 4)
        (self.home / 'binds.json').write_text('[]')
        self.assertNotIn('could not read the shortcuts', self.install())

    def test_own_shortcut_is_not_a_conflict(self):
        (self.home / 'binds.json').write_text(json.dumps([dict(modmask=72, key='N', description='Sunshift: pause / resume'),
                                                          dict(modmask=64, key='XF86MonBrightnessUp', description='Sunshift: brighter'),
                                                          dict(modmask=68, key='N', description='Network')]))
        self.install()
        self.assertEqual(len([line for line in self.run_lua() if line[0] == 'bind']), 4)

    def test_command_folder_comes_first_once(self):
        self.install()
        folder = f'{self.data}/omarchy-bin'
        for path in ('/usr/bin:/bin', f'{self.omarchy}/bin:/usr/bin:{folder}:/bin'):
            entries = next(line[1] for line in self.run_lua(path) if line[0] == 'PATH').split(':')
            self.assertEqual(entries[:2], [folder, f'{self.omarchy}/bin'])
            self.assertEqual(entries[2:], ['/usr/bin', '/bin'])
        self.assertEqual(os.listdir(folder), ['omarchy-toggle-nightlight'])

    def test_says_so_without_hyprland_lua(self):
        # Without the user's hyprland.lua nothing loads sunshift.lua: say so instead of staying silent (F-006).
        (self.config / 'hypr/hyprland.lua').unlink()
        out = self.install()
        self.assertIn('require("hypr.sunshift")', out)

    def test_required_once(self):
        self.install()
        self.install()
        self.assertEqual((self.config / 'hypr/hyprland.lua').read_text().count('hypr.sunshift'), 1)


class Arguments(InstallCase):
    def test_unknown_argument_does_not_uninstall(self):
        self.install()
        for args in (['--help-me'], ['--purg'], ['--purge', 'extra'], ['extra']):
            with self.subTest(args=args):
                done = self.run_failing('uninstall.sh', *args)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn('Usage: ./uninstall.sh [--purge]', done.stderr)
                self.assertTrue((self.home / '.local/bin/sunshift').exists())
                self.assertTrue(self.data.exists())

    def test_help_names_the_call_and_changes_nothing(self):
        self.install()
        for flag in ('--help', '-h'):
            with self.subTest(flag=flag):
                done = self.run_failing('uninstall.sh', flag)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('Usage: ./uninstall.sh [--purge]', done.stdout)
                self.assertTrue((self.home / '.local/bin/sunshift').exists())

    def test_install_takes_no_arguments(self):
        for args in (['--bogus'], ['extra']):
            with self.subTest(args=args):
                done = self.run_failing('install.sh', *args)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn('Usage: ./install.sh', done.stderr)
                self.assertFalse((self.home / '.local').exists())
        done = self.run_failing('install.sh', '--help')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('Usage: ./install.sh', done.stdout)
        self.assertFalse((self.home / '.local').exists())


class OneAtATime(InstallCase):
    """Neon on 1.9.2 (F-003): install.sh, the panel's Set up and uninstall.sh could run at the same time."""

    def hold_the_lock(self):
        run = self.tmp / 'run'
        run.mkdir(exist_ok=True)
        held = open(run / 'sunshift-setup.lock', 'a')  # noqa: SIM115 - held until the test ends
        self.addCleanup(held.close)
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return held

    def test_install_waits_for_nothing_and_changes_nothing(self):
        self.hold_the_lock()
        before = self.files()
        done = self.run_failing('install.sh')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('right now', done.stderr)
        self.assertEqual(self.files(), before)

    def test_uninstall_during_an_install_removes_nothing(self):
        self.install()
        held = self.hold_the_lock()
        before = self.files()
        done = self.run_failing('uninstall.sh')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('right now', done.stderr)
        self.assertEqual(self.files(), before)
        self.assertNotIn('stop sunshift.service', (self.home / 'systemctl.log').read_text())
        held.close()
        self.uninstall()
        self.assertFalse(self.data.exists())

    def test_the_lock_is_free_again_afterwards(self):
        self.install()
        self.install()
        self.hold_the_lock()

    def test_help_and_a_typing_mistake_need_no_lock(self):
        self.hold_the_lock()
        self.assertEqual(self.run_failing('install.sh', '--help').returncode, 0)
        self.assertEqual(self.run_failing('uninstall.sh', '--purge', 'x').returncode, 2)

    def test_the_exit_code_of_the_script_is_kept(self):
        self.install()
        (self.home / 'stop-fails').touch()
        self.assertEqual(self.run_failing('uninstall.sh').returncode, 1)
        self.assertEqual(self.run_failing('install.sh', 'x').returncode, 2)


class Uninstall(InstallCase):
    def test_a_panel_in_the_bar_whose_folder_is_gone_is_asked_for_once(self):
        # Neon on 1.9.2 (F-009): Omarchy refuses to disable a plugin it does not know, and that was asked for a minute.
        self.install()
        shutil.rmtree(self.config / 'omarchy/plugins/sunshift.panel')
        tool = self.tmp / 'tools/omarchy'
        tool.write_text(tool.read_text().replace('"plugin disable")', '"plugin disable") exit 1 ;;\n  "never")'))
        (self.home / 'omarchy.log').write_text('')
        self.uninstall(SUNSHIFT_BAR_PATIENCE='3')
        self.assertEqual((self.home / 'omarchy.log').read_text().splitlines().count('plugin disable sunshift.panel'), 1)

    def test_a_service_that_will_not_stop_is_reported_and_nothing_is_removed(self):
        # F-005 of the 1.8.1 audit: "removed" must not be printed while the old process keeps running.
        self.install()
        before = self.files()
        (self.home / 'stop-fails').write_text('')
        done = self.run_failing('uninstall.sh')
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn('did not stop the Sunshift service', done.stderr)
        self.assertNotIn('is removed', done.stdout)
        self.assertEqual(self.files(), before)
        self.assertTrue((self.data / 'sunshift.py').exists())
        self.assertTrue((self.config / 'systemd/user/sunshift.service').exists())
        # Still enabled for the next login: disabling waits for a stop that worked (CodeRabbit 01.12.).
        self.assertNotIn('disable', (self.home / 'systemctl.log').read_text().split('stop sunshift.service', 1)[1])
        # Once it can be stopped, a second run finishes the job.
        (self.home / 'stop-fails').unlink()
        self.assertIn('is removed', self.uninstall())
        self.assertFalse(self.data.exists())

    def lua(self):
        return self.config / 'hypr/hyprland.lua'

    def test_a_changed_require_line_is_still_removed(self):
        # Whatever an editor or the user did to the line, a require of the deleted module must not stay behind.
        for line in ('require("hypr.sunshift")', 'require("hypr.sunshift") -- mine now', "require('hypr.sunshift') -- added by Sunshift",
                     '\trequire( "hypr.sunshift" )   ', 'require("hypr.sunshift");',
                     # Lua also calls a function with one string without brackets (Antigravity F-001, 29.11.).
                     'require "hypr.sunshift"', "require'hypr.sunshift' -- mine"):
            with self.subTest(line=line):
                self.install()
                self.lua().write_text('require("default.hypr.omarchy")\n' + line + '\n-- mine\n')
                self.uninstall()
                self.assertEqual(self.lua().read_text(), 'require("default.hypr.omarchy")\n-- mine\n')

    def test_other_lines_are_left_alone(self):
        self.install()
        keep = ['-- require("hypr.sunshift")', 'require("hypr.sunshift2")', 'pcall(require, "hypr.sunshift")', 'require("hypr.other") -- hypr.sunshift']
        self.lua().write_text('\n'.join(keep) + '\n')
        self.uninstall()
        self.assertEqual(self.lua().read_text(), '\n'.join(keep) + '\n')

    def test_a_require_without_brackets_counts_as_installed(self):
        # Antigravity F-001 (29.11.): install.sh added a second line next to `require "hypr.sunshift"`.
        self.lua().write_text('require("default.hypr.omarchy")\nrequire "hypr.sunshift"\n')
        self.install()
        self.assertEqual(self.lua().read_text().count('hypr.sunshift'), 1)

    def test_a_require_in_a_long_comment_is_a_comment(self):
        # PR review 29.11. (three reviewers): a require inside Lua's --[[ ... ]] counted as installed, so the live
        # line was never added, and uninstall would have cut it out of the user's comment.
        block = ('--[[\nrequire("hypr.sunshift")\n]]\n--[==[ old\nrequire "hypr.sunshift"\n]==]\n'
                 '-- a note with --[[ in it\n')
        self.lua().write_text('require("default.hypr.omarchy")\n' + block)
        self.install()
        self.assertEqual(self.lua().read_text().count('require("hypr.sunshift") -- added by Sunshift'), 1)
        self.uninstall()
        self.assertEqual(self.lua().read_text(), 'require("default.hypr.omarchy")\n' + block)

    def test_a_long_comment_that_starts_after_the_require_stays_whole(self):
        # PR review 29.11.: the line went, the comment's body and its end stayed behind: not Lua any more.
        self.install()
        self.lua().write_text('require("default.hypr.omarchy")\nrequire("hypr.sunshift") --[[\na note\n]]\nx = 1\n')
        self.uninstall()
        self.assertEqual(self.lua().read_text(), 'require("default.hypr.omarchy")\n--[[\na note\n]]\nx = 1\n')

    def test_comment_marks_inside_a_string_are_text(self):
        # PR review 29.11.: "--[[" in a string hid every line after it, the live require too.
        before = 'local marker = "--[["\nlocal other = \'it\\\'s --[[ here\'\n'
        self.lua().write_text(before + 'require("hypr.sunshift")\n')
        self.install()
        self.assertEqual(self.lua().read_text().count('hypr.sunshift'), 1)
        self.uninstall()
        self.assertEqual(self.lua().read_text(), before)

    def test_a_long_line_of_blanks_is_read_in_linear_time(self):
        # SonarQube python:S8786 (29.11.): two runs of blanks around the optional semicolon backtracked quadratically.
        import importlib.util
        spec = importlib.util.spec_from_file_location('menu', ROOT / 'installer/menu.py')
        menu = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(menu)
        self.assertNotIn(r'\s*;?\s*', menu.REQUIRE.pattern)
        self.assertTrue(menu.REQUIRE.match('require("hypr.sunshift")  ;  -- x'))
        self.assertFalse(menu.REQUIRE.match('require("hypr.sunshift")' + ' ' * 20000 + 'x'))

    def test_a_commented_out_require_does_not_count_as_installed(self):
        self.lua().write_text('require("default.hypr.omarchy")\n-- require("hypr.sunshift")\n')
        self.install()
        self.assertEqual(self.lua().read_text().count('require("hypr.sunshift") -- added by Sunshift'), 1)

    def test_a_failing_menu_does_not_stop_the_removal(self):
        # The menu file cannot be rewritten: say so and finish, instead of stopping halfway.
        if os.geteuid() == 0:
            self.skipTest('root can write anywhere')
        self.install()
        folder = self.menu.parent
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)
        out = self.uninstall()
        self.assertIn('sunshift:begin', out)
        self.assertIn('Note: could not take Sunshift', out)
        self.assertFalse(self.data.exists())
        self.assertFalse((self.home / '.local/bin/sunshift').exists())
        self.assertFalse((self.home / '.local/state/sunshift/install-backup').exists())

    def test_require_line_without_final_newline_is_removed(self):
        # Neon F-007, Fable R-009: an editor that drops the last newline must not leave the line behind.
        self.install()
        self.lua().write_text(self.lua().read_text().rstrip('\n'))
        self.uninstall()
        self.assertNotIn('hypr.sunshift', self.lua().read_text())
        self.assertIn('default.hypr.omarchy', self.lua().read_text())

    def test_indented_require_line_is_removed(self):
        self.install()
        self.lua().write_text(self.lua().read_text().replace('require("hypr', '  require("hypr'))
        self.uninstall()
        self.assertNotIn('hypr.sunshift', self.lua().read_text())

    def test_linked_hyprland_lua_stays_linked(self):
        self.install()
        real = self.tmp / 'dotfiles-hyprland.lua'
        real.write_text(self.lua().read_text())
        self.lua().unlink()
        self.lua().symlink_to(real)
        self.uninstall()
        self.assertTrue(self.lua().is_symlink())
        self.assertNotIn('hypr.sunshift', real.read_text())

    def test_fresh_omarchy_gets_its_night_light_indicator_back(self):
        # Neon F-014: no shell.json before the install, so no saved list; the defaults must come back.
        self.shell.unlink()
        self.install()
        self.assertEqual(self.indicators(), [d for d in DEFAULTS if d != 'NightLight'])
        self.uninstall()
        self.assertEqual(self.indicators(), DEFAULTS)

    def test_a_stop_systemd_cannot_confirm_removes_nothing(self):
        # Marketplace review of 1.9.0 (#16856): without an answer from systemd the service counted as stopped.
        self.install()
        before = self.files()
        (self.home / 'no-bus').write_text('')
        done = self.run_failing('uninstall.sh')
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn('could not confirm that the Sunshift service stopped', done.stderr)
        self.assertEqual(self.files(), before)
        (self.home / 'no-bus').unlink()
        self.uninstall()
        self.assertFalse(self.data.exists())

    def test_a_running_setup_is_not_undone_halfway(self):
        # Review 05.12. (F-008): the panel's Set up runs as its own unit and may start the service again after the check.
        self.install()
        before = self.files()
        (self.home / 'setup-running').write_text('')
        done = self.run_failing('uninstall.sh')
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn('Sunshift is being set up', done.stderr)
        self.assertEqual(self.files(), before)

    def test_failing_systemd_does_not_stop_the_removal(self):
        # Fable R-010: a systemd that stops answering after the confirmed stop does not stop the removal (without the
        # user's bus from the start nothing is removed, see test_a_stop_systemd_cannot_confirm_removes_nothing).
        self.install()
        (self.home / 'systemctl-fails').write_text('')
        self.uninstall()
        self.assertFalse((self.config / 'hypr/sunshift.lua').exists())
        self.assertNotIn('hypr.sunshift', self.lua().read_text())
        self.assertFalse(self.data.exists())
        self.assertFalse((self.config / 'omarchy/plugins/sunshift.panel').exists())


class Sources(InstallCase):
    def test_sources_in_the_program_folder_are_not_deleted(self):
        # Fable R-003: cloned to ~/.local/share/sunshift, the install used to delete its own sources.
        self.data.parent.mkdir(parents=True)
        shutil.copytree(self.src, self.data)
        done = subprocess.run([str(self.data / 'install.sh')], env=self.environment, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('would be deleted', done.stderr)
        self.assertTrue((self.data / 'uninstall.sh').exists())
        self.assertTrue((self.data / 'systemd/sunshift.service').exists())
        self.assertFalse((self.home / '.local/state/sunshift').exists())

    def test_panel_is_staged_on_the_file_system_of_the_plugins(self):
        # Neon F-011: moving across mount points is not one step; the copy waits beside the plugin folder.
        self.install()
        moves = [line for line in (self.home / 'mv.log').read_text().splitlines() if 'sunshift.panel' in line]
        self.assertEqual(len(moves), 1)
        self.assertIn(str(self.config / 'omarchy/.sunshift.panel.new'), moves[0])
        self.assertFalse((self.config / 'omarchy/.sunshift.panel.new').exists())


class NightLightCommand(InstallCase):
    def command(self, *args, status=None):
        if status is not None:
            (self.home / '.local/bin/sunshift').write_text(f"#!/bin/bash\n[[ $1 == status ]] && echo '{status}' || echo \"Sunshift $*\"\n")
        return subprocess.run([str(self.data / 'omarchy-bin/omarchy-toggle-nightlight'), *args], env=self.environment,
                              capture_output=True, text=True).stdout.strip()

    def test_status(self):
        self.install()
        for status, enabled in (('{"temperature": 3500, "paused": false, "error": null}', True),
                                ('{"temperature": 6500, "paused": true, "error": null}', False),
                                ('{"stopped": true, "error": null}', False),
                                ('{"error": "Sunshift is not running."}', False),
                                ('{"temperature": 3500, "error": "Sunshift is not running."}', False),
                                ('{"error": "Cannot reach the color service."}', False),
                                ('{"paused": false, "error": null}', False),
                                ('not json', False), ('', False)):
            with self.subTest(status=status):
                found = json.loads(self.command('--status', status=status))
                self.assertEqual(found['enabled'], enabled)
                self.assertEqual(set(found), {'enabled', 'temperature'})

    def test_toggle(self):
        self.install()
        self.assertEqual(self.command(status='{}'), 'Sunshift toggle')

    def test_hands_over_when_sunshift_is_gone(self):
        self.install()
        (self.home / '.local/bin/sunshift').unlink()
        (self.omarchy / 'bin').mkdir()
        target = self.omarchy / 'bin/omarchy-toggle-nightlight'
        target.write_text('#!/bin/bash\necho "Omarchy $*"\n')
        target.chmod(0o755)
        self.assertEqual(self.command('--status'), 'Omarchy --status')

    def test_hands_over_to_omarchy_in_the_home_folder_without_the_variable(self):
        self.install()
        (self.home / '.local/bin/sunshift').unlink()
        target = self.home / '.local/share/omarchy/bin/omarchy-toggle-nightlight'
        target.parent.mkdir(parents=True)
        target.write_text('#!/bin/bash\necho "Home Omarchy $*"\n')
        target.chmod(0o755)
        environment = {k: v for k, v in self.environment.items() if k != 'OMARCHY_PATH'}
        done = subprocess.run([str(self.data / 'omarchy-bin/omarchy-toggle-nightlight'), '--status'], env=environment,
                              capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), 'Home Omarchy --status')


class Roundtrip(InstallCase):
    def test_everything_is_as_before(self):
        layout = json.loads(self.shell.read_text())
        layout['bar']['center'][0]['items'] = DEFAULTS
        self.shell.write_text(json.dumps(layout, indent=2) + '\n')  # as jq writes it
        self.menu.write_text('// mine {\n{\n  "mine": {"label":"Mine"},\n}\n')
        before = self.files()
        self.install()
        self.install()
        self.assertNotEqual(self.files(), before)
        self.uninstall('--purge')
        self.assertEqual(self.files(), before)

    def test_settings_survive_without_purge(self):
        settings = self.config / 'sunshift/config.json'
        settings.parent.mkdir()
        settings.write_text('{"night": 3000}')
        self.install()
        self.uninstall()
        self.assertEqual(settings.read_text(), '{"night": 3000}')

    def test_the_state_goes_without_purge_too(self):
        # Review of 1.9.2 (F-002): online searches, the Wi-Fi time stamp, calendars and an endless pause stayed in the
        # state folder, where no service removes searches after 30 days any more.
        state = self.home / '.local/state/sunshift'
        self.install()
        (state / 'calendars/x').mkdir(parents=True)
        (state / 'search-cache.json').write_text('{}')
        (state / 'pause.json').write_text('{"until": -1}')
        out = self.uninstall()
        self.assertFalse(state.exists())
        self.assertNotIn('--purge', out)

    def test_the_state_goes_only_with_the_search_lock_held(self):
        # Codex, third look at 1.9.2 (F-002): an online search saving its answer in the same moment brought the state
        # folder back. uninstall.sh takes the searches' lock first, so a save in progress ends before the removal.
        state = self.home / '.local/state/sunshift'
        self.install()
        (state / 'search-cache.lock').write_text('')
        real = shutil.which('flock')  # the setup lock of install.sh and uninstall.sh still runs through the real one
        (self.tmp / 'tools/flock').write_text(f'#!/bin/bash\nif [[ ${{!#}} =~ ^[0-9]+$ ]]; then\n'
                                              f'  [[ -d "{state}" ]] && echo held >> "{self.tmp}/flock.log"; exit 0\n'
                                              f'fi\nexec {real} "$@"\n')
        (self.tmp / 'tools/flock').chmod(0o755)
        (state / 'nominatim.lock').write_text('')  # Codex, fifth look: OpenStreetMap's turn too
        self.uninstall()
        self.assertFalse(state.exists())
        # Codex, sixth look: and first the lock every online search holds while it runs, made here if need be.
        self.assertEqual((self.tmp / 'flock.log').read_text(), 'held\nheld\nheld\n')

    def test_a_service_started_again_during_the_wait_is_stopped(self):
        # Review of 1.9.2: while uninstall.sh waited for a search, the night-light key or the bar's menu could start
        # the service again; it went on running with its unit removed.
        state = self.home / '.local/state/sunshift'
        self.install()
        real = shutil.which('flock')
        (self.tmp / 'tools/flock').write_text(f'#!/bin/bash\nif [[ ${{!#}} =~ ^[0-9]+$ ]]; then\n'
                                              f'  : > "{self.home}/service-active"; exit 0\n'  # started meanwhile
                                              f'fi\nexec {real} "$@"\n')
        (self.tmp / 'tools/flock').chmod(0o755)
        self.uninstall()
        self.assertFalse((self.home / 'service-active').exists())
        self.assertFalse(state.exists())

    def test_a_service_that_runs_on_after_the_wait_stops_the_uninstall(self):
        self.install()
        real = shutil.which('flock')
        (self.tmp / 'tools/flock').write_text(f'#!/bin/bash\nif [[ ${{!#}} =~ ^[0-9]+$ ]]; then\n'
                                              f'  : > "{self.home}/stop-fails"; exit 0\n'
                                              f'fi\nexec {real} "$@"\n')
        (self.tmp / 'tools/flock').chmod(0o755)
        done = self.run_failing('uninstall.sh')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('so nothing was removed', done.stderr)
        self.assertTrue(self.data.exists())

    def test_a_search_still_running_after_the_wait_stops_the_uninstall(self):
        # Codex, tenth look at 1.9.2 (F-002): a search stopped right after its last check still held the lock when
        # uninstall.sh gave up waiting; removed under it, it could send its typed text afterwards. Ending the process
        # could hit another program with the file open (F-007), and keeping only the state left a removed uninstall.sh
        # to run again and an old backup (F-008, F-009). Now the uninstall stops before it removes anything.
        state = self.home / '.local/state/sunshift'
        self.install()
        before = sorted(p for p in self.home.rglob('*') if 'systemctl.log' not in p.name)
        lock = state / 'online-search.lock'
        lock.write_text('')
        real = shutil.which('flock')
        (self.tmp / 'tools/flock').write_text(f'#!/bin/bash\nif [[ ${{!#}} =~ ^[0-9]+$ ]]; then exit 1; fi\n'
                                              f'exec {real} "$@"\n')  # every wait for a search lock runs out
        (self.tmp / 'tools/flock').chmod(0o755)
        with open(lock) as held:
            other = subprocess.Popen(['sleep', '60'], stdin=held)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        done = self.run_failing('uninstall.sh')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('an online place search is still running, so nothing was removed', done.stderr)
        self.assertEqual(sorted(p for p in self.home.rglob('*') if 'systemctl.log' not in p.name), sorted(before + [lock]))
        self.assertIsNone(other.poll())  # no process is ended

    def test_an_install_after_an_older_uninstall_saves_afresh(self):
        # Codex, thirteenth look at 1.9.2 (F-009): an uninstall up to 1.9.1 left the install backup in the state folder.
        # A later install skipped its own backup, and the next uninstall put back the bar's settings of the first.
        backup = self.home / '.local/state/sunshift/install-backup'
        self.install()
        (backup / 'indicator-items.json').write_text('["old"]\n')
        shutil.rmtree(self.data)  # what such an uninstall left: the backup, no program, hyprsunset.conf put back
        (self.config / 'hypr/hyprsunset.conf').write_text('profile { time = 7:00 }\n')
        self.install()
        self.assertNotEqual((backup / 'indicator-items.json').read_text(), '["old"]\n')
        self.assertEqual((backup.parent / 'install-backup.old/indicator-items.json').read_text(), '["old"]\n')

    def test_an_update_cut_off_while_swapping_the_program_keeps_the_backup(self):
        # Codex, fourteenth look at 1.9.2 (F-011): cut off between removing the program and moving the new one in, an
        # update left no program; the next install took the backup for one left by an old uninstall and saved
        # Sunshift's own hyprsunset.conf as the user's.
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        self.data.rename(self.data.with_name('sunshift.new'))  # the moment of the cut
        self.install()
        self.assertFalse((self.home / '.local/state/sunshift/install-backup.old').exists())
        self.uninstall()
        self.assertEqual(conf.read_text(), 'profile { time = 7:00 }\n')

    def test_a_search_lock_that_cannot_be_opened_stops_the_uninstall(self):
        # Codex, thirteenth look at 1.9.2 (F-010): the lock file could not be made (a full disk) and the uninstall
        # ended at once, with the service it had just stopped left off. Now it stops the same way as after the wait:
        # nothing removed, and the service runs again if it ran.
        state = self.home / '.local/state/sunshift'
        self.install()
        (self.home / 'service-active').write_text('')
        (state / 'online-search.lock').unlink(missing_ok=True)
        state.chmod(0o500)  # nothing can be made there
        self.addCleanup(state.chmod, 0o700)
        done = self.run_failing('uninstall.sh')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('nothing was removed', done.stderr)
        self.assertTrue(self.data.exists())
        log = (self.home / 'systemctl.log').read_text()
        self.assertIn('start sunshift.service', log.split('stop sunshift.service', 1)[1])

    # hyprsunset.conf is put back only while it still holds Sunshift's note: a file the user changed after the
    # install is theirs (marketplace review of 1.9.1, #16856).
    def test_hyprsunset_conf_is_put_back_while_it_holds_the_note(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        self.uninstall()
        self.assertEqual(conf.read_text(), 'profile { time = 7:00 }\n')
        self.assertEqual(list(conf.parent.glob('hyprsunset.conf.*')), [])

    def test_hyprsunset_conf_sunshift_made_goes_again(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        conf.unlink()
        self.install()
        self.uninstall()
        self.assertFalse(conf.exists())

    def test_a_changed_hyprsunset_conf_stays_and_the_old_one_lies_beside_it(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        conf.write_text('profile { time = 21:00\n temperature = 4000 }\n')
        out = self.uninstall()
        self.assertEqual(conf.read_text(), 'profile { time = 21:00\n temperature = 4000 }\n')
        beside = self.config / 'hypr/hyprsunset.conf.before-sunshift'
        self.assertEqual(beside.read_text(), 'profile { time = 7:00 }\n')
        self.assertIn('hyprsunset.conf.before-sunshift', out)

    def test_a_note_with_own_lines_added_counts_as_changed(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        with conf.open('a') as f:
            f.write('profile { time = 6:00 }\n')
        self.uninstall()
        self.assertIn('time = 6:00', conf.read_text())
        self.assertTrue((self.config / 'hypr/hyprsunset.conf.before-sunshift').exists())

    def test_a_hyprsunset_conf_the_user_made_after_the_install_stays(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        conf.unlink()
        self.install()
        conf.write_text('mine\n')
        self.uninstall()
        self.assertEqual(conf.read_text(), 'mine\n')
        self.assertEqual(list(conf.parent.glob('hyprsunset.conf.*')), [])

    def test_a_link_to_nowhere_the_user_put_there_stays(self):
        # CodeRabbit on 1.9.2: a link whose target is missing is not an absent file.
        conf = self.config / 'hypr/hyprsunset.conf'
        conf.unlink()
        self.install()
        conf.unlink()
        conf.symlink_to(self.tmp / 'dotfiles/hyprsunset.conf')
        self.uninstall()
        self.assertTrue(conf.is_symlink())

    def test_an_update_keeps_a_changed_hyprsunset_conf_for_the_uninstall(self):
        # Fable on 1.9.2: install.sh wrote the note over a changed file on every update, and the backup is made
        # only once, so the change was lost.
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        conf.write_text('profile { time = 21:00 }\n')
        out = self.install()
        self.assertIn('managed by Sunshift', conf.read_text())
        self.assertIn('hyprsunset.conf', out)
        self.uninstall()
        self.assertEqual(conf.read_text(), 'profile { time = 21:00 }\n')
        # The file from before Sunshift is not given up for it (review of 1.9.2 against the marketplace's checks: an
        # update must not replace an earlier snapshot): it lies beside it.
        self.assertEqual((conf.parent / 'hyprsunset.conf.before-sunshift').read_text(), 'profile { time = 7:00 }\n')
        self.assertEqual(sorted(p.name for p in conf.parent.glob('hyprsunset.conf.*')), ['hyprsunset.conf.before-sunshift'])

    def test_every_version_saved_by_an_update_comes_back(self):
        # Fable on 1.9.2: a second change saved by a second update replaced the first one saved, which the first
        # update had promised to put back.
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        conf.write_text('first\n')
        self.install()
        conf.write_text('second\n')
        self.install()
        self.uninstall()
        self.assertEqual(conf.read_text(), 'second\n')
        beside = sorted(p.read_text() for p in conf.parent.glob('hyprsunset.conf.before-sunshift*'))
        self.assertEqual(beside, ['first\n', 'profile { time = 7:00 }\n'])

    def test_an_update_cut_off_leaves_nothing_after_the_uninstall(self):
        # Fable on 1.9.2: the staged program and panel of an update cut off stayed after uninstall.sh.
        self.install()
        staged = [self.data.with_name('sunshift.new'), self.config / 'omarchy/.sunshift.panel.new']
        for folder in staged:
            folder.mkdir()
            (folder / 'x').write_text('x')
        self.uninstall()
        for folder in staged:
            self.assertFalse(folder.exists(), folder)

    def test_a_lock_file_that_is_a_link_stops_the_uninstall(self):
        # Fable on 1.9.2: uninstall.sh opened the searches' lock files through a link put in their place.
        other = self.tmp / 'other'
        other.write_text('keep\n')
        self.install()
        (self.home / '.local/state/sunshift/search-cache.lock').symlink_to(other)
        done = self.run_failing('uninstall.sh')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('is a link', done.stderr)
        self.assertEqual(other.read_text(), 'keep\n')
        self.assertTrue(self.data.exists())

    def test_a_second_change_between_updates_keeps_the_file_from_before_sunshift(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        conf.write_text('first\n')
        self.install()
        conf.write_text('second\n')
        self.install()
        self.install()  # the note in place: nothing new to save
        self.uninstall()
        self.assertEqual(conf.read_text(), 'second\n')
        self.assertEqual((conf.parent / 'hyprsunset.conf.before-sunshift').read_text(), 'profile { time = 7:00 }\n')

    def test_an_update_of_an_install_that_wrote_through_a_link_loses_nothing(self):
        # Review of 1.9.2: up to 1.9.1 install.sh saved a linked hyprsunset.conf as a copy of its content and wrote the
        # note through the link. The update then took the link for a change of the user's and saved it over the only
        # copy of the settings from before.
        conf = self.config / 'hypr/hyprsunset.conf'
        dotfile = self.tmp / 'dotfiles/hyprsunset.conf'
        dotfile.parent.mkdir()
        self.install()
        backup = self.home / '.local/state/sunshift/install-backup/hyprsunset.conf'
        backup.write_text('mine\n')  # what 1.9.1 saved: the content
        dotfile.write_text(conf.read_text())  # and the note, written through the link
        conf.unlink()
        conf.symlink_to('../../../dotfiles/hyprsunset.conf')
        out = self.install()
        self.assertIn('link', out)
        self.uninstall()
        self.assertFalse(conf.is_symlink())
        self.assertEqual(conf.read_text(), 'mine\n')

    def test_an_update_keeps_a_hyprsunset_conf_made_after_the_install(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        conf.unlink()
        self.install()
        conf.write_text('mine\n')
        self.install()
        self.uninstall()
        self.assertEqual(conf.read_text(), 'mine\n')

    def test_an_update_with_the_note_in_place_keeps_the_old_one(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        self.install()
        self.uninstall()
        self.assertEqual(conf.read_text(), 'profile { time = 7:00 }\n')

    def test_the_note_goes_also_without_a_backup(self):
        # Fable on 1.9.2: without the backup, the note stayed and pointed at a backup that was gone.
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        shutil.rmtree(self.home / '.local/state/sunshift/install-backup')
        self.uninstall()
        self.assertFalse(conf.exists())

    # Review of 1.9.2 (F-003): a linked hyprsunset.conf (dotfiles) is saved and put back as a link; its target is
    # never written.
    def test_a_linked_hyprsunset_conf_comes_back_as_the_same_link(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        dotfile = self.tmp / 'dotfiles/hyprsunset.conf'
        dotfile.parent.mkdir()
        dotfile.write_text('mine\n')
        conf.unlink()
        conf.symlink_to('../../../dotfiles/hyprsunset.conf')
        self.assertEqual(conf.read_text(), 'mine\n')
        self.install()
        self.assertFalse(conf.is_symlink())
        self.assertIn('managed by Sunshift', conf.read_text())
        self.assertEqual(dotfile.read_text(), 'mine\n')
        self.install()
        self.assertEqual(dotfile.read_text(), 'mine\n')
        self.uninstall()
        self.assertTrue(conf.is_symlink())
        self.assertEqual(str(conf.readlink()), '../../../dotfiles/hyprsunset.conf')
        self.assertEqual(dotfile.read_text(), 'mine\n')
        self.assertEqual(list(conf.parent.glob('hyprsunset.conf.*')), [])

    def test_a_link_to_nowhere_is_not_followed(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        target = self.tmp / 'dotfiles/hyprsunset.conf'
        target.parent.mkdir()
        conf.unlink()
        conf.symlink_to(target)
        self.install()
        self.assertFalse(target.exists())
        self.uninstall()
        self.assertTrue(conf.is_symlink())
        self.assertFalse(target.exists())

    def test_a_link_put_in_place_after_the_install_survives_an_update(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        dotfile = self.tmp / 'dotfiles/hyprsunset.conf'
        dotfile.parent.mkdir()
        dotfile.write_text('mine\n')
        self.install()
        conf.unlink()
        conf.symlink_to(dotfile)
        self.install()
        self.assertEqual(dotfile.read_text(), 'mine\n')
        self.uninstall()
        self.assertEqual(conf.readlink(), dotfile)
        self.assertEqual(dotfile.read_text(), 'mine\n')

    def test_sunshifts_own_files_replace_a_link_instead_of_writing_through_it(self):
        # Fable on 1.9.2: the command, the unit and sunshift.lua were written through a link into its target.
        elsewhere = self.tmp / 'elsewhere'
        elsewhere.mkdir()
        own = [self.home / '.local/bin/sunshift', self.config / 'systemd/user/sunshift.service', self.config / 'hypr/sunshift.lua']
        for n, path in enumerate(own):
            path.parent.mkdir(parents=True, exist_ok=True)
            (elsewhere / str(n)).write_text('theirs\n')
            path.symlink_to(elsewhere / str(n))
        self.install()
        for n, path in enumerate(own):
            self.assertFalse(path.is_symlink(), path)
            self.assertEqual((elsewhere / str(n)).read_text(), 'theirs\n')

    def test_a_removed_hyprsunset_conf_gets_the_old_one_back(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        conf.unlink()
        self.uninstall()
        self.assertEqual(conf.read_text(), 'profile { time = 7:00 }\n')

    def uninstall_with_hypr_read_only(self):
        hypr = self.config / 'hypr'
        hypr.chmod(0o555)
        try:
            return self.run_failing('uninstall.sh')
        finally:
            hypr.chmod(0o755)

    def test_a_copy_that_cannot_be_made_beside_it_stops_before_anything_is_removed(self):
        # Marketplace review of 1.9.2 (#16856): the copy ran inside the note's $(...), so a failed one still printed
        # its note, and the saved file went with the state folder.
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        conf.write_text('changed\n')
        done = self.uninstall_with_hypr_read_only()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertNotIn('lies beside', done.stdout)
        self.assertIn('nothing was removed', done.stderr)
        self.assertEqual((self.home / '.local/state/sunshift/install-backup/hyprsunset.conf').read_text(), 'profile { time = 7:00 }\n')
        self.assertTrue(self.data.exists())
        self.assertEqual(conf.read_text(), 'changed\n')
        self.assertEqual(list(conf.parent.glob('hyprsunset.conf.*')), [])
        # Mended, the same command works.
        self.uninstall()
        self.assertEqual((conf.parent / 'hyprsunset.conf.before-sunshift').read_text(), 'profile { time = 7:00 }\n')

    def test_the_file_from_before_sunshift_is_kept_when_its_copy_fails_after_an_update(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        conf.write_text('first\n')
        self.install()
        done = self.uninstall_with_hypr_read_only()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        backup = self.home / '.local/state/sunshift/install-backup'
        self.assertEqual((backup / 'hyprsunset.conf').read_text(), 'profile { time = 7:00 }\n')
        self.assertEqual((backup / 'hyprsunset.conf.latest').read_text(), 'first\n')
        self.assertTrue(self.data.exists())
        self.uninstall()
        self.assertEqual(conf.read_text(), 'first\n')
        self.assertEqual((conf.parent / 'hyprsunset.conf.before-sunshift').read_text(), 'profile { time = 7:00 }\n')

    def test_changed_back_to_the_old_one_needs_no_copy_beside_it(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        self.install()
        conf.write_text('profile { time = 7:00 }\n')
        self.uninstall()
        self.assertEqual(conf.read_text(), 'profile { time = 7:00 }\n')
        self.assertEqual(list(conf.parent.glob('hyprsunset.conf.*')), [])

    def test_an_earlier_copy_beside_it_is_not_overwritten(self):
        conf = self.config / 'hypr/hyprsunset.conf'
        earlier = self.config / 'hypr/hyprsunset.conf.before-sunshift'
        earlier.write_text('earlier\n')
        self.install()
        conf.write_text('changed\n')
        self.uninstall()
        self.assertEqual(earlier.read_text(), 'earlier\n')
        copies = list(conf.parent.glob('hyprsunset.conf.before-sunshift.*'))
        self.assertEqual([p.read_text() for p in copies], ['profile { time = 7:00 }\n'])
        self.assertEqual(conf.read_text(), 'changed\n')

    def test_the_index_of_the_place_list_goes_with_the_program(self):
        # IMP-01: the index lies in the cache folder now; it is made from the shipped lists, so it goes even
        # without --purge.
        self.install()
        index = self.home / '.cache/sunshift/places/index-0123456789ab.sqlite'
        index.parent.mkdir(parents=True)
        index.write_bytes(b'x')
        self.uninstall()
        self.assertFalse((self.home / '.cache/sunshift').exists())


class PluginRoute(InstallCase):
    """`omarchy plugin add` clones the whole repository to plugins/passport0819.sunshift; the panel's button runs its install.sh."""

    def add_plugin(self):
        self.clone = self.config / 'omarchy/plugins/passport0819.sunshift'
        shutil.copytree(self.src, self.clone)
        git = ['git', '-C', str(self.clone), '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false']
        # As `git clone` leaves it: an origin, and its branch as the one this copy follows.
        for args in (['init', '-q', '-b', 'main'], ['add', '-A'], ['commit', '-qm', 'clone'],
                     ['remote', 'add', 'origin', str(self.src)], ['update-ref', 'refs/remotes/origin/main', 'HEAD'],
                     ['branch', '-q', '--set-upstream-to=origin/main']):
            subprocess.run(git + args, check=True, capture_output=True, env=self.environment)
        self.git = git

    def run_in(self, script, *args, **env):
        done = subprocess.run([str(script), *args], env=self.environment | env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout.strip()

    def check(self):
        return self.run_in(self.clone / 'installer/panel-check.sh')

    def set_up(self, **env):
        self.run_in(self.clone / 'installer/setup.sh', **env)
        return (self.home / '.local/state/sunshift/setup.log').read_text()

    def bar(self):
        return [e['id'] for e in json.loads(self.shell.read_text())['bar']['center']]

    def test_set_up_from_the_panel_replaces_omarchys_night_light(self):
        self.add_plugin()
        self.assertEqual(self.check(), 'setup')
        log = self.set_up()
        self.assertTrue(log.endswith('exit 0\n'), log)
        self.assertIn('--unit=sunshift-setup', (self.home / 'systemd-run.log').read_text())
        self.assertIn('--setenv=WAYLAND_DISPLAY', (self.home / 'systemd-run.log').read_text())
        self.assertEqual(self.check(), '')
        # The same place as on the install.sh route, and only one icon.
        self.assertEqual(self.bar(), ['omarchy.indicators', 'passport0819.sunshift', 'omarchy.clock'])
        self.assertFalse((self.config / 'omarchy/plugins/sunshift.panel').exists())
        self.assertNotIn('NightLight', self.indicators())
        self.assertTrue((self.data / 'omarchy-bin/omarchy-toggle-nightlight').exists())
        self.assertIn('managed by Sunshift', (self.config / 'hypr/hyprsunset.conf').read_text())
        self.assertIn('enable sunshift.service', (self.home / 'systemctl.log').read_text())
        # Nothing written into the clone, or the next `omarchy plugin update` could not fast-forward.
        self.assertEqual(subprocess.run(self.git + ['status', '--porcelain', '--ignored'], capture_output=True, text=True).stdout, '')

    def test_an_earlier_install_sh_panel_gives_way(self):
        self.install()
        self.add_plugin()
        self.assertEqual(self.check(), 'twice')
        self.assertIn('exit 0', self.set_up())
        self.assertEqual(self.bar(), ['omarchy.indicators', 'passport0819.sunshift', 'omarchy.clock'])
        self.assertFalse((self.config / 'omarchy/plugins/sunshift.panel').exists())
        self.assertEqual(self.check(), '')

    def test_install_sh_from_elsewhere_adds_no_second_panel(self):
        self.add_plugin()
        self.install()
        self.assertEqual(self.bar(), ['omarchy.indicators', 'passport0819.sunshift', 'omarchy.clock'])
        self.assertFalse((self.config / 'omarchy/plugins/sunshift.panel').exists())

    def test_plugin_update_asks_for_the_setup_and_keeps_the_settings(self):
        settings = self.config / 'sunshift/config.json'
        settings.parent.mkdir()
        settings.write_text('{"night": 3000}')
        self.add_plugin()
        self.set_up()
        (self.clone / 'share/VERSION').write_text('9.9.9\n')  # what `omarchy plugin update` brings
        self.assertEqual(self.check(), 'update')
        self.assertIn('exit 0', self.set_up())
        self.assertEqual(self.check(), '')
        self.assertEqual((self.data / 'VERSION').read_text(), '9.9.9\n')
        self.assertEqual(settings.read_text(), '{"night": 3000}')

    def test_a_failed_setup_says_so(self):
        self.add_plugin()
        environment = {k: v for k, v in self.environment.items() if k != 'WAYLAND_DISPLAY'}
        subprocess.run([str(self.clone / 'installer/setup.sh')], env=environment, capture_output=True, timeout=60)
        self.assertRegex((self.home / '.local/state/sunshift/setup.log').read_text(), r'exit [1-9]\d*\n$')
        self.assertEqual(self.check(), 'failed')

    def test_a_failed_setup_after_the_files_were_copied_still_says_so(self):
        # F-001 of the 1.8.1 audit: everything is in place but the service did not start, so setup.log ends in an error.
        self.add_plugin()
        self.set_up()
        self.assertEqual(self.check(), '')
        log = self.home / '.local/state/sunshift/setup.log'
        log.write_text('Starting the service\nexit 1\n')
        os.utime(log, (time.time() + 5, time.time() + 5))
        self.assertEqual(self.check(), 'failed')
        # A newer successful log clears it, and so does an older log (the install is newer than the failure).
        log.write_text('exit 0\n')
        self.assertEqual(self.check(), '')
        log.write_text('exit 1\n')
        os.utime(log, (1, 1))
        self.assertEqual(self.check(), '')

    def test_a_set_up_turned_away_during_an_install_leaves_no_failure(self):
        # Carbon on 1.9.2 (I-001): Set up clicked while ./install.sh ran in a terminal is turned away and logs "exit 1"
        # after the version file was written, but before that install ended well. The end of an install counts.
        self.add_plugin()
        self.set_up()
        state, now = self.home / '.local/state/sunshift', time.time()
        (state / 'setup.log').write_text('Another install is running.\nexit 1\n')
        os.utime(self.data / 'VERSION', (now - 20, now - 20))
        os.utime(state / 'setup.log', (now - 10, now - 10))
        os.utime(state / 'installed', (now, now))
        self.assertEqual(self.check(), '')

    def test_a_setup_cut_off_halfway_is_offered_again(self):
        # Review of 1.9.2 (F-007): after a power cut in the middle of Set up the version and the unit were in place and
        # setup.log had no last line, so the panel offered nothing. Only a finished install.sh counts.
        self.add_plugin()
        self.set_up()
        self.assertEqual(self.check(), '')
        hyprctl = self.tmp / 'tools/hyprctl'
        working = hyprctl.read_text()
        hyprctl.write_text('#!/bin/bash\nkill -9 $PPID\n')  # install.sh stops dead after the service step
        log = self.set_up()
        hyprctl.write_text(working)
        self.assertIn('Starting the Sunshift service', log)
        (self.home / '.local/state/sunshift/setup.log').write_text(log.rsplit('exit', 1)[0])  # the line never written
        self.assertEqual(self.check(), 'setup')
        self.assertIn('exit 0', self.set_up())
        self.assertEqual(self.check(), '')

    def test_an_old_failure_is_forgotten_after_a_good_install(self):
        # Antigravity F-004: setup.log still ends in "exit 1" after install.sh succeeded in a terminal.
        self.add_plugin()
        log = self.home / '.local/state/sunshift/setup.log'
        log.parent.mkdir(parents=True)
        log.write_text('exit 1\n')
        os.utime(log, (1, 1))
        self.assertEqual(self.check(), 'setup')
        os.utime(log, None)
        self.assertEqual(self.check(), 'failed')
        self.run_in(self.clone / 'install.sh')
        os.utime(log, (1, 1))
        (self.clone / 'share/VERSION').write_text('9.9.9\n')
        self.assertEqual(self.check(), 'update')

    def test_paths_are_not_expanded_by_systemd(self):
        # Antigravity F-005: systemd would read $NAME and % in the paths of the command.
        self.add_plugin()
        self.set_up()
        self.assertIn('--expand-environment=no', (self.home / 'systemd-run.log').read_text())

    def test_uninstall_does_not_ask_for_a_panel_that_was_never_there(self):
        # Antigravity F-001: Omarchy refuses to disable an unknown plugin, and the bar steps would wait a minute.
        self.add_plugin()
        self.set_up()
        (self.home / 'omarchy.log').unlink()
        self.run_in(self.data / 'uninstall.sh')
        self.assertNotIn('plugin disable sunshift.panel', (self.home / 'omarchy.log').read_text())
        self.assertFalse((self.home / '.local/state/sunshift').exists())

    def test_a_running_setup_says_so(self):
        self.add_plugin()
        tools = Path(self.environment['PATH'].split(':')[0])
        (tools / 'systemctl').write_text('#!/bin/bash\nexit 0\n')
        self.assertEqual(self.check(), 'running')

    def as_jq_writes_it(self):
        layout = json.loads(self.shell.read_text())
        layout['bar']['center'][0]['items'] = DEFAULTS
        self.shell.write_text(json.dumps(layout, indent=2) + '\n')

    def test_removed_with_omarchy_then_the_program_folder_takes_the_rest(self):
        self.as_jq_writes_it()
        before = self.files()
        self.add_plugin()
        self.set_up()
        shutil.rmtree(self.clone)  # omarchy plugin remove passport0819.sunshift
        self.run_in(self.data / 'uninstall.sh', '--purge')
        self.assertEqual(self.files(), before)
        log = (self.home / 'systemctl.log').read_text()
        self.assertLess(log.index('--user stop sunshift.service'), log.index('--user disable sunshift.service'))

    def test_uninstall_from_the_clone_takes_everything(self):
        self.as_jq_writes_it()
        before = self.files()
        self.add_plugin()
        self.set_up()
        self.run_in(self.clone / 'uninstall.sh', '--purge')
        self.assertFalse(self.clone.exists())
        self.assertEqual(self.files(), before)

    def test_a_clone_with_changes_of_the_users_own_stays(self):
        # Carbon on 1.9.2 (F-001): uninstall.sh deleted the plugin folder whatever was in it; Omarchy's own update
        # and remove look first.
        # Carbon again (F-002): a commit on a branch of their own, on no branch, on a branch not checked out, or work
        # put away with `git stash` was not seen, because only the followed branch was compared.
        after = dict(commit=[['commit', '-qam', 'mine']],
                     branch=[['checkout', '-q', '-b', 'mine'], ['commit', '-qam', 'mine']],
                     detached=[['checkout', '-q', '--detach'], ['commit', '-qam', 'mine']],
                     elsewhere=[['checkout', '-q', '-b', 'mine'], ['commit', '-qam', 'mine'], ['checkout', '-q', 'main']],
                     stash=[['stash', '-q']],
                     # Fable on 1.9.2: an edit git was told to overlook, so `omarchy plugin update` keeps running.
                     overlooked=[['update-index', '--skip-worktree', 'Panel.qml']],
                     assumed=[['update-index', '--assume-unchanged', 'Panel.qml']],
                     unknown=[['update-ref', '-d', 'refs/remotes/origin/main']])
        for change in ('edited', 'new file', 'ignored file', 'file among the leftovers', *after):
            with self.subTest(change=change):
                self.add_plugin()
                self.set_up()
                if change == 'new file':
                    (self.clone / 'my notes.txt').write_text('mine\n')
                elif change == 'ignored file':
                    # Codex on 1.9.2 (F-001): a file git ignores, such as a config.json of their own, went with the folder.
                    (self.clone / 'config.json').write_text('{}\n')
                elif change == 'file among the leftovers':
                    # Codex again: git names an ignored folder only as a whole, so a file of their own in __pycache__ hid.
                    (self.clone / 'share/__pycache__').mkdir(parents=True, exist_ok=True)
                    (self.clone / 'share/__pycache__/notes.txt').write_text('mine\n')
                elif change != 'unknown':
                    (self.clone / 'Panel.qml').write_text((self.clone / 'Panel.qml').read_text() + '// mine\n')
                for args in after.get(change, []):
                    subprocess.run(self.git + args, check=True, capture_output=True, env=self.environment)
                out = self.run_in(self.data / 'uninstall.sh')
                self.assertIn('changes of your own', out)
                self.assertTrue((self.clone / 'Panel.qml').exists())
                self.assertNotIn('passport0819.sunshift', self.bar())
                self.assertFalse(self.data.exists())
                shutil.rmtree(self.clone)

    def test_a_clone_updated_by_omarchy_goes_too(self):
        # `omarchy plugin update` fetches origin's HEAD and fast-forwards to it; the branch this copy follows stays
        # where it was, so the update itself looked like commits of the user's own and the folder stayed (E-1).
        self.add_plugin()
        self.set_up()
        (self.clone / 'CHANGELOG.md').write_text((self.clone / 'CHANGELOG.md').read_text() + '\nnewer\n')
        subprocess.run(self.git + ['commit', '-qam', 'upstream'], check=True, capture_output=True, env=self.environment)
        head = subprocess.run(self.git + ['rev-parse', 'HEAD'], check=True, capture_output=True, text=True, env=self.environment).stdout.strip()
        (self.clone / '.git/FETCH_HEAD').write_text(f"{head}\t\tbranch 'main' of {self.src}\n")  # as git fetch writes it
        (self.clone / 'share/__pycache__').mkdir(parents=True, exist_ok=True)  # Python's own leftovers are not the user's
        (self.clone / 'share/__pycache__/solar.cpython-314.pyc').write_bytes(b'')
        out = self.run_in(self.data / 'uninstall.sh')
        self.assertNotIn('changes of your own', out)
        self.assertFalse(self.clone.exists())

    def test_the_way_back_is_installed_on_the_install_sh_route_too(self):
        self.as_jq_writes_it()
        before = self.files()
        self.install()
        self.run_in(self.data / 'uninstall.sh', '--purge')
        self.assertEqual(self.files(), before)


class _Recorder:
    """Keeps what one test reports, to hand it on to the real result later, in order."""

    def __init__(self):
        self.calls, self.shouldStop, self.failfast, self.buffer = [], False, False, False
        self.tb_locals = False

    def __getattr__(self, name):
        if not name.startswith(('start', 'stop', 'add')):
            raise AttributeError(name)
        return lambda *args: self.calls.append((name, args))


class _SideBySide(unittest.TestSuite):
    """Runs the install tests side by side: each has a home of its own and the time goes into waiting for the
    scripts (P9). What each test reports is handed on in the usual order, so the output looks as always."""

    def run(self, result, debug=False):
        from concurrent.futures import ThreadPoolExecutor
        tests = list(self)

        def one(test):
            recorder = _Recorder()
            test(recorder)
            return recorder

        with ThreadPoolExecutor(min(len(tests), os.cpu_count() or 2) or 1) as pool:
            for recorder in pool.map(one, tests):
                if result.shouldStop:
                    break
                for name, args in recorder.calls:
                    getattr(result, name)(*args)
        return result


def load_tests(loader, standard, pattern):
    """`python3 -m unittest test_install` and discovery run the tests side by side. Naming one class or test
    (as `tests/run.sh --parallel` does) runs it the usual way."""
    flat = []

    def collect(suite):
        for test in suite:
            collect(test) if isinstance(test, unittest.TestSuite) else flat.append(test)
    collect(standard)
    for test in flat:
        # Shared set-ups would be skipped here: the classes must not have any.
        if type(test).setUpClass.__func__ is not unittest.TestCase.setUpClass.__func__:
            raise TypeError(f'{type(test).__name__}.setUpClass does not run side by side')
    return _SideBySide(flat)


if __name__ == '__main__':
    unittest.main()
