"""Tests for the holds and the panel's data that a mutation run (tools/mutation.py, L12 of the 2.1 review) found nobody checked:
a limit that was off by one, a file name that other commands lock too, a word the panel shows, a key of the status that must
reach the panel. Each test names the behaviour, not the mutant."""
import datetime as dt
import time
import unittest
from unittest import mock

from common import TempCase, sunshift
import holds  # noqa: E402  (common puts the program's folder on the path)
import panel_data  # noqa: E402

START = 1_800_000_000.0
VIENNA = dict(name='Vienna', latitude=48.21, longitude=16.37, timezone='Europe/Vienna')


def local(*when):
    """A moment as the clock of this computer (TZ of the test) shows it."""
    return dt.datetime(*when).timestamp()


def saved(name='profile.json'):
    return sunshift.read_json(sunshift.STATE / name, {})


class InZone(TempCase):
    ZONE = 'Europe/Berlin'

    def setUp(self):
        super().setUp()
        self.addCleanup(time.tzset)  # runs after the TZ of the test is put back
        self.env(TZ=self.ZONE)
        time.tzset()


class HoldRules(InZone):
    def test_the_next_evening_is_found_when_a_whole_day_comes_twice_on_the_clock(self):
        # Sitka, 1867: the day the territory changed hands the clocks went back a day, so October 18th from 15:30 and
        # October 19th until 15:30 happened twice. The 10:00 of both days lies before this moment on the second pass.
        self.env(TZ='America/Sitka')
        time.tzset()
        now = dt.datetime(1867, 10, 18, 20, 0, fold=1).timestamp()
        config = sunshift.validate(dict(morning='06:00', evening='10:00'))
        self.assertEqual(dt.datetime.fromtimestamp(holds.next_evening(now, config)), dt.datetime(1867, 10, 20, 10, 0))

    def test_a_held_colour_is_accepted_up_to_the_end_of_the_sliders_range(self):
        for kelvin in (sunshift.HOLD['minimum'], sunshift.HOLD['maximum']):
            with self.subTest(kelvin=kelvin):
                self.assertEqual(holds.hold_kelvin(kelvin), kelvin)
        for kelvin in (sunshift.HOLD['minimum'] - sunshift.HOLD['step'], sunshift.HOLD['maximum'] + sunshift.HOLD['step']):
            with self.subTest(kelvin=kelvin), self.assertRaises(ValueError):
                holds.hold_kelvin(kelvin)
        state = sunshift.hold_action(sunshift.HOLD['maximum'], now=START)
        self.assertEqual(state['temperature'], sunshift.HOLD['maximum'])

    def test_a_saved_end_is_a_time_a_clock_can_show_or_minus_one(self):
        for until, valid in ((-2, False), (-1, True), (0, True), (START, True), (32503679999, True), (32503680000, False),
                             (32503680001, False)):
            with self.subTest(until=until):
                self.assertIs(holds.end_stamp(until), valid)

    def test_a_hold_whose_end_is_the_year_3000_is_no_hold(self):
        state = dict(temperature=3300, started=START, until=32503680000)
        self.assertIsNone(holds.active_hold(state, START))
        self.assertEqual(holds.active_hold(state | dict(until=32503679999), START)['until'], 32503679999)

    def test_a_hold_has_a_day_only_with_its_mode_and_a_day_that_is_a_text(self):
        base = dict(temperature=3300, started=START, until=START + 600, day='2026-03-03')
        self.assertIsNone(holds.active_hold(base, START)['day'], 'a day of a hold without a mode is not shown')
        self.assertIsNone(holds.active_hold(base | dict(mode='evening', day=20260303), START)['day'])
        self.assertEqual(holds.active_hold(base | dict(mode='evening'), START)['day'], '2026-03-03')
        self.assertEqual(holds.active_hold(base | dict(mode='tomorrow'), START)['day'], '2026-03-03')

    def test_a_hold_without_a_length_lasts_an_hour(self):
        self.assertEqual(sunshift.hold_action(3300, now=START)['until'], START + 3600)

    def test_a_preview_is_started_and_ended_under_a_lock_file_named_preview_lock(self):
        sunshift.end_preview()
        self.assertTrue((sunshift.RUNTIME / 'preview.lock').is_file())
        self.assertEqual(sorted(p.name for p in sunshift.RUNTIME.glob('*.lock')), ['preview.lock'])

    def test_the_lock_a_pause_that_follows_the_schedule_takes_is_the_one_pause_commands_take(self):
        config = sunshift.validate(dict(morning='07:00', evening='20:00'))
        holds.pause_follows_schedule(local(2026, 3, 3, 9), config)
        self.assertEqual(sorted(p.name for p in sunshift.STATE.glob('*.lock')), ['pause.lock'])

    def test_a_pause_that_has_ended_is_written_down_under_the_lock_pause_commands_take(self):
        sunshift.STATE.mkdir(parents=True)
        holds.end_expired(START)
        self.assertEqual(sorted(p.name for p in sunshift.STATE.glob('*.lock')), ['config.lock', 'pause.lock'])

    def test_a_pause_without_an_end_stays_and_one_ending_a_second_after_the_start_of_the_clock_is_over(self):
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=0))
        holds.end_expired(START)
        self.assertEqual(saved('pause.json'), dict(until=0), 'no end at all is not an end that passed')
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=1))
        holds.end_expired(START)
        self.assertEqual(saved('pause.json'), dict(until=1, ended=True))


class PausesAndProfilesFollowTheSchedule(InZone):
    def setUp(self):
        super().setUp()
        self.old = sunshift.validate(dict(morning='07:00', evening='20:00'))
        self.new = sunshift.validate(dict(morning='06:00', evening='21:00'))

    def test_a_pause_until_tomorrows_evening_follows_the_new_time_of_that_evening(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.old)
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=local(2026, 3, 4, 20), mode='tomorrow', started=local(2026, 3, 3, 8),
                                                                  day='2026-03-04'))
        holds.pause_follows_schedule(local(2026, 3, 3, 9), self.new, self.old)
        self.assertEqual(saved('pause.json')['until'], local(2026, 3, 4, 21))

    def test_a_pause_follows_the_evening_of_the_day_saved_with_it_and_not_the_day_its_end_falls_on(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.old)
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=local(2026, 3, 3, 20), mode='evening', started=local(2026, 3, 3, 8),
                                                                  day='2026-03-04'))
        holds.pause_follows_schedule(local(2026, 3, 3, 9), self.new, self.old)
        self.assertEqual(saved('pause.json')['until'], local(2026, 3, 4, 21))

    def test_a_profile_ends_at_the_morning_of_the_day_it_was_chosen_for_unless_the_computers_clock_moved(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.old)
        sunshift.profile_action('reading', now=local(2026, 3, 3, 22))
        self.assertEqual(saved()['until'], local(2026, 3, 4, 7))
        sunshift.atomic_json(sunshift.STATE / 'profile.json', saved() | dict(day='2026-03-10'))
        holds.profile_follows_morning(local(2026, 3, 3, 23), self.new, self.old)
        self.assertEqual(saved()['until'], local(2026, 3, 4, 6), 'the day saved with it is read only after a change of time zone')
        sunshift.atomic_json(sunshift.STATE / 'profile.json', saved() | dict(day='2026-03-10'))
        holds.profile_follows_morning(local(2026, 3, 3, 23), self.new, self.new, moved=True)
        self.assertEqual(saved()['until'], local(2026, 3, 10, 6))

    def test_a_morning_at_midnight_sharp_is_the_one_of_its_day_and_not_the_next(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.old)
        sunshift.profile_action('reading', now=local(2026, 3, 3, 22))
        midnight = sunshift.validate(dict(morning='00:00', evening='20:00'))
        holds.profile_follows_morning(local(2026, 3, 3, 23), midnight)
        self.assertEqual(saved()['until'], local(2026, 3, 4, 0))

    def solar(self):
        return sunshift.validate(dict(mode='solar', location=VIENNA))

    def test_an_evening_one_second_before_midnight_belongs_to_the_day_before_and_not_to_the_end_it_is_looked_for_on(self):
        config = self.solar()
        zone = sunshift.schedule_zone(config)
        midnight = dt.datetime(2026, 3, 4, tzinfo=zone).timestamp()
        events = [(midnight - 1, 'sunset', None), (midnight + 72000, 'sunset', None)]
        with mock.patch.object(sunshift, 'schedule_events', lambda c, now: events):
            found = holds.planned_evening(config, None, dt.datetime(2026, 3, 4, 20, 0, 7, tzinfo=zone).timestamp())
        self.assertEqual(found, midnight + 72000)

    def test_a_morning_one_second_before_midnight_is_not_the_morning_of_the_day_after_it(self):
        config = self.solar()
        zone = sunshift.schedule_zone(config)
        midnight = dt.datetime(2026, 3, 4, tzinfo=zone).timestamp()
        end = dt.datetime(2026, 3, 4, 7, 0, 3, tzinfo=zone).timestamp()
        sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='reading', until=end, started=midnight - 7200))
        events = [(midnight - 1, 'sunrise', None), (midnight + 9 * 3600, 'sunrise', None)]
        with mock.patch.object(sunshift, 'schedule_events', lambda c, now: events):
            holds.profile_follows_morning(midnight - 3600, config)
        self.assertEqual(saved()['until'], midnight + 9 * 3600)


class PanelWordsAndKeys(TempCase):
    NOW = 1_797_330_645.0  # 2026-12-15 10:30:45 UTC, a Tuesday

    def setUp(self):
        super().setUp()
        self.addCleanup(time.tzset)
        self.env(TZ='UTC')
        time.tzset()
        self.status = sunshift.RUNTIME / 'status.json'

    def data(self, now=None, **status):
        now = self.NOW if now is None else now
        if status:
            sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
            sunshift.atomic_json(self.status, dict(updated=now) | status)
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            return sunshift.panel_data()

    def test_the_weekday_of_a_time_further_ahead_is_said_for_each_day_of_the_week(self):
        self.assertEqual(dt.datetime.fromtimestamp(self.NOW, dt.timezone.utc).strftime('%a'), 'Tue')
        for days, words in ((2, 'Thu'), (3, 'Fri'), (4, 'Sat'), (5, 'Sun'), (6, 'Mon'), (7, 'Tue'), (8, 'Wed')):
            with self.subTest(days=days):
                self.assertEqual(panel_data.until_clock(self.NOW + days * 86400, None, self.NOW), f'{words} 10:30')

    def test_the_end_of_a_pause_reaches_the_panel_as_a_time_and_in_words(self):
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=self.NOW + 1800))
        data = self.data(temperature=3000)
        self.assertEqual((data['paused'], data['until'], data['until_text'], data['remaining']), (True, self.NOW + 1800, 'until 11:00', 1800))
        self.assertEqual(data['status'], 'Paused · until 11:00')

    def test_a_pause_until_the_user_resumes_is_said_so(self):
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1))
        data = self.data()
        self.assertEqual((data['paused'], data['until'], data['until_text'], data['remaining']), (True, -1, 'until you resume', -1))

    def test_without_a_pause_the_panel_has_no_end_and_no_words_for_it(self):
        data = self.data()
        self.assertEqual((data['paused'], data['until'], data['until_text'], data['remaining']), (False, 0, '', 0))

    def test_a_pause_without_an_end_has_the_end_zero_on_a_clock_that_shows_a_time_before_1970(self):
        sunshift.atomic_json(sunshift.STATE / 'pause.json', {})
        data = self.data(now=-100.0)
        self.assertEqual((data['paused'], data['until']), (True, 0))

    def test_what_the_service_says_reaches_the_panel(self):
        data = self.data(temperature=3412, target=2800, app='foot', stopped=False)
        self.assertEqual((data['temperature'], data['target'], data['app'], data['stopped']), (3412, 2800, 'foot', False))

    def test_a_service_that_is_off_is_said_to_be_stopped(self):
        data = self.data(stopped=True)
        self.assertIs(data['stopped'], True)

    def test_an_error_of_the_service_is_the_panels_error_and_its_state_line(self):
        data = self.data(error='The screen could not be changed.', temperature=3000)
        self.assertEqual(data['error'], 'The screen could not be changed.')
        self.assertEqual(data['status'], 'The screen could not be changed.')

    def test_the_error_of_the_last_search_for_the_place_reaches_the_panel_with_its_time(self):
        sunshift.atomic_json(sunshift.STATE / 'locate.json', dict(time=self.NOW - 60, error='Wi-Fi location is unavailable right now.'))
        data = self.data()
        self.assertEqual(data['located'], dict(time=self.NOW - 60, error='Wi-Fi location is unavailable right now.'))

    def test_the_time_of_day_shown_on_the_curve_counts_the_seconds_as_parts_of_a_minute_with_one_decimal(self):
        self.assertEqual(self.data()['now_minute'], 630.8)  # 10 * 60 + 30 + 45 / 60 = 630.75
        self.assertEqual(self.data(now=self.NOW - 45 + 36)['now_minute'], 630.6)  # 630.6

    def test_the_events_of_the_day_are_worked_out_once_for_a_moment_of_that_day_at_noon(self):
        calls = []
        real = sunshift.schedule_events

        def recording(config, now):
            calls.append(now)
            return real(config, now)
        with mock.patch.object(sunshift, 'schedule_events', recording):
            self.data()
        self.assertIn(dt.datetime(2026, 12, 15, 12, 0).timestamp(), calls)


if __name__ == '__main__':
    unittest.main()
