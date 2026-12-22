"""Tests for what a mutation run found nobody checked in the rules E09, E11, E12 and E13 of the 2.1 review (unit L12, group
"e09-13"): names of temporary files, the folder of the kernel's backlights, the names of the quick profiles, guards that
looked redundant, the sample days of the time zone checks and the starting values of the daemon's loop. The daemon runs in
this process with the clock, hyprctl and the Sleeper as stand-ins, as in test_mutation_loop. Each test names the behaviour a
user or a file on disk would see, not the mutant."""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import mock

from common import ROOT, TempCase, solar, sunshift
from test_mutation_loop import EachScreenStandIn, LoopCase
import test_sunshift
import desktop  # noqa: E402
import loop  # noqa: E402  (common puts the program's folder on the path)
import i18n  # noqa: E402
import indicator  # noqa: E402


class TemporaryFiles(TempCase):
    """A file is written beside its place under another name and moved over it: that name is hidden, so nothing that lists
    the folder or matches its files while the write goes on takes it for a state file."""

    def names_moved(self, write):
        moved = []
        real = os.replace

        def spy(source, target, *args, **kwargs):
            moved.append(Path(source).name)
            return real(source, target, *args, **kwargs)
        with mock.patch('os.replace', spy):
            write()
        return moved

    def test_a_state_file_is_written_under_a_hidden_name_first(self):
        moved = self.names_moved(lambda: sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1)))
        self.assertEqual(len(moved), 1)
        self.assertTrue(moved[0].startswith('.tmp-'), moved)

    def test_the_memory_of_the_hidden_night_light_icon_is_written_under_a_hidden_name_first(self):
        moved = self.names_moved(lambda: indicator.write_memory(dict(entry='NightLight', index=4)))
        self.assertEqual(len(moved), 1)
        self.assertTrue(moved[0].startswith('.tmp-'), moved)


class HiddenIcon(TempCase):
    def test_a_bar_with_only_the_night_light_changes_nothing_not_even_the_remembered_place(self):
        shell = self.tmp / 'xdg-config/omarchy/shell.json'
        shell.parent.mkdir(parents=True)
        shell.write_text(json.dumps(dict(bar=dict(layout=dict(right=[dict(id='omarchy.indicators', items=['NightLight'])])))))
        memory = indicator.memory_file()
        memory.parent.mkdir(parents=True)
        memory.write_text('{"entry": "NightLight", "index": 2}\n')
        os.utime(memory, ns=(10 ** 18, 10 ** 18))
        with self.assertRaises(ValueError) as refused:
            indicator.hide()
        self.assertEqual(str(refused.exception), indicator.ONLY)
        self.assertEqual(memory.stat().st_mtime_ns, 10 ** 18, 'the file was written again')


class BacklightFolder(TempCase):
    def test_without_a_setting_the_screens_own_brightness_is_read_from_the_kernels_folder(self):
        script = ('import pathlib, sys\n'
                  f'sys.path.insert(0, {str(ROOT / "share")!r})\n'
                  'import sunshift\n'
                  'seen = []\n'
                  'def listing(self):\n'
                  '    seen.append(str(self))\n'
                  '    raise FileNotFoundError(str(self))\n'
                  'pathlib.Path.iterdir = listing\n'
                  'sunshift.backlight()\n'
                  'print(seen)\n')
        environment = {key: value for key, value in os.environ.items() if key != 'SUNSHIFT_BACKLIGHT'}
        answer = subprocess.run([sys.executable, '-B', '-c', script], capture_output=True, text=True, env=environment, cwd=self.tmp)
        self.assertEqual(answer.stdout.strip(), "['/sys/class/backlight']", answer.stderr)


class QuickProfiles(TempCase):
    def test_each_quick_profile_has_a_german_name_in_the_panel(self):
        path = self.tmp / 'language'
        path.write_text('de\n')
        with mock.patch.dict(os.environ, OMARCHY_LANGUAGE_FILE=str(path)):
            names = [profile['name'] for profile in sunshift.panel_data()['profiles']]
        english = [profile['name'] for profile in sunshift.PROFILES.values()]
        self.assertEqual(len(names), len(english))
        german = i18n.catalogue('de')
        for shown, key in zip(names, english, strict=True):
            with self.subTest(key):
                self.assertIn(key, german)
                self.assertNotEqual(shown, key, 'not translated')


class PauseWithoutEnd(TempCase):
    def test_a_pause_that_has_no_end_is_no_pause_even_in_the_first_second_of_the_clock(self):
        self.assertIs(bool(sunshift.paused({}, .5)), False)
        self.assertIs(bool(sunshift.paused({}, 5)), False)


class SleepingWithAParent(TempCase):
    def test_a_file_that_changed_wakes_a_daemon_with_a_parent_for_the_file_not_for_the_parent(self):
        folder = self.tmp / 'watched'
        folder.mkdir()
        found = desktop.Sleeper({str(folder): {'a.json'}}, parent=os.getpid())
        self.addCleanup(found.close)
        if found.parent is None or found.fd is None:
            self.skipTest('no pidfd or inotify here')
        (folder / 'a.json').write_text('x')
        self.assertEqual(found.wait(None, 5, desktop.Watch()), (None, False, 'files'))
        found.timer = None
        self.assertEqual(found.wait(None, .01, desktop.Watch()), (None, False, 'time'))


class FakeZone:
    """A time zone that is some seconds ahead of UTC all the year and 12 hours more on the days of a window: the real tz
    database has such a rule on one of these days in a zone or two a year (Morocco's Ramadan), which is what makes the
    sample days visible."""
    rules = {}

    def __init__(self, name):
        self.name = name

    def utcoffset(self, when):
        base, window = self.rules[self.name]
        inside = window is not None and window[0] <= (when.month, when.day, when.hour) <= window[1]
        return dt.timedelta(seconds=base + (12 * 3600 if inside else 0))


class SampleDays(TempCase):
    """The checks of a time zone against winter and summer look at January 15 and July 15, noon. A zone that differs on
    another day is not another zone in winter or in summer."""

    def zone_near(self, window, near=7200):
        FakeZone.rules = {'Fake/Home': (3600, window), 'Fake/Near': (near, None)}
        rows = [('AA', 0., 0., 'Fake/Near'), ('BB', 50., 50., 'Fake/Home')]
        with mock.patch.object(solar, 'ZoneInfo', FakeZone), mock.patch.object(solar, '_zone_rows', lambda: rows), \
                mock.patch.object(solar, 'system_timezone', lambda: 'Fake/Home'):
            return solar.zone_near(0., 0.)

    def test_a_zone_that_is_an_hour_off_only_on_other_days_than_the_sample_days_is_still_this_computers(self):
        for label, window in (('another month in winter', ((2, 15, 0), (2, 15, 23))),
                              ('the day after the winter day', ((1, 16, 0), (1, 16, 23))),
                              ('an hour after the winter noon', ((1, 15, 13), (1, 15, 13))),
                              ('another month in summer', ((8, 15, 0), (8, 15, 23))),
                              ('the day after the summer day', ((7, 16, 0), (7, 16, 23))),
                              ('an hour after the summer noon', ((7, 15, 13), (7, 15, 13)))):
            with self.subTest(label):
                self.assertEqual(self.zone_near(window), 'Fake/Home')
        self.assertEqual(self.zone_near(((1, 15, 12), (1, 15, 12))), 'Fake/Near', 'a zone that is off on the sample day is not')

    def test_a_zone_a_second_more_than_an_hour_away_is_not_within_an_hour(self):
        self.assertEqual(self.zone_near(None, near=3600 * 2), 'Fake/Home')
        self.assertEqual(self.zone_near(None, near=3600 * 2 + 1), 'Fake/Near')

    def sun_day(self, window):
        FakeZone.rules = {'Fake/Zone': (3600, window)}
        with mock.patch.object(solar, 'ZoneInfo', FakeZone):
            return solar.sun_day(dict(longitude=0., timezone='Fake/Zone'), 2026)[1](dt.date(2026, 3, 1))

    def test_the_solar_day_follows_the_offset_of_mid_january_for_the_whole_year(self):
        # 12 hours more than usual would move the solar noon over midnight: so the day shifts when it is the offset used.
        for label, window in (('mid February', ((2, 15, 0), (2, 15, 23))), ('an hour after noon', ((1, 15, 13), (1, 15, 13)))):
            with self.subTest(label):
                self.assertEqual(self.sun_day(window), dt.date(2026, 3, 1))
        FakeZone.rules = {'Fake/Zone': (13 * 3600, None)}
        with mock.patch.object(solar, 'ZoneInfo', FakeZone):
            self.assertEqual(solar.sun_day(dict(longitude=0., timezone='Fake/Zone'), 2026)[1](dt.date(2026, 3, 1)),
                             dt.date(2026, 2, 28), 'the shift is there when the offset is')


class DaemonStart(LoopCase):
    def test_a_daemon_started_in_the_evening_fades_at_the_pace_of_an_evening_not_as_after_a_preview(self):
        self.at(23, 0)
        rounds = self.drive([self.advance] * 4)
        temperatures = [r.status['temperature'] for r in rounds]
        self.assertEqual(temperatures[0], 6500, 'nothing has moved yet in the first round')
        drops = [before - after for before, after in zip(temperatures, temperatures[1:], strict=False)]
        self.assertEqual(len(drops), 4)
        self.assertTrue(all(0 < drop < 350 for drop in drops), temperatures)


class WifiLookup(LoopCase):
    def lookups(self, located):
        started = []

        class Lookup:
            pid, returncode = os.getpid(), 0

            def __init__(self, args, **options):
                started.append(args)

            def poll(self):
                return 0

        def switch_on():
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', test_sunshift.config(
                morning='07:00', evening='20:00', mode='solar', location=test_sunshift.ZURICH, auto_locate=True))
            if located:
                sunshift.atomic_json(sunshift.STATE / 'locate.json', dict(time=self.now - 3600, error=None))
            self.advance()
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        with mock.patch('subprocess.Popen', Lookup):
            self.drive([self.advance, switch_on, self.advance, self.advance])
        return started

    def test_the_place_is_looked_up_when_the_wifi_location_is_switched_on_and_there_was_no_lookup_lately(self):
        self.assertEqual(len(self.lookups(located=False)), 1)

    def test_the_place_is_not_looked_up_again_when_the_wifi_location_is_switched_on_an_hour_after_a_lookup(self):
        self.assertEqual(self.lookups(located=True), [])


class Silent(EachScreenStandIn):
    def unanswered(self, now):
        return True


class AfterMistakes(LoopCase):
    def test_a_helper_that_does_not_answer_is_given_up_and_the_colour_is_sent_to_hyprsunset_again(self):
        self.each = Silent()
        ensured, down = [], [True]
        plain = self.ipc

        def ipc(*args):
            if down[0] and args[0] == 'temperature' and len(args) == 2:
                raise RuntimeError('no answer')
            return plain(*args)
        self.ipc = ipc

        def answer():
            down[0] = False
            self.advance()
        rounds = self.drive([answer, self.advance], prepare=lambda: self.patch(sunshift, 'ensure_hyprsunset', lambda: ensured.append(1) or True))
        self.assertIn('no answer', rounds[0].status['error'])
        self.assertEqual(len(ensured), 2, 'once at the start, once more when the helper is given up')
        self.assertIsNone(rounds[1].status['error'])
        self.assertEqual(rounds[1].status['sent'], rounds[1].status['temperature'], 'the colour was sent again')

    def test_a_first_round_that_failed_still_wakes_the_daemon_for_a_screen_turned_up(self):
        self.backlight(50)
        woken = []

        def turn_up():
            self.backlight(80)
            woken.append(self.rounds[0].check())
        self.drive([turn_up], prepare=lambda: sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(night='warm')))
        self.assertIn('night', self.rounds[0].status['error'])
        self.assertEqual(woken, [True])

    def over_broken_settings(self, then, config=None, at=(23, 0)):
        """A pause over settings that cannot be used (the neutral colour is set without them), then the settings are mended
        and `then` is done to the pause."""
        self.at(*at)

        def break_it():
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(night='warm'))
            sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=self.now + 7200))
            self.advance()

        def mend():
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', test_sunshift.config(**dict(dict(morning='07:00', evening='20:00'), **(config or {}))))
            then()
            self.advance()
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        return self.drive([self.advance, break_it, mend, self.advance, self.advance], config=config)

    def test_the_colour_fades_on_from_the_neutral_one_the_pause_over_broken_settings_set(self):
        rounds = self.over_broken_settings((sunshift.STATE / 'pause.json').unlink)
        self.assertIn('night', rounds[2].status['error'])
        temperatures = [6500] + [r.status['temperature'] for r in rounds[3:]]
        self.assertTrue(temperatures[0] > temperatures[1] > temperatures[2], temperatures)
        self.assertEqual(temperatures[0] - temperatures[1], temperatures[1] - temperatures[2], temperatures)

    def test_the_brightness_fades_on_from_full_brightness_the_pause_over_broken_settings_set(self):
        rounds = self.over_broken_settings((sunshift.STATE / 'pause.json').unlink, config=dict(brightness=70))
        brightness = [100] + [r.status['brightness'] for r in rounds[3:]]
        self.assertTrue(brightness[0] > brightness[1] > brightness[2], brightness)
        self.assertEqual(brightness[0] - brightness[1], brightness[1] - brightness[2], brightness)

    def test_a_pause_over_broken_settings_that_set_everything_neutral_does_not_restart_the_colours_once_settings_work(self):
        rounds = self.over_broken_settings(lambda: None)
        self.assertIn('night', rounds[2].status['error'])
        self.assertEqual([r.status['temperature'] for r in rounds[3:]], [6500, 6500, 6500])
        self.assertEqual(self.restarts, [])


class FirstSecondOfTheClock(LoopCase):
    """Every "due" time of the daemon starts at 0, which is due at once. On a clock that reads under a second (the wall
    clock set to the first second of 1970, a monotonic clock that has just started) the first round still does all of
    it."""

    def test_hyprlands_events_are_asked_for_in_the_first_round(self):
        self.mono = .5
        rounds = self.drive([])
        self.assertEqual(rounds[0].events, 1)

    def test_old_searches_are_forgotten_in_the_first_round(self):
        self.now = .5
        forgotten = []
        rounds = self.drive([], prepare=lambda: self.patch(loop, 'forget_old_searches', lambda: forgotten.append(1)))
        self.assertEqual(len(rounds), 1)
        self.assertEqual(forgotten, [1])

    def test_the_profile_times_of_hyprsunset_are_read_in_the_first_round(self):
        self.now = .5
        read = []
        self.drive([], prepare=lambda: self.patch(loop, 'read_profile_times', lambda: read.append(1) or []))
        self.assertEqual(read, [1])

    def hyprsunset_gone(self, steps, down=True):
        """hyprsunset does not answer a colour (from the start, or from the moment `gone` says), is not running, and the
        daemon starts it. Returns how many starts there were after each round."""
        starts, after, gone = [], [], [down]
        plain = self.ipc

        def ipc(*args):
            if gone[0] and args[0] == 'temperature' and len(args) == 2:
                raise RuntimeError("Couldn't connect to hyprsunset socket")
            return plain(*args)
        self.ipc = ipc
        self.gone = gone

        def prepare():
            self.patch(sunshift, 'hyprsunset_runs', lambda: False)
            self.patch(loop, 'start_hyprsunset', lambda: starts.append(1) or True)
        self.drive([lambda step=step: (after.append(len(starts)), step())[1] for step in steps], prepare=prepare)
        return after

    def test_a_hyprsunset_that_is_gone_is_started_in_the_first_round(self):
        self.mono = .5
        self.assertEqual(self.hyprsunset_gone([lambda: None])[0], 1)

    def test_a_hyprsunset_that_goes_a_moment_after_the_first_round_is_started_in_the_next(self):
        self.mono = .5
        self.at(23, 0)

        def goes():
            self.gone[0] = True
            self.advance(.1)
        self.assertEqual(self.hyprsunset_gone([goes, lambda: None], down=False)[:2], [0, 1])

    def test_a_hyprsunset_that_goes_after_a_good_round_is_started_quickly_six_times_before_the_slow_pace(self):
        self.at(23, 0)

        def goes():
            self.gone[0] = True
            self.advance(10)

        def later():
            self.advance(10)
        after = self.hyprsunset_gone([goes, later, later, later, later, later, later], down=False)
        self.assertEqual(after[1:7], [1, 2, 3, 4, 5, 6])
