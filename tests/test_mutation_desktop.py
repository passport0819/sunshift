"""Tests for what the mutation run (tools/mutation.py, L12 of the 2.1 review) found nobody checked in desktop.py and
screens.py: how a helper's output is kept off the screen, the steps of the wait for a fade, the limits of a brightness and
of the night-light key, the places of hyprsunset's own settings, and the words the panel shows when the helper for single
screens cannot be had. Each test names the behaviour, not the mutant."""
import errno
import importlib.util
import os
from pathlib import Path
import struct
import socket
import subprocess
import sys
import types
import unittest
from unittest import mock

from common import ROOT, TempCase, sunshift
import desktop  # noqa: E402  (common puts the program's folder on the path)
import screens  # noqa: E402

NOW = 1_800_000_000.0


class OutputStaysOffTheScreen(TempCase):
    """The helper programs the daemon asks must not write into the daemon's own output."""

    def fake(self, name):
        folder = self.tmp / 'fakes'
        folder.mkdir(exist_ok=True)
        (folder / name).write_text('#!/bin/bash\necho "leaked by ' + name + '"\nexit 0\n')
        (folder / name).chmod(0o755)
        self.env(PATH=self.path(folder))

    def written_to_stdout(self, call):
        """What call() wrote to the program's own standard output (file number 1), and what it returned."""
        sys.stdout.flush()
        target = self.tmp / 'stdout-of-the-test'
        saved = os.dup(1)
        with open(target, 'wb') as file:
            os.dup2(file.fileno(), 1)
            try:
                result = call()
            finally:
                os.dup2(saved, 1)
                os.close(saved)
        return result, target.read_bytes()

    def test_the_answer_of_pgrep_is_read_and_never_left_to_the_screen(self):
        self.fake('pgrep')
        result, written = self.written_to_stdout(desktop.hyprsunset_runs)
        self.assertIs(result, True)
        self.assertEqual(written, b'')

    def test_the_answer_of_pkill_is_read_and_never_left_to_the_screen(self):
        self.fake('pkill')
        with mock.patch.object(sunshift, 'hyprsunset_runs', lambda: False), mock.patch.object(desktop, 'start_hyprsunset', lambda: True), \
                mock.patch.object(desktop, 'hyprsunset_answers', lambda *a: True):
            result, written = self.written_to_stdout(desktop.restart_colors)
        self.assertIs(result, True)
        self.assertEqual(written, b'')


class EndingAProcess(unittest.TestCase):
    def test_a_process_that_does_not_go_away_does_not_hold_the_daemon_up(self):
        # processes-4: the wait after SIGKILL had no limit, so one the kernel cannot end hung the daemon.
        process = mock.Mock()
        process.wait.side_effect = lambda timeout: (_ for _ in ()).throw(subprocess.TimeoutExpired('helper', timeout))
        self.assertIsNone(desktop.stop_process(process))
        self.assertEqual([call[0] for call in process.method_calls], ['terminate', 'wait', 'kill', 'wait'])


class StartingHyprsunset(TempCase):
    def test_a_launcher_that_ended_is_forgotten_and_one_that_runs_is_kept(self):
        ended, running = mock.Mock(), mock.Mock()
        ended.poll.return_value, running.poll.return_value = 0, None
        sunshift._started[:] = [ended, running]
        self.addCleanup(sunshift._started.clear)
        with mock.patch.object(desktop.shutil, 'which', lambda name: None):
            self.assertIs(desktop.start_hyprsunset(), False)
        self.assertEqual(sunshift._started, [running])


class WatchAndSleeper(TempCase):
    def setUp(self):
        super().setUp()
        self.folder = self.tmp / 'watched'
        self.folder.mkdir()

    def sleeper(self):
        found = desktop.Sleeper({str(self.folder): {'a.json'}})
        self.addCleanup(found.close)
        return found

    def test_a_watch_that_was_not_asked_knows_no_full_screen_mode(self):
        watch = desktop.Watch()
        self.assertEqual(watch.mode, 0)
        self.assertIsNone(sunshift.fullscreen_app(dict(pause_fullscreen=True), 'game', watch.mode))

    def test_an_event_that_does_not_say_a_watch_ended_is_not_taken_for_one(self):
        found = self.sleeper()
        (wd,) = found.wds
        # inotify's IN_ACCESS (1): not asked for, and not the end of a watch.
        with mock.patch('os.read', lambda fd, size: struct.pack('iIII', wd, 1, 0, 0)):
            self.assertIs(found.file_events(), False)
        self.assertEqual(list(found.wds), [wd], 'the watch is still there')
        # IN_IGNORED (0x8000): the watch is gone, which is a change.
        with mock.patch('os.read', lambda fd, size: struct.pack('iIII', wd, 0x8000, 0, 0)):
            self.assertIs(found.file_events(), True)

    def test_the_timer_is_armed_for_the_first_second_at_the_earliest_and_never_disarmed(self):
        found = self.sleeper()
        with mock.patch.object(desktop._clock, 'time', lambda: 0.0), mock.patch.object(os, 'timerfd_settime') as settime:
            found.arm(0)
        self.assertEqual(settime.call_args.kwargs['initial'], 1.0)

    def test_a_suspend_during_the_round_before_the_wait_ends_it_at_once(self):
        # F-410: the timer was armed after that suspend, so it does not say so; the wait would last its five minutes.
        found = self.sleeper()
        found.slept = 100.
        for clock, why in ((100., 'time'), (100.4, 'time'), (101., 'clock'), (3700., 'clock')):
            with self.subTest(clock=clock), mock.patch.object(sunshift, 'asleep_so_far', lambda clock=clock: clock):
                self.assertEqual(found.wait(None, .05, desktop.Watch()), (None, False, why))

    def test_a_timer_the_kernel_cancelled_ends_the_wait_as_a_changed_clock(self):
        # What a resume does to a timer armed with TFD_TIMER_CANCEL_ON_SET: it is readable, and reading it fails.
        found, real = self.sleeper(), os.read

        def read(fd, size):
            if fd == found.timer:
                raise OSError(errno.ECANCELED, 'the clock was set')
            return real(fd, size)
        with mock.patch('os.read', read):
            self.assertEqual(found.wait(None, .05, desktop.Watch()), (None, False, 'clock'))

    def test_a_timer_cancelled_before_it_is_armed_again_does_not_end_the_daemon(self):
        # F-411: a wake that another event reported first (a screen, a window) leaves the cancelled timer unread, and
        # the kernel answers the next timerfd_settime with ECANCELED. Before, that ended the daemon: screens neutral.
        found = self.sleeper()
        with mock.patch.object(os, 'timerfd_settime', side_effect=OSError(errno.ECANCELED, 'canceled')):
            self.assertEqual(found.wait(None, 60, desktop.Watch()), (None, False, 'clock'))
        with mock.patch.object(os, 'timerfd_settime', side_effect=OSError(errno.EINVAL, 'invalid')), self.assertRaises(OSError):
            found.arm(1)

    def test_a_sleep_that_runs_out_ends_as_time_without_a_screen_plugged_in_and_keeps_its_socket(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        found = self.sleeper()
        found.timer = None
        self.assertEqual(found.wait(left, 0.01, desktop.Watch()), (left, False, 'time'))
        self.assertEqual(found.wait(None, 0.01, desktop.Watch()), (None, False, 'time'))


class WaitForAFade(TempCase):
    def wait(self, temperature=lambda t: 4000, gamma=lambda t: 100, events=((NOW + 500, 'sunrise', None),)):
        with mock.patch.object(desktop, 'schedule_temperature', lambda c, now, events=None: temperature(now - NOW)), \
                mock.patch.object(desktop, 'schedule_gamma', lambda c, now, events=None: gamma(now - NOW)), \
                mock.patch.object(desktop, 'bedtime_starts', lambda *a: []):
            return desktop.schedule_wait({}, NOW, list(events))

    def test_the_wait_is_the_longest_of_the_steps_before_the_colour_has_moved_by_4_kelvin(self):
        # The colour moves by 4 K from this many seconds on: the wait ends at the last step before that.
        for moves_from, expected in ((1, 1), (2, 1), (3, 2), (4, 2), (5, 4), (8, 4), (9, 8), (15, 8), (16, 15), (30, 15), (31, 30), (60, 30), (61, 500)):
            with self.subTest(moves_from=moves_from):
                self.assertEqual(self.wait(temperature=lambda t, moves_from=moves_from: 4000 + (4 if t >= moves_from else 0)), expected)

    def test_a_colour_that_moves_in_the_future_and_not_in_the_past_is_found_in_the_future(self):
        # Looking a step back instead of ahead would see the same colour at every step.
        self.assertEqual(self.wait(temperature=lambda t: 4000 + (4 if t >= 5 else 0)), 4)
        self.assertEqual(self.wait(temperature=lambda t: 4000 + (4 if t <= -1 else 0)), 500)

    def test_a_brightness_that_moves_by_one_percent_ends_the_wait_as_well(self):
        for moves_from, expected in ((1, 1), (2, 1), (5, 4), (31, 30)):
            with self.subTest(moves_from=moves_from):
                self.assertEqual(self.wait(gamma=lambda t, moves_from=moves_from: 100 + (1 if t >= moves_from else 0)), expected)
        self.assertEqual(self.wait(gamma=lambda t: 100 + (1 if t <= -1 else 0)), 500)

    def test_a_quiet_colour_is_waited_for_until_the_next_event_at_least_a_second_and_otherwise_an_hour(self):
        self.assertEqual(self.wait(), 500)
        self.assertEqual(self.wait(events=[(NOW + .25, 'sunrise', None)]), 1.0)
        self.assertEqual(self.wait(events=[(NOW - 10, 'sunrise', None)]), 3600.0)

    def test_the_wait_for_the_slow_start_of_a_fade_is_a_minute(self):
        self.assertEqual(self.wait(temperature=lambda t: 4000 + (3 if t >= 1 else 0)), 60)


class BrightnessAndKey(TempCase):
    def gamma(self, answer):
        with mock.patch.object(sunshift, 'ipc', lambda *a: answer):
            return desktop.screen_gamma()

    def test_the_brightness_of_the_screen_is_a_percent_from_nothing_up_to_two_hundred(self):
        for answer, expected in (('0', 0), ('0.4', 0), ('100.6', 101), ('200', 200), ('200.4', None), ('201', None), ('300', None),
                                 ('-5', None), ('-0.4', None), ('nan', None), ('inf', None), ('-inf', None), ('no', None)):
            with self.subTest(answer=answer):
                self.assertEqual(self.gamma(answer), expected)

    def test_a_colour_found_foreign_up_to_three_seconds_ago_is_the_key_and_one_before_or_later_is_not(self):
        for since, expected in ((0, True), (0.5, True), (3.0, True), (3.5, False), (-1, False), (None, False)):
            with self.subTest(since=since):
                self.assertIs(desktop.key_pressed(4000, 4000, since), expected)
        self.assertIs(desktop.key_pressed(6500, 4000, None), True)
        self.assertIs(desktop.key_pressed(4000, None, None), False)


class HyprsunsetsOwnSettings(TempCase):
    def conf(self, content):
        path = self.tmp / 'hypr' / 'hyprsunset.conf'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_the_settings_are_read_from_the_hypr_folder_beside_the_sunshift_settings(self):
        path = self.conf(b'profile {\n    time = 07:30\n}\n')
        self.assertEqual(desktop.hyprsunset_conf(), path)
        self.assertEqual(desktop.read_profile_times(), [7 * 60 + 30])

    def test_a_settings_file_with_a_byte_that_is_no_text_still_gives_its_times(self):
        self.conf(b'# \xff\xfe\ntime = 07:30\n\xff\n')
        self.assertEqual(desktop.read_profile_times(), [450])

    def test_without_the_file_there_are_no_times(self):
        self.assertEqual(desktop.read_profile_times(), [])


class ScreensOfTheirOwn(TempCase):
    def setUp(self):
        super().setUp()
        import ctm
        self.ctm = ctm

    def test_the_helper_for_single_screens_is_the_file_beside_the_program_also_when_the_variable_is_empty(self):
        spec = importlib.util.spec_from_file_location('screens_again', ROOT / 'share' / 'screens.py')
        for value in (None, ''):
            with self.subTest(value=value), mock.patch.dict(os.environ):
                os.environ.pop('SUNSHIFT_CTM_HELPER', None)
                if value is not None:
                    os.environ['SUNSHIFT_CTM_HELPER'] = value
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                self.assertEqual(module.CTM_HELPER, str(ROOT / 'share' / 'ctm.py'))
                self.assertTrue(Path(module.CTM_HELPER).is_file())
        with mock.patch.dict(os.environ, SUNSHIFT_CTM_HELPER='/x/stand-in.py'):
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.assertEqual(module.CTM_HELPER, '/x/stand-in.py')

    def test_without_the_extra_package_the_panel_says_what_to_install_and_that_nothing_is_active(self):
        with mock.patch.object(self.ctm, 'available', lambda: False):
            shown = sunshift.screens_info(sunshift.DEFAULT, {})
        self.assertEqual(shown, dict(available=False, list=[], active=False, error=None,
                                     hint='To leave one screen without the filter, for example a TV, install the extra package python-pywayland.'))

    def test_a_helper_left_waiting_by_the_daemon_before_is_looked_for_once_and_not_every_round(self):
        asked = []

        def ask(request):
            asked.append(request)
            return None
        each = sunshift.EachScreen(lambda: None, ask)
        with mock.patch.object(self.ctm, 'available', lambda: True):
            for now in (0, 1, 2):
                each.step([], now)
        self.assertEqual(asked, [f'sunshift keeper {os.getpid()}'])

    def test_a_new_helper_has_missed_no_answer(self):
        self.assertEqual(sunshift.EachScreen(lambda: None, lambda request: None).missed, 0)


if __name__ == '__main__':
    unittest.main()
