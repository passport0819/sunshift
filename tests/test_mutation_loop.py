"""Tests for the daemon's loop (share/loop.py) that pin down what a mutation run found nobody checked (L12 of the 2.1
review, group "loop"). The daemon runs in this process with the clock, hyprctl and the Sleeper as stand-ins: after each round
a step of the test runs (it moves the clocks, writes a file, answers differently) and the test sees what the round wrote and
how long the daemon then waits. Each test names the behaviour, not the mutant."""
import datetime as dt
import json
import os
import signal
import subprocess
import time
import types
from unittest import mock

from common import TempCase, sunshift
import loop  # noqa: E402  (common puts the program's folder on the path)
import test_sunshift  # noqa: E402


class Socket:
    """Hyprland's event socket as far as the daemon sees it: it is there (true) and can be closed."""

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class EachScreenStandIn:
    """The screens' helper of the daemon, as a stand-in that says what it was asked."""

    def __init__(self, active=False):
        self.active, self.error, self.fd, self.wish = active, None, None, ()
        self.calls = []

    def step(self, neutral, now):
        return False

    def answered(self):
        pass

    def due(self, now):
        return None

    def unanswered(self, now):
        return False

    def hand_over(self):
        self.calls.append('hand_over')
        return True

    def stop(self):
        self.calls.append('stop')
        return False


class LoopCase(TempCase):
    """The daemon's rounds in this process. drive() runs them; each step passed to it runs after one round (while the
    daemon waits), moves self.mono (the monotonic clock) and self.now (the wall clock) with advance(), and may change
    what the stand-ins answer."""

    def setUp(self):
        super().setUp()
        self.env(TZ='Europe/Berlin')
        time.tzset()
        self.addCleanup(time.tzset)
        self.mono = 1000.
        self.now = dt.datetime(2026, 6, 1, 12, 0).timestamp()
        self.patch(sunshift.time, 'monotonic', lambda: self.mono)
        self.rounds, self.sent = [], []
        self.screen = dict(temperature='6500', gamma='100', identity='')
        self.socket, self.front, self.restart_answer, self.restarts = None, (None, 0), True, []
        self.event_calls = 0
        self.why, self.added, self.sleeper = 'time', False, None
        self.each, self.end_signal = None, signal.SIGTERM

    def advance(self, seconds=1.):
        self.mono += seconds
        self.now += seconds

    def at(self, hour, minute=0):
        self.now = dt.datetime(2026, 6, 1, hour, minute).timestamp()

    def hyprland_events(self):
        self.event_calls += 1
        return self.socket

    def ipc(self, *args):
        self.sent.append(args)
        if args == ('temperature',):
            return self.screen['temperature']
        if args == ('gamma',):
            return self.screen['gamma']
        if args == ('identity', 'get'):
            return self.screen['identity']
        return ''

    def restart_colors(self):
        self.restarts.append(len(self.rounds))
        return self.restart_answer

    def sleeping(self):
        case = self

        class Sleeper:
            fd, watching = None, False

            def __init__(self, folders, parent=None, refresh=None):
                self.version_changed = False
                case.sleeper = self

            def wait(self, sock, seconds, watch, check=None, children=(), screens=()):
                status = json.loads((sunshift.RUNTIME / 'status.json').read_text())
                case.rounds.append(types.SimpleNamespace(
                    status=status, seconds=seconds, check=check, screens=len(screens), watch=watch,
                    version_changed=self.version_changed, sent=len(case.sent), restarts=len(case.restarts),
                    events=case.event_calls))
                case.why, case.added = 'time', False
                try:
                    step = next(case.steps)
                except StopIteration:
                    signal.getsignal(case.end_signal)(case.end_signal, None)  # the bar's service ends it
                    return sock, False, 'time'
                step()
                why = case.why
                if why == 'event':  # what the real Sleeper says for a file that changed: the version's own is told apart
                    why = 'version' if self.version_changed else 'files'
                return sock, case.added, why

            def close(self):
                pass
        return Sleeper

    def drive(self, steps=(), config=None, prepare=None, **daemon_options):
        """Runs the daemon until the steps are used up, then ends it as the bar's service does. Returns what each round
        left (status, the wait it asked for, ...)."""
        sunshift.atomic_json(sunshift.CONFIG / 'config.json',
                             test_sunshift.config(**dict(dict(morning='07:00', evening='20:00'), **(config or {}))))
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.patch(sunshift, 'hyprland_events', self.hyprland_events)
        self.patch(sunshift, 'restart_colors', self.restart_colors)
        self.patch(sunshift, 'ensure_hyprsunset', lambda: True)
        self.patch(sunshift, 'ipc', self.ipc)
        self.patch(sunshift, 'front_info', lambda: self.front)
        self.patch(sunshift, 'Sleeper', self.sleeping())
        if self.each is not None:
            self.patch(loop, 'EachScreen', lambda: self.each)
        if prepare:
            prepare()
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGUSR1):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        self.steps = iter(steps)
        locks, flock = [], sunshift.fcntl.flock
        self.patch(sunshift.fcntl, 'flock', lambda file, how: (locks.append(file), flock(file, how))[1])
        try:
            with mock.patch.object(sunshift.time, 'time', lambda: self.now):
                sunshift.daemon(**daemon_options)
        finally:
            for lock in locks:
                lock.close()
        return self.rounds

    def backlight(self, level, actual=True):
        """A laptop's own screen at level percent, as the kernel shows it."""
        device = self.tmp / 'backlight' / 'intel_backlight'
        device.mkdir(parents=True, exist_ok=True)
        (device / 'max_brightness').write_text('100')
        (device / 'brightness').write_text(str(level))
        if actual:
            (device / 'actual_brightness').write_text(str(level))

    def told(self):
        """What hyprsunset was told until the last round's wait (not what the daemon sends when it ends)."""
        return self.sent[:self.rounds[-1].sent]

    def waits(self):
        return [r.seconds for r in self.rounds]

    def sets(self, name):
        """What was told to hyprsunset for name (a colour, a gamma), in order."""
        told = self.told() if self.rounds else self.sent
        return [args[1] for args in told if len(args) == 2 and args[0] == name]


class Beginning(LoopCase):
    """What the daemon does before its first round."""

    def test_a_quit_that_was_given_up_on_ends_it_with_the_code_the_bar_starts_it_again_for(self):
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)

        def give_up():
            (sunshift.RUNTIME / sunshift.QUIT).unlink()  # `quit` gave up waiting while the screens were reset
            return True
        self.restart_colors = give_up
        with self.assertRaises(SystemExit) as ended:
            self.drive([lambda: (sunshift.RUNTIME / sunshift.QUIT).write_text('')])
        self.assertEqual(ended.exception.code, 4)

    def test_the_status_of_versions_up_to_1_8_3_in_the_state_folder_is_taken_away_when_the_runtime_folder_is_another(self):
        self.patch(sunshift, 'RUNTIME', self.tmp / 'run')
        sunshift.STATE.mkdir(parents=True)
        old = sunshift.STATE / 'status.json'
        old.write_text('{}')
        self.drive([lambda: None])
        self.assertFalse(old.exists())
        self.assertTrue((sunshift.RUNTIME / 'status.json').exists())

    def test_a_colour_that_is_the_default_of_a_hyprsunset_started_with_identity_is_not_taken_for_the_screens(self):
        # hyprsunset started with --identity reports 6000 K while it shows the neutral colour.
        self.screen.update(temperature='6000', identity='true')
        rounds = self.drive([lambda: None])
        self.assertEqual(rounds[0].status['temperature'], 6500)

    def test_a_colour_that_hyprsunset_reports_without_identity_is_the_one_on_the_screen(self):
        self.screen.update(temperature='6000', identity='false')
        rounds = self.drive([lambda: None])
        self.assertEqual(rounds[0].status['temperature'], 6000)

    def test_a_brightness_left_by_a_sunshift_that_could_not_clean_up_is_brought_back_quickly(self):
        self.screen['gamma'] = '60'
        rounds = self.drive([self.advance, self.advance, self.advance, self.advance])
        self.assertEqual(rounds[0].seconds, .1, 'a quick fade, not one a second')
        self.assertEqual(rounds[0].status['brightness'], 60)
        self.assertEqual([r.status['brightness'] for r in rounds], [60, 74, 88, 100, 100])

    def test_a_brightness_of_zero_is_taken(self):
        self.screen['gamma'] = '0'
        self.drive([lambda: None])
        self.assertEqual(self.sets('gamma')[0], 0, 'brought back from black')

    def test_the_greatest_brightness_hyprsunset_knows_is_taken_too(self):
        self.screen['gamma'] = '200'
        rounds = self.drive([lambda: None])
        self.assertEqual(self.sets('gamma')[0], 200)
        self.assertEqual(rounds[0].status['brightness'], 200)

    def test_a_brightness_beyond_the_most_hyprsunset_knows_is_taken_for_none(self):
        self.screen['gamma'] = '201'
        rounds = self.drive([lambda: None])
        self.assertEqual(self.sets('gamma'), [])
        self.assertEqual(rounds[0].status['brightness'], 100)


class Updating(LoopCase):
    """`omarchy plugin update` changes the program on disk: the daemon ends with the code the bar starts the new one for,
    once the files have settled."""

    def setUp(self):
        super().setUp()
        self.version = ['v1']
        self.patch(loop, 'code_version', lambda: self.version[0])

    def new_version(self):
        self.version[0] = 'v2'

    def test_without_inotify_a_new_version_on_disk_is_found_by_looking_and_ends_it_after_the_files_settled(self):
        with self.assertRaises(SystemExit) as ended:
            self.drive([lambda: (self.new_version(), self.advance()), *[self.advance] * 6])
        self.assertEqual(ended.exception.code, sunshift.UPDATED)
        self.assertEqual(len(self.rounds), 4, 'found in the second round, three seconds (SETTLE) later it ends')

    def test_a_version_that_is_rolled_back_while_the_files_settle_changes_nothing(self):
        def rolled_back():
            self.version[0] = 'v1'
            self.advance()
        steps = [lambda: (self.new_version(), self.advance()), rolled_back, *[self.advance] * 5]
        self.drive(steps)
        self.assertEqual(len(self.rounds), 8, 'ended by the bar after the steps, not by the update')

    def test_the_sleeper_is_told_the_version_was_taken_and_other_files_do_not_start_the_wait_again(self):
        def version_event():
            self.new_version()
            self.sleeper.version_changed = True  # inotify saw the program's VERSION change
            self.why = 'event'
            self.advance()

        def settings_event():
            self.why = 'event'
            self.advance()
        with self.assertRaises(SystemExit) as ended:
            self.drive([version_event, *[settings_event] * 6])
        self.assertEqual(ended.exception.code, sunshift.UPDATED)
        self.assertFalse(self.rounds[1].version_changed, 'taken: the next change of another file is not taken for it')
        self.assertEqual(len(self.rounds), 4)


class NightLightKey(LoopCase):
    """Omarchy's night-light key: its script sets a colour of its own on hyprsunset and then says `refresh`."""

    def request(self):
        sunshift.atomic_json(sunshift.RUNTIME / sunshift.TOGGLE_REQUEST, {})

    def test_a_refresh_that_comes_just_after_a_foreign_colour_was_overwritten_is_the_key(self):
        # Someone set 5000 K behind Sunshift's back, the regular send over it found that, and the key's `refresh` follows
        # within the window: the screen shows Sunshift's own colour again by then, which alone would be no key.
        def foreign():
            self.advance(sunshift.REASSERT_EVERY)
            self.screen['temperature'] = '5000'

        def key():
            self.screen['temperature'] = '6500'
            self.request()
            self.advance()
        rounds = self.drive([foreign, key, self.advance])
        self.assertEqual([r.status['paused'] for r in rounds[:3]], [False, False, True])
        self.assertEqual(rounds[2].status['until'], dt.datetime(2026, 6, 1, 12, 0).timestamp() + sunshift.REASSERT_EVERY + 1 + 3600)

    def test_a_refresh_that_finds_the_colour_sunshift_set_and_no_foreign_moment_is_no_key(self):
        def ask():
            self.screen['temperature'] = '6500'
            self.request()
            self.advance()
        rounds = self.drive([ask, self.advance])
        self.assertEqual([r.status['paused'] for r in rounds], [False, False, False])
        self.assertFalse((sunshift.RUNTIME / sunshift.TOGGLE_REQUEST).exists(), 'the request is used up')

    def test_the_key_over_a_pause_for_an_app_fades_back_to_the_neutral_colour_quickly(self):
        self.front = ('mpv', 0)

        def key():
            self.screen['temperature'] = '4000'  # the script's colour over the neutral screen
            self.request()
            self.advance()
        rounds = self.drive([key, self.advance], config=dict(pause_apps=['mpv']))
        self.assertEqual((rounds[0].status['paused'], rounds[0].status['app']), (True, 'mpv'))
        self.assertEqual(rounds[1].status['temperature'], 4350, '350 K in the second since the round before')
        self.assertEqual(rounds[1].seconds, .1)


class WhatIsReadAgain(LoopCase):
    def test_hyprsunsets_own_profile_times_are_read_at_the_start_and_again_when_its_files_changed(self):
        reads = []
        self.patch(loop, 'read_profile_times', lambda: reads.append(self.now) or [])

        def file_changed():
            self.why = 'event'
            self.advance()
        counts = []

        def count(step):
            def run():
                counts.append(len(reads))
                step()
            return run
        self.drive([count(self.advance), count(file_changed), count(self.advance), count(self.advance)])
        self.assertEqual(counts, [1, 1, 2, 2], 'once at the start, not in a round that only came by the clock, again for a change')


class LateBrightness(LoopCase):
    """In the late stage a brightness the user sets counts until the morning."""
    late = dict(bedtime=True, bedtime_start='22:00', bedtime_night=2700, bedtime_brightness=60)

    def move(self, **changes):
        def step():
            sunshift.atomic_json(sunshift.CONFIG / 'config.json',
                                 test_sunshift.config(morning='07:00', evening='20:00', **self.late) | changes)
            self.advance()
        return step

    def test_the_brightness_moved_in_the_late_stage_is_noted(self):
        self.at(23, 30)
        self.drive([self.move(brightness=80), self.advance], config=self.late)
        self.assertTrue((sunshift.STATE / sunshift.LATE_BRIGHTNESS).exists())

    def test_another_slider_moved_in_the_late_stage_is_followed_but_notes_no_brightness(self):
        self.at(23, 30)
        rounds = self.drive([self.advance, self.move(night=3500), self.advance, self.advance], config=self.late)
        self.assertEqual(rounds[2].seconds, .1, 'followed at once')
        self.assertFalse((sunshift.STATE / sunshift.LATE_BRIGHTNESS).exists(), 'the colour of the night was moved, not the brightness')


class Fades(LoopCase):
    """What starts a quick fade, what a slow one, and what a colour sent says."""

    def start_at_night(self):
        self.at(23, 0)
        self.screen['temperature'] = '4000'  # already on the night colour

    def test_a_pause_that_begins_fades_to_the_neutral_colour_quickly(self):
        self.start_at_night()
        rounds = self.drive([lambda: (sunshift.pause_action('start', 30), self.advance()), self.advance, self.advance])
        self.assertEqual(rounds[0].status['temperature'], 4000)
        self.assertEqual(rounds[1].status['temperature'], 4350, '350 K in the second')
        self.assertEqual(rounds[1].seconds, .1)

    def test_a_pause_that_ends_fades_back_to_the_night_quickly_and_does_not_glide_like_a_hold(self):
        self.start_at_night()
        steps = [lambda: (sunshift.pause_action('start', 30), self.advance()), *[self.advance] * 10,
                 lambda: self.advance(1800), self.advance, self.advance]
        rounds = self.drive(steps)
        self.assertEqual([r.status['temperature'] for r in rounds[9:12]], [6500, 6500, 6500], 'neutral under the pause')
        self.assertEqual([r.status['paused'] for r in rounds[11:13]], [True, False])
        self.assertEqual(rounds[12].status['temperature'], 6150, 'at 350 K a second; a glide would be 40 K')
        self.assertEqual(rounds[12].seconds, .1)

    def test_the_neutral_colour_is_followed_by_identity_and_a_warmer_one_is_not(self):
        self.drive([self.advance])
        sets = [args for args in self.told() if args in (('temperature', 6500), ('identity',))]
        self.assertEqual(sets, [('temperature', 6500), ('identity',)])

    def test_a_warmer_colour_is_not_followed_by_identity(self):
        self.start_at_night()
        self.drive([self.advance])
        self.assertEqual([args for args in self.told() if args[0] == 'identity' and len(args) == 1], [])

    def test_a_screen_that_is_neutral_again_after_a_dimmed_start_gets_a_fresh_hyprsunset_and_the_colour_anew(self):
        self.screen['gamma'] = '60'
        self.drive([self.advance] * 5)
        self.assertEqual([r.status['brightness'] for r in self.rounds], [60, 74, 88, 100, 100, 100])
        self.assertEqual(self.restarts, [3], 'in the round the brightness is full again')
        self.assertEqual(self.told().count(('identity',)), 2, 'the colour at the start and the one after the restart')
        self.assertEqual(self.told().count(('temperature', 6500)), 2)

    def test_a_hyprsunset_that_is_not_ready_after_the_restart_gets_nothing_sent_into_it(self):
        self.screen['gamma'] = '60'

        def restart():
            self.restarts.append(len(self.rounds))
            self.screen['temperature'] = '6000'  # what a fresh hyprsunset says
            return False
        self.restart_colors = restart
        self.drive([self.advance] * 5)
        self.assertEqual(self.restarts, [3])
        self.assertEqual(self.told().count(('identity',)), 2, 'at the start, and in the round after the failed restart')
        self.assertEqual(self.told().count(('temperature', 6500)), 2)


class ScreenCame(LoopCase):
    """A screen that came (back) is bound again two seconds after it came, by a fresh hyprsunset."""

    def came(self):
        self.added = True
        self.advance()

    def setUp(self):
        super().setUp()
        self.socket = Socket()  # the event socket is there: the daemon may sleep as long as it likes

    def test_a_screen_that_came_is_bound_when_the_two_seconds_are_up_to_the_instant_and_no_earlier(self):
        rounds = self.drive([self.came, self.advance, self.advance, self.advance, self.advance])
        self.assertEqual(self.restarts, [3], 'two seconds after the clock stood at the end of the round it came in')
        self.assertEqual([r.seconds for r in rounds[1:3]], [2., 1.], 'the daemon wakes for it: restart_due - now')

    def test_the_fresh_hyprsunset_has_the_neutral_brightness_and_is_not_told_one_it_has(self):
        self.drive([self.came, self.advance, self.advance, self.advance, self.advance])
        self.assertEqual(self.sets('gamma'), [])

    def test_a_screen_that_the_helper_of_its_own_holds_is_not_given_a_fresh_hyprsunset(self):
        self.each = EachScreenStandIn(active=True)
        self.drive([self.came, self.advance, self.advance, self.advance, self.advance])
        self.assertEqual(self.restarts, [])
        self.assertEqual(self.told().count(('temperature', 6500)), 2, 'the colour is sent anew all the same')


class BrightnessElsewhere(LoopCase):
    """A brightness that someone else set (hyprctl by hand) is left as it is, until the user turns the screen up."""

    def setUp(self):
        super().setUp()
        self.backlight(30)

    def turn_up(self):
        self.backlight(100)
        self.advance()

    def answer_first(self, first):
        answers, real = [first], self.ipc

        def ipc(*args):
            if args == ('gamma',) and answers:
                return answers.pop()
            return real(*args)
        self.ipc = ipc

    def test_a_brightness_set_elsewhere_is_shown_and_left_and_taken_back_when_the_screen_is_turned_up(self):
        self.answer_first('100')  # at the start; the round after finds another
        self.screen['gamma'] = '80'
        rounds = self.drive([self.turn_up, self.advance])
        self.assertEqual(rounds[0].status['brightness'], 80)
        self.assertNotIn(('gamma', 100), self.sent[:rounds[0].sent], 'left as it is')
        self.assertEqual(rounds[1].status['brightness'], 100)
        self.assertEqual(self.sets('gamma'), [100], 'taken back to the full brightness at once')

    def test_a_screen_turned_up_with_full_brightness_on_the_colour_service_is_not_told_the_brightness_again(self):
        rounds = self.drive([self.turn_up, self.advance])
        self.assertEqual(rounds[1].status['brightness'], 100)
        self.assertEqual(self.sets('gamma'), [])


class Waits(LoopCase):
    """How long the daemon sleeps: until the first thing that is due."""

    def setUp(self):
        super().setUp()
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        self.socket = Socket()  # without it no sleep is longer than ten seconds

    def test_it_sleeps_until_the_colour_is_set_again_less_the_time_since_it_was_set(self):
        rounds = self.drive([self.advance, self.advance, lambda: self.advance(100), self.advance])
        again = sunshift.REASSERT_EVERY
        self.assertEqual([r.seconds for r in rounds], [again, again - 1, again - 2, again - 102, again - 103])

    def test_sleep_past_a_pause_and_then_set_the_clock_back(self):
        self.at(22)
        started = self.now
        pause = sunshift.STATE / 'pause.json'
        self.patch(sunshift, 'asleep_so_far', lambda: 3600 if self.now != started else 0)

        def wake():
            self.now += 3600  # one hour on the wall clock, no time passed on the monotonic clock

        def correct_clock():
            self.now = started + 30
            self.mono += 1

        rounds = self.drive([wake, correct_clock], prepare=lambda: sunshift.atomic_json(pause, dict(until=started + 60)))
        self.assertEqual([r.status['paused'] for r in rounds], [True, False, False])
        self.assertTrue(json.loads(pause.read_text())['ended'])
        self.assertLess(rounds[-1].status['temperature'], 6500)

    def wakes(self, steps, seconds=600, brightness=100, refused=0):
        """The evening's 4000 K are on the screen, then the computer sleeps; steps run after the wake. The stand-in keeps
        what the screen shows (self.screen) and refuses the first colours it is told after the wake. Returns the
        times since the wake at which the colour was told, and what the screen shows at the end."""
        self.at(22)
        self.screen.update(temperature='4000', gamma=str(brightness))
        slept, woke, tries, plain = [0], [], [refused], self.ipc
        self.patch(sunshift, 'asleep_so_far', lambda: slept[0])
        self.patch(sunshift, 'hyprsunset_runs', lambda: True)

        def ipc(*args):
            if len(args) == 2 and args[0] in ('temperature', 'gamma'):
                if woke and args[0] == 'temperature' and not shown:
                    told.append(self.mono - woke[0])
                if woke and tries[0]:
                    tries[0] -= 1
                    raise RuntimeError('no answer yet')
                self.screen[args[0]] = str(args[1])
            return plain(*args)

        def wake():
            self.now += seconds  # the wall clock went on, the monotonic one did not
            slept[0] += seconds
            woke.append(self.mono)
            self.screen.update(temperature='6500', gamma='100')  # the compositor lost the filter
        told, self.ipc = [], ipc
        shown = {}  # before the daemon ends: it sets the screen neutral then
        self.drive([self.advance, wake, *steps, lambda: shown.update(self.screen)], config=dict(night=4000, brightness=brightness))
        return told, (shown['temperature'], shown['gamma'])

    def test_after_a_wake_the_colour_and_brightness_come_back_at_once_and_are_set_again_while_the_screens_settle(self):
        # F-407 and F-410: the schedule has not changed, so nothing else says that the screen lost its filter.
        def step():
            self.advance(self.rounds[-1].seconds)
        self.socket = mock.Mock()  # Hyprland's events are there: nothing else asks for a round
        self.assertEqual(self.wakes([step] * 4, brightness=70), ([0, 2, 5, 15, 30], ('4000', '70')))
        self.assertEqual(self.waits()[2:7], [2, 3, 10, 15, sunshift.REASSERT_EVERY])  # then as ever

    def test_a_filter_lost_after_the_first_send_comes_back_with_the_next(self):
        # Omarchy switches the screen on a second after the wake, later than the daemon sends.
        def lost():
            self.advance(1)
            self.screen.update(temperature='6500', gamma='100')
        self.assertEqual(self.wakes([lost, self.advance], brightness=70)[1], ('4000', '70'))

    def test_a_send_refused_at_the_wake_is_tried_again_in_the_next_round(self):
        # Before, the round that failed took the wake with it, and the screen stayed neutral for up to five minutes.
        self.assertEqual(self.wakes([self.advance] * 2, refused=1), ([0, 1, 2], ('4000', '100')))

    def test_a_sleep_of_a_second_counts_as_one(self):
        self.assertEqual(self.wakes([self.advance], seconds=1)[1], ('4000', '100'))

    def test_a_neutral_screen_is_told_neutral_again_without_6500_kelvin_in_between(self):
        # Measured on 22.12.: hyprsunset's 6500 K has 2 % less blue than neutral, so each reassertion by day showed that
        # for half a second (F-420). Only a hyprsunset that stands elsewhere is told both.
        told = []

        def reassertion(elsewhere=False):
            if elsewhere:
                self.screen['temperature'] = '3000'  # somebody else set it
            self.sent.clear()
            self.advance(sunshift.REASSERT_EVERY)

        def look():
            told.append([args for args in self.sent if args in (('temperature', 6500), ('identity',))])
        self.drive([self.advance, reassertion, look, lambda: reassertion(True), look])
        self.assertEqual(told, [[('identity',)], [('temperature', 6500), ('identity',)]])

    def test_a_start_by_day_finds_the_screen_neutral_and_leaves_it_so(self):
        # A restart of the bar by day showed hyprsunset's 6500 K for half a second (F-420, left in 2.2 to 2.4).
        for screen, first in ((dict(temperature='6500', identity='true'), [('identity',)]),
                              (dict(temperature='6500', identity='false'), [('temperature', 6500), ('identity',)]),
                              # Started with --identity it names 6000 K: Omarchy's night light reads the number.
                              (dict(temperature='6000', identity='true'), [('temperature', 6500), ('identity',)])):
            with self.subTest(screen=screen):
                self.sent.clear()
                self.rounds.clear()
                self.screen.update(screen)
                self.drive([self.advance])
                self.assertEqual([args for args in self.told() if args in (('temperature', 6500), ('identity',))], first)

    def test_a_colour_set_between_the_start_and_the_first_send_is_seen(self):
        # External review of 2.4.2, F-004 and F-014: the start remembered "neutral", and 6500 K was not sent.
        self.screen.update(temperature='6500', identity='true')

        def other():
            self.screen.update(temperature='4000', identity='false')
            (sunshift.CONFIG / 'config.json').write_text(json.dumps(test_sunshift.config(morning='07:00', evening='20:00')))
            self.advance()
        self.drive([other, self.advance], prepare=lambda: (sunshift.CONFIG / 'config.json').write_text('{broken'))
        self.assertIn(('temperature', 6500), self.told())

    def test_a_helper_taken_over_by_day_is_not_sent_through_6500(self):
        # External review of 2.4.2, F-001.
        self.each = EachScreenStandIn(active=True)
        self.each.step = mock.Mock(side_effect=[True, False, False])
        self.patch(loop, 'hyprsunset_answers', lambda: True)
        self.screen.update(temperature='6500', identity='true')
        self.drive([self.advance])
        self.assertNotIn(('temperature', 6500), self.told())
        self.assertIn(('identity',), self.told())

    def test_asked_to_end_before_it_sent_anything_it_leaves_hyprsunset_at_6500(self):
        # External review of 2.4.2, F-002 and F-010; and when the first try is refused.
        self.screen['temperature'] = '4000'
        plain, refuse = self.ipc, [True]

        def ipc(*args):
            answer = plain(*args)
            if args == ('temperature', 6500) and refuse:
                refuse.clear()
                raise RuntimeError('no answer')
            return answer
        self.ipc = ipc
        self.patch(sunshift.time, 'sleep', lambda seconds: None)
        self.drive(prepare=lambda: (sunshift.CONFIG / 'config.json').write_text('{broken'))
        self.assertEqual([args for args in self.sent if args in (('temperature', 6500), ('identity',))],
                         [('temperature', 6500), ('temperature', 6500), ('identity',)])

    def test_a_helper_that_hangs_is_ended_also_when_the_question_runs_out_of_time(self):
        # External review of 2.4.2, F-003: with good settings, and in a pause with broken ones.
        plain = self.ipc
        for broken in (False, True):
            with self.subTest(broken=broken):
                self.at(23)
                self.rounds.clear()
                self.with_helpers()

                def ipc(*args):
                    if self.rounds and len(self.helpers) == 1:
                        raise subprocess.TimeoutExpired('hyprctl', 3)
                    return plain(*args)
                self.ipc = ipc

                def hangs(broken=broken):
                    if broken:
                        (sunshift.CONFIG / 'config.json').write_text('{broken')
                    sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1))
                    self.advance(sunshift.REASSERT_EVERY + 1)
                self.drive([hangs, self.advance, self.advance, *[lambda: self.advance(20)] * 3], config=dict(neutral_screens=['DP-1']))
                self.assertEqual(self.helpers[0].signals, ['TERM'])
                self.assertEqual(len(self.helpers), 2)  # and the next one took its place
                (sunshift.STATE / 'pause.json').unlink()

    def test_the_next_helper_gets_a_colour_whose_brightness_was_refused_and_no_more_than_100_percent(self):
        # cubic on 2.4.2.
        for gamma, refused, told in (('100', True, range(80, 100)), ('150', False, [100])):
            with self.subTest(gamma=gamma):
                self.at(23)
                self.rounds.clear()
                self.screen.update(temperature='4000', gamma=gamma)
                self.with_helpers()
                plain = LoopCase.ipc.__get__(self)

                def ipc(*args, plain=plain, refused=refused):
                    if refused and len(self.helpers) == 1 and args[0] == 'gamma' and len(args) == 2:
                        raise RuntimeError('no')
                    return plain(*args)
                self.ipc = ipc

                def broken():
                    (sunshift.CONFIG / 'config.json').write_text('{broken')
                    self.helpers[0].returncode = 1
                    self.sent.clear()
                    self.advance()

                def reasserted(gamma=gamma):
                    self.screen['gamma'] = gamma
                    self.advance(sunshift.REASSERT_EVERY)
                self.drive([reasserted, broken, *[lambda: self.advance(20)] * 3], config=dict(neutral_screens=['DP-1'], brightness=80 if refused else 100))
                colour, brightness = [args for args in self.told() if len(args) == 2 and args[0] in ('temperature', 'gamma')][:2]
                self.assertEqual((colour, brightness[0]), (('temperature', 4000), 'gamma'))
                self.assertIn(brightness[1], told)  # somewhere on the fade to 80 % it was refused

    def test_a_start_whose_question_is_refused_tells_neutral_all_the_same(self):
        # Re-audit of 2.4.2, F-021: `identity get` refused each time kept every colour and brightness from being sent.
        self.screen.update(temperature='6500', gamma='60')
        plain = self.ipc

        def ipc(*args):
            if args == ('identity', 'get'):
                raise RuntimeError('unknown request')
            return plain(*args)
        self.ipc = ipc
        self.drive([self.advance])
        self.assertIn(('identity',), self.told())
        self.assertTrue([args for args in self.told() if args[0] == 'gamma' and len(args) == 2])

    def test_an_end_that_is_refused_each_time_says_so(self):
        # Re-audit of 2.4.2, F-018.
        self.at(23)
        self.screen['temperature'] = '4000'
        plain, tries = self.ipc, []

        def ipc(*args):
            if args == ('temperature', 6500):
                tries.append(args)
                raise RuntimeError('no')
            return plain(*args)
        self.ipc = ipc
        self.patch(sunshift.time, 'sleep', lambda seconds: None)
        self.drive([self.advance])
        self.assertEqual(len(tries), 3)
        self.assertEqual(self.sent[-1], ('identity',))  # the screen is neutral all the same
        self.assertEqual(json.loads((sunshift.RUNTIME / 'status.json').read_text())['error'], sunshift.NOT_NEUTRAL)

    def test_an_end_after_a_question_without_an_answer_asks_again(self):
        self.at(23)
        self.screen['temperature'] = '4000'
        plain, mute = self.ipc, []

        def ipc(*args):
            if args == ('temperature',) and mute:
                mute.pop()
                raise RuntimeError('busy')
            return plain(*args)
        self.ipc = ipc
        self.patch(sunshift.time, 'sleep', lambda seconds: None)
        self.drive([lambda: (self.advance(), mute.append(True))])
        self.assertIn(('temperature', 6500), self.sent[self.rounds[-1].sent:])

    def test_asked_to_end_while_warm_it_leaves_hyprsunset_at_6500(self):
        # `identity` alone leaves the warm number, which Omarchy's night light reads as switched on.
        self.at(23)
        self.screen['temperature'] = '4000'
        self.drive([self.advance])
        self.assertEqual(self.sent[self.rounds[-1].sent:][:3], [('temperature',), ('temperature', 6500), ('identity',)])

    def with_helpers(self):
        """The daemon's real EachScreen, with stand-ins for the helper's process."""
        import ctm
        import screens
        self.patch(ctm, 'available', lambda: True)
        self.patch(loop, 'hyprsunset_answers', lambda: True)
        self.helpers = []

        def spawn():
            self.helpers.append(test_sunshift.FakeHelper())
            return self.helpers[-1]
        self.each = screens.EachScreen(spawn)

    def broken_with_a_helper(self, *steps, config=None, prepare=None):
        """A screen kept neutral by a helper; the settings break after the first round, and the helper ends in the next."""
        self.with_helpers()

        def broken():
            (sunshift.CONFIG / 'config.json').write_text('{broken')
            self.advance()

        def ended():
            self.helpers[0].returncode = 1
            self.sent.clear()
            self.advance()
        return self.drive([broken, ended, *steps], config=dict(neutral_screens=['DP-1']) | (config or {}), prepare=prepare)

    def test_a_helper_that_ends_while_the_settings_are_broken_is_replaced_and_told_the_colour(self):
        # Left in 2.2 to 2.4: it was replaced only after the repair, and until then every screen was neutral.
        self.at(23)
        self.screen['temperature'] = '4000'
        self.broken_with_a_helper(*[lambda: self.advance(20)] * 4)
        self.assertEqual(len(self.helpers), 2)
        self.assertIn(('temperature', 4000), self.told())
        self.assertIn(('gamma', 100), self.told())
        self.assertEqual(self.rounds[-1].status['error'][:8], self.rounds[2].status['error'][:8])  # and the error stays

    def test_a_replaced_helper_is_told_the_brightness_somebody_else_set(self):
        # CodeRabbit on 2.4.2: 60 % set by another program stays with good settings, and became 100 % here.
        self.at(23)
        self.screen.update(temperature='4000', gamma='100')
        self.with_helpers()

        def dimmed():
            self.screen['gamma'] = '60'
            self.advance(sunshift.REASSERT_EVERY)

        def broken():
            (sunshift.CONFIG / 'config.json').write_text('{broken')
            self.helpers[0].returncode = 1
            self.sent.clear()
            self.advance()
        self.drive([dimmed, broken, *[lambda: self.advance(20)] * 3], config=dict(neutral_screens=['DP-1']))
        self.assertIn(('temperature', 4000), self.told())
        self.assertEqual([args for args in self.told() if args[0] == 'gamma' and len(args) == 2], [('gamma', 60)])

    def test_a_helper_that_crashes_leaves_the_neutral_screen_neutral_until_the_next_one_starts(self):
        # Re-audit of 2.4.2, F-011: with good settings hyprsunset was given the warm colour for those seconds.
        self.at(23)
        self.screen['temperature'] = '4000'
        self.with_helpers()
        started = []
        real = sunshift.ensure_hyprsunset

        def crashed():
            self.patch(sunshift, 'ensure_hyprsunset', lambda: started.append(True) or real())
            self.helpers[0].returncode = 1
            self.sent.clear()
            self.advance()

        def look():
            self.assertEqual((len(self.helpers), [args for args in self.sent if len(args) == 2], started), (1, [], []))
            self.advance(20)
        self.drive([crashed, look, self.advance], config=dict(neutral_screens=['DP-1']))
        self.assertEqual(len(self.helpers), 2)
        self.assertIn(('temperature', 4000), self.told())

    def test_until_the_next_helper_starts_hyprsunset_is_not_told_the_warm_colour(self):
        # External review of 2.4.2, F-011: it would colour the screen that stays neutral, too.
        self.at(23)
        self.screen['temperature'] = '4000'
        self.broken_with_a_helper(self.advance)  # the guard waits 2 seconds before the next start
        self.assertEqual(len(self.helpers), 1)
        self.assertNotIn(('temperature', 4000), self.told())

    def test_a_helper_that_never_took_the_colour_leaves_it_known(self):
        # External review of 2.4.2, F-012: a hand-over that failed forgot the colour, and with the settings broken after
        # that the next helper was told nothing.
        self.at(23)
        self.screen['temperature'] = '4000'
        plain, refuse = self.ipc, []

        def ipc(*args):
            if args == ('temperature', 4000) and refuse:
                raise RuntimeError('no answer')
            return plain(*args)
        self.ipc = ipc

        def chosen():
            refuse.append(True)
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', test_sunshift.config(morning='07:00', evening='20:00', neutral_screens=['DP-1']))
            self.advance()

        def broken():
            refuse.clear()
            self.sent.clear()
            self.helpers[0].returncode = 1
            (sunshift.CONFIG / 'config.json').write_text('{broken')
            self.advance()
        self.with_helpers()
        self.drive([chosen, broken, *[lambda: self.advance(20)] * 3])
        self.assertEqual(len(self.helpers), 2)
        self.assertIn(('temperature', 4000), self.told())

    def test_the_replaced_helper_is_told_neutral_in_a_pause(self):
        self.at(23)
        self.screen['temperature'] = '4000'
        self.broken_with_a_helper(*[lambda: self.advance(20)] * 4,
                                  prepare=lambda: sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1)))
        self.assertEqual(len(self.helpers), 2)
        self.assertIn(('identity',), self.told())
        self.assertNotIn(('temperature', 4000), self.told())

    def test_a_replaced_helper_that_does_not_answer_yet_is_told_the_colour_a_round_later(self):
        self.at(23)
        plain, refuse = self.ipc, [True]

        def ipc(*args):
            if args == ('temperature', 4000) and len(self.helpers) == 2 and refuse:
                refuse.clear()
                raise RuntimeError('no answer')
            return plain(*args)
        self.ipc = ipc
        self.screen['temperature'] = '4000'
        self.broken_with_a_helper(*[lambda: self.advance(20)] * 5)
        self.assertEqual(refuse, [])
        self.assertIn(('temperature', 4000), self.told())

    def test_a_brightness_refused_after_the_colour_went_through_is_tried_again_in_the_next_round(self):
        # External review 22.12., F-007 (F-419): the colour alone counted as sent, the brightness came 5 minutes later.
        self.at(22)
        self.screen.update(temperature='4000', gamma='70')
        self.patch(sunshift, 'hyprsunset_runs', lambda: True)
        plain, refuse = self.ipc, []

        def ipc(*args):
            if args == ('gamma', 70) and refuse:
                refuse.clear()
                raise RuntimeError('no answer')
            return plain(*args)
        self.ipc = ipc

        def reassertion():
            refuse.append(True)
            self.sent.clear()
            self.advance(sunshift.REASSERT_EVERY)
        told = []
        self.drive([self.advance, reassertion, self.advance, lambda: told.extend(self.sent)], config=dict(night=4000, brightness=70))
        self.assertEqual(refuse, [])
        self.assertIn(('gamma', 70), told)

    def test_the_wait_knows_the_sleep_clock_as_the_round_read_it(self):
        # The computer sleeps after the round read the clock (here with each question to hyprsunset): the wait compares
        # with the round's reading and ends at once (test_a_suspend_during_the_round_before_the_wait_ends_it_at_once).
        slept, plain, seen = [100.], self.ipc, []

        def ipc(*args):
            slept[0] += 60
            return plain(*args)
        self.ipc = ipc
        self.patch(sunshift, 'asleep_so_far', lambda: slept[0])
        self.drive([lambda: seen.append((self.sleeper.slept, slept[0]))])
        self.assertIsNotNone(seen[0][0])
        self.assertLess(seen[0][0], seen[0][1] - sunshift.WOKE_AFTER)

    def test_a_broken_settings_file_is_looked_at_once_a_second_also_after_a_new_screen_or_an_ended_helper(self):
        # F-413 and F-414: the round that would bind the new screen or collect the ended helper fails before that, and
        # an overdue time or a readable process file ended each wait at once: a busy core until the file was repaired.
        ended, other = os.pipe()
        self.addCleanup(os.close, ended)
        self.addCleanup(os.close, other)
        self.each = mock.Mock(active=False, error=None, fd=ended, wish=())
        self.each.step.return_value = False
        self.each.due.return_value = None
        watched = []

        def broken():
            self.advance()
            (sunshift.CONFIG / 'config.json').write_text('{broken')
            self.added = True
        plain = self.sleeping

        def sleeping():
            class Sleeper(plain()):
                def wait(self, sock, seconds, watch, check=None, children=(), screens=()):
                    watched.append(children)
                    return super().wait(sock, seconds, watch, check, children, screens)
            return Sleeper
        self.sleeping = sleeping
        self.drive([broken] + [self.advance] * 6)
        self.assertEqual(self.waits()[2:], [1.] * 6)
        self.assertEqual((watched[0], watched[2:]), ((ended,), [()] * 6))

    def test_a_pause_without_an_end_has_nothing_that_wakes_the_daemon_but_the_reassertion(self):
        # In the middle of the evening's fade: the schedule has a step due every few seconds, a pause has no schedule.
        self.at(20, 15)
        rounds = self.drive([self.advance, self.advance],
                            prepare=lambda: sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1)))
        self.assertEqual(rounds[1].status['paused'], True)
        self.assertEqual(rounds[1].seconds, sunshift.REASSERT_EVERY - 1)

    def test_a_pause_that_ends_is_woken_for_at_its_end(self):
        self.at(20, 15)
        end = self.now + 100
        rounds = self.drive([self.advance, self.advance],
                            prepare=lambda: sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=end)))
        self.assertEqual(rounds[1].seconds, 99.)

    def test_a_held_colour_without_an_end_has_nothing_that_wakes_the_daemon_but_the_reassertion(self):
        self.screen['temperature'] = '3500'
        rounds = self.drive([self.advance, self.advance],
                            prepare=lambda: sunshift.hold_action(3500, minutes=0))
        self.assertEqual(rounds[1].status['held'], 3500)
        self.assertEqual(rounds[1].seconds, sunshift.REASSERT_EVERY - 1)

    def test_a_held_colour_that_ends_is_woken_for_at_its_end(self):
        self.screen['temperature'] = '3500'
        rounds = self.drive([self.advance, self.advance], prepare=lambda: sunshift.hold_action(3500, minutes=2, now=self.now))
        self.assertEqual(rounds[1].seconds, 119.)


class AfterMistakes(LoopCase):
    """Settings that cannot be used, and the rounds after them."""

    def broken(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(night='warm'))

    def test_a_round_that_failed_looks_again_in_a_second_and_does_not_watch_the_backlight(self):
        self.backlight(50)
        rounds = self.drive([self.advance], prepare=self.broken)
        self.assertIn('night', rounds[0].status['error'])
        self.assertEqual(rounds[0].seconds, 1.)
        self.assertEqual(rounds[0].screens, 0)

    def test_a_screen_that_dims_is_watched_for_being_turned_up_and_one_that_stays_full_is_not(self):
        self.backlight(50)
        rounds = self.drive([self.advance], config=dict(brightness=70))
        self.assertEqual(rounds[0].screens, 1)
        self.drive([self.advance])  # the same screen, the slider back to 100: nothing to turn up
        self.assertEqual(self.rounds[-1].screens, 0)

    def test_a_pause_over_broken_settings_sets_the_neutral_colour_also_for_the_brightness_alone(self):
        # A slider at 70 %: the colour is neutral, only the gamma is not. The pause must still brighten it.
        self.env(SUNSHIFT_FADE_SPEED='100')

        def break_it():
            self.broken()
            sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=self.now + 7200))
            self.advance()
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        rounds = self.drive([self.advance, break_it, self.advance], config=dict(brightness=70))
        self.assertEqual(rounds[1].status['brightness'], 70)
        self.assertIn('night', rounds[2].status['error'])
        self.assertEqual(rounds[2].status['brightness'], 100)
        self.assertEqual(self.sets('gamma'), [70, 100])

    def test_a_pause_over_broken_settings_sets_a_warm_colour_that_is_not_neutral_right(self):
        self.screen['temperature'] = '4000'
        self.at(23, 0)

        def break_it():
            self.broken()
            sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=self.now + 7200))
            self.advance()
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        rounds = self.drive([self.advance, break_it, self.advance])
        self.assertEqual(rounds[2].status['temperature'], 6500)
        self.assertEqual(self.sets('temperature')[-1], 6500)


class EventsAndScreens(LoopCase):
    def test_hyprlands_events_are_asked_for_again_only_every_ten_seconds_while_there_are_none(self):
        steps = [self.advance, self.advance, self.advance, lambda: self.advance(10), self.advance]
        self.drive(steps)
        self.assertEqual([r.events for r in self.rounds], [1, 1, 1, 1, 2, 2])

    def test_hyprlands_events_are_not_asked_for_again_while_there_are_some(self):
        self.socket = Socket()
        self.drive([self.advance, lambda: self.advance(30), self.advance])
        self.assertEqual([r.events for r in self.rounds], [1, 1, 1, 1])

    def test_the_wake_up_check_names_a_toggle_request_a_quit_and_an_undim_request_and_nothing_else(self):
        probed = []

        def probe():
            check = self.rounds[-1].check
            probed.append(bool(check()))
            for name in (sunshift.TOGGLE_REQUEST, sunshift.QUIT, sunshift.UNDIM_REQUEST):
                path = sunshift.RUNTIME / name
                path.write_text('')
                probed.append(bool(check()))
                path.unlink()
            self.advance()
        self.drive([probe])
        self.assertEqual(probed, [False, True, True, True])

    def test_the_wake_up_check_names_a_changed_settings_file_and_the_end_of_the_daemon(self):
        probed = []

        def probe():
            check = self.rounds[-1].check
            probed.append(bool(check()))
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', test_sunshift.config(brightness=90))
            probed.append(bool(check()))
        self.drive([probe])
        self.assertEqual(probed, [False, True])


class WindowInFront(LoopCase):
    """The window in front, for the apps that pause the colour: asked from Hyprland when its events do not say."""

    def setUp(self):
        super().setUp()
        self.socket = Socket()

    def test_the_window_is_asked_for_when_no_event_says_it_and_when_one_made_it_unknown_and_not_when_one_said_it(self):
        self.front = ('kitty', 0)

        def one_event_made_it_unknown():
            self.front = ('mpv', 0)
            self.rounds[-1].watch.window = None
            self.advance()

        def one_event_said_it():
            self.rounds[-1].watch.window = 'vlc'  # the answer of Hyprland is not asked for: the event said it
            self.advance()
        rounds = self.drive([one_event_made_it_unknown, one_event_said_it, self.advance], config=dict(pause_apps=['mpv']))
        self.assertEqual([r.status['app'] for r in rounds], [None, 'mpv', None, None])

    def test_the_window_that_an_event_said_is_kept_from_round_to_round(self):
        self.front = ('mpv', 0)

        def event_said():
            self.rounds[-1].watch.window = 'mpv'
            self.front = ('kitty', 0)
            self.advance()
        rounds = self.drive([event_said, self.advance], config=dict(pause_apps=['mpv']))
        self.assertEqual([r.status['app'] for r in rounds], ['mpv', 'mpv', 'mpv'])


class Ending(LoopCase):
    def test_a_crash_is_not_reported_as_a_stop_not_even_for_a_moment(self):
        writes, real = [], sunshift.atomic_json

        def logging(path, data):
            if os.path.basename(path) == 'status.json':
                writes.append(dict(data))
            return real(path, data)
        self.patch(sunshift, 'atomic_json', logging)
        explode, ipc = [False], self.ipc

        def failing(*args):
            if explode[0] and args == ('identity',):
                explode[0] = False
                raise KeyError('not one the daemon knows')
            return ipc(*args)
        self.ipc = failing
        with self.assertRaises(KeyError):
            self.drive([lambda: (explode.__setitem__(0, True), self.advance(sunshift.REASSERT_EVERY))])
        self.assertIn('KeyError', writes[-1]['error'])
        self.assertEqual([w for w in writes if 'stopped' in w], [], 'a status of "stopped" makes the panel say Off')

    def test_the_helper_of_its_own_is_ended_when_the_daemon_is_asked_to_end(self):
        self.each = EachScreenStandIn()
        self.drive([self.advance])
        self.assertEqual(self.each.calls, ['stop'])

    def test_the_helper_of_its_own_is_left_for_the_next_daemon_when_the_bar_reloads(self):
        self.each = EachScreenStandIn()
        self.end_signal = signal.SIGUSR1
        self.drive([self.advance])
        self.assertEqual(self.each.calls, ['hand_over'])

    def test_a_quit_ends_the_helper_even_when_the_bar_hands_over_in_the_same_moment(self):
        self.each = EachScreenStandIn()
        looks = []

        def marked():
            looks.append(1)
            if len(looks) == 3:  # the start, the first round, and now the second, where SIGUSR1 came just before the look
                signal.getsignal(signal.SIGUSR1)(signal.SIGUSR1, None)
                return True
            return len(looks) > 3
        self.patch(loop, 'quit_marked', marked)
        self.drive([self.advance])
        self.assertEqual(self.each.calls, ['stop'])
