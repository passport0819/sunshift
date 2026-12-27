"""Tests for what a mutation run (tools/mutation.py, L12 of the 2.1 review, group "migration") found nobody checked in the
careful handling of hyprland.lua (share/lualines.py) and in the two files that use it or share its habits
(share/keys.py, share/indicator.py). Each test names the behaviour a user or a file on disk would see."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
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


class LuaLines(TempCase):
    def setUp(self):
        super().setUp()
        self.lines = load('lualines_under_test', 'share/lualines.py')

    def required(self, path):
        return self.lines.required(path, keys.LOADS)

    def unrequire(self, path):
        return self.lines.unrequire(path, keys.LOADS)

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
            self.lines.write(str(target), 'x\n')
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
        text = 'a\nrequire("hypr.sunshift_keys")\n'
        path = self.file(text)
        with self.saved_meanwhile(path, '-- mine\n'), self.assertRaisesRegex(self.lines.Changed, 'was changed meanwhile'):
            self.unrequire(path)
        self.assertEqual(Path(path).read_text(), text + '-- mine\n')
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith('file.lua')], ['file.lua'])
        Path(path).write_text(text)
        self.assertEqual(self.unrequire(path), 0)
        self.assertEqual(Path(path).read_text(), 'a\n')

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
        with mock.patch.object(os, 'fsync', turned), self.assertRaises(self.lines.Changed):
            self.lines.write(str(link), 'b\n', 'a\n')
        self.assertEqual((one.read_text(), two.read_text()), ('a\n', 'a\n'))
        fresh = self.tmp / 'fresh.lua'
        with self.saved_meanwhile(fresh, 'mine\n'), self.assertRaises(self.lines.Changed):
            self.lines.write(str(fresh), 'b\n', '')
        self.assertEqual(fresh.read_text(), 'mine\n')
        with self.assertRaises(self.lines.Changed):
            self.lines.write(str(self.tmp / 'gone.lua'), 'b\n', 'a\n')
        self.assertFalse((self.tmp / 'gone.lua').exists())
        self.lines.write(str(self.tmp / 'gone.lua'), 'b\n', '')
        self.assertEqual((self.tmp / 'gone.lua').read_text(), 'b\n')

    def test_line_ends_of_windows_stay_as_they_are(self):
        # Last audit of 2.2, migration-9: the whole file came back with other line ends.
        require = 'require("hypr.sunshift_keys")'
        for before, after in ((f'-- x\r\n{require}\r\n-- y\r\n', '-- x\r\n-- y\r\n'),
                              (f'-- x\r\n\r\n{require} -- Sunshift\r\n', '-- x\r\n'),
                              (f'-- x\r\n\r\n{require}', '-- x'),
                              (f'-- x\r\n\n{require}\n', '-- x\r\n'),  # as 1.9 added its line to such a file
                              (f'{require} --[[ note\r\nmore ]]\r\n', '--[[ note\r\nmore ]]\r\n')):
            with self.subTest(before=before):
                path = self.tmp / 'file.lua'
                path.write_bytes(before.encode())
                self.assertEqual(self.required(str(path)), 0)
                self.assertEqual(self.unrequire(str(path)), 0)
                self.assertEqual(path.read_bytes(), after.encode())

    def test_a_carriage_return_alone_ends_a_line_as_it_does_for_lua(self):
        # Own review of 2.5: what stood behind one was taken for the rest of the comment, and went with the line.
        require = 'require("hypr.sunshift_keys")'
        for before, after in ((f'a()\n\n{require} -- Sunshift\rmine()\n', 'a()\n\nmine()\n'), (f'a()\r{require}\r', 'a()\r'),
                              (f'a()\r\r{require}', 'a()'), (f'a()\n\r{require}\n\rb()', 'a()\n\rb()'),
                              (f'x = "one\\\r{require}\r"\r{require}\rb()\r', f'x = "one\\\r{require}\r"\rb()\r'),
                              (f'--[[\r{require}\r]]\r{require}', f'--[[\r{require}\r]]')):
            with self.subTest(before=before):
                path = self.tmp / 'file.lua'
                path.write_bytes(before.encode())
                self.assertEqual((self.required(str(path)), self.unrequire(str(path))), (0, 0))
                self.assertEqual(path.read_bytes(), after.encode())

    def test_code_of_the_users_own_behind_the_line_stays(self):
        # Review of 2.5, F-008: a comment closed on the line, and a command behind it.
        require = 'pcall(require, "hypr.sunshift_keys")'
        for note, stays in (('--[[ keys ]] o.bind("SUPER + K", "mine", "true")', True), ('--[==[ a ]] ]==] --[[ b ]]; mine()', True),
                            ('--[[ keys ]]', False), ('--[[ keys ]] ; ', False), ('--[[ keys ]] -- and more', False),
                            ('--[[ a ]] --[[ b', True), ('-- [[ a ]] text', False)):
            for end in ('\n', '\r\n'):
                with self.subTest(note=note, end=end):
                    path = self.tmp / 'file.lua'
                    path.write_bytes(f'-- x{end}{require} {note}{end}-- y{end}'.encode())
                    self.assertEqual(self.unrequire(str(path)), 0)
                    self.assertEqual(path.read_bytes(), f'-- x{end}{note + end if stays else ""}-- y{end}'.encode())

    def test_a_line_inside_lua_text_is_text_and_the_real_one_after_it_goes(self):
        # Release audit 14.12., A14: long strings and long comments of any level; a module of a similar name stays.
        require, similar = 'require("hypr.sunshift_keys")\n', 'require("hypr.sunshift")\nrequire("hypr.sunshift_keysx")\n'
        for opening, closing in (('[[', ']]'), ('[=[', ']=]'), ('[==[', ']==]'), ('--[[', ']]'), ('--[=[', ']=]')):
            with self.subTest(opening=opening):
                literal = f'local note = {opening}\n{require}{closing}\n'
                path = self.file(literal + similar)
                self.assertEqual((self.required(path), self.unrequire(path)), (1, 0))
                self.assertEqual(Path(path).read_text(), literal + similar)
                path = self.file(literal + require + similar)
                self.assertEqual((self.required(path), self.unrequire(path)), (0, 0))
                self.assertEqual(Path(path).read_text(), literal + similar)

    def test_a_line_inside_a_quoted_text_over_several_lines_is_text(self):
        # Re-audit of 2.5, F-013: a backslash before the line end, or \\z, carries a quoted text on to the next line.
        require = 'require("hypr.sunshift_keys") -- as before \\'
        for end in ('\n', '\r\n'):
            for quote in ('"', "'"):
                if quote == '"':
                    require = require.replace('"', "'")
                for opening, closing in (('x = Qone\\', 'twoQ'), ('x = Qone\\', '\\Q still Q'), ('x = "a" .. [[b]] .. Qone \\\\\\', 'Q'),
                                         ('x = Qone \\z', 'two \\z' + end + ' ' + end + '  Q'), ('x = Qone \\z  ', 'Q'),
                                         ('x = Qone \\z' + end + '  \\', 'Q')):
                    text = f'{opening}{end}{require}{end}{closing}{end}'.replace('Q', quote)
                    with self.subTest(text=text):
                        path = self.tmp / 'file.lua'
                        path.write_bytes(text.encode())
                        self.assertEqual((self.required(str(path)), self.unrequire(str(path))), (1, 0))
                        self.assertEqual(path.read_bytes(), text.encode())
                        path.write_bytes((text + 'require("hypr.sunshift_keys")' + end).encode())
                        self.assertEqual((self.required(str(path)), self.unrequire(str(path))), (0, 0))
                        self.assertEqual(path.read_bytes(), text.encode())
        # An escaped backslash carries nothing on, and neither does one in a comment.
        for line in ('x = "one\\\\"', '-- "one\\', 'x = "one\\\\'):
            with self.subTest(line=line):
                self.assertEqual(self.required(self.file(f'{line}\nrequire("hypr.sunshift_keys")\n')), 0)

    def test_quoted_texts_go_on_where_lua_says_so(self):
        # The same texts, read by Lua: what counts as text here is text there. Lua 5.1 knows no \\z.
        lua = next((found for found in map(shutil.which, ('lua', 'luajit', 'lua5.5', 'lua5.4', 'lua5.3', 'lua5.2')) if found and
                    subprocess.run([found, '-e', 'assert("a\\z  b" == "ab")'], capture_output=True).returncode == 0), None)
        if not lua:
            self.skipTest('no Lua that knows \\z is installed')
        for text in ('return "one\\\ntwo"', 'return "one\\\r\ntwo"', 'return "one \\z\n \n  two"', "return 'one \\z  \n  \\\ntwo'"):
            with self.subTest(text=text):
                path = self.tmp / 'text.lua'
                path.write_bytes(text.encode())
                done = subprocess.run([lua, str(path)], capture_output=True, text=True)
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                state = None
                *above, last = self.lines.LINE_END.split(text)
                for line in above:
                    state = self.lines.scan(line, state)
                    self.assertIsNotNone(state)
                self.assertIsNone(self.lines.scan(last, state))

    def test_the_folder_of_a_written_file_is_synced_also_where_the_system_has_no_directory_flag(self):
        folders = synced_folders(lambda: self.lines.write(str(self.tmp / 'file.lua'), 'x\n'))
        self.assertEqual(len(folders), 1, 'the folder was opened and synced')

    def test_a_line_that_requires_sunshift_is_found_or_not_by_what_stands_before_it(self):
        require = 'require("hypr.sunshift_keys")'
        inside = {
            'a letter that is a quote mark in a mutant': 'X = [[',
            'an empty string before the bracket': 'x = "" [[',
            'an escaped quote inside a string': 'x = "\\"" [[',
            'a one-letter string before the bracket': 'x = "a" [[',
            'a string right before the bracket': 'x = "a"[[',
        }
        for why, opening in inside.items():
            with self.subTest(why):
                self.assertEqual(self.required(self.file(f'{opening}\n{require}\n]]\n')), 1)
        found = {
            'a string that is not closed': 'x = "abc',
            'a bracket inside a string': 'x = "[[ text"',
            'a bracket inside a line comment': '-- see [[ here',
        }
        for why, line in found.items():
            with self.subTest(why):
                self.assertEqual(self.required(self.file(f'{line}\n{require}\n')), 0)
        self.assertIsNone(self.lines.scan('"abc'))

    def test_the_line_that_loaded_sunshift_takes_its_blank_line_with_it_only_at_the_end_of_the_file(self):
        require = 'require("hypr.sunshift_keys")'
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
                self.assertEqual(self.unrequire(path), 0)
                self.assertEqual(Path(path).read_text(), after)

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
