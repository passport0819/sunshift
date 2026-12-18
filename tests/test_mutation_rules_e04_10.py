"""Tests for the survivors of the mutation run (tools/mutation.py, L12 of the 2.1 review) that an earlier judgement called
harmless (a returned truth value, a buffer size, a loop range, a file permission, a JSON flag) but that a user, a file on
disk or another program can see: which days the schedule asks for, where an empty day sits, the permission of the lock
files and of the copy of broken settings, the raw text of the command line's JSON, a Sleeper that has to work with file
number 0, the warning when the wake-up pipe is full, and the lines of the old menu file with a non-ASCII home folder.
Each test names the behaviour, not the mutant."""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from common import ROOT, TempCase, solar, sunshift

ZURICH = dict(name='Zurich', latitude=47.37, longitude=8.54, timezone='Europe/Zurich')
ZONE = ZoneInfo('Europe/Zurich')


def solar_config(**changes):
    return dict(sunshift.validate({}), mode='solar', location=ZURICH, **changes)


def midnight(date):
    return dt.datetime.combine(date, dt.time(), tzinfo=ZONE).timestamp()


class DaysOfTheSchedule(TempCase):
    def test_the_schedule_asks_for_three_days_back_and_three_ahead_and_no_more(self):
        # Four days into January the day four days back lies in last year: its calendar would be built (and kept on the
        # disk) for a day no schedule uses.
        asked = []

        def day(state, location, date):
            asked.append(date)
            return dict(sunrise=midnight(date) + 7 * 3600, sunset=midnight(date) + 17 * 3600, dawn=None, dusk=None)
        self.patch(solar, 'day', day)
        now = dt.datetime(2027, 1, 4, 12, tzinfo=ZONE).timestamp()
        events = sunshift.schedule_events(solar_config(), now)
        self.assertEqual(sorted(asked), [dt.date(2027, 1, number) for number in range(1, 8)])
        self.assertEqual(len(events), 14)

    def test_a_day_that_the_offsets_leave_empty_sits_at_the_middle_of_its_two_edges(self):
        # A short winter day with the morning moved six hours later and the evening six hours earlier: the morning
        # (16:00) would come after the evening (08:00). Such a day lasts no time, at the middle of the two (noon).
        def day(state, location, date):
            return dict(sunrise=midnight(date) + 10 * 3600, sunset=midnight(date) + 14 * 3600, dawn=None, dusk=None)
        self.patch(solar, 'day', day)
        c = solar_config(sunrise_offset=360, sunset_offset=-360)
        now = dt.datetime(2027, 1, 12, 12, tzinfo=ZONE).timestamp()
        events = sunshift.schedule_events(c, now)
        noons = [midnight(dt.date(2027, 1, 12) + dt.timedelta(days=offset)) + 12 * 3600 for offset in range(-3, 4)]
        self.assertEqual(events, [event for noon in noons for event in ((noon, 'sunrise', None), (noon, 'sunset', None))])


class PrivateFiles(TempCase):
    """The files that stay on the disk after the call are the user's own and nobody else's, whatever the umask."""

    def mode(self, path):
        return stat.S_IMODE(path.stat().st_mode)

    def open_umask(self):
        self.addCleanup(os.umask, os.umask(0))  # nothing is taken away from the mode that is asked for

    def test_the_lock_of_the_settings_is_for_the_user_alone(self):
        self.open_umask()
        with sunshift.config_lock():
            pass
        self.assertEqual(self.mode(sunshift.STATE / 'config.lock'), 0o600)

    def test_the_lock_of_the_saved_searches_is_for_the_user_alone(self):
        self.open_umask()
        with solar._CacheLock(self.tmp / 'searches'):
            pass
        self.assertEqual(self.mode(self.tmp / 'searches' / 'search-cache.lock'), 0o600)

    def test_the_copy_kept_of_broken_settings_is_for_the_user_alone(self):
        # The copy holds the place the user chose.
        self.open_umask()
        sunshift.CONFIG.mkdir(parents=True)
        (sunshift.CONFIG / 'config.json').write_text('{ not json')
        backup = sunshift.CONFIG / sunshift.repair_config()['backup']
        self.assertEqual(backup.read_text(), '{ not json')
        self.assertEqual(self.mode(backup), 0o600)


class CommandLineJson(TempCase):
    """What the commands print is JSON that people read in a terminal too: words with accents stay words."""

    def test_an_error_for_the_panel_names_a_place_with_its_accents(self):
        def work():
            raise ValueError('No place found for Zürich.')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            sunshift.answer(work)
        self.assertIn('Zürich', out.getvalue())
        self.assertEqual(json.loads(out.getvalue()), dict(ok=False, error='No place found for Zürich.'))

    def test_the_status_prints_text_as_it_is_and_not_as_escapes(self):
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=time.time(), place='Zürich'))
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['sunshift', 'status']), contextlib.redirect_stdout(out):
            sunshift.main()
        self.assertIn('"place": "Zürich"', out.getvalue())


class SleeperPlumbing(TempCase):
    """The sleep of the daemon in a process of its own, as the daemon runs."""

    def child(self, code, closed_stdin=False):
        env = dict(os.environ, XDG_RUNTIME_DIR=str(self.tmp / 'xdg-run'), XDG_STATE_HOME=str(self.tmp / 'xdg-state'),
                   XDG_CONFIG_HOME=str(self.tmp / 'xdg-config'))
        start = f'import sys; sys.path.insert(0, {str(ROOT / "share")!r})\nimport sunshift, desktop\n'
        command = [sys.executable, '-I', '-c', start + code]
        if closed_stdin:
            command = ['sh', '-c', 'exec "$@" <&-', 'sh', *command]
        return subprocess.run(command, capture_output=True, text=True, env=env, timeout=60)

    def test_a_daemon_started_with_its_standard_input_closed_still_watches_its_files(self):
        # The first file the system hands out is then number 0, which is a number like any other.
        done = self.child('sleeper = desktop.Sleeper({}); print(sleeper.fd); sleeper.close()', closed_stdin=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), '0')

    def test_a_full_wake_up_pipe_does_not_fill_the_log_with_warnings(self):
        # A signal that finds the pipe full is lost on purpose: the daemon is awake anyway.
        code = '''
import os, signal
signal.signal(signal.SIGUSR1, lambda *_: None)
sleeper = desktop.Sleeper({})
try:
    while True:
        os.write(sleeper.wake_w, b'x')
except BlockingIOError:
    pass
os.kill(os.getpid(), signal.SIGUSR1)
for _ in range(10000):
    pass
sleeper.close()
'''
        done = self.child(code)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, '')


class MenuOfTheOldVersion(TempCase):
    def test_the_lines_the_old_install_wrote_for_a_home_folder_with_accents_are_still_its_own(self):
        # The old installer wrote its shortcuts with the home folder's name as it is (jq does not escape accents).
        spec = importlib.util.spec_from_file_location('menu_of_1_9', ROOT / 'migration' / 'menu.py')
        menu = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(menu)
        self.env(HOME='/home/ümlaut')
        os.environ.pop('XDG_DATA_HOME', None)
        shortcuts = self.tmp / 'shortcuts.lua'
        shortcuts.write_text('o.bind("SUPER + ALT + N", "Sunshift: pause / resume", "\'/home/ümlaut/.local/bin/sunshift\' toggle")\n',
                             encoding='utf-8')
        self.assertEqual(menu.own_lines(shortcuts), 1, 'nothing in the file is the user\'s own')
        shortcuts.write_text(shortcuts.read_text(encoding='utf-8') + '-- my own line\n', encoding='utf-8')
        self.assertEqual(menu.own_lines(shortcuts), 0)


if __name__ == '__main__':
    unittest.main()
