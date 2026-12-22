"""Tests for what a mutation run of share/sunshift.py found nobody checked (tools/mutation.py, L12 of the 2.1 review, the
mutants that survived the first round of tests): a limit that was off by one, an answer that must be False and not just
false, a command line that must be refused, a night the clocks skip. Each test names the behaviour, not the mutant, and
each fails on the program with that behaviour changed."""
import contextlib
import datetime as dt
import io
import json
import sys
import time
import types
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from common import TempCase, solar, sunshift

START = 1_800_000_000.0
ZURICH = dict(name='Zurich', latitude=47.37, longitude=8.54, timezone='Europe/Zurich')
BERLIN = 'Europe/Berlin'


def at(zone, *when):
    return dt.datetime(*when, tzinfo=ZoneInfo(zone)).timestamp()


def config(**changes):
    return sunshift.validate(changes)


class BerlinCase(TempCase):
    """A computer whose clock is Berlin's, where the clocks jump on 28 March 2027 (02:00 to 03:00)."""

    def setUp(self):
        super().setUp()
        self.addCleanup(time.tzset)  # registered first, so it runs after the zone is taken back
        self.env(TZ=BERLIN)
        time.tzset()


class SettingsLimits(TempCase):
    def test_the_day_colour_may_be_the_coldest_the_hardware_has_and_not_colder(self):
        self.assertEqual(config(day=6500)['day'], 6500)
        with self.assertRaisesRegex(ValueError, 'day: Value must be between 2500 and 6500'):
            config(day=6501)

    def test_the_evening_colour_may_be_as_cold_as_the_day_colour_and_not_colder(self):
        self.assertEqual(config(night=6500)['night'], 6500)
        with self.assertRaisesRegex(ValueError, 'night: Value must be between 1000 and 6500'):
            config(night=6501)
        with self.assertRaisesRegex(ValueError, 'bedtime_night: Value must be between 1000 and 6500'):
            config(bedtime_night=6501)

    def test_a_list_of_fifty_apps_and_an_app_with_a_one_letter_class_are_allowed(self):
        fifty = [f'app{number}' for number in range(50)]
        self.assertEqual(config(pause_apps=fifty)['pause_apps'], fifty)
        self.assertEqual(config(pause_apps=['x'])['pause_apps'], ['x'])
        with self.assertRaisesRegex(ValueError, 'List up to 50 window classes'):
            config(pause_apps=[*fifty, 'one-more'])
        with self.assertRaisesRegex(ValueError, 'List up to 50 window classes'):
            config(pause_apps=[' '])

    def test_a_time_in_a_day_that_never_came_is_looked_for_three_hours_and_then_given_up(self):
        # Samoa had no 30 December 2011: no time of it exists. The last try is the one three hours on from the wish.
        apia = ZoneInfo('Pacific/Apia')
        stamp = sunshift.wall_stamp(dt.date(2011, 12, 30), 10, 0, apia)
        self.assertEqual(stamp, 1325285940.0)
        self.assertEqual(stamp, dt.datetime(2011, 12, 30, 12, 59).replace(tzinfo=apia).timestamp())
        # a time that exists is found at once
        self.assertEqual(sunshift.wall_stamp(dt.date(2011, 12, 31), 10, 0, apia), at('Pacific/Apia', 2011, 12, 31, 10, 0))

    def test_the_panel_does_not_call_manual_times_a_fallback(self):
        schedule = sunshift.panel_data()['schedule']
        self.assertIs(schedule['fallback'], False)


class ScheduleEdges(BerlinCase):
    def test_a_night_that_the_clocks_skip_is_no_night(self):
        # Morning 02:30, evening 02:10: on 28 March both fall in the hour that does not exist, at the same moment. The
        # day before ends exactly when the next begins: one long day, with no evening and no morning between them.
        c = config(morning='02:30', evening='02:10', transition=15)
        jump = at(BERLIN, 2027, 3, 28, 3, 0)
        events = sunshift.schedule_events(c, at(BERLIN, 2027, 3, 27, 12, 0))
        self.assertEqual([event for event in events if event[0] == jump], [])
        self.assertEqual(sunshift.schedule_night(c, jump), 0.)
        self.assertEqual(sunshift.schedule_temperature(c, jump), c['day'])

    def test_a_day_shortened_by_the_clocks_fades_over_what_is_left_of_it(self):
        # Morning 01:50 and evening 03:10 are 80 minutes apart for the settings, which allow a fade of 60. On 28 March
        # the clocks jump between them and the day lasts 20 minutes: ten minutes after the morning the fade is half way.
        c = config(morning='01:50', evening='03:10', transition=60)
        ten_minutes_in = at(BERLIN, 2027, 3, 28, 1, 50) + 600
        self.assertAlmostEqual(sunshift.schedule_night(c, ten_minutes_in), .5)

    def test_a_fade_of_a_second_is_over_after_that_second(self):
        # Civil dawn one second before sunrise (the stand-in for the calculation of the sun): half a second in, half done.
        def day(state, location, date):
            midnight = dt.datetime.combine(date, dt.time(), tzinfo=ZoneInfo('Europe/Zurich')).timestamp()
            return dict(sunrise=midnight + 6 * 3600, sunset=midnight + 18 * 3600, dawn=midnight + 6 * 3600 - 1,
                        dusk=midnight + 18 * 3600 + 1)
        c = config(mode='solar', location=ZURICH, twilight=True)
        self.patch(solar, 'day', day)
        dawn = at('Europe/Zurich', 2027, 1, 12, 6, 0) - 1
        self.assertAlmostEqual(sunshift.schedule_night(c, dawn + .5), .5)

    def test_a_day_that_lasted_no_time_has_no_fade_when_it_is_the_one_before(self):
        # A morning and an evening at the same moment, and the next morning still to come: night, at once.
        c = config()
        events = [(1000., 'sunrise', None), (1000., 'sunset', None), (2000., 'sunrise', None), (9000., 'sunset', None)]
        self.assertEqual(sunshift.schedule_night(c, 1500., events), 1.)

    def test_a_first_event_that_is_an_evening_fades_to_the_morning(self):
        c = config()
        events = [(1000., 'sunset', None), (2000., 'sunrise', None), (5000., 'sunset', None)]
        self.assertAlmostEqual(sunshift.schedule_night(c, 1500., events), .5)

    def test_the_late_stage_is_not_on_before_any_evening_has_begun(self):
        c = config(bedtime=True)
        events = [(0., 'sunrise', 3600.), (100000., 'sunset', None)]
        self.assertAlmostEqual(sunshift.schedule_night(c, 1800., events), .5)  # in the morning fade
        self.assertEqual(sunshift.late_share(c, 1800., events), 0.)


class LateStage(BerlinCase):
    def test_a_brightness_set_in_a_night_that_cannot_be_worked_out_still_counts(self):
        # The place of the settings has a zone that does not exist: the evenings are not known, so the user's note stays.
        sunshift.atomic_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS, dict(until=START + 1000, since=START - 10))
        broken = dict(config(), mode='solar', location=dict(ZURICH, timezone='Nowhere/Nothing'))
        self.assertIs(sunshift.late_brightness_set(START, broken), True)

    def test_a_brightness_set_before_2_1_counts_to_its_end(self):
        sunshift.atomic_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS, dict(until=START + 1000))
        self.assertIs(sunshift.late_brightness_set(START, config()), True)
        self.assertIs(sunshift.late_brightness_set(START + 1000, config()), False)

    def test_the_late_brightness_of_a_slider_that_is_at_full_is_nothing(self):
        # Bedtime 22:00, evening 20:00: at 23:30 the late stage is on. A late brightness of 100 % is no dimming.
        now = at(BERLIN, 2027, 1, 12, 23, 30)
        dimmed = dict(morning='07:00', evening='20:00', bedtime=True, bedtime_start='22:00', bedtime_brightness=60)
        self.assertEqual(sunshift.late_gamma(dimmed, now), 60)
        self.assertIsNone(sunshift.late_gamma(dimmed | dict(bedtime_brightness=100), now))
        self.assertEqual(sunshift.schedule_gamma(config(**dimmed | dict(bedtime_brightness=100)), now), 100)

    def test_the_brightness_of_the_slider_counts_alone_when_the_user_set_it_in_the_late_stage(self):
        now = at(BERLIN, 2027, 1, 12, 23, 30)
        c = config(morning='07:00', evening='20:00', bedtime=True, bedtime_start='22:00', bedtime_brightness=60, brightness=90)
        self.assertEqual(sunshift.schedule_gamma(c, now), 60)
        sunshift.atomic_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS, dict(until=now + 3600, since=now - 60))
        self.assertEqual(sunshift.schedule_gamma(c, now), 90)

    def test_a_brightness_set_before_a_night_with_no_morning_to_come_after_the_clocks_skip_ends_with_the_next_evening(self):
        # Morning 02:10 and evening 02:50: on 28 March both fall in the skipped hour, at the same moment (a day that
        # lasts no time). The night of the 27th ends with that morning; the note ends with the evening after it.
        c = config(morning='02:10', evening='02:50', transition=15, bedtime=True, bedtime_start='22:00')
        now = at(BERLIN, 2027, 3, 27, 23, 30)
        self.assertIs(sunshift.note_late_brightness(c, now), True)
        noted = sunshift.read_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS, {})
        self.assertEqual(noted, dict(until=at(BERLIN, 2027, 3, 29, 2, 50), since=now))

    def test_the_late_fades_to_come_are_the_ones_before_the_mornings_to_come(self):
        # Bedtime 19:00 comes before the evening (20:00) and so belongs to the night that ends with the next morning.
        c = config(morning='07:00', evening='20:00', transition=60, bedtime=True, bedtime_start='19:00')
        now = at(BERLIN, 2027, 1, 12, 12, 0)
        self.assertEqual(sunshift.bedtime_starts(c, now),
                         [at(BERLIN, 2027, 1, day, 19, 0) for day in (12, 13, 14)])
        self.assertEqual(sunshift.bedtime_starts(config(morning='07:00', evening='20:00'), now), [])


class Phases(BerlinCase):
    def test_the_phase_names_the_way_the_colour_goes(self):
        c = config(morning='07:00', evening='20:00', transition=60)
        self.assertEqual(sunshift.phase(c, at(BERLIN, 2027, 1, 12, 12, 0)), 'day')
        self.assertEqual(sunshift.phase(c, at(BERLIN, 2027, 1, 12, 20, 30)), 'sunset')
        self.assertEqual(sunshift.phase(c, at(BERLIN, 2027, 1, 12, 23, 0)), 'night')
        self.assertEqual(sunshift.phase(c, at(BERLIN, 2027, 1, 13, 7, 30)), 'sunrise')

    def test_the_day_goes_on_up_to_a_share_of_the_night_of_a_two_thousandth(self):
        c = config()
        for share, name in ((.0005, 'day'), (.0006, 'sunset')):
            with self.subTest(share=share), mock.patch.object(sunshift, 'schedule_night', side_effect=[share, .5]):
                self.assertEqual(sunshift.phase(c, START), name)

    def test_the_screen_is_not_at_its_day_colour_before_any_morning_has_begun(self):
        c = config()
        events = [(START + 3600, 'sunrise', None), (START + 50000, 'sunset', None)]
        self.assertIs(sunshift.full_day(c, START, events), False)
        self.assertIs(sunshift.full_day(c, START + 9000, events), True)


class Brightness(TempCase):
    def test_the_keys_do_nothing_but_answer_while_sunshift_is_quit(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=70))
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(stopped=True))
        answer = sunshift.step_brightness('up')
        self.assertEqual(answer, sunshift.read_config())
        self.assertEqual(answer['brightness'], 70)

    def test_the_darkest_slider_value_is_a_value_like_any_other_for_the_keys(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=40))
        self.assertEqual(sunshift.step_brightness('up')['brightness'], 45)

    def test_a_dip_without_a_clock_is_noted_at_time_zero(self):
        dips = {}
        self.assertFalse(sunshift.turned_up({'a': 80.}, {'a': 50.}, dips))
        self.assertEqual(dips, {'a': (80., 0.)})

    def test_a_screen_saved_at_zero_percent_is_a_valid_dip(self):
        sunshift.atomic_json(sunshift.STATE / sunshift.DIMMER, {'eDP-1': [0, 10.5]})
        self.assertEqual(sunshift.read_dimmer(), {'eDP-1': (0, 10.5)})
        sunshift.atomic_json(sunshift.STATE / sunshift.DIMMER, {'eDP-1': [-1, 10.5]})
        self.assertIsNone(sunshift.read_dimmer())

    def test_the_name_of_the_panel_device_is_a_name_and_not_a_folder(self):
        for printed, wanted in (('intel_backlight', 'intel_backlight'), ('.', None), ('..', None), ('a b', None)):
            with self.subTest(printed=printed):
                script = self.desktop / 'omarchy-hw-display'
                script.write_text(f'#!/bin/bash\necho "{printed}"\n')
                script.chmod(0o755)
                self.assertEqual(sunshift.panel_device(), wanted)

    def test_a_request_that_another_process_used_up_meanwhile_is_not_followed(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=70))
        sunshift.atomic_json(sunshift.RUNTIME / sunshift.UNDIM_REQUEST, dict(config=sunshift.config_stamp()))
        read = sunshift.read_json

        def read_and_lose(path, *default):
            found = read(path, *default)
            if path.name == sunshift.UNDIM_REQUEST:
                path.unlink()  # the other process was quicker
            return found
        self.patch(sunshift, 'read_json', read_and_lose)
        self.assertIs(sunshift.undim_on_request(), False)
        self.assertEqual(sunshift.load_config()['brightness'], 70)

    def test_the_time_asleep_is_what_the_boot_clock_counted_more_than_the_monotonic_one(self):
        clocks = types.SimpleNamespace(CLOCK_BOOTTIME=7, CLOCK_MONOTONIC=1, clock_gettime=lambda which: {7: 1000.5, 1: 400.25}[which])
        self.patch(sunshift, '_clock', clocks)
        self.assertEqual(sunshift.asleep_so_far(), 600.25)


class Consents(TempCase):
    def test_a_revoke_of_settings_that_no_longer_pass_still_answers_with_the_settings(self):
        saved = dict(day=99999, auto_locate=True, night=3000)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', saved)
        answer = sunshift.revoke(dict(auto_locate=False))
        self.assertEqual(answer, sunshift.DEFAULT | saved | dict(auto_locate=False))
        self.assertEqual(sunshift.read_json(sunshift.CONFIG / 'config.json', {}), saved | dict(auto_locate=False))

    def test_what_is_not_a_dictionary_of_known_settings_is_refused(self):
        for changes in ({}, [], ['brightness'], ['brightness', 'night'], None, 'night', {'nonsense': 1}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'Unknown setting'):
                sunshift.set_config(changes)

    def test_all_the_settings_at_once_are_known_settings(self):
        done = sunshift.set_config(dict(sunshift.DEFAULT))
        self.assertEqual(done, sunshift.validate(sunshift.DEFAULT))

    def test_a_chosen_place_ends_wifi_location_unless_the_same_change_says_otherwise(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(auto_locate=True))
        self.assertIs(sunshift.set_config(dict(location=ZURICH, mode='solar'))['auto_locate'], False)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(auto_locate=True))
        self.assertIs(sunshift.set_config(dict(location=ZURICH, mode='solar', auto_locate=True))['auto_locate'], True)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(auto_locate=True))
        self.assertIs(sunshift.set_config(dict(night=3000))['auto_locate'], True)

    def test_wifi_location_switched_on_is_looked_up_but_not_again_when_it_was_on_already(self):
        looked = []
        bern = ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)
        self.patch(sunshift, 'wifi_location', lambda allowed=None: looked.append(allowed) or bern)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(auto_locate=False))
        done = sunshift.set_config(dict(auto_locate=True))
        self.assertEqual((len(looked), done['location'], done['mode']), (1, bern, 'solar'))
        done = sunshift.set_config(dict(night=3000, auto_locate=True))
        self.assertEqual((len(looked), done['night']), (1, 3000))

    def test_a_lookup_held_back_by_another_save_says_so_also_after_an_earlier_revoke(self):
        # A revoke long ago left its note. A lookup held back only because the settings changed meanwhile is still no
        # revoke: the answer says the settings changed, and not that the permission is off.
        sunshift.RUNTIME.mkdir(parents=True)
        sunshift.note_revoked('auto_locate', time.time() - 3600)
        self.assertIsNotNone(sunshift.revoke_stamp('auto_locate'))

        def held_back(allowed=None):
            raise ValueError(solar.WIFI_OFF)
        self.patch(sunshift, 'wifi_location', held_back)
        with self.assertRaisesRegex(ValueError, 'Settings changed meanwhile'):
            sunshift.set_config(dict(auto_locate=True))

    def test_the_lookup_asks_again_whether_it_may_go_on_after_a_revoke_that_came_after_the_click(self):
        seen = []
        asked = time.time() - 5
        sunshift.RUNTIME.mkdir(parents=True)

        def lookup(allowed=None):
            seen.append(allowed())
            sunshift.note_revoked('auto_locate', time.time())  # a revoke overtakes the click while the networks are listed
            seen.append(allowed())
            return ZURICH
        self.patch(sunshift, 'wifi_location', lookup)
        with self.assertRaisesRegex(ValueError, 'withdrawn'):
            sunshift.set_config(dict(auto_locate=True), asked=asked)
        self.assertEqual(seen, [True, False])


class Follows(BerlinCase):
    def setUp(self):
        super().setUp()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='23:00'))
        self.evening = dt.datetime(2026, 3, 3, 23, 0).timestamp()
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(
            until=self.evening, mode='evening', started=dt.datetime(2026, 3, 3, 8).timestamp()))

    def pause_end(self):
        return json.loads((sunshift.STATE / 'pause.json').read_text())['until']

    def test_a_pause_until_the_evening_follows_a_new_evening_by_the_clock_of_the_computer(self):
        with mock.patch.object(sunshift.time, 'time', return_value=dt.datetime(2026, 3, 3, 8, 30).timestamp()):
            sunshift.set_config(dict(evening='10:00'))
        self.assertEqual(self.pause_end(), dt.datetime(2026, 3, 3, 10, 0).timestamp())

    def test_a_pause_that_was_over_at_the_moment_given_stays_over(self):
        # The moment a change is saved at is given (the daemon's, a test's): by then the pause had ended.
        with mock.patch.object(sunshift.time, 'time', return_value=dt.datetime(2026, 3, 3, 8, 30).timestamp()):
            sunshift.set_config(dict(evening='10:00'), now=dt.datetime(2026, 3, 4, 12, 0).timestamp())
        self.assertEqual(self.pause_end(), self.evening)


class RelocateChecks(TempCase):
    def test_a_lookup_is_not_allowed_when_the_settings_cannot_be_read_right_before_it_goes(self):
        self.patch(sunshift, 'wifi_allowed', lambda: True)
        self.patch(sunshift, 'read_config', mock.Mock(side_effect=OSError('gone')))
        self.assertIs(sunshift.relocate_allowed(), False)


class CommandLine(TempCase):
    def cli(self, *words):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with mock.patch.object(sys, 'argv', ['sunshift', *words]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                sunshift.main()
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_set_without_settings_says_which_settings_are_unknown(self):
        code, out, _ = self.cli('set')
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), dict(ok=False, error='Unknown setting.'))

    def test_the_quick_suggestions_are_for_what_is_typed_and_say_they_are_quick(self):
        asked = []
        self.patch(solar, 'suggest_locations', lambda text: asked.append(text) or [dict(name='Vienna')])
        code, out, _ = self.cli('locate', '--live', 'vie')
        self.assertEqual((code, json.loads(out)), (0, dict(ok=True, results=[dict(name='Vienna')], live=True)))
        self.assertEqual(self.cli('locate', '--live')[0], 0)
        self.assertEqual(asked, ['vie', ''])

    def test_the_search_is_for_what_is_typed_and_for_nothing_when_nothing_is(self):
        asked = []
        self.patch(solar, 'find_locations', lambda text, *rest, **more: asked.append(text) or ([], False))
        self.assertEqual(self.cli('locate', 'Bern')[0], 0)
        self.assertEqual(self.cli('locate')[0], 0)
        self.assertEqual(asked, ['Bern', ''])

    def test_a_screen_needs_both_its_name_and_what_it_should_do(self):
        for words in (('screen',), ('screen', 'eDP-1')):
            with self.subTest(words=words):
                code, out, err = self.cli(*words)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('Use: sunshift screen <name> follow|neutral', err)

    def test_without_a_command_the_panel_is_opened(self):
        opened = mock.Mock()
        self.patch(sunshift, 'open_panel', opened)
        self.cli()
        opened.assert_called_once_with()
        self.cli('open')
        self.assertEqual(opened.call_count, 2)


if __name__ == '__main__':
    unittest.main()


class SkippedDay(TempCase):
    """A computer in Samoa, where 30 December 2011 never came: the clocks went from 29 December 23:59 to 31 December."""

    def setUp(self):
        super().setUp()
        self.addCleanup(time.tzset)
        self.env(TZ='Pacific/Apia')
        time.tzset()

    def test_the_bedtime_before_a_morning_is_looked_for_back_over_a_day_that_never_came(self):
        # Morning 31 December 00:00, bedtime 22:00. The bedtime of 30 December does not exist: it is the moment the clocks
        # jumped, which is the morning itself and so not before it. The night's bedtime is the one of 29 December, and
        # half an hour of fade later (at 22:30) it is over; the bedtime of 28 December would end that fade a day early.
        c = config(morning='00:00', evening='18:00', bedtime=True, bedtime_start='22:00', transition=15)
        morning = at('Pacific/Apia', 2011, 12, 31, 0, 0)
        late = sunshift.late_share(c, morning - 6300)  # 22:15 on 29 December: half way through the half hour
        self.assertAlmostEqual(late, .5)
        self.assertLess(sunshift.late_share(c, morning - 7140), .01)
