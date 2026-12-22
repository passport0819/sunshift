"""Omarchy's night-light icon in the bar's indicators (share/indicator.py), with a made-up bar file and a fake
`omarchy bar set` that writes into it as the bar does."""
import contextlib
import io
import json
import sys
import unittest
from unittest import mock

from common import TempCase, sunshift
import indicator

DEFAULTS = ['PasswordlessSudo', 'ScreenRecording', 'RemoteSession', 'Reminder', 'NightLight', 'Dnd', 'StayAwake']


class Indicator(TempCase):
    def setUp(self):
        super().setUp()
        self.shell = self.tmp / 'xdg-config/omarchy/shell.json'
        self.shell.parent.mkdir(parents=True)
        self.memory = self.tmp / 'xdg-state/sunshift/indicator.json'
        self.omarchy = self.tmp / 'omarchy'
        (self.omarchy / 'shell/plugins/bar/widgets').mkdir(parents=True)
        self.qml(DEFAULTS)
        self.patch(indicator, 'omarchy_dirs', lambda: [str(self.omarchy)])
        self.patch(indicator, 'PAUSE', 0)
        fake = self.tmp / 'indicator-bin'
        fake.mkdir()
        # Busy for as many calls as the file says, like a bar that is loading a changed plugin. Meanwhile something
        # else may change the bar file once: the jq filter in the file "meanwhile".
        (fake / 'omarchy').write_text(f'''#!/bin/bash
printf '%s\\n' "$*" >> "{self.tmp}/omarchy-calls"
n=$(cat "{self.tmp}/busy" 2>/dev/null || echo 0)
if (( n > 0 )); then
  echo $((n - 1)) > "{self.tmp}/busy"
  if [[ -e "{self.tmp}/meanwhile" ]]; then
    jq "$(cat "{self.tmp}/meanwhile")" "{self.shell}" > "{self.shell}.new" && mv "{self.shell}.new" "{self.shell}"
    rm "{self.tmp}/meanwhile"
  fi
  exit 1
fi
[[ "$1 $2 $3 $4 $6" == "bar set omarchy.indicators items --json" ]] || exit 2
jq --argjson v "$5" '(.. | objects | select(.id? == "omarchy.indicators")) |= (.items = $v)' "{self.shell}" > "{self.shell}.new" &&
  mv "{self.shell}.new" "{self.shell}"
''')
        (fake / 'omarchy').chmod(0o755)
        self.env(PATH=self.path(fake))

    def qml(self, names):
        (self.omarchy / 'shell/plugins/bar/widgets/Indicators.qml').write_text(
            'Item {\n  readonly property var defaultIndicatorEntries: [ ' + ', '.join(f'"{n}"' for n in names) + ' ]\n}\n')

    def bar(self, **widget):
        self.shell.write_text(json.dumps(dict(bar=dict(layout=dict(
            left=[dict(id='omarchy.clock')], right=[dict(id='omarchy.indicators', **widget), dict(id='passport0819.sunshift')])))))

    def items(self):
        return indicator.widget_in(json.loads(self.shell.read_text())).get('items')

    def calls(self):
        try:
            return (self.tmp / 'omarchy-calls').read_text().splitlines()
        except FileNotFoundError:
            return []

    def test_status_reads_the_list_as_omarchy_does(self):
        self.assertEqual(indicator.status(), 'absent')  # no bar file
        self.shell.write_text('{"bar": {"layout": {"left": [{"id": "omarchy.clock"}]}}}')
        self.assertEqual(indicator.status(), 'absent')  # no indicators in the bar
        self.shell.write_text('{"bar": ')
        self.assertEqual(indicator.status(), 'absent')  # a broken bar file
        for widget, seen in ((dict(), 'shown'), (dict(items=[]), 'shown'), (dict(items=['Dnd']), 'hidden'),
                             (dict(items=[dict(id='NightLight', size=2)]), 'shown'),
                             (dict(indicators=['Dnd', 'NightLight']), 'shown'), (dict(indicators=['Dnd']), 'hidden'),
                             (dict(items=['Dnd'], indicators=['NightLight']), 'hidden')):
            with self.subTest(widget=widget):
                self.bar(**widget)
                self.assertEqual(indicator.status(), seen)
        # Omarchy's own list decides when the bar has none: here one without the night light.
        self.bar()
        self.qml(['Dnd', 'StayAwake'])
        self.assertEqual(indicator.status(), 'hidden')
        self.assertEqual(self.calls(), [])  # it only looks

    def test_defaults_come_from_omarchy_else_the_known_list(self):
        self.qml(['A', 'NightLight'])
        self.assertEqual(indicator.defaults(), ['A', 'NightLight'])
        (self.omarchy / 'shell/plugins/bar/widgets/Indicators.qml').write_text('Item {}\n')
        self.assertEqual(indicator.defaults(), DEFAULTS)
        (self.omarchy / 'shell/plugins/bar/widgets/Indicators.qml').unlink()
        self.assertEqual(indicator.defaults(), DEFAULTS)

    def test_hide_and_show_with_omarchys_own_list(self):
        self.bar()
        self.assertEqual(indicator.hide(), dict(indicator='hidden', note=indicator.HIDDEN))
        rest = [n for n in DEFAULTS if n != 'NightLight']
        self.assertEqual(self.items(), rest)
        self.assertEqual(self.calls(), ['bar set omarchy.indicators items ' + json.dumps(rest) + ' --json'])
        self.assertEqual(json.loads(self.memory.read_text()), dict(entry='NightLight', index=4))
        self.assertEqual(indicator.status(), 'hidden')
        self.assertEqual(indicator.show(), dict(indicator='shown', note=indicator.SHOWN))
        self.assertEqual(self.items(), DEFAULTS)
        self.assertFalse(self.memory.exists())
        self.assertEqual(indicator.status(), 'shown')
        # The bar's other widgets stay as they were.
        layout = json.loads(self.shell.read_text())['bar']['layout']
        self.assertEqual([[e['id'] for e in layout[k]] for k in ('left', 'right')],
                         [['omarchy.clock'], ['omarchy.indicators', 'passport0819.sunshift']])

    def test_an_entry_with_settings_of_its_own_comes_back_as_it_was(self):
        entry = dict(id='NightLight', size=2)
        self.bar(items=['Dnd', entry, 'StayAwake'])
        indicator.hide()
        self.assertEqual(self.items(), ['Dnd', 'StayAwake'])
        self.assertEqual(json.loads(self.memory.read_text()), dict(entry=entry, index=1))
        indicator.show()
        self.assertEqual(self.items(), ['Dnd', entry, 'StayAwake'])

    def test_the_remembered_place_is_kept_within_the_list(self):
        self.bar(items=['Dnd'])
        self.memory.parent.mkdir(parents=True)
        for index, items in ((7, ['Dnd', 'NightLight']), (-3, ['NightLight', 'Dnd'])):
            with self.subTest(index=index):
                self.bar(items=['Dnd'])
                self.memory.write_text(json.dumps(dict(entry='NightLight', index=index)))
                indicator.show()
                self.assertEqual(self.items(), items)

    def test_without_a_memory_it_goes_after_what_comes_before_it_in_omarchys_order(self):
        for items, after in ((['Dnd', 'PasswordlessSudo', 'StayAwake'], ['Dnd', 'PasswordlessSudo', 'NightLight', 'StayAwake']),
                             (['Reminder', 'Mine', 'Dnd'], ['Reminder', 'NightLight', 'Mine', 'Dnd']),
                             (['Dnd', 'Mine'], ['NightLight', 'Dnd', 'Mine'])):
            with self.subTest(items=items):
                self.bar(items=items)
                self.assertEqual(indicator.show()['indicator'], 'shown')
                self.assertEqual(self.items(), after)
        # A memory that cannot be read counts as none.
        self.memory.parent.mkdir(parents=True)
        for broken in ('{"entry": "Dnd", "index": 0}', '{"entry": "NightLight", "index": "1"}', '[', '{"entry": "NightLight", "index": true}'):
            with self.subTest(broken=broken):
                self.bar(items=['Dnd', 'StayAwake'])
                self.memory.write_text(broken)
                indicator.show()
                self.assertEqual(self.items(), ['NightLight', 'Dnd', 'StayAwake'])
                self.assertFalse(self.memory.exists())

    def test_never_a_second_night_light(self):
        self.bar(items=['NightLight', 'Dnd'])
        self.memory.parent.mkdir(parents=True)
        self.memory.write_text(json.dumps(dict(entry='NightLight', index=1)))  # added back by hand meanwhile
        self.assertEqual(indicator.show(), dict(indicator='shown', note=indicator.ALREADY_SHOWN))
        self.assertEqual(self.items(), ['NightLight', 'Dnd'])
        self.assertFalse(self.memory.exists())
        self.assertEqual(self.calls(), [])

    def test_hide_twice_changes_nothing_the_second_time(self):
        self.bar(items=['NightLight', 'Dnd'])
        indicator.hide()
        remembered = self.memory.read_text()
        self.assertEqual(indicator.hide(), dict(indicator='hidden', note=indicator.ALREADY_HIDDEN))
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.memory.read_text(), remembered)

    def test_the_only_indicator_stays(self):
        # An empty list would bring back all of Omarchy's indicators, the night light among them.
        self.bar(items=['NightLight'])
        with self.assertRaisesRegex(ValueError, 'only indicator'):
            indicator.hide()
        self.assertEqual((self.items(), self.calls(), self.memory.exists()), (['NightLight'], [], False))

    def test_without_indicators_in_the_bar_nothing_is_done(self):
        self.shell.write_text('{"bar": {"layout": {"left": [{"id": "omarchy.clock"}]}}}')
        before = self.shell.read_text()
        for act in (indicator.hide, indicator.show):
            self.assertEqual(act(), dict(indicator='absent', note=indicator.ABSENT))
        self.assertEqual((self.shell.read_text(), self.calls(), self.memory.exists()), (before, [], False))
        self.shell.unlink()
        self.assertEqual(indicator.hide()['indicator'], 'absent')
        self.shell.write_text('{"bar": ')
        for act in (indicator.hide, indicator.show):
            with self.assertRaisesRegex(ValueError, 'could not be read, so Sunshift changed nothing'):
                act()
        self.assertEqual(self.calls(), [])

    def test_a_bar_file_nested_too_deeply_counts_as_one_that_cannot_be_read(self):
        # robustheit-3: such a file raised RecursionError, from the JSON reader or, with valid JSON some 1100 levels
        # deep, from the search for the indicators in it. The whole panel then answered "Unexpected answer".
        nested = '{"a": ' * 1100 + '1' + '}' * 1100
        json.loads(nested)  # valid JSON: it is the search in it that goes too deep
        for content in (nested, '[' * 200000):
            with self.subTest(length=len(content)):
                self.shell.write_text(content)
                self.assertEqual(indicator.status(), 'absent')
                with self.assertRaisesRegex(ValueError, 'could not be read, so Sunshift changed nothing'):
                    indicator.current()
                for act in (indicator.hide, indicator.show):
                    with self.assertRaisesRegex(ValueError, 'could not be read, so Sunshift changed nothing'):
                        act()
                self.assertEqual(self.shell.read_text(), content)
        self.assertEqual(self.calls(), [])

    def test_a_memory_nested_too_deeply_is_no_memory(self):
        self.memory.parent.mkdir(parents=True, exist_ok=True)
        self.memory.write_text('[' * 200000)
        self.assertIsNone(indicator.remembered())

    def test_putting_the_memory_back_is_atomic_and_keeps_the_old_file_when_it_fails_midway(self):
        # Nothing changed in the bar (the only other indicator was taken out by hand meanwhile, so the ask is
        # refused), so the remembered layout is put back. That goes through a temporary copy and os.replace, so a failure leaves the old file whole.
        import os
        import stat
        self.bar()
        self.memory.parent.mkdir(parents=True, exist_ok=True)
        old = '{"entry": "NightLight", "index": 3}\n'  # what was remembered before this run
        self.memory.write_text(old)
        self.memory.chmod(0o640)
        self.meanwhile('["NightLight"]')
        real, replaced = os.replace, []

        def failing(source, target):
            # The first replace is the entry being remembered before the ask; the second puts the old file back.
            replaced.append(target)
            if len(replaced) == 2:
                raise OSError(28, 'No space left on device')
            return real(source, target)
        with mock.patch.object(os, 'replace', failing):
            with self.assertRaises(OSError):
                indicator.hide()
        self.assertEqual(len(replaced), 2)
        remembered = json.loads(self.memory.read_text())
        self.assertEqual(remembered['entry'], 'NightLight')  # whole, readable JSON: not truncated
        self.assertEqual(stat.S_IMODE(self.memory.stat().st_mode), 0o640)
        self.assertEqual([p.name for p in self.memory.parent.iterdir()], [self.memory.name])

    def test_a_busy_bar_is_asked_again(self):
        self.bar()
        (self.tmp / 'busy').write_text('2')
        indicator.hide()
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(indicator.status(), 'hidden')

    def meanwhile(self, change):
        """While the bar is busy with the first ask, something else changes its list of indicators."""
        (self.tmp / 'busy').write_text('1')
        (self.tmp / 'meanwhile').write_text(f'(.. | objects | select(.id? == "omarchy.indicators")) |= (.items |= ({change}))')

    def test_an_indicator_added_while_the_bar_was_busy_is_kept(self):
        # Each ask writes the list as it is then, not as it was at the click (review of 13.12., Codex F-002).
        self.bar(items=['Dnd', 'NightLight', 'StayAwake'])
        self.meanwhile('["Reminder"] + .')
        self.assertEqual(indicator.hide(), dict(indicator='hidden', note=indicator.HIDDEN))
        self.assertEqual(self.items(), ['Reminder', 'Dnd', 'StayAwake'])
        self.assertEqual(json.loads(self.memory.read_text()), dict(entry='NightLight', index=2))
        self.assertEqual(len(self.calls()), 2)

    def test_show_puts_it_into_the_list_as_it_is_now(self):
        self.bar(items=['Dnd', 'StayAwake'])
        self.memory.parent.mkdir(parents=True)
        self.memory.write_text(json.dumps(dict(entry='NightLight', index=1)))
        self.meanwhile('. + ["Reminder"]')
        self.assertEqual(indicator.show(), dict(indicator='shown', note=indicator.SHOWN))
        self.assertEqual(self.items(), ['Dnd', 'NightLight', 'StayAwake', 'Reminder'])
        self.assertFalse(self.memory.exists())

    def test_taken_out_or_put_back_by_hand_while_the_bar_was_busy(self):
        self.bar(items=['Dnd', 'NightLight', 'StayAwake'])
        self.memory.parent.mkdir(parents=True)
        self.memory.write_text('{"entry": "NightLight", "index": 0}\n')  # from an earlier hide
        self.meanwhile('map(select(. != "NightLight"))')
        self.assertEqual(indicator.hide(), dict(indicator='hidden', note=indicator.ALREADY_HIDDEN))
        self.assertEqual((self.items(), len(self.calls())), (['Dnd', 'StayAwake'], 1))
        self.assertEqual(self.memory.read_text(), '{"entry": "NightLight", "index": 0}\n')
        self.meanwhile('["NightLight"] + .')
        self.assertEqual(indicator.show(), dict(indicator='shown', note=indicator.ALREADY_SHOWN))
        self.assertEqual((self.items(), len(self.calls())), (['NightLight', 'Dnd', 'StayAwake'], 2))
        self.assertFalse(self.memory.exists())

    def test_a_list_written_right_after_is_read_back_and_both_changes_stay(self):
        # Astra on 2.0, open risks (R2): another program writes the list it read before Sunshift's ask, plus an
        # indicator of its own, right after the bar took Sunshift's list. Read back, the night light is there again:
        # it is taken out once more from that list, and the other program's indicator stays.
        import subprocess
        run = subprocess.run

        def other(*args, **kwargs):
            done = run(*args, **kwargs)
            if len(self.calls()) == 1:
                self.bar(items=['Reminder', 'Dnd', 'NightLight', 'StayAwake'])
            return done
        self.bar(items=['Dnd', 'NightLight', 'StayAwake'])
        with mock.patch.object(subprocess, 'run', other):
            self.assertEqual(indicator.hide(), dict(indicator='hidden', note=indicator.HIDDEN))
        self.assertEqual(self.items(), ['Reminder', 'Dnd', 'StayAwake'])
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(json.loads(self.memory.read_text()), dict(entry='NightLight', index=2))

    def test_an_ask_that_ran_out_of_time_but_was_carried_out_counts(self):
        # The bar may still carry out an ask it did not answer in time: the next look finds it done.
        import subprocess
        run = subprocess.run

        def late(*args, **kwargs):
            done = run(*args, **kwargs)
            if len(self.calls()) == 1:
                raise subprocess.TimeoutExpired(args[0], 10)
            return done
        self.bar(items=['Dnd', 'NightLight', 'StayAwake'])
        with mock.patch.object(subprocess, 'run', late):
            self.assertEqual(indicator.hide(), dict(indicator='hidden', note=indicator.HIDDEN))
            self.assertEqual(json.loads(self.memory.read_text()), dict(entry='NightLight', index=1))
            self.assertEqual(len(self.calls()), 1)  # found done, not asked again
            (self.tmp / 'omarchy-calls').unlink()
            self.assertEqual(indicator.show(), dict(indicator='shown', note=indicator.SHOWN))
            self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.items(), ['Dnd', 'NightLight', 'StayAwake'])
        self.assertFalse(self.memory.exists())

    def aged(self, seconds=3600):
        """The memory as it is when the hide that wrote it is long over."""
        import os
        import time
        os.utime(self.memory, (time.time() - seconds,) * 2)

    def test_an_icon_seen_shown_again_is_no_longer_remembered_as_hidden_by_sunshift(self):
        # files-5: hidden with the button, put back in Omarchy's settings, later hidden there again: that is the user's
        # own hide, and removing Sunshift must not undo it.
        self.bar(items=['Dnd', 'NightLight', 'StayAwake'])
        indicator.hide()
        self.aged()
        self.assertEqual(indicator.status(), 'hidden')
        self.assertIsNotNone(indicator.remembered())  # hidden by Sunshift and still hidden
        self.bar(items=['Dnd', 'NightLight', 'StayAwake'])
        self.assertEqual(indicator.status(), 'shown')
        self.assertIsNone(indicator.remembered())
        self.assertFalse(self.memory.exists())

    def test_the_panel_looking_while_a_hide_runs_does_not_forget_the_entry(self):
        # The entry is remembered before the bar is asked, so for as long as a busy bar takes it is still shown.
        import subprocess
        run, seen = subprocess.run, []

        def looked_at(*args, **kwargs):
            seen.append(indicator.status())
            return run(*args, **kwargs)
        self.bar(items=['Dnd', dict(id='NightLight', size=2)])
        with mock.patch.object(subprocess, 'run', looked_at):
            indicator.hide()
        self.assertEqual(seen, ['shown'])
        self.assertEqual(indicator.remembered(), dict(entry=dict(id='NightLight', size=2), index=1))

    def test_a_memory_that_cannot_be_deleted_does_not_change_the_answer(self):
        self.bar()
        self.memory.parent.mkdir(parents=True)
        self.memory.write_text('{"entry": "NightLight", "index": 0}\n')
        self.aged()
        with mock.patch.object(indicator.Path, 'unlink', side_effect=PermissionError):
            self.assertEqual(indicator.status(), 'shown')

    def out_of_time(self, *carried_out):
        """The bar answers no ask in time; for each one, whether it carries it out all the same."""
        import subprocess
        run, left = subprocess.run, list(carried_out)

        def late(*args, **kwargs):
            if left.pop(0):
                run(*args, **kwargs)
            raise subprocess.TimeoutExpired(args[0], 10)
        return mock.patch.object(subprocess, 'run', late)

    def test_the_last_ask_carried_out_after_its_time_counts(self):
        # files-6: the patience was over, so the answer was "was not changed", and the entry was forgotten.
        self.env(SUNSHIFT_BAR_PATIENCE='0')  # ask once
        entry = dict(id='NightLight', color='#ff0000')
        self.bar(items=['Dnd', entry, 'StayAwake'])
        with self.out_of_time(True, True):
            self.assertEqual(indicator.hide(), dict(indicator='hidden', note=indicator.HIDDEN))
            self.assertEqual(indicator.remembered(), dict(entry=entry, index=1))
            self.assertEqual(indicator.show(), dict(indicator='shown', note=indicator.SHOWN))
        self.assertEqual(self.items(), ['Dnd', entry, 'StayAwake'])
        self.assertFalse(self.memory.exists())

    def test_an_ask_the_bar_may_still_carry_out_keeps_the_entry_remembered(self):
        self.env(SUNSHIFT_BAR_PATIENCE='0')
        entry = dict(id='NightLight', color='#ff0000')
        self.bar(items=['Dnd', entry])
        with self.out_of_time(False), self.assertRaisesRegex(ValueError, 'may still change it'):
            indicator.hide()
        self.assertEqual(indicator.remembered(), dict(entry=entry, index=1))
        self.bar(items=['Dnd'])  # the bar gets to it now
        with self.out_of_time(False), self.assertRaisesRegex(ValueError, 'may still change it'):
            indicator.show()
        self.assertEqual(indicator.remembered(), dict(entry=entry, index=1))
        self.bar(items=['Dnd', entry])
        self.aged()
        indicator.status()
        self.assertIsNone(indicator.remembered())  # and it is forgotten once the icon stays

    def test_a_bar_file_that_breaks_after_a_late_ask_keeps_the_entry_remembered(self):
        import subprocess

        def breaks(*args, **kwargs):
            self.shell.write_text('{"bar": ')
            raise subprocess.TimeoutExpired(args[0], 10)
        self.bar(items=['Dnd', 'NightLight'])
        with mock.patch.object(subprocess, 'run', breaks), self.assertRaisesRegex(ValueError, 'could not be read'):
            indicator.hide()
        self.assertEqual(indicator.remembered(), dict(entry='NightLight', index=1))

    def test_a_bar_that_does_not_answer_changes_nothing(self):
        self.env(SUNSHIFT_BAR_PATIENCE='0')  # ask once
        self.bar(items=['NightLight', 'Dnd'])
        self.memory.parent.mkdir(parents=True)
        self.memory.write_text('{"entry": "NightLight", "index": 0}\n')  # from an earlier hide
        (self.tmp / 'busy').write_text('5')
        with self.assertRaisesRegex(ValueError, 'did not answer'):
            indicator.hide()
        self.assertEqual(self.memory.read_text(), '{"entry": "NightLight", "index": 0}\n')
        self.memory.unlink()
        with self.assertRaisesRegex(ValueError, 'did not answer'):
            indicator.hide()
        self.assertFalse(self.memory.exists())
        self.bar(items=['Dnd'])
        self.memory.write_text('{"entry": "NightLight", "index": 0}\n')
        with self.assertRaisesRegex(ValueError, 'did not answer'):
            indicator.show()
        self.assertTrue(self.memory.exists())  # kept for the next try
        self.assertEqual(self.items(), ['Dnd'])

    def test_the_command_and_the_panel_data(self):
        def command(*words):
            out = io.StringIO()
            with mock.patch.object(sys, 'argv', ['sunshift', *words]), contextlib.redirect_stdout(out):
                try:
                    sunshift.main()
                except SystemExit as done:
                    return done.code, json.loads(out.getvalue())
            return 0, json.loads(out.getvalue())
        self.assertEqual(command('indicator', 'status'), (0, dict(ok=True, indicator='absent')))
        self.assertEqual(sunshift.indicator_status(), 'absent')
        self.bar()
        self.assertEqual(command('indicator', 'status'), (0, dict(ok=True, indicator='shown')))
        self.assertEqual(command('indicator', 'hide'), (0, dict(ok=True, indicator='hidden', note=indicator.HIDDEN)))
        self.assertEqual(sunshift.indicator_status(), 'hidden')
        self.assertEqual(command('indicator', 'show'), (0, dict(ok=True, indicator='shown', note=indicator.SHOWN)))
        self.bar(items=['NightLight'])
        code, answer = command('indicator', 'hide')
        self.assertEqual((code, answer['ok'], answer['error']), (1, False, indicator.ONLY))
        for words in (('indicator',), ('indicator', 'toggle'), ('indicator', 'hide', 'now')):
            with self.subTest(words=words), self.assertRaises(SystemExit) as refused, \
                    contextlib.redirect_stderr(io.StringIO()):
                self.refused(words)
            self.assertEqual(refused.exception.code, 2)

    def refused(self, words):
        with mock.patch.object(sys, 'argv', ['sunshift', *words]):
            sunshift.main()


if __name__ == '__main__':
    unittest.main()
