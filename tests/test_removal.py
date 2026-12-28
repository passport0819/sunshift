"""`omarchy plugin remove` takes Sunshift's changes outside its own folders with it (share/removal.py): the optional
Super + brightness keys, and Omarchy's night-light icon when Sunshift took it out. Run as the bar runs it: a copy of
the few files it needs is kept in Sunshift's state folder when the bar's service starts, and that copy runs when the
service ends, also after the plugin's folder is gone."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

from common import PYTHON_ENV, ROOT, TempCase, library, run_node
import keys

SERVICE = (ROOT / 'Service.qml').read_text()
MAIN = 'require("default.hypr.omarchy")\n-- mine\n'
ITEMS = ['PasswordlessSudo', 'ScreenRecording', 'Dnd', 'StayAwake']


class Removal(TempCase):
    def setUp(self):
        super().setUp()
        # The plugin as installed: a folder of its own with its manifest, here a copy of the files that matter.
        self.plugin = self.tmp / 'plugins/passport0819.sunshift'
        for name in ('manifest.json', 'share/removal.py', 'share/keys.py', 'share/indicator.py', 'share/lualines.py'):
            (self.plugin / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, self.plugin / name)
        self.run_dir = self.tmp / 'run'
        self.run_dir.mkdir(mode=0o700)
        self.config = self.tmp / 'xdg-config'
        self.hypr = self.config / 'hypr'
        self.hypr.mkdir(parents=True)
        self.main = self.hypr / 'hyprland.lua'
        self.keys = self.hypr / keys.FILE
        self.shell = self.config / 'omarchy/shell.json'
        self.shell.parent.mkdir(parents=True)
        self.memory = self.tmp / 'xdg-state/sunshift/indicator.json'
        self.state = self.tmp / 'xdg-state/sunshift'
        self.memory.parent.mkdir(parents=True)
        self.omarchy = self.tmp / 'omarchy'
        (self.omarchy / 'shell/plugins/bar/widgets').mkdir(parents=True)
        (self.omarchy / 'shell/plugins/bar/widgets/Indicators.qml').write_text(
            'Item {\n  readonly property var defaultIndicatorEntries: [ "Dnd", "NightLight" ]\n}\n')
        fake = self.tmp / 'removal-bin'
        fake.mkdir()
        (fake / 'hyprctl').write_text(f'#!/bin/bash\necho "$*" >> "{self.tmp}/hyprctl-calls"\n'
                                      '[[ $1 == configerrors ]] && echo "no errors"\nexit 0\n')
        # Omarchy's `omarchy bar set`, writing into the bar file as the bar does.
        (fake / 'omarchy').write_text(f'''#!/bin/bash
[[ "$1 $2 $3 $4 $6" == "bar set omarchy.indicators items --json" ]] || exit 2
jq --argjson v "$5" '(.. | objects | select(.id? == "omarchy.indicators")) |= (.items = $v)' "{self.shell}" > "{self.shell}.new" &&
  mv "{self.shell}.new" "{self.shell}"
''')
        # In front of the real one, which would show up on the desktop of whoever runs the tests.
        (fake / 'notify-send').write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" >> "{self.tmp}/notified"\n')
        for tool in ('hyprctl', 'omarchy', 'notify-send'):
            (fake / tool).chmod(0o755)
        self.environment = dict(PATH=f'{fake}:/usr/bin:/bin', HOME=str(self.tmp), XDG_CONFIG_HOME=str(self.config),
                                XDG_STATE_HOME=str(self.tmp / 'xdg-state'), XDG_RUNTIME_DIR=str(self.run_dir),
                                OMARCHY_PATH=str(self.omarchy), SUNSHIFT_REMOVAL_WAIT='5', SUNSHIFT_BAR_PATIENCE='5',
                                **PYTHON_ENV)

    def with_keys(self):
        self.main.write_text(MAIN + '\n' + keys.LINE + '\n')
        self.keys.write_text(keys.KEYS)

    def hidden_by_sunshift(self):
        self.shell.write_text(json.dumps(dict(bar=dict(layout=dict(right=[dict(id='omarchy.indicators', items=ITEMS)])))))
        self.memory.write_text(json.dumps(dict(entry='NightLight', index=2)))

    def items(self):
        return json.loads(self.shell.read_text())['bar']['layout']['right'][0]['items']

    def keep(self):
        """What the service does when it starts: the copy goes to the plugin's state folder."""
        env = {k: v for k, v in self.environment.items() if k not in ('PYTHONDONTWRITEBYTECODE', 'PYTHONPYCACHEPREFIX')}
        done = subprocess.run([sys.executable, '-P', str(self.plugin / 'share/removal.py'), '--keep'],
                              env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        # `omarchy plugin update` and `remove` find the folder as git made it (share/run.py; second look, running-2).
        self.assertEqual(list(self.plugin.rglob('__pycache__')), [])
        return self.state / 'removal'

    def end(self, remove, code=0):
        """What the service does when it ends: start the copy with the plugin's folder; then the folder goes, as
        `omarchy plugin remove` deletes it right after switching the plugin off, or stays."""
        copy = self.keep()
        process = subprocess.Popen([sys.executable, '-P', str(copy / 'share/removal.py'), '--after'],
                                   env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        if remove:
            shutil.rmtree(self.plugin)
        out, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, code, err)
        return out

    def test_the_copy_holds_what_tidying_up_needs(self):
        copy = self.keep()
        self.assertEqual(sorted(str(p.relative_to(copy)) for p in copy.rglob('*') if p.is_file()),
                         ['plugin', 'share/indicator.py', 'share/keys.py', 'share/lualines.py', 'share/removal.py'])
        self.assertEqual((copy / 'plugin').read_text(), f'{self.plugin}\n')
        self.assertEqual((copy / 'share/keys.py').read_bytes(), (ROOT / 'share/keys.py').read_bytes())
        # Kept again at the next start: replaced.
        (copy / 'share/keys.py').write_text('old')
        self.keep()
        self.assertEqual((copy / 'share/keys.py').read_bytes(), (ROOT / 'share/keys.py').read_bytes())
        self.assertEqual([p.name for p in self.state.iterdir() if not p.name.startswith('.')], ['removal'])

    def test_old_folders_with_unrelated_contents_are_left_alone(self):
        old = self.keep().resolve()
        unrelated = self.state / '.removal-notes'
        similar = self.state / '.removal-abcdefgh'  # the name of a copy, but none
        for folder in (old, unrelated, similar):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'notes.txt').write_text('keep this')
            os.utime(folder, (1, 1))
        self.keep()
        for folder in (old, unrelated, similar):
            with self.subTest(folder=folder.name):
                self.assertEqual((folder / 'notes.txt').read_text(), 'keep this')

    def test_old_copies_go_whole_also_after_they_ran_and_when_a_start_was_cut_off(self):
        # Every restart of the bar runs --after from the copy, and Python leaves its compiled files there, under
        # PYTHONOPTIMIZE with another name. A copy that stays because of them would stay at every restart.
        self.keep()
        env = {k: v for k, v in self.environment.items() if k not in ('PYTHONDONTWRITEBYTECODE', 'PYTHONPYCACHEPREFIX')} | dict(SUNSHIFT_REMOVAL_WAIT='0')
        for optimize in ('', '1'):
            subprocess.run([sys.executable, '-P', str(self.state / 'removal/share/removal.py'), '--after'],
                           env=env | dict(PYTHONOPTIMIZE=optimize), check=True, timeout=30)
        used = (self.state / 'removal').resolve()
        self.assertGreater(len(list(used.rglob('*.pyc'))), 3)
        cut_off, empty = self.state / '.removal-cutoff_1', self.state / '.removal-empty__1'
        (cut_off / 'share').mkdir(parents=True)
        (cut_off / 'share/removal.py').write_text('half')
        empty.mkdir()
        similar = self.state / '.removal-notes'  # not a name that keep() gives: somebody else's, also when empty
        similar.mkdir()
        for folder in (used, cut_off, empty, similar):
            os.utime(folder, (1, 1))
        self.keep()
        self.assertEqual([f.name for f in (used, cut_off, empty, similar) if f.exists()], ['.removal-notes'])

    def test_a_regular_file_is_not_replaced_by_the_cleanup_link(self):
        target = self.state / 'removal'
        target.write_text('keep this')
        done = subprocess.run([sys.executable, '-P', str(self.plugin / 'share/removal.py'), '--keep'],
                              env=self.environment, capture_output=True, timeout=30)
        self.assertNotEqual(done.returncode, 0)
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_text(), 'keep this')

    def test_a_whole_copy_is_there_at_every_moment(self):
        # Codex re-audit (GPT-6.3 Astra) 15.12., F-017: replacing the copy moved the old one away before the new one
        # was in place, so the command at the end could find nothing. Now each copy has a folder of its own and the
        # name points to the newest at once (a link replaced in one step); copies older than a minute go.
        copy = self.keep()
        self.assertTrue(copy.is_symlink())
        missing = []
        done = threading.Event()

        def look():
            while not done.is_set():
                if not ((copy / 'share/removal.py').is_file() and (copy / 'plugin').is_file()):
                    missing.append(time.monotonic())
        watcher = threading.Thread(target=look)
        watcher.start()
        try:
            for _ in range(6):
                self.keep()
        finally:
            done.set()
            watcher.join()
        self.assertEqual(missing, [])
        folder = self.state
        for old in folder.iterdir():
            if old.is_dir() and not old.is_symlink():
                os.utime(old, (time.time() - 120, time.time() - 120))
        self.keep()
        self.assertEqual(len([p for p in folder.iterdir() if p.is_dir() and not p.is_symlink()]), 1)
        self.assertEqual((copy / 'share/keys.py').read_bytes(), (ROOT / 'share/keys.py').read_bytes())

    def test_the_copy_lives_in_sunshifts_state_folder(self):
        # Codex re-audit 15.12., F-017 (rest): in the session's runtime folder the copy was gone after every restart
        # of the computer until the service kept it again. In Sunshift's own state folder it stays; it is missing
        # only before the very first start, when Sunshift has changed nothing to tidy up.
        copy = self.keep()
        self.assertEqual(copy, self.state / 'removal')
        self.assertTrue(copy.is_symlink())
        self.assertIn('readonly property var removalCommand: Logic.removalCommand(root.stateDir)', SERVICE)

    def helper(self, copy, **env):
        """The command at the end, started from the copy; it notes in a file of the test what it has done (final
        review of 2.1, update-4: the tests slept half a second and hoped it had started by then)."""
        trace = self.tmp / 'trace'
        process = subprocess.Popen([sys.executable, '-P', str(copy / 'share/removal.py'), '--after'],
                                   env=self.environment | dict(SUNSHIFT_REMOVAL_TRACE=str(trace), **env),
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return process, trace

    @staticmethod
    def noted(trace, event, seconds=30):
        """The line the helper noted for event, once it is there."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            lines = trace.read_text().splitlines() if trace.exists() else []
            found = [line for line in lines if line.split(' ')[0] == event]
            if found:
                return found[0]
            threading.Event().wait(.02)
        raise AssertionError(f'the helper did not note {event!r}')

    def test_nothing_is_tidied_once_a_new_service_started(self):
        # F-016 (rest): a folder gone for a while and back, as a reinstall by hand: the new service keeps a copy of
        # its own, and the waiting command of the old one then changes nothing, also after the folder went.
        self.with_keys()
        self.hidden_by_sunshift()
        copy = self.keep()
        before = os.readlink(self.state / 'removal')
        process, trace = self.helper(copy)
        self.assertEqual(self.noted(trace, 'read'), f'read {before}')  # it knows the copy of its own service
        self.keep()  # the next service started
        self.assertNotEqual(os.readlink(self.state / 'removal'), before)
        shutil.rmtree(self.plugin)
        out, err = process.communicate(timeout=60)
        self.assertEqual((process.returncode, out), (0, ''), err)
        self.assertIn(keys.LINE, self.main.read_text())
        self.assertEqual(self.items(), ITEMS)

    def test_a_folder_gone_for_more_than_a_second_and_back_is_no_removal(self):
        # Back before the helper looks again: no removal. Its second look comes SUNSHIFT_REMOVAL_SURE seconds after it
        # saw the folder gone, here 4 instead of 2, and the folder comes back as soon as it saw it gone.
        self.with_keys()
        copy = self.keep()
        process, trace = self.helper(copy, SUNSHIFT_REMOVAL_SURE='4')
        self.noted(trace, 'read')
        aside = self.tmp / 'aside'
        self.plugin.rename(aside)
        self.noted(trace, 'gone')
        aside.rename(self.plugin)
        out, err = process.communicate(timeout=60)
        self.assertEqual((process.returncode, out), (0, ''), err)
        self.assertIn(keys.LINE, self.main.read_text())
        self.assertEqual(trace.read_text().splitlines()[1:], ['gone', 'back'])

    def test_remove_takes_the_keys_out_and_shows_the_icon_again(self):
        self.with_keys()
        self.hidden_by_sunshift()
        self.end(remove=True)
        self.assertEqual(self.main.read_text().rstrip('\n'), MAIN.rstrip('\n'))
        self.assertFalse(self.keys.exists())
        self.assertIn('reload', (self.tmp / 'hyprctl-calls').read_text().split())
        self.assertEqual(self.items(), ['PasswordlessSudo', 'ScreenRecording', 'NightLight', 'Dnd', 'StayAwake'])
        self.assertFalse(self.memory.exists())
        self.assertFalse((self.tmp / 'notified').exists())  # nothing left to do by hand, so nothing is said

    def test_the_state_deleted_right_after_the_plugin_does_not_stop_the_tidying(self):
        # promises-3: DETAILS gives both commands, and pasted together the second one deletes the copy's name and the
        # icon's place while the helper still waits. A new service would have made a link of its own.
        self.with_keys()
        self.hidden_by_sunshift()
        process, trace = self.helper(self.keep())
        self.noted(trace, 'read')
        shutil.rmtree(self.plugin)
        self.noted(trace, 'gone')
        shutil.rmtree(self.state)
        out, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0, err)
        self.assertEqual(self.main.read_text().rstrip('\n'), MAIN.rstrip('\n'))
        self.assertFalse(self.keys.exists())
        self.assertEqual(self.items(), ['PasswordlessSudo', 'ScreenRecording', 'NightLight', 'Dnd', 'StayAwake'])
        self.assertFalse(self.state.exists())  # deleted by the user, so not made again

    @unittest.skipIf(os.geteuid() == 0, 'root may write into any folder')
    def test_a_step_that_fails_is_said_on_the_desktop_with_what_to_do_by_hand(self):
        # files-7: nobody reads the output of a command the bar started and forgot.
        self.with_keys()
        self.hidden_by_sunshift()
        self.hypr.chmod(0o500)
        self.addCleanup(self.hypr.chmod, 0o700)
        out = self.end(remove=True, code=1)
        self.assertIn('Permission denied', json.loads(out)['keys']['error'])
        self.assertIn(keys.LINE, self.main.read_text())
        self.assertIn('NightLight', self.items())  # the other step was done
        said = (self.tmp / 'notified').read_text()
        self.assertIn(f"Take Sunshift's lines out of {self.keys}. If none of your own are left in it, delete it, and the line with hypr.sunshift_keys in {self.main}", said)
        self.assertIn(str(self.keys), said)
        self.assertNotIn('NightLight', said)

    def test_an_icon_that_could_not_be_brought_back_is_said_on_the_desktop(self):
        self.hidden_by_sunshift()
        (self.tmp / 'removal-bin/omarchy').write_text('#!/bin/sh\nexit 1\n')
        self.environment['SUNSHIFT_BAR_PATIENCE'] = '0'
        self.end(remove=True, code=1)
        said = (self.tmp / 'notified').read_text()
        self.assertIn(f'add "NightLight" to the items of omarchy.indicators in {self.shell}', said)
        self.assertNotIn('sunshift_keys', said)

    def test_a_linked_install_is_removed_when_its_link_goes(self):
        # Installed as a link to a checkout (`omarchy plugin remove` then only unlinks it): the link is what counts,
        # not the checkout it points to, which stays.
        checkout = self.tmp / 'checkout'
        self.plugin.rename(checkout)
        self.plugin.symlink_to(checkout)
        self.with_keys()
        copy = self.keep()
        self.assertEqual((copy / 'plugin').read_text(), f'{self.plugin}\n')
        process = subprocess.Popen([sys.executable, '-P', str(copy / 'share/removal.py'), '--after'],
                                   env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.plugin.unlink()
        out, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 0, err)
        self.assertFalse(self.keys.exists())
        self.assertTrue(checkout.is_dir())

    def test_lines_of_the_users_own_stay(self):
        self.main.write_text(MAIN + '\n' + keys.LINE + '\n')
        mine = 'o.bind("SUPER + F1", "mine", "omarchy-shell passport0819.sunshift profile reading")'
        self.keys.write_text(keys.KEYS + mine + '\n')
        self.end(remove=True)
        self.assertIn(mine, self.keys.read_text())
        self.assertFalse(any(line in self.keys.read_text() for line in keys.SHORTCUTS))

    def test_an_icon_the_user_hid_stays_hidden(self):
        # Hidden in Omarchy, not by Sunshift: nothing remembered, so not Sunshift's to bring back.
        self.shell.write_text(json.dumps(dict(bar=dict(layout=dict(right=[dict(id='omarchy.indicators', items=ITEMS)])))))
        self.main.write_text(MAIN)
        self.end(remove=True)
        self.assertEqual(self.items(), ITEMS)
        self.assertEqual(self.main.read_text(), MAIN)
        self.assertFalse((self.tmp / 'hyprctl-calls').exists())

    def test_an_icon_the_user_put_back_and_hid_again_stays_hidden(self):
        # files-5: hidden with Sunshift's button, put back in Omarchy's settings, hidden there again. The next start of
        # the service sees it shown and forgets that Sunshift hid it once, also when the panel is never opened.
        self.hidden_by_sunshift()
        os.utime(self.memory, (1, 1))
        self.keep()
        self.assertTrue(self.memory.exists())  # still hidden by Sunshift
        bar = json.loads(self.shell.read_text())
        bar['bar']['layout']['right'][0]['items'] = ['NightLight', *ITEMS]
        self.shell.write_text(json.dumps(bar))
        self.keep()
        self.assertFalse(self.memory.exists())
        bar['bar']['layout']['right'][0]['items'] = ITEMS
        self.shell.write_text(json.dumps(bar))
        self.end(remove=True)
        self.assertEqual(self.items(), ITEMS)

    def launch(self, on_wait=':'):
        if not shutil.which('node'):
            self.skipTest('node is needed for the service command')
        args = json.dumps([str(self.state)])
        cmd = run_node(library('ServiceLogic.js', 'Logic') +
                       f'console.log(JSON.stringify(Logic.removalCommand(...{args})))')
        pause = self.tmp / 'removal-bin/sleep'
        pause.write_text('#!/bin/sh\necho wait >> "$HOME/waits"\n' + on_wait + '\n')
        pause.chmod(0o755)
        env = dict(self.environment, SUNSHIFT_REMOVAL_WAIT='0', SUNSHIFT_REMOVAL_SURE='0')
        done = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_first_copy_can_arrive_after_the_service_ends(self):
        self.with_keys()
        self.keep().rename(self.state / 'ready')
        self.plugin.rename(self.tmp / 'removed')
        self.launch('mv "$XDG_STATE_HOME/sunshift/ready" "$XDG_STATE_HOME/sunshift/removal"')
        self.assertEqual((self.tmp / 'waits').read_text().splitlines(), ['wait'])
        self.assertFalse(self.keys.exists())
        self.assertEqual(self.main.read_text(), MAIN)

    def test_without_a_copy_nothing_happens(self):
        self.with_keys()
        self.launch()
        self.assertEqual(len((self.tmp / 'waits').read_text().splitlines()), 20)
        self.assertIn(keys.LINE, self.main.read_text())

    def test_the_service_does_not_run_an_unrelated_helper(self):
        elsewhere = self.tmp / 'elsewhere'
        (elsewhere / 'share').mkdir(parents=True)
        (elsewhere / 'plugin').write_text(str(self.plugin) + '\n')
        (elsewhere / 'share/removal.py').write_text('raise SystemExit(43)')
        (self.state / 'removal').symlink_to(elsewhere)
        self.launch()
        self.assertEqual((self.state / 'removal').resolve(), elsewhere)

    def test_the_service_starts_nothing_but_its_own_copies(self):
        # External review 22.12., F-006 (F-418): `?` in a shell pattern also stands for `/`.
        (self.state / '.removal-a').mkdir()
        for place, link in ((self.state.parent, '.removal-a/../../'), (self.state / 'other', 'other')):
            with self.subTest(link):
                (place / 'share').mkdir(parents=True)
                (place / 'share/removal.py').write_text(f'open({str(self.tmp / "ran")!r}, "w")')
                (self.state / 'removal').unlink(missing_ok=True)
                (self.state / 'removal').symlink_to(link)
                self.launch()
                self.assertFalse((self.tmp / 'ran').exists())

    def test_the_previous_copy_cannot_act_for_a_new_service(self):
        self.with_keys()
        previous = self.keep().resolve()
        self.keep()
        self.plugin.rename(self.tmp / 'removed')
        subprocess.run([sys.executable, '-P', str(previous / 'share/removal.py'), '--after'],
                       env=dict(self.environment, SUNSHIFT_REMOVAL_SURE='0'), check=True, timeout=10)
        self.assertIn(keys.LINE, self.main.read_text())
        self.assertTrue(self.keys.exists())

    def test_a_copy_that_an_earlier_version_kept_goes_too(self):
        # 2.2 to 2.4 kept migration/menu.py in the place of share/lualines.py.
        old = self.keep().resolve()
        (old / 'migration/__pycache__').mkdir(parents=True)
        (old / 'share/lualines.py').rename(old / 'migration/menu.py')
        (old / 'migration/__pycache__/menu.cpython-314.pyc').write_text('')
        os.utime(old, (1, 1))
        self.keep()
        self.assertFalse(old.exists())

    def test_cleanup_never_descends_into_a_linked_directory(self):
        old = self.keep().resolve()
        elsewhere = self.tmp / 'elsewhere'
        (old / 'migration').mkdir()  # as in a copy that 2.2 to 2.4 kept
        (old / 'migration/menu.py').write_text('')
        (old / 'migration').rename(elsewhere)
        (old / 'migration').symlink_to(elsewhere)
        os.utime(old, (1, 1))
        self.keep()
        self.assertTrue((elsewhere / 'menu.py').exists())
        self.assertTrue((old / 'migration').is_symlink())
        self.assertTrue((old / 'share/removal.py').exists())  # not only Sunshift's any more: left as it is

    def test_an_old_copy_with_a_link_or_a_folder_of_its_own_stays(self):
        # External review 22.12., F-005 (F-417): a link with the name of a copied file, or an empty folder.
        mine = self.tmp / 'mine'
        mine.write_text('keep this')
        linked, folder, compiled = (self.keep().resolve() for _ in range(3))
        (linked / 'plugin').unlink()
        (linked / 'plugin').symlink_to(mine)
        (folder / 'mine').mkdir()
        (compiled / 'mine/__pycache__').mkdir(parents=True)
        (compiled / 'mine/__pycache__/mine.pyc').write_text('')
        for old in (linked, folder, compiled):
            os.utime(old, (1, 1))
        self.keep()
        self.assertTrue((linked / 'plugin').is_symlink())
        self.assertTrue((folder / 'mine').is_dir())
        self.assertTrue((compiled / 'mine/__pycache__/mine.pyc').exists())

    def test_switched_off_or_restarted_nothing_changes(self):
        self.with_keys()
        self.hidden_by_sunshift()
        started = time.monotonic()
        self.end(remove=False)
        self.assertGreaterEqual(time.monotonic() - started, 4)  # it waited for the folder to go
        self.assertIn(keys.LINE, self.main.read_text())
        self.assertEqual(self.keys.read_text(), keys.KEYS)
        self.assertEqual(self.items(), ITEMS)
        self.assertTrue(self.memory.exists())

    def test_an_update_that_replaces_the_manifest_is_no_removal(self):
        # git replaces a changed manifest.json in an update: for a moment it is not there. Only the folder itself
        # going, and staying gone, is a removal (`omarchy plugin remove` deletes or unlinks the whole folder).
        self.with_keys()
        self.hidden_by_sunshift()
        copy = self.keep()
        process = subprocess.Popen([sys.executable, '-P', str(copy / 'share/removal.py'), '--after'],
                                   env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        manifest = self.plugin / 'manifest.json'
        text = manifest.read_text()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:  # gone for 0.3 s at a time, again and again, as a slow update might
            manifest.unlink()
            time.sleep(.3)
            manifest.write_text(text)
            time.sleep(.05)
        out, err = process.communicate(timeout=60)
        self.assertEqual((process.returncode, out), (0, ''), err)
        self.assertIn(keys.LINE, self.main.read_text())
        self.assertEqual(self.items(), ITEMS)

    def test_a_folder_back_within_a_moment_is_no_removal(self):
        # Gone and back at once (a reinstall by hand, a folder moved aside and back): nothing is tidied. The helper
        # notes when it has started, so the folder goes while it watches (independent grading of 2.1: the test
        # slept half a second and hoped it had started by then).
        self.with_keys()
        copy = self.keep()
        process, trace = self.helper(copy)
        self.noted(trace, 'read')
        aside = self.tmp / 'aside'
        self.plugin.rename(aside)
        aside.rename(self.plugin)  # back at once, well within the seconds it must stay gone
        out, err = process.communicate(timeout=60)
        self.assertEqual((process.returncode, out), (0, ''), err)
        self.assertIn(keys.LINE, self.main.read_text())

    def test_the_service_keeps_the_copy_and_starts_it_at_its_end(self):
        start = SERVICE[SERVICE.index('Component.onCompleted'):SERVICE.index('Component.onDestruction')]
        self.assertIn('["/usr/bin/python3", "-P", root.here + "share/removal.py", "--keep"]', start)
        end = SERVICE[SERVICE.index('Component.onDestruction'):]
        # Before the early return when no process runs: a plugin switched off while paused is removed as well. From
        # the copy, which knows the plugin's folder: nothing of that folder is used at the end.
        tidy = end.index('Quickshell.execDetached(root.removalCommand)')
        self.assertLess(tidy, end.index('if (!daemon.running && !root.coloursLeft) return'))


if __name__ == '__main__':
    unittest.main()
