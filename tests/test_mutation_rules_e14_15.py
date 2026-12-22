"""Tests for the mutants that the judgement of the L12 mutation run (rules E14 and E15) called harmless: texts that only
people read, and constants that only set a pace. Each of them can be seen by a user or by another program: a message that
has a German entry, the address a search goes to, the help of an option, a colour that has moved by the second, the
instant at which something is read again. The tests fake the clocks and the helpers, name the behaviour and not the
constant, and fail on the program with that behaviour changed."""
import argparse
import contextlib
import datetime as dt
import io
import itertools
import json
import re
import sqlite3
import sys
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

from common import ROOT, TempCase, solar, sunshift
import desktop  # noqa: E402  (common puts the program's folder on the path)
import i18n  # noqa: E402
import loop  # noqa: E402
import places  # noqa: E402
from test_mutation_loop import LoopCase  # noqa: E402

ZURICH = dict(name='Zurich', latitude=47.37, longitude=8.54, timezone='Europe/Zurich')
NOW = 1_800_000_000.0
DE = json.loads((ROOT / 'i18n' / 'de.json').read_text())


class Twilight(TempCase):
    """A calendar has a dawn and a dusk only when the civil twilight is a time of that morning and that evening."""

    def day(self, gap):
        """The first of June of a calendar in which the sun rises at 06:00 and sets at 18:00 (solar time) and the twilight
        begins and ends gap seconds beyond that."""
        offsets = dict(sunrise=-6 * 3600, sunset=6 * 3600, dawn=-6 * 3600 - gap, dusk=6 * 3600 + gap)

        def event(calculate, observer, date, tz):
            noon = dt.datetime.combine(date, dt.time(12), tzinfo=tz).timestamp()
            return noon + offsets[calculate.__name__]
        with mock.patch.object(solar, '_event', event):
            return solar.build_calendar(ZURICH, 2026)['days']['2026-06-01']

    def test_a_twilight_of_less_than_four_hours_is_kept_and_one_of_four_hours_or_more_or_none_at_all_is_not(self):
        for gap, kept in ((0.5, True), (3600, True), (4 * 3600 - 1, True), (4 * 3600, False), (4 * 3600 + 1, False),
                          (5 * 3600 - 1, False), (0, False), (-60, False)):
            with self.subTest(gap=gap):
                today = self.day(gap)
                self.assertEqual((today['dawn'] is not None, today['dusk'] is not None), (kept, kept))
                if kept:
                    self.assertEqual(today['sunrise'] - today['dawn'], gap)
                    self.assertEqual(today['dusk'] - today['sunset'], gap)


class Waiting(TempCase):
    def test_a_request_in_the_very_moment_of_the_last_one_waits_the_whole_1_1_seconds(self):
        root = self.tmp / 'root'
        root.mkdir()
        (root / 'nominatim.lock').write_text('1.0')
        slept = []
        with mock.patch.object(solar.time, 'time', lambda: 1.0), mock.patch.object(solar.time, 'sleep', slept.append):
            solar._polite_wait(root).close()
        self.assertEqual(slept, [1.1])


class Offsets(TempCase):
    def check(self, rise, sunset):
        """Offsets in minutes for a place where the sun rises at 06:00 and sets at 18:00 (UTC) on every day."""
        def noon(date):
            return dt.datetime.combine(date, dt.time(12), tzinfo=dt.timezone.utc).timestamp()

        def day(root, location, date):
            return dict(sunrise=noon(date) - 6 * 3600, sunset=noon(date) + 6 * 3600, dawn=None, dusk=None)
        with mock.patch.object(solar, 'day', day):
            solar.check_offsets(self.tmp, ZURICH, 2026, rise, sunset)

    def test_offsets_that_leave_exactly_five_minutes_between_sunrise_and_sunset_are_allowed_and_less_is_refused(self):
        # A day of 12 hours, so a sunset 715 minutes before the sunrise's offset leaves 300 s, 716 minutes leaves 240 s.
        self.check(715, 0)
        with self.assertRaisesRegex(ValueError, 'Keep at least 5 minutes between them'):
            self.check(716, 0)


class MessagesPeopleSee(TempCase):
    """What a message says is found by its words: the desktop's language is picked by the English text."""

    def assert_in_german(self, text):
        self.assertIsInstance(text, str)
        self.assertIn(text, DE, 'a German reader would see the English words')
        self.assertEqual(i18n.localize(text, 'de'), DE[text])

    def test_the_folder_for_the_online_searches_that_cannot_be_opened_is_said_in_german_too(self):
        folder = self.tmp / 'searches'
        real = solar.os.open

        def refuse(path, *args, **kwargs):
            if str(path) == str(folder):
                raise PermissionError('no')
            return real(path, *args, **kwargs)
        with mock.patch.object(solar.os, 'open', refuse), self.assertRaises(ValueError) as raised:
            solar.find_locations('Bern', folder, online=True)
        self.assert_in_german(str(raised.exception))

    def test_a_place_list_that_cannot_be_read_is_said_in_german_and_marked_as_unreadable(self):
        with mock.patch.object(solar, 'system_country', return_value='CH'), mock.patch.object(places, 'available', return_value=True), \
                mock.patch.object(places, 'search', side_effect=sqlite3.DatabaseError('file is not a database')), \
                self.assertRaises(solar.PlaceListError) as raised:
            solar.suggest_locations('Bern')
        self.assert_in_german(str(raised.exception))

    def test_a_wifi_lookup_that_was_switched_off_is_said_in_german_and_is_what_the_daemon_takes_for_that(self):
        points = solar._Points([dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-60),
                                dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-70)])
        with mock.patch.object(solar, 'nearby_wifi', lambda: points), mock.patch.object(solar, '_within', lambda deadline, work, allowed=None: work()), \
                self.assertRaises(ValueError) as raised:
            solar.locate_wifi(allowed=lambda: False)
        self.assertEqual(str(raised.exception), solar.WIFI_OFF)
        self.assert_in_german(str(raised.exception))


class Destinations(TempCase):
    def test_a_search_goes_to_the_nominatim_service_of_openstreetmap_over_https_and_nowhere_else(self):
        asked = []

        def fetch(url, name, deadline, allowed):
            asked.append(url)
            return []
        with mock.patch.object(solar, '_fetch_json', fetch), mock.patch.object(solar, '_polite_wait', mock.Mock(return_value=mock.Mock())), \
                mock.patch.object(solar, '_polite_done'):
            solar._nominatim('Wien', 'AT', '/root/', 55.0, lambda: True)
        (url,) = asked
        found = urlparse(url)
        self.assertEqual((found.scheme, found.netloc, found.path), ('https', 'nominatim.openstreetmap.org', '/search'))

    def test_the_country_of_a_computer_is_found_in_the_newer_zone_table_when_the_older_one_is_not_installed(self):
        tables = {'/usr/share/zoneinfo/zone1970.tab': 'DE\t+5230+01322\tEurope/Berlin\n'}
        read = []

        def read_text(path, *args, **kwargs):
            read.append(str(path))
            if str(path) in tables:
                return tables[str(path)]
            raise FileNotFoundError(str(path))
        self.env(TZ='Europe/Berlin')
        with mock.patch.object(Path, 'read_text', read_text):
            self.assertEqual(solar.system_country(), 'DE')
        self.assertEqual(read, ['/usr/share/zoneinfo/zone.tab', '/usr/share/zoneinfo/zone1970.tab'])


class CommandLineHelp(TempCase):
    def parser(self):
        """The parser that main() builds, taken before it reads the command line."""
        class Got(Exception):
            pass

        def grab(parser, *args, **kwargs):
            raise Got(parser)
        with mock.patch.object(argparse.ArgumentParser, 'parse_args', grab), mock.patch.object(sys, 'argv', ['sunshift']):
            try:
                sunshift.main()
            except Got as got:
                return got.args[0]
        raise AssertionError('main() did not parse')

    def test_the_help_names_the_program_as_it_is_typed(self):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['elsewhere', '--help']), contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            sunshift.main()
        self.assertTrue(out.getvalue().startswith('usage: sunshift '), out.getvalue()[:40])

    def test_every_line_of_the_help_of_an_option_says_which_commands_it_is_for_and_they_exist(self):
        parser = self.parser()
        commands = set(next(action for action in parser._actions if action.dest == 'command').choices)
        helped = [action for action in parser._actions if action.help and action.dest not in ('help', 'version')]
        self.assertGreater(len(helped), 10)
        for action in helped:
            for part in action.help.split(' · '):
                with self.subTest(option=action.dest, part=part[:30]):
                    names = part.split(':', 1)[0].split(', ')
                    self.assertTrue(part.count(':') >= 1 and all(name.split(' ')[0] in commands for name in names), part[:60])
                    self.assertFalse(part.startswith(' ') or part.endswith(' '), part)

    def test_the_help_of_the_value_lists_the_profiles_the_command_takes_one_by_one_and_then_off(self):
        parser = self.parser()
        value = next(action for action in parser._actions if action.dest == 'value')
        part = next(part for part in value.help.split(' · ') if part.startswith('profile: '))
        self.assertEqual(part[len('profile: '):].split(', '), [*sunshift.PROFILES, 'off'])


class Daylight(TempCase):
    C = {'transition': 1}

    def test_the_phase_follows_the_direction_of_the_night_in_the_middle_of_a_fade(self):
        events = [(0., 'sunrise', 600), (1000., 'sunset', 600), (5000., 'sunrise', 600), (7000., 'sunset', 600)]
        for now, phase in ((300., 'sunrise'), (700., 'day'), (1300., 'sunset'), (2500., 'night'), (5300., 'sunrise'), (6000., 'day')):
            with self.subTest(now=now):
                self.assertEqual(sunshift.phase(self.C, now, events), phase)

    def test_the_phase_is_still_sunset_in_the_last_seconds_of_an_evening_fade_when_a_morning_fade_follows_within_a_minute(self):
        # The evening fade starts at 1000 and takes 60 seconds, the morning fade starts at 1119: a minute after
        # 1059.1 the colour is on its way up again, but until 1060 it still gets warmer.
        events = [(0., 'sunrise', 60), (1000., 'sunset', 60), (1119., 'sunrise', 60), (1500., 'sunset', 60)]
        self.assertEqual(sunshift.phase(self.C, 1030., events), 'sunset')
        self.assertEqual(sunshift.phase(self.C, 1059.1, events), 'sunset')
        self.assertEqual(sunshift.phase(self.C, 1139.9, events), 'sunrise')


class Restoring(TempCase):
    def test_a_screen_that_comes_back_to_where_it_stood_after_more_than_half_an_hour_is_turned_up_and_before_that_it_is_not(self):
        # It fell from 80 to 20 at time 0 and rises to 60, which is less than it stood at.
        for now, up in ((1799., False), (1800., False), (1801., True), (3600., True)):
            with self.subTest(now=now):
                dips = {'eDP-1': (80., 0.)}
                self.assertIs(sunshift.turned_up({'eDP-1': 20.}, {'eDP-1': 60.}, dips, now), up)


class Limits(TempCase):
    def test_a_search_and_a_wifi_lookup_end_before_the_panel_gives_up_waiting_for_them(self):
        limit = re.search(r'Timer \{ id: searchLimit; interval: (\d+)', (ROOT / 'Panel.qml').read_text())
        self.assertIsNotNone(limit)
        self.assertLess(max(solar.SEARCH_SECONDS, solar.WIFI_SECONDS) * 1000, int(limit[1]))


class Status(TempCase):
    def test_a_status_written_twelve_seconds_ago_still_counts_and_an_older_one_does_not_when_no_daemon_runs(self):
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
        for age, fresh in ((11.5, True), (12., True), (12.5, False), (30., False)):
            with self.subTest(age=age):
                sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(temperature=4000, updated=NOW - age))
                with mock.patch.object(sunshift.time, 'time', lambda: NOW), mock.patch.object(sunshift, 'daemon_runs', lambda: False):
                    state = sunshift.snapshot()
                self.assertEqual(state.get('error') is None, fresh)

    # Valid JSON for Python, but no number the panel can be sent: 1e999 reads as infinity, NaN and Infinity as written by hand.
    ODD_NUMBERS = ('1e999', 'NaN', 'Infinity', '-Infinity', '1e14', '-5', '"hot"', 'true', '1' + '0' * 400)

    def odd_status(self, field, number):
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
        fresh = '' if field == 'updated' else '"updated": %r, ' % NOW
        (sunshift.RUNTIME / 'status.json').write_text('{%s"%s": %s}' % (fresh, field, number))

    def test_a_status_with_a_number_the_panel_cannot_read_is_a_damaged_one(self):
        for field in ('temperature', 'target', 'sent', 'brightness', 'until', 'updated'):
            for number in self.ODD_NUMBERS:
                for runs in (False, True):
                    with self.subTest(field=field, number=number[:12], runs=runs):
                        self.odd_status(field, number)
                        with mock.patch.object(sunshift.time, 'time', lambda: NOW), mock.patch.object(sunshift, 'daemon_runs', lambda r=runs: r):
                            state, data = sunshift.snapshot(), sunshift.panel_data()
                            (sunshift.RUNTIME / 'status.json').write_text('{')
                            unreadable = sunshift.snapshot()
                        self.assertEqual(state, unreadable)
                        self.assertIsNone(data['temperature'])
                        self.assertIsNone(data['target'])
                        json.dumps(data, allow_nan=False)  # what the bar passes on to the panel

    def test_a_colour_no_screen_can_show_is_no_colour(self):
        for field in ('temperature', 'target', 'sent'):
            for number in ('25000', '0', '-4000'):
                with self.subTest(field=field, number=number):
                    self.odd_status(field, number)
                    with mock.patch.object(sunshift.time, 'time', lambda: NOW), mock.patch.object(sunshift, 'daemon_runs', lambda: True):
                        self.assertEqual(sunshift.snapshot(), {})

    def test_a_status_with_ordinary_numbers_still_counts(self):
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
        status = dict(updated=NOW, temperature=3999.5, sent=4000, target=4000, brightness=80.0, until=-1, preview=None, paused=False)
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', status)
        with mock.patch.object(sunshift.time, 'time', lambda: NOW), mock.patch.object(sunshift, 'daemon_runs', lambda: False):
            self.assertEqual(sunshift.snapshot(), status)


class Fades(LoopCase):
    """The daemon's rounds, with the clocks, hyprctl and the sleeper as stand-ins (test_mutation_loop)."""

    def second_round(self, asleep, gap):
        """The second round of a daemon that finds the screen gap Kelvin away from where it should be, with the sleep clock
        as asleep gives it (read at the start and in each round); the round, and what it asked hyprctl."""
        values = itertools.chain(asleep, itertools.repeat(asleep[-1]))
        self.patch(sunshift, 'asleep_so_far', lambda: next(values))
        rounds = self.drive([self.advance, self.advance], config=dict(day=6500 - gap, night=6500 - gap))
        return rounds[1], self.sent[rounds[0].sent:rounds[1].sent]

    def test_after_a_sleep_of_more_than_half_a_second_a_far_colour_is_followed_quickly_and_otherwise_slowly(self):
        for asleep, moved in (([0, 0, 0], 150), ([100, 100, 100], 150), ([0, 0, .5], 150), ([0, 0, .6], 350), ([0, 0, 5.], 350), ([0, 0, 3600.], 350)):
            with self.subTest(asleep=asleep):
                second, _ = self.second_round(asleep, 1000)
                self.assertEqual(second.status['temperature'], 6500 - moved)
            self.rounds.clear()
            self.sent.clear()
            self.mono, self.now = 1000., dt.datetime(2026, 6, 1, 12, 0).timestamp()

    def test_after_a_sleep_a_colour_150_kelvin_off_is_followed_slowly_and_one_more_than_that_quickly(self):
        # A quick fade does not look at the colour on the screen first: nobody else is thought to have set one.
        for gap, quick in ((100, False), (150, False), (151, True), (200, True)):
            with self.subTest(gap=gap):
                second, asked = self.second_round([0, 0, 3600.], gap)
                self.assertEqual(second.status['temperature'], 6500 - gap)
                self.assertEqual(('temperature',) in asked, not quick)
            self.rounds.clear()
            self.sent.clear()
            self.mono, self.now = 1000., dt.datetime(2026, 6, 1, 12, 0).timestamp()

    def test_a_far_colour_after_a_sleep_is_reached_in_the_second_round_when_it_is_151_kelvin_away(self):
        # 150 K a second would take two seconds for 151 K; the quick fade of 350 K takes one.
        second, _ = self.second_round([0, 0, 3600.], 151)
        self.assertEqual(second.status['temperature'], 6349)
        self.assertEqual(second.seconds, 2)  # there already; next the colour is set again after the wake

    def test_a_hold_that_ends_glides_back_at_a_sixtieth_of_the_way_a_second(self):
        self.screen['temperature'] = '6400'
        steps = [self.advance, self.advance, lambda: self.advance(118), self.advance, self.advance, self.advance]
        rounds = self.drive(steps, prepare=lambda: sunshift.hold_action(6400, minutes=2, now=self.now))
        self.assertEqual([r.status['held'] for r in rounds[:3]], [6400] * 3)
        self.assertEqual([r.status['temperature'] for r in rounds[3:]], [6402, 6403, 6405, 6407], '100 K in 60 s: 1.67 K a second')

    def test_a_far_colour_is_followed_at_150_kelvin_a_second(self):
        rounds = self.drive([self.advance, self.advance, self.advance], config=dict(day=3000, night=3000))
        self.assertEqual([r.status['temperature'] for r in rounds], [6500, 6350, 6200, 6050])

    def test_a_preview_that_ends_goes_back_at_2500_kelvin_a_second(self):
        steps = [lambda: (sunshift.preview_action(3000, asked=self.now), self.advance()), self.advance, lambda: self.advance(12),
                 self.advance, self.advance]
        rounds = self.drive(steps)
        self.assertEqual([r.status['temperature'] for r in rounds], [6500, 3000, 3000, 5500, 6500, 6500])

    def test_a_pause_that_begins_fades_at_350_kelvin_a_second_in_a_quick_fade_and_the_brightness_at_14(self):
        self.at(23, 0)
        self.screen.update(temperature='4000', gamma='60')
        rounds = self.drive([lambda: (sunshift.pause_action('start', 30), self.advance()), self.advance, self.advance])
        self.assertEqual([r.status['temperature'] for r in rounds[:3]], [4000, 4350, 4700])
        self.assertEqual([r.status['brightness'] for r in rounds[:4]], [60, 74, 88, 100])

    def test_a_brightness_chosen_by_the_slider_is_followed_at_6_percent_a_second_when_nobody_moved_it_just_now(self):
        rounds = self.drive([self.advance, self.advance, self.advance], config=dict(brightness=50))
        self.assertEqual([r.status['brightness'] for r in rounds], [100, 94, 88, 82])


class Pace(LoopCase):
    """When the daemon looks again."""

    def setUp(self):
        super().setUp()
        self.asked_at = []

    def hyprland_events(self):
        self.asked_at.append(self.mono)
        return super().hyprland_events()

    def test_hyprlands_events_are_asked_for_again_in_the_very_moment_ten_seconds_after_the_last_time(self):
        self.drive([lambda: self.advance(9.9), lambda: self.advance(.1), self.advance])
        self.assertEqual(self.asked_at, [1000., 1010.])

    def test_without_the_event_socket_the_daemon_wakes_by_itself_in_time_to_ask_for_it_every_ten_seconds(self):
        self.drive([lambda: self.advance(self.rounds[-1].seconds)] * 3)
        self.assertEqual(self.asked_at, [1000., 1010., 1020., 1030.])

    def test_hyprsunsets_own_profile_times_are_read_every_minute_and_not_before(self):
        reads = []
        self.patch(loop, 'read_profile_times', lambda: reads.append(self.now) or [])
        counts = []

        def count(step):
            def run():
                counts.append(len(reads))
                step()
            return run
        self.drive([count(self.advance), count(lambda: self.advance(59)), count(lambda: self.advance(3540)), count(self.advance)])
        self.assertEqual(counts, [1, 1, 2, 3], 'at the start, not a second later, a minute after the start to the second, an hour on')

    def test_old_online_searches_are_tidied_away_every_hour_and_not_before(self):
        tidied = []
        self.patch(loop, 'forget_old_searches', lambda: tidied.append(self.now))
        counts = []

        def count(step):
            def run():
                counts.append(len(tidied))
                step()
            return run
        self.drive([count(self.advance), count(lambda: self.advance(3598)), count(lambda: self.advance(1)), count(self.advance)])
        self.assertEqual(counts, [1, 1, 1, 2], 'at the start, not within the hour, and in the very second the hour is full')
        self.assertEqual(tidied[1] - tidied[0], 3600)


class Waits(TempCase):
    def wait(self, gamma, temperature=lambda t: 4000):
        with mock.patch.object(desktop, 'schedule_temperature', lambda c, now, events=None: temperature(now - NOW)), \
                mock.patch.object(desktop, 'schedule_gamma', lambda c, now, events=None: gamma(now - NOW)), \
                mock.patch.object(desktop, 'bedtime_starts', lambda *a: []):
            return desktop.schedule_wait({}, NOW, [(NOW + 500, 'sunrise', None)])

    def test_a_brightness_that_moves_after_a_minute_does_not_shorten_the_wait_for_the_next_event(self):
        self.assertEqual(self.wait(lambda t: 100 + (1 if t >= 61 else 0)), 500)
        self.assertEqual(self.wait(lambda t: 100 + (1 if t >= 60 else 0)), 30)

    def test_a_colour_that_moves_after_a_minute_does_not_shorten_the_wait_for_the_next_event(self):
        self.assertEqual(self.wait(lambda t: 100, lambda t: 4000 + (4 if t >= 61 else 0)), 500)
        self.assertEqual(self.wait(lambda t: 100, lambda t: 4000 + (4 if t >= 60 else 0)), 30)


if __name__ == '__main__':
    unittest.main()
