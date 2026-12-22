"""The optional Super + brightness shortcuts (share/keys.py), in a made-up settings folder with a fake hyprctl."""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

from common import ROOT, TempCase, sunshift
import keys

MAIN = 'require("default.hypr.omarchy")\n-- mine\nhl.bind("SUPER + X", "x")\n'


class Keys(TempCase):
    def setUp(self):
        super().setUp()
        self.hypr = self.tmp / 'xdg-config/hypr'
        self.hypr.mkdir(parents=True)
        self.main = self.hypr / 'hyprland.lua'
        self.main.write_text(MAIN)
        self.file = self.hypr / 'sunshift_keys.lua'
        fake = self.tmp / 'keys-bin'
        fake.mkdir()
        (fake / 'hyprctl').write_text(f'''#!/bin/bash
echo "$*" >> "{self.tmp}/hyprctl-calls"
case $1 in
  binds) cat "{self.tmp}/binds.json" 2>/dev/null || exit 1 ;;
  configerrors) cat "{self.tmp}/errors" 2>/dev/null || echo "no errors" ;;
esac
exit 0
''')
        (fake / 'hyprctl').chmod(0o755)
        self.env(PATH=self.path(fake))
        self.binds([])

    def binds(self, binds):
        (self.tmp / 'binds.json').write_text(json.dumps(binds))

    def calls(self):
        try:
            return (self.tmp / 'hyprctl-calls').read_text().splitlines()
        except FileNotFoundError:
            return []

    def test_add_writes_one_file_and_one_line(self):
        self.assertFalse(keys.installed())
        self.assertEqual(keys.add(), dict(shortcuts=True, note='Super + brightness keys added'))
        self.assertTrue(keys.installed())
        self.assertEqual(self.main.read_text(), MAIN + '\n' + keys.LINE + '\n')
        text = self.file.read_text()
        # Through the bar, quietly: without the plugin the keys do nothing and say nothing.
        call = 'omarchy-shell -q passport0819.sunshift brightness'
        for line in (f'o.bind("SUPER + XF86MonBrightnessUp", "Sunshift: brighter", "{call} up", {{ locked = true, repeating = true }})',
                     f'o.bind("SUPER + XF86MonBrightnessDown", "Sunshift: darker", "{call} down", {{ locked = true, repeating = true }})',
                     f'o.bind("XF86MonBrightnessUp", "Sunshift: end the dimming at full brightness", "{call} key", {{ locked = true }})'):
            self.assertIn(line, text)
        self.assertEqual(len([line for line in text.splitlines() if line.startswith('o.bind(')]), 3)
        self.assertEqual(self.calls(), ['binds -j', 'configerrors', 'reload', 'configerrors'])
        self.assertEqual({path.name for path in self.hypr.iterdir()}, {'hyprland.lua', 'sunshift_keys.lua'})

    def test_the_line_ignores_a_missing_file(self):
        # Removing the plugin without pressing the button leaves the line: pcall keeps Hyprland's settings loading.
        self.assertRegex(keys.LINE, r'^pcall\(require, "hypr\.sunshift_keys"\)')
        self.assertIn('omarchy-shell -q ', keys.COMMAND)
        readme = (ROOT / 'docs/DETAILS.md').read_text()
        # The way by hand takes out only the real line, not a comment or a similarly named module, and deletes no
        # file of its own accord (release audit 14.12., A15): the command as the page prints it, run on a sample.
        # With --follow-symlinks since 2.1 (migration-4): tests/test_docs.py runs it on a linked file.
        command = re.search(r"^sed -i --follow-symlinks '(.*)' ~/.config/hypr/hyprland.lua$", readme, re.M)
        self.assertIsNotNone(command)
        self.assertNotIn('rm ~/.config/hypr/sunshift_keys.lua', readme)
        sample = self.tmp / 'sample.lua'
        kept = '-- pcall(require, "hypr.sunshift_keys") was here\nrequire("hypr.sunshift_keys_mine")\n'
        sample.write_text(kept + '  ' + keys.LINE + '\n')
        subprocess.run(['sed', '-i', '--follow-symlinks', command[1], str(sample)], check=True)
        self.assertEqual(sample.read_text(), kept)

    def test_remove_leaves_the_settings_as_they_were(self):
        keys.add()
        self.assertEqual(keys.remove(), dict(shortcuts=False, note='Super + brightness keys removed'))
        self.assertEqual(self.main.read_text(), MAIN)
        self.assertFalse(self.file.exists())
        self.assertFalse(keys.installed())
        self.assertEqual(self.calls()[-1], 'reload')
        # Again, and with nothing there: no error, nothing written.
        keys.remove()
        self.assertEqual(self.main.read_text(), MAIN)

    def test_a_file_saved_by_someone_else_meanwhile_is_left_alone_and_that_is_said(self):
        # Last audit of 2.2, migration-2: hyprland.lua saved between Sunshift's look and its write lost the newer version.
        tools, meanwhile = keys.lua(), []

        def write(path, text, *expected):
            if meanwhile and str(path).endswith(meanwhile[0]):
                with open(path, 'a') as stream:
                    stream.write('-- newer\n')
            real(path, text, *expected)
        real = tools.write
        with mock.patch.object(tools, 'write', write), mock.patch.object(keys, 'lua', lambda: tools):
            for step in (keys.add, keys.remove):
                with self.subTest(step=step.__name__):
                    before = self.main.read_text()
                    meanwhile[:] = ['hyprland.lua']
                    with self.assertRaisesRegex(ValueError, 'hyprland.lua was changed meanwhile, so Sunshift left it as it is. Try again.'):
                        step()
                    self.assertEqual(self.main.read_text(), before + '-- newer\n')
                    self.assertTrue(self.file.exists(), 'the shortcut file stays while the line may be there')
                    meanwhile.clear()
                    step()
            self.assertEqual(self.main.read_text(), MAIN + '-- newer\n\n-- newer\n')
            self.assertFalse(self.file.exists())
            keys.add()
            self.file.write_text(self.file.read_text() + '-- mine\n')
            meanwhile[:] = ['sunshift_keys.lua']
            for step in (keys.add, keys.remove):
                before = self.file.read_text()
                with self.subTest(step=step.__name__), self.assertRaisesRegex(ValueError, 'sunshift_keys.lua was changed meanwhile'):
                    step()
                self.assertEqual(self.file.read_text(), before + '-- newer\n')

    def test_line_ends_of_windows_stay_as_they_are(self):
        # Last audit of 2.2, migration-9
        windows = MAIN.replace('\n', '\r\n').encode()
        self.main.write_bytes(windows)
        keys.add()
        self.assertEqual(self.main.read_bytes(), windows + f'\r\n{keys.LINE}\r\n'.encode())
        self.assertTrue(keys.installed())
        self.file.write_bytes((self.file.read_text() + '-- mine\n').replace('\n', '\r\n').encode())
        self.assertTrue(keys.installed())
        keys.remove()
        self.assertEqual(self.file.read_bytes(), (keys.KEPT_HEADER + '-- mine\n').replace('\n', '\r\n').encode())
        self.file.write_bytes(keys.KEYS.replace('\n', '\r\n').encode())
        keys.remove()
        self.assertEqual(self.main.read_bytes(), windows)
        self.assertFalse(self.file.exists())

    def test_add_twice_writes_the_line_once(self):
        keys.add()
        keys.add()
        self.assertEqual(self.main.read_text().count('hypr.sunshift_keys'), 1)
        # The line edited by hand still counts.
        self.main.write_text(MAIN + "pcall( require , 'hypr.sunshift_keys' ) ; -- my note\n")
        keys.add()
        self.assertEqual(self.main.read_text().count('hypr.sunshift_keys'), 1)
        keys.remove()
        self.assertNotIn('hypr.sunshift_keys', self.main.read_text())

    def test_a_line_rewritten_as_a_plain_require_is_known_too(self):
        # Last audit of 2.2, files-2: Remove left such a line and deleted the file it loads. Lua stops at a plain require
        # of a missing file, so nothing after it in hyprland.lua was read any more.
        rest = 'require("hypr.autostart")\n'
        for line in ('require("hypr.sunshift_keys")', "require 'hypr.sunshift_keys' ; -- mine", '  require( "hypr.sunshift_keys" )'):
            with self.subTest(line=line):
                self.main.write_text(MAIN + line + '\n' + rest)
                self.file.write_text(keys.KEYS)
                self.assertTrue(keys.installed())
                keys.add()
                self.assertEqual(self.main.read_text(), MAIN + line + '\n' + rest)
                keys.remove()
                self.assertEqual(self.main.read_text(), MAIN + rest)
                self.assertFalse(self.file.exists())
        for other in ('require("hypr.sunshift_keys_mine")', 'pcall(require("hypr.sunshift_keys"))', 'pcall(require, "hypr.sunshift_keys"); require("mine")'):
            with self.subTest(other=other):
                self.main.write_text(MAIN + other + '\n')
                self.assertFalse(keys.loaded(self.main))

    def test_a_plain_require_for_a_file_of_the_users_own_stays(self):
        # Second look, update-3: DETAILS tells the user to load a linked file with a line of their own.
        import removal
        own = 'require("hypr.sunshift_keys") -- my own'
        for link in (True, False):
            with self.subTest(link=link):
                self.file.unlink(missing_ok=True)
                (self.tmp / 'dotfiles.lua').write_text('o.bind("SUPER + Y", "mine")\n')
                if link:
                    self.file.symlink_to(self.tmp / 'dotfiles.lua')
                else:
                    self.file.write_text('o.bind("SUPER + Y", "mine")\n')
                self.main.write_text(MAIN + own + '\n')
                keys.remove()
                self.assertEqual(self.main.read_text(), MAIN + own + '\n')
                self.assertEqual(removal.tidy(self.tmp / 'gone', None, None), {})
                self.assertEqual(self.main.read_text(), MAIN + own + '\n')
                # The line Sunshift wrote itself goes, as before.
                self.main.write_text(MAIN + own + '\n' + keys.LINE + '\n')
                keys.remove()
                self.assertEqual(self.main.read_text(), MAIN + own + '\n')
                self.assertTrue(self.file.exists())

    def test_a_key_saved_while_the_keys_are_removed_stays_and_is_loaded(self):
        # Second look, update-4: the file was deleted by the look from before hyprland.lua was written.
        keys.add()
        real, left = os.fsync, [1]

        def fsync(fd):
            real(fd)
            if left and left.pop():
                with self.file.open('a') as stream:
                    stream.write('o.bind("SUPER + Y", "mine")\n')
        with mock.patch.object(os, 'fsync', fsync), self.assertRaisesRegex(ValueError, 'was changed meanwhile.*Try again'):
            keys.remove()
        self.assertIn('"mine"', self.file.read_text())
        self.assertTrue(keys.loaded(self.main))
        keys.remove()
        self.assertIn('"mine"', self.file.read_text())
        self.assertNotIn('Sunshift: brighter', self.file.read_text())
        self.assertTrue(keys.loaded(self.main))

    def test_a_line_in_a_comment_does_not_count(self):
        self.main.write_text(MAIN + '-- ' + keys.LINE + '\n')
        self.file.write_text(keys.KEYS)
        self.assertFalse(keys.installed())
        keys.add()
        self.assertTrue(keys.installed())
        self.assertEqual(self.main.read_text().count('hypr.sunshift_keys'), 2)
        keys.remove()
        self.assertEqual(self.main.read_text().rstrip('\n'), (MAIN + '-- ' + keys.LINE).rstrip('\n'))

    def test_keys_in_use_are_left_to_their_owner(self):
        taken = [
            [dict(modmask=64, key='XF86MonBrightnessUp', description='Mine')],
            [dict(modmask=64, key='SUPER + XF86MonBrightnessDown', description='')],  # Carbon on 1.9.2 (F-001)
            [dict(modmask=64, key='xf86monbrightnessdown')],
        ]
        free = [
            [dict(modmask=64, key='XF86MonBrightnessUp', description='Sunshift: brighter')],  # its own, from before
            [dict(modmask=0, key='XF86MonBrightnessUp', description='Brightness up')],        # Omarchy's own key
            [dict(modmask=65, key='XF86MonBrightnessUp', description='Mine')],                # Super + Shift
            [dict(modmask=64, key='XF86AudioMute', description='Mine')],
            ['odd', None, dict()],
        ]
        for binds in taken:
            with self.subTest(binds=binds):
                self.assertTrue(keys.taken(binds))
                self.binds(binds)
                with self.assertRaisesRegex(ValueError, 'already used'):
                    keys.add()
                self.assertEqual(self.main.read_text(), MAIN)
                self.assertFalse(self.file.exists())
        for binds in free:
            with self.subTest(binds=binds):
                self.assertFalse(keys.taken(binds))

    def test_without_an_answer_about_the_keys_they_are_added_and_that_is_said(self):
        # Hyprland 0.56.0 gave invalid JSON for its shortcuts.
        for answer in ('{"half', '{}', None):
            with self.subTest(answer=answer):
                if answer is None:
                    (self.tmp / 'binds.json').unlink()
                else:
                    (self.tmp / 'binds.json').write_text(answer)
                self.assertEqual(keys.add()['note'], 'Super + brightness keys added · could not check whether they were already in use')
                keys.remove()

    def test_a_settings_error_takes_them_out_again(self):
        # Hyprland reads the file only at the reload: an error then would show at every start of the desktop.
        (self.tmp / 'hyprctl-calls').write_text('')
        hyprctl = self.tmp / 'keys-bin/hyprctl'
        broken = (f'configerrors) grep -q reload "{self.tmp}/hyprctl-calls" && [[ -e "{self.file}" ]] && '
                  '{ echo "sunshift_keys.lua:4: attempt to call a nil value"; exit 0; }; ')
        hyprctl.write_text(hyprctl.read_text().replace('configerrors) ', broken))
        with self.assertRaisesRegex(ValueError, r'taken out again: sunshift_keys\.lua:4'):
            keys.add()
        self.assertEqual(self.main.read_text(), MAIN)
        self.assertFalse(self.file.exists())

    def test_an_error_that_was_there_before_is_not_sunshifts(self):
        (self.tmp / 'errors').write_text('hyprland.lua:3: something of the user\n')
        self.assertEqual(keys.add()['shortcuts'], True)
        self.assertTrue(keys.installed())

    def test_without_hyprland_lua_nothing_is_written(self):
        self.main.unlink()
        with self.assertRaisesRegex(ValueError, 'changed nothing'):
            keys.add()
        self.assertEqual(list(self.hypr.iterdir()), [])
        self.assertFalse(keys.installed())

    def test_a_link_in_place_of_the_file_is_the_users_and_stays(self):
        # Until 2.0.0 add() replaced such a link and remove() deleted it; Sunshift never writes a link, so it is the
        # user's (release audit 14.12., A15).
        target = self.tmp / 'elsewhere.lua'
        target.write_text('-- mine\n')
        self.file.symlink_to(target)
        with self.assertRaisesRegex(ValueError, 'is not Sunshift.s own'):
            keys.add()
        keys.remove()
        self.assertTrue(self.file.is_symlink())
        self.assertEqual(target.read_text(), '-- mine\n')
        self.assertEqual(self.main.read_text(), MAIN)

    def test_a_file_that_is_not_utf8_or_unreadable_is_never_replaced(self):
        # release re-audit 13.12.: Codex F-006, a file that cannot be read as text counted as Sunshift's own
        self.file.write_bytes(b'-- m\xe9ine\n')
        with self.assertRaisesRegex(ValueError, 'is not Sunshift.s own'):
            keys.add()
        keys.remove()
        self.assertEqual(self.file.read_bytes(), b'-- m\xe9ine\n')

    def test_a_file_of_the_user_is_never_replaced(self):
        # release audit 13.12.: Codex F-006
        self.file.write_text('-- mine\n')
        with self.assertRaisesRegex(ValueError, 'is not Sunshift.s own.*changed nothing'):
            keys.add()
        self.assertEqual(self.file.read_text(), '-- mine\n')
        self.assertEqual(self.main.read_text(), MAIN)
        self.assertNotIn('reload', self.calls())

    def test_remove_leaves_a_file_of_the_user_but_takes_out_the_line(self):
        self.file.write_text('-- mine\n')
        self.main.write_text(MAIN + '\n' + keys.LINE + '\n')
        keys.remove()
        self.assertEqual(self.file.read_text(), '-- mine\n')
        self.assertEqual(self.main.read_text(), MAIN)

    def test_a_file_of_sunshift_with_another_header_is_replaced(self):
        shortcut = keys.KEYS.splitlines()[3]
        self.file.write_text(f'-- Written by Sunshift (older text)\n{shortcut}\n')
        keys.add()
        self.assertEqual(self.file.read_text(), keys.KEYS)
        keys.remove()
        self.assertFalse(self.file.exists())

    def test_a_shortcut_of_the_user_that_calls_sunshift_stays(self):
        # Codex release review 15.12., F-001: every line that called Sunshift counted as Sunshift's own, so Remove
        # deleted a key the user had made for a Sunshift command, with the file when it was the only line added.
        for mine in ('o.bind("SUPER + F9", "Sunshift: reading", "omarchy-shell -q passport0819.sunshift profile reading")\n',
                     '-- my own keys for passport0819.sunshift\n',
                     keys.KEYS.splitlines()[3].replace('repeating = true', 'repeating = false') + '\n',
                     '-- Written by Sunshift? No, this note is mine.\n',
                     f'o.bind("SUPER + F8", "mine", "{keys.COMMAND} up")\n'):
            with self.subTest(mine=mine):
                self.file.unlink(missing_ok=True)
                self.main.write_text(MAIN)
                keys.add()
                self.file.write_text(self.file.read_text() + mine)
                answer = keys.remove()
                self.assertIn('your own lines stay', answer['note'])
                self.assertEqual(self.file.read_text(), keys.KEPT_HEADER + mine)
                self.assertIn(keys.LINE, self.main.read_text())
                # Re-audit 15.12., F-009: the user's key for the same command is not Sunshift's three, so the panel
                # offers Add again, not Remove for ever.
                self.assertFalse(keys.installed())
                keys.add()
                self.assertEqual(self.file.read_text(), keys.KEYS + mine)
                self.assertTrue(keys.installed())

    def test_own_lines_in_sunshifts_file_stay(self):
        # release audit 14.12., A15 (M5): a comment and a shortcut added below Sunshift's header
        mine = '-- custom mapping\no.bind("SUPER + K", "mine", "kitty")\n'
        keys.add()
        self.file.write_text(self.file.read_text() + mine)
        self.assertTrue(keys.installed())
        answer = keys.remove()
        self.assertIn('your own lines stay', answer['note'])
        self.assertTrue(self.file.read_text().startswith('-- Written by Sunshift'))
        # Its first line is a whole sentence, not the first half of the file's old two-line note (hardware check
        # 15.12.: "… Take it away with the same" stood there alone).
        self.assertEqual(self.file.read_text().splitlines()[0] + '\n', keys.KEPT_HEADER)
        self.assertTrue(keys.KEPT_HEADER.endswith('.\n'))
        self.assertTrue(self.file.read_text().endswith(mine))
        self.assertNotIn('passport0819.sunshift', self.file.read_text())
        self.assertIn(keys.LINE, self.main.read_text(), 'the line stays, so the own lines are still loaded')
        self.assertFalse(keys.installed())
        # Added again: Sunshift's lines come back, the user's stay below them, once.
        keys.add()
        self.assertEqual(self.file.read_text(), keys.KEYS + mine)
        self.assertEqual(self.main.read_text().count('sunshift_keys'), 1)
        self.assertTrue(keys.installed())

    def test_the_line_inside_lua_text_is_not_sunshifts(self):
        # release audit 14.12., A14: a long string or long comment with the line in it is text
        for opening, closing in (('[[', ']]'), ('[=[', ']=]'), ('--[==[', ']==]')):
            with self.subTest(opening=opening):
                text = f'{MAIN}local s = {opening}\n{keys.LINE}\n{closing}\n'
                self.main.write_text(text)
                self.assertFalse(keys.installed())
                keys.add()
                self.assertEqual(self.main.read_text(), text + '\n' + keys.LINE + '\n')
                keys.remove()
                self.assertEqual(self.main.read_text(), text)

    def test_an_unchanged_file_goes_with_its_line(self):
        keys.add()
        keys.remove()
        self.assertFalse(self.file.exists())
        self.assertEqual(self.main.read_text(), MAIN)

    def test_the_command_and_the_panel_data(self):
        def command(*words):
            out = io.StringIO()
            with mock.patch.object(sys, 'argv', ['sunshift', *words]), contextlib.redirect_stdout(out):
                try:
                    sunshift.main()
                except SystemExit as done:
                    return done.code, json.loads(out.getvalue())
            return 0, json.loads(out.getvalue())
        self.assertEqual(command('keys', 'status'), (0, dict(ok=True, shortcuts=False)))
        self.assertIs(sunshift.shortcuts_installed(), False)
        self.assertEqual(command('keys', 'add'), (0, dict(ok=True, shortcuts=True, note='Super + brightness keys added')))
        self.assertIs(sunshift.shortcuts_installed(), True)
        self.assertEqual(command('keys', 'status'), (0, dict(ok=True, shortcuts=True)))
        self.binds([dict(modmask=64, key='XF86MonBrightnessUp', description='Mine')])
        code, answer = command('keys', 'add')
        self.assertEqual((code, answer['ok'], answer['error']), (1, False, keys.TAKEN))
        self.assertEqual(command('keys', 'remove')[1]['shortcuts'], False)


if __name__ == '__main__':
    unittest.main()
