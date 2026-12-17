import contextlib
import datetime as dt
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from common import ROOT, TempCase, solar
import places


def place(zone, lat=None, lon=None):
    if lat is None:
        lat, lon = next((r[1], r[2]) for r in solar._zone_rows() if r[3] == zone)
    return dict(name=zone, latitude=lat, longitude=lon, timezone=zone)


class Offsets(TempCase):
    def check(self, location, rise=0, set_=0):
        solar.check_offsets(self.tmp, location, 2026, rise, set_)

    def test_calendars_build_without_offsets_in_every_kind_of_zone(self):
        for zone in ('Atlantic/Reykjavik', 'America/Nuuk', 'America/Nome', 'America/Dawson', 'America/Inuvik',
                     'America/Resolute', 'America/Thule', 'Asia/Srednekolymsk', 'Antarctica/McMurdo',
                     'Antarctica/Vostok', 'Antarctica/Troll', 'Europe/Zurich', 'Pacific/Kiritimati',
                     'Pacific/Apia', 'Asia/Urumqi', 'Arctic/Longyearbyen'):
            with self.subTest(zone=zone):
                self.check(place(zone))

    def test_calendars_build_for_a_place_in_another_time_zone(self):
        for zone, lat, lon in (('Europe/Berlin', 40.71, -74.0), ('Europe/Berlin', 35.68, 139.69),
                               ('UTC', 21.3, -157.86), ('Asia/Tokyo', 21.3, -157.86), ('Pacific/Kiritimati', 48.2, 16.4)):
            with self.subTest(zone=zone, lat=lat):
                self.check(place(zone, lat, lon))

    def test_offsets_that_reverse_day_and_night_are_refused(self):
        with self.assertRaises(ValueError):
            self.check(place('Europe/Zurich'), 360, -360)
        with self.assertRaises(ValueError):
            self.check(place('Atlantic/Reykjavik'), -120, 120)

    def test_events_alternate_and_belong_to_their_day(self):
        for zone in ('Atlantic/Reykjavik', 'America/Nome', 'Europe/Zurich', 'Pacific/Kiritimati', 'America/Nuuk'):
            with self.subTest(zone=zone):
                location = place(zone)
                tz = ZoneInfo(zone)
                stream = []
                for date in solar.dates(2026):
                    today = solar.day(self.tmp, location, date)
                    if None in (today['sunrise'], today['sunset']):
                        continue
                    self.assertLess(today['sunrise'], today['sunset'])
                    noon = (today['sunrise'] + today['sunset']) / 2
                    self.assertEqual(dt.datetime.fromtimestamp(noon, tz).date(), date)
                    stream += [today['sunrise'], today['sunset']]
                self.assertEqual(stream, sorted(stream))
                self.assertGreater(len(stream), 600)

    def test_known_sun_times_are_unchanged(self):
        # Zurich on midsummer day 2026: sunrise 05:29, sunset 21:26 by the clock.
        today = solar.day(self.tmp, place('Europe/Zurich', 47.37, 8.54), dt.date(2026, 6, 21))
        for key, hour, minute in (('sunrise', 5, 29), ('sunset', 21, 26)):
            found = dt.datetime.fromtimestamp(today[key], ZoneInfo('Europe/Zurich'))
            self.assertLess(abs((found - found.replace(hour=hour, minute=minute, second=0)).total_seconds()), 180)

    def test_calendar_survives_the_disk(self):
        location = place('Atlantic/Reykjavik')
        first = solar.calendar(self.tmp, location, 2026)
        solar._calendar.cache_clear()
        with mock.patch.object(solar, 'build_calendar', side_effect=AssertionError('rebuilt')):
            self.assertEqual(solar.calendar(self.tmp, location, 2026), first)

    def test_damaged_calendar_is_rebuilt(self):
        location = place('Europe/Zurich')
        good = solar.calendar(self.tmp, location, 2026)
        path = solar.cache_path(self.tmp, location, 2026)
        # A whole number too large for a float (external review of 2.1, F-005b) broke the check with an OverflowError
        # instead of leading to a new calendar; also as the sunrise a dawn read before it is checked against.
        for key, value in (('sunset', 0), ('sunrise', 'noon'), ('sunrise', 1e300), ('sunrise', 10**400),
                           ('sunset', -10**400), ('dawn', 10**400), ('dawn first, sunrise', 10**400)):
            with self.subTest(key=key, value=value):
                damaged = json.loads(json.dumps(good))
                today = damaged['days']['2026-06-21']
                if key.startswith('dawn first'):
                    damaged['days']['2026-06-21'] = today = dict(dawn=today['dawn'], sunrise=today['sunrise'],
                                                                 sunset=today['sunset'], dusk=today['dusk'])
                today[key.split(', ')[-1]] = value
                path.write_text(json.dumps(damaged))
                solar._calendar.cache_clear()
                self.assertEqual(solar.calendar(self.tmp, location, 2026), good)
                self.assertEqual(json.loads(path.read_text()), good)  # saved anew

    def test_sunrise_across_midnight_utc_is_found(self):
        # Astral 3.2 finds no sunrise on the day it moves back across 00:00 UTC; Delhi lost 17 May 2026 (Fable R-005).
        zone = ZoneInfo('Asia/Kolkata')
        delhi = place('Asia/Kolkata', 28.61, 77.21)
        days = [solar.day(self.tmp, delhi, dt.date(2026, 5, d)) for d in (16, 17, 18)]
        self.assertNotIn(None, days[1].values())
        sunrise = dt.datetime.fromtimestamp(days[1]['sunrise'], zone)
        self.assertLess(abs((sunrise - sunrise.replace(hour=5, minute=30, second=0)).total_seconds()), 180)
        self.assertLess(days[0]['sunrise'] + 86400 - 60, days[1]['sunrise'])
        self.assertLess(days[1]['sunrise'], days[2]['sunrise'] - 86400 + 60)

    def test_every_day_has_sun_times_away_from_the_poles(self):
        for lat in (-50, 0, 30, 45, 60):
            for lon in range(40, 140, 10):
                with self.subTest(lat=lat, lon=lon):
                    days = solar.build_calendar(place('UTC', lat, lon), 2026)['days']
                    self.assertEqual([d for d, events in days.items() if None in (events['sunrise'], events['sunset'])], [])

    def test_polar_days_stay_without_sun_times(self):
        days = solar.calendar(self.tmp, place('Arctic/Longyearbyen', 78.22, 15.65), 2026)['days']
        self.assertEqual(days['2026-06-21'], dict(sunrise=None, sunset=None, dawn=None, dusk=None))
        self.assertEqual(days['2026-12-21'], dict(sunrise=None, sunset=None, dawn=None, dusk=None))

    def test_twilight_comes_with_the_sun_times(self):
        # Zurich on midsummer day 2026: civil dawn 04:47, dusk 22:08 by the clock (the sun 6 degrees down).
        today = solar.day(self.tmp, place('Europe/Zurich', 47.37, 8.54), dt.date(2026, 6, 21))
        for key, hour, minute in (('dawn', 4, 47), ('dusk', 22, 8)):
            found = dt.datetime.fromtimestamp(today[key], ZoneInfo('Europe/Zurich'))
            self.assertLess(abs((found - found.replace(hour=hour, minute=minute, second=0)).total_seconds()), 240)
        self.assertLess(today['dawn'], today['sunrise'])
        self.assertLess(today['sunset'], today['dusk'])

    def test_a_day_with_a_sunrise_and_no_sunset_has_no_twilight(self):
        # Review 04.12. (F-001): next to the polar night Astral finds a sunrise but no sunset on some days; the dusk
        # beside the missing sunset broke the whole calendar of these places from the shipped place list.
        for zone, lat, lon, year in (('America/Cambridge_Bay', 67.827, -115.096, 2026), ('America/Iqaluit', 72.699, -77.960, 2026),
                                     ('America/Nuuk', 72.784, -56.149, 2027), ('Europe/Oslo', 69.314, 16.119, 2027),
                                     ('Europe/Oslo', 70.051, 24.972, 2027)):
            with self.subTest(zone=zone, lat=lat, year=year):
                days = solar.build_calendar(place(zone, lat, lon), year)['days']
                for date, events in days.items():
                    if None in (events['sunrise'], events['sunset']):
                        self.assertEqual((events['dawn'], events['dusk']), (None, None), date)

    def test_white_nights_have_no_twilight_times(self):
        # In Reykjavik the sun stays above 6 degrees down in midsummer: sun times, but no dawn or dusk.
        today = solar.day(self.tmp, place('Atlantic/Reykjavik', 64.15, -21.85), dt.date(2026, 6, 21))
        self.assertEqual((today['dawn'], today['dusk']), (None, None))
        self.assertNotIn(None, (today['sunrise'], today['sunset']))

    def test_twilight_is_always_on_its_side_of_the_sun(self):
        for zone, lat, lon in (('Europe/Zurich', 47.37, 8.54), ('Atlantic/Reykjavik', 64.15, -21.85),
                               ('America/Nome', 64.5, -165.4), ('Pacific/Kiritimati', 1.87, -157.4),
                               ('Asia/Kolkata', 28.61, 77.21)):
            with self.subTest(zone=zone):
                for date, today in solar.calendar(self.tmp, place(zone, lat, lon), 2026)['days'].items():
                    if today['dawn'] is not None:
                        self.assertTrue(0 < today['sunrise'] - today['dawn'] < 4 * 3600, date)
                    if today['dusk'] is not None:
                        self.assertTrue(0 < today['dusk'] - today['sunset'] < 4 * 3600, date)

    def test_a_calendar_without_twilight_is_made_again(self):
        location = place('Europe/Zurich')
        good = solar.calendar(self.tmp, location, 2026)
        old = json.loads(json.dumps(good)) | dict(version='astral-3.2-v3')
        for events in old['days'].values():
            del events['dawn'], events['dusk']
        solar.cache_path(self.tmp, location, 2026).write_text(json.dumps(old))
        solar._calendar.cache_clear()
        self.assertEqual(solar.calendar(self.tmp, location, 2026), good)


class OfflineZone(unittest.TestCase):
    def zone(self, system, lat, lon):
        with mock.patch.object(solar, 'system_timezone', return_value=system):
            return solar.zone_near(lat, lon)

    def test_at_home_the_computer_zone_stays(self):
        self.assertEqual(self.zone('Europe/Vienna', 47.07, 15.44), 'Europe/Vienna')
        self.assertEqual(self.zone('America/Chicago', 35.2, -101.8), 'America/Chicago')  # Texas panhandle
        self.assertEqual(self.zone('Asia/Shanghai', 43.8, 87.6), 'Asia/Shanghai')        # Xinjiang

    def test_neighbouring_clock_stays(self):
        self.assertEqual(self.zone('Europe/Berlin', 51.5, -0.1), 'Europe/Berlin')

    def test_far_away_the_place_decides(self):
        self.assertEqual(self.zone('Europe/Berlin', 40.71, -74.0), 'America/New_York')
        self.assertEqual(self.zone('Europe/Berlin', 35.68, 139.69), 'Asia/Tokyo')
        self.assertEqual(self.zone('America/New_York', 21.3, -157.86), 'Pacific/Honolulu')
        self.assertEqual(self.zone(None, 48.2, 16.37), 'Europe/Vienna')


class Distance(unittest.TestCase):
    def test_opposite_points(self):
        # Antigravity I-003: rounding may push the haversine term just past 1; that is half the earth, not an error.
        self.assertAlmostEqual(solar._km(0, 0, 0, 180), 6371 * 3.141592653589793, places=3)
        with mock.patch.object(solar.math, 'sin', lambda x: 1.0000000000000002):
            self.assertAlmostEqual(solar._km(0, 0, 0, 180), 6371 * 3.141592653589793, places=3)


class Wifi(TempCase):
    MAC = r'A0\:BB\:CC\:DD\:EE\:0'

    def nearby(self, *lines):
        done = subprocess.CompletedProcess([], 0, stdout='\n'.join(lines) + '\n', stderr='')
        with mock.patch.object(solar.subprocess, 'run', return_value=done):
            return {p['macAddress'] for p in solar.nearby_wifi()}

    def test_nomap_is_skipped_in_any_case(self):
        found = self.nearby(f'Home_nomap:{self.MAC}1:70', f'Home_NOMAP:{self.MAC}2:70',
                            f'Home_NoMap:{self.MAC}3:70', f'Home:{self.MAC}4:70')
        self.assertEqual(found, {'a0:bb:cc:dd:ee:04'})

    def test_escaped_names(self):
        self.assertEqual(self.nearby(rf'Ends\\:{self.MAC}1:70', rf'Colon\:name:{self.MAC}2:60', rf':{self.MAC}3:50', 'broken', r'a\:b:c'),
                         {'a0:bb:cc:dd:ee:01', 'a0:bb:cc:dd:ee:02', 'a0:bb:cc:dd:ee:03'})

    def test_lowercase_addresses_count_too(self):
        # NetworkManager writes them in capitals today; a lowercase listing must not drop every network (F-006).
        self.assertEqual(self.nearby(r'Home:a0\:bb\:cc\:dd\:ee\:ff:70', r'Cafe:A0\:BB\:CC\:DD\:EE\:0f:60'),
                         {'a0:bb:cc:dd:ee:ff', 'a0:bb:cc:dd:ee:0f'})

    def test_random_addresses_are_not_sent(self):
        # Locally administered addresses (second hex digit 2, 6, A or E) are made up by phone hotspots and
        # similar: they say nothing about the place and are not sent to BeaconDB.
        lines = [f'N{n}:{mac}:70' for n, mac in enumerate(
            (r'A2\:BB\:CC\:DD\:EE\:01', r'a6\:bb\:cc\:dd\:ee\:02', r'0A\:BB\:CC\:DD\:EE\:03',
             r'0e\:BB\:CC\:DD\:EE\:04', r'02\:BB\:CC\:DD\:EE\:05', r'06\:BB\:CC\:DD\:EE\:06',
             r'A0\:BB\:CC\:DD\:EE\:07', r'00\:BB\:CC\:DD\:EE\:08', r'F4\:BB\:CC\:DD\:EE\:09',
             r'B8\:BB\:CC\:DD\:EE\:0A', r'03\:BB\:CC\:DD\:EE\:0B', r'07\:BB\:CC\:DD\:EE\:0C'))]
        self.assertEqual(self.nearby(*lines), {'a0:bb:cc:dd:ee:07', '00:bb:cc:dd:ee:08', 'f4:bb:cc:dd:ee:09',
                                               'b8:bb:cc:dd:ee:0a', '03:bb:cc:dd:ee:0b', '07:bb:cc:dd:ee:0c'})

    def test_networkmanager_does_not_scan_again(self):
        done = subprocess.CompletedProcess([], 0, stdout='', stderr='')
        with mock.patch.object(solar.subprocess, 'run', return_value=done) as run:
            solar.nearby_wifi()
        command = run.call_args.args[0]
        self.assertEqual(command[-2:], ['--rescan', 'no'])
        self.assertEqual(command[:4], ['nmcli', '-t', '-e', 'yes'])

    def test_too_few_networks_after_the_random_ones_are_left_out_says_why(self):
        listing = subprocess.CompletedProcess([], 0, stdout='\n'.join(
            ['Phone:A2\\:BB\\:CC\\:DD\\:EE\\:01:70', 'Home:A0\\:BB\\:CC\\:DD\\:EE\\:02:70']) + '\n', stderr='')
        with mock.patch.object(solar.subprocess, 'run', return_value=listing), \
             self.assertRaisesRegex(ValueError, r'^Not enough Wi-Fi networks nearby to find this place: phone hotspots and '
                                                r'networks with changing addresses are not used\. Search for your city instead\.$'):
            solar.locate_wifi()

    def test_too_few_networks_without_random_ones_keeps_the_old_message(self):
        listing = subprocess.CompletedProcess([], 0, stdout='Home:A0\\:BB\\:CC\\:DD\\:EE\\:02:70\n', stderr='')
        with mock.patch.object(solar.subprocess, 'run', return_value=listing), \
             self.assertRaisesRegex(ValueError, r'^Not enough Wi-Fi networks nearby to find this place\. Search for your city instead\.$'):
            solar.locate_wifi()

    def test_place_abroad_gets_its_own_zone(self):
        data = json.dumps(dict(location=dict(lat=40.7123, lng=-74.0061))).encode()
        reply = mock.MagicMock()
        reply.__enter__.side_effect = lambda: io.BytesIO(data)
        points = [dict(macAddress='aa', signalStrength=-50)] * 2
        with mock.patch.object(solar, 'nearby_wifi', return_value=points), \
             mock.patch.object(solar.OPENER, 'open', return_value=reply) as sent, \
             mock.patch.object(solar, 'system_timezone', return_value='Europe/Zurich'):
            location = solar.locate_wifi()
        self.assertEqual(location['timezone'], 'America/New_York')
        self.assertEqual((location['latitude'], location['longitude']), (40.71, -74.01))
        body = json.loads(sent.call_args.args[0].data)
        self.assertEqual(set(body), {'considerIp', 'wifiAccessPoints'})
        self.assertFalse(body['considerIp'])


class SearchCache(TempCase):
    def test_damaged_entries_do_not_break_searches(self):
        path = self.tmp / 'search-cache.json'
        for damage in ({'bad': []}, {'bad': None, 'worse': ['x', 1]}, {'bad': [None, []]}, {'bad': [1, 2, 3]}):
            with self.subTest(damage=damage):
                path.write_text(json.dumps(damage))
                solar._cache(self.tmp, 'key', [1])
                self.assertEqual(solar._cache(self.tmp, 'key'), [1])
                self.assertEqual(set(json.loads(path.read_text())), {'key'})

    def test_a_cache_nested_too_deeply_does_not_break_searches(self):
        # robustheit-3: RecursionError is no ValueError.
        path = self.tmp / 'search-cache.json'
        path.write_text('[' * 200000)
        self.assertIsNone(solar._cache(self.tmp, 'key'))
        solar._cache(self.tmp, 'key', [1])
        self.assertEqual(solar._cache(self.tmp, 'key'), [1])

    def test_a_damaged_search_file_leaves_when_read(self):
        # External review of 2.1, F-011: a file that could not be read as a whole kept a typed address in its first
        # part for good, and the panel hid "Forget searches" because it found no searches in it.
        path = self.tmp / 'search-cache.json'
        address = json.dumps({'5:0::Some Street 12, Some Town': [dt.datetime.now().timestamp(), [dict(name='x')]]})
        for name, text in (('cut off', address[:-7]), ('a list', '[1, 2]'), ('nested too deeply', '[' * 200000),
                           ('not UTF-8', b'\xff\xfe{}')):
            with self.subTest(name):
                path.write_bytes(text) if isinstance(text, bytes) else path.write_text(text)
                self.assertFalse(solar.has_searches(self.tmp))
                self.assertFalse(path.exists())

    def test_a_damaged_answer_does_not_break_the_search(self):
        # Review of 1.9.2: an answer of strings instead of places broke every online search for that text for 30 days.
        self.patch(solar, 'system_country', lambda: None)
        (self.tmp / 'search-cache.json').write_text(json.dumps({'5:0::zzqx': [dt.datetime.now().timestamp(), ['x']]}))
        asked = []
        self.patch(solar, '_open_meteo', lambda name, deadline=None: asked.append(name) or [])
        solar.find_locations('zzqx', self.tmp, online=True, osm=False)
        self.assertEqual(asked, ['zzqx'])  # asked again instead of the damaged answer

    def test_lock_files_are_not_emptied_or_followed(self):
        # Review of 1.9.2: search-cache.lock was opened with 'w', and both locks followed a link put in their place.
        other = self.tmp / 'other'
        other.write_text('keep\n')
        (self.tmp / 'search-cache.lock').symlink_to(other)
        with self.assertRaises(OSError), solar._CacheLock(self.tmp):
            pass
        (self.tmp / 'nominatim.lock').symlink_to(other)
        with self.assertRaises(OSError):
            solar._polite_wait(self.tmp)
        # Fable on 1.9.2: online-search.lock too.
        (self.tmp / 'online-search.lock').symlink_to(self.tmp / 'nowhere')
        with self.assertRaises(ValueError), solar._held_search(self.tmp, solar._folder(self.tmp)):
            pass
        self.assertFalse((self.tmp / 'nowhere').exists())
        self.assertEqual(other.read_text(), 'keep\n')
        (self.tmp / 'search-cache.lock').unlink()
        (self.tmp / 'search-cache.lock').write_text('x')
        with solar._CacheLock(self.tmp):
            pass
        self.assertEqual((self.tmp / 'search-cache.lock').read_text(), 'x')

    def test_the_cache_lock_is_taken_once_and_held_the_whole_time(self):
        # Antigravity release review 14.12., F-002: _cache() entered its lock a second time with `with lock:`. That
        # opened the lock file again and dropped the first handle unclosed, which let the lock go for a moment.
        opened, real = [], solar._lock_file
        self.patch(solar, '_lock_file', lambda path, mode: opened.append(path) or real(path, mode))
        with warnings.catch_warnings():
            warnings.simplefilter('error', ResourceWarning)
            solar._cache(self.tmp, 'key', [1])
            self.assertEqual(solar._cache(self.tmp, 'key'), [1])
        self.assertEqual(len(opened), 2)  # one lock file opened per call

    def test_damaged_hit_is_a_miss(self):
        (self.tmp / 'search-cache.json').write_text(json.dumps({'key': ['yesterday', [1]]}))
        self.assertIsNone(solar._cache(self.tmp, 'key'))

    def test_without_a_cache_folder_the_result_comes_back(self):
        # A search without a cache folder must return what it found, not None (F-006).
        self.assertEqual(solar._cache(None, 'key', [1]), [1])
        self.assertIsNone(solar._cache(None, 'key'))

    def test_keeps_the_hundred_newest(self):
        for n in range(105):
            solar._cache(self.tmp, str(n), [n])
        kept = json.loads((self.tmp / 'search-cache.json').read_text())
        self.assertEqual(len(kept), 100)
        self.assertIn('104', kept)
        self.assertNotIn('0', kept)

    def test_old_entries_leave_on_the_next_write(self):
        # The README promises 30 days; typed searches stayed until a hundred newer ones pushed them out (Fable R-012).
        old = dt.datetime.now().timestamp() - (solar.SEARCH_CACHE_DAYS * 86400 + 60)
        (self.tmp / 'search-cache.json').write_text(json.dumps({'old': [old, [1]], 'recent': [old + 7200, [2]]}))
        solar._cache(self.tmp, 'new', [3])
        self.assertEqual(set(json.loads((self.tmp / 'search-cache.json').read_text())), {'recent', 'new'})

    def test_postal_code_is_asked_again_in_another_country(self):
        # The cache key left out the country the postal code was looked up in (Neon F-008).
        def nominatim(query, country=None):
            return [dict(name=f'{query} {country}', latitude=47.0 if country == 'CH' else 50.0, longitude=8.0,
                         timezone='Europe/Zurich' if country == 'CH' else 'Europe/Berlin', country=country)]
        found = []
        for country in ('CH', 'DE', 'CH'):
            with mock.patch.object(solar, 'system_country', return_value=country), \
                 mock.patch.object(places, 'search', return_value=[]), \
                 mock.patch.object(solar, '_nominatim', side_effect=lambda q, c=None, *_: nominatim(q, c)) as asked, \
                 mock.patch.object(solar, '_open_meteo', return_value=[]):
                found.append(solar.find_locations('8001', self.tmp, online=True, osm=True)[0][0]['name'])
                found.append(asked.call_count)
        self.assertEqual(found, ['8001 CH', 1, '8001 DE', 1, '8001 CH', 0])


class Calendars(TempCase):
    def test_other_places_and_old_years_are_removed(self):
        # Every place and year kept its own file for ever, about 25 KB each (Fable R-012).
        home, away = place('Europe/Zurich'), place('Atlantic/Reykjavik')
        solar.calendar(self.tmp, away, 2026)
        for year in (2022, 2024, 2025, 2026):
            solar.calendar(self.tmp, home, year)
        (solar.cache_path(self.tmp, home, 2026).parent / 'notes.txt').write_text('not a calendar')
        solar.calendar(self.tmp, home, 2027)
        folders = list((self.tmp / 'calendars').iterdir())
        self.assertEqual(folders, [solar.cache_path(self.tmp, home, 2027).parent])
        self.assertEqual(sorted(p.name for p in folders[0].iterdir()), ['2025.json', '2026.json', '2027.json', 'notes.txt'])

    def test_a_calendar_nested_too_deeply_is_built_again(self):
        # robustheit-3: RecursionError is no ValueError.
        home = place('Europe/Zurich')
        path = solar.cache_path(self.tmp, home, 2026)
        path.parent.mkdir(parents=True)
        path.write_text('[' * 200000)
        self.assertEqual(len(solar.calendar(self.tmp, home, 2026)['days']), 365)
        self.assertEqual(len(json.loads(path.read_text())['days']), 365)

    def test_a_calendar_that_cannot_be_saved_is_still_used(self):
        # The saved file is only a cache: a full disk, or a folder another process just removed, must not stop Sunshift.
        with mock.patch.object(solar, '_write', side_effect=OSError('No space left on device')):
            days = solar.calendar(self.tmp, place('Europe/Zurich'), 2026)['days']
        self.assertEqual(len(days), 365)


class Postal(unittest.TestCase):
    YES = ('8001', '1012 JS', '1012js', 'K1A 0B1', 'SW1A 1AA', '114 55', '8001,')
    NO = ('', ', ,', 'Zurich', '8001 Zurich', 'Route 66', 'Paris 7e')

    def test_postal_codes(self):
        for text in self.YES:
            with self.subTest(text=text):
                self.assertTrue(solar.is_postal(text))

    def test_other_text(self):
        for text in self.NO:
            with self.subTest(text=text):
                self.assertFalse(solar.is_postal(text))


class Nominatim(TempCase):
    ITEMS = [dict(lat=str(35 + n), lon='-100', display_name=f'Springfield {n}, USA', address=dict(country_code='us')) for n in range(6)]

    def test_time_zones_come_from_the_place_list_without_the_network(self):
        # 1.8.1 asked Open-Meteo for the zone of every result in a country with several clocks.
        with mock.patch.object(solar, '_fetch_json', return_value=self.ITEMS), \
             mock.patch.object(solar.OPENER, 'open', side_effect=AssertionError('asked the network')):
            found = solar._nominatim('Springfield', root=self.tmp)
        self.assertEqual([p['name'] for p in found], [f'Springfield {n}, USA' for n in range(6)])
        self.assertEqual({p['timezone'] for p in found}, {'America/Chicago'})

    def test_without_the_place_list_zone_tab_answers(self):
        with mock.patch.object(solar, '_fetch_json', return_value=self.ITEMS[:1]), \
             mock.patch.object(places, 'available', return_value=False):
            # zone.tab knows main cities only: Denver is nearest to this spot in the Texas panhandle.
            self.assertEqual(solar._nominatim('Springfield', root=self.tmp)[0]['timezone'], 'America/Denver')

    def test_no_results(self):
        with mock.patch.object(solar, '_fetch_json', return_value=[]):
            self.assertEqual(solar._nominatim('Nowhere', root=self.tmp), [])


class Suggestion(TempCase):
    def weather(self, value):
        path = self.tmp / 'xdg/omarchy/settings/weather.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        self.env(XDG_STATE_HOME=str(self.tmp / 'xdg'))

    def test_a_weather_file_nested_too_deeply_suggests_nothing(self):
        # robustheit-3: RecursionError is no ValueError.
        self.weather('[' * 200000)
        self.assertIsNone(solar.weather_suggestion())

    def test_weather_place_comes_first(self):
        self.weather(dict(name='Springfield', latitude=39.78123, longitude=-89.65))
        with mock.patch.object(solar, 'system_timezone', return_value='America/Chicago'), \
             mock.patch.object(solar, '_fetch_json', side_effect=AssertionError('network')):
            found = solar.suggestion()
        self.assertEqual((found['name'], found['timezone'], found['source']), ('Springfield', 'America/Chicago', 'weather'))
        self.assertEqual((found['latitude'], found['longitude']), (39.78, -89.65))
        solar.validate_location(found)

    def test_time_zone_without_a_usable_weather_place(self):
        for value in ('', 'no json', '[]', {}, dict(name='X'), dict(name='', latitude=1, longitude=1),
                      dict(name='X', latitude='1', longitude=1), dict(name='X', latitude=95, longitude=1),
                      dict(name=5, latitude=1, longitude=1)):
            with self.subTest(value=value):
                self.weather(value)
                with mock.patch.object(solar, 'system_timezone', return_value='Europe/Vienna'):
                    found = solar.suggestion()
                self.assertEqual((found['name'], found['source']), ('Vienna', 'timezone'))

    def test_nothing_to_suggest(self):
        self.env(XDG_STATE_HOME=str(self.tmp / 'none'))
        with mock.patch.object(solar, 'system_timezone', return_value=None):
            self.assertIsNone(solar.suggestion())


class UserAgent(unittest.TestCase):
    def test_names_the_current_version(self):
        version = (ROOT / 'share/VERSION').read_text().strip()
        self.assertTrue(solar.USER_AGENT.startswith(f'Sunshift/{version} '))
        self.assertNotIn('Sunshift/1', (ROOT / 'share/solar.py').read_text())



class QuickStart(unittest.TestCase):
    def test_network_modules_load_only_when_going_online(self):
        # They took about a third of a second on every call: each key press, each panel refresh.
        heavy = ['http.client', 'urllib.request', 'concurrent.futures', 'email']
        code = ('import sys; sys.path.insert(0, sys.argv[1]); import sunshift; '
                f'print([m for m in {heavy!r} if m in sys.modules])')
        done = subprocess.run([sys.executable, '-c', code, str(ROOT / 'share')], capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.strip(), '[]')

    def test_astral_loads_only_for_a_new_calendar(self):
        # Astral took a good part of the start of every key press and panel refresh (Neon F-004, Carbon F-019,
        # Fable R-016). Reading settings with a location, and a saved calendar, do without it.
        code = ('import sys, datetime; sys.path.insert(0, sys.argv[1]); import sunshift, solar; '
                'c = sunshift.validate(dict(mode="solar", location=dict(name="Zurich", latitude=47.37, longitude=8.54, '
                'timezone="Europe/Zurich"))); sunshift.STATE = sys.argv[2]; '
                'solar.day(sys.argv[2], c["location"], datetime.date(2026, 6, 21)); '
                'print("astral" in sys.modules)')
        with tempfile.TemporaryDirectory() as state:
            runs = [subprocess.run([sys.executable, '-c', code, str(ROOT / 'share'), state], capture_output=True,
                                   text=True, check=True).stdout.strip() for _ in range(2)]
        self.assertEqual(runs, ['True', 'False'])
        done = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv[1]); import sunshift; '
                               'print([m for m in ("astral", "urllib.parse") if m in sys.modules])',
                               str(ROOT / 'share')], capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout.strip(), '[]')

    def test_the_opener_is_built_once_on_first_use(self):
        with mock.patch.object(solar._LazyOpener, 'real', None), \
             mock.patch.object(solar, '_build_opener', wraps=solar._build_opener) as build:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    solar.OPENER.open('not a url')
            self.assertEqual(build.call_count, 1)



class Strictness(TempCase):
    """Gaps a mutation run (mutmut, 29.11.2026) found: changes to these lines went unnoticed by every test."""

    def test_a_saved_calendar_must_match_place_year_and_version(self):
        vienna, linz = place('Europe/Vienna', 48.21, 16.37), place('Europe/Vienna', 48.31, 14.29)
        saved = solar.build_calendar(vienna, 2026)
        self.assertTrue(solar.valid_calendar(saved, vienna, 2026))
        # After a move within the same year the old sun times must not be used, nor last year's at the same place.
        self.assertFalse(solar.valid_calendar(saved, linz, 2026))
        self.assertFalse(solar.valid_calendar(saved, vienna, 2027))
        self.assertFalse(solar.valid_calendar(saved | dict(version='old'), vienna, 2026))

    def test_the_place_search_asks_openstreetmap_for_the_typed_text(self):
        from urllib.parse import parse_qs, urlsplit
        for country, codes in ((None, None), ('DE', ['de'])):
            with self.subTest(country=country), mock.patch.object(solar, '_fetch_json', return_value=[]) as fetch:
                solar._nominatim('Springfield 1', country, self.tmp)
            url = urlsplit(fetch.call_args.args[0])
            self.assertEqual(f'{url.scheme}://{url.netloc}{url.path}', solar.NOMINATIM_URL)
            asked = parse_qs(url.query)
            self.assertEqual((asked['q'], asked['format'], asked['limit']), (['Springfield 1'], ['jsonv2'], ['6']))
            self.assertEqual(asked.get('countrycodes'), codes)

    def test_wifi_networks_come_from_networkmanager_without_names(self):
        done = subprocess.CompletedProcess([], 0, stdout='Home:A0\\:BB\\:CC\\:DD\\:EE\\:01:70\n', stderr='')
        with mock.patch.object(solar.subprocess, 'run', return_value=done) as run:
            self.assertEqual(solar.nearby_wifi(), [dict(macAddress='a0:bb:cc:dd:ee:01', signalStrength=-65)])
        self.assertEqual(run.call_args.args[0], ['nmcli', '-t', '-e', 'yes', '-f', 'SSID,BSSID,SIGNAL', 'device', 'wifi', 'list', '--rescan', 'no'])
        self.assertEqual(run.call_args.kwargs, dict(capture_output=True, text=True, timeout=15, check=True))
        with mock.patch.object(solar.subprocess, 'run', side_effect=FileNotFoundError), \
             self.assertRaisesRegex(ValueError, r'^Wi-Fi location needs NetworkManager \(nmcli\), which is not available\.$'):
            solar.nearby_wifi()

    def test_search_text_length(self):
        past = RuntimeError('past the length check')
        with mock.patch.object(solar, 'system_country', side_effect=past):
            # Spaces collapse before counting: 'a' + 200 spaces + 'b' is 202 characters typed, 3 counted.
            for text in ('ab', '  a  b  ', 'a ' * 80, 'x' * 160, 'a' + ' ' * 200 + 'b'):
                with self.subTest(text=text), self.assertRaises(RuntimeError):
                    solar.find_locations(text, self.tmp)
            for text in ('a', ' a ', 'x' * 161):
                with self.subTest(text=text), self.assertRaisesRegex(
                        ValueError, r'^Enter a city, district or postal code \(at least 2 characters\)\.$'):
                    solar.find_locations(text, self.tmp)

    def test_coordinates_too_large_for_a_float_are_refused_as_invalid(self):
        # External review of 2.1, F-005b: a whole number of 400 digits raised an OverflowError in the check, which no
        # reader of the settings caught, instead of the message about invalid coordinates.
        for key, value in (('latitude', 10**400), ('latitude', -10**400), ('longitude', 10**400),
                           ('longitude', -10**400), ('latitude', float('nan')), ('longitude', float('inf'))):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, r'^Invalid location coordinates\.$'):
                solar.validate_location(dict(place('Europe/Berlin', 52.5, 13.4), **{key: value}))

    def test_messages_the_panel_shows(self):
        with self.assertRaisesRegex(ValueError, r'^Choose a location first\.$'):
            solar.validate_location(None)
        with mock.patch.object(solar, 'nearby_wifi', return_value=[dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-65)]), \
             self.assertRaisesRegex(ValueError, r'^Not enough Wi-Fi networks nearby to find this place\. Search for your city instead\.$'):
            solar.locate_wifi()


def spot(name, lat, lon, country='CH'):
    return dict(name=name, latitude=lat, longitude=lon, timezone='Europe/Zurich', country=country)


def reply(payload):
    """An answer that can be read in parts like a real one, afresh each time it is opened."""
    answer = mock.MagicMock()
    data = json.dumps(payload).encode()
    answer.__enter__.side_effect = lambda: io.BytesIO(data)
    return answer


class Dripping:
    """A server that sends one byte every few seconds: each read is within the socket's timeout, the whole is not."""
    def __init__(self, clock, seconds=4):
        self.clock, self.seconds = clock, seconds

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read1(self, size=-1):
        self.clock[0] += self.seconds
        return b' '

    read = read1


class Limits(unittest.TestCase):
    """Marketplace review of 1.9.0 (#16856): the socket timeout bounded each read, not the whole lookup, and a
    redirect could take the typed text to another host."""

    def test_a_dripping_search_answer_ends_at_the_deadline(self):
        clock = [1000.]
        with mock.patch.object(solar.time, 'monotonic', side_effect=lambda: clock[0]), \
             mock.patch.object(solar.OPENER, 'open', return_value=Dripping(clock)), \
             self.assertRaisesRegex(OSError, 'too long'):
            solar._fetch_json('https://example.test/', 'Test', deadline=1000. + solar.SEARCH_SECONDS)
        self.assertLessEqual(clock[0] - 1000, solar.SEARCH_SECONDS + 4)

    def test_a_dripping_wifi_answer_ends_too(self):
        clock = [1000.]
        with mock.patch.object(solar.time, 'monotonic', side_effect=lambda: clock[0]), \
             mock.patch.object(solar, 'nearby_wifi', return_value=[dict(macAddress='aa', signalStrength=-50)] * 2), \
             mock.patch.object(solar.OPENER, 'open', return_value=Dripping(clock)), \
             self.assertRaisesRegex(ValueError, r'^Wi-Fi location is unavailable right now\.'):
            solar.locate_wifi()
        self.assertLessEqual(clock[0] - 1000, solar.WIFI_SECONDS + 4)

    def test_the_wifi_lookup_has_a_whole_time_limit(self):
        seen = []

        def slow(request, timeout):
            seen.append(timeout)
            raise TimeoutError('timed out')
        with mock.patch.object(solar, 'nearby_wifi', return_value=[dict(macAddress='aa', signalStrength=-50)] * 2), \
             mock.patch.object(solar.OPENER, 'open', side_effect=slow), self.assertRaises(ValueError):
            solar.locate_wifi()
        self.assertLessEqual(seen[0], solar.WIFI_SECONDS)

    def test_a_hanging_connection_ends_at_the_deadline(self):
        # Review 05.12. (F-002): the socket's own timeout came on top of the 20 seconds; the whole now has one limit.
        release = threading.Event()
        self.addCleanup(release.set)
        began = time.monotonic()
        with mock.patch.object(solar.OPENER, 'open', side_effect=lambda *a, **k: release.wait(10)), \
             self.assertRaisesRegex(OSError, 'too long'):
            solar._fetch_json('https://example.test/', 'Test', deadline=time.monotonic() + 2)
        self.assertLess(time.monotonic() - began, 5)

    def test_the_wifi_limit_includes_listing_the_networks(self):
        # Review 05.12. (F-005): nmcli may take 15 seconds before the 20 started.
        release = threading.Event()
        self.addCleanup(release.set)
        began = time.monotonic()
        with mock.patch.object(solar, 'WIFI_SECONDS', 0.3), \
             mock.patch.object(solar, 'nearby_wifi', side_effect=lambda: release.wait(10) and []), \
             self.assertRaisesRegex(ValueError, r'^Wi-Fi location is unavailable right now\.'):
            solar.locate_wifi()
        self.assertLess(time.monotonic() - began, 5)

    def test_redirects_are_not_followed(self):
        import urllib.error
        import urllib.request
        opener = solar._build_opener()
        handlers = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
        self.assertTrue(handlers)
        request = urllib.request.Request('https://geocoding-api.open-meteo.com/v1/search?name=Bern')
        for handler in handlers:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                handler.redirect_request(request, None, 302, 'Found', {}, 'http://elsewhere.test/?name=Bern')
            caught.exception.close()
            self.assertIsInstance(caught.exception, OSError)  # counts as a network failure like any other


class SearchFlow(TempCase):
    """The network part of the place search, when the place list on this computer finds nothing
    (analysis S-1, S-2, T-05)."""
    BERN = [spot('Bern', 46.95, 7.45)]
    CACHE = 'search-cache.json'

    def search(self, query='Bern', country='CH', nominatim=None, meteo=None, offline=(), online=True, osm=True):
        nominatim = nominatim if nominatim is not None else self.BERN
        meteo = meteo if meteo is not None else self.BERN
        with mock.patch.object(solar, 'system_country', return_value=country), \
             mock.patch.object(places, 'search', return_value=list(offline)), \
             mock.patch.object(solar, '_nominatim', side_effect=nominatim if isinstance(nominatim, BaseException) else None,
                               return_value=None if isinstance(nominatim, BaseException) else nominatim) as osm_asked, \
             mock.patch.object(solar, '_open_meteo', side_effect=meteo if isinstance(meteo, BaseException) else None,
                               return_value=None if isinstance(meteo, BaseException) else meteo) as weather:
            found = solar.find_locations(query, self.tmp, online=online, osm=osm)[0]
        return found, osm_asked, weather

    def test_found_on_this_computer_asks_nobody(self):
        found, osm, weather = self.search(offline=[spot('Bern, Bern, Switzerland', 46.95, 7.45)], online=False)
        self.assertEqual([p['name'] for p in found], ['Bern, Bern, Switzerland'])
        self.assertEqual((osm.call_count, weather.call_count), (0, 0))
        self.assertFalse((self.tmp / self.CACHE).exists())

    def test_an_ordinary_search_stays_on_this_computer_also_when_the_list_finds_nothing(self):
        # Marketplace review of 1.8.7: Enter sent the typed text to Open-Meteo when the list found nothing, while the
        # panel says the ordinary search is local. The network only on "Search online"; a saved answer is not used either.
        self.search(online=True)  # an answer of the network saved before
        found, osm, weather = self.search(online=False)
        self.assertEqual(found, [])
        self.assertEqual((osm.call_count, weather.call_count), (0, 0))

    def test_search_online_adds_the_network_after_the_list(self):
        found, osm, weather = self.search(offline=[spot('Bern, Switzerland', 46.95, 7.45)], online=True,
                                          meteo=[spot('Bern', 46.95, 7.45), spot('Bernex', 46.18, 6.07)])
        self.assertEqual([p['name'] for p in found], ['Bern, Switzerland', 'Bernex'])  # the same Bern only once
        self.assertEqual((osm.call_count, weather.call_count), (1, 1))

    def test_search_online_shows_what_the_network_found(self):
        # Review 01.12.: with six places from the list, the network's answer was cut off and the button did nothing.
        many = [spot(f'Springfield {n}', 30.0 + n, -90.0, 'US') for n in range(8)]
        found, *_ = self.search('Springfield', 'US', offline=many, online=True, meteo=[spot('Springfield Hamlet', 50.0, 8.0)])
        names = [p['name'] for p in found]
        self.assertEqual(names[:3], ['Springfield 0', 'Springfield 1', 'Springfield 2'])
        self.assertIn('Springfield Hamlet', names)

    def test_a_damaged_place_list_leaves_the_network(self):
        import sqlite3
        for damage in (sqlite3.DatabaseError('file is not a database'), ValueError("invalid literal for int(): 'x'"),
                       EOFError('Compressed file ended'), PermissionError('read-only')):
            with self.subTest(damage=damage), mock.patch.object(solar, 'system_country', return_value='CH'), \
                 mock.patch.object(places, 'search', side_effect=damage), \
                 mock.patch.object(places, 'connect', side_effect=damage), \
                 mock.patch.object(solar, '_open_meteo', return_value=self.BERN):
                # Said, not "no results" (Astra on 2.0, A17); the network only when asked, and it still helps.
                with self.assertRaisesRegex(ValueError, '^The place list on this computer could not be read'):
                    solar.find_locations('Bern', self.tmp)
                self.assertEqual([p['name'] for p in solar.find_locations('Bern', self.tmp, online=True)[0]], ['Bern'])
                with self.assertRaisesRegex(ValueError, '^The place list on this computer could not be read'):
                    solar.suggest_locations('Bern')
                self.assertEqual(solar._offline_zone('CH', 46.9, 7.4), 'Europe/Zurich')

    def test_a_place_list_that_cannot_be_read_says_so_in_a_word_the_panel_reads(self):
        # External review of 2.1, F-010: the panel advised "Search online" for such a list but hid the button. The
        # answer says unreadable, in every language, so the panel can offer it; other errors do not.
        import sunshift
        with mock.patch.object(places, 'available', return_value=False):
            for search in (lambda: dict(results=solar.find_locations('Bern', self.tmp)[0]),
                           lambda: dict(results=solar.suggest_locations('Bern'), live=True)):
                out = io.StringIO()
                with self.subTest(search=search), contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                    sunshift.answer(search)
                shown = json.loads(out.getvalue())
                self.assertEqual((shown['ok'], shown.get('unreadable')), (False, True))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            sunshift.answer(lambda: solar.find_locations('B', self.tmp))
        self.assertNotIn('unreadable', json.loads(out.getvalue()))

    def test_a_damaged_place_list_and_no_place_online_is_said(self):
        import sqlite3
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', side_effect=sqlite3.DatabaseError('no such column: n.key')), \
             mock.patch.object(solar, '_open_meteo', return_value=[]):
            with self.assertRaisesRegex(ValueError, '^The place list on this computer could not be read'):
                solar.find_locations('Nowhereville', self.tmp, online=True)

    def test_no_places_in_a_whole_list_stays_no_places(self):
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]):
            self.assertEqual(solar.find_locations('Nowhereville', self.tmp)[0], [])
            self.assertEqual(solar.suggest_locations('Nowhereville'), [])

    def test_a_missing_file_of_the_place_list_is_said_not_no_places(self):
        # Codex release review 15.12., F-006: with a file of the list missing the search found nothing, and the panel
        # said the place is not in the list and offered the online search.
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'DATA', self.tmp / 'missing'), \
             mock.patch.object(solar, '_open_meteo', return_value=self.BERN), contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(places.available())
            with self.assertRaisesRegex(ValueError, '^The place list on this computer could not be read'):
                solar.find_locations('Bern', self.tmp)
            with self.assertRaisesRegex(ValueError, '^The place list on this computer could not be read'):
                solar.suggest_locations('Bern')
            self.assertEqual([p['name'] for p in solar.find_locations('Bern', self.tmp, online=True)[0]], ['Bern'])

    def test_openstreetmap_only_when_switched_on(self):
        _, osm, weather = self.search(osm=False)
        self.assertEqual((osm.call_count, weather.call_count), (0, 1))

    def test_a_partial_answer_is_not_remembered(self):
        for down in ('nominatim', 'meteo'):
            with self.subTest(down=down):
                found, *_ = self.search(**{down: OSError('down')})
                self.assertEqual([p['name'] for p in found], ['Bern'])
                self.assertFalse((self.tmp / self.CACHE).exists())

    def test_a_complete_answer_is_remembered_and_can_be_forgotten(self):
        self.search()
        self.assertEqual(len(json.loads((self.tmp / self.CACHE).read_text())), 1)
        self.assertTrue(solar.has_searches(self.tmp))
        _, osm, weather = self.search(nominatim=OSError('down'), meteo=OSError('down'))  # served from the cache
        self.assertEqual((osm.call_count, weather.call_count), (0, 0))
        solar.forget_searches(self.tmp)  # F-023
        self.assertFalse((self.tmp / self.CACHE).exists())
        self.assertFalse(solar.has_searches(self.tmp))
        solar.forget_searches(self.tmp)  # nothing left: no error

    def test_the_answer_says_whether_the_network_was_asked(self):
        # Review 01.12. (F-002): Enter that went online because the list found nothing must not offer
        # "Search online" again, which would only repeat the saved answer.
        # Since the marketplace review of 1.8.7 only "Search online" asks it, also when the list finds nothing.
        cases = [(dict(offline=[spot('Bern, Switzerland', 46.95, 7.45)]), False, False),
                 (dict(), False, False),  # the list finds nothing: the panel then offers "Search online"
                 (dict(), True, True),  # "Search online": the network is asked
                 (dict(), True, True)]  # the same text again: served from the saved answer of the network
        for options, asked, online in cases:
            with mock.patch.object(solar, 'system_country', return_value='CH'), \
                 mock.patch.object(places, 'search', return_value=list(options.get('offline', ()))), \
                 mock.patch.object(solar, '_open_meteo', return_value=self.BERN):
                self.assertIs(solar.find_locations('Bern', self.tmp, online=asked)[1], online)

    def test_search_online_without_the_network_says_so(self):
        # Review 01.12. (F-001): the button showed the list's places again as if the network had answered.
        with self.assertRaisesRegex(ValueError, r'^Location search is unavailable\. Check your connection'):
            self.search(offline=[spot('Bern, Switzerland', 46.95, 7.45)], online=True,
                        nominatim=OSError('down'), meteo=OSError('down'))

    def test_forgetting_waits_for_a_cleanup_that_read_the_file_before(self):
        # Review of 1.9.2 (F-006): a cleanup that had read the file wrote the forgotten searches back.
        old = time.time() - (solar.SEARCH_CACHE_DAYS * 86400 + 60)
        (self.tmp / self.CACHE).write_text(json.dumps({'old': [old, [1]], 'recent': [time.time(), [2]]}))
        write, forgetting = solar._write, threading.Thread(target=solar.forget_searches, args=(self.tmp,))

        def forget_meanwhile(path, value):
            if path.name != 'search-cache.json' or forgetting.ident:
                return write(path, value)
            forgetting.start()
            forgetting.join(1)  # with the lock it waits here; without, it would remove the file now
            write(path, value)
        with mock.patch.object(solar, '_write', forget_meanwhile):
            solar.has_searches(self.tmp)
        forgetting.join()
        self.assertFalse((self.tmp / self.CACHE).exists())

    def test_a_search_asked_before_forgetting_is_not_saved_after_it(self):
        # Review of 1.9.2 (F-006): an online answer that arrives after "Forget searches" must not bring a search back.
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar, '_open_meteo', side_effect=lambda *a: solar.forget_searches(self.tmp) or self.BERN):
            found, online = solar.find_locations('Bern', self.tmp, online=True)
        self.assertTrue(online and found)
        self.assertFalse(solar.has_searches(self.tmp))
        # A search asked after it is saved again.
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar, '_open_meteo', return_value=self.BERN):
            solar.find_locations('Bern', self.tmp, online=True)
        self.assertTrue(solar.has_searches(self.tmp))

    def test_saved_searches_can_be_read_in_a_read_only_folder(self):
        # CodeRabbit on 1.9.2: the lock could not be made there, and even looking failed.
        (self.tmp / self.CACHE).write_text(json.dumps({'recent': [time.time(), [2]]}))
        self.tmp.chmod(0o555)
        self.addCleanup(self.tmp.chmod, 0o755)
        self.assertTrue(solar.has_searches(self.tmp))

    def test_forgetting_during_the_offline_part_counts_too(self):
        # CodeRabbit on 1.9.2: the search counted as asked only after the place list, so forgetting meanwhile was missed.
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', side_effect=lambda *a, **k: solar.forget_searches(self.tmp) or []), \
             mock.patch.object(solar, '_open_meteo', return_value=self.BERN):
            solar.find_locations('Bern', self.tmp, online=True)
        self.assertFalse(solar.has_searches(self.tmp))

    def test_a_removal_while_the_place_list_is_read_makes_no_folder(self):
        # Codex on 1.9.2 (F-002): the folder was made only after the place list answered; a search that waited there
        # for the index while uninstall.sh ran brought the removed folder back with its answer.
        gone = self.tmp / 'state'

        def offline(*a, **k):
            shutil.rmtree(gone, ignore_errors=True)
            return []
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', side_effect=offline), \
             mock.patch.object(solar, '_open_meteo', return_value=self.BERN):
            with self.assertRaises(ValueError):
                solar.find_locations('Bern', gone, online=True)
        self.assertFalse(gone.exists())

    def test_a_search_outlived_by_its_folder_asks_and_saves_nothing(self):
        # Codex again on 1.9.2 (F-002): removed meanwhile, the search still asked the network; installed again
        # meanwhile, the old answer went into the new folder.
        for again in (False, True):
            with self.subTest(installed_again=again):
                folder = self.tmp / f'state-{again}'

                def offline(*a, folder=folder, again=again, **k):
                    shutil.rmtree(folder, ignore_errors=True)
                    if again:
                        folder.mkdir()
                    return []
                with mock.patch.object(solar, 'system_country', return_value='CH'), \
                     mock.patch.object(places, 'search', side_effect=offline), \
                     mock.patch.object(solar, '_open_meteo', return_value=self.BERN) as asked, \
                     self.assertRaises(ValueError):
                    solar.find_locations('Bern', folder, online=True)
                asked.assert_not_called()
                self.assertFalse(solar.has_searches(folder))

    def test_the_folder_stays_open_while_searching(self):
        # CI on 1.9.2: ext4 hands a removed folder's inode number to the next new folder at once, so a folder made
        # anew by a later install looked like the old one. Held open, the old inode cannot be handed on.
        folder = self.tmp / 'state'
        held = []

        def offline(*a, **k):
            fds = Path('/proc/self/fd')
            held.append(any(os.path.realpath(fd) == str(folder.resolve()) for fd in fds.iterdir()
                            if os.path.exists(fd)))
            return []
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', side_effect=offline), \
             mock.patch.object(solar, '_open_meteo', return_value=[]):
            with contextlib.suppress(ValueError):
                solar.find_locations('Bern', folder, online=True)
        self.assertEqual(held, [True])
        fds = [os.path.realpath(fd) for fd in Path('/proc/self/fd').iterdir() if os.path.exists(fd)]
        self.assertNotIn(str(folder.resolve()), fds)  # closed afterwards

    def test_a_folder_that_cannot_be_opened_is_not_called_removed(self):
        # CodeRabbit on the fix above: only a missing folder means removed; no permission says so instead.
        folder = self.tmp / 'state'
        real = os.open

        def denied(path, *a, **k):
            if str(path) == str(folder):
                raise PermissionError(13, 'Permission denied')
            return real(path, *a, **k)
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar.os, 'open', side_effect=denied), \
             mock.patch.object(solar, '_open_meteo', return_value=self.BERN) as asked:
            with self.assertRaises(ValueError) as said:
                solar.find_locations('Bern', folder, online=True)
        asked.assert_not_called()
        self.assertNotEqual(str(said.exception), solar.REMOVED_SEARCH)

    def test_a_removal_during_the_first_request_asks_no_more(self):
        # Codex, third look at 1.9.2 (F-002): removed while OpenStreetMap was asked, the search still asked Open-Meteo.
        folder = self.tmp / 'state'

        def nominatim(*a, **k):
            shutil.rmtree(folder, ignore_errors=True)
            return []
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar, '_nominatim', side_effect=nominatim), \
             mock.patch.object(solar, '_open_meteo', return_value=self.BERN) as asked, \
             self.assertRaises(ValueError):
            solar.find_locations('Bern', folder, online=True, osm=True)
        asked.assert_not_called()
        self.assertFalse(folder.exists())

    def test_a_removal_while_the_saved_searches_are_read_asks_nothing(self):
        # Codex, fourth look at 1.9.2 (F-002): waiting for the searches' lock while uninstall.sh removed the folder
        # under it, the search found nothing saved and sent the typed text to Open-Meteo all the same.
        folder = self.tmp / 'state'
        cache = solar._cache

        def read_while_removed(root, key, value=None, *a, **k):
            if value is None:
                shutil.rmtree(folder, ignore_errors=True)
                return None
            return cache(root, key, value, *a, **k)
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar, '_cache', side_effect=read_while_removed), \
             mock.patch.object(solar, '_open_meteo', return_value=self.BERN) as asked, \
             self.assertRaises(ValueError):
            solar.find_locations('Bern', folder, online=True)
        asked.assert_not_called()
        self.assertFalse(folder.exists())

    def test_a_removal_while_waiting_for_openstreetmap_sends_nothing(self):
        # Codex, fifth look at 1.9.2 (F-002): waiting its turn at OpenStreetMap while uninstall.sh removed the folder,
        # the search still sent the typed text.
        folder = self.tmp / 'state'
        folder.mkdir()
        (folder / 'nominatim.lock').write_text(str(time.time()))  # a request just went out: this one waits
        with mock.patch.object(solar.time, 'sleep', side_effect=lambda s: shutil.rmtree(folder)), \
             self.assertRaises(OSError):
            solar._polite_wait(folder)
        self.assertFalse(folder.exists())

    def test_the_online_part_holds_the_search_lock(self):
        # Codex, sixth look at 1.9.2 (F-002): uninstall.sh could remove the folder between a search's last check and
        # its request. Now each search holds online-search.lock (shared) while it asks and saves; uninstall.sh waits
        # for it with an exclusive lock.
        import fcntl
        folder, seen = self.tmp / 'state', []

        def open_meteo(*a, **k):
            with open(folder / 'online-search.lock') as other:
                try:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen.append('free')
                except BlockingIOError:
                    seen.append('held')
            return self.BERN
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar, '_open_meteo', side_effect=open_meteo):
            solar.find_locations('Bern', folder, online=True)
        self.assertEqual(seen, ['held'])

    class HeldConnection:
        """A connection whose name lookup or connecting hangs until let go; records what would have been sent."""
        def __init__(self, before=None):
            self.go, self.done, self.seen, self.before = threading.Event(), threading.Event(), [], before
            self.inside = threading.Event()

        def connect(self, connection):
            self.inside.set()
            self.go.wait(10)
            if self.before:
                self.before()
            outer = self

            class Sock:
                def sendall(self, data):
                    outer.seen.append('sent')
                    outer.done.set()

                def makefile(self, mode):
                    return io.BytesIO(b'')  # no answer: a broken one

                def shutdown(self, how):
                    outer.seen.append('cut')
                    outer.done.set()

                def close(self):
                    outer.seen.append('closed')
                    outer.done.set()
            connection.sock = Sock()

        @contextlib.contextmanager
        def used(self):
            import http.client
            with mock.patch.object(http.client.HTTPSConnection, 'connect', lambda connection: self.connect(connection)):
                yield
                self.go.set()
                self.done.wait(10)  # the request left behind ends before the real connect is back

    def ask(self, deadline):
        return solar._fetch_json('https://example.test/?q=Bern', 'Test', deadline)

    def test_a_request_left_behind_past_the_deadline_sends_nothing(self):
        # Codex, ninth look at 1.9.2 (F-002): the search gave up while its request still waited for the name lookup
        # and freed the lock; the request then still went out, maybe after uninstall.sh removed Sunshift. Now nothing
        # is sent once the search gave up.
        held = self.HeldConnection()
        with held.used():
            # The search gives up while its request hangs in the name lookup.
            with mock.patch.object(solar.threading.Thread, 'join', lambda worker, timeout: held.inside.wait(10)), \
                 self.assertRaises(OSError):
                self.ask(time.monotonic() + 5)
        self.assertTrue(held.done.is_set())
        self.assertNotIn('sent', held.seen)

    def test_a_request_after_the_removal_sends_nothing(self):
        # The same while the search still waits, its deadline not reached: uninstall.sh removed the folder (after its
        # 30 seconds, say) while the name lookup hung. The request then sends nothing.
        folder = self.tmp / 'state'
        folder.mkdir()
        held = self.HeldConnection(before=lambda: shutil.rmtree(folder))
        held.go.set()
        with held.used(), solar._held_search(folder, solar._folder(folder)), self.assertRaises(OSError):
            self.ask(time.monotonic() + 15)
        self.assertNotIn('sent', held.seen)

    def test_a_request_within_a_search_still_goes_out(self):
        folder = self.tmp / 'state'
        folder.mkdir()
        held = self.HeldConnection()
        held.go.set()
        with held.used(), solar._held_search(folder, solar._folder(folder)), self.assertRaises(OSError):
            self.ask(time.monotonic() + 15)
        self.assertIn('sent', held.seen)

    def test_a_consent_taken_back_while_connecting_sends_nothing(self):
        # Codex release review 15.12., F-002 and F-003: the consent (Wi-Fi location, OpenStreetMap) was asked once
        # before the request was built; switched off while it waited for the name lookup or the connection, it left.
        consent = [True]
        held = self.HeldConnection(before=lambda: consent.__setitem__(0, False))
        held.go.set()
        with held.used(), self.assertRaises(OSError):
            solar._fetch_json('https://example.test/?q=Bern', 'Test', time.monotonic() + 15, lambda: consent[0])
        self.assertNotIn('sent', held.seen)
        # The counter case: still switched on, it goes out.
        held = self.HeldConnection()
        held.go.set()
        with held.used(), self.assertRaises(OSError):
            solar._fetch_json('https://example.test/?q=Bern', 'Test', time.monotonic() + 15, lambda: True)
        self.assertIn('sent', held.seen)

    def test_wifi_location_switched_off_while_connecting_sends_no_access_points(self):
        consent = [True]
        held = self.HeldConnection(before=lambda: consent.__setitem__(0, False))
        held.go.set()
        points = [dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-50), dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-60)]
        with held.used(), mock.patch.object(solar, 'nearby_wifi', return_value=points), \
                self.assertRaisesRegex(ValueError, 'switched off, so nothing was sent'):
            solar.locate_wifi(allowed=lambda: consent[0])
        self.assertNotIn('sent', held.seen)
        # Still on: the request leaves (its answer here is a broken one, which is said as such).
        held = self.HeldConnection()
        held.go.set()
        with held.used(), mock.patch.object(solar, 'nearby_wifi', return_value=points), \
                self.assertRaisesRegex(ValueError, 'unavailable right now'):
            solar.locate_wifi(allowed=lambda: True)
        self.assertIn('sent', held.seen)

    def test_openstreetmap_switched_off_during_a_search_is_asked_nothing_more(self):
        # F-003: a postal code is asked in this computer's country first; the switch goes off while that request is
        # away, and the second request, without the country, must not leave. Open-Meteo is still asked, the answer
        # is not an error, and it is not kept as the answer of both services.
        folder = self.tmp / 'state'
        consent, asked = [True], []

        def fetch(url, what, deadline=None, allowed=None):
            asked.append(url)
            consent[0] = False
            return []
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar, '_fetch_json', side_effect=fetch), \
             mock.patch.object(solar, '_open_meteo', return_value=self.BERN) as open_meteo:
            found, online = solar.find_locations('3011', folder, online=True, osm=True, osm_allowed=lambda: consent[0])
        self.assertEqual(len(asked), 1)
        self.assertIn('countrycodes=ch', asked[0])
        open_meteo.assert_called_once()
        self.assertEqual(([place['name'] for place in found], online), ([self.BERN[0]['name']], True))
        self.assertFalse(solar.has_searches(folder))

    def test_openstreetmap_switched_off_while_nominatim_connects_sends_nothing(self):
        # Final review of 2.1, datenschutz-2: the consent reaches the request itself, so a switch turned off while the
        # name lookup or the connect hangs stops the typed text from leaving; no test held that before. Open-Meteo,
        # which has no switch, is still asked.
        for on in (False, True):
            with self.subTest(on=on):
                folder, consent = self.tmp / f'state-{on}', [True]
                held = self.HeldConnection(before=None if on else lambda: consent.__setitem__(0, False))
                held.go.set()
                with held.used(), mock.patch.object(solar, 'system_country', return_value=None), \
                     mock.patch.object(places, 'search', return_value=[]), \
                     mock.patch.object(solar, '_open_meteo', return_value=self.BERN) as open_meteo:
                    solar.find_locations('Bern', folder, online=True, osm=True, osm_allowed=lambda: consent[0])
                self.assertEqual('sent' in held.seen, on)
                open_meteo.assert_called_once()

    def test_openstreetmap_switched_off_while_waiting_its_turn_is_not_asked(self):
        folder = self.tmp / 'state'
        folder.mkdir()
        with mock.patch.object(solar, '_fetch_json') as fetch, self.assertRaises(OSError):
            solar._nominatim('Bern', None, folder, time.monotonic() + 5, lambda: False)
        fetch.assert_not_called()
        with mock.patch.object(solar, '_fetch_json', return_value=[]) as fetch:
            self.assertEqual(solar._nominatim('Bern', None, folder, time.monotonic() + 5, lambda: True), [])
        fetch.assert_called_once()

    def test_a_search_that_waited_for_the_removal_asks_nothing(self):
        # The other side: the search found uninstall.sh holding the lock, waited, and the folder was gone after.
        folder, wait = self.tmp / 'state', solar._wait_for_removal

        def removed_while_waiting(stream):
            shutil.rmtree(folder, ignore_errors=True)
            wait(stream)
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar, '_wait_for_removal', side_effect=removed_while_waiting), \
             mock.patch.object(solar, '_open_meteo', return_value=self.BERN) as asked, \
             self.assertRaises(ValueError):
            solar.find_locations('Bern', folder, online=True)
        asked.assert_not_called()
        self.assertFalse(folder.exists())

    def test_a_removal_while_saving_makes_no_folder(self):
        # Codex, third look at 1.9.2 (F-002): removed after the last check, the save made the folder anew.
        folder = self.tmp / 'state'
        folder.mkdir()
        fresh = solar._fresh_cache_locked

        def removed_meanwhile(root):
            found = fresh(root)
            shutil.rmtree(folder)
            return found
        with mock.patch.object(solar, '_fresh_cache_locked', side_effect=removed_meanwhile):
            self.assertEqual(solar._cache(folder, 'key', [1], time.time()), [1])
        self.assertFalse(folder.exists())

    def test_a_removal_just_before_saving_makes_no_folder(self):
        # Codex again on 1.9.2 (F-002): removed between the check and the lock, the lock made the folder anew.
        gone = self.tmp / 'removed'
        with mock.patch.object(solar.Path, 'is_dir', return_value=True):
            self.assertEqual(solar._cache(gone, 'key', [1], time.time()), [1])
        self.assertFalse(gone.exists())

    def test_an_answer_after_the_removal_makes_no_folder(self):
        # Review of 1.9.2 (F-008): an online search still on its way when uninstall.sh removed the state folder
        # saved its answer there again.
        gone = self.tmp / 'removed'
        self.assertEqual(solar._cache(gone, 'key', [1], time.time()), [1])
        self.assertFalse(solar.has_searches(gone))
        self.assertFalse(gone.exists())

    def test_old_searches_leave_also_when_nothing_new_is_saved(self):
        # Review 01.12. (F-008): someone who only searches offline kept searches older than 30 days.
        old = time.time() - (solar.SEARCH_CACHE_DAYS * 86400 + 60)
        (self.tmp / self.CACHE).write_text(json.dumps({'old': [old, [1]]}))
        self.assertFalse(solar.has_searches(self.tmp))
        self.assertFalse((self.tmp / self.CACHE).exists())
        (self.tmp / self.CACHE).write_text(json.dumps({'old': [old, [1]], 'recent': [time.time(), [2]]}))
        self.assertIsNone(solar._cache(self.tmp, 'old'))
        self.assertEqual(set(json.loads((self.tmp / self.CACHE).read_text())), {'recent'})

    def test_both_sources_down_is_an_error(self):
        with self.assertRaisesRegex(ValueError, r'^Location search is unavailable\. Check your connection'):
            self.search(nominatim=OSError('down'), meteo=ValueError('bad'))
        self.assertFalse((self.tmp / self.CACHE).exists())

    def test_answers_remembered_before_1_8_2_are_asked_again(self):
        # 1.8.2 asks OpenStreetMap only when switched on: older entries may hold its answers.
        self.search()
        stored = (self.tmp / self.CACHE).read_text()
        self.assertIn('"5:1:CH:bern"', stored)
        (self.tmp / self.CACHE).write_text(stored.replace('"5:1:CH:bern"', '"4:CH:bern"'))
        _, osm, weather = self.search()
        self.assertEqual((osm.call_count, weather.call_count), (1, 1))

    def test_one_source_down_and_nothing_found_is_an_error(self):
        # Antigravity F-002 (29.11.): a postal code with OpenStreetMap down, which Open-Meteo does not know, said
        # "No results" as if the place did not exist.
        for down, other in (('nominatim', 'meteo'), ('meteo', 'nominatim')):
            with self.subTest(down=down), self.assertRaisesRegex(ValueError, r'^Location search is unavailable\.'):
                self.search(**{down: OSError('down'), other: []})
        self.assertEqual(self.search(nominatim=[], meteo=[])[0], [])  # both answered: really nothing

    def test_the_whole_search_gives_up_after_twenty_seconds(self):
        # F-015: every service had ten seconds of its own, and a hanging network showed "Searching …" for minutes.
        clock = [1000.]

        def slow(request, timeout):
            self.assertLessEqual(timeout, 10)
            clock[0] += timeout
            raise TimeoutError('timed out')
        with mock.patch.object(solar.time, 'monotonic', side_effect=lambda: clock[0]), \
             mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar, '_polite_wait', return_value=open(self.tmp / 'lock', 'a+')), \
             mock.patch.object(solar.OPENER, 'open', side_effect=slow) as opened:
            with self.assertRaisesRegex(ValueError, r'^Location search took too long\.'):
                solar.find_locations('8001', self.tmp, online=True, osm=True)
        self.assertLessEqual(clock[0] - 1000, solar.SEARCH_SECONDS)
        self.assertEqual(opened.call_count, 2)  # OpenStreetMap twice; nothing left for Open-Meteo

    def test_a_broken_answer_counts_as_a_network_error(self):
        import http.client

        def answer(request, timeout):
            if 'nominatim' in request.full_url:
                raise http.client.IncompleteRead(b'x')
            return reply(dict(results=[dict(name='Bern', latitude=46.95, longitude=7.45, timezone='Europe/Zurich',
                                            country_code='CH')]))
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar.OPENER, 'open', side_effect=answer):
            found = solar.find_locations('Bern', self.tmp, online=True, osm=True)[0]
            self.assertEqual([p['name'] for p in found], ['Bern'])
        with mock.patch.object(solar.OPENER, 'open', side_effect=http.client.BadStatusLine('x')):
            with self.assertRaises(OSError):
                solar._fetch_json('https://example.test/', 'Test')

    def test_openstreetmap_requests_keep_one_second_apart_across_processes(self):
        # F-004: the pause sat inside one search only; two panels or a script could ask faster. The time of the
        # last request lives in a file under a lock, so every Sunshift process sees it.
        clock, slept = [5000.], []
        with mock.patch.object(solar.time, 'time', side_effect=lambda: clock[0]), \
             mock.patch.object(solar.time, 'sleep', side_effect=slept.append):
            solar._polite_done(solar._polite_wait(self.tmp))
            clock[0] += 0.3
            solar._polite_done(solar._polite_wait(self.tmp))
            clock[0] += 5
            solar._polite_done(solar._polite_wait(self.tmp))
        self.assertEqual([round(s, 3) for s in slept], [0.8])
        self.assertEqual(float((self.tmp / 'nominatim.lock').read_text()), 5005.3)

    def test_the_lock_is_held_while_a_request_is_sent(self):
        import fcntl
        held = solar._polite_wait(self.tmp)
        with open(self.tmp / 'nominatim.lock') as other, self.assertRaises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        solar._polite_done(held)
        with open(self.tmp / 'nominatim.lock') as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_waiting_for_the_lock_ends_with_the_search(self):
        import fcntl
        held = open(self.tmp / 'nominatim.lock', 'a+')
        fcntl.flock(held, fcntl.LOCK_EX)
        try:
            with self.assertRaisesRegex(OSError, 'took too long'):
                solar._polite_wait(self.tmp, deadline=solar.time.monotonic() - 1)
        finally:
            held.close()

    def test_a_removed_folder_is_not_made_again_for_the_lock(self):
        # Neon on 1.9.2 (F-002): uninstall.sh during an OpenStreetMap search; the lock file made the state folder
        # again, and the answer was then saved into it.
        gone = self.tmp / 'removed'
        with self.assertRaises(OSError):
            solar._polite_wait(gone)
        self.assertFalse(gone.exists())

    def test_a_search_that_ends_after_the_uninstall_leaves_nothing(self):
        state = self.tmp / 'state'

        def answer(request, timeout):
            shutil.rmtree(state)  # uninstall.sh, while the first answer is on its way
            return reply([dict(lat='46.95', lon='7.45', display_name='Bern', name='Bern', address=dict(country_code='ch'))]
                         if 'nominatim' in request.full_url else dict(results=[]))
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar.OPENER, 'open', side_effect=answer):
            with contextlib.suppress(ValueError):
                solar.find_locations('3011', state, online=True, osm=True)
        self.assertFalse(state.exists())

    def test_a_first_online_search_makes_its_folder(self):
        state = self.tmp / 'fresh/state'
        with mock.patch.object(solar, 'system_country', return_value='CH'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar, '_nominatim', return_value=[]) as asked, \
             mock.patch.object(solar, '_open_meteo', return_value=[]):
            solar.find_locations('Bern', state, online=True, osm=True)
        self.assertTrue(state.is_dir())
        self.assertEqual(asked.call_args.args[2], state)

    def test_without_a_folder_the_lock_is_in_the_users_state(self):
        with mock.patch.dict('os.environ', {'XDG_STATE_HOME': str(self.tmp / 'st')}):
            solar._polite_done(solar._polite_wait(None))
        self.assertTrue((self.tmp / 'st/sunshift/nominatim.lock').exists())

    def test_no_wait_without_a_recent_request(self):
        with mock.patch.object(solar.time, 'sleep') as pause:
            solar._polite_wait(self.tmp).close()
        self.assertEqual(pause.call_count, 0)


class Rounding(TempCase):
    """datenschutz-1: a place from the online search is kept as roughly as one from Wi-Fi, to about 1 km. A street
    address typed into the search left its coordinates to the centimetre in the settings, the calendars and the
    saved searches, which sun times never need."""
    STREET = [dict(lat='48.1371234', lon='11.5754321', address=dict(country_code='de'),
                   display_name='12, Example Street, Example Quarter, Exampletown, Exampleland, 80000, Germany')]
    TOWN = dict(results=[dict(name='Exampletown', admin1='Exampleland', country='Germany', country_code='DE',
                              latitude=48.13743, longitude=11.57549, timezone='Europe/Berlin')])

    def found(self, osm):
        import sunshift
        state = sunshift.STATE

        def answer(request, timeout):
            if 'nominatim' in request.full_url:
                return reply(self.STREET)
            return reply(self.TOWN if not osm else dict(results=[]))
        with mock.patch.object(solar, 'system_country', return_value='DE'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar.OPENER, 'open', side_effect=answer), \
             mock.patch.object(sunshift, 'sunshift_runs', return_value=False):
            found = solar.find_locations('Example Street 12, Exampletown', state, online=True, osm=osm)[0]
            sunshift.set_config(dict(location=found[0], mode='solar'))
        return found, state

    def coordinates(self, value):
        """Every latitude and longitude anywhere in a saved file."""
        if isinstance(value, dict):
            for key, inner in value.items():
                if key in ('latitude', 'longitude'):
                    yield inner
                else:
                    yield from self.coordinates(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from self.coordinates(inner)

    def check(self, osm, expected):
        import sunshift
        found, state = self.found(osm)
        self.assertEqual((found[0]['latitude'], found[0]['longitude']), expected)
        files = [sunshift.CONFIG / 'config.json', state / 'search-cache.json', *sorted(state.glob('calendars/*/*.json'))]
        self.assertGreaterEqual(len(files), 3)  # the settings, the saved searches and at least one calendar
        for path in files:
            kept = list(self.coordinates(json.loads(path.read_text())))
            self.assertTrue(kept, path.name)
            for number in kept:
                self.assertEqual(number, round(number, 2), f'{path.name}: {number}')

    def test_an_address_from_openstreetmap_is_kept_to_two_decimals(self):
        self.check(True, (48.14, 11.58))

    def test_a_place_from_open_meteo_is_kept_to_two_decimals(self):
        self.check(False, (48.14, 11.58))

    def test_an_answer_saved_by_an_earlier_version_is_shown_rounded(self):
        # Answers stay for 30 days: one saved to the centimetre by 2.0 must not reach the settings through 2.1.
        old = dict(name='12, Example Street', latitude=48.1371234, longitude=11.5754321, timezone='Europe/Berlin', country='DE')
        self.tmp.joinpath('search-cache.json').write_text(json.dumps({'5:1:DE:example street 12': [time.time(), [old]]}))
        with mock.patch.object(solar, 'system_country', return_value='DE'), \
             mock.patch.object(places, 'search', return_value=[]), \
             mock.patch.object(solar.OPENER, 'open', side_effect=AssertionError('asked the network')):
            found, saved = solar.find_locations('Example Street 12', self.tmp, online=True, osm=True)
        self.assertTrue(saved)
        self.assertEqual((found[0]['latitude'], found[0]['longitude']), (48.14, 11.58))

    def test_an_answer_without_numbers_is_still_left_out(self):
        # Rounding does not turn a damaged answer into an error: a place without usable coordinates comes through
        # as it is and is dropped where every place is checked.
        damaged = [dict(name='A', latitude=None, longitude='x'), dict(name='B', latitude=True, longitude=2.004),
                   dict(name='C', latitude=float('nan'), longitude=1.0), dict(name='D', latitude=1.006, longitude=2.004)]
        with mock.patch.object(solar, '_fetch_json', return_value=dict(results=[d | dict(timezone='UTC') for d in damaged])):
            found = solar._open_meteo('x')
        self.assertEqual(len(found), 4)
        self.assertEqual([(p['name'], p['latitude'], p['longitude']) for p in solar._best(found)], [('D', 1.01, 2.0)])


class Suggestions(TempCase):
    def setUp(self):
        super().setUp()
        places.connect().close()  # suggestions do not wait for an index another test process is still building

    def test_suggestions_never_go_online(self):
        # F-011: every typing pause sent the text to Open-Meteo. Now the place list answers, postal codes too.
        with mock.patch.object(solar, '_fetch_json', side_effect=AssertionError('asked the network')), \
             mock.patch.object(solar, 'system_country', return_value='CH'):
            self.assertEqual(solar.suggest_locations('Bern')[0]['name'], 'Bern, Switzerland')
            self.assertIn('Zürich', solar.suggest_locations('8001')[0]['name'])
            for text in ('', 'B', ' B  ', '80', 'x' * 161):
                with self.subTest(text=text):
                    self.assertEqual(solar.suggest_locations(text), [])

    def test_while_the_list_is_being_prepared_suggestions_do_not_wait(self):
        with mock.patch.object(places, 'search', return_value=[]) as asked:
            self.assertEqual(solar.suggest_locations('Bern'), [])
        self.assertIs(asked.call_args.kwargs['wait'], False)


class BestPlaces(unittest.TestCase):
    def test_own_country_first_nearby_and_same_names_dropped_at_most_six(self):
        found = [spot('Far A', 10.0, 10.0, 'FR'), spot('Home A', 46.0, 8.0), spot('Home A', 40.0, 8.0),
                 spot('Home B', 46.01, 8.01),  # within 3 km of Home A
                 spot('Far B', 11.0, 11.0, 'FR'), spot('Far C', 12.0, 12.0, 'FR'), spot('Far D', 13.0, 13.0, 'FR'),
                 spot('Far E', 14.0, 14.0, 'FR'), spot('Far F', 15.0, 15.0, 'FR')]
        names = [p['name'] for p in solar._best(solar._home_first(found, 'CH'))]
        self.assertEqual(names, ['Home A', 'Far A', 'Far B', 'Far C', 'Far D', 'Far E'])

    def test_just_over_three_kilometres_stays(self):
        names = [p['name'] for p in solar._best([spot('A', 46.0, 8.0), spot('B', 46.0, 8.0436)])]  # about 3.4 km
        self.assertEqual(names, ['A', 'B'])

    def test_places_without_valid_coordinates_are_skipped(self):
        found = [dict(spot('Bad', 99.0, 8.0)), dict(spot('Good', 46.0, 8.0), timezone='Nowhere/None'), spot('Fine', 47.0, 8.0)]
        self.assertEqual([p['name'] for p in solar._best(found)], ['Fine'])


class ZoneOfAPlace(TempCase):
    """1.8.2: the zone of an online result comes from this computer: the place list, else zone.tab. Before, a
    result in a country with several clocks sent its coordinates to Open-Meteo."""

    def test_the_nearest_town_of_the_place_list(self):
        with mock.patch.object(solar, '_fetch_json', side_effect=AssertionError('asked the network')):
            self.assertEqual(solar._offline_zone('US', 39.74, -104.98), 'America/Denver')
            self.assertEqual(solar._offline_zone('US', 40.7, -74.0), 'America/New_York')
            self.assertEqual(solar._offline_zone('DE', 47.7, 8.7), 'Europe/Busingen')

    def test_far_from_any_listed_town_zone_tab_answers(self):
        with mock.patch.object(solar, '_fetch_json', side_effect=AssertionError('asked the network')), \
             mock.patch.object(places, 'nearest', return_value=None):
            self.assertEqual(solar._offline_zone('US', 39.74, -104.98), 'America/Denver')

    def test_a_damaged_list_falls_back_too(self):
        import sqlite3
        with mock.patch.object(places, 'connect', side_effect=sqlite3.DatabaseError('file is not a database')):
            self.assertEqual(solar._offline_zone('CH', 46.9, 7.4), 'Europe/Zurich')


class Ipv4First(unittest.TestCase):
    V6 = (10, 1, 6, '', ('::1', 443, 0, 0))
    V4 = (2, 1, 6, '', ('192.0.2.1', 443))

    def connect(self, infos, failing=(), **kwargs):
        made = []

        class Socket:
            def __init__(self, family, kind, proto):
                self.family, self.closed, self.timeout = family, False, 'unset'
                made.append(self)

            def settimeout(self, value):
                self.timeout = value

            def bind(self, address):
                self.bound = address

            def connect(self, addr):
                if self.family in failing:
                    raise OSError(f'refused {self.family}')

            def close(self):
                self.closed = True
        with mock.patch.object(solar.socket, 'getaddrinfo', return_value=infos), \
             mock.patch.object(solar.socket, 'socket', Socket):
            try:
                return solar._connect_ipv4_first(('example.test', 443), **kwargs), made
            except OSError as error:
                return error, made

    def test_ipv4_is_tried_before_ipv6(self):
        chosen, made = self.connect([self.V6, self.V4])
        self.assertEqual(chosen.family, 2)
        self.assertEqual(len(made), 1)

    def test_ipv6_is_the_fallback_and_the_failed_socket_is_closed(self):
        chosen, made = self.connect([self.V6, self.V4], failing=(2,))
        self.assertEqual(chosen.family, 10)
        self.assertEqual([s.closed for s in made], [True, False])

    def test_the_last_failure_is_raised(self):
        error, made = self.connect([self.V6, self.V4], failing=(2, 10))
        self.assertEqual(str(error), 'refused 10')
        self.assertTrue(all(s.closed for s in made))

    def test_no_address_is_a_network_error(self):
        error, _ = self.connect([])
        self.assertEqual(str(error), 'Cannot resolve example.test')

    def test_timeout_and_source_address_are_used(self):
        chosen, _ = self.connect([self.V4], timeout=7, source_address=('192.0.2.9', 0))
        self.assertEqual((chosen.timeout, chosen.bound), (7, ('192.0.2.9', 0)))
        chosen, _ = self.connect([self.V4])
        self.assertEqual(chosen.timeout, 'unset')


class WifiFailures(unittest.TestCase):
    POINTS = [dict(macAddress='aa', signalStrength=-50)] * 2

    def locate(self, **opener):
        with mock.patch.object(solar, 'nearby_wifi', return_value=self.POINTS), \
             mock.patch.object(solar.OPENER, 'open', **opener), \
             mock.patch.object(solar, 'system_timezone', return_value='Europe/Zurich'):
            return solar.locate_wifi()

    def http_error(self, code):
        import urllib.error
        error = urllib.error.HTTPError('https://example.test', code, 'x', {}, None)
        self.addCleanup(error.close)
        return error

    def test_unknown_networks_have_their_own_message(self):
        with self.assertRaisesRegex(ValueError, r'^BeaconDB does not know the Wi-Fi networks here yet\. Search for your city instead\.$'):
            self.locate(side_effect=self.http_error(404))

    def test_other_failures_share_one_message(self):
        import http.client
        for failure in (self.http_error(500), self.http_error(403), OSError('down'), TimeoutError(),
                        http.client.IncompleteRead(b'x'), ValueError('not json')):
            with self.subTest(failure=repr(failure)), self.assertRaisesRegex(
                    ValueError, r'^Wi-Fi location is unavailable right now\. Your saved location is unchanged\.$'):
                self.locate(side_effect=failure)

    def test_an_invalid_answer_has_its_own_message(self):
        for payload in ({}, dict(location=None), dict(location=dict(lat='x', lng=1)), dict(location=dict(lat=1)), [1]):
            with self.subTest(payload=payload), self.assertRaisesRegex(
                    ValueError, r'^Wi-Fi location returned an invalid answer\. Your saved location is unchanged\.$'):
                self.locate(return_value=reply(payload))

    def test_the_answer_is_rounded_to_two_decimals(self):
        found = self.locate(return_value=reply(dict(location=dict(lat=47.3769, lng=8.5417))))
        self.assertEqual((found['latitude'], found['longitude']), (47.38, 8.54))


class PlaceZone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The lookups never wait for a build another process runs (a parallel test run): the index is made first.
        places.connect().close()

    def test_a_traveller_gets_the_zone_of_the_town(self):
        # IMP-05 part 2 (the user's choice, 02.12.): with the laptop's clock still at home, Wi-Fi location and the
        # weather suggestion take the time zone of the town found, not this computer's.
        with mock.patch.object(solar, 'system_timezone', return_value='Europe/Berlin'):
            self.assertEqual(solar.place_zone(51.51, -0.13, build=True), 'Europe/London')
            self.assertEqual(solar.place_zone(37.98, 23.73, build=True), 'Europe/Athens')
            self.assertEqual(solar.place_zone(48.14, 11.58, build=True), 'Europe/Berlin')

    def test_without_the_place_list_the_old_rule_stays(self):
        with mock.patch.object(solar, '_place_near', return_value=None), \
                mock.patch.object(solar, 'zone_near', return_value='Europe/Berlin') as near:
            self.assertEqual(solar.place_zone(51.51, -0.13), 'Europe/Berlin')
        near.assert_called_once_with(51.51, -0.13)

    def test_the_panels_read_never_builds_the_index(self):
        # The weather suggestion is worked out in every `sunshift panel`: without an index it must not build one.
        import places
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict('os.environ', {'SUNSHIFT_PLACES_INDEX': folder + '/none.sqlite'}), \
                mock.patch.object(places, 'build') as build:
            self.assertIsNone(solar._place_near(51.51, -0.13))
        build.assert_not_called()

    def test_far_out_at_sea_the_old_rule_stays(self):
        with mock.patch.object(solar, '_place_near', return_value=('Far', 400, 'Europe/Lisbon')), \
                mock.patch.object(solar, 'zone_near', return_value='Atlantic/Azores'):
            self.assertEqual(solar.place_zone(40.0, -20.0), 'Atlantic/Azores')

    def test_wifi_asks_the_place_list_once_and_builds_no_index_in_the_panels_queue(self):
        # Neon on 1.9.2 (F-005): the name and the zone each asked, with build=True and after the 20 s limit: a first
        # index build (15 s and more) kept the panel's queue waiting.
        data = json.dumps(dict(location=dict(lat=51.51, lng=-0.13))).encode()
        answer = mock.MagicMock()
        answer.__enter__.side_effect = lambda: io.BytesIO(data)
        for build in (False, True):
            with mock.patch.object(solar, 'nearby_wifi', return_value=[dict(macAddress='aa', signalStrength=-50)] * 2), \
                 mock.patch.object(solar.OPENER, 'open', return_value=answer), \
                 mock.patch.object(solar, 'system_timezone', return_value='Europe/Berlin'), \
                 mock.patch.object(solar, '_place_near', wraps=solar._place_near) as near:
                location = solar.locate_wifi(build=True) if build else solar.locate_wifi()
            self.assertEqual([c.args[2:] or (c.kwargs.get('build', False),) for c in near.call_args_list], [(build,)])
            self.assertEqual((location['name'], location['timezone']), ('Near London · Wi-Fi', 'Europe/London'))

    def test_wifi_and_weather_use_it(self):
        import inspect
        self.assertIn("place_zone(location['latitude'], location['longitude'])", inspect.getsource(solar.weather_suggestion))


class WifiName(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The lookups never wait for a build another process runs (a parallel test run): the index is made first.
        places.connect().close()

    def name(self, city, lat=47.0, lng=8.0):
        with mock.patch.object(solar, 'timezone_suggestion', return_value=city), \
                mock.patch.object(solar, '_place_near', return_value=None):
            return solar._wifi_name(lat, lng)

    def test_the_nearest_town_of_the_place_list_is_named(self):
        # IMP-05: only the main city of the time zone was named; Munich showed as coordinates.
        with mock.patch.object(solar, 'timezone_suggestion', return_value=None):
            self.assertEqual(solar._wifi_name(48.14, 11.58), 'Near Munich · Wi-Fi')  # GeoNames' own name
            self.assertEqual(solar._wifi_name(53.55, 9.99), 'Near Hamburg · Wi-Fi')

    def test_far_from_any_town_the_coordinates_remain(self):
        with mock.patch.object(solar, 'timezone_suggestion', return_value=None):
            self.assertEqual(solar._wifi_name(-40.0, -30.0), 'Wi-Fi location · -40.00, -30.00')  # the South Atlantic

    def test_without_the_place_list_or_while_it_is_built(self):
        import places
        with mock.patch.object(places, 'available', return_value=False):
            self.assertIsNone(solar._place_near(48.14, 11.58))
        with mock.patch.object(places, 'connect', return_value=None):
            self.assertIsNone(solar._place_near(48.14, 11.58))
        errors = io.StringIO()
        with mock.patch.object(places, 'connect', side_effect=OSError('disk')), contextlib.redirect_stderr(errors):
            self.assertIsNone(solar._place_near(48.14, 11.58))
        self.assertEqual(errors.getvalue(), '')  # the panel took any line there for a failed lookup (review F-012)

    def test_a_city_within_sixty_kilometres_is_named(self):
        city = dict(name='Lucerne', latitude=47.05, longitude=8.31)
        self.assertEqual(self.name(city, 47.0, 8.31 + 0.7 / 111), 'Near Lucerne · Wi-Fi')

    def test_a_farther_city_gives_the_coordinates(self):
        city = dict(name='Lucerne', latitude=47.05, longitude=8.31)
        self.assertEqual(self.name(city, 47.0, 8.31 + 1.0), 'Wi-Fi location · 47.00, 9.31')

    def test_without_a_city_the_coordinates_remain(self):
        self.assertEqual(self.name(None), 'Wi-Fi location · 47.00, 8.00')


if __name__ == '__main__':
    unittest.main()
