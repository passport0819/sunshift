"""Tests that pin down what a mutation run found nobody checked (tools/mutation.py, L12 of the 2.1 review): a limit that was
off by one, an answer that is False and not just false, a state that must lose a key. Each test names the behaviour, not
the mutant, and every one fails on the code it was written for when that behaviour is changed."""
import contextlib
import copy
import datetime as dt
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

from common import ROOT, TempCase, solar, sunshift
import desktop  # noqa: E402
import test_sunshift  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import holds  # noqa: E402
import loop  # noqa: E402
import places  # noqa: E402
import panel_data  # noqa: E402  (common puts the program's folder on the path)
import indicator  # noqa: E402
import keys  # noqa: E402
import removal  # noqa: E402
import screens  # noqa: E402

START = 1_800_000_000.0
LONGEST = sunshift.MAX_PAUSE_MINUTES
VIENNA = dict(name='Vienna', latitude=48.21, longitude=16.37, timezone='Europe/Vienna')


def saved():
    return sunshift.read_json(sunshift.STATE / 'profile.json', {})


class HoldLimits(TempCase):
    def setUp(self):
        super().setUp()
        self.env(TZ='Europe/Berlin')
        time.tzset()

    def test_a_hold_lasts_up_to_the_longest_pause_and_not_a_minute_more(self):
        state = sunshift.hold_action(3300, minutes=LONGEST, now=START)
        self.assertEqual(state['until'], START + LONGEST * 60)
        with self.assertRaisesRegex(ValueError, f'0 to {LONGEST} minutes'):
            sunshift.hold_action(3300, minutes=LONGEST + 1, now=START)
        with self.assertRaisesRegex(ValueError, 'Hold until evening or tomorrow'):
            sunshift.hold_action(3300, until='noon', now=START)
        self.assertEqual(sunshift.hold_action(3300, minutes=0, now=START)['until'], -1)
        with self.assertRaises(ValueError):
            sunshift.hold_action(3300, minutes=-1, now=START)

    def test_a_hold_is_extended_by_a_minute_up_to_the_longest_pause_and_not_beyond(self):
        sunshift.hold_action(3300, minutes=LONGEST - 1, now=START)
        self.assertEqual(sunshift.hold_extend(1, now=START)['until'], START + LONGEST * 60)
        sunshift.hold_action(3300, minutes=LONGEST - 1, now=START)
        with self.assertRaisesRegex(ValueError, 'at most 7 days'):
            sunshift.hold_extend(2, now=START)
        self.assertEqual(saved()['until'], START + (LONGEST - 1) * 60, 'the refused extension changed nothing')

    def test_an_extension_is_a_whole_number_of_minutes_above_zero(self):
        sunshift.hold_action(3300, minutes=60, now=START)
        for bad in (0, -5, '5', 2.5, None):
            with self.subTest(minutes=bad), self.assertRaisesRegex(ValueError, 'Extension must be positive'):
                sunshift.hold_extend(bad, now=START)

    def test_a_hold_that_lasts_until_the_user_lets_go_has_nothing_to_extend(self):
        sunshift.hold_action(3300, minutes=0, now=START)
        with self.assertRaisesRegex(ValueError, 'nothing to extend'):
            sunshift.hold_extend(5, now=START)
        sunshift.hold_action(None, now=START)
        with self.assertRaisesRegex(ValueError, 'Hold a colour first'):
            sunshift.hold_extend(5, now=START)

    def test_extending_a_hold_to_the_evening_makes_it_a_hold_by_the_clock(self):
        held = dt.datetime(2026, 12, 15, 10, 0).timestamp()
        sunshift.hold_action(5000, until='evening', now=held)
        before = saved()
        self.assertEqual((before['mode'], isinstance(before.get('day'), str)), ('evening', True))
        after = sunshift.hold_extend(30, now=held)
        self.assertEqual(after['until'], before['until'] + 1800)
        self.assertNotIn('mode', after)
        self.assertNotIn('day', after)
        self.assertEqual(saved(), after)

    def test_another_colour_keeps_the_end_the_day_the_mode_and_the_wheel(self):
        held = dt.datetime(2026, 12, 15, 10, 0).timestamp()
        sunshift.hold_action(5000, until='evening', wheel=True, now=held)
        before = saved()
        self.assertIs(before['wheel'], True)
        after = sunshift.hold_colour(4000, now=held + 60)
        self.assertEqual(after, before | dict(temperature=4000))
        self.assertEqual(saved(), after)

    def test_a_hold_without_the_wheel_has_no_wheel_mark(self):
        sunshift.hold_action(5000, minutes=30, now=START)
        self.assertNotIn('wheel', saved())
        self.assertNotIn('wheel', sunshift.hold_colour(4000, now=START + 1))
        self.assertNotIn('mode', saved())


class PauseLimits(TempCase):
    def test_a_pause_is_extended_by_a_minute_up_to_the_longest_pause_and_not_beyond(self):
        with mock.patch.object(sunshift.time, 'time', lambda: START):
            sunshift.pause_action('pause', LONGEST - 1)
            sunshift.pause_action('extend', 1)
            self.assertEqual(sunshift.read_pause()['until'], START + LONGEST * 60)
            with self.assertRaisesRegex(ValueError, 'at most 7 days'):
                sunshift.pause_action('extend', 1)
            self.assertEqual(sunshift.read_pause()['until'], START + LONGEST * 60)

    def test_an_extension_of_nothing_or_of_a_pause_without_an_end_is_refused(self):
        with mock.patch.object(sunshift.time, 'time', lambda: START):
            sunshift.pause_action('pause', 10)
            with self.assertRaisesRegex(ValueError, 'Extension must be positive'):
                sunshift.pause_action('extend', 0)
            sunshift.pause_action('pause', 0)
            self.assertEqual(sunshift.read_pause()['until'], -1)
            with self.assertRaisesRegex(ValueError, 'Start a timed pause'):
                sunshift.pause_action('extend', 5)
            self.assertEqual(sunshift.read_pause()['until'], -1)

    def test_a_pause_of_the_longest_length_is_taken_and_a_negative_one_is_not(self):
        with mock.patch.object(sunshift.time, 'time', lambda: START):
            sunshift.pause_action('pause', LONGEST)
            self.assertEqual(sunshift.read_pause()['until'], START + LONGEST * 60)
            with self.assertRaisesRegex(ValueError, 'cannot be negative'):
                sunshift.pause_action('pause', -1)
            with self.assertRaisesRegex(ValueError, 'at most 7 days'):
                sunshift.pause_action('pause', LONGEST + 1)


class StampsOfTheSun(TempCase):
    def test_a_time_stamp_is_plausible_below_a_hundred_billion_seconds_either_way(self):
        for stamp, plausible in ((99_999_999_999, True), (-99_999_999_999.0, True), (0, True), (1e11, False), (-1e11, False),
                                 (float('nan'), False), (float('inf'), False), ('1', False), (True, False), (None, False)):
            with self.subTest(stamp=stamp):
                self.assertIs(solar.plausible_stamp(stamp), plausible)


class CalendarBounds(TempCase):
    """What valid_calendar lets through at the edge of each limit: the half day around the sun's noon, and the civil twilight
    that lasts more than 0 seconds and less than four hours."""
    CALENDAR = None
    DATE = dt.date(2026, 6, 15)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.CALENDAR = solar.build_calendar(VIENNA, 2026)

    def setUp(self):
        super().setUp()
        self.base = copy.deepcopy(self.CALENDAR)
        tz, solar_date = solar.sun_day(VIENNA, 2026)
        self.noon = dt.datetime.combine(solar_date(self.DATE), dt.time(12), tzinfo=tz).timestamp()

    def valid(self, **events):
        calendar = copy.deepcopy(self.base)
        calendar['days'][self.DATE.isoformat()].update(events)
        return solar.valid_calendar(calendar, VIENNA, 2026)

    def test_the_calendar_as_built_is_valid(self):
        self.assertIs(solar.valid_calendar(self.base, VIENNA, 2026), True)

    def test_a_sunrise_lies_within_thirteen_hours_before_and_one_hour_after_the_noon(self):
        for stamp, ok in ((self.noon - 13 * 3600, True), (self.noon - 13 * 3600 - 1, False), (self.noon + 3600, True),
                          (self.noon + 3600 + 1, False)):
            with self.subTest(stamp=stamp - self.noon):
                self.assertIs(self.valid(sunrise=stamp, dawn=None), ok)

    def test_a_sunset_lies_within_one_hour_before_and_thirteen_hours_after_the_noon(self):
        for stamp, ok in ((self.noon + 13 * 3600, True), (self.noon + 13 * 3600 + 1, False), (self.noon - 3600, True),
                          (self.noon - 3600 - 1, False)):
            with self.subTest(stamp=stamp - self.noon):
                self.assertIs(self.valid(sunset=stamp, dusk=None), ok)

    def test_a_dawn_comes_less_than_four_hours_and_more_than_nothing_before_the_sunrise(self):
        sunrise = self.noon - 6 * 3600
        limit = solar.TWILIGHT_LIMIT
        for dawn, ok in ((sunrise - limit, False), (sunrise - limit + 1, True), (sunrise - 1, True), (sunrise, False),
                         (sunrise + 1, False)):
            with self.subTest(dawn=dawn - sunrise):
                self.assertIs(self.valid(sunrise=sunrise, dawn=dawn), ok)

    def test_a_dusk_comes_less_than_four_hours_and_more_than_nothing_after_the_sunset(self):
        sunset = self.noon + 6 * 3600
        limit = solar.TWILIGHT_LIMIT
        for dusk, ok in ((sunset + limit, False), (sunset + limit - 1, True), (sunset + 1, True), (sunset, False),
                         (sunset - 1, False)):
            with self.subTest(dusk=dusk - sunset):
                self.assertIs(self.valid(sunset=sunset, dusk=dusk), ok)

    def test_a_twilight_without_its_sun_event_is_not_valid(self):
        self.assertIs(self.valid(sunrise=None), False)
        self.assertIs(self.valid(sunset=float('nan')), False)

    def test_a_calendar_of_the_wrong_shape_is_refused_not_a_crash(self):
        for days in (None, {}, [], 'x'):
            calendar = copy.deepcopy(self.base) | dict(days=days)
            with self.subTest(days=days):
                self.assertIs(solar.valid_calendar(calendar, VIENNA, 2026), False)
        key = self.DATE.isoformat()
        for events in (None, [], {}, {'sunrise': None, 'sunset': None, 'dawn': None}, dict(self.base['days'][key], extra=None)):
            calendar = copy.deepcopy(self.base)
            calendar['days'][key] = events
            with self.subTest(events=events):
                self.assertIs(solar.valid_calendar(calendar, VIENNA, 2026), False)

    def test_the_same_year_and_place_only(self):
        self.assertIs(solar.valid_calendar(self.base, VIENNA, 2027), False)
        self.assertIs(solar.valid_calendar(self.base, dict(VIENNA, name='Graz'), 2026), False)
        self.assertIs(solar.valid_calendar([], VIENNA, 2026), False)


class Suggestions(TempCase):
    def test_a_name_is_looked_up_from_two_characters_and_a_postal_code_from_three_up_to_160(self):
        with mock.patch.object(solar, '_offline_search', return_value=([], True)) as search, \
                mock.patch.object(solar, 'system_country', return_value='CH'):
            for query, searched in (('a', False), ('ab', True), ('x' * 160, True), ('x' * 161, False), ('12', False),
                                    ('123', True), ('1' * 160, True), ('1' * 161, False), ('  ab  ', True)):
                with self.subTest(query=query):
                    search.reset_mock()
                    self.assertEqual(solar.suggest_locations(query), [])
                    self.assertEqual(search.called, searched)


def utc(*when):
    return dt.datetime(*when, tzinfo=dt.timezone.utc).timestamp()


class LateStage(TempCase):
    """The late stage of the evening, by fixed times in UTC: morning 07:00, evening 20:00, bedtime 23:00."""

    def setUp(self):
        super().setUp()
        self.env(TZ='UTC')
        time.tzset()
        self.c = sunshift.validate(dict(bedtime=True, bedtime_start='23:00'))

    def test_the_night_belongs_to_the_morning_after_the_last_evening_that_has_begun(self):
        events = [(100, 'sunset', None), (200, 'sunrise', None), (300, 'sunset', None), (400, 'sunrise', None)]
        self.assertEqual(sunshift.night_morning(100, events), 200, 'an evening that begins now has begun')
        self.assertIsNone(sunshift.night_morning(99, events), 'by day before the first evening there is no night')
        self.assertEqual(sunshift.night_morning(250, events), 200)
        self.assertEqual(sunshift.night_morning(300, events), 400)
        tie = [(100, 'sunset', None), (100, 'sunrise', None), (200, 'sunrise', None)]
        self.assertEqual(sunshift.night_morning(100, tie), 200, 'a morning at the very moment of the evening is not its night')

    def test_the_bedtime_before_a_morning_is_the_last_one_that_is_strictly_before_it(self):
        morning = utc(2026, 12, 16, 7, 0)
        self.assertEqual(sunshift.bedtime_before(self.c, morning), utc(2026, 12, 15, 23, 0))
        at_seven = sunshift.validate(dict(bedtime=True, bedtime_start='07:00'))
        self.assertEqual(sunshift.bedtime_before(at_seven, morning), utc(2026, 12, 15, 7, 0), 'not the morning itself')
        after_midnight = sunshift.validate(dict(bedtime=True, bedtime_start='01:30'))
        self.assertEqual(sunshift.bedtime_before(after_midnight, morning), utc(2026, 12, 16, 1, 30))

    def test_the_sleeping_daemon_wakes_for_each_late_fade_still_to_come_and_not_for_one_that_begins_now(self):
        begin = utc(2026, 12, 15, 23, 0)
        self.assertEqual(sunshift.bedtime_starts(self.c, begin), [utc(2026, 12, 16, 23, 0), utc(2026, 12, 17, 23, 0)])
        self.assertEqual(sunshift.bedtime_starts(self.c, begin - 1), [begin, utc(2026, 12, 16, 23, 0), utc(2026, 12, 17, 23, 0)])
        self.assertEqual(sunshift.bedtime_starts(dict(self.c, bedtime=False), begin), [])

    def test_the_brightness_set_in_the_late_stage_counts_until_the_next_evening_begins(self):
        now = utc(2026, 12, 16, 1, 0)
        self.assertIs(sunshift.note_late_brightness(self.c, now), True)
        saved = sunshift.read_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS, {})
        self.assertEqual(saved, dict(until=utc(2026, 12, 16, 20, 0), since=now))
        by_day = utc(2026, 12, 16, 12, 0)
        self.assertIs(sunshift.note_late_brightness(self.c, by_day), False)
        self.assertEqual(sunshift.read_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS, {}), saved)

    def note(self, until, since):
        sunshift.atomic_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS, dict(until=until, since=since))

    def test_a_note_of_the_brightness_ends_at_its_end_and_when_an_evening_has_begun_since(self):
        self.note(1000, 500)
        evening = [(800, 'sunset', None)]
        self.assertIs(sunshift.late_brightness_set(999, self.c, evening), False, 'an evening at 800 came after 500')
        self.assertIs(sunshift.late_brightness_set(1000, self.c, [(2000, 'sunset', None)]), False, 'it ends at its end')
        self.assertIs(sunshift.late_brightness_set(999, self.c, [(2000, 'sunset', None)]), True)
        self.assertIs(sunshift.late_brightness_set(700, self.c, [(700, 'sunset', None)]), False, 'an evening now has begun')
        self.assertIs(sunshift.late_brightness_set(700, self.c, [(701, 'sunset', None)]), True)
        self.assertIs(sunshift.late_brightness_set(700, self.c, [(500, 'sunset', None)]), True, 'one at the very moment it was set is no later')
        self.assertIs(sunshift.late_brightness_set(700, self.c, [(800, 'sunrise', None), (600, 'sunrise', None)]), True)

    def test_a_note_without_a_time_to_compare_counts_to_its_end(self):
        self.note(1000, 500)
        self.assertIs(sunshift.late_brightness_set(999, None, [(800, 'sunset', None)]), True)
        self.note(1000, 'x')
        self.assertIs(sunshift.late_brightness_set(999, self.c, [(800, 'sunset', None)]), True)
        self.note(1000, 5000)
        self.assertIs(sunshift.late_brightness_set(999, self.c, [(800, 'sunset', None)]), True, 'set in the future: the clock went back')
        self.assertIs(sunshift.late_brightness_set(999, self.c, [(800, 'sunset', None)]), True)
        sunshift.atomic_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS, dict(until='x'))
        self.assertIs(sunshift.late_brightness_set(999, self.c, []), False)
        (sunshift.STATE / sunshift.LATE_BRIGHTNESS).unlink()
        self.assertIs(sunshift.late_brightness_set(999, self.c, []), False)


class Consents(TempCase):
    def stamp(self, name, when):
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
        path = sunshift.RUNTIME / name
        path.touch()
        os.utime(path, (when, when))
        return path

    def test_a_revoke_on_its_way_counts_for_two_minutes_before_or_after_now(self):
        now = 2_000_000_000.0
        with mock.patch.object(sunshift.time, 'time', lambda: now):
            self.assertIs(sunshift.consent_off('auto_locate'), False)
            for age, off in ((0, True), (119, True), (120, False), (121, False), (-119, True), (-120, False)):
                with self.subTest(age=age):
                    self.stamp('auto_locate.off', now - age)
                    self.assertIs(sunshift.consent_off('auto_locate'), off)

    def test_a_switching_on_that_was_asked_before_the_last_revoke_is_expired(self):
        now = 2_000_000_000.0
        with mock.patch.object(sunshift.time, 'time', lambda: now):
            self.assertIs(sunshift.grant_expired('osm_search', now - 10), False, 'nothing was revoked')
            self.stamp('osm_search.revoked', now - 100)
            for asked, expired in ((now - 101, True), (now - 100, True), (now - 99, False), (None, False), ('x', False), (float('nan'), False)):
                with self.subTest(asked=asked):
                    self.assertIs(sunshift.grant_expired('osm_search', asked), expired)

    def test_a_note_of_a_revoke_from_the_future_says_nothing_of_what_came_first(self):
        now = 2_000_000_000.0
        with mock.patch.object(sunshift.time, 'time', lambda: now):
            for revoked, expired in ((now + 1, True), (now + 1.5, False), (now + 100, False)):
                with self.subTest(revoked=revoked):
                    self.stamp('osm_search.revoked', revoked)
                    self.assertIs(sunshift.grant_expired('osm_search', 0), expired)

    def test_the_note_of_a_revoke_keeps_the_later_of_two_and_forgets_one_from_the_future(self):
        now = 2_000_000_000.0
        path = sunshift.RUNTIME / 'auto_locate.revoked'
        with mock.patch.object(sunshift.time, 'time', lambda: now):
            sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
            sunshift.note_revoked('auto_locate', 0)
            self.assertEqual(path.stat().st_mtime, 0, 'a first note holds the time it was asked for')
            sunshift.note_revoked('auto_locate', 300)
            self.assertEqual(path.stat().st_mtime, 300)
            sunshift.note_revoked('auto_locate', 200)
            self.assertEqual(path.stat().st_mtime, 300, 'the later revoke stays when the earlier comes second')
            for before, kept in ((now, now), (now + 1, now + 1), (now + 1.5, 100.0), (now + 1000, 100.0)):
                with self.subTest(before=before):
                    self.stamp('auto_locate.revoked', before)
                    sunshift.note_revoked('auto_locate', 100)
                    self.assertEqual(path.stat().st_mtime, kept)
            self.stamp('auto_locate.revoked', now + 5)
            sunshift.note_revoked('auto_locate', 0)
            self.assertEqual(path.stat().st_mtime, 0)

    def test_the_stamp_of_a_revoke_is_its_change_times_and_none_without_one(self):
        self.assertIsNone(sunshift.revoke_stamp('auto_locate'))
        path = self.stamp('auto_locate.revoked', 1_700_000_000)
        found = path.stat()
        self.assertEqual(sunshift.revoke_stamp('auto_locate'), (found.st_mtime_ns, found.st_ctime_ns))


class PanelWords(TempCase):
    def setUp(self):
        super().setUp()
        self.env(TZ='UTC')
        time.tzset()

    def test_a_time_of_the_day_is_said_by_the_day_it_falls_on(self):
        now = utc(2026, 12, 15, 10, 0)
        for until, words in ((utc(2026, 12, 15, 12, 5), '12:05'), (utc(2026, 12, 14, 9, 5), '09:05'), (utc(2026, 12, 16, 9, 5), 'tomorrow 09:05'),
                             (utc(2026, 12, 17, 9, 5), 'Thu 09:05'), (utc(2026, 12, 21, 23, 59), 'Mon 23:59')):
            with self.subTest(until=words):
                self.assertEqual(panel_data.until_clock(until, None, now), words)

    def test_a_pause_is_said_with_its_end_or_as_until_you_resume(self):
        self.assertEqual(panel_data.status_text(dict(paused=True)), 'Paused · until you resume')
        self.assertEqual(panel_data.status_text(dict(paused=True, until=-1)), 'Paused · until you resume')
        self.assertEqual(panel_data.status_text(dict(paused=True, until=utc(2026, 12, 16, 9, 5))), 'Paused · until 09:05')

    def test_the_other_clock_of_a_place_is_said_by_how_far_it_is_ahead_or_behind(self):
        now = utc(2026, 12, 15, 10, 0)

        def hint(zone, here='UTC'):
            self.env(TZ=here)
            time.tzset()
            return panel_data.zone_hint(dict(mode='solar', location=dict(timezone=zone)), now)
        self.assertEqual(hint('Europe/Berlin'), "Times here are on Europe/Berlin time, 1 hour ahead of this computer's clock.")
        self.assertEqual(hint('Asia/Kolkata'), "Times here are on Asia/Kolkata time, 5 h 30 min ahead of this computer's clock.")
        self.assertEqual(hint('America/New_York'), "Times here are on America/New_York time, 5 hours behind this computer's clock.")
        self.assertEqual(hint('Asia/Kathmandu', here='Asia/Kolkata'), "Times here are on Asia/Kathmandu time, 15 min ahead of this computer's clock.")
        self.assertEqual(hint('Asia/Kolkata', here='Asia/Kathmandu'), "Times here are on Asia/Kolkata time, 15 min behind this computer's clock.")
        self.assertEqual(hint('UTC'), '')
        self.assertEqual(panel_data.zone_hint(dict(mode='manual', location=dict(timezone='Asia/Kolkata')), now), '')
        self.assertEqual(panel_data.zone_hint(dict(mode='solar', location=None), now), '')

    def test_twilight_fades_are_said_in_whole_minutes_and_not_at_all_without_twilight(self):
        schedule = dict(rise_span=3600, set_span=0)
        self.assertEqual(panel_data.twilight_minutes(dict(mode='solar', twilight=True), schedule), dict(morning=60, evening=None))
        self.assertEqual(panel_data.twilight_minutes(dict(mode='solar', twilight=True), dict(rise_span=1500, set_span=1620)),
                         dict(morning=25, evening=27))
        self.assertIsNone(panel_data.twilight_minutes(dict(mode='solar', twilight=False), schedule))
        self.assertIsNone(panel_data.twilight_minutes(dict(mode='manual', twilight=True), schedule))


class RemovalSteps(TempCase):
    def setUp(self):
        super().setUp()
        self.plugin = self.tmp / 'plugin'
        for name in removal.FILES:
            (self.plugin / name).parent.mkdir(parents=True, exist_ok=True)
            (self.plugin / name).write_text(f'# {name}\n')
        self.env(XDG_STATE_HOME=str(self.tmp / 'state'), XDG_RUNTIME_DIR=str(self.tmp / 'run'))
        self.folder = self.tmp / 'state/sunshift'
        self.target = self.folder / 'removal'

    def old(self, path, seconds=120):
        stamp = time.time() - seconds
        os.utime(path, (stamp, stamp), follow_symlinks=False)
        return path

    def test_a_copy_is_stale_after_a_minute_and_a_missing_one_is_not(self):
        path = self.tmp / 'copy'
        path.mkdir()
        with mock.patch.object(removal.time, 'time', lambda: 5000.0):
            for age, stale in ((0, False), (60, False), (61, True), (-100, False)):
                with self.subTest(age=age):
                    os.utime(path, (5000 - age, 5000 - age))
                    self.assertIs(removal.stale(path), stale)
            self.assertIs(removal.stale(self.tmp / 'missing'), False)

    def test_a_kept_copy_is_whole_and_only_stale_copies_beside_it_go(self):
        self.folder.mkdir(parents=True)
        removal.keep(self.plugin, self.target)
        stale_dir = self.target.resolve()
        self.old(stale_dir)
        stale_link = self.folder / '.removal-link-12-34'
        stale_link.symlink_to(stale_dir.name)
        self.old(stale_link)
        recent = self.folder / '.removal-recent'
        recent.mkdir()
        recent_link = self.folder / '.removal-recentlink'
        recent_link.symlink_to('nowhere')
        removal.keep(self.plugin, self.target)
        removal.keep(self.plugin, self.target)  # a folder and its sub-folders that are there already are no mistake
        self.assertFalse(os.path.lexists(stale_dir))
        self.assertFalse(os.path.lexists(stale_link))
        self.assertTrue(recent.is_dir())
        self.assertTrue(os.path.lexists(recent_link))
        copy = self.folder / os.readlink(self.target)
        self.assertEqual(sorted(p.relative_to(copy).as_posix() for p in copy.rglob('*') if p.is_file()), sorted([*removal.FILES, 'plugin']))
        self.assertEqual((copy / 'plugin').read_text(), f'{self.plugin}\n')

    def test_a_stale_copy_that_cannot_be_removed_does_not_stop_the_start(self):
        self.folder.mkdir(parents=True)
        removal.keep(self.plugin, self.target)
        stuck = self.target.resolve()
        self.old(stuck)
        with mock.patch.object(shutil, 'rmtree', side_effect=PermissionError) as remove:
            removal.keep(self.plugin, self.target)
            remove.assert_called_once()
        self.assertTrue((stuck / 'share/keys.py').exists())
        self.assertNotEqual(self.target.resolve(), stuck)
        self.assertTrue(self.target.is_symlink())

    def test_a_folder_that_does_not_go_in_time_is_not_removed(self):
        present = self.tmp / 'present'
        present.mkdir()
        self.assertIs(removal.removed(present, 0, None, 0), False)
        self.assertIs(removal.removed(self.tmp / 'absent', 0, None, 0), True)
        self.assertEqual(removal.number('SUNSHIFT_NOT_SET_HERE', 7.0), 7.0)


def load_cleanup():
    spec = importlib.util.spec_from_file_location('cleanup_under_test', ROOT / 'migration/cleanup.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CleanupSteps(TempCase):
    def setUp(self):
        super().setUp()
        self.cleanup = load_cleanup()
        self.folder = self.tmp / 'plugin'
        self.folder.mkdir()

    def run_main(self, *names, preview=False):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.cleanup.main(str(self.folder), *names, preview=preview)
        return out.getvalue().splitlines()

    def test_a_preview_names_what_would_go_and_the_folder_when_all_of_it_would(self):
        (self.folder / 'a.py').write_text('x')
        self.assertEqual(self.run_main('a.py', preview=True), [f'Would: Remove {self.folder}/a.py', f'Would: Remove {self.folder}'])
        self.assertTrue((self.folder / 'a.py').exists(), 'a preview removes nothing')

    def test_a_folder_with_a_file_of_the_users_stays_and_says_so(self):
        (self.folder / 'a.py').write_text('x')
        (self.folder / 'mine.txt').write_text('mine')
        note = f'Note: {self.folder} holds files Sunshift 1.9 did not put there, so they stay, and so does the folder.'
        self.assertEqual(self.run_main('a.py', preview=True), [f'Would: Remove {self.folder}/a.py', note])
        self.assertEqual(self.run_main('a.py'), [note])
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ['mine.txt'])

    def test_a_sub_folder_goes_only_when_nothing_of_the_users_is_in_it(self):
        for name in ('whole', 'shared'):
            (self.folder / name).mkdir()
            (self.folder / name / 'x.py').write_text('x')
        (self.folder / 'shared/mine.txt').write_text('mine')
        lines = self.run_main('whole/x.py', 'shared/x.py', preview=True)
        self.assertEqual(lines[:3], [f'Would: Remove {self.folder}/whole/x.py', f'Would: Remove {self.folder}/whole',
                                     f'Would: Remove {self.folder}/shared/x.py'])
        self.assertNotIn(f'Would: Remove {self.folder}/shared', lines)
        self.assertNotIn(f'Would: Remove {self.folder}', lines)
        self.run_main('whole/x.py', 'shared/x.py')
        self.assertEqual(sorted(p.relative_to(self.folder).as_posix() for p in self.folder.rglob('*')), ['shared', 'shared/mine.txt'])

    def test_a_run_without_preview_removes_for_real(self):
        (self.folder / 'a.py').write_text('x')
        self.assertEqual(self.run_main('a.py'), [])
        self.assertFalse(self.folder.exists())

    def test_a_preview_counts_a_sub_folder_that_stays_as_known_and_does_not_add_a_note_for_it(self):
        (self.folder / 'sub').mkdir()
        (self.folder / 'sub/a.py').write_text('x')
        (self.folder / 'sub/b.txt').write_text('y')
        self.assertEqual(self.run_main('sub/a.py', preview=True), [f'Would: Remove {self.folder}/sub/a.py'])

    def test_main_removes_for_real_unless_it_is_asked_for_a_preview(self):
        (self.folder / 'a.py').write_text('x')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.cleanup.main(str(self.folder), 'a.py')
        self.assertEqual((out.getvalue(), self.folder.exists()), ('', False))

    def test_a_name_that_leaves_the_folder_or_names_nothing_is_refused(self):
        for name in ('../a.py', './a.py', 'a//b.py', 'sub/../a.py', '/a.py', ''):
            with self.subTest(name=name), self.assertRaises(SystemExit) as stop:
                self.cleanup.main(str(self.folder), name)
            self.assertEqual(stop.exception.code, 'cleanup.py: unsafe name')

    def test_only_the_index_files_of_the_place_list_go_from_its_folder(self):
        places = self.folder / 'places'
        places.mkdir()
        mine = ['index-notahex.sqlite', 'index-0123456789ab.sqlite.bak', 'mine.sqlite']
        ours = ['index-0123456789ab.sqlite', 'index-0123456789ab.sqlite-wal', '.index.lock', '.index-0123456789ab.sqlite.123']
        for name in [*mine, *ours]:
            (places / name).write_text('x')
        self.run_main('places/index-*', 'places/.index*')
        self.assertEqual(sorted(p.name for p in places.iterdir()), sorted(mine))

    def test_the_command_line_names_its_use_and_takes_the_preview_word_first(self):
        script = str(ROOT / 'migration/cleanup.py')
        for words in ([], ['--preview']):
            with self.subTest(words=words):
                done = subprocess.run([sys.executable, '-I', script, *words], capture_output=True, text=True)
                self.assertEqual((done.returncode, done.stderr.strip()), (1, 'Usage: cleanup.py [--preview] <folder> <name or pattern>...'))
        for words in ([str(self.folder)], ['--preview', str(self.folder)]):
            with self.subTest(words=words):  # a folder alone is a run with nothing to remove
                done = subprocess.run([sys.executable, '-I', script, *words], capture_output=True, text=True)
                self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.folder.mkdir(exist_ok=True)  # the run with nothing to remove took the empty folder
        (self.folder / 'a.py').write_text('x')
        done = subprocess.run([sys.executable, '-I', script, '--preview', str(self.folder), 'a.py'], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout.splitlines()), (0, [f'Would: Remove {self.folder}/a.py', f'Would: Remove {self.folder}']))
        self.assertTrue((self.folder / 'a.py').exists())
        done = subprocess.run([sys.executable, '-I', script, str(self.folder), 'a.py'], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (0, ''))
        self.assertFalse(self.folder.exists())


class ProfileTimes(TempCase):
    """The times at which hyprsunset applies a profile of its own, which the daemon sets its colour again after."""

    def setUp(self):
        super().setUp()
        self.env(TZ='UTC')
        time.tzset()

    def test_a_time_is_read_from_a_line_of_its_own_within_a_day(self):
        text = '\n'.join(['time = 07:00', '  time=23:59  # evening', 'time = 0:05', 'time = 24:00', 'time = 12:60', 'time = 7:7',
                          'profile {', 'time = 07:00', '# time = 03:00', 'time = 12:30 extra'])
        self.assertEqual(desktop.profile_times(text), [5, 420, 1439])
        self.assertEqual(desktop.profile_times('time = 23:59\ntime = 00:59'), [59, 1439])
        self.assertEqual(desktop.profile_times(''), [])

    def test_the_colour_is_set_again_in_each_of_the_five_seconds_after_such_a_time(self):
        times = [7 * 60]
        for second, after in ((-1, False), (0, True), (4, True), (5, False), (6, False)):
            with self.subTest(second=second):
                self.assertIs(desktop.after_profile_time(times, utc(2026, 12, 15, 7, 0, 0) + second), after)
        self.assertIs(desktop.after_profile_time(times, utc(2026, 12, 15, 7, 0, 7), within=8), True)
        self.assertIs(desktop.after_profile_time([], utc(2026, 12, 15, 7, 0, 0)), False)
        self.assertIs(desktop.after_profile_time([7 * 60 + 1], utc(2026, 12, 15, 7, 1, 30)), False)
        self.assertIs(desktop.after_profile_time([7 * 60 + 1], utc(2026, 12, 15, 7, 1, 3)), True)

    def test_the_wait_for_the_next_such_time_is_to_it_plus_half_a_second_and_one_second_right_after_one(self):
        times = [7 * 60, 19 * 60 + 30]
        for now, wait in ((utc(2026, 12, 15, 6, 0), 3600.5), (utc(2026, 12, 15, 7, 10), 12 * 3600 + 20 * 60 + .5),
                          (utc(2026, 12, 15, 19, 31), 11 * 3600 + 29 * 60 + .5), (utc(2026, 12, 15, 7, 0, 3), 1.)):
            with self.subTest(now=now):
                self.assertEqual(desktop.profile_wait(times, now), wait)
        self.assertIsNone(desktop.profile_wait([], utc(2026, 12, 15, 6, 0)))
        self.assertEqual(desktop.profile_wait([60], utc(2026, 12, 15, 1, 0, 10)), 24 * 3600 - 10 + .5, 'the next day of the same time')


class Dips(TempCase):
    """The levels a screen stood at before it got darker, saved so that a start while they hold still knows them."""

    def write(self, text):
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        (sunshift.STATE / sunshift.DIMMER).write_text(text)

    def test_a_saved_dip_is_two_finite_numbers_with_a_level_from_nothing_to_full(self):
        for text, found in (('{"DP-1": [0, 5]}', {'DP-1': (0, 5)}), ('{"DP-1": [100, -5.5]}', {'DP-1': (100, -5.5)}),
                            ('{"DP-1": [50.5, 1e12]}', {'DP-1': (50.5, 1e12)}), ('{}', {}),
                            ('{"DP-1": [-0.1, 5]}', None), ('{"DP-1": [100.1, 5]}', None), ('{"DP-1": [50]}', None),
                            ('{"DP-1": [50, 5, 7]}', None), ('{"DP-1": ["50", 5]}', None), ('{"DP-1": [true, 5]}', None),
                            ('{"DP-1": [50, NaN]}', None), ('{"DP-1": [Infinity, 5]}', None), ('{"DP-1": {"a": 1}}', None),
                            ('[]', None), ('{"DP-1": [1e999, 5]}', None), ('not json', None), ('{"DP-1": [1, 2], "DP-2": [1]}', None)):
            with self.subTest(text=text):
                self.write(text)
                self.assertEqual(sunshift.read_dimmer(), found)
                self.assertEqual(sunshift.dimmer_problem(), None if found is not None else sunshift.DIMMER_DAMAGED)

    def test_no_file_is_no_dips_and_no_problem(self):
        self.assertEqual(sunshift.read_dimmer(), {})
        self.assertIsNone(sunshift.dimmer_problem())

    def test_a_saved_dip_holds_while_the_screen_is_darker_than_it_stood_by_more_than_half(self):
        self.write('{"A": [50, 900], "B": [50, 900], "C": [50, 900]}')
        dips = sunshift.load_dips({'A': 49.4, 'B': 49.5, 'C': 20, 'D': 10}, 1000.0, 930.0)
        self.assertEqual(dips, {'A': (50, 1000.0 - 30.0), 'C': (50, 1000.0 - 30.0)})

    def test_a_dip_that_was_saved_in_the_future_counts_from_now(self):
        self.write('{"A": [50, 5000]}')
        self.assertEqual(sunshift.load_dips({'A': 10}, 1000.0, 930.0), {'A': (50, 1000.0)})
        self.assertEqual(sunshift.load_dips({'A': 10}, 1000.0, 5000.0), {'A': (50, 1000.0)})

    def test_the_dips_are_written_with_the_wall_clock_time_they_fell_at(self):
        self.assertIs(sunshift.save_dips({'A': (55.26, 990.0)}, 1000.0, 5000.0), True)
        self.assertEqual(sunshift.read_json(sunshift.STATE / sunshift.DIMMER, None), {'A': [55.3, 4990.0]})
        with mock.patch.object(sunshift, 'atomic_json', side_effect=OSError('disk full')):
            self.assertIs(sunshift.save_dips({'A': (55.0, 990.0)}, 1000.0, 5000.0), False)


class ZoneTables(TempCase):
    def table(self, *lines):
        path = self.tmp / 'zone.tab'
        path.write_text('\n'.join(lines) + '\n')
        return path

    def test_a_coordinate_of_the_zone_table_is_degrees_minutes_and_seconds(self):
        for text, width, value in (('+4812', 2, 48 + 12 / 60), ('-4812', 2, -(48 + 12 / 60)), ('+481230', 2, 48 + 12 / 60 + 30 / 3600),
                                   ('+0161215', 3, 16 + 12 / 60 + 15 / 3600), ('-0161200', 3, -(16 + 12 / 60)), ('+00000', 3, 0)):
            with self.subTest(text=text):
                self.assertAlmostEqual(solar._degrees(text, width), value, places=9)

    def test_the_rows_of_the_zone_table_are_its_places_without_comments_and_short_lines(self):
        path = self.table('# a comment', '#XX\t+4723+00832\tEurope/Nowhere', 'CH\t+4723+00832\tEurope/Zurich\tcomment',
                          'DE\t+5230+01322', 'DE\tnot a position\tEurope/Berlin', 'AT\t+481230+0162330\tEurope/Vienna')
        with mock.patch.object(solar, 'ZONE_TABLES', (str(path), str(path))):
            rows = solar._zone_rows()
        self.assertEqual([(country, zone) for country, _, _, zone in rows], [('CH', 'Europe/Zurich'), ('AT', 'Europe/Vienna')])
        self.assertAlmostEqual(rows[0][1], 47 + 23 / 60, places=9)
        self.assertAlmostEqual(rows[0][2], 8 + 32 / 60, places=9)
        self.assertAlmostEqual(rows[1][1], 48 + 12 / 60 + 30 / 3600, places=9)
        self.assertAlmostEqual(rows[1][2], 16 + 23 / 60 + 30 / 3600, places=9)
        with mock.patch.object(solar, 'ZONE_TABLES', (str(self.tmp / 'missing'), str(path))):
            self.assertEqual(solar._zone_rows(), [])

    def test_this_computers_country_is_the_first_one_listed_for_its_zone(self):
        path = self.table('#XX\t+4723+00832\tEurope/Berlin', 'XY\tEurope/Berlin', 'DE,AT\t+5230+01322\tEurope/Berlin\tmain', 'FR\t+4852+00220\tEurope/Paris')
        self.env(TZ='Europe/Berlin')
        with mock.patch.object(solar, 'ZONE_TABLES', (str(self.tmp / 'missing'), str(path))):
            self.assertEqual(solar.system_country(), 'DE')
        self.env(TZ='Europe/Paris')
        with mock.patch.object(solar, 'ZONE_TABLES', (str(path),)):
            self.assertEqual(solar.system_country(), 'FR')
        self.env(TZ='Asia/Kolkata')
        with mock.patch.object(solar, 'ZONE_TABLES', (str(path),)):
            self.assertIsNone(solar.system_country())

    def test_the_distance_between_places_is_the_one_over_the_earths_surface(self):
        def by_cosines(p1, l1, p2, l2):
            p1, l1, p2, l2 = map(math.radians, (p1, l1, p2, l2))
            return 6371 * math.acos(math.sin(p1) * math.sin(p2) + math.cos(p1) * math.cos(p2) * math.cos(l2 - l1))
        self.assertAlmostEqual(solar._km(0, 0, 0, 90), 6371 * math.pi / 2, places=3)
        self.assertAlmostEqual(solar._km(90, 0, -90, 0), 6371 * math.pi, places=3)
        self.assertEqual(solar._km(0, 0, 0, 0), 0)
        for places in ((47.37, 8.54, 48.21, 16.37), (60, 0, 60, 90), (-33.9, 151.2, 51.5, -0.1)):
            with self.subTest(places=places):
                self.assertAlmostEqual(solar._km(*places), by_cosines(*places), places=3)

class CommandLine(TempCase):
    """What the commands say and do when no number is given, and what they refuse."""

    def cli(self, *words):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with mock.patch.object(sys, 'argv', ['sunshift', *words]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                sunshift.main()
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_an_hour_is_the_length_of_a_pause_a_hold_and_of_each_extension_without_a_number(self):
        with mock.patch.object(sunshift.time, 'time', lambda: START):
            self.assertEqual(self.cli('pause')[0], 0)
            self.assertEqual(sunshift.read_pause()['until'], START + 3600)
            self.assertEqual(self.cli('extend')[0], 0)
            self.assertEqual(sunshift.read_pause()['until'], START + 7200)
            self.assertEqual(self.cli('hold', '4200')[0], 0)
            self.assertEqual(saved()['until'], START + 3600)
            self.assertEqual(self.cli('hold', 'extend')[0], 0)
            self.assertEqual(saved()['until'], START + 7200)
            self.assertEqual(self.cli('hold', 'extend', '--minutes', '5')[0], 0)
            self.assertEqual(saved()['until'], START + 7500)
            self.assertEqual(self.cli('hold', 'colour', '3300')[0], 0)
            self.assertEqual((saved()['temperature'], saved()['until']), (3300, START + 7500))
            self.assertEqual(self.cli('hold', 'off')[0], 0)
            self.assertEqual(saved(), {})

    def test_what_does_not_fit_is_refused_with_the_way_to_write_it(self):
        hold = 'Use: sunshift hold <Kelvin> [--minutes N | --until evening|tomorrow], sunshift hold extend [--minutes N], '
        for words, message in ((('hold', 'colour', '3300', '--minutes', '5'), hold), (('hold', 'colour', '3300', '--until', 'evening'), hold),
                               (('hold', 'colour'), hold), (('hold', 'colour', 'warm'), hold), (('hold', 'off', '--minutes', '5'), hold),
                               (('hold', 'off', '--until', 'evening'), hold), (('hold', 'extend', '--until', 'evening'), hold),
                               (('hold', '4200', '--minutes', '5', '--until', 'evening'), hold), (('hold', 'warm'), hold), (('hold',), hold),
                               (('hold', '123456'), hold),
                               (('repair', 'x'), 'repair takes no value'), (('keys', 'bogus'), 'Use: sunshift keys add, sunshift keys remove or sunshift keys status'),
                               (('keys',), 'Use: sunshift keys add'),
                               (('indicator', 'x'), 'Use: sunshift indicator hide, sunshift indicator show or sunshift indicator status'),
                               (('nightlight', 'x'), 'Use: sunshift nightlight refresh'), (('preview', 'x'), 'Use: sunshift preview <Kelvin> or sunshift preview off'),
                               (('app', 'add', 'mpv'), 'Use: sunshift app add, sunshift app list, or: sunshift app remove <window class>'),
                               (('app', 'remove'), 'Use: sunshift app add'), (('app', 'list', 'mpv'), 'Use: sunshift app add'),
                               (('locate', 'Bern', '--online', '--offline'), 'Use --online or --offline, not both.')):
            with self.subTest(words=words):
                code, out, err = self.cli(*words)
                self.assertEqual((code, out), (2, ''))
                self.assertIn(message, err)

    def test_a_hold_of_a_colour_by_the_command_line_is_taken_with_its_options_where_they_fit(self):
        with mock.patch.object(sunshift.time, 'time', lambda: START):
            self.assertEqual(self.cli('hold', '4200', '--minutes', '5')[0], 0)
            self.assertEqual(saved()['until'], START + 300)
            self.assertEqual(self.cli('hold', '4200', '--until', 'tomorrow')[0], 0)
            self.assertEqual(saved()['mode'], 'tomorrow')
            self.assertEqual(self.cli('hold', 'colour', '4300')[0], 0)
            self.assertEqual((saved()['temperature'], saved()['mode']), (4300, 'tomorrow'))


class Turns(TempCase):
    """The next morning and evening, which a pause or a hold ends at: strictly after now, on the clock of the schedule."""

    def setUp(self):
        super().setUp()
        self.env(TZ='UTC')
        time.tzset()
        self.fixed = sunshift.validate(dict(morning='07:00', evening='20:00'))

    def test_the_next_evening_and_morning_come_strictly_after_now(self):
        self.assertEqual(sunshift.next_evening(utc(2026, 12, 15, 19, 59, 59), self.fixed), utc(2026, 12, 15, 20, 0))
        self.assertEqual(sunshift.next_evening(utc(2026, 12, 15, 20, 0), self.fixed), utc(2026, 12, 16, 20, 0))
        self.assertEqual(sunshift.next_morning(utc(2026, 12, 15, 6, 59, 59), self.fixed), utc(2026, 12, 15, 7, 0))
        self.assertEqual(sunshift.next_morning(utc(2026, 12, 15, 7, 0), self.fixed), utc(2026, 12, 16, 7, 0))

    def test_with_the_sun_the_next_evening_and_morning_are_the_next_events_strictly_after_now(self):
        solar_config = sunshift.validate(dict(mode='solar', location=VIENNA))
        now = utc(2026, 6, 15, 12, 0)
        events = sunshift.schedule_events(solar_config, now)
        sunset = next(stamp for stamp, kind, _ in events if kind == 'sunset' and stamp > now)
        sunrise = next(stamp for stamp, kind, _ in events if kind == 'sunrise' and stamp > now)
        self.assertEqual(sunshift.next_evening(sunset - 1, solar_config), sunset)
        self.assertGreater(sunshift.next_evening(sunset, solar_config), sunset)
        self.assertEqual(sunshift.next_morning(sunrise - 1, solar_config), sunrise)
        self.assertGreater(sunshift.next_morning(sunrise, solar_config), sunrise)

    def test_tomorrows_evening_is_the_one_of_the_next_calendar_day(self):
        self.assertEqual(sunshift.tomorrow_evening(utc(2026, 12, 15, 10, 0), self.fixed), utc(2026, 12, 16, 20, 0))
        self.assertEqual(sunshift.tomorrow_evening(utc(2026, 12, 15, 21, 0), self.fixed), utc(2026, 12, 16, 20, 0))
        after_midnight = sunshift.validate(dict(morning='08:00', evening='01:00'))
        # An evening at 01:00 belongs to the day before: just after midnight the one still to come is yesterday's.
        self.assertEqual(sunshift.tomorrow_evening(utc(2026, 12, 16, 0, 30), after_midnight), utc(2026, 12, 17, 1, 0))
        self.assertEqual(sunshift.tomorrow_evening(utc(2026, 12, 16, 12, 0), after_midnight), utc(2026, 12, 18, 1, 0))

    def test_the_day_of_an_evening_or_morning_is_found_from_its_moment(self):
        after_midnight = sunshift.validate(dict(morning='08:00', evening='01:00'))
        self.assertEqual(sunshift.evening_day(self.fixed, utc(2026, 12, 15, 20, 0)), '2026-12-15')
        self.assertIsNone(sunshift.evening_day(self.fixed, utc(2026, 12, 15, 20, 1)))
        self.assertEqual(sunshift.evening_day(after_midnight, utc(2026, 12, 16, 1, 0)), '2026-12-15')
        self.assertEqual(sunshift.morning_day(self.fixed, utc(2026, 12, 15, 7, 0)), dt.date(2026, 12, 15))
        self.assertIsNone(sunshift.morning_day(self.fixed, utc(2026, 12, 15, 7, 1)))
        self.assertIsNone(sunshift.morning_day(self.fixed, utc(2026, 12, 15, 6, 59)))


if __name__ == '__main__':
    unittest.main()


class RemovalTidy(TempCase):
    """What the tidying up decides, with the two modules it asks replaced by answers, so each step is seen on its own."""

    def setUp(self):
        super().setUp()
        self.folder = self.tmp / 'hypr'
        self.folder.mkdir()
        self.calls = []

    def tidy(self, loaded=False, file='absent', foreign=False, remembered=False, still=True, remove=None, show=None, before=None):
        (self.folder / keys.FILE).unlink(missing_ok=True)
        if file == 'present':
            (self.folder / keys.FILE).write_text('x')
        asked = []

        def is_loaded(path, line):
            asked.append(path)
            return loaded
        patches = [mock.patch.object(keys, 'hypr', lambda: self.folder), mock.patch.object(keys, 'loaded', is_loaded),
                   mock.patch.object(keys, 'foreign', lambda path: foreign),
                   mock.patch.object(keys, 'remove', remove or (lambda: dict(removed=1))),
                   mock.patch.object(indicator, 'remembered', lambda: remembered),
                   mock.patch.object(indicator, 'show', show or (lambda saved: dict(shown=1, saved=saved))),
                   mock.patch.object(removal, 'still', lambda plugin, mine: still)]
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            result = removal.tidy(self.tmp / 'plugin', 'mine', before)
        self.calls = asked
        return result

    def test_the_keys_go_when_the_main_file_loads_them_and_the_icon_when_sunshift_hid_it(self):
        self.assertEqual(self.tidy(loaded=True, remembered=True), dict(keys=dict(removed=1), indicator=dict(shown=1, saved=True)))
        self.assertEqual(self.calls, [self.folder / 'hyprland.lua'])

    def test_the_keys_go_when_their_own_file_is_there_and_is_not_the_users(self):
        self.assertEqual(self.tidy(file='present'), dict(keys=dict(removed=1)))

    def test_the_keys_stay_when_their_file_is_the_users_own_or_missing_and_nothing_loads_them(self):
        self.assertEqual(self.tidy(file='present', foreign=True), {})
        self.assertEqual(self.tidy(file='absent'), {})
        self.assertEqual(self.tidy(loaded=True, file='absent', foreign=True), dict(keys=dict(removed=1)))

    def test_the_icons_place_read_before_the_wait_is_used_when_its_file_went_meanwhile(self):
        self.assertEqual(self.tidy(before='place'), dict(indicator=dict(shown=1, saved='place')))
        # Gone alone, the link beside it still there: the icon came back meanwhile, and what the user did after that counts.
        removal.state().mkdir(parents=True)
        self.assertEqual(self.tidy(before='place'), dict(indicator=dict(shown=1, saved='place')))  # only made anew
        (removal.state() / 'removal').symlink_to('mine')
        self.assertEqual(self.tidy(before='place'), {})
        shutil.rmtree(removal.state())
        self.assertEqual(self.tidy(before='place', remembered='newer'), dict(indicator=dict(shown=1, saved='newer')))

    def test_nothing_is_changed_once_a_new_service_has_started(self):
        self.assertEqual(self.tidy(loaded=True, remembered=True, still=False), {})

    def test_a_step_that_fails_is_named_and_the_other_still_runs(self):
        def refuse():
            raise OSError('no keys today')

        def refuse_too(saved):
            raise ValueError('no icon today')
        self.assertEqual(self.tidy(loaded=True, remembered=True, remove=refuse, show=refuse_too),
                         dict(keys=dict(error='no keys today'), indicator=dict(error='no icon today')))
        self.assertEqual(self.tidy(loaded=True, remembered=True, remove=refuse), dict(keys=dict(error='no keys today'), indicator=dict(shown=1, saved=True)))


class RemovalMain(TempCase):
    def setUp(self):
        super().setUp()
        self.env(XDG_STATE_HOME=str(self.tmp / 'state'), XDG_RUNTIME_DIR=str(self.tmp / 'run'))

    def test_the_kept_copy_is_made_by_keep_and_the_program_folder_goes_first_on_the_path(self):
        path = ['elsewhere']
        with mock.patch.object(sys, 'path', path):
            self.assertEqual(removal.main(['--keep']), 0)
        self.assertEqual(path[0], str(removal.HERE))
        self.assertTrue((self.tmp / 'state/sunshift/removal').is_symlink())

    def test_anything_but_keep_or_after_is_refused_with_two(self):
        for argv in ([], ['--other'], ['--after', '--keep'], ['--keep', '--after']):
            with self.subTest(argv=argv):
                self.assertEqual(removal.main(argv), 2)

    def test_a_copy_without_a_plugin_note_ends_quietly(self):
        here = self.tmp / 'copy/share'
        here.mkdir(parents=True)
        out = io.StringIO()
        with mock.patch.object(removal, 'HERE', here), contextlib.redirect_stdout(out):
            self.assertEqual(removal.main(['--after']), 0)
        self.assertEqual(out.getvalue(), '')

    def test_the_waits_come_from_the_environment_and_the_result_is_printed_as_json(self):
        here = self.tmp / 'copy/share'
        here.mkdir(parents=True)
        (self.tmp / 'copy/plugin').write_text(f'{self.tmp}/plugin\n')
        self.env(SUNSHIFT_REMOVAL_WAIT='3.5', SUNSHIFT_REMOVAL_SURE='0.25')
        (self.tmp / 'state/sunshift').mkdir(parents=True)
        (self.tmp / 'state/sunshift/removal').symlink_to('.removal-abc')
        seen = []

        def removed(plugin, wait, mine, sure):
            seen.append((plugin, wait, mine, sure))
            return True
        for answer, printed in ((True, dict(keys=dict(removed=1))), (False, None)):
            seen.clear()
            out = io.StringIO()
            with mock.patch.object(removal, 'HERE', here), mock.patch.object(keys, 'lua', lambda: 'tools'), \
                    mock.patch.object(removal, 'removed', lambda *a: seen.append(a) or answer), \
                    mock.patch.object(removal, 'tidy', lambda plugin, mine, memory: printed), contextlib.redirect_stdout(out):
                self.assertEqual(removal.main(['--after']), 0)
            self.assertEqual(seen, [(self.tmp / 'plugin', 3.5, '.removal-abc', 0.25)])
            self.assertEqual(out.getvalue(), json.dumps(printed) + '\n' if answer else '')

    def test_a_failed_step_ends_with_one_also_when_the_desktop_cannot_be_told(self):
        here = self.tmp / 'copy/share'
        here.mkdir(parents=True)
        (self.tmp / 'copy/plugin').write_text(f'{self.tmp}/plugin\n')
        (self.tmp / 'state/sunshift').mkdir(parents=True)
        (self.tmp / 'state/sunshift/removal').symlink_to('.removal-abc')
        calls = []

        def run(failure):
            def told(command, **options):
                calls.append((command[0], options.get('timeout')))
                raise failure
            return told
        for failure in (FileNotFoundError('no notify-send'), subprocess.TimeoutExpired('notify-send', 5)):
            with self.subTest(failure=failure), mock.patch.object(removal, 'HERE', here), mock.patch.object(keys, 'lua', lambda: 'tools'), \
                    mock.patch.object(removal, 'removed', lambda *a: True), \
                    mock.patch.object(removal, 'tidy', lambda *a: dict(keys=dict(error='no'), indicator=dict(shown=1))), \
                    mock.patch.object(subprocess, 'run', run(failure)), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(removal.main(['--after']), 1)
        self.assertEqual(calls, [('notify-send', 5)] * 2)

    def test_without_a_kept_copy_the_helper_stops_before_waiting(self):
        here = self.tmp / 'copy/share'
        here.mkdir(parents=True)
        (self.tmp / 'copy/plugin').write_text(f'{self.tmp}/plugin\n')
        seen = []
        with mock.patch.object(removal, 'HERE', here), mock.patch.object(keys, 'lua', lambda: 'tools'), \
                mock.patch.object(removal, 'removed', lambda *a: seen.append(a) or False):
            removal.main(['--after'])
        self.assertEqual(seen, [])

    def test_the_state_folder_defaults_to_the_users_local_state_and_a_wrong_number_to_the_default(self):
        with mock.patch.dict(os.environ, HOME=str(self.tmp / 'home')):
            os.environ.pop('XDG_STATE_HOME')
            with mock.patch.object(Path, 'home', lambda: self.tmp / 'home'):
                self.assertEqual(removal.state(), self.tmp / 'home/.local/state/sunshift')
        with mock.patch.dict(os.environ, SUNSHIFT_TEST_SECONDS='soon'):
            self.assertEqual(removal.number('SUNSHIFT_TEST_SECONDS', 4.0), 4.0)
        with mock.patch.dict(os.environ, SUNSHIFT_TEST_SECONDS='2.5'):
            self.assertEqual(removal.number('SUNSHIFT_TEST_SECONDS', 4.0), 2.5)

    def test_a_failed_copy_leaves_nothing_behind_and_a_failed_clean_up_does_not_hide_the_error(self):
        plugin = self.tmp / 'plugin'
        plugin.mkdir()  # no files in it: the copy fails at the first one
        target = self.tmp / 'state/sunshift/removal'

        def strict(path, ignore_errors=False, **options):
            if not ignore_errors:
                raise PermissionError('the clean-up itself failed')
            return real(path, ignore_errors=True)
        real = removal.shutil.rmtree
        with mock.patch.object(removal.shutil, 'rmtree', strict), self.assertRaises(FileNotFoundError):
            removal.keep(plugin, target)
        self.assertEqual([p.name for p in target.parent.glob('.removal-*')], [])


class KeysAnswers(TempCase):
    """What the shortcuts' helpers answer, with hyprctl replaced by an answer of each kind."""

    def hyprctl(self, **answer):
        return mock.patch('subprocess.run', lambda *a, **k: subprocess.CompletedProcess(a[0], answer.get('code', 0), answer.get('out', ''), ''))

    def test_a_shortcut_check_answers_false_not_just_nothing(self):
        self.assertIs(keys.taken([]), False)
        self.assertIs(keys.taken([{'modmask': keys.SUPER, 'key': 'XF86MonBrightnessUp', 'description': 'Sunshift up'}]), False)
        self.assertIs(keys.taken([{'modmask': keys.SUPER, 'key': 'SUPER + XF86MonBrightnessDown', 'description': 'mine'}]), True)

    def test_what_hyprctl_says_about_errors_is_empty_for_no_errors_and_for_a_failure(self):
        with self.hyprctl(out=' no errors \n'):
            self.assertEqual(keys.config_errors(), '')
        with self.hyprctl(out=' line 3: bad key \n'):
            self.assertEqual(keys.config_errors(), 'line 3: bad key')
        with self.hyprctl(out='line 3: bad key', code=1):
            self.assertEqual(keys.config_errors(), '')
        with mock.patch('subprocess.run', mock.Mock(side_effect=OSError('no hyprctl'))):
            self.assertEqual(keys.config_errors(), '')

    def test_the_output_of_hyprctl_is_read_and_never_left_to_the_screen(self):
        seen = []

        def run(command, **options):
            seen.append((command, options))
            return subprocess.CompletedProcess(command, 0, '[]', '')
        with mock.patch('subprocess.run', run):
            self.assertEqual(keys.desktop_binds(), [])
            keys.config_errors()
            keys.reload()
        self.assertEqual([c for c, _ in seen], [['hyprctl', 'binds', '-j'], ['hyprctl', 'configerrors'], ['hyprctl', 'reload']])
        self.assertTrue(all(options.get('capture_output') is True for _, options in seen))

    def test_a_file_that_is_not_there_is_not_the_users_and_an_unreadable_one_is_empty(self):
        self.assertIs(keys.foreign(self.tmp / 'nothing'), False)
        broken = self.tmp / 'broken.lua'
        broken.write_bytes(b'\xff\xfe\x00')
        self.assertEqual(keys.current(broken), '')
        self.assertEqual(keys.current(self.tmp / 'nothing'), '')

    def test_a_main_file_that_cannot_be_read_does_not_load_the_shortcuts(self):
        with mock.patch.object(keys, 'lua', lambda: mock.Mock(required=mock.Mock(side_effect=OSError('no')))):
            self.assertIs(keys.loaded(self.tmp / 'hyprland.lua'), False)

    def test_taking_the_shortcuts_out_says_they_are_off_also_when_lines_of_the_user_stay(self):
        folder = self.tmp / 'hypr'
        folder.mkdir()
        (folder / 'hyprland.lua').write_text('require("default.hypr.omarchy")\n')
        mine = 'o.bind("SUPER + F1", "mine", "x")'
        (folder / keys.FILE).write_text(keys.KEYS + mine + '\n')
        self.env(XDG_CONFIG_HOME=str(self.tmp))
        with mock.patch.object(keys, 'reload', lambda: None):
            answer = keys.remove()
        self.assertIs(answer['shortcuts'], False)
        self.assertIn('your own lines stay', answer['note'])

    def test_the_line_that_loads_the_file_is_only_taken_out_when_it_is_there(self):
        folder = self.tmp / 'hypr'
        folder.mkdir()
        main = folder / 'hyprland.lua'
        main.write_text('require("default.hypr.omarchy")\n')
        self.env(XDG_CONFIG_HOME=str(self.tmp))
        tools = mock.Mock(unrequire=mock.Mock())
        with mock.patch.object(keys, 'reload', lambda: None), mock.patch.object(keys, 'lua', lambda: tools), \
                mock.patch.object(keys, 'loaded', lambda path, line: False):
            self.assertIs(keys.remove()['shortcuts'], False)
        tools.unrequire.assert_not_called()
        with mock.patch.object(keys, 'reload', lambda: None), mock.patch.object(keys, 'lua', lambda: tools), \
                mock.patch.object(keys, 'loaded', lambda path, line: True):
            keys.remove()
        tools.unrequire.assert_called_once_with(main, keys.LOADS)


class IndicatorGaps(TempCase):
    def setUp(self):
        super().setUp()
        self.env(XDG_STATE_HOME=str(self.tmp / 'state'), XDG_CONFIG_HOME=str(self.tmp / 'config'))
        self.patch(indicator, 'PAUSE', 0)

    def test_omarchy_is_looked_for_in_the_sessions_choice_then_the_system_then_the_users_share(self):
        with mock.patch.dict(os.environ, OMARCHY_PATH='/somewhere/omarchy'), mock.patch.object(Path, 'home', lambda: Path('/home/someone')):
            self.assertEqual(indicator.omarchy_dirs(), ['/somewhere/omarchy', '/usr/share/omarchy', '/home/someone/.local/share/omarchy'])
        with mock.patch.dict(os.environ), mock.patch.object(Path, 'home', lambda: Path('/home/someone')):
            os.environ.pop('OMARCHY_PATH', None)
            self.assertEqual(indicator.omarchy_dirs(), ['/usr/share/omarchy', '/usr/share/omarchy', '/home/someone/.local/share/omarchy'])

    def test_what_is_remembered_is_written_as_readable_json_with_two_spaces_and_a_last_line_break(self):
        indicator.write_memory(dict(entry='NightLight', index=2))
        self.assertEqual(indicator.memory_file().read_text(), '{\n  "entry": "NightLight",\n  "index": 2\n}\n')
        self.assertEqual(indicator.remembered(), dict(entry='NightLight', index=2))

    def test_the_bar_is_asked_again_until_the_patience_is_used_up_and_not_a_moment_longer(self):
        for patience, expected in ((None, 60.0), ('soon', 60.0), ('5', 5.0)):
            with self.subTest(patience=patience):
                asks = []

                def run(command, **options):
                    asks.append(command)
                    return subprocess.CompletedProcess(command, 1, b'', b'')
                env = {} if patience is None else dict(SUNSHIFT_BAR_PATIENCE=patience)
                with mock.patch.dict(os.environ, env), mock.patch('subprocess.run', run), mock.patch.object(indicator.time, 'sleep', lambda s: None):
                    if patience is None:
                        os.environ.pop('SUNSHIFT_BAR_PATIENCE', None)
                    times = iter([0.0, expected - 0.5, expected])  # the deadline is set, then checked after each ask, the last at the edge
                    with mock.patch.object(indicator.time, 'monotonic', lambda: next(times)):
                        self.assertIs(indicator.set_items(lambda late: ['A']), False)
                self.assertEqual(len(asks), 2, 'asked once more while time was left, and not after the edge')

    def test_a_list_that_was_undone_right_after_is_made_again_and_the_bar_is_told_it_is_late(self):
        built = []

        def build(late):
            built.append(late)
            return dict(done=True) if len(built) == 3 else ['A']
        with mock.patch('subprocess.run', lambda c, **o: subprocess.CompletedProcess(c, 0, b'', b'')):
            self.assertEqual(indicator.set_items(build), dict(done=True))
        self.assertEqual(built, [False, True, True])

    def test_a_list_that_was_undone_right_after_is_given_up_at_the_moment_the_patience_is_used_up(self):
        built = []

        def build(late):
            built.append(late)
            return ['A']
        times = iter([0.0, 60.0])  # no third reading: the patience of a minute is used up at 60 seconds
        with mock.patch('subprocess.run', lambda c, **o: subprocess.CompletedProcess(c, 0, b'', b'')), \
                mock.patch.object(indicator.time, 'monotonic', lambda: next(times)):
            self.assertIs(indicator.set_items(build), False)
        self.assertEqual(built, [False, True])

    def test_a_bar_without_an_omarchy_command_ends_the_asking_with_false(self):
        with mock.patch('subprocess.run', mock.Mock(side_effect=OSError('no omarchy'))):
            self.assertIs(indicator.set_items(lambda late: ['A']), False)

    def test_a_bar_that_ran_out_of_time_for_its_ask_is_asked_again_with_late_set(self):
        seen = []
        answers = iter([subprocess.TimeoutExpired('omarchy', 10), subprocess.CompletedProcess([], 0, b'', b'')])

        def run(command, **options):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer

        def build(late):
            seen.append(late)
            return dict(done=True) if len(seen) == 3 else ['A']
        with mock.patch('subprocess.run', run):
            self.assertIs(indicator.set_items(build), True)
        self.assertEqual(seen, [False, True, True])

    def test_hiding_when_the_bar_loses_its_indicators_meanwhile_leaves_nothing_remembered_and_does_not_fail(self):
        lists = iter([['PasswordlessSudo', 'NightLight'], None])
        with mock.patch.object(indicator, 'current', lambda: next(lists)), mock.patch.object(indicator, 'set_items', lambda build: build(False)):
            self.assertEqual(indicator.hide(), dict(indicator='absent', note=indicator.ABSENT))
        self.assertFalse(indicator.memory_file().exists())

    def test_hiding_what_is_the_only_indicator_is_refused_and_nothing_is_remembered(self):
        with mock.patch.object(indicator, 'current', lambda: ['NightLight']), \
                mock.patch.object(indicator, 'set_items', lambda build: build(False)):
            with self.assertRaisesRegex(ValueError, 'only indicator'):
                indicator.hide()
        self.assertFalse(indicator.memory_file().exists())

    def test_showing_what_is_there_already_forgets_a_memory_that_is_not_there_without_failing(self):
        with mock.patch.object(indicator, 'current', lambda: ['PasswordlessSudo', 'NightLight']):
            self.assertEqual(indicator.show(), dict(indicator='shown', note=indicator.ALREADY_SHOWN))

    def test_showing_when_the_bar_loses_its_indicators_meanwhile_says_so(self):
        lists = iter([['PasswordlessSudo'], None])
        with mock.patch.object(indicator, 'current', lambda: next(lists)), mock.patch.object(indicator, 'set_items', lambda build: build(False)):
            self.assertEqual(indicator.show(), dict(indicator='absent', note=indicator.ABSENT))


class PanelDataGaps(TempCase):
    def setUp(self):
        super().setUp()
        self.env(TZ='UTC', XDG_STATE_HOME=str(self.tmp / 'xdg'))
        time.tzset()
        self.addCleanup(time.tzset)

    def data(self, now):
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            return sunshift.panel_data()

    def test_a_clock_one_minute_ahead_is_said_to_be_ahead_and_not_behind(self):
        place = dict(mode='solar', location=dict(timezone='Europe/Berlin'))
        for minutes, words in ((1, 'ahead of'), (-1, 'behind')):
            with self.subTest(minutes=minutes), mock.patch.object(panel_data, 'ZoneInfo', lambda name: dt.timezone(dt.timedelta(minutes=minutes))):
                self.assertEqual(panel_data.zone_hint(place, START), f"Times here are on Europe/Berlin time, 1 min {words} this computer's clock.")

    def test_a_quick_profile_is_said_with_its_end_and_what_is_left_of_it(self):
        sunshift.profile_action('reading', now=START)
        data = self.data(START + 0.5)
        end = sunshift.read_json(sunshift.STATE / 'profile.json', {})['until']
        self.assertEqual(data['profile']['until'], end)
        self.assertEqual(data['profile']['remaining'], math.ceil(end - START - 0.5))
        self.assertEqual(data['profile']['until_text'], f'until {dt.datetime.fromtimestamp(end, dt.timezone.utc):%H:%M}')

    def test_a_held_colour_is_said_with_its_end_or_until_you_let_go(self):
        sunshift.hold_action(3300, minutes=60, now=START)
        data = self.data(START + 0.5)
        self.assertEqual((data['profile']['remaining'], data['profile']['until']), (3600, START + 3600))
        self.assertRegex(data['profile']['until_text'], r'^until (tomorrow )?\d\d:\d\d$')
        sunshift.hold_action(3300, minutes=0, now=START)
        data = self.data(START + 0.5)
        self.assertEqual((data['profile']['remaining'], data['profile']['until'], data['profile']['until_text']), (-1, -1, 'until you let go'))

    def test_the_sun_of_the_place_is_said_in_hours_and_minutes_and_the_next_sunsets_follow_the_clock(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(sunshift.DEFAULT, mode='solar', location=VIENNA))
        data = self.data(START)
        for key in ('sunrise', 'sunset', 'dawn', 'dusk'):
            self.assertRegex(data['sun'][key], r'^\d\d:\d\d$', key)
        self.assertRegex(data['next_sunset'], r'^\d\d:\d\d$')

    def test_without_a_sunset_to_come_the_panel_says_none_and_not_today(self):
        with mock.patch.object(panel_data, 'next_evening', mock.Mock(side_effect=ValueError('no sunset'))):
            data = self.data(START)
        self.assertEqual((data['next_sunset'], data['tomorrow_sunset'], data['next_sunset_today']), (None, None, False))

    def test_the_shortcuts_and_the_icon_are_said_as_off_and_absent_when_their_files_cannot_be_read(self):
        with mock.patch.object(keys, 'installed', mock.Mock(side_effect=OSError('no'))):
            self.assertIs(panel_data.shortcuts_installed(), False)
        with mock.patch.object(indicator, 'status', mock.Mock(side_effect=OSError('no'))):
            self.assertEqual(panel_data.indicator_status(), 'absent')

    def test_the_apps_that_pause_sunshift_are_added_removed_and_listed_with_their_words(self):
        with mock.patch.object(sunshift, 'front_info', lambda: ('', '')):
            with self.assertRaisesRegex(ValueError, '^No app is in front.$'):
                panel_data.add_front_app()
        for name in ('', '  ', None):
            with self.assertRaisesRegex(ValueError, '^Name the app to remove.$'):
                panel_data.remove_app(name)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), mock.patch.object(sunshift, 'load_config', lambda: dict(pause_apps=[])):
            panel_data.list_apps()
        self.assertEqual(err.getvalue(), 'sunshift: no app pauses Sunshift yet. Add the app in front with: sunshift app add\n')


class ScreensGaps(TempCase):
    def setUp(self):
        super().setUp()
        import ctm
        self.ctm = ctm
        self.patch(ctm, 'available', lambda: True)

    def test_a_helper_taken_over_is_waited_for_until_it_ends_or_the_time_is_up_and_not_a_moment_longer(self):
        child = subprocess.Popen(['sleep', '60'])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        adopted = screens.Adopted(child.pid)
        times = iter([0.0, 4.9, 5.0])
        slept = []
        with mock.patch.object(sunshift.time, 'monotonic', lambda: next(times)), mock.patch.object(sunshift.time, 'sleep', slept.append):
            with self.assertRaises(subprocess.TimeoutExpired) as raised:
                adopted.wait(5)
        self.assertEqual((raised.exception.cmd, raised.exception.timeout, slept), (['sunshift-ctm'], 5, [.02]))
        child.kill()
        child.wait()
        self.assertEqual(screens.Adopted(child.pid).wait(), 1)
        self.assertIsNone(screens.Adopted(os.getpid()).poll())

    def test_the_helper_is_started_for_the_settings_file_and_its_own_parent(self):
        seen = []
        with mock.patch('subprocess.Popen', lambda command, **options: seen.append(command)):
            each = sunshift.EachScreen(ask=lambda request: None)
            each.wish = ('DP-1', 'HDMI-A-1')
            each._spawn()
        self.assertEqual(seen[0][1:], ['-P', screens.CTM_HELPER, '--config', str(sunshift.CONFIG / 'config.json'), '--parent', str(os.getpid()),
                                       '--neutral=DP-1', '--neutral=HDMI-A-1'])

    def test_a_helper_that_cannot_be_started_is_a_failure_and_nothing_changed_hands(self):
        def refuse():
            raise OSError('no helper')
        each = sunshift.EachScreen(refuse)
        self.assertIs(each.step(['DP-1'], 5), False)
        self.assertEqual(each.guard.failures, [5])
        self.assertFalse(each.active)

    def test_a_started_helper_has_missed_nothing_yet(self):
        each = sunshift.EachScreen(lambda: types.SimpleNamespace(pid=None, poll=lambda: None, returncode=None))
        each.missed = 2
        self.assertTrue(each.step(['DP-1'], 0))
        self.assertEqual(each.missed, 0)

    def test_a_helper_that_does_not_answer_is_ended_as_a_failure_after_three_rounds_in_a_row(self):
        each = sunshift.EachScreen(lambda: types.SimpleNamespace(pid=None, poll=lambda: None, returncode=None))
        self.assertIs(each.unanswered(0), False)  # no helper at all: nothing to blame
        each.step(['DP-1'], 0)
        with mock.patch.object(screens, 'stop_process'):
            self.assertIs(each.unanswered(1), False)
            self.assertIs(each.unanswered(2), False)
            self.assertIs(each.unanswered(3), True)
        self.assertFalse(each.active)
        self.assertEqual(each.guard.failures, [3])

    def test_a_reload_with_no_helper_has_nothing_to_hand_over(self):
        self.assertIs(sunshift.EachScreen(lambda: None).hand_over(), False)

    def test_the_screens_that_are_connected_are_named_with_a_description_or_none(self):
        found = [dict(name='DP-1', description='Dell'), dict(name='HDMI-A-1'), dict(name='bad name'), 'x', dict(name=3)]
        with mock.patch('subprocess.run', lambda *a, **k: subprocess.CompletedProcess(a[0], 0, json.dumps(found), '')):
            self.assertEqual(sunshift.monitors(), [dict(name='DP-1', description='Dell'), dict(name='HDMI-A-1', description='')])
        for answer in (subprocess.CompletedProcess([], 1, '[]', ''), subprocess.CompletedProcess([], 0, '{}', ''), subprocess.CompletedProcess([], 0, 'no', '')):
            with mock.patch('subprocess.run', lambda *a, answer=answer, **k: answer):
                self.assertEqual(sunshift.monitors(), [])
        with mock.patch('subprocess.run', mock.Mock(side_effect=OSError('no'))):
            self.assertEqual(sunshift.monitors(), [])

    def test_a_stopped_service_has_every_screen_neutral_and_a_failure_without_text_is_no_error(self):
        monitors = [dict(name='DP-1', description='a'), dict(name='HDMI-A-1', description='b')]
        c = dict(sunshift.DEFAULT, neutral_screens=['DP-1'])
        with mock.patch.object(screens, 'monitors', lambda: monitors):
            shown = sunshift.screens_info(c, dict(stopped=True, screens_error=''))
        self.assertEqual((shown['hint'], shown['error'], shown['available']), ('', None, True))
        self.assertEqual({m['name']: (m['state'], m['kelvin']) for m in shown['list']}, {'DP-1': ('neutral', None), 'HDMI-A-1': ('follows', 6500)})

    def test_the_words_for_a_wrong_choice_of_screen_say_what_to_use(self):
        with self.assertRaisesRegex(ValueError, r'^Use follow or neutral\.$'):
            sunshift.set_screen('DP-1', 'both')
        with self.assertRaisesRegex(ValueError, r'^Name the screen as Hyprland does, e\.g\. DP-1 \(see: sunshift screens\)\.$'):
            sunshift.set_screen('bad name', 'follow')


class RemovalWaiting(TempCase):
    def test_a_folder_that_is_still_there_when_the_time_is_up_is_not_removed_at_that_very_moment(self):
        present = self.tmp / 'present'
        present.mkdir()
        times = iter([0.0, 0.0])  # the deadline, one look: a second look would be a wait that was not asked for
        with mock.patch.object(removal.time, 'monotonic', lambda: next(times)), mock.patch.object(removal.time, 'sleep', mock.Mock(side_effect=AssertionError)):
            self.assertIs(removal.removed(present, 0, None, 0), False)

    def test_the_program_run_as_a_script_takes_its_words_from_the_command_line(self):
        env = dict(os.environ, XDG_STATE_HOME=str(self.tmp / 'state'), XDG_RUNTIME_DIR=str(self.tmp / 'run'))
        done = subprocess.run([sys.executable, '-P', str(ROOT / 'share/removal.py'), '--keep'], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (0, ''), done.stderr)
        self.assertTrue((self.tmp / 'state/sunshift/removal').is_symlink())
        done = subprocess.run([sys.executable, '-P', str(ROOT / 'share/removal.py'), '--nothing'], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2)


def load_menu():
    spec = importlib.util.spec_from_file_location('menu_under_test', ROOT / 'migration/menu.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MenuGaps(TempCase):
    def setUp(self):
        super().setUp()
        self.menu = load_menu()

    def err_of(self, call, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            return call(*args), err.getvalue()

    def test_a_new_file_follows_the_umask_and_an_old_one_keeps_its_mode(self):
        before = os.umask(0o022)
        self.addCleanup(os.umask, before)
        fresh = self.tmp / 'new.lua'
        self.menu.write(fresh, 'x\n')
        self.assertEqual(stat.S_IMODE(fresh.stat().st_mode), 0o644)
        self.assertEqual(os.umask(0o022), 0o022, 'the umask is as it was')
        old = self.tmp / 'old.lua'
        old.write_text('a')
        old.chmod(0o640)
        self.menu.write(old, 'b')
        self.assertEqual((stat.S_IMODE(old.stat().st_mode), old.read_text()), (0o640, 'b'))

    def test_a_new_menu_file_never_calls_umask_and_still_follows_it(self):
        before = os.umask(0o027)
        self.addCleanup(os.umask, before)
        fresh = self.tmp / 'fresh.lua'
        with mock.patch.object(os, 'umask', side_effect=AssertionError('umask called')) as umask:
            self.menu.write(fresh, 'x\n')
            umask.assert_not_called()
        self.assertEqual(stat.S_IMODE(fresh.stat().st_mode), 0o640)

    def test_a_block_that_is_not_whole_is_not_guessed_at_and_the_exit_code_says_so(self):
        broken = self.tmp / 'broken.lua'
        broken.write_text('a\n// sunshift:begin\nb\n')
        for call in (self.menu.remove, self.menu.removed, self.menu.removable):
            with self.subTest(call=call.__name__):
                code, err = self.err_of(call, str(broken))
                self.assertEqual(code, 1)
                self.assertEqual(broken.read_text(), 'a\n// sunshift:begin\nb\n')
                self.assertEqual('have no end mark, or are there more than once' in err, call is not self.menu.removable)

    def test_a_whole_block_is_taken_out_and_the_preview_prints_what_would_be_left_even_with_a_stray_byte(self):
        whole = self.tmp / 'whole.lua'
        whole.write_bytes('keep\n// sunshift:begin\ngo\n// sunshift:end\nrest \xe9\n'.encode('latin-1'))
        out = io.BytesIO()
        with mock.patch.object(sys, 'stdout', mock.Mock(buffer=out)):
            self.assertEqual(self.menu.removed(str(whole)), 0)
        self.assertEqual(out.getvalue(), b'keep\nrest \xe9\n')
        self.assertEqual(self.menu.removable(str(whole)), 0)
        self.assertEqual(self.menu.remove(str(whole)), 0)
        self.assertEqual(whole.read_bytes(), b'keep\nrest \xe9\n')

    def test_the_closing_bracket_of_a_long_comment_ends_it_and_what_follows_is_read_again(self):
        self.assertEqual(self.menu.scan('a]] [[ b', ']]'), ']]')
        self.assertIsNone(self.menu.scan('a]] b', ']]'))
        self.assertEqual(self.menu.scan('x ]] y ]] [=[ z', ']]'), ']=]')
        self.assertEqual(self.menu.scan('"]=] [[ x', ']=]'), ']]', 'what follows the closing bracket is read, not what stands before it')

    def test_a_file_that_cannot_be_read_is_said_to_be_neither_with_two(self):
        code, err = self.err_of(self.menu.required, str(self.tmp / 'nothing.lua'))
        self.assertEqual(code, 2)
        self.assertRegex(err, r'^Error: .*nothing\.lua could not be read: No such file or directory\n$')

    def test_a_long_comment_that_goes_on_below_the_line_keeps_its_start(self):
        lua = self.tmp / 'h.lua'
        lua.write_text('a\nrequire("hypr.sunshift") --[[ note\nstill note ]]\nb\n')
        self.assertEqual(self.menu.unrequire(str(lua)), 0)
        self.assertEqual(lua.read_text(), 'a\n--[[ note\nstill note ]]\nb\n')
        lua.write_text('a\nrequire("hypr.sunshift") --[[ short ]]\nb\n')
        self.menu.unrequire(str(lua))
        self.assertEqual(lua.read_text(), 'a\nb\n')

    def test_a_line_of_the_users_or_a_file_that_cannot_be_read_keeps_the_shortcut_file_of_1_9(self):
        mine = self.tmp / 'mine.lua'
        mine.write_text('-- ' + 'my own note' + '\n')
        self.assertEqual(self.menu.own_lines(str(mine)), 0)
        mine.write_bytes(b'\xff\xfe')
        self.assertEqual(self.menu.own_lines(str(mine)), 0)
        self.assertEqual(self.menu.own_lines(str(self.tmp / 'nothing.lua')), 0)
        theirs = self.tmp / 'theirs.lua'
        theirs.write_text('\n'.join(sorted(self.menu.COMMENTS_OF_1_9) + sorted(self.menu.PATH_BLOCK) + sorted(self.menu.filled_of_1_9())) + '\n')
        self.assertEqual(self.menu.own_lines(str(theirs)), 1)
        for line in sorted(self.menu.COMMENTS_OF_1_9 | self.menu.PATH_BLOCK):
            with self.subTest(line=line):
                theirs.write_text(line + '\n')
                self.assertEqual(self.menu.own_lines(str(theirs)), 1)
                theirs.write_text(line + ' changed\n')
                self.assertEqual(self.menu.own_lines(str(theirs)), 0)

    def test_the_lines_that_1_9_wrote_are_known_word_for_word(self):
        # Written out here, not read from the program: these are the lines of the install.sh of 1.3 to 1.9.4 that sit in users' files.
        self.assertEqual(self.menu.PATH_BLOCK, {
            'do', 'end', 'local found, paths = pcall(require, "default.hypr.paths")',
            'local omarchy = found and paths.omarchy_path or os.getenv("OMARCHY_PATH") or "/usr/share/omarchy"',
            'local seen, kept = {}, {}', 'for _, entry in ipairs(first) do', 'seen[entry] = true',
            'table.insert(kept, entry)',
            'for entry in (os.getenv("PATH") or "/usr/local/bin:/usr/bin"):gmatch("[^:]+") do',
            'if not seen[entry] then table.insert(kept, entry) end', 'hl.env("PATH", table.concat(kept, ":"))'})
        self.assertEqual(self.menu.COMMENTS_OF_1_9, {
            "-- Written by Sunshift's install.sh, removed by uninstall.sh.",
            '-- Super + Alt + N was already used when Sunshift was installed.',
            "-- Super + brightness keys dim the picture below the screen's own minimum (Sunshift's brightness slider).",
            '-- Super + brightness keys were already used when Sunshift was installed.',
            "-- Omarchy's own night-light script would set the temperature behind Sunshift's back, so",
            '-- omarchy-toggle-nightlight reaches Sunshift instead. This folder holds only that command;',
            "-- Omarchy's commands stay in front of everything else, as Omarchy arranges them."})

    def test_the_command_line_takes_a_command_with_dashes_and_its_words(self):
        script = str(ROOT / 'migration/menu.py')
        lua = self.tmp / 'h.lua'
        lua.write_text('-- mine\n')
        done = subprocess.run([sys.executable, '-I', script, 'own-lines', str(lua)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0)
        done = subprocess.run([sys.executable, '-I', script, 'required', str(lua)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)


def berlin(*when):
    return dt.datetime(*when).timestamp()


class HoldsFollowTheSchedule(TempCase):
    """What a pause or hold until an evening does when the schedule changes, at the edges: an end that is now, an evening that is
    now, a day that is saved already, a file that holds what it should."""

    def setUp(self):
        super().setUp()
        self.env(TZ='Europe/Berlin')
        time.tzset()
        self.addCleanup(time.tzset)
        self.old = sunshift.validate(dict(morning='07:00', evening='20:00'))
        self.new = sunshift.validate(dict(morning='07:00', evening='21:00'))

    def saved_hold(self, **more):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.old)
        sunshift.hold_action(3300, until='evening', now=berlin(2026, 3, 3, 10))
        state = saved()
        sunshift.atomic_json(sunshift.STATE / 'profile.json', state | more)
        return state | more

    def test_an_end_that_is_not_a_time_or_an_evening_that_cannot_be_found_gives_none(self):
        for stamp in (0, -5, 'soon', None):
            with self.subTest(stamp=stamp):
                self.assertIsNone(holds.planned_evening(self.old, None, stamp))
        for stamp in (1, berlin(2026, 3, 3, 12)):
            self.assertIsNotNone(holds.planned_evening(self.old, None, stamp))

    def test_an_evening_at_midnight_is_the_one_that_begins_the_day_of_the_end(self):
        midnight = sunshift.validate(dict(morning='07:00', evening='00:00'))
        self.assertEqual(holds.planned_evening(midnight, None, berlin(2026, 3, 3, 12)), berlin(2026, 3, 3, 0))

    def test_a_day_that_is_saved_is_kept_and_not_found_again(self):
        state = dict(until=berlin(2026, 3, 3, 20), day='2000-01-01')
        self.assertIs(holds._with_day(state, state['until'], None, self.old), state)
        self.assertEqual(holds._with_day(dict(until=state['until']), state['until'], None, self.old)['day'], '2026-03-03')

    def test_a_hold_whose_end_is_now_is_over_and_one_whose_new_evening_is_now_is_over_too(self):
        state = self.saved_hold()
        sunshift.hold_follows_schedule(state, state['until'], self.new)
        self.assertEqual(saved(), {})
        earlier = sunshift.validate(dict(morning='07:00', evening='19:00'))
        state = self.saved_hold()
        sunshift.hold_follows_schedule(state, berlin(2026, 3, 3, 19), earlier, self.old)
        self.assertEqual(saved(), {}, 'the new evening of 19:00 has begun')
        state = self.saved_hold()
        sunshift.hold_follows_schedule(state, berlin(2026, 3, 3, 18, 59, 59), earlier, self.old)
        self.assertEqual(saved()['until'], berlin(2026, 3, 3, 19))

    def test_a_hold_moves_with_the_evening_into_its_own_file_and_nothing_is_written_when_nothing_changed(self):
        state = self.saved_hold()
        sunshift.hold_follows_schedule(state, berlin(2026, 3, 3, 12), self.new, self.old)
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'profile.json', {}), state | dict(until=berlin(2026, 3, 3, 21)))
        state = saved()
        with mock.patch.object(sunshift, 'atomic_json') as write:
            sunshift.hold_follows_schedule(state, berlin(2026, 3, 3, 12), self.new, self.new)
        write.assert_not_called()
        # the same end but a day that the file lacks: written, with the day
        without = {k: v for k, v in state.items() if k != 'day'}
        sunshift.atomic_json(sunshift.STATE / 'profile.json', without)
        sunshift.hold_follows_schedule(without, berlin(2026, 3, 3, 12), self.new, self.new)
        self.assertEqual(saved()['day'], '2026-03-03')

    def test_letting_go_of_a_hold_that_is_not_there_answers_an_empty_dict(self):
        self.assertEqual(sunshift.hold_action(None), {})
        self.assertIs(type(sunshift.hold_action(None)), dict)

    def test_a_pause_keeps_its_day_and_gets_one_it_lacks_when_the_end_is_the_same(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.old)
        until = berlin(2026, 3, 3, 20)
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=until, mode='evening', started=berlin(2026, 3, 3, 8)))
        now = berlin(2026, 3, 3, 9)
        sunshift.pause_follows_schedule(now, self.old)
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'pause.json', {})['day'], '2026-03-03', 'the day it lacked is written')
        with mock.patch.object(sunshift, 'atomic_json') as write:
            sunshift.pause_follows_schedule(now, self.old)
        write.assert_not_called()
        sunshift.pause_follows_schedule(now, self.new, self.old)
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'pause.json', {})['until'], berlin(2026, 3, 3, 21))
        # a pause is over when its end is now
        sunshift.pause_follows_schedule(berlin(2026, 3, 3, 21), self.old)
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'pause.json', {})['until'], berlin(2026, 3, 3, 21))

    def test_a_pause_is_not_changed_when_no_evening_is_planned_for_it(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.old)
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=berlin(2026, 3, 3, 20), mode='evening', started=berlin(2026, 3, 3, 8)))
        with mock.patch.object(holds, 'planned_evening', lambda *a: None), mock.patch.object(sunshift, 'atomic_json') as write:
            sunshift.pause_follows_schedule(berlin(2026, 3, 3, 9), self.old)
        write.assert_not_called()

    def test_a_pause_whose_end_is_now_is_over_and_its_day_is_the_one_saved(self):
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=berlin(2026, 3, 3, 20), mode='evening', started=berlin(2026, 3, 3, 8), day='2026-03-03'))
        with mock.patch.object(sunshift.time, 'time', lambda: berlin(2026, 3, 3, 20)):
            self.assertEqual(sunshift.read_pause(self.new)['until'], berlin(2026, 3, 3, 20), 'over is over: a later evening does not bring it back')
        with mock.patch.object(sunshift.time, 'time', lambda: berlin(2026, 3, 3, 19)):
            self.assertEqual(sunshift.read_pause(self.new)['until'], berlin(2026, 3, 3, 21))
            sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=berlin(2026, 3, 3, 20), mode='evening', started=berlin(2026, 3, 3, 8), day='2026-03-04'))
            self.assertEqual(sunshift.read_pause(self.new)['until'], berlin(2026, 3, 4, 21), 'the evening of the day saved, wherever it falls')


class WheelAndPreview(TempCase):
    def setUp(self):
        super().setUp()
        self.env(TZ='Europe/Berlin')
        time.tzset()
        self.addCleanup(time.tzset)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', sunshift.validate(dict(morning='07:00', evening='20:00')))
        self.noon = berlin(2026, 3, 3, 12)

    def test_a_preview_asked_before_the_last_end_comes_too_late_up_to_one_second_after_now(self):
        with mock.patch.object(sunshift, 'sunshift_runs', lambda *a: True), mock.patch.object(sunshift.time, 'time', lambda: self.noon):
            for ended, late in ((self.noon - 10, True), (self.noon + 1, True), (self.noon + 1.5, False)):
                with self.subTest(ended=ended):
                    sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
                    sunshift.atomic_json(sunshift.RUNTIME / holds.PREVIEW_ENDED, dict(at=ended))
                    answer = holds.preview_action(3400, self.noon, asked=self.noon - 20)
                    self.assertEqual(answer.get('late', False), late)

    def test_the_wheel_by_day_at_the_day_colour_goes_back_to_the_schedule_without_a_preview(self):
        c = sunshift.load_config()
        answer = holds.wheel_hold(-1, c, self.noon)
        self.assertEqual((answer['step'], answer['preview'], answer['kelvin']), ('day', False, c['day']))

    def test_the_wheel_in_the_evening_previews_the_evening_colour_while_the_schedule_is_still_at_the_day(self):
        with mock.patch.object(sunshift, 'sunshift_runs', lambda *a: True):
            fading = berlin(2026, 3, 3, 20, 5)
            answer = holds.night_step(-1, now=fading, asked=fading)
        c = sunshift.load_config()
        self.assertEqual((answer['step'], answer['night']), ('evening', c['night']))
        self.assertNotEqual(round(sunshift.schedule_temperature(c, fading)), c['night'], 'the schedule is still on its way down')
        self.assertEqual(sunshift.read_json(sunshift.RUNTIME / holds.PREVIEW, {}).get('temperature'), c['night'])

    def test_turning_the_screen_up_ends_only_the_brightness_of_the_profile_that_was_seen(self):
        sunshift.profile_action('candlelight', now=self.noon)
        profile = sunshift.active_profile(self.noon + 1)
        seen = dict(key=profile['key'], until=profile['until'] + 3600, started=profile['started'])
        self.assertEqual(sunshift.end_profile_brightness(self.noon + 1, seen), 60, 'its end may have moved with the morning meanwhile')
        sunshift.profile_action('candlelight', now=self.noon)
        self.assertIsNone(sunshift.end_profile_brightness(self.noon + 1, dict(seen, started=profile['started'] + 5)))
        self.assertIsNone(sunshift.end_profile_brightness(self.noon + 1, dict(seen, key='movie')))
        # a profile saved without its start is known by its end as well
        sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='candlelight', until=profile['until']))
        loose = dict(key='candlelight', until=profile['until'], started=None)
        self.assertEqual(sunshift.end_profile_brightness(self.noon + 1, dict(loose, until=profile['until'] + 1)), None)
        self.assertEqual(sunshift.end_profile_brightness(self.noon + 1, loose), 60)


class FakeAnswer:
    """What a response of urllib gives: read1 (or read) by what has arrived."""

    def __init__(self, body, chunk=None, read1=True):
        self.body, self.asked, self.chunk = body, [], chunk
        if not read1:
            self.read1 = None

    def read1(self, size):
        return self.read(size)

    def read(self, size):
        self.asked.append(size)
        step = size if self.chunk is None else min(size, self.chunk)
        taken, self.body = self.body[:step], self.body[step:]
        return taken

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class SolarRequests(TempCase):
    def fetched(self, payload, **extra):
        """(the url asked, what it was called, the answers' places) for a stand-in of the network that answers payload."""
        asked = []

        def fetch(url, what, deadline=None, allowed=None):
            asked.append((url, what))
            return payload
        return asked, fetch

    def test_open_meteo_is_asked_for_the_typed_name_six_places_in_english(self):
        asked, fetch = self.fetched(dict(results=[
            dict(name='Wien', admin1='Wien', country='Austria', latitude=48.2082, longitude=16.3738, timezone='Europe/Vienna', country_code='at'),
            dict(name='Vienna', admin1='Georgia', country='United States', latitude=32.0912345, longitude=-83.7954321, timezone='America/New_York'),
            'not a place', dict(name='Only a name')]))
        with mock.patch.object(solar, '_fetch_json', fetch):
            places = solar._open_meteo('Wien & Co', 123.0)
        self.assertEqual(asked, [('https://geocoding-api.open-meteo.com/v1/search?name=Wien+%26+Co&count=6&language=en&format=json', 'Open-Meteo')])
        self.assertEqual(places, [dict(name='Wien, Austria', latitude=48.21, longitude=16.37, timezone='Europe/Vienna', country='AT'),
                                  dict(name='Vienna, Georgia, United States', latitude=32.09, longitude=-83.8, timezone='America/New_York', country=''),
                                  dict(name='Only a name', latitude=None, longitude=None, timezone=None, country='')])
        for payload in ([], dict(results='nothing'), dict(results=None)):
            with mock.patch.object(solar, '_fetch_json', self.fetched(payload)[1]):
                self.assertEqual(solar._open_meteo('x'), [])

    def test_nominatim_is_asked_for_the_typed_text_in_the_country_and_its_answers_are_shortened_to_four_parts(self):
        asked, fetch = self.fetched([
            dict(lat='48.2082', lon='16.3738', display_name='Wien, Innere Stadt, Wien, Austria', address=dict(country_code='at')),
            dict(lat='47.1', lon='15.2', display_name=' Graz ,, Styria, Austria, Europe, Earth', address=dict(country_code='at')),
            dict(lat='x', lon='1'), dict(lon='1'), 'text', dict(lat='1.5', lon='2.5')])
        stream = mock.Mock()
        with mock.patch.object(solar, '_fetch_json', fetch), mock.patch.object(solar, '_polite_wait', mock.Mock(return_value=stream)) as wait, \
                mock.patch.object(solar, '_polite_done') as done, mock.patch.object(solar, '_offline_zone', lambda cc, lat, lon: f'{cc}/{lat}'):
            places = solar._nominatim('Wien 1010', 'AT', '/root/', 55.0, lambda: True)
        wait.assert_called_once_with('/root/', 55.0)
        done.assert_called_once_with(stream)
        self.assertEqual(asked, [(solar.NOMINATIM_URL + '?q=Wien+1010&format=jsonv2&limit=6&addressdetails=1&accept-language=en&countrycodes=at', 'OpenStreetMap')])
        self.assertEqual(places, [dict(name='Wien, Innere Stadt, Wien, Austria', latitude=48.21, longitude=16.37, country='AT', timezone='AT/48.2082'),
                                  dict(name='Graz, Styria, Austria, Earth', latitude=47.1, longitude=15.2, country='AT', timezone='AT/47.1'),
                                  dict(name='', latitude=1.5, longitude=2.5, country='', timezone='/1.5')])

    def test_nominatim_without_a_country_asks_in_all_of_them_and_is_not_asked_when_switched_off_meanwhile(self):
        asked, fetch = self.fetched([])
        with mock.patch.object(solar, '_fetch_json', fetch), mock.patch.object(solar, '_polite_wait', mock.Mock(return_value=mock.Mock())), \
                mock.patch.object(solar, '_polite_done'):
            solar._nominatim('Graz', None)
            self.assertNotIn('countrycodes', asked[0][0])
            with self.assertRaisesRegex(OSError, '^OpenStreetMap was switched off meanwhile$'):
                solar._nominatim('Graz', None, allowed=lambda: False)
        self.assertEqual(len(asked), 1)

    def test_an_answer_is_asked_with_the_user_agent_of_sunshift_and_read_to_at_most_512000_bytes(self):
        seen = []

        class Opener:
            def open(self, request, timeout):
                seen.append((request.full_url, request.get_header('User-agent'), timeout))
                return FakeAnswer(b'{"a": 1}')
        with mock.patch.object(solar, 'OPENER', Opener()), mock.patch.object(solar, '_read_within', wraps=solar._read_within) as read:
            self.assertEqual(solar._fetch_json('https://example.test/x', 'Example', time.monotonic() + 100), dict(a=1))
        self.assertEqual(seen[0][:2], ('https://example.test/x', solar.USER_AGENT))
        self.assertEqual(seen[0][2], 10.0)
        self.assertEqual(read.call_args.args[1], 512_000)
        self.assertRegex(solar.USER_AGENT, r'^Sunshift/\d+\.\d+\.\d+ \(Omarchy night light\)$')

    def test_a_lookup_with_half_a_second_left_is_not_started_and_a_text_that_is_no_object_is_refused(self):
        now = 1000.0
        with mock.patch.object(solar.time, 'monotonic', lambda: now):
            with self.assertRaisesRegex(OSError, '^Search took too long$'):
                solar._fetch_json('https://example.test/x', 'Example', now + 0.5)
            with self.assertRaisesRegex(OSError, '^Search took too long$'):
                solar._fetch_json('https://example.test/x', 'Example', now + 0.25)
            seen = []

            class Opener:
                def open(self, request, timeout):
                    seen.append(timeout)
                    return FakeAnswer(b'"text"')
            with mock.patch.object(solar, 'OPENER', Opener()):
                with self.assertRaisesRegex(ValueError, '^Example returned an invalid response.$'):
                    solar._fetch_json('https://example.test/x', 'Example', now + 0.75, lambda: True)
            self.assertEqual(seen, [0.75])
            with mock.patch.object(solar, 'OPENER', Opener()), mock.patch.object(solar.time, 'monotonic', lambda: now):
                with self.assertRaises(ValueError):
                    solar._fetch_json('https://example.test/x', 'Example')
            self.assertEqual(seen[-1], 10.0)

    def test_an_answer_is_read_in_pieces_of_at_most_65536_bytes_until_the_limit_or_the_end(self):
        answer = FakeAnswer(b'x' * 70_000)
        self.assertEqual(len(solar._read_within(answer, 70_000, time.monotonic() + 100)), 70_000)
        self.assertEqual(answer.asked, [65_536, 4_464])
        answer = FakeAnswer(b'x' * 10)
        self.assertEqual(solar._read_within(answer, 100, time.monotonic() + 100), b'x' * 10)
        self.assertEqual(answer.asked, [100, 90], 'an empty piece is the end')
        plain = FakeAnswer(b'abc', read1=False)
        self.assertEqual(solar._read_within(plain, 10, time.monotonic() + 100), b'abc')
        self.assertEqual(solar._read_within(FakeAnswer(b'abc'), 0, time.monotonic() + 100), b'')
        with mock.patch.object(solar.time, 'monotonic', lambda: 5.0):
            with self.assertRaisesRegex(OSError, '^Search took too long$'):
                solar._read_within(FakeAnswer(b'abc'), 10, 5.0)

    def test_a_search_that_goes_on_past_its_time_is_cut_off_and_its_error_is_the_callers(self):
        with self.assertRaisesRegex(OSError, '^Search took too long$'):
            solar._within(time.monotonic() - 1, lambda: time.sleep(5))
        with self.assertRaisesRegex(KeyError, 'gone'):
            solar._within(time.monotonic() + 30, mock.Mock(side_effect=KeyError('gone')))
        self.assertEqual(solar._within(time.monotonic() + 30, lambda: 42), 42)

    def test_the_gate_closes_at_its_deadline_and_when_the_search_is_over_and_says_nothing_left(self):
        for now, on, closed in ((9.9, lambda: True, False), (10.0, lambda: True, True), (1.0, lambda: False, True), (1.0, None, False)):
            gate = solar._Gate(10.0, on)
            with self.subTest(now=now), mock.patch.object(solar.time, 'monotonic', lambda: now):
                if closed:
                    with self.assertRaisesRegex(OSError, '^The search ended before this request was sent$'):
                        gate.check()
                else:
                    gate.check()
                self.assertEqual(gate.closed, closed)

    def test_the_requests_wait_for_their_turn_at_a_second_apart_and_note_when_the_last_one_went(self):
        root = self.tmp / 'searches'
        root.mkdir()
        (root / 'nominatim.lock').write_text('1000.0')
        for last, now, slept in ((1000.0, 1000.1, 1.0), (1000.0, 1000.6, 0.5), (1000.0, 1001.1, None), (1000.0, 900.0, None), ('soon', 1000.0, None)):
            with self.subTest(last=last, now=now):
                (root / 'nominatim.lock').write_text(str(last))
                naps = []
                with mock.patch.object(solar.time, 'time', lambda now=now: now), mock.patch.object(solar.time, 'sleep', naps.append):
                    stream = solar._polite_wait(root)
                    solar._polite_done(stream)
                self.assertEqual([round(n, 3) for n in naps], [] if slept is None else [slept])
                self.assertEqual((root / 'nominatim.lock').read_text(), str(now))

    def test_a_lock_that_is_held_is_waited_for_until_the_deadline_and_a_folder_that_went_is_not_brought_back(self):
        import fcntl
        root = self.tmp / 'searches'
        root.mkdir()
        holder = open(root / 'nominatim.lock', 'a+')
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)
        naps = []
        clock = iter([0.0, 0.0])
        with mock.patch.object(solar.time, 'sleep', naps.append), mock.patch.object(solar.time, 'monotonic', lambda: next(clock)):
            with self.assertRaisesRegex(OSError, '^Search took too long$'):
                solar._polite_wait(root, 0.0)
        self.assertEqual(naps, [])
        fcntl.flock(holder, fcntl.LOCK_UN)
        gone = self.tmp / 'gone'
        gone.mkdir()
        with mock.patch.object(solar.os, 'fstat', lambda fd: mock.Mock(st_nlink=0)):
            with self.assertRaisesRegex(OSError, '^Sunshift was removed meanwhile$'):
                solar._polite_wait(gone)
        self.env(XDG_STATE_HOME=str(self.tmp / 'state'))
        stream = solar._polite_wait(None)
        stream.close()
        self.assertTrue((self.tmp / 'state/sunshift/nominatim.lock').exists())


class SolarRules(TempCase):
    def place(self, **changes):
        return dict(name='Vienna', latitude=48.21, longitude=16.37, timezone='Europe/Vienna') | changes

    def test_a_place_without_a_zone_a_name_or_the_right_length_is_refused_in_words(self):
        for changes, words in ((dict(timezone='Nowhere/Land'), 'This location has no valid time zone.'),
                               (dict(timezone=None), 'This location has no valid time zone.'),
                               (dict(name=''), 'Invalid location name.'), (dict(name='  '), 'Invalid location name.'), (dict(name=3), 'Invalid location name.'),
                               (dict(name='x' * 241), 'Invalid location name.'), (dict(latitude=90.5), 'Invalid location coordinates.')):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, f'^{words}$'):
                solar.validate_location(self.place(**changes))
        self.assertEqual(solar.validate_location(self.place(name='x' * 240))['name'], 'x' * 240)

    def zone_near(self, rows, home, lat=10.0, lon=10.0):
        with mock.patch.object(solar, '_zone_rows', lambda: rows), mock.patch.object(solar, 'system_timezone', lambda: home):
            return solar.zone_near(lat, lon)

    def test_the_computers_zone_stays_when_it_is_near_in_hours_and_the_nearest_town_wins_when_it_is_not(self):
        here = ('XX', 10.0, 10.0, 'Europe/Moscow')
        mine = ('XX', 50.0, 50.0, 'Europe/Berlin')  # the country has the computer's zone: two hours off is still home
        self.assertEqual(self.zone_near([here, mine], 'Europe/Berlin'), 'Europe/Berlin')
        self.assertEqual(self.zone_near([('XX', 10.0, 10.0, 'Asia/Dubai'), mine], 'Europe/Berlin'), 'Asia/Dubai', 'three hours in winter')
        other = ('YY', 50.0, 50.0, 'Europe/Berlin')  # another country has it: one hour is the most
        self.assertEqual(self.zone_near([here, other], 'Europe/Berlin'), 'Europe/Moscow')
        self.assertEqual(self.zone_near([('XX', 10.0, 10.0, 'Europe/Helsinki'), other], 'Europe/Berlin'), 'Europe/Berlin')
        self.assertEqual(self.zone_near([here], None), 'Europe/Moscow')
        self.assertEqual(self.zone_near([], 'Europe/Berlin'), 'Europe/Berlin')
        self.assertIsNone(self.zone_near([], None))
        self.assertEqual(self.zone_near([('XX', 10.0, 10.0, 'Europe/Berlin'), other], 'Europe/Berlin'), 'Europe/Berlin')

    def test_the_hours_between_two_zones_are_taken_from_the_larger_of_a_winter_and_a_summer_day(self):
        # London and Abidjan are the same in winter and an hour apart in summer; Berlin and Moscow differ by 2 in winter and 1 in summer
        london, abidjan = ('XX', 10.0, 10.0, 'Africa/Abidjan'), ('YY', 50.0, 50.0, 'Europe/London')
        self.assertEqual(self.zone_near([london, abidjan], 'Europe/London'), 'Europe/London')
        # Sydney is 10 hours from Berlin in winter and 8 in summer
        self.assertEqual(self.zone_near([('XX', 10.0, 10.0, 'Australia/Sydney'), ('YY', 50.0, 50.0, 'Europe/Berlin')], 'Europe/Berlin'), 'Australia/Sydney')

    def test_places_within_three_kilometres_or_with_the_same_name_are_listed_once_and_six_at_most(self):
        near = [self.place(name='A'), self.place(name='B', latitude=40.0), self.place(name='A', latitude=30.0)]
        self.assertEqual([p['name'] for p in solar._best(near)], ['A', 'B'])
        with mock.patch.object(solar, '_km', lambda *a: 3):
            self.assertEqual([p['name'] for p in solar._best([self.place(name='A'), self.place(name='B')])], ['A'], 'three kilometres is too near')
        with mock.patch.object(solar, '_km', lambda *a: 3.01):
            self.assertEqual([p['name'] for p in solar._best([self.place(name='A'), self.place(name='B')])], ['A', 'B'])
        many = [self.place(name=f'P{i}', latitude=i * 5.0) for i in range(9)]
        self.assertEqual(len(solar._best(many)), 6)
        self.assertEqual(solar._best([self.place(), dict(name='no coordinates')]), [self.place()])

    def test_a_postal_code_has_a_digit_in_every_word_also_in_the_dutch_form_and_with_a_comma(self):
        for text, postal in (('1012 JS', True), ('1012,JS', True), ('10115', True), ('Wien 1010', False), ('1012 J', False), ('12345 AB', False),
                             ('', False), ('1012JS', True), ('AB 1234', False), ('1012 JSX', False)):
            with self.subTest(text=text):
                self.assertIs(solar.is_postal(text), postal)

    def test_suggestions_come_from_two_letters_of_a_name_and_three_characters_of_a_postal_code(self):
        seen, waits = [], []

        def search(query, country, postal, wait=True):
            seen.append((query, postal, wait))
            waits.append(wait)
            return [], True
        with mock.patch.object(solar, '_offline_search', search), mock.patch.object(solar, 'system_country', lambda: 'AT'):
            for text, asked in (('a', False), ('ab', True), ('  a  b ', True), ('12', False), ('123', True), ('x' * 160, True), ('x' * 161, False)):
                with self.subTest(text=text):
                    seen.clear()
                    self.assertEqual(solar.suggest_locations(text), [])
                    self.assertEqual(bool(seen), asked)
        self.assertEqual(set(waits), {False}, 'nothing waits for the index while typing')
        with mock.patch.object(solar, '_offline_search', lambda *a, **k: ([], False)):
            with self.assertRaises(solar.PlaceListError):
                solar.suggest_locations('wien')

    def test_a_search_needs_two_to_160_characters_and_the_places_of_the_home_country_come_first(self):
        for text in ('a', ' a ', 'x' * 161):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, r'^Enter a city, district or postal code \(at least 2 characters\)\.$'):
                solar.find_locations(text)
        found = [dict(country='DE'), dict(country='AT'), dict(country='CH'), dict(country='AT')]
        self.assertEqual([p['country'] for p in solar._home_first(found, 'AT')], ['AT', 'AT', 'DE', 'CH'])
        self.assertEqual(solar._make_room([1, 2, 3, 4, 5], [1]), [1, 2, 3])
        self.assertEqual(solar._make_room([1, 2, 3, 4, 5], []), [1, 2, 3, 4, 5])

    def test_the_second_of_a_coordinate_and_a_system_zone_are_read_as_written(self):
        self.assertEqual(solar._degrees('+4812', 2), 48 + 12 / 60)
        self.assertEqual(solar._degrees('-480000', 2), -48.0)
        self.assertAlmostEqual(solar._degrees('+481230', 2), 48 + 12 / 60 + 30 / 3600)
        self.assertAlmostEqual(solar._degrees('-0161200', 3), -(16 + 12 / 60))
        self.env(TZ='')
        link = self.tmp / 'zoneinfo/Europe'
        link.mkdir(parents=True)
        with mock.patch.object(solar.os, 'readlink', lambda path: '/usr/share/zoneinfo/Europe/Vienna' if path == '/etc/localtime' else None):
            self.assertEqual(solar.system_timezone(), 'Europe/Vienna')
        with mock.patch.object(solar.os, 'readlink', lambda path: '/usr/share/zoneinfo/Europe/Nowhere'):
            self.assertIsNone(solar.system_timezone())
        with mock.patch.object(solar.os, 'readlink', lambda path: '/somewhere/else'):
            self.assertIsNone(solar.system_timezone())


class SolarSavedSearches(TempCase):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'searches'
        self.root.mkdir()
        self.file = self.root / 'search-cache.json'

    def test_a_saved_search_is_served_for_thirty_days_and_not_longer_and_what_is_not_served_leaves_the_file(self):
        now = dt.datetime.now().timestamp()
        day = 86400
        self.file.write_text(json.dumps({
            'young': [now - 30 * day + 10, [1]], 'old': [now - 30 * day - 10, [2]], 'short': [now], 'long': [now, [3], 4],
            'text': ['now', [5]], 'notalist': [now, 'x']}))
        path, kept = solar._fresh_cache(self.root)
        self.assertEqual((path, kept), (self.file, {'young': [now - 30 * day + 10, [1]]}))
        self.assertEqual(list(json.loads(self.file.read_text())), ['young'])
        self.file.write_text(json.dumps({'old': [now - 31 * day, [2]]}))
        solar._fresh_cache(self.root)
        self.assertFalse(self.file.exists(), 'nothing left to keep: the file goes')
        self.file.write_text('[1, 2]')
        self.assertEqual(solar._fresh_cache(self.root)[1], {})
        self.assertFalse(self.file.exists(), 'a damaged file goes at once')
        self.assertEqual(solar._fresh_cache(self.tmp / 'no-folder'), (self.tmp / 'no-folder/search-cache.json', {}))
        self.assertIs(solar.has_searches(self.root), False)

    def test_an_answer_is_saved_with_its_time_and_the_newest_hundred_stay(self):
        old = {f'k{i}': [1000.0 + i, [i]] for i in range(100)}
        now = dt.datetime.now().timestamp()
        self.file.write_text(json.dumps({k: [now - 1000 + i, [i]] for i, k in enumerate(old)}))
        self.assertEqual(solar._cache(self.root, 'new', [7]), [7])
        saved = json.loads(self.file.read_text())
        self.assertEqual((len(saved), 'new' in saved, 'k0' in saved, 'k1' in saved), (100, True, False, True))
        self.assertAlmostEqual(saved['new'][0], now, delta=30)
        self.assertEqual(solar._cache(self.root, 'new'), [7])
        self.assertIsNone(solar._cache(self.root, 'unknown'))
        self.assertEqual(solar._cache(None, 'k', [1]), [1])
        self.assertEqual(solar._cache(self.tmp / 'no-folder', 'k', [1]), [1])
        self.assertIs(solar.has_searches(self.root), True)

    def test_an_answer_to_a_search_asked_before_the_searches_were_forgotten_is_not_saved(self):
        (self.root / 'search-cache.forgotten').write_text('500.0')
        solar._cache(self.root, 'at-the-moment', [1], asked=500.0)
        solar._cache(self.root, 'before', [1], asked=499.0)
        self.assertFalse(self.file.exists())
        solar._cache(self.root, 'after', [1], asked=500.5)
        self.assertEqual(list(json.loads(self.file.read_text())), ['after'])
        self.assertEqual(solar._forgotten(self.root), 500.0)
        (self.root / 'search-cache.forgotten').write_text('soon')
        self.assertEqual(solar._forgotten(self.root), 0.0)
        self.assertIs(type(solar._forgotten(self.tmp / 'no-folder')), float)

    def test_forgetting_removes_the_answers_and_keeps_the_time(self):
        solar._cache(self.root, 'k', [1])
        with mock.patch.object(solar.time, 'time', lambda: 777.0):
            solar.forget_searches(self.root)
        self.assertFalse(self.file.exists())
        self.assertEqual(solar._forgotten(self.root), 777.0)

    def test_a_folder_is_known_by_its_device_and_number_and_a_missing_one_by_nothing(self):
        found = self.root.stat()
        self.assertEqual(solar._folder(self.root), (found.st_dev, found.st_ino))
        self.assertIsNone(solar._folder(self.tmp / 'no-folder'))
        self.assertEqual(solar._cache(self.root, 'k', [1], folder=(0, 0)), [1])
        self.assertFalse(self.file.exists(), 'another folder than the one the search began in: nothing is kept')


class SolarCalendars(TempCase):
    def test_the_years_beside_the_present_one_are_made_and_the_calendars_of_other_places_go(self):
        self.env(TZ='Europe/Vienna')
        root = self.tmp / 'state'
        place = VIENNA
        solar.prepare(root, place, 2026)
        for year in (2026, 2027):
            self.assertTrue(solar.cache_path(root, place, year).is_file(), year)
        self.assertFalse(solar.cache_path(root, place, 2028).exists())
        self.assertFalse(solar.cache_path(root, place, 2025).exists())

    def test_old_calendars_of_a_place_go_after_two_years_and_other_places_go_at_once(self):
        root = self.tmp / 'state'
        folder = solar.cache_path(root, VIENNA, 2026).parent
        folder.mkdir(parents=True)
        for year in (2022, 2023, 2024, 2025, 2026):
            (folder / f'{year}.json').write_text('{}')
        (folder / 'mine.json').write_text('{}')
        other = folder.parent / ('0' * 20)
        other.mkdir()
        (other / '2026.json').write_text('{}')
        stray = folder.parent / 'notes'
        stray.mkdir()
        solar._tidy(folder / '2026.json', 2026)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['2024.json', '2025.json', '2026.json', 'mine.json'])
        self.assertFalse(other.exists())
        self.assertTrue(stray.exists())

    def test_a_tidy_up_that_cannot_remove_another_place_does_not_stop_the_save(self):
        root = self.tmp / 'state'
        folder = solar.cache_path(root, VIENNA, 2026).parent
        folder.mkdir(parents=True)
        other = folder.parent / ('1' * 20)
        other.mkdir()

        def strict(path, ignore_errors=False, **options):
            if not ignore_errors:
                raise PermissionError('stuck')
        with mock.patch.object(solar.shutil, 'rmtree', strict):
            solar._tidy(folder / '2026.json', 2026)
            solar.drop_candidates(root)
        self.assertTrue(other.exists())

    def test_a_place_that_is_tried_is_tried_in_a_candidate_folder_of_its_own_in_a_root_that_may_not_exist(self):
        root = self.tmp / 'a/b/state'
        inside = []
        with solar.prepare_checked(root, VIENNA, 2026, 0, 0):
            inside = sorted(p.name for p in root.iterdir())
        self.assertEqual(len(inside), 1)
        self.assertTrue(inside[0].startswith('.candidate-'))
        for year in (2026, 2027):
            self.assertTrue(solar.cache_path(root, VIENNA, year).is_file(), year)
        self.assertEqual([p.name for p in root.glob('.candidate-*')], [])
        with solar.prepare_checked(root, VIENNA, 2026, 0, 0):
            self.assertEqual([p.name for p in root.glob('.candidate-*')], [], 'both years are there: no trial folder')

    def test_offsets_that_would_swap_day_and_night_are_refused_in_words(self):
        root = self.tmp / 'state'
        with self.assertRaisesRegex(ValueError, r'^These offsets would reverse sunrise and sunset on some days\. Keep at least 5 minutes between them\.$'):
            solar.check_offsets(root, VIENNA, 2026, 600, -600)

    def test_a_line_of_nmcli_is_split_at_its_colons_and_not_at_the_escaped_ones(self):
        self.assertEqual(solar._nmcli_fields('Home\\:2:AA\\:BB:80'), ['Home:2', 'AA:BB', '80'])
        self.assertEqual(solar._nmcli_fields('X\\\\Y::'), ['X\\Y', '', ''])
        self.assertEqual(solar._nmcli_fields('XX:'), ['XX', ''])
        self.assertEqual(solar._nmcli_fields(''), [''])


class SolarWifi(TempCase):
    LISTING = '\n'.join([
        'Home:B0\\:BB\\:CC\\:DD\\:EE\\:01:80', 'Neighbour:A0\\:BB\\:CC\\:DD\\:EE\\:02:60', 'Phone:A2\\:BB\\:CC\\:DD\\:EE\\:03:90',
        'Lab:A6\\:BB\\:CC\\:DD\\:EE\\:04:90', 'Cafe:Ae\\:BB\\:CC\\:DD\\:EE\\:05:90', 'Hall:AE\\:BB\\:CC\\:DD\\:EE\\:06:90', 'Opt_nomap:A0\\:BB\\:CC\\:DD\\:EE\\:07:90',
        'Hidden_NOMAP:A0\\:BB\\:CC\\:DD\\:EE\\:08:90', 'Broken:not-an-address:90', 'Weak:A0\\:BB\\:CC\\:DD\\:EE\\:09:strong', 'Short:A0:90:1:2', 'Mid:A4\\:BB\\:CC\\:DD\\:EE\\:0a:100'])

    def listing(self, text, error=None):
        def run(command, **options):
            self.command = (command, options)
            if error:
                raise error
            return subprocess.CompletedProcess(command, 0, text, '')
        return mock.patch('subprocess.run', run)

    def test_the_access_points_are_the_ones_seen_without_a_new_scan_and_made_up_addresses_are_left_out(self):
        with self.listing(self.LISTING):
            points = solar.nearby_wifi()
        self.assertEqual(self.command[0], ['nmcli', '-t', '-e', 'yes', '-f', 'SSID,BSSID,SIGNAL', 'device', 'wifi', 'list', '--rescan', 'no'])
        self.assertEqual(points, [dict(macAddress='b0:bb:cc:dd:ee:01', signalStrength=-60), dict(macAddress='a0:bb:cc:dd:ee:02', signalStrength=-70),
                                  dict(macAddress='a4:bb:cc:dd:ee:0a', signalStrength=-50)])
        self.assertEqual(points.skipped, 4)
        for error in (OSError('no nmcli'), subprocess.CalledProcessError(1, 'nmcli'), subprocess.TimeoutExpired('nmcli', 15)):
            with self.listing('', error), self.assertRaisesRegex(ValueError, r'^Wi-Fi location needs NetworkManager \(nmcli\), which is not available\.$'):
                solar.nearby_wifi()

    def locate(self, points, answer=b'{"location": {"lat": 48.2082, "lng": 16.3738}}', allowed=None, now=100.0, **patches):
        sent = []

        class Opener:
            def open(opener, request, timeout):
                sent.append((request.full_url, request.get_method(), dict(request.header_items()), json.loads(request.data), timeout))
                return FakeAnswer(answer)
        points.skipped = getattr(points, 'skipped', 0)
        with mock.patch.object(solar, 'nearby_wifi', lambda: points), mock.patch.object(solar, 'OPENER', Opener()), \
                mock.patch.object(solar, '_within', lambda deadline, work, allowed=None: work()), mock.patch.object(solar.time, 'monotonic', lambda: now), \
                mock.patch.object(solar, '_place_near', lambda *a: None), mock.patch.object(solar, 'timezone_suggestion', lambda: None), \
                mock.patch.object(solar, 'zone_near', lambda lat, lng: 'Europe/Vienna'), mock.patch.object(solar, '_read_within', wraps=solar._read_within) as read:
            try:
                return solar.locate_wifi(allowed=allowed), sent, read
            except ValueError as error:
                return error, sent, read

    def test_two_networks_are_sent_to_beacondb_as_json_with_no_names_and_the_answer_is_rounded(self):
        points = solar._Points([dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-60), dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-70)])
        place, sent, read = self.locate(points, now=100.0)
        self.assertEqual(place, dict(name='Wi-Fi location · 48.21, 16.37', latitude=48.21, longitude=16.37, timezone='Europe/Vienna'))
        url, method, headers, body, timeout = sent[0]
        self.assertEqual((url, method), ('https://api.beacondb.net/v1/geolocate', 'POST'))
        self.assertEqual(headers['Content-type'], 'application/json')
        self.assertEqual(headers['User-agent'], solar.USER_AGENT)
        self.assertEqual(body, dict(considerIp=False, wifiAccessPoints=list(points)))
        self.assertEqual(timeout, 15.0)
        self.assertEqual(read.call_args.args[1], 64_000)

    def test_the_time_for_the_lookup_is_what_is_left_of_twenty_seconds_and_at_least_half_a_second(self):
        points = solar._Points([dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-60), dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-70)])
        clock, last = iter([100.0, 117.0]), [117.0]  # the deadline is taken at the start, the time left when the request is asked
        sent = []

        class Opener:
            def open(opener, request, timeout):
                sent.append(timeout)
                return FakeAnswer(b'{"location": {"lat": 1, "lng": 2}}')
        with mock.patch.object(solar, 'nearby_wifi', lambda: points), mock.patch.object(solar, 'OPENER', Opener()), \
                mock.patch.object(solar, '_within', lambda deadline, work, allowed=None: work()), mock.patch.object(solar.time, 'monotonic', lambda: next(clock, last[0])), \
                mock.patch.object(solar, '_place_near', lambda *a: None), mock.patch.object(solar, 'timezone_suggestion', lambda: None), \
                mock.patch.object(solar, 'zone_near', lambda lat, lng: 'Europe/Vienna'):
            solar.locate_wifi()
        self.assertEqual(sent, [3.0])
        clock, last = iter([100.0, 119.9]), [119.9]
        with mock.patch.object(solar, 'nearby_wifi', lambda: points), mock.patch.object(solar, 'OPENER', Opener()), \
                mock.patch.object(solar, '_within', lambda deadline, work, allowed=None: work()), mock.patch.object(solar.time, 'monotonic', lambda: next(clock, last[0])), \
                mock.patch.object(solar, '_place_near', lambda *a: None), mock.patch.object(solar, 'timezone_suggestion', lambda: None), \
                mock.patch.object(solar, 'zone_near', lambda lat, lng: 'Europe/Vienna'):
            solar.locate_wifi()
        self.assertEqual(sent[-1], 0.5)

    def test_too_few_networks_or_a_switch_that_went_off_or_a_bad_answer_end_the_lookup_in_words(self):
        one = solar._Points([dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-60)])
        error, sent, _ = self.locate(one)
        self.assertEqual(str(error), 'Not enough Wi-Fi networks nearby to find this place. Search for your city instead.')
        one.skipped = 2
        error, sent, _ = self.locate(one)
        self.assertEqual(str(error), 'Not enough Wi-Fi networks nearby to find this place: phone hotspots and networks with changing addresses are not used. Search for your city instead.')
        two = solar._Points([dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-60), dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-70)])
        error, sent, _ = self.locate(two, allowed=lambda: False)
        self.assertEqual((str(error), sent), (solar.WIFI_OFF, []))
        for answer in (b'{"location": {"lat": "x", "lng": 1}}', b'{"location": {}}', b'{"location": 5}'):
            error, sent, _ = self.locate(two, answer=answer)
            self.assertEqual(str(error), 'Wi-Fi location returned an invalid answer. Your saved location is unchanged.', answer)

    def test_a_service_that_does_not_know_the_networks_or_is_down_says_so(self):
        import urllib.error
        two = solar._Points([dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-60), dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-70)])

        def failing(error):
            class Opener:
                def open(opener, request, timeout):
                    raise error
            with mock.patch.object(solar, 'nearby_wifi', lambda: two), mock.patch.object(solar, 'OPENER', Opener()), \
                    mock.patch.object(solar, '_within', lambda deadline, work, allowed=None: work()):
                with self.assertRaises(ValueError) as raised:
                    solar.locate_wifi()
            return str(raised.exception)
        unknown = 'BeaconDB does not know the Wi-Fi networks here yet. Search for your city instead.'
        down = 'Wi-Fi location is unavailable right now. Your saved location is unchanged.'
        self.assertEqual(failing(urllib.error.HTTPError('u', 404, 'x', {}, None)), unknown)
        self.assertEqual(failing(urllib.error.HTTPError('u', 500, 'x', {}, None)), down)
        self.assertEqual(failing(OSError('down')), down)
        self.assertEqual(failing(solar._NotSent('closed')), down)

    def test_a_town_name_is_used_when_the_town_is_near_and_a_zone_from_the_list_when_it_is_within_100_km(self):
        for km, name in ((25.0, 'Near Graz · Wi-Fi'), (25.5, 'Wi-Fi location · 47.00, 15.00')):
            with self.subTest(km=km), mock.patch.object(solar, 'timezone_suggestion', lambda: None):
                self.assertEqual(solar._wifi_name(47.0, 15.0, ('Graz', km, 'Europe/Vienna')), name)
        city = dict(name='Vienna', latitude=48.21, longitude=16.37)
        with mock.patch.object(solar, 'timezone_suggestion', lambda: city), mock.patch.object(solar, '_km', lambda *a: 60.0):
            self.assertEqual(solar._wifi_name(48.0, 16.0, None), 'Near Vienna · Wi-Fi')
        with mock.patch.object(solar, 'timezone_suggestion', lambda: city), mock.patch.object(solar, '_km', lambda *a: 60.5):
            self.assertEqual(solar._wifi_name(48.0, 16.0, None), 'Wi-Fi location · 48.00, 16.00')
        with mock.patch.object(solar, 'zone_near', lambda lat, lng: 'near-zone'), mock.patch.object(places, '_zone', lambda zone, country, lat, lng: f'list:{zone}'):
            self.assertEqual(solar.place_zone(1.0, 2.0, near=('T', 100.0, 'Z/a')), 'list:Z/a')
            self.assertEqual(solar.place_zone(1.0, 2.0, near=('T', 100.5, 'Z/a')), 'near-zone')
            self.assertEqual(solar.place_zone(1.0, 2.0, near=None), 'near-zone')


class ProfileFollowsTheMorning(TempCase):
    def setUp(self):
        super().setUp()
        self.env(TZ='Europe/Berlin')
        time.tzset()
        self.addCleanup(time.tzset)

    def test_a_profile_ends_at_the_morning_of_the_day_it_was_to_end_and_with_the_same_end_nothing_is_written(self):
        midnight = sunshift.validate(dict(morning='00:00', evening='20:00'))
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', midnight)
        sunshift.profile_action('reading', now=berlin(2026, 3, 3, 12))
        before = saved()
        self.assertEqual(before['until'], berlin(2026, 3, 4, 0))
        with mock.patch.object(sunshift, 'atomic_json') as write:
            holds.profile_follows_morning(berlin(2026, 3, 3, 13), midnight)
        write.assert_not_called()

    def test_a_profile_whose_new_morning_is_now_is_over(self):
        old, new = sunshift.validate(dict(morning='07:00', evening='20:00')), sunshift.validate(dict(morning='06:00', evening='20:00'))
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', old)
        sunshift.profile_action('reading', now=berlin(2026, 3, 3, 22))
        holds.profile_follows_morning(berlin(2026, 3, 4, 5, 59, 59), new, old)
        self.assertEqual(saved()['until'], berlin(2026, 3, 4, 6))
        sunshift.profile_action('reading', now=berlin(2026, 3, 3, 22))
        holds.profile_follows_morning(berlin(2026, 3, 4, 6), new, old)
        self.assertEqual(saved(), {})

    def test_a_pause_keeps_the_day_it_was_saved_with_when_the_evening_moves(self):
        old, new = sunshift.validate(dict(morning='07:00', evening='20:00')), sunshift.validate(dict(morning='07:00', evening='21:00'))
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', old)
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=berlin(2026, 3, 3, 20), mode='evening', started=berlin(2026, 3, 3, 8), day='2026-03-04'))
        sunshift.pause_follows_schedule(berlin(2026, 3, 3, 9), new, old)
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'pause.json', {})['until'], berlin(2026, 3, 4, 21))


class DesktopHelpers(TempCase):
    def test_a_helper_that_does_not_end_in_a_second_is_killed_and_waited_for(self):
        import subprocess as sp
        process = mock.Mock()
        process.wait.side_effect = [sp.TimeoutExpired('x', 1), None]
        desktop.stop_process(process)
        self.assertEqual([c.args for c in process.method_calls], [(), (), (), ()][:0] or [c.args for c in process.method_calls])
        self.assertEqual(process.wait.call_args_list, [mock.call(timeout=1), mock.call(timeout=3)])
        process.terminate.assert_called_once_with()
        process.kill.assert_called_once_with()
        quiet = mock.Mock()
        desktop.stop_process(quiet)
        quiet.kill.assert_not_called()

    def test_hyprsunset_is_started_through_the_launcher_of_the_session_or_alone_and_not_when_it_is_not_installed(self):
        started = []

        def popen(command, **options):
            started.append((command, options))
            return mock.Mock(poll=lambda: None)
        with mock.patch.object(desktop.shutil, 'which', lambda name: None), mock.patch('subprocess.Popen', popen):
            self.assertIs(desktop.start_hyprsunset(), False)
        self.assertEqual(started, [])
        for launcher, command in ((None, ['hyprsunset']), ('/bin/uwsm-app', ['/bin/uwsm-app', '--', 'hyprsunset'])):
            with mock.patch.object(desktop.shutil, 'which', lambda name, launcher=launcher: '/bin/hyprsunset' if name == 'hyprsunset' else launcher), \
                    mock.patch('subprocess.Popen', popen):
                started.clear()
                self.assertIs(desktop.start_hyprsunset(), True)
            self.assertEqual(started[0][0], command)
            self.assertIs(started[0][1]['start_new_session'], True)
        with mock.patch.object(desktop.shutil, 'which', lambda name: '/bin/x'), mock.patch('subprocess.Popen', mock.Mock(side_effect=OSError('no'))):
            self.assertIs(desktop.start_hyprsunset(), False)
        sunshift._started.clear()

    def test_the_wait_for_hyprsunset_ends_with_true_at_its_answer_and_with_false_at_the_limit(self):
        times = iter([0.0, 2.9, 3.0])
        naps = []
        with mock.patch.object(sunshift, 'ipc', mock.Mock(side_effect=RuntimeError('no answer'))), mock.patch.object(sunshift.time, 'monotonic', lambda: next(times)), \
                mock.patch.object(sunshift.time, 'sleep', naps.append):
            self.assertIs(desktop.hyprsunset_answers(), False)
        self.assertEqual(naps, [.1])
        with mock.patch.object(sunshift, 'ipc', lambda *a: '4500'):
            self.assertIs(desktop.hyprsunset_answers(), True)
        times = iter([0.0, 0.5, 1.0])
        with mock.patch.object(sunshift, 'ipc', lambda *a: 'no'), mock.patch.object(sunshift.time, 'monotonic', lambda: next(times)), mock.patch.object(sunshift.time, 'sleep', naps.append):
            self.assertIs(desktop.hyprsunset_answers(1), False)

    def test_one_that_answers_is_used_one_that_runs_is_waited_for_and_none_is_started_and_waited_for(self):
        for answers, runs, starts, comes, expected in (('4000', None, None, None, True), ('no', True, None, True, True), ('no', True, None, False, False),
                                                       ('no', False, True, True, True), ('no', False, True, False, False), ('no', False, False, True, False)):
            with self.subTest(answers=answers, runs=runs, starts=starts, comes=comes), mock.patch.object(sunshift, 'ipc', lambda *a, answers=answers: answers), \
                    mock.patch.object(sunshift, 'hyprsunset_runs', lambda runs=runs: runs), mock.patch.object(desktop, 'start_hyprsunset', lambda starts=starts: starts), \
                    mock.patch.object(desktop, 'hyprsunset_answers', lambda *a, comes=comes: comes):
                self.assertIs(desktop.ensure_hyprsunset(), expected)

    def test_a_restart_waits_until_the_old_one_is_gone_and_gives_up_after_three_seconds(self):
        with mock.patch('subprocess.run', mock.Mock(side_effect=OSError('no pkill'))):
            self.assertIs(desktop.restart_colors(), False)
        calls = []
        with mock.patch('subprocess.run', lambda *a, **k: calls.append((a, k))), mock.patch.object(sunshift, 'hyprsunset_runs', lambda: False), \
                mock.patch.object(desktop, 'start_hyprsunset', lambda: True), mock.patch.object(desktop, 'hyprsunset_answers', lambda *a: True):
            self.assertIs(desktop.restart_colors(), True)
        self.assertEqual(calls[0][0][0], ['pkill', '-x', '-u', str(os.getuid()), 'hyprsunset'])
        times = iter([0.0, 2.9, 3.0])
        naps = []
        with mock.patch('subprocess.run', lambda *a, **k: None), mock.patch.object(sunshift, 'hyprsunset_runs', lambda: True), mock.patch.object(sunshift.time, 'monotonic', lambda: next(times)), \
                mock.patch.object(sunshift.time, 'sleep', naps.append):
            self.assertIs(desktop.restart_colors(), False)
        self.assertEqual(naps, [.05])

    def test_the_event_socket_of_hyprland_is_found_by_the_instance_or_the_newest_one(self):
        import socket
        runtime = self.tmp / 'run'
        self.env(XDG_RUNTIME_DIR=str(runtime))
        servers = []
        for name, age in (('older', 100), ('newer', 200)):
            folder = runtime / 'hypr' / name
            folder.mkdir(parents=True)
            server = socket.socket(socket.AF_UNIX)
            server.bind(str(folder / '.socket2.sock'))
            server.listen(1)
            os.utime(folder / '.socket2.sock', (age, age))
            servers.append((name, server))
            self.addCleanup(server.close)
        with mock.patch.dict(os.environ):
            os.environ.pop('HYPRLAND_INSTANCE_SIGNATURE', None)
            found = desktop.hyprland_events()
            self.assertEqual(found.getpeername(), str(runtime / 'hypr/newer/.socket2.sock'))
            found.close()
            os.environ['HYPRLAND_INSTANCE_SIGNATURE'] = 'older'
            found = desktop.hyprland_events()
            self.assertEqual(found.getpeername(), str(runtime / 'hypr/older/.socket2.sock'))
            found.close()
            os.environ['HYPRLAND_INSTANCE_SIGNATURE'] = 'gone'
            self.assertIsNone(desktop.hyprland_events())
        with mock.patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.tmp / 'empty')):
            os.environ.pop('HYPRLAND_INSTANCE_SIGNATURE', None)
            self.assertIsNone(desktop.hyprland_events())

    def test_hyprlands_events_are_read_by_their_lines_and_a_rest_that_grows_beyond_65536_bytes_is_dropped(self):
        watch = desktop.Watch()
        self.assertEqual(watch.feed(b'monitoradded>>DP-1\nactivewindow>>kitty,title'), (True, False))
        self.assertEqual(watch.feed(b'\n'), (False, True))
        self.assertEqual(watch.window, 'kitty')
        self.assertEqual(watch.feed(b'workspace>>1\n'), (False, False))
        self.assertEqual(watch.window, 'kitty', 'another event is not a window')
        self.assertEqual(watch.feed(b'activewindow>>\xff\xfe,t\n'), (False, True))
        self.assertEqual(watch.window, '��')
        watch.follow = False
        self.assertEqual(watch.feed(b'activewindow>>gimp,t\n'), (False, False))
        watch.follow, watch.ask = True, True
        self.assertEqual(watch.feed(b'fullscreen>>1\n'), (False, True))
        self.assertIsNone(watch.window)
        self.assertEqual(watch.feed(b'activewindow>>gimp,t\n'), (False, True))
        watch.ask = False
        watch.rest = b''
        watch.feed(b'x' * 65_536)
        self.assertEqual(len(watch.rest), 65_536)
        watch.feed(b'x')
        self.assertEqual(watch.rest, b'')

    def test_the_window_in_front_is_said_by_its_class_and_full_screen_mode_or_not_at_all(self):
        seen = []

        def run(command, **options):
            seen.append((command, options))
            return answer[0]
        for code, out, expected in ((0, '{"class": "kitty", "fullscreen": 2}', ('kitty', 2)), (0, '{"class": null, "fullscreen": "x"}', ('', 0)), (0, '{}', ('', 0)),
                                    (0, '{"class": "a", "fullscreen": true}', ('a', 0)), (1, '{"class": "a"}', (None, 0)), (0, 'no json', (None, 0)), (0, '[1]', (None, 0))):
            with self.subTest(out=out):
                answer = [subprocess.CompletedProcess([], code, out, '')]
                with mock.patch('subprocess.run', run):
                    self.assertEqual(desktop.front_info(), expected)
        self.assertEqual(seen[0][0], ['hyprctl', 'activewindow', '-j'])
        self.assertTrue(seen[0][1]['capture_output'] and seen[0][1]['text'])
        with mock.patch('subprocess.run', mock.Mock(side_effect=OSError('no'))):
            self.assertEqual(desktop.front_info(), (None, 0))

    def test_a_profile_time_counts_for_five_seconds_by_the_clock_of_the_computer(self):
        self.env(TZ='UTC')
        time.tzset()
        self.addCleanup(time.tzset)
        morning = 7 * 60 + 30
        stamp = lambda h, m, s: dt.datetime(2026, 3, 3, h, m, s, tzinfo=dt.timezone.utc).timestamp()  # noqa: E731
        for when, expected in (((7, 30, 0), True), ((7, 30, 4), True), ((7, 30, 5), False), ((7, 29, 59), False), ((8, 30, 1), False)):
            with self.subTest(when=when):
                self.assertIs(desktop.after_profile_time([morning], stamp(*when)), expected)
        self.assertIs(desktop.after_profile_time([], stamp(7, 30, 1)), False)
        self.assertEqual(desktop.profile_wait([], 5.0), None)
        self.assertEqual(desktop.profile_wait([morning], stamp(7, 30, 2)), 1.0)
        self.assertEqual(desktop.profile_wait([morning], stamp(7, 0, 0)), 30 * 60 + .5)
        self.assertEqual(desktop.profile_wait([morning], stamp(8, 0, 0)), 23.5 * 3600 + .5)


class DesktopSleeper(TempCase):
    def setUp(self):
        super().setUp()
        self.folder = self.tmp / 'watched'
        self.folder.mkdir()

    def sleeper(self, **options):
        found = desktop.Sleeper({str(self.folder): {'a.json'}}, **options)
        self.addCleanup(found.close)
        return found

    def test_a_folder_that_goes_is_a_change_even_though_its_event_has_no_name(self):
        found = self.sleeper()
        self.assertIs(found.file_events(), False, 'nothing happened yet')
        (self.folder / 'b.json').write_text('x')
        self.assertIs(found.file_events(), False, 'a file that does not count')
        shutil.rmtree(self.folder)
        self.assertIs(found.file_events(), True)

    def test_a_folder_that_is_moved_away_is_a_change_by_an_event_of_its_own_and_nothing_else(self):
        found = self.sleeper()
        self.folder.rename(self.tmp / 'moved')
        self.assertIs(found.file_events(), True)

    def test_the_sleep_that_runs_out_without_a_timer_ends_as_time(self):
        found = self.sleeper()
        found.timer = None
        self.assertEqual(found.wait(None, 0.01, desktop.Watch()), (None, False, 'time'))

    def test_closing_gives_back_the_wake_up_file_of_before(self):
        other = desktop.Sleeper({str(self.folder): {'a.json'}})
        other.close()
        self.assertEqual(signal.set_wakeup_fd(-1), -1, 'the wake-up file of before is back')

    def test_a_file_that_counts_and_one_with_a_name_that_is_no_text_are_read_without_failing(self):
        found = self.sleeper()
        (self.folder / 'a.json').write_text('x')
        self.assertIs(found.file_events(), True)
        found.file_events()
        with open(os.path.join(os.fsencode(self.folder), b'\xff\xfe.json'), 'w') as odd:
            odd.write('x')
        self.assertIs(found.file_events(), False)

    def test_the_program_folder_noting_its_version_is_an_update_and_another_file_there_is_not(self):
        share = self.tmp / 'share'
        share.mkdir()
        with mock.patch.object(sunshift, 'SHARE', share):
            found = desktop.Sleeper({str(share): {'VERSION', 'x.py'}})
            self.addCleanup(found.close)
            (share / 'x.py').write_text('x')
            self.assertIs(found.file_events(), True)
            self.assertFalse(found.version_changed)
            (share / 'VERSION').write_text('9.9.9')
            self.assertIs(found.file_events(), True)
            self.assertTrue(found.version_changed)

    def test_a_folder_that_is_not_there_is_watched_through_the_one_above_and_taken_away_when_it_comes(self):
        below = self.folder / 'later'
        found = desktop.Sleeper({str(below): {'a.json'}})
        self.addCleanup(found.close)
        self.assertTrue(found.watching, 'a folder that is not there does not count')
        self.assertEqual(set(found.names), {self.folder})
        self.assertEqual(found.names[self.folder], {'later'})
        below.mkdir()
        self.assertFalse(found.watching, 'it is there now, and not watched itself yet')
        found.watch_folders()
        self.assertTrue(found.watching)
        self.assertEqual(set(found.names), {below})
        self.assertEqual(len(found.wds), 1, 'the watch of the folder above is taken away')
        self.assertGreaterEqual(min(found.wds), 1)
        found.fd, saved_fd = None, found.fd
        self.assertFalse(found.watching)
        found.fd = saved_fd

    def test_the_sleep_ends_at_once_for_a_signal_a_parent_a_child_a_screen_and_what_the_timer_says(self):
        found = self.sleeper()
        os.write(found.wake_w, b'x')
        self.assertEqual(found.wait(None, 5, desktop.Watch()), (None, False, 'signal'))
        gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        gone.wait()
        ended = desktop.pidfd(gone.pid) if False else None
        child = subprocess.Popen(['sleep', '0'])
        child.wait()
        self.assertEqual(found.wait(None, 0.01, desktop.Watch()), (None, False, 'time'))
        with mock.patch('select.select', lambda *a: ([], [], [7])):
            self.assertEqual(found.wait(None, 5, desktop.Watch(), screens=[7]), (None, False, 'backlight'))
        with mock.patch.object(desktop.os, 'read', mock.Mock(side_effect=OSError('cancelled'))), mock.patch('select.select', lambda reads, *a: ([found.timer], [], [])):
            self.assertEqual(found.wait(None, 5, desktop.Watch()), (None, False, 'clock'))
        self.assertIsNone(ended)

    def test_a_child_or_the_bar_that_ended_wakes_the_sleep_by_its_own_name(self):
        parent = subprocess.Popen(['sleep', '0.2'])
        self.addCleanup(parent.wait)
        found = self.sleeper(parent=parent.pid)
        self.assertEqual(found.wait(None, 30, desktop.Watch()), (None, False, 'parent'))
        child = subprocess.Popen(['sleep', '0.2'])
        self.addCleanup(child.wait)
        other = self.sleeper()
        self.assertEqual(other.wait(None, 30, desktop.Watch(), children=[desktop.pidfd(child.pid)]), (None, False, 'child'))

    def test_a_socket_that_says_something_or_closes_ends_the_sleep_and_a_file_that_counts_says_files_or_version(self):
        import socket
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        found = self.sleeper()
        right.send(b'monitoradded>>DP-1\n')
        self.assertEqual(found.wait(left, 30, desktop.Watch()), (left, True, 'screen'))
        right.send(b'activewindow>>kitty,t\n')
        self.assertEqual(found.wait(left, 30, desktop.Watch()), (left, False, 'window'))
        right.close()
        self.assertEqual(found.wait(left, 30, desktop.Watch()), (None, False, 'screen'))
        (self.folder / 'a.json').write_text('x')
        self.assertEqual(found.wait(None, 30, desktop.Watch()), (None, False, 'files'))

    def slice_of(self, found, seconds, **options):
        """The time the sleep gives to its select, and nothing else: the select is replaced by one that ends the sleep."""
        class Seen(Exception):
            pass

        def select(reads, w, x, timeout):
            raise Seen(timeout)
        with mock.patch('select.select', select):
            try:
                found.wait(None, seconds, desktop.Watch(), **options)
            except Seen as seen:
                return seen.args[0]

    def test_without_inotify_the_files_are_compared_every_half_second_and_a_change_is_said_at_once(self):
        found = self.sleeper()
        found.fd = None
        self.assertEqual(self.slice_of(found, 30, check=lambda: False), .5)
        self.assertAlmostEqual(self.slice_of(found, 0.25, check=lambda: False), 0.25, delta=0.01, msg='never longer than what is left')
        self.assertEqual(found.wait(None, 30, desktop.Watch(), check=lambda: True), (None, False, 'files'))
        self.assertLess(self.slice_of(found, 30), 30.0 + 0.01)
        self.assertGreater(self.slice_of(found, 30), 29.0, 'with a timer the sleep lasts until it is due')
        found.timer = None
        self.assertEqual(self.slice_of(found, 100), 60, 'without a timer a suspend is noticed within a minute')
        self.assertLess(self.slice_of(found, 20), 20.01)

    def test_the_next_wait_is_the_first_one_due_and_never_below_fifty_milliseconds(self):
        self.assertEqual(desktop.next_wait(a=5.0, b=None, c=2.5), 2.5)
        self.assertEqual(desktop.next_wait(a=0.0), .05)

    def test_the_backlights_that_tell_their_level_are_opened_and_the_others_left_alone(self):
        folder = self.tmp / 'backlight'
        for name, file in (('intel_backlight', True), ('appletb_backlight', True), ('ddcci5', True), ('ddcci', True), ('nofile', False)):
            (folder / name).mkdir(parents=True)
            if file:
                (folder / name / 'actual_brightness').write_text('5\n')
        (folder / 'ddcci5' / 'actual_brightness').write_text('5\n')
        with mock.patch.object(sunshift, 'BACKLIGHT', folder):
            files = desktop.backlight_files()
        self.assertEqual(sorted(Path(f.name).parent.name for f in files), ['intel_backlight'])
        self.assertTrue(all(isinstance(f, io.FileIO) for f in files), 'read as they are, not through a buffer')
        for f in files:
            f.close()
        with mock.patch.object(sunshift, 'BACKLIGHT', self.tmp / 'nothing'):
            self.assertEqual(desktop.backlight_files(), [])


class ProgramGaps(TempCase):
    def setUp(self):
        super().setUp()
        self.env(TZ='Europe/Berlin', XDG_STATE_HOME=str(self.tmp / 'xdg'))
        time.tzset()
        self.addCleanup(time.tzset)

    def test_the_runtime_folder_is_the_sessions_or_the_one_systemd_makes_for_the_user_number(self):
        self.assertEqual(sunshift.runtime_dir(dict(XDG_RUNTIME_DIR='/run/user/7')), Path('/run/user/7/sunshift'))
        users = self.tmp / 'users'
        (users / str(os.getuid())).mkdir(parents=True)
        self.assertEqual(sunshift.runtime_dir({}, users), users / str(os.getuid()) / 'sunshift')
        with mock.patch.object(os, 'getuid', mock.Mock(side_effect=[os.getuid(), os.getuid() + 1])):
            self.assertEqual(sunshift.runtime_dir({}, users), sunshift.STATE, 'a folder of another user is not used')
        self.assertEqual(sunshift.runtime_dir({}, self.tmp / 'none'), sunshift.STATE)
        own = Path('/run/user') / str(os.getuid())
        expected = own / 'sunshift' if own.is_dir() and own.stat().st_uid == os.getuid() else sunshift.STATE
        self.assertEqual(sunshift.runtime_dir({}), expected)

    def test_a_settings_file_that_cannot_be_read_is_named_with_its_reason(self):
        (sunshift.CONFIG / 'config.json').mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, r'^Cannot read .*config\.json \(Is a directory\)\. Fix or remove it first\.$'):
            sunshift.read_config()

    def test_a_pause_that_was_written_down_as_over_is_not_a_pause(self):
        self.assertIs(sunshift.paused(dict(until=-1, ended=True), 5.0), False)
        self.assertIs(sunshift.paused(dict(until=-1), 5.0), True)
        self.assertIs(sunshift.paused(dict(until=5.0), 5.0), False)
        self.assertIs(sunshift.paused(dict(until=5.5), 5.0), True)

    def test_a_place_with_no_sunset_that_day_follows_fixed_times_and_says_so(self):
        c = sunshift.validate(dict(mode='solar', location=dict(name='Longyearbyen', latitude=78.22, longitude=15.65, timezone='Europe/Oslo')))
        self.assertIs(sunshift.dated_schedule(c, dt.date(2026, 6, 21))['fallback'], True)
        self.assertIs(sunshift.dated_schedule(c, dt.date(2026, 3, 20))['fallback'], False)

    def test_the_brightness_keys_step_five_percent_within_forty_to_hundred_and_a_broken_value_counts_as_full(self):
        for saved_level, direction, expected in ((40, 'up', 45), (40, 'down', 40), (45, 'down', 40), (100, 'up', 100), (100, 'down', 95), (101, 'down', 95),
                                                  (39, 'down', 95), ('x', 'down', 95), (73, 'up', 75), (73, 'down', 70)):
            with self.subTest(level=saved_level, direction=direction):
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(sunshift.DEFAULT, brightness=saved_level))
                with mock.patch.object(shutil, 'which', lambda name: None):
                    self.assertEqual(sunshift.step_brightness(direction)['brightness'], expected)
        with self.assertRaisesRegex(ValueError, r'^Use: sunshift brightness up\|down$'):
            sunshift.step_brightness('sideways')

    def test_the_brightness_key_shows_its_level_in_the_osd_and_leaves_the_output_to_it(self):
        calls = []
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(sunshift.DEFAULT, brightness=80))
        with mock.patch.object(shutil, 'which', lambda name: '/bin/osd'), mock.patch('subprocess.run', lambda *a, **k: calls.append((a, k))):
            sunshift.step_brightness('up')
        self.assertEqual(calls[0][0][0], ['/bin/osd', '-i', sunshift.MOON, '-p', '85'])
        self.assertIs(calls[0][1]['capture_output'], True)

    def test_a_screen_that_comes_back_to_where_it_stood_is_no_turning_up_within_half_a_percent_and_half_an_hour(self):
        for level, up in ((80.5, False), (80.6, True), (30.0, False)):
            with self.subTest(level=level):
                dips = {'a': (80.0, 1000.0)}
                self.assertIs(sunshift.turned_up({'a': 30.0}, {'a': level}, dips, 1000.0), up)
        later = 1000.0 + sunshift.RESTORE_WITHIN + 1
        for level, up, kept in ((79.5, False, True), (79.4, True, False), (80.5, False, True), (80.6, True, False)):
            with self.subTest(late=level):
                dips = {'a': (80.0, 1000.0)}
                self.assertIs(sunshift.turned_up({'a': 30.0}, {'a': level}, dips, later), up)
                self.assertEqual('a' in dips, kept)
        self.assertIs(sunshift.turned_up({'a': 30.0}, {'a': 50.0}, {}, 1000.0), False)
        self.assertIs(sunshift.turned_up({'a': 30.0}, {'a': 50.5}, {}, 1000.0), True)

    def test_saved_dips_are_two_numbers_with_a_level_from_nothing_to_full_and_are_written_to_a_tenth(self):
        for entry, valid in (([0, 5], True), ([100, 5], True), ([100.5, 5], False), ([-0.5, 5], False), ([50], False), (['5', 5], False), ([50, float('nan')], False)):
            with self.subTest(entry=entry):
                (sunshift.STATE).mkdir(parents=True, exist_ok=True)
                (sunshift.STATE / sunshift.DIMMER).write_text(json.dumps(dict(a=entry), allow_nan=True))
                self.assertEqual(sunshift.read_dimmer() is not None, valid)
        self.assertTrue(sunshift.save_dips(dict(a=(80.04, 50.0)), 1000.0, 5000.0))
        self.assertEqual(json.loads((sunshift.STATE / sunshift.DIMMER).read_text()), dict(a=[80.0, 4050.0]))
        self.assertTrue(sunshift.save_dips(dict(a=(80.06, 50.06)), 1000.0, 5000.0))
        self.assertEqual(json.loads((sunshift.STATE / sunshift.DIMMER).read_text()), dict(a=[80.1, 4050.1]))

    def test_the_slider_is_set_back_only_when_it_is_not_at_full_already(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(sunshift.DEFAULT, brightness=100))
        with mock.patch.object(sunshift, 'atomic_json') as write:
            sunshift.slider_full(sunshift.config_stamp())
        write.assert_not_called()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(sunshift.DEFAULT, brightness=60))
        sunshift.slider_full(sunshift.config_stamp())
        self.assertEqual(sunshift.load_config()['brightness'], 100)

    def test_the_brightness_key_at_full_brightness_asks_the_daemon_to_end_the_dimming_from_99_and_a_half(self):
        folder = self.tmp / 'backlight'
        (folder / 'intel_backlight').mkdir(parents=True)
        (folder / 'intel_backlight/max_brightness').write_text('1000\n')
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
        for value, asked in (('995', True), ('994', False)):
            with self.subTest(value=value):
                (folder / 'intel_backlight/brightness').write_text(value)
                (sunshift.RUNTIME / sunshift.UNDIM_REQUEST).unlink(missing_ok=True)
                with mock.patch.object(sunshift, 'BACKLIGHT', folder), mock.patch.object(sunshift, 'focused_monitor', lambda: None), mock.patch.object(sunshift, 'panel_device', lambda: None):
                    sunshift.brightness_key()
                self.assertEqual((sunshift.RUNTIME / sunshift.UNDIM_REQUEST).exists(), asked)

    def test_a_request_to_end_the_dimming_is_used_up_and_answers_false_when_it_does_not_apply(self):
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
        self.assertIs(sunshift.undim_on_request(), False)
        sunshift.atomic_json(sunshift.RUNTIME / sunshift.UNDIM_REQUEST, dict(config='old stamp'))
        self.assertIs(sunshift.undim_on_request(), False)
        self.assertFalse((sunshift.RUNTIME / sunshift.UNDIM_REQUEST).exists())

    def test_the_colour_service_that_says_nothing_is_named_in_words_and_a_stopped_service_has_an_error_or_none(self):
        with mock.patch('subprocess.run', lambda *a, **k: subprocess.CompletedProcess(a[0], 1, '', '')):
            with self.assertRaisesRegex(RuntimeError, '^Cannot reach the color service.$'):
                sunshift.ipc('temperature')
        with mock.patch('subprocess.run', lambda *a, **k: subprocess.CompletedProcess(a[0], 0, '4500\n', '')):
            self.assertEqual(sunshift.ipc('temperature'), '4500')
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
        for error, said in (('', None), ('broken', 'broken'), (5, None), (None, None)):
            sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(stopped=True, error=error))
            self.assertEqual(sunshift.snapshot(), dict(stopped=True, error=said))


class DaemonWithBrokenSettings(TempCase):
    """The daemon's round when the schedule cannot be worked out: a pause that was really set still sets the screen neutral."""
    Stop = test_sunshift.DaemonPreview.Stop
    run_daemon = test_sunshift.DaemonPreview.run_daemon

    def test_a_pause_keeps_the_screen_neutral_and_bright_while_the_settings_are_broken_and_is_set_again_in_time(self):
        mono = [1000.]
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])
        noon = dt.datetime(2026, 6, 1, 12, 0).timestamp()

        def broken(clock):
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(night='warm'))
            sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=noon + 7200))

        def second(clock):
            clock[0] += 1
            mono[0] += 1

        def long_after(clock):
            clock[0] += 1
            mono[0] += sunshift.REASSERT_EVERY

        sends = []

        def sets():
            return [args for args in self.sent if args not in (('temperature',), ('identity', 'get'), ('gamma',))]

        def mark(clock):
            sends.append(len(sets()))
            second(clock)
        rounds = self.run_daemon([mark, mark, long_after, mark, mark], prepare=broken)
        first = rounds[0][0]
        self.assertIn('night', first['error'])
        self.assertEqual((first['temperature'], first['sent'], first['target'], first['brightness'], first['brightness_by'], first['paused'], first['until']),
                         (6500, 6500, 6500, 100, 'pause', True, noon + 7200))
        self.assertEqual((first['app'], first['profile'], first['preview']), (None, None, None))
        self.assertEqual(sets()[:3], [('temperature', 6500), ('identity',), ('gamma', 100)])
        self.assertEqual(sends, [3, 3, 6, 6], 'nothing is sent again before the time is up, and the neutral colour is set again after it')
        self.assertEqual(sets()[3:6], [('temperature', 6500), ('identity',), ('gamma', 100)])


class DaemonFollowsTheUser(TempCase):
    Stop = test_sunshift.DaemonPreview.Stop
    run_daemon = test_sunshift.DaemonPreview.run_daemon

    def setUp(self):
        super().setUp()
        self.env(TZ='Europe/Berlin')
        time.tzset()
        self.addCleanup(time.tzset)
        mono = [1000.]
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])
        self.mono = mono

    def second(self, clock):
        clock[0] += 1
        self.mono[0] += 1

    def settings(self, **changes):
        def step(clock):
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', test_sunshift.config(morning='07:00', evening='20:00', **changes))
            self.second(clock)
        return step

    def test_a_slider_that_moved_is_followed_at_once_and_one_that_stands_is_not(self):
        rounds = self.run_daemon([self.second, self.second, self.settings(brightness=70), self.second, self.second])
        waits = [seconds for _, seconds in rounds]
        self.assertNotIn(.1, waits[:3], 'nothing moved in the first rounds')
        self.assertEqual(waits[3], .1, 'the round after the move follows it at once')

    def test_a_brightness_set_in_the_late_stage_is_noted_and_one_set_with_the_late_stage_itself_is_not(self):
        late = dict(bedtime=True, bedtime_start='22:00', bedtime_night=2700, bedtime_brightness=60)

        def at_night(clock):
            clock[0] = dt.datetime(2026, 6, 1, 23, 30).timestamp()
        note = sunshift.STATE / sunshift.LATE_BRIGHTNESS
        self.run_daemon([self.second, self.settings(brightness=80, **late), self.second], prepare=at_night, **late)
        self.assertTrue(note.exists(), 'the late stage had begun: the new brightness counts until the morning')
        note.unlink()
        self.run_daemon([self.second, self.settings(brightness=80, bedtime=False), self.second], prepare=at_night, **late)
        self.assertFalse(note.exists(), 'the late stage was switched off at the same time')
        self.run_daemon([self.second, self.second, self.second], prepare=at_night, **late)
        self.assertFalse(note.exists(), 'nothing was moved')

    def test_a_start_that_resumes_forgets_a_quit_from_before_and_a_plain_start_after_a_quit_does_nothing(self):
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(loop, 'keep_schedule') as keep:
            sunshift.daemon(resume=True)
            keep.assert_called_once()
            keep.reset_mock()
            (sunshift.RUNTIME / sunshift.QUIT).write_text('')
            sunshift.daemon()
            keep.assert_not_called()
            sunshift.daemon(resume=True)
            keep.assert_called_once()
        self.assertFalse((sunshift.RUNTIME / sunshift.QUIT).exists())


class CommandGaps(TempCase):
    def setUp(self):
        super().setUp()
        self.env(XDG_STATE_HOME=str(self.tmp / 'xdg'), TZ='UTC')
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)

    def answered(self, work):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                work()
                code = 0
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue()

    def test_the_wifi_switch_and_the_osm_switch_read_as_false_when_the_settings_cannot_be_read(self):
        (sunshift.CONFIG).mkdir(parents=True, exist_ok=True)
        (sunshift.CONFIG / 'config.json').write_text('not json')
        self.assertIs(sunshift.wifi_allowed(), False)
        self.assertIs(sunshift.relocate_allowed(), False)
        self.assertIs(sunshift.osm_search(), False)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(sunshift.DEFAULT, auto_locate=True, mode='solar', osm_search=True))
        self.assertIs(sunshift.wifi_allowed(), True)
        self.assertIs(sunshift.relocate_allowed(), True)
        self.assertIs(sunshift.osm_search(), True)

    def test_a_wifi_lookup_notes_its_time_or_its_error_in_the_state_folder(self):
        place = dict(name='x')
        with mock.patch.object(solar, 'locate_wifi', lambda **k: place), mock.patch.object(sunshift.time, 'time', lambda: 1234.5):
            self.assertEqual(sunshift.wifi_location(), place)
        self.assertEqual(json.loads((sunshift.STATE / 'locate.json').read_text()), dict(time=1234.5, error=None))
        with mock.patch.object(solar, 'locate_wifi', mock.Mock(side_effect=ValueError('no networks'))), mock.patch.object(sunshift.time, 'time', lambda: 99.0):
            with self.assertRaisesRegex(ValueError, '^no networks$'):
                sunshift.wifi_location()
        self.assertEqual(json.loads((sunshift.STATE / 'locate.json').read_text()), dict(time=99.0, error='no networks'))
        with mock.patch.object(solar, 'locate_wifi', mock.Mock(side_effect=ValueError(solar.WIFI_OFF))):
            with self.assertRaises(sunshift.Resting):
                sunshift.wifi_location(resting=lambda: True)
        shutil.rmtree(sunshift.STATE)
        with mock.patch.object(solar, 'locate_wifi', lambda **k: place), mock.patch.object(sunshift.STATE.__class__, 'mkdir', lambda *a, **k: None):
            with self.assertRaisesRegex(ValueError, '^Sunshift was removed meanwhile, so nothing was saved.$'):
                sunshift.wifi_location()

    def test_a_panel_command_prints_json_with_ok_and_a_failure_with_its_words_and_the_exit_code_one(self):
        code, out = self.answered(lambda: sunshift.answer(lambda: dict(note='Done · ä', value=3)))
        self.assertEqual((code, json.loads(out)), (0, dict(ok=True, note='Done · ä', value=3)))
        self.assertIn('ä', out, 'not escaped')
        code, out = self.answered(lambda: sunshift.answer(lambda: dict(value=float('inf'))))
        self.assertEqual((code, json.loads(out)), (1, dict(ok=False, error='Unexpected answer (ArithmeticError). Try again.')))
        for error, words in ((KeyError('k'), 'Unexpected answer (KeyError). Try again.'), (ValueError(''), 'Unexpected answer (ValueError). Try again.'),
                             (ValueError('Choose a location first.'), 'Choose a location first.'), (OSError('down'), 'down'), (TypeError('odd'), 'odd')):
            with self.subTest(error=error):
                code, out = self.answered(lambda error=error: sunshift.answer(mock.Mock(side_effect=error)))
                self.assertEqual((code, json.loads(out)), (1, dict(ok=False, error=words)))
        code, out = self.answered(lambda: sunshift.answer(mock.Mock(side_effect=solar.PlaceListError('unreadable list'))))
        self.assertEqual(json.loads(out), dict(ok=False, error='unreadable list', unreadable=True))
        self.assertEqual(sunshift.said(ValueError('x')), 'sunshift: x')

    def test_the_quit_waits_until_the_daemon_is_gone_and_gives_up_at_the_end_of_its_patience(self):
        times = iter([0.0, 5.0, 10.0])
        naps = []
        with mock.patch.object(sunshift, 'daemon_runs', lambda: True), mock.patch.object(sunshift.time, 'monotonic', lambda: next(times)), \
                mock.patch.object(sunshift.time, 'sleep', naps.append), mock.patch.object(sunshift, 'end_preview'):
            with self.assertRaisesRegex(ValueError, '^Sunshift did not stop in time, so it stays on.$'):
                sunshift.quit_sunshift(10)
        self.assertEqual(naps, [.1])
        self.assertFalse((sunshift.RUNTIME / sunshift.QUIT).exists(), 'the mark does not stay behind')

    def test_a_daemon_that_said_it_stopped_after_the_quit_was_asked_leaves_its_own_status(self):
        asked = 1000.0
        with mock.patch.object(sunshift, 'daemon_runs', lambda: False), mock.patch.object(sunshift, 'end_preview'), mock.patch.object(sunshift.time, 'time', lambda: asked):
            for updated, calls in ((asked, 0), (asked + 1, 0), (asked - 1, 1)):
                with self.subTest(updated=updated), mock.patch.object(sunshift, 'restart_colors', mock.Mock(return_value=True)) as restart, mock.patch.object(sunshift, 'ipc'):
                    sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(stopped=True, updated=updated, error=None))
                    self.assertEqual(sunshift.quit_sunshift(), {})
                    self.assertEqual(restart.call_count, calls)

    def test_the_night_light_key_starts_sunshift_when_it_is_off_and_the_screen_is_warm_and_asks_the_daemon_otherwise(self):
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(stopped=True))
        for seen, start in ((5999, True), (6000, False), (None, False)):
            with self.subTest(seen=seen), mock.patch.object(sunshift, 'screen_temperature', lambda seen=seen: seen):
                self.assertEqual(sunshift.nightlight_refresh(), dict(start=start))
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=time.time()))
        self.assertEqual(sunshift.nightlight_refresh(), dict(start=False))
        self.assertTrue((sunshift.RUNTIME / sunshift.TOGGLE_REQUEST).exists())

    def test_the_panel_is_opened_through_the_shell_and_then_through_its_own_target(self):
        runs = []

        def run(command, **options):
            runs.append((command, options.get('timeout')))
            return subprocess.CompletedProcess(command, 0 if len(runs) == 2 else 1, 'ok\n' if len(runs) == 1 else '', '')
        with mock.patch('subprocess.run', run), self.assertRaises(SystemExit) as stop:
            sunshift.open_panel()
        self.assertEqual(stop.exception.code, 0)
        self.assertEqual(runs, [(['omarchy-shell', 'shell', 'summon', 'passport0819.sunshift', ''], 5), (['omarchy-shell', 'sunshift', 'open'], 10)])


class SolarMore(TempCase):
    def test_a_postal_code_with_a_comma_is_read_by_its_words_and_a_typed_text_is_sent_with_single_spaces(self):
        self.assertIs(solar.is_postal('Wien,1010'), False)
        self.assertIs(solar.is_postal('1010,1020'), True)
        seen = []

        def search(query, country, postal, wait=True):
            seen.append(query)
            return [], True
        with mock.patch.object(solar, '_offline_search', search), mock.patch.object(solar, 'system_country', lambda: 'AT'):
            solar.suggest_locations(' a   b ')
        self.assertEqual(seen, ['a b'])

    def test_an_answer_is_read_by_what_has_arrived_when_the_response_can_say_so(self):
        class Both:
            def read1(self, size):
                return b'arrived'

            def read(self, size):
                return b''
        self.assertEqual(solar._read_within(Both(), 5, time.monotonic() + 100)[:7], b'arrived')

    def test_the_turn_for_the_next_request_waits_in_the_users_own_state_folder_and_for_a_lock_that_is_held(self):
        import fcntl
        self.env(XDG_STATE_HOME='')
        home = self.tmp / 'home'
        with mock.patch.dict(os.environ), mock.patch.object(Path, 'home', lambda: home):
            os.environ.pop('XDG_STATE_HOME', None)
            solar._polite_wait(None).close()
            solar._polite_wait(None).close()  # a folder that is there already is no mistake
        self.assertTrue((home / '.local/state/sunshift/nominatim.lock').exists())
        root = self.tmp / 'root'
        root.mkdir()
        holder = open(root / 'nominatim.lock', 'a+')
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)

        def release(seconds):
            fcntl.flock(holder, fcntl.LOCK_UN)
        naps = []
        with mock.patch.object(solar.time, 'sleep', lambda s: (naps.append(s), release(s))):
            solar._polite_wait(root, None).close()
        self.assertEqual(naps, [.05])

    def test_the_wait_between_requests_is_what_is_left_of_1_1_seconds_and_nothing_for_a_clock_that_was_set_back(self):
        root = self.tmp / 'root'
        root.mkdir()
        for content, now, naps in (('soon', 0.5, [0.6]), ('', 0.5, [0.6]), ('1000.5', 1000.0, []), ('1000.0', 1000.1, [1.0])):
            with self.subTest(content=content, now=now):
                (root / 'nominatim.lock').write_text(content)
                slept = []
                with mock.patch.object(solar.time, 'time', lambda now=now: now), mock.patch.object(solar.time, 'sleep', slept.append):
                    solar._polite_wait(root).close()
                self.assertEqual([round(s, 3) for s in slept], naps)

    def test_the_zone_of_a_place_without_the_place_list_is_the_nearest_one_of_its_country(self):
        with mock.patch.object(places, 'available', lambda: False):
            self.assertEqual(solar._offline_zone('AT', 48.2, 16.4), 'Europe/Vienna')

    def test_a_saved_answer_is_given_back_also_when_it_is_not_kept(self):
        root = self.tmp / 'searches'
        root.mkdir()
        (root / 'search-cache.forgotten').write_text('500.0')
        self.assertEqual(solar._cache(root, 'k', [1], asked=499.0), [1])

    def test_the_search_lock_goes_out_with_the_state_folder_or_the_search_and_is_refused_for_another_folder(self):
        root = self.tmp / 'searches'
        root.mkdir()
        found = root.stat()
        folder = (found.st_dev, found.st_ino)
        with solar._held_search(root, folder):
            on = solar._SEARCH.on
            self.assertIs(on(), True)
            (root / 'online-search.lock').unlink()
            self.assertIs(on(), False, 'the lock file is gone: uninstall.sh removed the folder')
        self.assertIsNone(solar._SEARCH.on)
        self.assertIs(on(), False, 'the search is over')
        with self.assertRaisesRegex(ValueError, '^Sunshift was removed meanwhile, so nothing was searched online.$'):
            with solar._held_search(root, (0, 0)):
                pass
        (root / 'online-search.lock').unlink(missing_ok=True)
        (root / 'online-search.lock').symlink_to(self.tmp / 'elsewhere')
        with self.assertRaisesRegex(ValueError, r"^The online searches' lock file cannot be opened\.$"):
            with solar._held_search(root, folder):
                pass

    def test_a_search_that_is_not_online_makes_no_folder_and_needs_none(self):
        root = self.tmp / 'not-made'
        with mock.patch.object(solar, 'system_country', lambda: 'AT'), mock.patch.object(solar, '_offline_search', lambda *a, **k: ([], True)):
            self.assertEqual(solar.find_locations('Wien', root), ([], False))
            self.assertEqual(solar.find_locations('Wien', None, online=False), ([], False))
        self.assertFalse(root.exists())

    def search_online(self, nominatim, meteo, osm_allowed=None, **options):
        root = self.tmp / 'searches'
        root.mkdir(exist_ok=True)
        with mock.patch.object(solar, 'system_country', lambda: 'AT'), mock.patch.object(solar, '_offline_search', lambda *a, **k: ([], True)), \
                mock.patch.object(solar, '_nominatim', nominatim), mock.patch.object(solar, '_open_meteo', meteo):
            return root, solar.find_locations('Wien', root, online=True, osm=True, osm_allowed=osm_allowed, **options)

    def test_openstreetmap_switched_off_meanwhile_is_not_a_service_that_is_down_and_what_openmeteo_found_is_not_kept(self):
        place = dict(name='Wien', latitude=48.2, longitude=16.4, timezone='Europe/Vienna', country='AT')

        def down(*a, **k):
            raise OSError('down')
        root, (found, online) = self.search_online(down, lambda *a, **k: [place], osm_allowed=lambda: False)
        self.assertEqual((found, online), ([solar.validate_location(place)], True))
        self.assertFalse((root / 'search-cache.json').exists(), 'the answer of one service is not kept as the answer of both')
        root, (found, online) = self.search_online(lambda *a, **k: [], lambda *a, **k: [], osm_allowed=lambda: False)
        self.assertEqual((found, online), ([], True), 'a service that was switched off is no failure')
        with self.assertRaisesRegex(ValueError, '^Location search is unavailable. Check your connection and try again. Your saved location is unchanged.$'):
            self.search_online(down, down, osm_allowed=lambda: True)

    def test_a_search_that_failed_is_said_to_have_taken_too_long_only_in_the_last_half_second(self):
        def down(*a, **k):
            raise OSError('down')
        for left, words in ((0.4, 'Location search took too long. Check your connection and try again. Your saved location is unchanged.'),
                            (1.0, 'Location search is unavailable. Check your connection and try again. Your saved location is unchanged.')):
            deadline = 100.0 + solar.SEARCH_SECONDS
            readings = iter([100.0, deadline - left])
            with self.subTest(left=left), mock.patch.object(solar.time, 'monotonic', lambda readings=readings: next(readings, deadline - left)):
                with self.assertRaisesRegex(ValueError, f'^{words}$'):
                    self.search_online(down, down)

    def test_a_postal_code_is_asked_in_the_home_country_first_and_nowhere_after_the_folder_was_replaced(self):
        root = self.tmp / 'searches'
        root.mkdir()
        calls = []

        def nominatim(query, country, *a, **k):
            calls.append(country)
            if len(calls) == 1:
                shutil.rmtree(root)
                root.mkdir()  # a folder of the same name, made anew: another one
            return []
        with mock.patch.object(solar, 'system_country', lambda: 'AT'), mock.patch.object(solar, '_offline_search', lambda *a, **k: ([], True)), \
                mock.patch.object(solar, '_nominatim', nominatim), mock.patch.object(solar, '_open_meteo', lambda *a, **k: []):
            with self.assertRaisesRegex(ValueError, '^Sunshift was removed meanwhile, so nothing was searched online.$'):
                solar.find_locations('1010', root, online=True, osm=True)
        self.assertEqual(calls, ['AT'], 'nothing more is asked of the network once the folder was replaced')

    def test_a_name_is_looked_up_by_its_addresses_with_the_internet_family_left_open(self):
        import socket
        seen = []

        def lookup(host, port, family, kind):
            seen.append((host, port, family, kind))
            return []
        with mock.patch.object(socket, 'getaddrinfo', lookup):
            with self.assertRaisesRegex(OSError, '^Cannot resolve example.test$'):
                solar._connect_ipv4_first(('example.test', 443))
        self.assertEqual(seen, [('example.test', 443, 0, socket.SOCK_STREAM)])

    def test_a_connection_asks_its_gate_before_it_connects_and_before_it_sends(self):
        import http.client
        handler = next(h for h in solar._build_opener().handlers if type(h).__name__ == 'HTTPSHandler')
        classes = []
        with mock.patch.object(type(handler), 'do_open', lambda self, cls, req, **k: classes.append(cls)):
            handler.https_open(mock.Mock())
        connection_class = classes[0]
        sock = mock.Mock()

        def connect(self):
            self.sock = sock
        sent = []
        with mock.patch.object(http.client.HTTPSConnection, 'connect', connect), mock.patch.object(http.client.HTTPSConnection, 'send', lambda self, data: sent.append(data)):
            link = connection_class('example.test')
            solar._REQUEST.gate = None
            link.connect()
            link.send(b'plain')
            self.assertEqual(sent, [b'plain'], 'without a gate it just sends')
            gate = solar._Gate(time.monotonic() + 100, None)
            solar._REQUEST.gate = gate
            try:
                link = connection_class('example.test')
                link.connect()
                self.assertEqual(gate.socks, [sock])
                link.send(b'typed text')
                self.assertEqual(sent[-1], b'typed text')
                fresh = connection_class('example.test')
                fresh.send(b'no socket yet')
                self.assertIs(fresh.sock, sock, 'it connects first when it has not')
                gate.closed = True
                with self.assertRaises(solar._NotSent):
                    connection_class('example.test').connect()
                with self.assertRaises(solar._NotSent):
                    link.send(b'late')
                self.assertNotIn(b'late', sent)
            finally:
                solar._REQUEST.gate = None

    def test_the_place_of_omarchys_weather_is_kept_to_two_decimals_and_a_town_zone_is_asked_without_waiting(self):
        self.env(XDG_STATE_HOME=str(self.tmp / 'xdg'))
        weather = self.tmp / 'xdg/omarchy/settings/weather.json'
        weather.parent.mkdir(parents=True)
        weather.write_text(json.dumps(dict(name='Wien', latitude=48.20821, longitude=16.37381)))
        with mock.patch.object(solar, 'place_zone', lambda lat, lng: 'Europe/Vienna'):
            found = solar.weather_suggestion()
        self.assertEqual((found['latitude'], found['longitude']), (48.21, 16.37))
        waits = []
        with mock.patch.object(places, 'available', lambda: True), mock.patch.object(places, 'index_path', lambda: weather), \
                mock.patch.object(places, 'connect', lambda wait=True: waits.append(wait)):
            self.assertIsNone(solar._place_near(1.0, 2.0, build=False))
        self.assertEqual(waits, [False])


class DaemonScreenCame(TempCase):
    """A screen that came (back) is bound again two seconds later: the colour is sent anew, once, and not before."""
    Stop = test_sunshift.DaemonPreview.Stop
    run_daemon = test_sunshift.DaemonPreview.run_daemon

    def run_rounds(self, added_in_round):
        mono = [1000.]
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])

        def step(clock):
            clock[0] += 1
            mono[0] += 1
        count = []
        real = test_sunshift.sleeping

        def adding(wait):
            def waiting(sock, seconds, watch, check=None):
                count.append(1)
                found = wait(sock, seconds, watch, check)
                return (found[0], len(count) == added_in_round)
            return real(waiting)
        restarted = []
        with mock.patch.object(test_sunshift, 'sleeping', adding):
            rounds = self.run_daemon([step] * 6)
        return rounds, self.sent, restarted

    def temperatures(self, sent):
        return [a for a in sent if a and a[0] == 'temperature' and len(a) > 1]

    def test_the_colour_is_sent_again_after_a_screen_came(self):
        _, sent, _ = self.run_rounds(1)
        self.assertEqual(self.temperatures(sent), [('temperature', 6500)] * 2)

    def test_the_colour_is_sent_once_when_no_screen_came(self):
        _, sent, _ = self.run_rounds(0)
        self.assertEqual(self.temperatures(sent), [('temperature', 6500)])


class LimitsOfTheSettings(TempCase):
    """The edge of every range the settings check: the edge itself is allowed, one step further is refused."""

    def refused(self, **changes):
        with self.assertRaises(ValueError):
            sunshift.validate(changes)

    def test_coordinates_may_reach_their_edges_and_not_pass_them(self):
        place = dict(name='Edge', latitude=0, longitude=0, timezone='UTC')
        for key, edge in (('latitude', 90), ('longitude', 180)):
            for value in (edge, -edge, float(edge)):
                self.assertEqual(solar.validate_location(place | {key: value})[key], value)
            for value in (edge + 1, -edge - 1, edge + .01):
                with self.assertRaisesRegex(ValueError, '^Invalid location coordinates.$'):
                    solar.validate_location(place | {key: value})

    def test_colour_temperatures_brightness_and_the_list_of_apps_end_where_they_are_said_to(self):
        self.assertEqual(sunshift.validate(dict(day=6500, night=6500))['day'], 6500)
        self.assertEqual(sunshift.validate(dict(bedtime_night=6500, night=2700))['bedtime_night'], 6500)
        self.refused(day=6501)
        self.refused(night=6501, day=6500)
        self.refused(bedtime_night=6501)
        self.assertEqual(sunshift.validate(dict(brightness=100))['brightness'], 100)
        self.assertEqual(sunshift.validate(dict(brightness=40))['brightness'], 40)
        self.refused(brightness=101)
        self.refused(brightness=39)
        self.assertEqual(len(sunshift.validate(dict(pause_apps=[f'a{i}' for i in range(50)]))['pause_apps']), 50)
        self.refused(pause_apps=[f'a{i}' for i in range(51)])
        self.assertEqual(len(sunshift.validate(dict(pause_apps=['x' * 120]))['pause_apps'][0]), 120)
        self.refused(pause_apps=['x' * 121])
        self.assertEqual(sunshift.validate(dict(pause_apps=['x']))['pause_apps'], ['x'])
        self.refused(pause_apps=[''])
        self.refused(pause_apps=['  '])

    def test_two_times_must_be_a_transition_apart_counted_in_minutes_of_the_day(self):
        self.assertEqual(sunshift.minutes('07:30'), 450)
        self.assertEqual(sunshift.minutes('00:59'), 59)
        self.assertEqual(sunshift.validate(dict(morning='07:30', evening='08:30', transition=60))['evening'], '08:30')
        self.refused(morning='07:30', evening='08:29', transition=60)
        self.refused(morning='07:30', evening='08:10', transition=60)
        self.assertEqual(sunshift.validate(dict(morning='23:00', evening='07:00', transition=180))['morning'], '23:00')
        self.refused(morning='23:00', evening='01:59', transition=180)
        self.assertEqual(sunshift.validate(dict(morning='23:00', evening='02:00', transition=180))['evening'], '02:00')


class RelocateEnds(TempCase):
    def setUp(self):
        super().setUp()
        self.env(XDG_STATE_HOME=str(self.tmp / 'xdg'), TZ='UTC')
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        home = dict(name='Graz', latitude=47.07, longitude=15.44, timezone='Europe/Vienna')
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(sunshift.DEFAULT, auto_locate=True, mode='solar', location=home))

    def test_a_lookup_that_fails_ends_with_exit_code_one_and_notes_the_failure(self):
        with mock.patch.object(sunshift, 'wifi_location', mock.Mock(side_effect=ValueError('no networks'))):
            with self.assertRaises(SystemExit) as stop:
                sunshift.relocate()
        self.assertEqual(stop.exception.code, 1)

    def test_a_place_that_was_found_but_not_taken_over_is_noted_as_a_failed_lookup(self):
        place = dict(name='Wien', latitude=48.2, longitude=16.4, timezone='Europe/Vienna')
        with mock.patch.object(sunshift, 'wifi_location', lambda **k: place), \
                mock.patch.object(sunshift, 'checked_settings', mock.Mock(side_effect=ValueError('does not fit'))):
            with self.assertRaises(SystemExit) as stop:
                sunshift.relocate()
        self.assertEqual(stop.exception.code, 1)
        noted = json.loads((sunshift.STATE / 'locate.json').read_text())
        self.assertEqual(noted['error'], 'does not fit')

    def test_a_repair_that_cannot_be_written_says_why_and_that_nothing_changed(self):
        (sunshift.CONFIG / 'config.json').write_text('broken')
        error = OSError(13, 'Permission denied')
        with mock.patch.object(sunshift, 'atomic_json', mock.Mock(side_effect=error)):
            with self.assertRaisesRegex(ValueError, r'^Cannot repair the settings file \(Permission denied\)\. Nothing was changed\.$'):
                sunshift.repair_config()
        self.assertEqual((sunshift.CONFIG / 'config.json').read_text(), 'broken')
