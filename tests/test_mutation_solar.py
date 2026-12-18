"""Tests for what a mutation run found nobody checked in share/solar.py (tools/mutation.py, group "solar" of the 2.1 review):
the default of an argument, a limit that was off by one, a line of a time zone table that must be skipped. Each test names
the behaviour a user or a file on disk would see, and fails on the code it was written for when that behaviour is changed."""
import datetime as dt
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock
import zoneinfo

from common import ROOT, TempCase, solar
import places  # noqa: E402  (common puts the program's folder on the path)

UTC = dt.timezone.utc
VIENNA = dict(name='Vienna', latitude=48.21, longitude=16.37, timezone='Europe/Vienna')
TZIF = Path('/usr/share/zoneinfo/UTC')  # any compiled zone file: the tests only need names that exist


class ZoneNames(TempCase):
    def zone_files(self, *names):
        """The tz database of this test: the system's, plus these names (each a copy of the UTC file)."""
        folder = self.tmp / 'zones'
        for name in names:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(TZIF, folder / name)
        zoneinfo.reset_tzpath(to=[str(folder), '/usr/share/zoneinfo'])
        zoneinfo.ZoneInfo.clear_cache()
        self.addCleanup(zoneinfo.ZoneInfo.clear_cache)
        self.addCleanup(zoneinfo.reset_tzpath)

    def no_tz_variable(self):
        self.env()
        os.environ.pop('TZ', None)

    def test_without_a_TZ_variable_the_zone_is_the_one_the_localtime_link_points_to(self):
        self.no_tz_variable()
        with mock.patch.object(os, 'readlink', return_value='/usr/share/zoneinfo/Europe/Vienna'):
            self.assertEqual(solar.system_timezone(), 'Europe/Vienna')

    def test_only_the_first_zoneinfo_folder_of_the_link_is_cut_off(self):
        # A zone whose name begins with a folder called zoneinfo keeps it.
        self.zone_files('zoneinfo/Berlin')
        self.no_tz_variable()
        with mock.patch.object(os, 'readlink', return_value='/opt/zoneinfo/zoneinfo/Berlin'):
            self.assertEqual(solar.system_timezone(), 'zoneinfo/Berlin')

    def test_a_colon_in_front_of_the_TZ_name_is_dropped_and_nothing_else_is(self):
        self.zone_files('Xanadu')
        self.env(TZ=':Xanadu')
        self.assertEqual(solar.system_timezone(), 'Xanadu')

    def test_an_unknown_zone_name_is_not_taken_for_a_zone_called_xxxx(self):
        # The place list does not know this zone: the nearest zone of the country in zone.tab answers, even where the
        # tz database happens to hold a zone of the name XXXX.
        self.zone_files('XXXX')
        with mock.patch.object(places, 'available', return_value=False):
            self.assertEqual(solar._offline_zone('AT', 48.2, 16.4), 'Europe/Vienna')

    def test_a_zone_that_is_not_known_is_looked_up_in_all_countries_of_the_table_not_in_a_country_called_xxxx(self):
        table = self.tmp / 'zone.tab'
        table.write_text('XXXX\t+6000+01000\tAmerica/Anchorage\nAT\t+4813+01622\tEurope/Vienna\n')
        with mock.patch.object(solar, 'ZONE_TABLES', (str(table),)):
            self.assertEqual(solar.place_zone(48.2, 16.4, near=('Wien', 5.0, 'Not/AZone')), 'Europe/Vienna')


class ZoneTable(TempCase):
    def table(self, text, zone):
        path = self.tmp / 'zone.tab'
        path.write_text(text)
        self.patch(solar, 'ZONE_TABLES', (str(path),))
        self.env(TZ=zone)

    def test_the_main_city_of_the_zone_gets_its_name_without_the_continent_or_underscores_and_rounded_coordinates(self):
        self.table('# AR\t+0000+00000\tAmerica/Argentina/Buenos_Aires\n'  # a row that was commented out
                   '\n'  # an empty line
                   'DE\t+5230+01322\tEurope/Berlin\n'  # another zone
                   'AR\t-3437-05829\tAmerica/Argentina/Buenos_Aires\n', 'America/Argentina/Buenos_Aires')
        self.assertEqual(solar.timezone_suggestion(), dict(name='Buenos Aires', latitude=-34.62, longitude=-58.48,
                                                           timezone='America/Argentina/Buenos_Aires'))

    def test_a_row_whose_latitude_has_one_digit_of_seconds_counts_them(self):
        self.table('AT\t+48029+0162200\tEurope/Vienna\n', 'Europe/Vienna')
        self.assertEqual(solar.timezone_suggestion()['latitude'], 48.04)

    def test_etc_zones_and_zones_without_a_continent_have_no_main_city(self):
        for zone in ('Etc/GMT+5', 'UTC'):
            with self.subTest(zone=zone):
                self.table(f'XX\t+0000+00000\t{zone}\n', zone)
                self.assertIsNone(solar.timezone_suggestion())


class WeatherFallback(TempCase):
    def test_without_a_state_folder_variable_the_weather_place_is_read_from_the_local_state_folder_of_the_home(self):
        home = self.tmp / 'home'
        weather = home / '.local/state/omarchy/settings/weather.json'
        weather.parent.mkdir(parents=True)
        weather.write_text('{"name": "Springfield", "latitude": 39.78, "longitude": -89.65}')
        self.env(HOME=str(home))
        os.environ.pop('XDG_STATE_HOME', None)
        with mock.patch.object(solar, 'place_zone', return_value='America/Chicago'):
            found = solar.weather_suggestion()
        self.assertEqual(found, dict(name='Springfield', latitude=39.78, longitude=-89.65, timezone='America/Chicago'))


class NoIndexIsBuiltByAsking(TempCase):
    """The panel's reads must not wait half a minute for the index of the place list: it is built only when asked."""

    def setUp(self):
        super().setUp()
        self.env(SUNSHIFT_PLACES_INDEX=str(self.tmp / 'absent.sqlite'))
        patcher = mock.patch.object(places, 'connect', return_value=None)
        self.connect = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(places, 'available', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_name_of_a_wifi_place_does_not_build_the_index(self):
        solar._wifi_name(48.2, 16.4)
        self.connect.assert_not_called()

    def test_the_time_zone_of_a_place_does_not_build_the_index(self):
        solar.place_zone(48.2, 16.4)
        self.connect.assert_not_called()

    def test_a_wifi_lookup_does_not_build_the_index_unless_asked_to(self):
        points = solar._Points([dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-60), dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-70)])

        class Answer:
            def read(self, size):
                data, self.data = self.data, b''
                return data
            data = b'{"location": {"lat": 48.2082, "lng": 16.3738}}'

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        class Opener:
            def open(self, request, timeout):
                return Answer()
        with mock.patch.object(solar, 'nearby_wifi', lambda: points), mock.patch.object(solar, 'OPENER', Opener()), \
                mock.patch.object(solar, '_within', lambda deadline, work, allowed=None: work()):
            solar.locate_wifi()
        self.connect.assert_not_called()


class Searches(TempCase):
    def test_a_search_without_the_online_flag_stays_on_this_computer(self):
        with mock.patch.object(solar, '_offline_search', return_value=([], True)), \
                mock.patch.object(solar, '_open_meteo', side_effect=AssertionError('network')), \
                mock.patch.object(solar, '_nominatim', side_effect=AssertionError('network')):
            self.assertEqual(solar.find_locations('Vienna'), ([], False))

    def test_a_search_online_asks_openstreetmap_only_when_it_is_switched_on(self):
        with mock.patch.object(solar, '_offline_search', return_value=([], True)), \
                mock.patch.object(solar, '_open_meteo', return_value=[]) as meteo, \
                mock.patch.object(solar, '_nominatim', side_effect=AssertionError('OpenStreetMap was not switched on')):
            self.assertEqual(solar.find_locations('Vienna', online=True), ([], True))
        meteo.assert_called_once()

    def test_the_place_list_is_asked_in_a_way_that_waits_for_its_index(self):
        with mock.patch.object(places, 'available', return_value=True), mock.patch.object(places, 'search', return_value=[]) as search:
            solar.find_locations('Vienna')
        self.assertIs(search.call_args.kwargs['wait'], True)

    def test_a_service_that_is_down_while_it_is_still_switched_on_is_an_error_but_a_switch_that_went_off_is_not(self):
        def search(allowed):
            with mock.patch.object(solar, '_offline_search', return_value=([], True)), \
                    mock.patch.object(solar, '_nominatim', side_effect=OSError('down')), \
                    mock.patch.object(solar, '_open_meteo', return_value=[]):
                return solar.find_locations('Vienna', online=True, osm=True, osm_allowed=lambda: allowed)
        with self.assertRaisesRegex(ValueError, 'Location search is unavailable'):
            search(True)
        self.assertEqual(search(False), ([], True))

    def test_forgetting_the_searches_also_works_where_the_folder_is_not_there_yet(self):
        folder = self.tmp / 'not' / 'there'
        solar.forget_searches(folder)
        self.assertTrue((folder / 'search-cache.forgotten').is_file())


class Threads(unittest.TestCase):
    def test_a_request_runs_on_a_thread_that_does_not_keep_the_program_from_ending(self):
        self.assertIs(solar._within(time.monotonic() + 5, lambda: threading.current_thread().daemon), True)

    def test_a_request_that_is_past_its_deadline_is_not_waited_for(self):
        release, waited = threading.Event(), []
        join = threading.Thread.join

        def spy(thread, timeout=None):
            waited.append(timeout)
            return join(thread, timeout)
        self.addCleanup(release.set)
        with mock.patch.object(threading.Thread, 'join', spy), self.assertRaisesRegex(OSError, 'took too long'):
            solar._within(time.monotonic() - 1, lambda: release.wait(10))
        self.assertEqual(waited, [0.0])


class VendoredAstral(TempCase):
    def test_the_astral_shipped_with_sunshift_wins_over_one_found_earlier_on_the_path(self):
        decoy = self.tmp / 'decoy'
        (decoy / 'astral').mkdir(parents=True)
        (decoy / 'astral' / '__init__.py').write_text('')
        code = 'import sys; sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2]); import solar, astral; print(astral.__file__)'
        done = subprocess.run([sys.executable, '-c', code, str(ROOT / 'share'), str(decoy)], capture_output=True, text=True, check=True,
                              cwd=self.tmp, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(Path(done.stdout.strip()), ROOT / 'share' / 'vendor' / 'astral' / '__init__.py')


class Files(TempCase):
    def test_the_key_of_a_location_lists_its_fields_in_alphabetical_order(self):
        self.assertEqual(solar.location_key(VIENNA), '{"latitude": 48.21, "longitude": 16.37, "name": "Vienna", "timezone": "Europe/Vienna"}')

    def test_the_folder_is_synced_also_where_the_system_has_no_flag_for_opening_folders(self):
        synced = []
        with mock.patch.dict(os.__dict__):
            del os.O_DIRECTORY
            with mock.patch.object(os, 'fsync', synced.append):
                solar.sync_folder(self.tmp)
        self.assertEqual(len(synced), 1)

    def test_a_calendar_is_written_through_a_temporary_file_of_its_own_kind(self):
        names = []
        replace = os.replace

        def spy(source, target):
            names.append(Path(source).name)
            replace(source, target)
        with mock.patch.object(os, 'replace', spy):
            solar._write(self.tmp / 'calendars' / '2026.json', {'a': 1})
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].startswith('.calendar-'), names)


def at(date, hours):
    return dt.datetime.combine(date, dt.time(), tzinfo=UTC).timestamp() + hours * 3600


class SunTimes(TempCase):
    def test_solar_noon_is_followed_to_the_date_of_the_local_clock(self):
        # A clock 11 hours ahead of the place's solar time: its noon is 23:00 of the same date, not midnight of the next.
        place = dict(longitude=0.0, timezone='Etc/GMT-11')
        _, solar_date = solar.sun_day(place, 2026)
        self.assertEqual(solar_date(dt.date(2026, 3, 3)), dt.date(2026, 3, 3))

    def test_without_a_sunrise_the_day_before_is_asked_first_and_then_the_day_after(self):
        asked, day = [], dt.date(2026, 5, 17)

        def calculate(observer, date, tzinfo):
            asked.append(date)
            if date == day:
                raise ValueError('Unable to find a sunrise')
            return dt.datetime.combine(date, dt.time(6), tzinfo=UTC)
        self.assertEqual(solar._event(calculate, None, day, UTC), at(day, 6))
        self.assertEqual(asked, [day, day - dt.timedelta(days=1), day + dt.timedelta(days=1)])

    def calendar(self, sunrise, sunset, dawn, dusk):
        import astral.sun

        def fake(hours):
            return lambda observer, date, tzinfo: dt.datetime.combine(date, dt.time(), tzinfo=tzinfo) + dt.timedelta(hours=hours)
        with mock.patch.object(astral.sun, 'sunrise', fake(sunrise)), mock.patch.object(astral.sun, 'sunset', fake(sunset)), \
                mock.patch.object(astral.sun, 'dawn', fake(dawn)), mock.patch.object(astral.sun, 'dusk', fake(dusk)):
            return solar.build_calendar(dict(name='Zero', latitude=0.0, longitude=0.0, timezone='UTC'), 2026)['days']

    def test_a_day_whose_sunrise_is_not_before_its_sunset_has_no_sun_times(self):
        days = self.calendar(12, 12, 11, 13)
        self.assertEqual(days['2026-06-01'], dict(sunrise=None, sunset=None, dawn=None, dusk=None))

    def test_twilight_of_up_to_four_hours_is_kept_on_either_side_of_the_day(self):
        days = self.calendar(6, 18, 3, 21)
        self.assertEqual(days['2026-06-01'], dict(sunrise=at(dt.date(2026, 6, 1), 6), sunset=at(dt.date(2026, 6, 1), 18),
                                                  dawn=at(dt.date(2026, 6, 1), 3), dusk=at(dt.date(2026, 6, 1), 21)))


class Offsets(TempCase):
    """check_offsets and prepare_checked on a calendar made up for the test: every day sunrise at 6, sunset at 18, civil
    dawn at 3 (the day is as long as the sun's, the night 12 hours, the night from sunset to dawn 9)."""

    def made_up(self, short=None):
        def day(root, location, date):
            rise, sets = (12, 12 + 1 / 6) if short == date else (6, 18)
            return dict(sunrise=at(date, rise), sunset=at(date, sets), dawn=at(date, 3))
        patcher = mock.patch.object(solar, 'day', day)
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self, rise, sets, twilight=None):
        extra = {} if twilight is None else dict(twilight=twilight)
        solar.check_offsets(self.tmp, VIENNA, 2026, rise, sets, **extra)

    def test_the_morning_may_come_up_to_the_last_five_minutes_before_the_evening_before(self):
        self.made_up()
        self.check(-715, 0)  # the night is 720 minutes long: 5 minutes are left
        with self.assertRaisesRegex(ValueError, 'reverse sunrise and sunset'):
            self.check(-716, 0)

    def test_the_evening_may_come_up_to_the_last_five_minutes_before_the_morning_after(self):
        self.made_up()
        self.check(0, 715)
        with self.assertRaisesRegex(ValueError, 'reverse sunrise and sunset'):
            self.check(0, 716)

    def test_the_twilight_is_not_counted_unless_asked_for(self):
        self.made_up()
        self.check(-715, 0)  # with the morning starting at dawn, 3 hours of the night are gone and this would be refused
        with self.assertRaisesRegex(ValueError, 'reverse sunrise and sunset'):
            self.check(-715, 0, twilight=True)

    def test_a_place_is_saved_without_counting_the_twilight_unless_asked_for(self):
        self.made_up()
        self.patch(solar, 'prepare', lambda *a: None)
        with solar.prepare_checked(self.tmp / 'calendars', VIENNA, 2026, -715, 0):
            pass

    def test_the_offsets_are_checked_for_next_year_too(self):
        self.made_up(short=dt.date(2027, 7, 1))  # a day of ten minutes next year only
        with self.assertRaisesRegex(ValueError, 'reverse sunrise and sunset'):
            self.check(0, -6)


if __name__ == '__main__':
    unittest.main()
