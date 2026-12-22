"""Tests for what a mutation run (tools/mutation.py, L12 of the 2.1 review, group "migration") found nobody checked in the
update helpers (migration/menu.py, migration/cleanup.py) and in the two files that share their code or their habits
(share/keys.py, share/indicator.py). Each test names the behaviour a user or a file on disk would see."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import unittest
from unittest import mock

from common import ROOT, TempCase
import indicator  # noqa: E402  (common puts the program's folder on the path)
import keys  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def synced_folders(write):
    """The folders whose entry was forced to the disk while write() ran (fsync on a descriptor of a folder), on a system
    that has no O_DIRECTORY flag."""
    folders = []
    real = os.fsync

    def fsync(descriptor):
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            folders.append(descriptor)
        return real(descriptor)
    with mock.patch.object(os, 'O_DIRECTORY', create=True), mock.patch.object(os, 'fsync', fsync):
        del os.O_DIRECTORY
        write()
    return folders


class MenuLines(TempCase):
    def setUp(self):
        super().setUp()
        self.menu = load('menu_migration_under_test', 'migration/menu.py')

    def file(self, text, name='file.lua'):
        path = self.tmp / name
        path.write_text(text)
        return str(path)

    def test_a_file_is_written_beside_the_real_one_under_a_name_that_shows_whose_it_is(self):
        target = self.tmp / 'file.lua'
        seen = []
        real = os.replace

        def replace(source, destination, *args, **options):
            seen.append((Path(source), Path(destination)))
            return real(source, destination, *args, **options)
        with mock.patch.object(os, 'replace', replace):
            self.menu.write(str(target), 'x\n')
        (source, destination), = seen
        self.assertEqual(destination, target)
        self.assertEqual(source.parent, self.tmp)
        self.assertTrue(source.name.startswith('file.lua.') and source.name.endswith('.sunshift-new'), source.name)
        self.assertEqual(target.read_text(), 'x\n')

    def saved_meanwhile(self, path, more):
        """Someone else saves the file while Sunshift's new version is on its way to the disk."""
        real = os.fsync

        def fsync(descriptor):
            if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
                with open(path, 'a') as stream:
                    stream.write(more)
            return real(descriptor)
        return mock.patch.object(os, 'fsync', fsync)

    def test_a_file_saved_by_someone_else_after_it_was_read_is_not_replaced(self):
        # Last audit of 2.2, migration-2: the newer version was overwritten with the older one minus Sunshift's lines.
        for call, text in ((self.menu.unrequire, 'a\nrequire("hypr.sunshift")\n'),
                           (self.menu.remove, '{\n// sunshift:begin\nb\n// sunshift:end\n}\n')):
            with self.subTest(call=call.__name__):
                path = self.file(text)
                with self.saved_meanwhile(path, '-- mine\n'), self.assertRaisesRegex(self.menu.Changed, 'was changed meanwhile'):
                    call(path)
                self.assertEqual(Path(path).read_text(), text + '-- mine\n')
                self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith('file.lua')], ['file.lua'])
                Path(path).write_text(text)
                self.assertEqual(call(path), 0)
                self.assertNotIn('sunshift', Path(path).read_text())

    def test_a_link_that_leads_elsewhere_meanwhile_or_a_file_that_came_or_went_counts_as_changed(self):
        one, two, link = self.tmp / 'one.lua', self.tmp / 'two.lua', self.tmp / 'link.lua'
        one.write_text('a\n')
        two.write_text('a\n')
        link.symlink_to(one)
        real = os.fsync

        def turned(descriptor):
            link.unlink()
            link.symlink_to(two)
            return real(descriptor)
        with mock.patch.object(os, 'fsync', turned), self.assertRaises(self.menu.Changed):
            self.menu.write(str(link), 'b\n', 'a\n')
        self.assertEqual((one.read_text(), two.read_text()), ('a\n', 'a\n'))
        fresh = self.tmp / 'fresh.lua'
        with self.saved_meanwhile(fresh, 'mine\n'), self.assertRaises(self.menu.Changed):
            self.menu.write(str(fresh), 'b\n', '')
        self.assertEqual(fresh.read_text(), 'mine\n')
        with self.assertRaises(self.menu.Changed):
            self.menu.write(str(self.tmp / 'gone.lua'), 'b\n', 'a\n')
        self.assertFalse((self.tmp / 'gone.lua').exists())
        self.menu.write(str(self.tmp / 'gone.lua'), 'b\n', '')
        self.assertEqual((self.tmp / 'gone.lua').read_text(), 'b\n')

    def test_a_row_of_the_users_own_between_the_marks_is_told_from_the_rows_of_1_9(self):
        with mock.patch.dict(os.environ, HOME="/home/it's me", XDG_DATA_HOME='/data'):
            command = """'/home/it'\"'\"'s me/.local/bin/sunshift'"""
            status = '/data/sunshift/omarchy-bin/omarchy-toggle-nightlight'
            # As the menu.py of 1.3 to 1.9.4 wrote them, for an Omarchy with one row and for one with two.
            old = f'''  "trigger.toggle.nightlight": {{"icon": "\\udb81\\udda8", "label": "Sunshift pause / resume", "action": {json.dumps(command + " toggle")}}},\n'''
            new = ''.join(f'''  "trigger.toggle.nightlight-{key}": {{"icon": "{icon}", "label": "{label} Sunshift", "when": ''' +
                          json.dumps(f"""[[ $({status} --status) {test} *'"enabled":true'* ]]""") + f', "action": {json.dumps(command + " toggle")}}},\n'
                          for key, icon, label, test in (('on', r'\udb81\udd94', 'Resume', '!='), ('off', r'\udb81\udda8', 'Pause', '==')))
            begin, end = '{\n  // sunshift:begin (removed by Sunshift uninstall.sh)\n', '  // sunshift:end'
            for rows in (old, new, new.splitlines(True)[1], '\n' + new.replace('\n', '\r\n')):
                for closing in (end + '\n}\n', end + ' (and this line break)\n "x": 1}\n'):
                    with self.subTest(rows=rows, closing=closing):
                        self.assertEqual(self.menu.own_rows(self.file(begin + rows + closing)), 1)
            for text in (begin + new + '  "mine": {"label":"Mine"},\n' + end + '\n}\n', begin + new.replace('Pause', 'Stop') + end + '\n}\n',
                         begin + new + '  // mine\n' + end + '\n}\n', begin + new + end + ' mine\n}\n',
                         begin.replace('(removed', 'mine (removed') + new + end + '\n}\n'):
                with self.subTest(text=text):
                    self.assertEqual(self.menu.own_rows(self.file(text)), 0)
            self.assertEqual(self.menu.own_rows(self.file('{\n}\n')), 1)

    def test_line_ends_of_windows_stay_as_they_are(self):
        # Last audit of 2.2, migration-9: the whole file came back with other line ends.
        require = 'require("hypr.sunshift")'
        for before, after in ((f'-- x\r\n{require}\r\n-- y\r\n', '-- x\r\n-- y\r\n'),
                              (f'-- x\r\n\r\n{require} -- Sunshift\r\n', '-- x\r\n'),
                              (f'-- x\r\n\r\n{require}', '-- x'),
                              (f'-- x\r\n\n{require}\n', '-- x\r\n'),  # as 1.9 added its line to such a file
                              (f'{require} --[[ note\r\nmore ]]\r\n', '--[[ note\r\nmore ]]\r\n')):
            with self.subTest(before=before):
                path = self.tmp / 'file.lua'
                path.write_bytes(before.encode())
                self.assertEqual(self.menu.required(str(path)), 0)
                self.assertEqual(self.menu.unrequire(str(path)), 0)
                self.assertEqual(path.read_bytes(), after.encode())
        rows = '  // sunshift:begin\r\n  "x": 1,\r\n  // sunshift:end'
        for before, after in ((f'{{\r\n{rows}\r\n}}\r\n', '{\r\n}\r\n'),
                              (f'{{\r\n{rows} (and this line break)\r\n "y": 1}}\r\n', '{ "y": 1}\r\n')):
            with self.subTest(before=before):
                path = self.tmp / 'menu.jsonc'
                path.write_bytes(before.encode())
                self.assertEqual((self.menu.removable(str(path)), self.menu.remove(str(path))), (0, 0))
                self.assertEqual(path.read_bytes(), after.encode())

    def test_the_folder_of_a_written_file_is_synced_also_where_the_system_has_no_directory_flag(self):
        folders = synced_folders(lambda: self.menu.write(str(self.tmp / 'file.lua'), 'x\n'))
        self.assertEqual(len(folders), 1, 'the folder was opened and synced')

    def test_two_whole_blocks_are_neither_removable_nor_removed(self):
        text = 'a\n// sunshift:begin\nb\n// sunshift:end\nc\n// sunshift:begin\nd\n// sunshift:end\n'
        path = self.file(text)
        self.assertEqual(self.menu.removable(path), 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.menu.remove(path), 1)
        self.assertEqual(Path(path).read_text(), text)
        one = self.file('a\n// sunshift:begin\nb\n// sunshift:end\nc\n', 'one.lua')
        self.assertEqual((self.menu.removable(one), self.menu.remove(one)), (0, 0))
        self.assertEqual(Path(one).read_text(), 'a\nc\n')

    def test_a_line_that_requires_sunshift_is_found_or_not_by_what_stands_before_it(self):
        require = 'require("hypr.sunshift")'
        inside = {
            'a letter that is a quote mark in a mutant': 'X = [[',
            'an empty string before the bracket': 'x = "" [[',
            'an escaped quote inside a string': 'x = "\\"" [[',
            'a one-letter string before the bracket': 'x = "a" [[',
            'a string right before the bracket': 'x = "a"[[',
        }
        for why, opening in inside.items():
            with self.subTest(why):
                self.assertEqual(self.menu.required(self.file(f'{opening}\n{require}\n]]\n')), 1)
        found = {
            'a string that is not closed': 'x = "abc',
            'a bracket inside a string': 'x = "[[ text"',
            'a bracket inside a line comment': '-- see [[ here',
        }
        for why, line in found.items():
            with self.subTest(why):
                self.assertEqual(self.menu.required(self.file(f'{line}\n{require}\n')), 0)
        self.assertIsNone(self.menu.scan('"abc'))

    def test_the_line_that_loaded_sunshift_takes_its_blank_line_with_it_only_at_the_end_of_the_file(self):
        require = 'require("hypr.sunshift")'
        cases = [
            ('two of them at the end', f'-- x\n\n{require}\n{require}\n', '-- x\n'),
            ('one at the end without a line break', f'-- x\n\n{require}', '-- x'),
            ('the only line', require, ''),
            ('after a blank first line', f'\n{require}\n', ''),
            ("after a line of the user's own", f'-- x\n{require}\n', '-- x\n'),
        ]
        for why, before, after in cases:
            with self.subTest(why):
                path = self.file(before)
                self.assertEqual(self.menu.unrequire(path), 0)
                self.assertEqual(Path(path).read_text(), after)

    def test_the_lines_of_1_9_are_known_by_the_home_and_data_folders_of_this_session(self):
        def filled(**env):
            with mock.patch.dict(os.environ):
                for name in ('HOME', 'XDG_DATA_HOME'):
                    os.environ.pop(name, None)
                os.environ.update(env)
                return self.menu.filled_of_1_9()
        bare = filled()
        self.assertIn('o.bind("SUPER + ALT + N", "Sunshift: pause / resume", "\'/.local/bin/sunshift\' toggle")', bare)
        self.assertIn('local first = { "/.local/share/sunshift/omarchy-bin", omarchy .. "/bin" }', bare)
        moved = filled(HOME='/home/someone', XDG_DATA_HOME='/data/place')
        self.assertIn('local first = { "/data/place/sunshift/omarchy-bin", omarchy .. "/bin" }', moved)
        self.assertNotIn('local first = { "/home/someone/.local/share/sunshift/omarchy-bin", omarchy .. "/bin" }', moved)
        quoted = filled(HOME="/home/it's")
        self.assertIn(r'''o.bind("SUPER + ALT + N", "Sunshift: pause / resume", "'/home/it'\\''s/.local/bin/sunshift' toggle")''', quoted)
        path = self.tmp / 'sunshift.lua'
        path.write_text('\n'.join(sorted(quoted)) + '\n')
        with mock.patch.dict(os.environ, HOME="/home/it's"):
            os.environ.pop('XDG_DATA_HOME', None)
            self.assertEqual(self.menu.own_lines(str(path)), 1)


class CleanupMore(TempCase):
    def setUp(self):
        super().setUp()
        self.cleanup = load('cleanup_migration_under_test', 'migration/cleanup.py')
        self.folder = self.tmp / 'plugin'
        self.folder.mkdir()

    def run_main(self, *names):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.cleanup.main(str(self.folder), *names)
        return out.getvalue().splitlines()

    def test_a_name_with_a_capital_x_in_the_place_list_folder_is_a_plain_name_and_goes(self):
        places = self.folder / 'places'
        places.mkdir()
        (places / 'Xlist.txt').write_text('x')
        (places / 'mine.txt').write_text('x')
        self.run_main('places/Xlist.txt')
        self.assertEqual(sorted(p.name for p in places.iterdir()), ['mine.txt'])

    def test_a_link_is_removed_itself_whatever_it_points_to(self):
        outside = self.tmp / 'outside.txt'
        outside.write_text('mine')
        (self.folder / 'dangling.py').symlink_to(self.tmp / 'nowhere')
        (self.folder / 'linked.py').symlink_to(outside)
        (self.folder / 'dir.py').symlink_to(self.tmp)
        self.run_main('dangling.py', 'linked.py', 'dir.py')
        self.assertFalse(self.folder.exists())
        self.assertEqual(outside.read_text(), 'mine')

    def test_a_closed_folder_deeper_down_does_not_make_its_parent_look_like_a_folder_of_the_users(self):
        (self.folder / 'sub/locked').mkdir(parents=True)
        (self.folder / 'sub/locked/x.py').write_text('x')
        (self.folder / 'sub/locked').chmod(0)
        self.addCleanup((self.folder / 'sub/locked').chmod, 0o755)
        shown = f'{self.folder}/sub/locked'
        self.assertEqual(self.run_main('sub/locked/x.py'), [
            f'Note: {shown} could not be opened, so it stays as it is. Files of Sunshift 1.9 that may be in it are not removed; '
            'to remove them yourself, make the folder readable and writable first.'])


class KeysAndHyprland(TempCase):
    def setUp(self):
        super().setUp()
        self.env(XDG_CONFIG_HOME=str(self.tmp / 'xdg'))
        self.hypr = self.tmp / 'xdg/hypr'
        self.hypr.mkdir(parents=True)

    def test_a_desktop_that_uses_the_keys_already_is_told_so_in_these_words(self):
        (self.hypr / 'hyprland.lua').write_text('-- mine\n')
        binds = [dict(modmask=keys.SUPER, key='XF86MonBrightnessUp', description='mine')]
        with mock.patch.object(keys, 'desktop_binds', lambda: binds), self.assertRaises(ValueError) as stop:
            keys.add()
        self.assertEqual(str(stop.exception), 'Super + brightness keys are already used on your desktop, so Sunshift adds none.')
        self.assertFalse((self.hypr / keys.FILE).exists())

    def test_without_a_config_home_the_settings_are_in_dot_config_of_the_home_folder(self):
        with mock.patch.dict(os.environ), mock.patch.object(Path, 'home', lambda: self.tmp / 'home'):
            os.environ.pop('XDG_CONFIG_HOME')
            self.assertEqual(keys.hypr(), self.tmp / 'home/.config/hypr')

    def test_a_link_in_place_of_the_shortcut_file_is_not_sunshifts_own_file(self):
        (self.hypr / 'hyprland.lua').write_text(keys.LINE + '\n')
        real = self.tmp / 'elsewhere.lua'
        real.write_text(keys.KEYS)
        (self.hypr / keys.FILE).symlink_to(real)
        self.assertIs(keys.installed(), False)
        self.assertEqual(keys.current(self.hypr / keys.FILE), '')
        (self.hypr / keys.FILE).unlink()
        (self.hypr / keys.FILE).write_text(keys.KEYS)
        self.assertIs(keys.installed(), True)


class IndicatorWords(TempCase):
    """The bar answers as Omarchy's `omarchy bar set` does: it saves the list it is given."""

    def setUp(self):
        super().setUp()
        self.env(XDG_STATE_HOME=str(self.tmp / 'state'), XDG_CONFIG_HOME=str(self.tmp / 'config'),
                 OMARCHY_PATH=str(self.tmp / 'omarchy'))
        self.bar = self.tmp / 'config/omarchy/shell.json'
        self.bar.parent.mkdir(parents=True)
        self.options = []

    def set_bar(self, items):
        self.bar.write_text(json.dumps(dict(layout=[dict(id='omarchy.indicators', items=items)])))

    def items(self):
        return json.loads(self.bar.read_text())['layout'][0]['items']

    def answering(self, code=0):
        def run(command, **options):
            self.options.append(options)
            if code == 0:
                self.set_bar(json.loads(command[5]))
            return subprocess.CompletedProcess(command, code, b'', b'')
        return mock.patch('subprocess.run', run)

    def test_every_answer_of_the_hide_and_show_buttons_has_its_words(self):
        self.set_bar(['A', 'NightLight', 'B'])
        with self.answering():
            self.assertEqual(indicator.hide(), dict(indicator='hidden', note="Omarchy's night-light icon hidden"))
            self.assertEqual(indicator.hide(), dict(indicator='hidden', note="Omarchy's night-light icon is already hidden"))
            self.assertEqual(indicator.show(), dict(indicator='shown', note="Omarchy's night-light icon shown again"))
            self.assertEqual(indicator.show(), dict(indicator='shown', note="Omarchy's night-light icon is already shown"))
        self.assertEqual(self.items(), ['A', 'NightLight', 'B'])

    def test_a_bar_without_indicators_is_left_alone_and_says_so(self):
        for text in (None, '{}'):
            if text:
                self.bar.write_text(text)
            for button in (indicator.hide, indicator.show):
                with self.subTest(text=text, button=button.__name__):
                    self.assertEqual(button(), dict(indicator='absent', note='The bar has no indicators, so Sunshift changed nothing.'))

    def test_the_last_indicator_stays_and_the_reason_is_given(self):
        self.set_bar(['NightLight'])
        with self.answering(), self.assertRaises(ValueError) as stop:
            indicator.hide()
        self.assertEqual(str(stop.exception), "Omarchy's night-light icon is the only indicator in your bar, so it stays: an empty "
                                              "list would bring back all of Omarchy's indicators.")

    def test_a_bar_that_does_not_answer_leaves_the_list_and_says_to_try_again(self):
        self.set_bar(['A', 'NightLight'])
        with mock.patch.dict(os.environ, SUNSHIFT_BAR_PATIENCE='0'), self.answering(code=1), self.assertRaises(ValueError) as stop:
            indicator.hide()
        self.assertEqual(str(stop.exception), "The bar did not answer, so Omarchy's night-light icon was not changed. Try again.")
        self.assertEqual(self.items(), ['A', 'NightLight'])

    def test_the_bar_is_asked_with_its_answer_read_and_not_left_to_the_screen(self):
        self.set_bar(['A', 'NightLight'])
        with self.answering():
            indicator.hide()
        self.assertTrue(self.options and all(options.get('capture_output') is True for options in self.options), self.options)

    def test_the_bar_is_asked_again_after_a_third_of_a_second(self):
        sleeps = []
        times = iter([0.0, 1.0, 6.0])  # the deadline is set, one ask fails with time left, the next at the edge
        with mock.patch.dict(os.environ, SUNSHIFT_BAR_PATIENCE='5'), self.answering(code=1), \
                mock.patch.object(indicator.time, 'monotonic', lambda: next(times)), \
                mock.patch.object(indicator.time, 'sleep', sleeps.append):
            self.assertIs(indicator.set_items(lambda late: ['A']), False)
        self.assertEqual(sleeps, [0.3])

    def test_an_entry_without_a_name_is_nobody_and_is_not_placed_after_an_indicator_called_xx(self):
        self.assertEqual(indicator.name({}), '')
        self.assertEqual(indicator.name(dict(id=None)), '')
        qml = self.tmp / 'omarchy/shell/plugins/bar/widgets/Indicators.qml'
        qml.parent.mkdir(parents=True)
        qml.write_text('defaultIndicatorEntries: ["XX", "NightLight"]\n')
        self.set_bar([dict(size=3)])
        with self.answering():
            indicator.show()
        self.assertEqual(self.items(), ['NightLight', dict(size=3)])

    def test_the_folder_of_the_memory_is_synced_also_where_the_system_has_no_directory_flag(self):
        folders = synced_folders(lambda: indicator.write_memory(dict(entry='NightLight', index=1)))
        self.assertEqual(len(folders), 1)


if __name__ == '__main__':
    unittest.main()
