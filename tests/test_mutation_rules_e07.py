"""Tests for the places where two clock readings can be exactly equal (rule E07 of the mutation run, group "e07"): a
sleep that ends in the very moment its deadline is reached, an event or a profile time that is exactly now, a note that
ends exactly now, a wait that is exactly as long as the wait that follows a lookup. A real clock rarely gives equal readings,
but the programs are also run with a clock that a test, a replay or a stepped system clock sets, and each of these tests
says what the user or the files then see. Each test names the behaviour, not the mutant."""
import datetime as dt
import os
import json
import time
from unittest import mock

from common import TempCase, solar, sunshift
import desktop  # noqa: E402  (common puts the program's folder on the path)
import holds  # noqa: E402
import loop  # noqa: E402
import test_mutation_loop  # noqa: E402
import test_sunshift  # noqa: E402

NOW = 1_800_000_000.0


class SleepAndWaits(TempCase):
    def sleeper(self):
        found = desktop.Sleeper({})
        self.addCleanup(found.close)
        if found.fd is not None:
            os.close(found.fd)  # the files cannot be watched: the sleep asks for a change by itself
            found.fd = None
        return found

    def test_a_sleep_whose_time_is_up_does_not_look_for_a_changed_file_once_more(self):
        found = self.sleeper()
        readings = iter([500.0])
        looks = []

        def look():
            looks.append(1)
            return True
        # The first reading starts the sleep, every later one is the moment the sleep is due.
        with mock.patch.object(desktop.S.time, 'monotonic', lambda: next(readings, 510.0)):
            result = found.wait(None, 10.0, desktop.Watch(), check=look)
        self.assertEqual(result, (None, False, 'time'))
        self.assertEqual(looks, [])

    def schedule_wait(self, events):
        with mock.patch.object(desktop, 'schedule_temperature', lambda c, now, events=None: 4000), \
                mock.patch.object(desktop, 'schedule_gamma', lambda c, now, events=None: 100), \
                mock.patch.object(desktop, 'bedtime_starts', lambda *a: []):
            return desktop.schedule_wait({}, NOW, events)

    def test_a_morning_that_begins_in_this_very_moment_is_not_waited_for(self):
        # Nothing coming: the wait is an hour, not the second a wait for "now" would have been.
        self.assertEqual(self.schedule_wait([(NOW, 'sunrise', None)]), 3600.0)
        self.assertEqual(self.schedule_wait([(NOW + .25, 'sunrise', None)]), 1.0)

    def test_the_time_hyprsunset_changes_the_colour_by_itself_is_waited_for_also_where_the_clocks_jumped_to_it(self):
        # A profile time in the hour the clocks skip (02:30 on 28 March 2027 in Berlin) is the moment they jump, 03:00.
        # In that moment it is not ahead any more: the next one is tomorrow's, and not a wait of half a second.
        self.addCleanup(time.tzset)  # registered first, so it runs after the zone is taken back
        self.env(TZ='Europe/Berlin')
        time.tzset()
        jump = desktop.S.wall_stamp(dt.date(2027, 3, 28), 2, 30)
        tomorrow = desktop.S.wall_stamp(dt.date(2027, 3, 29), 2, 30)
        self.assertEqual(dt.datetime.fromtimestamp(jump).strftime('%H:%M'), '03:00')
        self.assertEqual(desktop.profile_wait([150], jump), tomorrow - jump + .5)
        self.assertEqual(desktop.profile_wait([150], jump - 10), 10.5)


class EndsAtThisMoment(TempCase):
    """What is saved with an end that is exactly now."""

    def test_a_profile_file_whose_end_is_this_very_moment_is_over_whatever_else_it_holds(self):
        # A held colour that lacks its Kelvin is damaged while it still runs; once its end has come nothing is lost with it.
        sunshift.STATE.mkdir(parents=True)
        path = sunshift.STATE / 'profile.json'
        for until, problem in ((NOW + 1, True), (NOW, False), (NOW - 1, False)):
            with self.subTest(until=until):
                path.write_text('{"key": "hold", "until": %r}' % until)
                with mock.patch.object(sunshift.time, 'time', lambda: NOW):
                    self.assertEqual(holds.profile_problem() is not None, problem)

    def test_a_pause_that_ends_in_this_very_moment_is_written_down_as_over(self):
        sunshift.STATE.mkdir(parents=True)
        path = sunshift.STATE / 'pause.json'
        for until, ended in ((NOW + 1, False), (NOW, True), (NOW - 1, True)):
            with self.subTest(until=until):
                sunshift.atomic_json(path, dict(until=until))
                holds.end_expired(NOW)
                self.assertEqual(sunshift.read_json(path, {}).get('ended') is True, ended)

    def test_a_profile_that_ends_in_this_very_moment_is_taken_away(self):
        sunshift.STATE.mkdir(parents=True)
        path = sunshift.STATE / 'profile.json'
        for until, kept in ((NOW + 1, True), (NOW, False), (NOW - 1, False)):
            with self.subTest(until=until):
                sunshift.atomic_json(path, dict(key='hold', until=until, kelvin=3500))
                holds.end_expired(NOW)
                self.assertEqual(bool(sunshift.read_json(path, {})), kept)

    def test_a_place_found_by_wifi_exactly_now_is_not_looked_up_again_before_the_wait_is_over(self):
        for error, wait in ((None, sunshift.RELOCATE_EVERY), ('no answer', sunshift.RELOCATE_RETRY)):
            with self.subTest(error=error):
                located = dict(time=NOW, error=error)
                self.assertEqual(sunshift.next_wifi_lookup(NOW, located), NOW + wait)
                self.assertEqual(sunshift.next_wifi_lookup(NOW + wait - 1, located), NOW + wait)
                self.assertEqual(sunshift.next_wifi_lookup(NOW + wait, located), NOW + wait)
                self.assertEqual(sunshift.next_wifi_lookup(NOW + wait + 1, located), NOW + wait + 1)
                self.assertEqual(sunshift.next_wifi_lookup(NOW - 1, located), NOW - 1, 'a lookup in the future waits for nothing')

    def test_a_wait_that_ends_in_this_very_moment_gives_back_the_clock_reading_itself_also_where_the_clock_is_a_stepped_one(self):
        # A replayed or stepped clock near its zero: now - wait is then not exactly representable the other way round,
        # so "the stamp plus the wait" and "now" are two different floats, and only "now" is the answer.
        now = 1.1
        for error, wait in ((None, sunshift.RELOCATE_EVERY), ('no answer', sunshift.RELOCATE_RETRY)):
            with self.subTest(error=error):
                located = dict(time=now - wait, error=error)
                self.assertEqual(sunshift.next_wifi_lookup(now, located), now)


class TheScheduleAtAnEvent(TempCase):
    def test_a_morning_that_begins_in_this_very_moment_starts_its_fade_from_the_night_even_where_the_evening_before_was_short(self):
        # The evening's fade (30 minutes) is cut short by this morning after ten minutes: the morning starts from night.
        c = test_sunshift.config(morning='07:00', evening='20:00', transition=30)
        events = [(NOW - 86400, 'sunrise', None), (NOW - 600, 'sunset', None), (NOW, 'sunrise', None), (NOW + 86400, 'sunset', None)]
        self.assertEqual(sunshift.schedule_night(c, NOW, events), 1.0)

    def test_at_the_crest_of_a_night_shorter_than_its_fades_the_schedule_is_already_on_its_way_to_the_morning(self):
        # The evening fade ends where the morning fade begins, 120 s long: half a minute before the crest and half a
        # minute after it the night is equally dark, and from the crest it is the morning that is on its way.
        c = test_sunshift.config(morning='07:00', evening='20:00', transition=30)
        events = [(NOW - 86400, 'sunrise', None), (NOW, 'sunset', None), (NOW + 120, 'sunrise', 120), (NOW + 86400, 'sunset', None)]
        before = NOW + 120 - 30
        self.assertEqual(sunshift.schedule_night(c, before, events), sunshift.schedule_night(c, before + 60, events))
        self.assertEqual(sunshift.phase(c, before, events), 'sunrise')

    def test_the_brightness_of_a_slider_between_two_steps_is_stepped_from_where_it_is_by_day_also_with_a_late_stage(self):
        # By day the late stage shows nothing: a step darker goes from the slider's own 77 % to 75, not from a rounded 75 to 70.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', test_sunshift.config(
            morning='07:00', evening='20:00', brightness=77, bedtime=True, bedtime_start='22:00', bedtime_night=2700,
            bedtime_brightness=60))
        noon = dt.datetime(2026, 6, 1, 12, 0).timestamp()
        with mock.patch.object(sunshift.time, 'time', lambda: noon):
            self.assertEqual(sunshift.step_brightness('down')['brightness'], 75)

    def test_a_screen_that_came_back_to_its_old_level_exactly_when_the_dip_lapses_is_still_the_dimmers_return(self):
        # Thirty minutes after a screen got darker, coming back to where it stood is still no turning up, in one go or
        # on the way to it; after that, a return that stays below the old level counts as turning up.
        for later, up in ((sunshift.RESTORE_WITHIN, False), (sunshift.RESTORE_WITHIN + 1, True)):
            with self.subTest(later=later):
                dips = dict(eDP=(80, 100.0))
                self.assertEqual(sunshift.turned_up(dict(eDP=30), dict(eDP=60), dips, 100.0 + later), up)
                self.assertEqual('eDP' in dips, not up)


class OnTheLoopsClock(test_mutation_loop.LoopCase):
    """The daemon's rounds, with the clocks moved by exactly as much as a wait that is due."""

    def test_a_round_exactly_a_minute_after_the_last_one_reads_hyprsunsets_profile_times_again(self):
        reads = []
        self.patch(loop, 'read_profile_times', lambda: reads.append(self.now) or [])
        counts = []
        self.drive([lambda: self.advance(59), lambda: (counts.append(len(reads)), self.advance(1)), lambda: counts.append(len(reads))])
        self.assertEqual(counts, [1, 2])

    def test_a_round_exactly_an_hour_after_the_last_one_forgets_old_searches_again(self):
        tidied = []
        self.patch(loop, 'forget_old_searches', lambda: tidied.append(self.now))
        counts = []
        self.drive([lambda: self.advance(3599), lambda: (counts.append(len(tidied)), self.advance(1)), lambda: counts.append(len(tidied))])
        self.assertEqual(counts, [1, 2])

    def test_hyprlands_events_are_asked_for_again_in_the_very_second_ten_seconds_are_over(self):
        self.drive([lambda: self.advance(9), lambda: self.advance(1), self.advance])
        self.assertEqual([r.events for r in self.rounds], [1, 1, 2, 2])

    def test_the_screen_is_said_to_be_in_the_late_stage_from_the_share_that_counts_on(self):
        late = dict(bedtime=True, bedtime_start='22:00', bedtime_night=2700, bedtime_brightness=60)
        self.at(23, 30)
        for share, said in ((.0005, True), (.0004, False)):
            with self.subTest(share=share):
                self.patch(loop, 'late_share', lambda c, now, events=None, share=share: share)
                rounds = self.drive([lambda: None], config=late)
                self.assertEqual(rounds[-1].status['late'], said)

    def test_a_pause_over_broken_settings_is_set_again_in_the_very_second_the_wait_for_it_is_over(self):
        self.screen['temperature'] = '4000'
        self.at(23, 0)

        def break_it():
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(night='warm'))
            sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=self.now + 7200))
            self.advance()
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        counts = []

        def count():
            counts.append(len(self.sets('temperature')))
        self.drive([break_it, lambda: self.advance(sunshift.REASSERT_EVERY - 1), count,
                    lambda: self.advance(1), count, count])
        self.assertEqual(counts[1] - counts[0], 1, 'one more in the second the time is up')

    def test_a_wifi_lookup_is_started_at_the_epoch_clock_even_when_a_lookup_there_is_remembered(self):
        # The clock reads 0.0 (a computer whose clock was never set): the lookup that is remembered lies in the same instant.
        self.now = 0.0
        started = []
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        sunshift.atomic_json(sunshift.STATE / 'locate.json', dict(time=-1, error=None))

        class Process:
            pid, returncode = 1, None

            def poll(self):
                return None

        self.patch(sunshift.subprocess, 'Popen', lambda *a, **k: started.append(1) or Process())
        self.patch(loop, 'pidfd', lambda pid: None)
        self.patch(loop, 'stop_process', lambda process: None)
        self.drive([lambda: None], config=dict(auto_locate=True, mode='solar', location=dict(
            name='Z', latitude=47.4, longitude=8.5, timezone='Europe/Zurich')))
        self.assertEqual(started, [])


class OnTheSearchCache(TempCase):
    def test_an_online_search_is_kept_until_it_is_thirty_days_old_and_not_a_moment_longer(self):
        root = self.tmp / 'searches'
        root.mkdir()
        place = dict(name='Wien', latitude=48.2, longitude=16.4, timezone='Europe/Vienna', country='AT')
        now = 1_800_000_000.0

        real = dt.datetime

        class Clock:
            @staticmethod
            def now():
                return real.fromtimestamp(now)
        age = solar.SEARCH_CACHE_DAYS * 86400
        for found_at, kept in ((now - age + 1, True), (now - age, False), (now - age - 1, False)):
            with self.subTest(found_at=found_at):
                (root / 'search-cache.json').write_text('{"key": [%r, [%s]]}' % (found_at, json.dumps(place)))
                with mock.patch.object(solar.dt, 'datetime', Clock):
                    self.assertEqual(bool(solar._fresh_cache(root)[1]), kept)


class FailedSearchWords(TempCase):
    def test_a_search_that_failed_is_said_to_have_taken_too_long_from_half_a_second_before_its_end(self):
        def down(*a, **k):
            raise OSError('down')
        for left, words in ((0.5, 'Location search took too long.'), (0.6, 'Location search is unavailable.')):
            deadline = 100.0 + solar.SEARCH_SECONDS
            readings = iter([100.0])
            with self.subTest(left=left), mock.patch.object(solar.time, 'monotonic', lambda: next(readings, deadline - left)), \
                    mock.patch.object(solar, 'system_country', lambda: 'AT'), \
                    mock.patch.object(solar, '_offline_search', lambda *a, **k: ([], True)), \
                    mock.patch.object(solar, '_nominatim', down), mock.patch.object(solar, '_open_meteo', down):
                root = self.tmp / 'searches'
                root.mkdir(exist_ok=True)
                with self.assertRaisesRegex(ValueError, '^' + words):
                    solar.find_locations('Wien', root, online=True, osm=True)
