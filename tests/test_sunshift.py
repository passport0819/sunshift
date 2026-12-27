import datetime as dt
import contextlib
import fcntl
import io
import itertools
import inspect
import json
import os
import sqlite3
from pathlib import Path
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from common import PYTHON_ENV, ROOT, TempCase, panel_text, program_text, solar, sunshift
import holds  # noqa: E402  (common puts the program's folder on the path)
import loop  # noqa: E402

ZURICH = dict(name='Zurich', latitude=47.37, longitude=8.54, timezone='Europe/Zurich')
REYKJAVIK = dict(name='Reykjavik', latitude=64.15, longitude=-21.85, timezone='Atlantic/Reykjavik')


def at(zone, *when):
    return dt.datetime(*when, tzinfo=ZoneInfo(zone)).timestamp()


def config(**changes):
    return sunshift.validate(changes)


class Settings(TempCase):
    def test_defaults_are_valid(self):
        self.assertEqual(sunshift.load_config(), sunshift.DEFAULT)
        self.assertEqual(sunshift.DEFAULT['brightness'], 100)
        self.assertEqual(sunshift.DEFAULT['pause_apps'], [])

    def test_old_config_files_still_load(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(morning='06:30', evening='21:00', night=3000))
        loaded = sunshift.load_config()
        self.assertEqual((loaded['morning'], loaded['night'], loaded['brightness']), ('06:30', 3000, 100))

    def test_brightness_range(self):
        for value in (39, 101, 80.5, '80', True, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config(brightness=value)
        self.assertEqual(config(brightness=40)['brightness'], 40)

    def test_value_ranges(self):
        # T-03 (29.11.): each limit the panel and the README name is valid, one step beyond it is not.
        for changes, valid in ((dict(day=2500, night=1800), True), (dict(day=2499, night=1800), False),
                               (dict(day=6500), True), (dict(day=6501), False),
                               (dict(night=1000), True), (dict(night=999), False),
                               (dict(night=6500), True), (dict(night=6501, day=6500), False),
                               (dict(transition=5), True), (dict(transition=4), False),
                               (dict(transition=180), True), (dict(transition=181), False),
                               *((dict({key: value}), value % 30 == 0 and abs(value) <= 360)
                                 for key in ('sunrise_offset', 'sunset_offset') for value in (-390, -360, -15, 15, 30, 360, 390)),
                               # Transitions may touch, not overlap, also across midnight.
                               (dict(morning='07:00', evening='08:00', transition=60), True),
                               (dict(morning='07:00', evening='08:00', transition=61), False),
                               (dict(morning='00:30', evening='23:30', transition=60), True),
                               (dict(morning='00:30', evening='23:30', transition=61), False)):
            with self.subTest(**changes):
                if valid:
                    self.assertEqual({k: config(**changes)[k] for k in changes}, changes)
                else:
                    self.assertRaises(ValueError, config, **changes)

    def test_pause_apps(self):
        for value in ('gimp', [''], [5], ['x' * 121], [f'a{n}' for n in range(51)], None, [' ']):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config(pause_apps=value)
        self.assertEqual(config(pause_apps=['Gimp', ' gimp ', 'mpv'])['pause_apps'], ['Gimp', 'mpv'])

    def test_pause_fullscreen(self):
        # FEAT-002 (H1): off out of the box, and only true or false.
        self.assertIs(sunshift.DEFAULT['pause_fullscreen'], False)
        for value in (1, 'yes', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config(pause_fullscreen=value)
        self.assertIs(config(pause_fullscreen=True)['pause_fullscreen'], True)

    def test_hints(self):
        # 1.7.3: the panel's grey notes can be switched off; the choice is a setting, on out of the box.
        self.assertIs(sunshift.DEFAULT['hints'], True)
        for value in (0, 'no', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config(hints=value)
        self.assertIs(config(hints=False)['hints'], False)

    def test_preview_tried(self):
        # 2.1: the panel's one-time line under the curve ("drag along the curve to try") goes once the preview was
        # tried, for good: a setting, false out of the box.
        self.assertIs(sunshift.DEFAULT['preview_tried'], False)
        for value in (0, 'yes', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config(preview_tried=value)
        self.assertIs(config(preview_tried=True)['preview_tried'], True)

    def test_place_later(self):
        # 2.1: "Keep fixed times" under the first-start line folds the place box for good: a setting, false out of the
        # box. It never lets sun times through without a place.
        self.assertIs(sunshift.DEFAULT['place_later'], False)
        for value in (0, 'yes', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config(place_later=value)
        self.assertIs(config(place_later=True)['place_later'], True)
        self.assertIs(config(place_later=True)['location'], None)
        with self.assertRaises(ValueError):
            config(place_later=True, mode='solar')  # no place: sun times are still refused

    def test_adding_the_app_in_front(self):
        # FEAT-001 (H2): one click adds the class of the window used last; nothing else changes, nothing twice.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(night=3000, pause_apps=['mpv']))
        with mock.patch.object(sunshift, 'front_info', lambda: ('org.kde.krita', 0)):
            done = sunshift.add_front_app()
            self.assertEqual((done['added'], done['known']), ('org.kde.krita', False))
            self.assertEqual(done['note'], 'org.kde.krita added · true colours while it is in front')
        with mock.patch.object(sunshift, 'front_info', lambda: ('MPV', 0)):
            done = sunshift.add_front_app()
            self.assertEqual((done['known'], done['note']), (True, 'MPV is already on the list'))  # the panel shows it
        self.assertEqual((sunshift.load_config()['pause_apps'], sunshift.load_config()['night']), (['mpv', 'org.kde.krita'], 3000))
        for nothing in (('', 0), (None, 0)):
            with mock.patch.object(sunshift, 'front_info', lambda: nothing), self.assertRaises(ValueError):
                sunshift.add_front_app()

    def test_removing_one_app(self):
        # Antigravity F-002 (27.11.): one app goes, under the lock; one added meanwhile stays.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(pause_apps=['mpv', 'Gimp', 'darktable']))
        self.assertEqual(sunshift.remove_app('gimp')['config']['pause_apps'], ['mpv', 'darktable'])
        self.assertEqual(sunshift.remove_app('foot')['config']['pause_apps'], ['mpv', 'darktable'])  # not there: no change
        with self.assertRaises(ValueError):
            sunshift.remove_app('')
        cli = self.tmp / 'xc/sunshift/config.json'
        sunshift.atomic_json(cli, config(pause_apps=['mpv', 'darktable']))
        done = subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'app', 'remove', 'mpv'],
                              env=os.environ | dict(XDG_CONFIG_HOME=str(self.tmp / 'xc'), XDG_STATE_HOME=str(self.tmp / 'xs')),
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(cli.read_text())['pause_apps'], ['darktable'])
        # CodeRabbit (27.11.): a class that looks like an option goes too, after the panel's '--'.
        sunshift.atomic_json(cli, config(pause_apps=['--help', 'darktable']))
        done = subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'app', 'remove', '--', '--help'],
                              env=os.environ | dict(XDG_CONFIG_HOME=str(self.tmp / 'xc'), XDG_STATE_HOME=str(self.tmp / 'xs')),
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(cli.read_text())['pause_apps'], ['darktable'])

    def test_listing_the_apps(self):
        # 1.7.1: sunshift app list prints one window class a line; an empty list says how to add one.
        cli = self.tmp / 'xc/sunshift/config.json'
        env = os.environ | dict(XDG_CONFIG_HOME=str(self.tmp / 'xc'), XDG_STATE_HOME=str(self.tmp / 'xs'))
        sunshift.atomic_json(cli, config(pause_apps=['mpv', 'org.kde.krita']))
        done = subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'app', 'list'], env=env, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, 'mpv\norg.kde.krita\n', ''))
        sunshift.atomic_json(cli, config(pause_apps=[]))
        done = subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'app', 'list'], env=env, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (0, ''))
        self.assertIn('sunshift app add', done.stderr)
        cli.write_text('{"pause_apps": "mpv"}')  # a broken hand edit: a message, no traceback
        done = subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'app', 'list'], env=env, capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertTrue(done.stderr.startswith('sunshift: '), done.stderr)

    def test_the_app_in_front_is_cleaned(self):
        # F-005: spaces around the class go; a failed hyprctl says nothing.
        with mock.patch.object(sunshift, 'front_info', lambda: (' mpv ', 0)):
            self.assertEqual(sunshift.add_front_app()['added'], 'mpv')
        failed = subprocess.CompletedProcess([], 1, stdout='{"class": "mpv", "fullscreen": 2}', stderr='')
        with mock.patch.object(sunshift.subprocess, 'run', lambda *a, **k: failed):
            self.assertEqual(sunshift.front_info(), (None, 0))

    def test_choosing_a_suggestion_drops_its_source(self):
        c = sunshift.set_config(dict(location=ZURICH | dict(source='weather'), mode='solar'))
        self.assertEqual(c['location'], ZURICH)

    def test_a_broken_value_can_be_fixed(self):
        # A hand edit left one value out of range: the fix for it must get through (F-001).
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(night=7000, evening='21:00'))
        with self.assertRaises(ValueError):
            sunshift.load_config()
        self.assertEqual(sunshift.set_config(dict(night=4000))['night'], 4000)
        self.assertEqual((sunshift.load_config()['night'], sunshift.load_config()['evening']), (4000, '21:00'))

    def test_a_change_elsewhere_keeps_the_broken_value_and_says_so(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(night=7000))
        with self.assertRaisesRegex(ValueError, 'night'):
            sunshift.set_config(dict(day=6000))
        self.assertEqual(sunshift.read_json(sunshift.CONFIG / 'config.json', {}), dict(night=7000))

    def test_wifi_location_on_with_a_broken_file(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(auto_locate='yes'))
        self.patch(sunshift, 'wifi_location', lambda allowed=None: ZURICH)
        self.assertEqual(sunshift.set_config(dict(auto_locate=True))['location'], ZURICH)

    def test_reykjavik_can_be_chosen(self):
        self.assertEqual(sunshift.set_config(dict(location=REYKJAVIK, mode='solar'))['mode'], 'solar')


class Locking(TempCase):
    def test_lock_files_are_not_emptied_or_followed(self):
        # Fable on 1.9.2: config.lock, pause.lock, daemon.lock and the place list's .index.lock were opened with 'w'
        # and through a link put in their place; only the search locks had been mended.
        import places
        sunshift.STATE.mkdir(parents=True)
        other = self.tmp / 'other'
        other.write_text('keep\n')
        for name in ('config.lock', 'pause.lock', 'daemon.lock'):
            with self.subTest(name=name):
                (sunshift.STATE / name).symlink_to(other)
                with self.assertRaises(OSError):
                    sunshift.open_lock(sunshift.STATE / name)
        self.assertEqual(other.read_text(), 'keep\n')
        for name in ('config.lock', 'pause.lock', 'daemon.lock'):
            (sunshift.STATE / name).unlink()
        (sunshift.STATE / 'config.lock').write_text('x')
        with sunshift.config_lock():
            pass
        self.assertEqual((sunshift.STATE / 'config.lock').read_text(), 'x')
        self.assertIn("open_lock(S.STATE / 'pause.lock')", program_text())
        self.assertIn("open_lock(S.STATE / 'daemon.lock')", inspect.getsource(sunshift.daemon))
        self.assertIn("_open_lock(path.with_name('.index.lock'))", inspect.getsource(places))
        index_lock = self.tmp / '.index.lock'
        index_lock.symlink_to(other)
        with self.assertRaises(OSError):
            places._open_lock(index_lock)
        self.assertEqual(other.read_text(), 'keep\n')

    def assert_unlocked(self):
        with (sunshift.STATE / 'config.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises if someone holds it

    def edited(self, *edits):
        """While Sunshift is between reading and replacing config.json, an editor saves it: each edit once, at the next
        flush of a file to the disk (config.lock keeps only Sunshift's own processes apart; files-3)."""
        path, real, left = sunshift.CONFIG / 'config.json', os.fsync, list(edits)

        def fsync(fd):
            real(fd)
            if left:
                change = left.pop(0)
                (path.parent / 'editor').write_text(json.dumps((json.loads(path.read_text()) if path.exists() else {}) | change))
                os.replace(path.parent / 'editor', path)
        return mock.patch.object(os, 'fsync', fsync)

    def test_a_hand_edit_between_reading_and_replacing_the_settings_stays(self):
        self.patch(sunshift, 'front_info', lambda: ('gimp', 0))
        bern = ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: bern)
        solar_times = dict(mode='solar', location=ZURICH, auto_locate=True)
        for name, before, write, saved in (
                ('set', {}, lambda: sunshift.set_config(dict(night=3000)), dict(night=3000)),
                ('a place', {}, lambda: sunshift.set_config(dict(mode='solar', location=ZURICH)), dict(location=ZURICH)),
                ('a consent taken back', dict(osm_search=True), lambda: sunshift.set_config(dict(osm_search=False)), dict(osm_search=False)),
                ('the brightness keys', {}, lambda: sunshift.step_brightness('down'), dict(brightness=95)),
                ('the wheel in the evening', {}, lambda: sunshift.night_step(1), dict(night=sunshift.DEFAULT['night'] - sunshift.HOLD['step'])),
                ('the screen turned up', dict(brightness=70), sunshift.undim, dict(brightness=100)),
                ('a screen', {}, lambda: sunshift.set_screen('DP-1', 'neutral'), dict(neutral_screens=['DP-1'])),
                ('an app added', dict(pause_apps=['mpv']), sunshift.add_front_app, dict(pause_apps=['mpv', 'gimp'])),
                ('an app removed', dict(pause_apps=['mpv', 'gimp']), lambda: sunshift.remove_app('mpv'), dict(pause_apps=['gimp'])),
                ('the Wi-Fi refresh', solar_times, sunshift.relocate, dict(location=bern))):
            with self.subTest(name):
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(**before))
                with self.edited(dict(evening='21:15')):
                    write()
                now = sunshift.load_config()
                self.assertEqual(now['evening'], '21:15')
                self.assertEqual({key: now[key] for key in saved}, saved)
                self.assertEqual([p.name for p in sunshift.CONFIG.iterdir()], ['config.json'])

    def test_settings_edited_again_at_the_second_try_stay_and_the_change_is_refused(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config())
        with self.edited(dict(evening='21:15'), dict(evening='21:30')), \
                self.assertRaisesRegex(ValueError, 'changed by another program meanwhile, so nothing was saved. Try again'):
            sunshift.set_config(dict(night=3000))
        now = sunshift.load_config()
        self.assertEqual((now['evening'], now['night']), ('21:30', sunshift.DEFAULT['night']))
        self.assertEqual([p.name for p in sunshift.CONFIG.iterdir()], ['config.json'])
        # The daemon turning the slider up is no click that could be answered: it leaves the file as it is.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=70))
        with self.edited(dict(brightness=60), dict(brightness=65)):
            sunshift.undim()
        self.assertEqual(sunshift.load_config()['brightness'], 65)

    def test_a_first_settings_file_that_appears_meanwhile_is_kept_too(self):
        sunshift.CONFIG.mkdir(parents=True)
        with self.edited(dict(evening='21:15')):
            sunshift.set_config(dict(night=3000))
        self.assertEqual((sunshift.load_config()['evening'], sunshift.load_config()['night']), ('21:15', 3000))

    def test_a_slider_moved_while_the_brightness_key_is_carried_out_wins(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=70))
        sunshift.atomic_json(sunshift.RUNTIME / sunshift.UNDIM_REQUEST, dict(config=sunshift.config_stamp()))
        with self.edited(dict(brightness=60)):
            self.assertIs(sunshift.undim_on_request(), False)
        self.assertEqual(sunshift.load_config()['brightness'], 60)

    def test_wifi_location_is_not_switched_on_against_a_hand_edit_at_the_last_moment(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config())
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: ZURICH)
        with self.edited(dict(evening='21:15')), self.assertRaisesRegex(ValueError, 'Wi-Fi location stays off'):
            sunshift.set_config(dict(auto_locate=True))
        now = sunshift.load_config()
        self.assertEqual((now['evening'], now['auto_locate'], now['location']), ('21:15', False, None))

    def test_a_repair_leaves_settings_that_were_mended_by_hand_meanwhile(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(night=3000) | dict(evening='25:99'))
        with self.edited(dict(evening='21:15')), self.assertRaisesRegex(ValueError, 'The settings file is fine'):
            sunshift.repair_config()
        now = sunshift.load_config()
        self.assertEqual((now['evening'], now['night']), ('21:15', 3000))
        self.assertEqual([p.name for p in sunshift.CONFIG.iterdir()], ['config.json'])

    def test_wifi_refresh_keeps_a_change_made_meanwhile(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        slow, go = threading.Event(), threading.Event()
        real = sunshift.checked_settings

        def settings(c):
            if threading.current_thread().name == 'relocate':
                slow.set()
                go.wait(10)
            return real(c)
        elsewhere = ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)
        self.patch(sunshift, 'checked_settings', settings)
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: elsewhere)
        background = threading.Thread(target=sunshift.relocate, name='relocate')
        background.start()
        self.assertTrue(slow.wait(10))
        user = threading.Thread(target=sunshift.set_config, args=(dict(night=2500),))
        user.start()
        user.join(.5)  # without a lock the user's change is saved here and overwritten below
        go.set()
        background.join(30)
        user.join(30)
        saved = sunshift.load_config()
        self.assertEqual((saved['night'], saved['location']['name']), (2500, 'Bern'))

    def test_wifi_switched_off_meanwhile_stays_off(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))

        def lookup(build=False, allowed=None):
            sunshift.set_config(dict(auto_locate=False))
            return ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)
        self.patch(solar, 'locate_wifi', lookup)
        sunshift.relocate()
        self.assertEqual((sunshift.load_config()['auto_locate'], sunshift.load_config()['location']), (False, ZURICH))

    def test_wifi_location_sends_nothing_with_fixed_times(self):
        # Final review of 2.1, datenschutz-1: after a change to fixed times, where the place plays no part, the
        # background lookup still sent the routers nearby every 12 hours. It rests now; the switch stays as saved, and
        # with sun times back the lookup runs again.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        sunshift.set_config(dict(mode='manual'))
        asked = []
        bern = ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: asked.append(allowed) or bern)
        sunshift.relocate()
        saved = sunshift.load_config()
        self.assertEqual((asked, saved['auto_locate'], saved['mode'], saved['location']), ([], True, 'manual', ZURICH))
        sunshift.set_config(dict(mode='solar'))
        sunshift.relocate()
        self.assertEqual((len(asked), sunshift.load_config()['location']), (1, bern))

    def test_fixed_times_chosen_while_a_lookup_runs_stop_its_request(self):
        # The same for a lookup under way: the check right before the request leaves says no once fixed times are
        # saved, and the place it found is not taken over.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        seen = []

        def lookup(build=False, allowed=None):
            seen.append(allowed())
            sunshift.set_config(dict(mode='manual'))
            seen.append(allowed())
            return ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)
        self.patch(solar, 'locate_wifi', lookup)
        sunshift.relocate()
        saved = sunshift.load_config()
        self.assertEqual((seen, saved['auto_locate'], saved['mode'], saved['location']), ([True, False], True, 'manual', ZURICH))

    def test_a_place_found_after_fixed_times_were_chosen_does_not_count_as_found(self):
        # Final review of 2.1: a result that came back after fixed times were chosen was thrown away, yet noted as
        # found, so sun times chosen again waited 12 hours for the next lookup. Nothing is noted now.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        old = dict(time=time.time() - 3600, error=None)
        sunshift.atomic_json(sunshift.STATE / 'locate.json', old)

        def lookup(build=False, allowed=None):
            sunshift.set_config(dict(mode='manual'))  # after the request left: the answer still comes
            return ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)
        self.patch(solar, 'locate_wifi', lookup)
        sunshift.relocate()
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'locate.json', {}), old)
        self.assertEqual(sunshift.load_config()['location'], ZURICH)

    def test_fixed_times_chosen_while_the_networks_are_listed_are_no_failure(self):
        # Final review of 2.1: the lookup held back because fixed times were chosen noted "Wi-Fi location was switched
        # off" while the switch was on, and held the next try for 15 minutes. It ends quietly now.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        old = dict(time=time.time() - sunshift.RELOCATE_EVERY - 60, error=None)
        sunshift.atomic_json(sunshift.STATE / 'locate.json', old)
        sent = []

        def nearby():
            sunshift.set_config(dict(mode='manual'))
            return [dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-50), dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-60)]
        self.patch(solar, 'nearby_wifi', nearby)
        self.patch(solar.OPENER, 'open', lambda *a, **k: sent.append(a) or self.fail('sent'))
        sunshift.relocate()  # no SystemExit: nothing failed
        located = sunshift.read_json(sunshift.STATE / 'locate.json', {})
        self.assertEqual((sent, located), ([], old))
        sunshift.set_config(dict(mode='solar'))
        self.assertLessEqual(sunshift.next_wifi_lookup(time.time(), located), time.time())  # no 15-minute hold

    def test_a_lookup_whose_daemon_is_gone_sends_and_saves_nothing(self):
        # processes-3: switching the plugin off or removing it kills the daemon at once, and its lookup went on: with the
        # consent still saved as on, the routers nearby were sent after Sunshift was gone.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        parent, routers = [4711], [dict(macAddress=f'aa:bb:cc:dd:ee:0{n}', signalStrength=-50) for n in (1, 2)]
        self.patch(os, 'getppid', lambda: parent[0])
        bern = ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)

        def ends(answer):
            parent[0] = 1
            if isinstance(answer, Exception):
                raise answer
            return answer
        cases = dict(before=(1, mock.Mock(side_effect=AssertionError('listed')), None),
                     listing=(4711, lambda: ends(routers), None),
                     answered=(4711, None, lambda **_: ends(bern)),
                     failed=(4711, None, lambda **_: ends(ValueError('No networks'))))
        for name, (parent[0], nearby, lookup) in cases.items():
            with self.subTest(name), contextlib.ExitStack() as stack:
                if nearby:
                    stack.enter_context(mock.patch.object(solar, 'nearby_wifi', nearby))
                    stack.enter_context(mock.patch.object(solar.OPENER, 'open', mock.Mock(side_effect=AssertionError('sent'))))
                else:
                    stack.enter_context(mock.patch.object(solar, 'locate_wifi', lookup))
                sunshift.relocate(4711)  # quietly: nothing failed
                self.assertEqual(sunshift.load_config()['location'], ZURICH)
                self.assertFalse((sunshift.STATE / 'locate.json').exists())
        # Gone while the sun times there were worked out: neither the place nor its calendars stay.
        real = solar.check_offsets
        before = sorted(str(path) for path in sunshift.STATE.rglob('*.json'))
        parent[0] = 4711
        with mock.patch.object(solar, 'locate_wifi', lambda **_: bern), \
                mock.patch.object(solar, 'check_offsets', lambda *args: ends(real(*args))):
            sunshift.relocate(4711)
        self.assertEqual(sunshift.load_config()['location'], ZURICH)
        self.assertEqual(sorted(str(path) for path in sunshift.STATE.rglob('*.json')), before)
        # The check right before the request leaves says it too; with the daemon still there all is as before.
        asked = []
        for parent[0], leaves in ((4711, True), (4711, False)):
            self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: asked.append(allowed()) or (
                ends(None) if leaves else None) or asked.append(allowed()) or bern)  # noqa: B023
            sunshift.relocate(4711)
            self.assertEqual(sunshift.load_config()['location'], ZURICH if leaves else bern)
        self.assertEqual(asked, [True, False, True, True])
        self.assertIsNone(sunshift.read_json(sunshift.STATE / 'locate.json', {})['error'])

    def test_a_place_found_but_not_saved_is_looked_up_again_soon_also_after_a_restart(self):
        # Codex release review 15.12., F-007: the lookup was noted as a success before the place was taken over. When
        # that failed, a restarted service read the success and waited 12 hours instead of 15 minutes.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45))

        def refused(c):
            raise ValueError('The evening would start after the morning there.')
        self.patch(sunshift, 'checked_settings', refused)
        with self.assertRaises(SystemExit):
            sunshift.relocate()
        located = sunshift.read_json(sunshift.STATE / 'locate.json', {})
        self.assertEqual(located['error'], 'The evening would start after the morning there.')
        now = located['time'] + 5
        self.assertEqual(sunshift.next_wifi_lookup(now, located), located['time'] + sunshift.RELOCATE_RETRY)
        self.assertEqual(sunshift.wifi_due(0., now, located), located['time'] + sunshift.RELOCATE_RETRY)  # after a restart
        self.assertEqual(sunshift.load_config()['location'], ZURICH)

    def test_a_lookup_ended_before_the_place_is_taken_over_has_not_counted(self):
        # Codex re-audit 15.12. (rest of F-007): the success was noted before the lookup waited for the settings; the
        # bar restarting then ended the lookup, and the next start waited 12 hours with the old place.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        old = dict(time=time.time() - sunshift.RELOCATE_EVERY - 60, error=None)
        sunshift.atomic_json(sunshift.STATE / 'locate.json', old)
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45))

        class Ended(BaseException):
            """The service ends the lookup (SIGTERM)."""

        def ended():
            raise Ended
        lock = sunshift.config_lock
        self.patch(sunshift, 'config_lock', ended)
        with self.assertRaises(Ended):
            sunshift.relocate()
        located = sunshift.read_json(sunshift.STATE / 'locate.json', {})
        self.assertEqual(located, old)
        self.assertLessEqual(sunshift.next_wifi_lookup(time.time(), located), time.time())  # due now
        # Not ended: the place is taken over, and only then noted as found.
        self.patch(sunshift, 'config_lock', lock)
        sunshift.relocate()
        located = sunshift.read_json(sunshift.STATE / 'locate.json', {})
        self.assertIsNone(located['error'])
        self.assertGreater(located['time'], old['time'])
        self.assertEqual(sunshift.load_config()['location']['name'], 'Bern')

    def test_a_consent_taken_back_counts_while_it_waits_for_the_settings_lock(self):
        # Codex re-audit 15.12., F-010: "off" was saved only once the settings' lock was free; a command holding it
        # (working out the sun calendar takes seconds) left "on" in the file, and a request under way could leave.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, osm_search=True, mode='solar', location=ZURICH))
        self.assertTrue(sunshift.osm_search() and sunshift.wifi_allowed())
        note = sunshift.RUNTIME / 'osm_search.off'
        with sunshift.config_lock():
            waiting = threading.Thread(target=sunshift.revoke, args=(dict(osm_search=False),), daemon=True)
            waiting.start()
            for _ in range(500):
                if note.exists():
                    break
                time.sleep(.01)
            self.assertTrue(waiting.is_alive(), 'it waits for the lock')
            self.assertIs(sunshift.read_config()['osm_search'], True, 'not saved yet')
            self.assertFalse(sunshift.osm_search(), 'but it counts already')
            self.assertTrue(sunshift.wifi_allowed(), 'the other consent is untouched')
        waiting.join(30)
        self.assertIs(sunshift.read_config()['osm_search'], False)
        self.assertFalse(note.exists())
        # A switching-on that saves while a newer revoke waits behind it leaves that revoke's note alone (re-audit
        # 15.12., third round): only the revoke itself takes it away. One left behind by a revoke that was ended
        # stops counting after two minutes.
        note.touch()
        sunshift.set_config(dict(osm_search=True))
        self.assertTrue(note.exists())
        self.assertFalse(sunshift.osm_search())
        os.utime(note, (time.time() - 300, time.time() - 300))
        self.assertTrue(sunshift.osm_search())
        (sunshift.RUNTIME / 'auto_locate.off').touch()
        self.assertFalse(sunshift.wifi_allowed())

    def test_a_place_chosen_while_wifi_is_switched_on_stays(self):
        # Codex on 1.9.2 (F-003): switching Wi-Fi location on looks the place up before the lock; a city chosen
        # meanwhile was overwritten by that older lookup, which also switched Wi-Fi location back on.
        sunshift.STATE.mkdir(parents=True)
        bern = ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)

        def lookup(build=False, allowed=None):
            sunshift.set_config(dict(location=bern))  # the other terminal
            return ZURICH
        self.patch(solar, 'locate_wifi', lookup)
        with self.assertRaises(ValueError):
            sunshift.set_config(dict(auto_locate=True))
        saved = sunshift.load_config()
        self.assertEqual((saved['auto_locate'], saved['location']['name']), (False, 'Bern'))

    def test_wifi_switched_off_during_its_first_lookup_stays_off(self):
        # Codex again on 1.9.2 (F-003): off saved again in another terminal changed no value, and the older switch-on
        # still went through.
        sunshift.STATE.mkdir(parents=True)

        def lookup(build=False, allowed=None):
            sunshift.set_config(dict(auto_locate=False))  # the other terminal
            return ZURICH
        self.patch(solar, 'locate_wifi', lookup)
        with self.assertRaises(ValueError):
            sunshift.set_config(dict(auto_locate=True))
        self.assertFalse(sunshift.load_config()['auto_locate'])

    def test_wifi_switched_off_just_before_the_lookup_stays_off(self):
        # Codex, third look at 1.9.2 (F-003): off saved between reading the settings and noting which file they were.
        sunshift.STATE.mkdir(parents=True)
        read, calls = sunshift.read_config, []

        def first_read_then_off():
            found = read()
            if not calls:
                calls.append(1)
                sunshift.set_config(dict(auto_locate=False))  # the other terminal
            return found
        self.patch(sunshift, 'read_config', first_read_then_off)
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: ZURICH)
        with self.assertRaises(ValueError):
            sunshift.set_config(dict(auto_locate=True))
        self.assertFalse(sunshift.load_config()['auto_locate'])

    def test_network_lookup_does_not_hold_the_lock(self):
        sunshift.STATE.mkdir(parents=True)

        def lookup(build=False, allowed=None):
            self.assert_unlocked()
            return ZURICH
        self.patch(solar, 'locate_wifi', lookup)
        self.assertTrue(sunshift.set_config(dict(auto_locate=True))['auto_locate'])
        sunshift.relocate()

    def test_a_first_lookup_that_fails_leaves_the_switch_off(self):
        # What the panel's note and DETAILS.md promise (F-309): no lookups follow a switch that never came on.
        def lookup(build=False, allowed=None):
            raise ValueError('Wi-Fi location is unavailable right now.')
        self.patch(solar, 'locate_wifi', lookup)
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            sunshift.set_config(dict(auto_locate=True))
        self.assertFalse(sunshift.load_config()['auto_locate'])

    def test_only_the_background_lookup_builds_the_place_index(self):
        # Neon on 1.9.2 (F-005): the panel's queue waits for the switch, so that lookup must not build the index
        # (15 s and more on top of the 20 s limit); the daemon's own lookup in the background may.
        asked = []
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: asked.append(build) or ZURICH)
        sunshift.set_config(dict(auto_locate=True))
        sunshift.relocate()
        self.assertEqual(asked, [False, True])

    def test_a_lookup_that_ends_after_the_uninstall_brings_nothing_back(self):
        # Neon on 1.9.2 (F-002): uninstall.sh --purge during a Wi-Fi lookup; its answer made the settings and the
        # state folder again, with the place just found.
        def lookup(build=False, allowed=None):
            shutil.rmtree(sunshift.STATE, ignore_errors=True)
            shutil.rmtree(sunshift.CONFIG, ignore_errors=True)
            return ZURICH
        self.patch(solar, 'locate_wifi', lookup)
        with self.assertRaisesRegex(ValueError, 'removed'):
            sunshift.set_config(dict(auto_locate=True))
        self.assertFalse(sunshift.STATE.exists() or sunshift.CONFIG.exists())
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        with self.assertRaises(SystemExit):
            sunshift.relocate()
        self.assertFalse(sunshift.STATE.exists() or sunshift.CONFIG.exists())

    def test_a_failed_lookup_after_the_uninstall_brings_nothing_back(self):
        def lookup(build=False, allowed=None):
            shutil.rmtree(sunshift.STATE, ignore_errors=True)
            raise ValueError('Wi-Fi location is unavailable right now.')
        self.patch(solar, 'locate_wifi', lookup)
        with self.assertRaises(ValueError):
            sunshift.set_config(dict(auto_locate=True))
        self.assertFalse(sunshift.STATE.exists())

    def test_lock_is_released_after_an_error(self):
        with self.assertRaises(ValueError):
            sunshift.set_config(dict(night=99))
        self.assert_unlocked()


class Consent(TempCase):
    """Release audit 14.12., A03 and A04: switching Wi-Fi location or the online search off is saved even when the rest
    of the settings would no longer pass, and a lookup in the background that is already under way sends nothing once
    the switch is off."""

    # P1: valid JSON, Wi-Fi location already on, and offsets the save today refuses
    P1 = dict(mode='solar', location=dict(name='Example', latitude=60.17, longitude=24.94, timezone='Europe/Helsinki'),
              twilight=True, sunrise_offset=-120, sunset_offset=120, auto_locate=True, osm_search=True)

    def setUp(self):
        super().setUp()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.P1)
        with self.assertRaises(ValueError):
            sunshift.solar_settings(sunshift.read_config())  # the precondition: the schedule no longer passes

    def test_each_switch_alone_and_both_go_off_and_stay_off(self):
        for changes in (dict(auto_locate=False), dict(osm_search=False), dict(auto_locate=False, osm_search=False)):
            with self.subTest(changes=changes):
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.P1)
                answer = sunshift.set_config(changes)
                saved = json.loads((sunshift.CONFIG / 'config.json').read_text())
                self.assertEqual(saved, self.P1 | changes, 'only the switch changes')
                for key, value in changes.items():
                    self.assertIs(answer[key], value)
                    self.assertIs(sunshift.load_config()[key], value, 'as the daemon reads it after a restart')

    def test_switching_on_and_other_changes_are_still_checked(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.P1 | dict(auto_locate=False, osm_search=False))
        for changes in (dict(osm_search=True), dict(night=3000), dict(auto_locate=False, night=3000)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                sunshift.set_config(changes)

    def test_a_save_that_fails_reports_no_success(self):
        def broken(path, data, *read):
            raise OSError('disk full')
        self.patch(sunshift, 'atomic_json', broken)
        with self.assertRaises(OSError):
            sunshift.set_config(dict(auto_locate=False))

    def test_after_the_switch_is_off_the_background_lookup_ends_before_the_lookup_tool(self):
        sunshift.set_config(dict(auto_locate=False))
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: self.fail('no lookup after the switch is off'))
        sunshift.relocate()

    def test_switched_off_while_the_networks_are_listed_sends_nothing(self):
        # P4: the switch goes off during the scan; the request must not leave, the late answer is not saved.
        sent = []

        def nearby():
            sunshift.set_config(dict(auto_locate=False))
            return [dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-50), dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-60)]
        self.patch(solar, 'nearby_wifi', nearby)
        self.patch(solar.OPENER, 'open', lambda *a, **k: sent.append(a) or self.fail('sent'))
        with self.assertRaises(SystemExit):
            sunshift.relocate()
        self.assertEqual(sent, [])
        self.assertIs(sunshift.load_config()['auto_locate'], False)
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'locate.json', {})['error'], solar.WIFI_OFF)

    def test_broken_schedule_keeps_real_switches(self):
        # F-304: one value that does not pass (here an evening colour of 7000 K) put the defaults in the panel for
        # everything, also for the two switches: saved as on, shown as off, and "off" then did nothing.
        path = sunshift.CONFIG / 'config.json'
        sunshift.atomic_json(path, dict(night=7000, auto_locate=True, osm_search=True))
        for key in sunshift.CONSENTS:
            data = sunshift.panel_data()
            self.assertTrue(data['config_unreadable'])
            self.assertFalse(data['consent_unknown'])
            self.assertTrue(data['config'][key])
            sunshift.set_config({key: False})
            self.assertFalse(sunshift.panel_data()['config'][key])
        self.assertEqual(sunshift.read_config(), dict(night=7000, auto_locate=False, osm_search=False))
        path.write_text('{')
        self.assertTrue(sunshift.panel_data()['consent_unknown'])

    def test_a_coordinate_too_large_for_a_float_is_a_broken_setting(self):
        # External review of 2.1, F-005b: a latitude of 401 digits raised an OverflowError, which the panel showed as
        # "Unexpected answer" and the daemon as a crash in every round, instead of broken settings.
        path = sunshift.CONFIG / 'config.json'
        path.write_text(json.dumps(dict(mode='solar', location=ZURICH | dict(latitude=10**400))))
        data = sunshift.panel_data()
        self.assertTrue(data['config_unreadable'])
        with self.assertRaisesRegex(sunshift.BrokenSettings, 'coordinates'):
            sunshift.read_round(time.time())

    def test_the_panel_shows_a_switch_as_on_only_when_it_counts_as_on(self):
        # What the panel shows is what the checks before a request go by: only a saved true.
        path = sunshift.CONFIG / 'config.json'
        for saved in ('yes', 1, None, [1], False):
            with self.subTest(saved=saved):
                sunshift.atomic_json(path, dict(night=7000, auto_locate=saved, osm_search=saved))
                data = sunshift.panel_data()
                self.assertEqual((data['config']['auto_locate'], data['config']['osm_search']), (False, False))
                self.assertEqual((sunshift.wifi_allowed(), sunshift.osm_search()), (False, False))
                self.assertFalse(data['consent_unknown'])

    def test_no_file_and_a_file_that_passes_are_not_unknown(self):
        (sunshift.CONFIG / 'config.json').unlink()
        data = sunshift.panel_data()
        self.assertEqual((data['consent_unknown'], data['config_unreadable']), (False, False))
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(osm_search=True))
        data = sunshift.panel_data()
        self.assertEqual((data['consent_unknown'], data['config']['osm_search'], data['config']['auto_locate']), (False, True, False))

    def test_a_file_that_cannot_be_read_leaves_the_switches_unknown(self):
        path = sunshift.CONFIG / 'config.json'
        for content in (b'{', b'[1, 2]', b'\xff\xfe{}'):
            with self.subTest(content=content):
                path.write_bytes(content)
                data = sunshift.panel_data()
                self.assertTrue(data['consent_unknown'])
                self.assertTrue(data['config_unreadable'])
                # bedienung-1: while Sunshift runs, the state line shows this text as it is, so the path in it can
                # be typed off.
                with mock.patch.object(sunshift, 'daemon_runs', return_value=True):
                    self.assertIn(str(path), sunshift.panel_data()['error'])

    def test_switching_wifi_on_sends_nothing_while_the_settings_are_broken(self):
        # F-304: "on" looked the place up (the routers' addresses left) and only then refused the save for the
        # broken value.
        path = sunshift.CONFIG / 'config.json'
        sunshift.atomic_json(path, dict(night=7000, auto_locate=False))
        before = path.read_bytes()
        self.patch(solar, 'locate_wifi', lambda *a, **k: self.fail('a lookup for a save that is refused'))
        with self.assertRaisesRegex(ValueError, 'night'):
            sunshift.set_config(dict(auto_locate=True))
        self.assertEqual(path.read_bytes(), before)

    def test_switching_wifi_on_still_mends_a_broken_place(self):
        # The lookup brings the place and the mode, so a broken saved place does not stand in its own way.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(mode='solar', location=dict(name='x'), auto_locate=False))
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: ZURICH)
        sunshift.set_config(dict(auto_locate=True))
        saved = sunshift.load_config()
        self.assertEqual((saved['auto_locate'], saved['location'], saved['mode']), (True, ZURICH, 'solar'))

    def test_an_unreadable_file_is_not_written_over_by_an_off_and_nothing_is_sent(self):
        path = sunshift.CONFIG / 'config.json'
        path.write_text('{')
        for changes in (dict(auto_locate=False), dict(osm_search=False)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                sunshift.set_config(changes)
        self.assertEqual(path.read_bytes(), b'{')
        self.assertEqual((sunshift.wifi_allowed(), sunshift.osm_search()), (False, False))

    def test_the_first_lookup_the_user_starts_is_not_stopped_by_the_old_off(self):
        # Switching Wi-Fi location on asks before it is saved as on: that lookup has its own consent, the click.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=False))
        # Its consent is asked again before anything is sent (F-302): the old "off" in the file does not count against it.
        asked = []
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: asked.append(allowed()) or ZURICH)
        sunshift.set_config(dict(auto_locate=True))
        self.assertEqual(asked, [True])
        self.assertIs(sunshift.load_config()['auto_locate'], True)

    def test_a_grant_older_than_the_revoke_does_not_switch_it_on_again(self):
        # F-302: the bar says when each `set` was asked for. One asked for before the switch went off, and run after
        # it, is refused and starts no lookup; one asked for later counts.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, osm_search=True))
        sunshift.set_config(dict(auto_locate=False, osm_search=False))
        self.patch(solar, 'nearby_wifi', lambda: self.fail('unexpected scan'))
        for key in sunshift.CONSENTS:
            with self.assertRaisesRegex(ValueError, 'withdrawn'):
                sunshift.set_answer({key: True}, asked=time.time() - 10)
            self.assertFalse(sunshift.read_config()[key])
        self.assertTrue(sunshift.set_answer(dict(osm_search=True), asked=time.time() + 1)['config']['osm_search'])

    def test_the_first_lookup_switched_off_while_the_networks_are_listed_asks_nothing(self):
        sunshift.set_config(dict(auto_locate=False))

        def scan():
            sunshift.set_config(dict(auto_locate=False))
            return [{}, {}]
        self.patch(solar, 'nearby_wifi', scan)
        self.patch(solar.OPENER, 'open', lambda *a, **k: self.fail('request after revoke'))
        with self.assertRaisesRegex(ValueError, 'switched off'):
            sunshift.set_config(dict(auto_locate=True))
        self.assertFalse(sunshift.wifi_allowed())

    def test_the_first_lookup_gives_its_gate_the_consent(self):
        sunshift.set_config(dict(auto_locate=False))
        self.patch(solar, 'nearby_wifi', lambda: [{}, {}])

        def connect(*args, **kwargs):
            gate = solar._REQUEST.gate
            gate.check()
            sunshift.set_config(dict(auto_locate=False))
            gate.check()
            self.fail('send after revoke')
        self.patch(solar.OPENER, 'open', connect)
        with self.assertRaisesRegex(ValueError, 'switched off'):
            sunshift.set_config(dict(auto_locate=True))


class FirstLookup(TempCase):
    """F-302: Wi-Fi location switched on and off again while its first lookup is under way. What leaves the computer
    is counted at the socket: the real set_config, locate_wifi, gate and connection, with a pair of sockets in place of
    the network and two made-up access points."""

    POINTS = [dict(macAddress='aa:bb:cc:dd:ee:01', signalStrength=-50), dict(macAddress='aa:bb:cc:dd:ee:02', signalStrength=-60)]

    def setUp(self):
        super().setUp()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config())
        self.received, self.servers = [], []
        self.during_scan = self.during_connect = None

        def scan():
            if self.during_scan:
                self.during_scan()
            return self.POINTS
        self.patch(solar, 'nearby_wifi', scan)
        import http.client
        self.patch(http.client.HTTPSConnection, 'connect', lambda connection: self.connect(connection))
        self.addCleanup(lambda: [server.join(10) for server in self.servers])

    def connect(self, connection):
        if self.during_connect:
            self.during_connect()
        ours, theirs = socket.socketpair()
        theirs.settimeout(10)

        def serve():
            # BeaconDB's side: counts what arrives and answers a whole request with a place.
            got = b''
            with theirs:
                while True:
                    try:
                        chunk = theirs.recv(65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    got += chunk
                    self.received.append(chunk)
                    head, gap, body = got.partition(b'\r\n\r\n')
                    length = re.search(rb'content-length: *(\d+)', head, re.I)
                    if gap and length and len(body) >= int(length[1]):
                        answer = json.dumps(dict(location=dict(lat=47.37, lng=8.54), accuracy=100)).encode()
                        theirs.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n'
                                       b'Connection: close\r\n\r\n%s' % (len(answer), answer))
                        break
        server = threading.Thread(target=serve)
        server.start()
        self.servers.append(server)
        connection.sock = ours

    def sent(self):
        for server in self.servers:
            server.join(10)
        return b''.join(self.received)

    def saved(self):
        return sunshift.read_config()['auto_locate']

    def test_without_a_revoke_the_access_points_go_out_and_it_is_saved_as_on(self):
        # The control: the stand-in network works, so 0 bytes in the other tests mean something.
        c = sunshift.set_config(dict(auto_locate=True))
        self.assertIn(b'aa:bb:cc:dd:ee:01', self.sent())
        self.assertIs(self.saved(), True)
        self.assertEqual((c['location']['latitude'], c['location']['longitude']), (47.37, 8.54))

    def test_switched_off_while_the_networks_are_listed_nothing_leaves(self):
        self.during_scan = lambda: sunshift.set_config(dict(auto_locate=False))
        with self.assertRaisesRegex(ValueError, 'switched off, so nothing was sent'):
            sunshift.set_config(dict(auto_locate=True))
        self.assertEqual(self.sent(), b'')
        self.assertIs(self.saved(), False)
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'locate.json', {})['error'], solar.WIFI_OFF)

    def test_switched_off_while_it_connects_nothing_leaves(self):
        self.during_connect = lambda: sunshift.set_config(dict(auto_locate=False))
        with self.assertRaisesRegex(ValueError, 'switched off, so nothing was sent'):
            sunshift.set_config(dict(auto_locate=True))
        self.assertEqual(self.sent(), b'')
        self.assertIs(self.saved(), False)

    def test_a_revoke_still_waiting_for_the_settings_counts(self):
        # Its note is there before it has the settings' lock: the lookup asks for it, not only for the saved file.
        def note():
            sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)
            (sunshift.RUNTIME / 'auto_locate.off').touch()
        self.during_connect = note
        with self.assertRaisesRegex(ValueError, 'switched off, so nothing was sent'):
            sunshift.set_config(dict(auto_locate=True))
        self.assertEqual(self.sent(), b'')

    def test_another_setting_saved_meanwhile_sends_nothing_and_says_what_happened(self):
        # S4: the wheel saved an evening colour during the lookup. Nothing leaves, as the saved settings are no longer
        # the ones the click was made on, but nobody switched Wi-Fi location off, so the message does not say so.
        self.during_scan = lambda: sunshift.set_config(dict(night=3500))
        with self.assertRaisesRegex(ValueError, 'Settings changed meanwhile, so Wi-Fi location stays off. Try again.'):
            sunshift.set_config(dict(auto_locate=True))
        self.assertEqual(self.sent(), b'')
        self.assertIs(self.saved(), False)
        self.assertEqual(sunshift.read_config()['night'], 3500)
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'locate.json', {})['error'],
                         'Settings changed meanwhile, so Wi-Fi location stays off. Try again.')

    def test_a_grant_asked_for_before_the_revoke_sends_nothing(self):
        # The bar's order: the revoke ran beside the queue and is done; the grant asked for before it starts only now.
        sunshift.set_config(dict(auto_locate=False), asked=time.time())
        with self.assertRaisesRegex(ValueError, 'withdrawn'):
            sunshift.set_config(dict(auto_locate=True), asked=time.time() - 5)
        self.assertEqual(self.sent(), b'')
        self.assertEqual(self.servers, [])


class ClickTimes(TempCase):
    """F-302, S1: a revoke counts from the moment it was asked for, not from the moment its process got to write its
    note, a few tenths of a second later. Off and right on again from the bar ends as on."""

    def setUp(self):
        super().setUp()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(osm_search=True))

    def grant(self, asked):
        return sunshift.set_config(dict(osm_search=True), asked=asked)['osm_search']

    def note(self):
        return (sunshift.RUNTIME / 'osm_search.revoked').stat().st_mtime

    def test_on_right_after_off_stays_on(self):
        clicked = time.time() - 5  # the revoke's process ran only now
        sunshift.set_config(dict(osm_search=False), asked=clicked)
        self.assertAlmostEqual(self.note(), clicked, places=3)
        for asked in (clicked - .02, clicked):
            with self.subTest(asked=asked - clicked), self.assertRaisesRegex(ValueError, 'This permission was withdrawn'):
                self.grant(asked)
            self.assertIs(sunshift.read_config()['osm_search'], False)
        self.assertIs(self.grant(clicked + .02), True)
        self.assertIs(sunshift.read_config()['osm_search'], True)

    def test_a_grant_overtaken_at_the_lock_by_a_later_off_is_refused(self):
        # Final review of 2.1, datenschutz-2: an "on" that passed the first check and then waits for the settings lock
        # behind a later "off" is stopped only by the second check under the lock; no test held that one.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(osm_search=False))
        clicked, real, overtook = time.time() - 5, sunshift.config_lock, []

        @contextlib.contextmanager
        def overtaken():
            if not overtook:
                overtook.append(True)
                sunshift.set_config(dict(osm_search=False), asked=clicked + 1)  # gets the lock first
            with real():
                yield
        self.patch(sunshift, 'config_lock', overtaken)
        with self.assertRaisesRegex(ValueError, 'withdrawn'):
            self.grant(clicked)
        self.assertEqual(overtook, [True])
        self.assertIs(sunshift.read_config()['osm_search'], False)

    def test_replaying_the_panels_off_after_a_newer_grant_does_not_cancel_it(self):
        click = round(time.time() - 10, 3)
        sunshift.set_config(dict(osm_search=False), asked=click)
        self.assertIs(self.grant(click + 1), True)
        stamp = sunshift.revoke_stamp('osm_search')
        sunshift.set_config(dict(osm_search=False), asked=click)
        self.assertTrue(sunshift.osm_search())
        # Nor does the replay look like a new revoke to a switching-on that is just being saved (set_config).
        self.assertEqual(sunshift.revoke_stamp('osm_search'), stamp)
        sunshift.set_config(dict(osm_search=False), asked=click + 2)
        self.assertFalse(sunshift.osm_search())

    def test_a_set_of_several_that_waited_does_not_cancel_a_newer_grant_either(self):
        # External review 22.12., F-003 (F-415): the bar takes a consent back at once and runs the whole `set` later.
        click = round(time.time() - 10, 3)
        sunshift.set_config(dict(osm_search=False), asked=click)
        self.assertIs(self.grant(click + 1), True)
        saved = sunshift.set_config(dict(osm_search=False, night=3200), asked=click)
        self.assertEqual((saved['osm_search'], saved['night']), (True, 3200))
        saved = sunshift.set_config(dict(osm_search=False, night=3300), asked=click + 2)
        self.assertEqual((saved['osm_search'], saved['night']), (False, 3300))

    def test_a_replayed_off_neither_stops_a_newer_search_nor_takes_a_newer_offs_note(self):
        # External review 22.12., F-004 (F-416): consent_off() goes by a note that the replay set and took away.
        click, seen, read = round(time.time() - 10, 3), [], sunshift.read_config
        sunshift.set_config(dict(osm_search=False), asked=click)
        self.grant(click + 1)
        with mock.patch.object(sunshift, 'read_config', lambda: seen.append(sunshift.consent_off('osm_search')) or read()):
            sunshift.set_config(dict(osm_search=False), asked=click)
        self.assertEqual(set(seen), {False})
        waiting = sunshift.RUNTIME / 'osm_search.off'  # a newer switch-off waits for the settings
        waiting.touch()
        sunshift.set_config(dict(osm_search=False), asked=click)
        self.assertTrue(waiting.exists())

    def test_two_revokes_that_arrive_in_the_wrong_order_keep_the_later_click(self):
        base = time.time() - 100
        sunshift.set_config(dict(osm_search=False), asked=base + 11)
        sunshift.set_config(dict(osm_search=False), asked=base + 10)
        self.assertAlmostEqual(self.note(), base + 11, places=3)
        with self.assertRaisesRegex(ValueError, 'withdrawn'):
            self.grant(base + 10.5)
        self.assertIs(self.grant(base + 11.5), True)

    def test_a_note_from_the_future_blocks_nothing_and_the_next_revoke_sets_it_anew(self):
        # The wall clock was set back since: the note no longer says what came first.
        sunshift.set_config(dict(osm_search=False))
        path, now = sunshift.RUNTIME / 'osm_search.revoked', time.time()
        os.utime(path, (now + 3600, now + 3600))
        self.assertIs(self.grant(now), True)
        sunshift.set_config(dict(osm_search=False), asked=time.time())
        self.assertLessEqual(self.note(), time.time())
        with self.assertRaisesRegex(ValueError, 'withdrawn'):
            self.grant(now - 1)

    def test_a_revoke_without_a_usable_click_time_counts_from_its_start(self):
        for asked in (None, float('nan'), time.time() + 3600):
            with self.subTest(asked=asked):
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(osm_search=True))
                before = time.time()
                sunshift.set_config(dict(osm_search=False), asked=asked)
                self.assertTrue(before - 1 <= self.note() <= time.time(), self.note())
                self.assertIs(sunshift.read_config()['osm_search'], False)
        self.assertIs(self.grant(None), True)  # a direct terminal command has no click time
        self.assertIs(self.grant(float('nan')), True)

    def test_the_note_is_no_longer_the_one_of_a_revoke_under_way(self):
        # The note of a revoke on its way (.off) is taken away once it is saved, as before: left behind, it would
        # stop every lookup for two minutes.
        sunshift.set_config(dict(osm_search=False), asked=time.time())
        self.assertFalse((sunshift.RUNTIME / 'osm_search.off').exists())
        self.assertFalse(sunshift.consent_off('osm_search'))

    def run_py(self, *words):
        env = os.environ | PYTHON_ENV | dict(
            XDG_CONFIG_HOME=str(self.tmp / 'xc'), XDG_STATE_HOME=str(self.tmp / 'xs'), XDG_RUNTIME_DIR=str(self.tmp / 'xr'),
            HOME=str(self.tmp), PATH=self.path())
        done = subprocess.run([sys.executable, '-P', str(ROOT / 'share/run.py'), *words], env=env, capture_output=True,
                              text=True, cwd=self.tmp, timeout=60)
        return json.loads(done.stdout)

    def test_the_command_line_takes_the_click_time_of_a_set(self):
        (self.tmp / 'xr').mkdir()
        now = time.time()
        self.assertIs(self.run_py('set', '{"osm_search":true}')['config']['osm_search'], True)
        self.assertIs(self.run_py('set', '{"osm_search":false}', '--asked', str(now))['config']['osm_search'], False)
        refused = self.run_py('set', '{"osm_search":true}', '--asked', str(now - .5))
        self.assertEqual((refused['ok'], refused['error']), (False, 'This permission was withdrawn. Turn it on again if needed.'))
        self.assertIs(self.run_py('set', '{"osm_search":true}', '--asked', str(now + .5))['config']['osm_search'], True)
        self.run_py('set', '{"osm_search":false}', '--asked', str(now + 1))
        self.assertIs(self.run_py('set', '{"osm_search":true}')['config']['osm_search'], True)  # a terminal: no time, taken


class RejectedPlace(TempCase):
    """Release audit 14.12., A13 (P2): a place refused as the base of sun times leaves no calendar with its name and
    coordinates, and the calendars of the place saved before stay as they were."""

    REJECTED = dict(name='Rejected place', latitude=60.17, longitude=24.94, timezone='Europe/Helsinki')
    STRICT = dict(twilight=True, sunrise_offset=-120, sunset_offset=120)

    def calendars(self):
        folder = sunshift.STATE / 'calendars'
        return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob('*.json')} if folder.exists() else {}

    def test_a_save_that_fails_leaves_the_calendars_of_the_saved_place(self):
        # F-307: the calendars of the new place moved in before the settings were written. When that write failed,
        # they stayed, with the name and the coordinates of a place that was never saved, and those of the saved
        # place were gone.
        sunshift.set_config(dict(mode='solar', location=ZURICH))
        before = self.calendars()
        with mock.patch.object(sunshift, 'atomic_json', side_effect=OSError('full')), self.assertRaises(OSError):
            sunshift.set_config(dict(location=self.REJECTED))
        self.assertEqual(self.calendars(), before)
        self.assertFalse(list(sunshift.STATE.glob('.candidate-*')))
        self.assertEqual(sunshift.load_config()['location'], ZURICH)
        self.assertEqual(solar._calendar.cache_info().currsize, 0, 'nothing of the trial stays cached')

    def test_wifi_refresh_that_cannot_save_leaves_no_calendar_of_the_place_found(self):
        sunshift.set_config(dict(mode='solar', location=ZURICH))
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', sunshift.read_config() | dict(auto_locate=True))
        before = self.calendars()
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None, **more: self.REJECTED)
        real = sunshift.atomic_json

        def full(path, data, *read):
            if path.name == 'config.json':
                raise OSError('full')
            real(path, data, *read)
        with mock.patch.object(sunshift, 'atomic_json', full), self.assertRaises(SystemExit):
            sunshift.relocate()
        self.assertEqual(self.calendars(), before)
        self.assertEqual(sunshift.load_config()['location'], ZURICH)

    def test_a_calendar_that_cannot_be_tidied_does_not_fail_the_save(self):
        # Once the settings are written, nothing may report the save as failed and skip what follows it.
        sunshift.set_config(dict(mode='solar', location=ZURICH))
        followed = []
        self.patch(sunshift, 'pause_follows_schedule', lambda *a: followed.append(a))
        with mock.patch.object(solar, '_tidy', side_effect=OSError('busy')):
            sunshift.set_config(dict(location=self.REJECTED))
        self.assertEqual(sunshift.load_config()['location'], self.REJECTED)
        self.assertEqual(len(followed), 1)
        self.assertEqual(solar._calendar.cache_info().currsize, 0)

    def test_a_candidate_of_a_killed_run_is_removed_with_the_next_save(self):
        # A run killed while it tried a place left its trial folder, with the place's name, for good.
        sunshift.set_config(dict(mode='solar', location=ZURICH))
        left = sunshift.STATE / '.candidate-killed' / 'calendars' / 'x'
        left.mkdir(parents=True)
        (left / '2026.json').write_text('{"location": {"name": "Rejected place"}}')
        sunshift.set_config(dict(night=3000))
        self.assertFalse(list(sunshift.STATE.glob('.candidate-*')))

    def test_a_candidate_of_a_killed_run_is_removed_by_a_save_with_fixed_times_too(self):
        # Review of P3: only a save with sun times tidied up. A first place choice killed while the schedule still
        # had fixed times, and a user who stays on fixed times, kept the unsaved place's name for good.
        self.assertEqual(sunshift.load_config()['mode'], 'manual')
        left = sunshift.STATE / '.candidate-killed' / 'calendars' / 'x'
        left.mkdir(parents=True)
        (left / '2026.json').write_text('{"location": {"name": "Rejected place"}}')
        sunshift.set_config(dict(night=3000))
        self.assertFalse(list(sunshift.STATE.glob('.candidate-*')))
        self.assertEqual(sunshift.load_config()['night'], 3000)

    def test_an_app_added_while_the_calendars_are_gone_brings_back_only_the_saved_place(self):
        # Edits that never change the place let its calendars move in before they write: nothing new is in them.
        sunshift.set_config(dict(mode='solar', location=ZURICH))
        before = self.calendars()
        shutil.rmtree(sunshift.STATE / 'calendars')
        solar._calendar.cache_clear()
        self.patch(sunshift, 'front_info', lambda: ('some.app', 0))
        with mock.patch.object(sunshift, 'atomic_json', side_effect=OSError('full')), self.assertRaises(OSError):
            sunshift.add_front_app()
        self.assertEqual(self.calendars(), before)

    def test_without_a_saved_place(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode='manual', **self.STRICT))
        with self.assertRaises(ValueError):
            sunshift.set_config(dict(mode='solar', location=self.REJECTED))
        self.assertIsNone(sunshift.load_config()['location'])
        self.assertEqual(self.calendars(), {})
        solar.forget_searches(sunshift.STATE)
        self.assertFalse(any('Rejected place' in p.read_text() for p in sunshift.STATE.rglob('*') if p.is_file()))
        self.assertEqual([p.name for p in sunshift.STATE.iterdir() if p.name.startswith('.candidate')], [])

    def test_with_a_saved_place_its_calendars_stay(self):
        sunshift.set_config(dict(mode='solar', location=ZURICH))
        before = self.calendars()
        self.assertEqual(len(before), 2)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', sunshift.read_config() | dict(mode='manual', **self.STRICT))
        with self.assertRaises(ValueError):
            sunshift.set_config(dict(mode='solar', location=self.REJECTED))
        self.assertEqual(self.calendars(), before)
        self.assertEqual(sunshift.load_config()['location'], ZURICH)

    def test_a_place_that_passes_keeps_its_calendars_and_drops_the_old(self):
        sunshift.set_config(dict(mode='solar', location=ZURICH))
        old = set(self.calendars())
        sunshift.set_config(dict(location=self.REJECTED))  # without the strict offsets it passes
        now = set(self.calendars())
        self.assertEqual(len(now), 2)
        self.assertFalse(old & now)
        self.assertTrue(all('Rejected place' in (sunshift.STATE / 'calendars' / name).read_text() for name in now))


class NoRequestsWhileTyping(TempCase):
    """The extra probe of the instructions for package 2: typing, Enter, an empty or broken place list and no match
    make no request outside the computer; only a search the user asks for online does."""

    def test_offline_search_sends_nothing(self):
        sent = []
        self.patch(solar.OPENER, 'open', lambda *a, **k: sent.append(a) or self.fail('a request left'))
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(osm_search=True))
        for query in ('Z', 'Zur', 'Zurich', 'no such place xyz', ''):
            with self.subTest(query=query):
                try:
                    solar.suggest_locations(query)
                    solar.find_locations(query, sunshift.STATE, online=False, osm=True)
                except ValueError:
                    pass  # no match, or the list could not be read: an error, still no request
        self.assertEqual(sent, [])


class LinkedSettings(TempCase):
    """Release audit 14.12., A04 (D7): a config.json that is a link into another folder is watched there too, also
    after the link is moved to another target."""

    def test_the_target_folder_is_watched_and_follows_the_link(self):
        sunshift.CONFIG.mkdir(parents=True, exist_ok=True)
        first, second = self.tmp / 'dotfiles-a', self.tmp / 'dotfiles-b'
        for folder in (first, second):
            folder.mkdir()
            (folder / 'sunshift.json').write_text('{}\n')
        link = sunshift.CONFIG / 'config.json'
        link.symlink_to(first / 'sunshift.json')
        self.assertEqual(sunshift.watched_names()[str(first)], {'sunshift.json'})
        sleeper = sunshift.Sleeper(sunshift.watched_names(), refresh=sunshift.watched_names)
        self.addCleanup(sleeper.close)
        sleeper.watch_folders()
        self.assertIn(first, sleeper.names)
        sunshift.atomic_json(link, dict(night=3000))  # saved through the link, into its target
        self.assertTrue(link.is_symlink())
        self.assertTrue(sleeper.file_events(), 'the change in the target folder wakes the daemon')
        link.unlink()
        link.symlink_to(second / 'sunshift.json')
        self.assertTrue(sleeper.file_events())
        self.assertIn(second, sleeper.names)
        sunshift.atomic_json(link, dict(night=2900))
        self.assertTrue(sleeper.file_events())


class LocateCommand(TempCase):
    def run_locate(self, *args):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['sunshift', 'locate', *args]), contextlib.redirect_stdout(out):
            sunshift.main()
        return json.loads(out.getvalue())

    def piped(self, text, *words, held=False):
        """The command line with this text on its standard input (held: which nobody closes): its JSON answer."""
        reader, writer = os.pipe()
        self.addCleanup(lambda: held and os.close(writer))
        os.write(writer, text.encode())
        if not held:
            os.close(writer)
        out = io.StringIO()
        with open(reader) as stdin, mock.patch.object(sys, 'stdin', stdin), mock.patch.object(sys, 'argv', ['sunshift', *words]), \
                contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            sunshift.main()
        return json.loads(out.getvalue())

    def test_the_place_the_settings_and_the_app_come_over_stdin(self):
        # network-1: as arguments, every account on the computer could read them while the command ran.
        with mock.patch.object(solar, 'find_locations', return_value=([], False)) as search, \
                mock.patch.object(solar, 'suggest_locations', return_value=[]) as suggest:
            self.assertIs(self.piped('Example Street 12, Zürich', 'locate', '--offline', '--stdin')['ok'], True)
            self.piped('--online\n', 'locate', '--live', '--offline', '--stdin')  # as echo ends it
        self.assertEqual((search.call_args.args[0], suggest.call_args.args[0]), ('Example Street 12, Zürich', '--online'))
        place = dict(name='Bern', latitude=46.95, longitude=7.45, timezone='Europe/Zurich')
        self.assertIs(self.piped(json.dumps(dict(location=place, pause_apps=['mpv', 'gimp'])), 'set', '--stdin', '--asked', '5')['ok'], True)
        saved = sunshift.load_config()
        self.assertEqual((saved['location']['name'], saved['location']['latitude']), ('Bern', 46.95))
        self.assertEqual(self.piped('mpv', 'app', 'remove', '--stdin')['removed'], 'mpv')
        self.assertEqual(sunshift.load_config()['pause_apps'], ['gimp'])

    def test_an_input_that_is_empty_closed_too_long_or_never_ends_is_said(self):
        def error(*args, **options):
            answer = self.piped(*args, **options)
            self.assertIs(answer['ok'], False)
            return answer['error']
        self.assertEqual(error('', 'set', '--stdin'), 'No settings came in on standard input.')
        self.assertEqual(error('', 'locate', '--offline', '--stdin'), 'Enter a city, district or postal code (at least 2 characters).')
        self.assertEqual(error('', 'app', 'remove', '--stdin'), 'Name the app to remove.')
        with mock.patch.object(sunshift, 'STDIN_LIMIT', 20):
            self.assertIs(self.piped('{"night": 3000}     ', 'set', '--stdin')['ok'], True)  # 20 bytes
            self.assertEqual(error('{"night": 3100}      ', 'set', '--stdin'), 'The text on standard input is too long.')
        with mock.patch.object(sunshift, 'STDIN_PATIENCE', .05), \
                mock.patch.object(select, 'select', side_effect=select.select) as waits:
            self.assertEqual(error('{"night": 3200}', 'set', '--stdin', held=True), 'The text on standard input did not end in time.')
        left = [call.args[3] for call in waits.call_args_list]
        self.assertTrue(.05 >= left[0] > left[1], left)  # the limit is for the whole text, not for each part of it
        self.assertEqual(sunshift.load_config()['night'], 3000)
        out = io.StringIO()
        with mock.patch.object(sys, 'stdin', None), mock.patch.object(sys, 'argv', ['sunshift', 'locate', '--live', '--stdin']), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit):  # Python's stdin when it was closed before the start
            sunshift.main()
        self.assertEqual(json.loads(out.getvalue())['error'], 'Standard input is closed.')

    def test_stdin_is_refused_where_nothing_is_read_from_it(self):
        for words in (('set', '{}'), ('locate', 'Bern'), ('app', 'remove', 'mpv'), ('app', 'list'), ('pause',), ('hold', '3000')):
            with self.subTest(words=words), mock.patch.object(sys, 'argv', ['sunshift', *words, '--stdin']), \
                    contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit) as refused:
                sunshift.main()
            self.assertEqual(refused.exception.code, 2)
            self.assertIn('--stdin goes with set, locate or app remove', said.getvalue())

    def test_preparing_an_incomplete_place_list_fails(self):
        # Codex on 2.0, F-005: with a file of the shipped place list missing, --prepare said ok, the panel unlocked
        # Use, and the suggestion fell back to the nearest main city's time zone, an hour off near a zone border.
        import places
        out = io.StringIO()
        with mock.patch.object(places, 'DATA', self.tmp / 'missing'), mock.patch.object(places, 'connect') as connect, \
                mock.patch.object(sys, 'argv', ['sunshift', 'locate', '--prepare']), contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit) as failed:
            sunshift.main()
        self.assertEqual(failed.exception.code, 1)
        self.assertEqual(json.loads(out.getvalue()),
                         dict(ok=False, error='The place list that comes with Sunshift is incomplete. Reinstall Sunshift.'))
        connect.assert_not_called()
        with mock.patch.object(places, 'connect') as connect:
            self.assertEqual(self.run_locate('--prepare'), dict(ok=True))
        connect.assert_called_once()

    def test_openstreetmap_follows_the_setting_and_online_the_flag(self):
        # F-004: Nominatim is off unless switched on, and switching needs no update.
        self.assertIs(sunshift.load_config()['osm_search'], False)
        with mock.patch.object(solar, 'find_locations', return_value=([], False)) as search:
            self.run_locate('--', 'Bern')
            sunshift.set_config(dict(osm_search=True))
            self.run_locate('--online', '--', 'Bern')
        self.assertEqual([c.kwargs for c in search.call_args_list],
                         [dict(online=False, osm=False, osm_allowed=sunshift.osm_search),
                          dict(online=True, osm=True, osm_allowed=sunshift.osm_search)])
        with self.assertRaisesRegex(ValueError, r'^osm_search: Use true or false\.$'):
            sunshift.set_config(dict(osm_search='yes'))

    def test_the_panel_can_say_that_openstreetmap_is_off(self):
        # Neon on 1.9.2 (F-001): the panel shows the switch as off at once, but saves it in a command of its own; a
        # search started right after still read "on" from the settings file and asked OpenStreetMap.
        sunshift.set_config(dict(osm_search=True))
        with mock.patch.object(solar, 'find_locations', return_value=([], True)) as search:
            self.run_locate('--online', '--no-osm', '--', 'Bern')
            self.run_locate('--online', '--', 'Bern')
        self.assertEqual([c.kwargs for c in search.call_args_list],
                         [dict(online=True, osm=False, osm_allowed=sunshift.osm_search),
                          dict(online=True, osm=True, osm_allowed=sunshift.osm_search)])

    def test_offline_is_said_out_loud(self):
        # Marketplace review of 1.9.0 (#16856): a newer panel over an older program reached a search that went online
        # on a miss. The panel now says --offline, which older programs refuse instead of searching.
        with mock.patch.object(solar, 'find_locations', return_value=([], False)) as search:
            self.run_locate('--offline', '--', 'Bern')
        self.assertEqual(search.call_args.kwargs['online'], False)
        with mock.patch.object(sys, 'argv', ['sunshift', 'locate', '--offline', '--online', '--', 'Bern']), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            sunshift.main()

    def test_prepare_builds_the_index_of_the_place_list(self):
        path = self.tmp / 'index-x.sqlite'
        with mock.patch.dict(os.environ, {'SUNSHIFT_PLACES_INDEX': str(path)}):
            self.assertEqual(self.run_locate('--prepare'), dict(ok=True))
        self.assertTrue(path.exists())

    def test_preparing_a_damaged_index_builds_it_again_or_fails(self):
        # Codex on 2.0, F-002: garbage at the index path said ok, and the panel unlocked Use over an empty search.
        import places
        path = self.tmp / 'index-damaged.sqlite'
        path.write_bytes(os.urandom(700))
        with mock.patch.dict(os.environ, {'SUNSHIFT_PLACES_INDEX': str(path)}):
            self.assertEqual(self.run_locate('--prepare'), dict(ok=True))
            with contextlib.closing(sqlite3.connect(path)) as db:  # A19
                self.assertEqual(db.execute('SELECT count(*) > 0 FROM places').fetchone(), (1,))
            path.write_bytes(os.urandom(700))
            out = io.StringIO()
            with mock.patch.object(places, 'build', side_effect=OSError('No space left on device')), \
                    mock.patch.object(sys, 'argv', ['sunshift', 'locate', '--prepare']), \
                    contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as failed:
                sunshift.main()
        self.assertEqual(failed.exception.code, 1)
        self.assertFalse(json.loads(out.getvalue())['ok'])

    def test_a_broken_other_setting_does_not_stop_the_search(self):
        # CodeRabbit 01.12.: the search read the whole settings, so a bad saved location blocked finding a new one.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(location=dict(name='Old', latitude=1, longitude=1,
                                                                               timezone='Gone/Zone'), osm_search=True))
        with self.assertRaises(ValueError):
            sunshift.load_config()
        with mock.patch.object(solar, 'find_locations', return_value=([], True)) as search:
            self.assertEqual(self.run_locate('--', 'Bern'), dict(ok=True, results=[], online=True))
        self.assertIs(search.call_args.kwargs['osm'], True)
        (sunshift.CONFIG / 'config.json').write_text('not json')
        self.assertIs(sunshift.osm_search(), False)

    def test_the_daemon_removes_old_searches_on_its_own(self):
        # Re-audit 01.12. (F-008): someone who never opens the panel again kept searches older than 30 days.
        old = time.time() - (solar.SEARCH_CACHE_DAYS * 86400 + 60)
        sunshift.atomic_json(sunshift.STATE / 'search-cache.json', {'old': [old, []]})
        sunshift.forget_old_searches()
        self.assertFalse((sunshift.STATE / 'search-cache.json').exists())
        self.assertIn('forget_old_searches()', inspect.getsource(loop.Loop.look))

    def test_forget_removes_the_saved_searches(self):
        sunshift.atomic_json(sunshift.STATE / 'search-cache.json', {'5:0:CH:bern': [time.time(), []]})
        self.assertTrue(sunshift.panel_data()['search_history'])
        self.assertEqual(self.run_locate('--forget'), dict(ok=True))
        self.assertFalse((sunshift.STATE / 'search-cache.json').exists())
        self.assertFalse(sunshift.panel_data()['search_history'])


class Schedule(TempCase):
    def at_clock_change(self):
        """Run in a zone with summer time; the daemon and the tests use the system's local time."""
        old = os.environ.get('TZ')
        os.environ['TZ'] = 'Europe/Berlin'
        time.tzset()

        def back():
            if old is None:
                os.environ.pop('TZ', None)
            else:
                os.environ['TZ'] = old
            time.tzset()
        self.addCleanup(back)

    def test_a_morning_ramp_at_the_clock_change_runs_once(self):
        # F-006: fixed times followed the wall clock, so 02:15-02:45 ran twice when the clocks went back.
        self.at_clock_change()
        c = config(morning='02:15', evening='20:00', transition=30)
        first = dt.datetime(2026, 10, 25, 2, 30, fold=0).timestamp()   # 02:30 summer time, mid-ramp
        second = dt.datetime(2026, 10, 25, 2, 30, fold=1).timestamp()  # 02:30 again, one hour later
        self.assertEqual(second - first, 3600)
        self.assertAlmostEqual(sunshift.schedule_night(c, first), .5)
        self.assertEqual(sunshift.schedule_night(c, second), 0)
        self.assertEqual(sunshift.phase(c, second), 'day')
        # Spring: 02:15 does not exist. The ramp runs once all the same, and the night ends before 04:00.
        before = dt.datetime(2026, 3, 29, 1, 59).timestamp()
        after = dt.datetime(2026, 3, 29, 4, 0).timestamp()
        self.assertEqual(sunshift.schedule_night(c, before), 1)
        self.assertEqual(sunshift.schedule_night(c, after), 0)
        shares = [sunshift.schedule_night(c, before + n * 60) for n in range(0, 121)]
        self.assertEqual(sum(1 for a, b in itertools.pairwise(shares) if b > a), 0)  # never warmer again
        # The next morning the profile ends at is the same moment the ramp starts.
        self.assertEqual(sunshift.next_morning(first - 1800, c), dt.datetime(2026, 10, 25, 2, 15, fold=0).timestamp())

    def twilight_day(self, location, date, **changes):
        c = config(mode='solar', location=location, twilight=True, transition=60, day=6500, night=3000, **changes)
        return c, solar.day(sunshift.STATE, location, date)

    def test_with_twilight_the_fades_span_dusk_and_dawn(self):
        # The user's choice, 04.12.: the evening fades from sunset until the end of civil dusk, the morning from
        # the start of civil dawn until sunrise, so their length follows the seasons.
        for date in (dt.date(2026, 6, 21), dt.date(2026, 12, 21)):
            with self.subTest(date=date):
                c, raw = self.twilight_day(ZURICH, date)
                night = lambda t: sunshift.schedule_night(c, t)
                self.assertEqual(night(raw['sunset'] - 60), 0)
                self.assertAlmostEqual(night((raw['sunset'] + raw['dusk']) / 2), .5)
                self.assertEqual(night(raw['dusk']), 1)
                self.assertEqual(night(raw['dawn'] - 60), 1)
                self.assertAlmostEqual(night((raw['dawn'] + raw['sunrise']) / 2), .5)
                self.assertEqual(night(raw['sunrise']), 0)
                self.assertEqual(sunshift.next_morning(raw['dawn'] - 600, c), raw['dawn'])
                self.assertEqual(sunshift.next_evening(raw['sunset'] - 600, c), raw['sunset'])

    def test_twilight_moves_with_the_offsets(self):
        c, raw = self.twilight_day(ZURICH, dt.date(2026, 9, 1), sunrise_offset=-30, sunset_offset=30)
        self.assertEqual(sunshift.schedule_night(c, raw['sunset'] + 1800 - 60), 0)
        self.assertEqual(sunshift.schedule_night(c, raw['dusk'] + 1800), 1)
        self.assertEqual(sunshift.schedule_night(c, raw['dawn'] - 1800 - 60), 1)
        self.assertEqual(sunshift.schedule_night(c, raw['sunrise'] - 1800), 0)

    def test_white_nights_keep_the_fade_length(self):
        c, raw = self.twilight_day(REYKJAVIK, dt.date(2026, 6, 21))
        self.assertIsNone(raw['dusk'])
        self.assertAlmostEqual(sunshift.schedule_night(c, raw['sunset'] + 1800), .5)
        self.assertEqual(sunshift.schedule_night(c, raw['sunset'] + 3600), 1)

    def test_offsets_that_with_twilight_would_swallow_a_night_are_refused(self):
        # Review 04.12. (F-003): the check knew only sunrise and sunset; with twilight the morning starts at dawn, and
        # in Helsinki -2 h / +2 h ran it into the evening before, so 34 nights in June vanished.
        helsinki = dict(name='Helsinki', latitude=60.17, longitude=24.94, timezone='Europe/Helsinki')
        changes = dict(mode='solar', location=helsinki, sunrise_offset=-120, sunset_offset=120)
        self.assertEqual(sunshift.solar_settings(config(**changes))['sunrise_offset'], -120)  # fine without twilight
        with self.assertRaises(ValueError):
            sunshift.solar_settings(config(twilight=True, **changes))
        self.assertTrue(sunshift.solar_settings(config(twilight=True, **changes | dict(sunrise_offset=0, sunset_offset=0)))['twilight'])

    def test_the_panel_gets_dawn_and_dusk(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode='solar', location=ZURICH, twilight=True))
        self.assertEqual(set(sunshift.panel_data()['sun']), {'sunrise', 'sunset', 'dawn', 'dusk'})

    def test_saving_a_place_answers_with_the_evening_start(self):
        # UX C2: after the first place the panel names the new evening time; it is the one "Evening starts" shows.
        done = sunshift.set_answer(dict(location=ZURICH, mode='solar'))
        self.assertEqual(done['config']['location'], ZURICH)
        self.assertRegex(done['evening'], r'^\d\d:\d\d$')
        self.assertEqual(done['evening'], sunshift.panel_data()['schedule']['evening'])
        self.assertNotIn('evening', sunshift.set_answer(dict(night=3400)))  # other changes answer as before

    def test_the_panel_says_how_long_twilight_lasts_today(self):
        # FEAT-001 (review 04.12., chosen by the user): "twilight · 41 min today", or none in white nights.
        c, _ = self.twilight_day(ZURICH, dt.date(2026, 6, 21))
        minutes = sunshift.twilight_minutes(c, sunshift.dated_schedule(c, dt.date(2026, 6, 21)))
        self.assertTrue(35 <= minutes['morning'] <= 50 and 35 <= minutes['evening'] <= 50, minutes)
        c, _ = self.twilight_day(REYKJAVIK, dt.date(2026, 6, 21))
        self.assertEqual(sunshift.twilight_minutes(c, sunshift.dated_schedule(c, dt.date(2026, 6, 21))),
                         dict(morning=None, evening=None))
        plain = config(mode='solar', location=ZURICH)
        self.assertIsNone(sunshift.twilight_minutes(plain, sunshift.dated_schedule(plain, dt.date(2026, 6, 21))))
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode='solar', location=ZURICH, twilight=True))
        self.assertEqual(set(sunshift.panel_data()['twilight']), {'morning', 'evening'})

    def test_twilight_is_only_for_sun_times(self):
        manual = dict(morning='07:00', evening='20:00')
        now = time.mktime((2026, 6, 21, 20, 30, 0, 0, 0, -1))
        self.assertEqual(sunshift.schedule_night(config(twilight=True, **manual), now),
                         sunshift.schedule_night(config(**manual), now))
        for value in (1, 'yes', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config(twilight=value)
        self.assertIs(config()['twilight'], False)

    def test_a_short_day_right_after_the_spring_gap_still_happens(self):
        # Review 01.12. (F-010): a morning inside the missing hour moved an hour on, behind the evening, and the
        # day vanished. It now starts when the clocks jump, at 03:00.
        self.at_clock_change()
        c = config(morning='02:45', evening='03:15', transition=10)
        self.assertEqual(sunshift.dated_schedule(c, dt.date(2026, 3, 29))['sunrise'],
                         dt.datetime(2026, 3, 29, 3, 0).timestamp())
        self.assertEqual(sunshift.schedule_night(c, dt.datetime(2026, 3, 29, 3, 10).timestamp()), 0)
        self.assertEqual(sunshift.schedule_night(c, dt.datetime(2026, 3, 28, 3, 0).timestamp()), 0)  # a normal day
        # A profile or pause ends when the morning starts, at 03:00 too, not at 03:45 (CodeRabbit 02.12.).
        night = dt.datetime(2026, 3, 29, 1, 0).timestamp()
        self.assertEqual(sunshift.next_morning(night, c), dt.datetime(2026, 3, 29, 3, 0).timestamp())
        self.assertEqual(sunshift.next_morning(night - 86400, c), dt.datetime(2026, 3, 28, 2, 45).timestamp())

    def test_a_day_wholly_inside_the_spring_gap_still_brings_the_evening(self):
        # Codex on 1.9.2 (F-004): morning and evening both in the skipped hour start together at 03:00; the morning
        # won the tie and the day colour stayed until the next morning.
        self.at_clock_change()
        c = config(morning='02:15', evening='02:45', transition=10)
        self.assertEqual(sunshift.schedule_night(c, dt.datetime(2026, 3, 29, 3, 20).timestamp()), 1)
        # Codex again: no fade from the day colour either, as that day never came.
        for minute in (0, 5):
            self.assertEqual(sunshift.schedule_night(c, dt.datetime(2026, 3, 29, 3, minute).timestamp()), 1)
        self.assertEqual(sunshift.schedule_night(c, dt.datetime(2026, 3, 29, 12, 0).timestamp()), 1)

    def test_night_share(self):
        c = config(morning='07:00', evening='20:00', transition=60)
        for hour, minute, share in ((12, 0, 0), (20, 30, .5), (21, 0, 1), (3, 0, 1), (7, 30, .5), (8, 0, 0)):
            now = dt.datetime(2026, 3, 3, hour, minute).timestamp()
            with self.subTest(hour=hour, minute=minute):
                self.assertAlmostEqual(sunshift.schedule_night(c, now), share)

    def test_a_fade_step(self):
        # T-04 (29.11.): one second's worth at most, also after a suspend; a clock set back does not fade backwards;
        # the goal is reached exactly, not passed.
        self.assertEqual(sunshift.ramp(6500, 3000, 100), 6350)
        self.assertEqual(sunshift.ramp(6500, 3000, -5), 6500)
        self.assertEqual(sunshift.ramp(3000, 6500, .5), 3075)
        self.assertEqual(sunshift.ramp(4010, 4000, 1), 4000)
        self.assertEqual(sunshift.ramp(100, 60, 1, rate=6), 94)

    def test_brightness_holds_all_day_except_while_paused(self):
        c = config(morning='07:00', evening='20:00', transition=60, brightness=60)
        for hour, minute in ((12, 0), (20, 30), (23, 0)):
            now = dt.datetime(2026, 3, 3, hour, minute).timestamp()
            with self.subTest(hour=hour):
                self.assertEqual(sunshift.target_gamma(c, False, now), 60)
                self.assertEqual(sunshift.target_gamma(c, True, now), 100)

    def test_dimming_alone_has_a_night(self):
        c = config(day=6500, night=6500, brightness=60)
        self.assertEqual(sunshift.phase(c, dt.datetime(2026, 3, 3, 23, 30).timestamp()), 'night')
        self.assertEqual(sunshift.phase(c, dt.datetime(2026, 3, 3, 12, 0).timestamp()), 'day')

    def test_reykjavik_midsummer(self):
        c = config(mode='solar', location=REYKJAVIK)
        day = at('Atlantic/Reykjavik', 2026, 6, 21, 13, 0)
        night = at('Atlantic/Reykjavik', 2026, 6, 22, 1, 30)
        self.assertEqual(round(sunshift.schedule_temperature(c, day)), 6500)
        self.assertEqual(round(sunshift.schedule_temperature(c, night)), 4000)
        first, second = sunshift.next_evening(day, c), sunshift.tomorrow_evening(day, c)
        self.assertEqual(dt.datetime.fromtimestamp(first, ZoneInfo('Atlantic/Reykjavik')).date(), dt.date(2026, 6, 22))
        self.assertGreater(second - first, 23 * 3600)

    def test_tomorrow_just_before_a_sunset_after_midnight(self):
        c = config(mode='solar', location=REYKJAVIK)
        zone = ZoneInfo('Atlantic/Reykjavik')
        now = at('Atlantic/Reykjavik', 2026, 6, 22, 0, 1)
        first = dt.datetime.fromtimestamp(sunshift.next_evening(now, c), zone)
        second = dt.datetime.fromtimestamp(sunshift.tomorrow_evening(now, c), zone)
        self.assertEqual(first.date(), dt.date(2026, 6, 22))
        self.assertEqual(second.date(), dt.date(2026, 6, 23))

    def test_tomorrow_with_an_evening_after_midnight(self):
        # Neon on 1.9.2 (F-006): with fixed times and an evening after midnight (a day from 08:00 to 01:00) "tomorrow's
        # evening" was the next one for 23 hours of the day: no button for it, and `sunshift tomorrow` ended a day early.
        # The evening that ends today's day is today's, also at 00:00 sharp.
        for evening in ('01:00', '00:00'):
            c = config(evening=evening, morning='08:00')
            hour = int(evening[:2])
            for now, first, second in ((dt.datetime(2026, 6, 22, 12, 0), 23, 24), (dt.datetime(2026, 6, 22, 22, 0), 23, 24),
                                       (dt.datetime(2026, 6, 23, 0, 30), 23 if hour else 24, 24 if hour else 25),
                                       (dt.datetime(2026, 6, 23, 2, 0), 24, 25)):
                with self.subTest(evening=evening, now=now):
                    stamp = now.timestamp()
                    self.assertEqual(dt.datetime.fromtimestamp(sunshift.next_evening(stamp, c)), dt.datetime(2026, 6, first, hour, 0))
                    self.assertEqual(dt.datetime.fromtimestamp(sunshift.tomorrow_evening(stamp, c)), dt.datetime(2026, 6, second, hour, 0))

    def test_tomorrow_with_fixed_times_in_one_day(self):
        c = config(evening='20:00', morning='07:00')
        for now, first in ((dt.datetime(2026, 6, 22, 12, 0), 22), (dt.datetime(2026, 6, 22, 21, 0), 23), (dt.datetime(2026, 6, 22, 0, 30), 22)):
            with self.subTest(now=now):
                stamp = now.timestamp()
                self.assertEqual(dt.datetime.fromtimestamp(sunshift.next_evening(stamp, c)), dt.datetime(2026, 6, first, 20, 0))
                self.assertEqual(dt.datetime.fromtimestamp(sunshift.tomorrow_evening(stamp, c)), dt.datetime(2026, 6, 23, 20, 0))

    def test_tomorrow_is_the_next_day(self):
        c = config(mode='solar', location=ZURICH)
        for hour in (0, 12, 23):
            now = at('Europe/Zurich', 2026, 11, 3, hour, 30)
            evening = dt.datetime.fromtimestamp(sunshift.tomorrow_evening(now, c), ZoneInfo('Europe/Zurich'))
            self.assertEqual(evening.date(), dt.date(2026, 11, 4))


class Panel(TempCase):
    def panel(self, zone, *when):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode='solar', location=ZURICH | dict(timezone=zone)))
        self.env(XDG_STATE_HOME=str(self.tmp / 'xdg'))
        with mock.patch.object(sunshift.time, 'time', return_value=at(zone, *when)):
            return sunshift.panel_data()

    def test_now_is_the_clock_on_days_with_23_and_25_hours(self):
        self.assertEqual(self.panel('Europe/Zurich', 2026, 10, 25, 23, 30)['now_minute'], 1410)
        self.assertEqual(self.panel('Europe/Zurich', 2026, 3, 29, 23, 30)['now_minute'], 1410)
        self.assertEqual(self.panel('Europe/Zurich', 2026, 7, 1, 0, 0)['now_minute'], 0)

    def in_zone(self, zone):
        self.addCleanup(time.tzset)  # registered first, so it runs after the zone below is taken back
        self.env(TZ=zone)
        time.tzset()

    def curve_at(self, settings, now):
        """The curve the panel draws at this moment, its point for now, and what the schedule sets then."""
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', settings)
        self.env(XDG_STATE_HOME=str(self.tmp / 'xdg'))
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            data = sunshift.panel_data()
        self.assertEqual(data['now_minute'] % 5, 0)
        return data['curve'], data['curve'][round(data['now_minute']) // 5], round(sunshift.schedule_temperature(settings, now))

    def twice(self, zone, *when):
        """Both passes of a time the clocks show twice in autumn."""
        return [dt.datetime(*when, fold=fold, tzinfo=ZoneInfo(zone)).timestamp() for fold in (0, 1)]

    def test_cache_times_cannot_break_the_panel_or_the_daemon(self):
        path = sunshift.STATE / 'search-cache.json'
        good = {'fresh': [time.time() - 10, []]}
        for read in (sunshift.forget_old_searches, sunshift.panel_data):
            sunshift.atomic_json(path, good | {'future': [time.time() + 86400, []], 'huge': [10**400, []],
                                             'inf': [float('inf'), []], 'nan': [float('nan'), []]})
            data = read()
            if data is not None:
                self.assertTrue(data['search_history'])
            self.assertEqual(json.loads(path.read_text()), good)

    def test_status_with_an_active_preview(self):
        now = time.time()
        status = dict(updated=now, temperature=3100, preview=dict(temperature=3100, until=now + 10))
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', status)
        self.assertEqual(sunshift.snapshot(), status)
        self.assertEqual(sunshift.panel_data()['temperature'], 3100)
        for preview in ({}, {'temperature': 3100}, dict(temperature=10**400, until=now), dict(temperature=3100, until=float('inf'))):
            self.assertFalse(sunshift.status_readable(status | dict(preview=preview)))

    def test_the_curve_follows_the_pass_that_runs_of_an_hour_that_comes_twice(self):
        # F-308: in the second pass the curve read that hour as the first, and "now" on it showed a colour the
        # screen did not have.
        self.in_zone('Europe/Zurich')
        settings = config(morning='02:00', evening='20:00', transition=60)
        first, second = self.twice('Europe/Zurich', 2026, 10, 25, 2, 30)
        self.assertEqual(second - first, 3600)
        self.assertEqual(self.curve_at(settings, first)[1:], (5250, 5250))
        self.assertEqual(self.curve_at(settings, second)[1:], (6500, 6500))
        for name, changes in (('evening', dict(morning='07:00', evening='02:30', transition=30)),
                              ('late stage', dict(bedtime=True, bedtime_start='02:15', bedtime_night=2700))):
            for wall in ((2, 0), (2, 30), (2, 55)):
                for fold, now in enumerate(self.twice('Europe/Zurich', 2026, 10, 25, *wall)):
                    with self.subTest(name=name, wall=wall, fold=fold):
                        _, drawn, set_then = self.curve_at(config(**changes), now)
                        self.assertEqual(drawn, set_then)

    def test_the_curve_of_a_place_in_another_zone_follows_the_pass_too(self):
        # Sun times run on the place's clock (a time with a zone, another branch than fixed times).
        self.in_zone('America/New_York')
        settings = config(mode='solar', location=ZURICH | dict(timezone='Europe/Zurich'), bedtime=True,
                          bedtime_start='02:15', bedtime_night=2700)
        seen = []
        for now in self.twice('Europe/Zurich', 2026, 10, 25, 2, 30):
            _, drawn, set_then = self.curve_at(settings, now)
            self.assertEqual(drawn, set_then)
            seen.append(drawn)
        self.assertNotEqual(seen[0], seen[1])  # the late stage begins between the two passes

    def test_only_the_hour_that_comes_twice_differs_between_its_passes(self):
        self.in_zone('Europe/Zurich')
        settings = config(morning='02:00', evening='20:00', transition=60)
        first, second = (self.curve_at(settings, now)[0] for now in self.twice('Europe/Zurich', 2026, 10, 25, 2, 30))
        self.assertEqual(len(first), 289)
        self.assertEqual([step for step in range(289) if first[step] != second[step]], list(range(24, 36)))

    def test_the_curve_is_the_schedule_on_the_day_with_23_hours(self):
        self.in_zone('Europe/Zurich')
        settings = config(morning='02:00', evening='20:00', transition=60)
        for wall in ((1, 30), (3, 30), (12, 0)):
            with self.subTest(wall=wall):
                _, drawn, set_then = self.curve_at(settings, at('Europe/Zurich', 2026, 3, 29, *wall))
                self.assertEqual(drawn, set_then)

    def test_status_follows_the_schedule_when_nothing_else_applies(self):
        self.assertEqual(sunshift.status_text({}), 'Following your schedule')

    def test_app_pause_is_shown(self):
        self.assertEqual(sunshift.status_text(dict(app='gimp')), 'Paused · gimp is in front')
        self.assertEqual(sunshift.status_text(dict(app='gimp', paused=True, until=-1)), 'Paused · until you resume')

    def test_app_pause_is_not_a_timed_pause(self):
        sunshift.atomic_json(sunshift.STATE / 'status.json',
                             dict(temperature=6500, target=6500, paused=True, app='gimp', until=0, phase='night', error=None,
                                  updated=at('Europe/Zurich', 2026, 7, 1, 23, 0)))
        data = self.panel('Europe/Zurich', 2026, 7, 1, 23, 0)
        self.assertEqual((data['paused'], data['app'], data['status']), (False, 'gimp', 'Paused · gimp is in front'))

    def test_one_evening_button_after_the_evening_began(self):
        self.assertTrue(self.panel('Europe/Zurich', 2026, 7, 1, 12, 0)['next_sunset_today'])
        self.assertFalse(self.panel('Europe/Zurich', 2026, 7, 1, 23, 0)['next_sunset_today'])

    def test_two_evening_buttons_before_a_sunset_after_midnight(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode='solar', location=REYKJAVIK))
        with mock.patch.object(sunshift.time, 'time', return_value=at('Atlantic/Reykjavik', 2026, 6, 21, 20, 0)):
            self.assertTrue(sunshift.panel_data()['next_sunset_today'])


class ZoneChange(TempCase):
    """zeitplan-1: with fixed times the schedule runs on the computer's clock. When its time zone changes under the
    running daemon (a trip), a profile's morning and the evening a colour is held until are those of the new clock,
    as a pause until the evening already was."""

    def setUp(self):
        super().setUp()
        self.addCleanup(time.tzset)  # registered first, so it runs after the zone below is taken back
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00'))

    def zone(self, name):
        self.env(TZ=name)
        time.tzset()

    def saved(self):
        return sunshift.read_json(sunshift.STATE / 'profile.json', {})

    def test_a_profile_ends_at_the_morning_of_the_new_clock(self):
        for first, second in (('America/New_York', 'Europe/Berlin'), ('Europe/Berlin', 'America/New_York')):
            with self.subTest(first=first, second=second):
                self.zone(first)
                chosen = at(first, 2026, 12, 15, 21, 0)
                sunshift.profile_action('late-night', chosen)
                self.assertEqual(self.saved()['until'], at(first, 2026, 12, 16, 7, 0))
                self.zone(second)
                sunshift.follow_zone(chosen + 1800)
                self.assertEqual(self.saved()['until'], at(second, 2026, 12, 16, 7, 0))
                self.assertEqual(sunshift.active_profile(chosen + 1800)['key'], 'late-night')
                sunshift.follow_zone(chosen + 3600)  # nothing more to follow: the file stays as it is
                self.assertEqual(self.saved()['until'], at(second, 2026, 12, 16, 7, 0))

    def test_a_profile_ends_when_the_morning_of_the_new_clock_has_passed(self):
        self.zone('America/New_York')
        chosen = at('America/New_York', 2026, 12, 15, 21, 0)
        sunshift.profile_action('late-night', chosen)
        self.zone('Asia/Tokyo')  # 11:00 there, on the day the profile was to end
        sunshift.follow_zone(chosen)
        self.assertEqual(self.saved(), {})

    def test_a_profile_far_west_keeps_the_morning_of_the_day_it_was_chosen_for(self):
        # Review of zeitplan-1: the old end, 07:00 on the 16th, falls on the evening of the 15th on a clock more than
        # seven hours west. Taken as "the morning of the 15th has passed", the profile ended in the afternoon there.
        for first, second, hour in (('Europe/Berlin', 'America/Los_Angeles', 23), ('Asia/Tokyo', 'Europe/Berlin', 22),
                                    ('Europe/Berlin', 'America/Denver', 21)):
            with self.subTest(first=first, second=second):
                self.zone(first)
                chosen = at(first, 2026, 12, 15, hour, 0)
                sunshift.profile_action('late-night', chosen)
                self.zone(second)
                sunshift.follow_zone(chosen + 600)
                self.assertEqual(self.saved().get('until'), at(second, 2026, 12, 16, 7, 0))
                self.assertEqual(sunshift.active_profile(chosen + 600)['key'], 'late-night')
                sunshift.follow_zone(chosen + 1200)  # nothing more to follow
                self.assertEqual(self.saved().get('until'), at(second, 2026, 12, 16, 7, 0))

    def test_the_day_of_the_morning_stays_with_the_profile(self):
        # Through a moved morning and a brightness the user turned up, so a zone change after them finds it too.
        self.zone('Europe/Berlin')
        chosen = at('Europe/Berlin', 2026, 12, 15, 23, 0)
        sunshift.profile_action('late-night', chosen)
        self.assertEqual(self.saved()['day'], '2026-12-16')
        sunshift.set_config(dict(morning='06:30'), now=chosen + 60)
        self.assertEqual(self.saved()['until'], at('Europe/Berlin', 2026, 12, 16, 6, 30))
        self.assertEqual(sunshift.end_profile_brightness(chosen + 120), sunshift.PROFILES['late-night']['brightness'])
        self.zone('America/Los_Angeles')
        sunshift.follow_zone(chosen + 600)
        self.assertEqual(self.saved(), dict(key='late-night', until=at('America/Los_Angeles', 2026, 12, 16, 6, 30),
                                            started=chosen, slider=True, day='2026-12-16'))

    def test_a_profile_saved_without_its_day_follows_as_before(self):
        # A file from before the day was saved: the day the old end falls on, on the new clock.
        self.zone('America/New_York')
        chosen = at('America/New_York', 2026, 12, 15, 21, 0)
        sunshift.atomic_json(sunshift.STATE / 'profile.json',
                             dict(key='late-night', until=at('America/New_York', 2026, 12, 16, 7, 0), started=chosen))
        self.zone('Europe/Berlin')
        sunshift.follow_zone(chosen + 600)
        self.assertEqual(self.saved()['until'], at('Europe/Berlin', 2026, 12, 16, 7, 0))

    def test_a_colour_held_until_the_evening_ends_at_the_evening_of_the_new_clock(self):
        for first, second in (('America/New_York', 'Europe/Berlin'), ('Europe/Berlin', 'America/New_York')):
            with self.subTest(first=first, second=second):
                self.zone(first)
                held = at(first, 2026, 12, 15, 10, 0)
                sunshift.hold_action(5000, until='evening', now=held)
                self.assertEqual(self.saved()['until'], at(first, 2026, 12, 15, 20, 0))
                self.zone(second)
                sunshift.follow_zone(held + 1800)
                self.assertEqual(self.saved()['until'], at(second, 2026, 12, 15, 20, 0))
                self.assertEqual(sunshift.active_profile(held + 1800)['temperature'], 5000)

    def test_a_held_colour_ends_when_the_evening_of_the_new_clock_has_begun(self):
        # Before, it covered the evening and the late stage for as many hours as the zones are apart.
        self.zone('America/New_York')
        held = at('America/New_York', 2026, 12, 15, 15, 0)  # 21:00 in Berlin
        sunshift.hold_action(5000, until='evening', now=held)
        self.zone('Europe/Berlin')
        sunshift.follow_zone(held + 60)
        self.assertEqual(self.saved(), {})
        self.assertIsNone(sunshift.active_profile(held + 60))

    def test_ends_by_the_clock_and_sun_times_stay_as_they_are(self):
        self.zone('America/New_York')
        now = at('America/New_York', 2026, 12, 15, 10, 0)
        sunshift.hold_action(5000, minutes=60, now=now)
        before = self.saved()
        self.zone('Europe/Berlin')
        sunshift.follow_zone(now + 60)
        self.assertEqual(self.saved(), before)  # an hour is an hour on every clock
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode='solar', location=ZURICH))
        self.zone('America/New_York')
        sunshift.profile_action('reading', now)
        before = self.saved()
        self.zone('Asia/Tokyo')
        sunshift.follow_zone(now + 60)
        self.assertEqual(self.saved(), before)  # sun times run on the place's clock, wherever the computer's stands

    def test_settings_that_cannot_be_read_change_nothing(self):
        self.zone('America/New_York')
        now = at('America/New_York', 2026, 12, 15, 21, 0)
        sunshift.profile_action('late-night', now)
        before = self.saved()
        (sunshift.CONFIG / 'config.json').write_text('{')
        self.zone('Europe/Berlin')
        sunshift.follow_zone(now + 60)
        self.assertEqual(self.saved(), before)


class ZoneHint(TempCase):
    def hint(self, location, mode='solar', system='Europe/Berlin', when=(2026, 7, 1, 12, 0)):
        old = os.environ.get('TZ')
        os.environ['TZ'] = system
        time.tzset()

        def back():
            if old is None:
                os.environ.pop('TZ', None)
            else:
                os.environ['TZ'] = old
            time.tzset()
        self.addCleanup(back)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode=mode, location=location))
        with mock.patch.object(sunshift.time, 'time', return_value=at(system, *when)):
            return sunshift.panel_data()['zone_hint']

    def test_the_panel_says_when_the_towns_clock_is_not_this_computers(self):
        # IMP-05 part 2: the place's own zone is used now, so the times shown can differ from the laptop's clock.
        london = dict(name='London', latitude=51.51, longitude=-0.13, timezone='Europe/London')
        athens = dict(name='Athens', latitude=37.98, longitude=23.73, timezone='Europe/Athens')
        delhi = dict(name='Delhi', latitude=28.61, longitude=77.21, timezone='Asia/Kolkata')
        self.assertEqual(self.hint(london), "Times here are on Europe/London time, 1 hour behind this computer's clock.")
        self.assertEqual(self.hint(athens), "Times here are on Europe/Athens time, 1 hour ahead of this computer's clock.")
        self.assertEqual(self.hint(delhi), "Times here are on Asia/Kolkata time, 3 h 30 min ahead of this computer's clock.")
        # A Wi-Fi place's name is no town name ("Near London · Wi-Fi"): the hint does not use it (review F-004).
        self.assertNotIn('Wi-Fi', self.hint(london | dict(name='Near London · Wi-Fi')))
        self.assertEqual(self.hint(ZURICH), '')
        self.assertEqual(self.hint(london, mode='manual'), '')  # fixed times follow this computer's clock

    def test_a_pause_ends_on_the_places_clock_too(self):
        # Review F-004: the sunset button said 15:53 (London) and the pause then "until 16:53" (Berlin).
        for zone in ('Europe/London', 'Asia/Kolkata', 'America/Denver'):
            end = time.time() + 3 * 3600
            with self.subTest(zone=zone):
                self.assertTrue(sunshift.until_clock(end, ZoneInfo(zone)).endswith(
                    dt.datetime.fromtimestamp(end, ZoneInfo(zone)).strftime('%H:%M')))
        self.assertIn("tr('Paused · until %1', until_clock(until, tz))", inspect.getsource(sunshift.status_text))

    def test_one_reading_of_the_panel_is_one_moment(self):
        # Carbon on 1.9.2 (F-008): the panel's data took the time once and the date again from the clock, so a
        # reading across midnight mixed two days.
        zone = ZoneInfo('Europe/Zurich')
        asked = at('Europe/Zurich', 2026, 6, 21, 23, 59)
        end = at('Europe/Zurich', 2026, 6, 22, 18, 0)
        later = dt.datetime(2026, 6, 22, 0, 0, 1, tzinfo=zone)
        with mock.patch.object(sunshift.dt, 'datetime', wraps=dt.datetime) as clock:
            clock.now.return_value = later
            self.assertEqual(sunshift.until_clock(end, zone, asked), 'tomorrow 18:00')
        source = inspect.getsource(sunshift.panel_data)
        self.assertNotIn('datetime.now(', source)
        self.assertEqual(source.count('until_clock('), source.count(', tz, now)'))

    def test_the_panel_shows_the_hint(self):
        qml = panel_text()
        self.assertIn('text: String(root.info.zone_hint || "")', qml)
        self.assertIn('visible: !!root.info.zone_hint', qml)
        # Under the curve, not in the folded settings: the curve and the pause times already follow the place.
        fold = qml[qml.index('id: settingsBlock'):qml.index('// ---------- End of the settings')]
        self.assertNotIn('root.info.zone_hint', fold)


class Curve(TempCase):
    def test_the_curve_is_the_schedule_every_five_minutes(self):
        # IMP-03/IMP-06: the events are worked out once for the day, not once for each point, and a 5-minute fade
        # shows as 5 minutes. Every point must still be what the schedule says at that moment, also on the days
        # the clocks change and next to polar day and night.
        self.env(XDG_STATE_HOME=str(self.tmp / 'xdg'))
        days = ((2026, 3, 29), (2026, 10, 25), (2026, 6, 21), (2026, 12, 21), (2026, 1, 15), (2026, 5, 24),
                (2026, 12, 31))
        settings = [dict(mode='solar', location=place) for place in SUN_PLACES]
        settings += [dict(mode='solar', location=TROMSO, morning='08:00', evening='01:00'),
                     dict(mode='solar', location=INUVIK, morning='01:00', evening='20:00'),
                     dict(morning='02:15', evening='20:00', transition=5), dict(morning='08:00', evening='01:00')]
        for changes in settings:
            c = config(**changes)
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', c)
            tz = sunshift.schedule_zone(c)
            for day in days:
                midnight = dt.datetime(*day, tzinfo=tz)
                with self.subTest(place=(c['location'] or {}).get('name'), day=day, **{k: v for k, v in changes.items()
                                                                                       if k != 'location'}), \
                        mock.patch.object(sunshift.time, 'time', return_value=(midnight + dt.timedelta(hours=9)).timestamp()):
                    curve = sunshift.panel_data()['curve']
                    self.assertEqual(len(curve), 289)
                    expected = [round(sunshift.schedule_temperature(c, (midnight + dt.timedelta(minutes=5 * n)).timestamp()))
                                for n in range(289)]
                    self.assertEqual(curve, expected)

    def test_a_five_minute_fade_shows_on_the_curve(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00', transition=5,
                                                                      day=6500, night=3000))
        with mock.patch.object(sunshift.time, 'time', return_value=dt.datetime(2026, 7, 1, 12, 0).timestamp()):
            curve = sunshift.panel_data()['curve']
        evening = 20 * 12
        self.assertEqual((curve[evening], curve[evening + 1]), (6500, 3000))
        self.assertEqual(sum(1 for k in curve if 3000 < k < 6500), 0)  # no 15-minute slope

    def test_the_panel_does_not_check_next_years_calendar(self):
        # IMP-03: the panel asked for two years' calendars on every read (3 s); the year it shows is enough.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode='solar', location=ZURICH))
        with mock.patch.object(sunshift.solar, 'prepare') as prepare:
            sunshift.panel_data()
        prepare.assert_not_called()


class Pause(TempCase):
    def test_an_ended_pause_profile_or_hold_does_not_come_back_with_the_clock_set_back(self):
        # Astra on 2.0, open risks (R4): only the end time was saved, so a wall clock set back after the end (by hand,
        # or by a time service after a suspend) made them active again. The daemon writes them down as over.
        start = 1_800_000_000.0
        with mock.patch.object(sunshift.time, 'time', lambda: start):
            sunshift.pause_action('pause', 15)
        sunshift.profile_action('reading', start)
        later, back = start + 20 * 60, start + 5 * 60
        self.assertTrue(sunshift.paused(sunshift.read_pause(), back))  # what happened before
        sunshift.end_expired(later)
        self.assertFalse(sunshift.paused(sunshift.read_pause(), back))
        sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='reading', until=start + 600, started=start))
        sunshift.end_expired(later)
        self.assertIsNone(sunshift.active_profile(back))
        sunshift.hold_action(3300, minutes=15, now=start)
        sunshift.end_expired(later)
        self.assertIsNone(sunshift.active_profile(back))

    # F-306: an end no clock can show (milliseconds, infinity, a huge number) counted as a pause for good, and the
    # panel failed on its clock time. Such a pause is treated like a damaged profile: ignored and named, the schedule
    # goes on, the file stays until a pause command replaces it.
    DAMAGED_ENDS = (1800000000000, 10 ** 80, 10 ** 400, float('inf'), float('-inf'), float('nan'), 'bad', None, True, [1], -5, -0.5)

    def damaged(self, until, **more):
        path = sunshift.STATE / 'pause.json'
        sunshift.atomic_json(path, dict(until=until) | more)
        self.running()
        return path, path.read_bytes()

    def running(self):
        """A status of this moment, as of a service that runs and found nothing wrong itself."""
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=time.time()))

    def test_a_damaged_pause_end_is_ignored_and_named(self):
        for until in self.DAMAGED_ENDS:
            for more in ({}, dict(mode='evening', started=1_800_000_000.0), dict(mode='tomorrow', day='2026-06-01')):
                with self.subTest(until=until, more=more):
                    path, before = self.damaged(until, **more)
                    data = sunshift.panel_data()
                    self.assertEqual((data['paused'], data['until'], data['remaining'], data['until_text']), (False, 0, 0, ''))
                    self.assertEqual(data['error'], sunshift.PAUSE_DAMAGED)
                    self.assertEqual(data['status'], sunshift.PAUSE_DAMAGED)
                    self.assertFalse(sunshift.paused(sunshift.read_pause(), time.time()))
                    sunshift.end_expired(time.time())
                    sunshift.pause_follows_schedule(time.time(), sunshift.load_config())
                    self.assertEqual(path.read_bytes(), before, 'the file is kept as it is')

    def test_resume_and_a_new_pause_replace_a_damaged_pause(self):
        for action, saved, active in (('resume', 0, False), ('toggle', -1, True), ('pause', -1, True), ('evening', None, True)):
            with self.subTest(action=action):
                self.damaged(1800000000000)
                sunshift.pause_action(action, 0)
                data = sunshift.panel_data()
                self.assertIsNone(data['error'])
                self.assertIs(data['paused'], active)
                if saved is not None:
                    self.assertEqual(sunshift.read_json(sunshift.STATE / 'pause.json', {}), dict(until=saved))

    def test_the_damaged_pause_message_names_only_what_is_within_reach(self):
        # Review of P3: the message offered "choosing Resume", but an ignored pause counts as none, so the panel
        # shows no Resume. A new pause is what the panel offers; resume is a command.
        # P7: it named the command as "sunshift resume", the command of 1.9, which 2.0 took away. It names the one
        # that is there, as DETAILS lists it, and the bar knows a command of that name.
        command = 'omarchy-shell passport0819.sunshift resume'
        self.assertEqual(sunshift.PAUSE_DAMAGED, 'pause.json has an invalid end and is ignored. '
                         f'A new pause replaces it, and so does the command "{command}".')
        self.assertIn(f'\n{command}\n', (ROOT / 'docs/DETAILS.md').read_text())
        self.assertRegex((ROOT / 'Service.qml').read_text(), r'function resume\(\): string')
        for name in ('docs/DETAILS.md', 'CHANGELOG.md'):
            text = (ROOT / name).read_text()
            self.assertNotIn('`sunshift resume`', text[:text.index('\n## 2.0.0')] if name == 'CHANGELOG.md' else text, name)
        self.damaged(1800000000000)
        self.assertIs(sunshift.panel_data()['paused'], False, 'which is why the panel has no Resume to choose')
        self.assertEqual(sunshift.localize(sunshift.PAUSE_DAMAGED, lang='de'), 'pause.json hat ein ungültiges Ende und wird '
                         f'nicht beachtet. Eine neue Pause ersetzt die Datei, der Befehl „{command}“ auch.')

    def test_a_damaged_pause_cannot_be_extended(self):
        path, before = self.damaged(1800000000000)
        with self.assertRaisesRegex(ValueError, 'Start a timed pause'):
            sunshift.pause_action('extend', 15)
        self.assertEqual(path.read_bytes(), before)

    def test_a_damaged_pause_that_is_marked_ended_says_nothing(self):
        self.damaged(1800000000000, ended=True)
        data = sunshift.panel_data()
        self.assertEqual((data['paused'], data['error']), (False, None))

    def test_ends_a_clock_can_show_are_pauses_as_before(self):
        now = time.time()
        self.running()
        for until, active in ((-1, True), (-1.0, True), (0, False), (now + 600, True), (now - 600, False)):
            with self.subTest(until=until):
                sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=until))
                data = sunshift.panel_data()
                self.assertEqual((data['paused'], data['error']), (active, None))
        (sunshift.STATE / 'pause.json').unlink()
        self.assertEqual((sunshift.panel_data()['paused'], sunshift.panel_data()['error']), (False, None))

    def test_a_damaged_pause_does_not_hide_what_else_is_wrong(self):
        self.damaged(1800000000000)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(night=7000))
        self.assertIn('night', sunshift.panel_data()['error'])

    def test_what_has_not_ended_stays(self):
        start = 1_800_000_000.0
        sunshift.hold_action(3300, minutes=0, now=start)
        sunshift.end_expired(start + 10 ** 6)
        self.assertEqual(sunshift.active_profile(start + 10 ** 6)['temperature'], 3300)
        sunshift.atomic_json(sunshift.STATE / 'pause.json', {'until': -1})
        sunshift.end_expired(start + 10 ** 6)
        self.assertEqual(sunshift.read_pause(), {'until': -1})
        sunshift.atomic_json(sunshift.STATE / 'pause.json', {'until': start + 60})
        sunshift.profile_action('reading', start)
        sunshift.end_expired(start + 30)
        self.assertEqual(sunshift.read_pause(), {'until': start + 60})
        sunshift.end_expired(start + 90)  # its end time stays for the status, marked as over
        self.assertEqual(sunshift.read_pause(), {'until': start + 60, 'ended': True})
        sunshift.pause_action('pause', 15)  # a new pause is not over
        self.assertNotIn('ended', sunshift.read_pause())
        self.assertEqual(sunshift.active_profile(start + 30)['key'], 'reading')

    def test_pausing_is_serialized(self):
        sunshift.pause_action('pause', 10)
        before = sunshift.read_pause()['until']
        workers = [threading.Thread(target=sunshift.pause_action, args=('extend', 5)) for _ in range(8)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertAlmostEqual(sunshift.read_pause()['until'] - before, 8 * 300, delta=1)

    def test_zero_means_until_resumed(self):
        sunshift.pause_action('pause', 0)
        self.assertEqual(sunshift.read_pause()['until'], -1)

    def test_until_the_evening_tomorrow_and_the_toggle(self):
        # T-01 (29.11.): the panel's Evening and Tomorrow buttons and the shortcut's toggle had no test of their own.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00'))
        now = dt.datetime(2026, 3, 3, 12, 0).timestamp()
        def local(*when):
            return dt.datetime(2026, 3, *when).timestamp()
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            sunshift.pause_action('evening')
            saved = json.loads((sunshift.STATE / 'pause.json').read_text())  # kept if the schedule cannot be read later
            self.assertEqual(saved, dict(until=local(3, 20, 0), mode='evening', started=now, day='2026-03-03'))
            self.assertEqual(sunshift.read_pause(), saved)
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='19:00'))
            self.assertEqual(sunshift.read_pause()['until'], local(3, 19, 0))  # follows a moved evening
            sunshift.pause_action('tomorrow')
            saved = json.loads((sunshift.STATE / 'pause.json').read_text())
            self.assertEqual(saved, dict(until=local(4, 19, 0), mode='tomorrow', started=now, day='2026-03-04'))
            self.assertEqual(sunshift.read_pause(), saved)
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='21:00'))
            self.assertEqual(sunshift.read_pause()['until'], local(4, 21, 0))
            sunshift.pause_action('toggle')  # a pause runs: the toggle ends it
            self.assertEqual(sunshift.read_pause(), dict(until=0))
            sunshift.pause_action('toggle')  # none runs: an hour
            self.assertEqual(sunshift.read_pause(), dict(until=now + 3600))

    def test_the_toggle_during_a_pause_for_an_app_starts_no_pause_of_its_own(self):
        # zustand-1: the icon shows a pause while a listed app or a full-screen window is in front, and its tooltip
        # says "resume". The right-click then started an hour's pause nobody saw begin: after the film the screen
        # stayed neutral for up to an hour.
        now = dt.datetime(2026, 3, 3, 21, 0).timestamp()
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            running(paused=True, app='mpv')
            sunshift.pause_action('toggle')
            self.assertEqual(sunshift.read_pause(), dict(until=0))
            self.assertFalse(sunshift.paused(sunshift.read_pause(), now))
            running(paused=True, app=None)  # a status without an app: the pause is the saved one, or none
            sunshift.pause_action('toggle')
            self.assertEqual(sunshift.read_pause(), dict(until=now + 3600))
            sunshift.pause_action('toggle')  # a pause of its own under the app's: the toggle ends it, as before
            self.assertEqual(sunshift.read_pause(), dict(until=0))
            running()  # no pause at all: an hour, as before
            sunshift.pause_action('toggle')
            self.assertEqual(sunshift.read_pause(), dict(until=now + 3600))

    def test_the_other_pause_commands_work_during_a_pause_for_an_app(self):
        # Only the toggle asks what the icon shows; a pause chosen in the panel is a pause.
        now = dt.datetime(2026, 3, 3, 21, 0).timestamp()
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            running(paused=True, app='mpv')
            sunshift.pause_action('pause', 30)
            self.assertEqual(sunshift.read_pause(), dict(until=now + 1800))
            sunshift.pause_action('resume')
            sunshift.pause_action('pause', 0)
            self.assertEqual(sunshift.read_pause(), dict(until=-1))

    def test_a_status_left_by_a_daemon_that_is_gone_names_no_app_pause(self):
        # What a daemon that ended without a word left behind is no pause: the toggle pauses for an hour.
        now = dt.datetime(2026, 3, 3, 21, 0).timestamp()
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            running(paused=True, app='mpv', updated=now - 60)
            self.assertIsNot(sunshift.daemon_runs(), True)
            sunshift.pause_action('toggle')
            self.assertEqual(sunshift.read_pause(), dict(until=now + 3600))
            sunshift.pause_action('resume')
            sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=now, stopped=True, error=None, app='mpv', paused=True))
            sunshift.pause_action('toggle')
            self.assertEqual(sunshift.read_pause(), dict(until=now + 3600))

    def test_an_evening_moved_before_the_pause_ends_it(self):
        # Like a hold (reaudit 05.12., F-014): begun at 19:55 until the 20:00 evening, an evening moved to 19:45 meant
        # the next day's evening, counted from the pause's start. It ends at the evening of the day it was for.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00'))
        start, later = dt.datetime(2026, 3, 3, 19, 55).timestamp(), dt.datetime(2026, 3, 3, 19, 57).timestamp()
        with mock.patch.object(sunshift.time, 'time', return_value=start):
            sunshift.pause_action('evening')
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='19:45'))
        with mock.patch.object(sunshift.time, 'time', return_value=later):
            pause = sunshift.read_pause()
        self.assertEqual(pause['until'], dt.datetime(2026, 3, 3, 19, 45).timestamp())
        self.assertFalse(sunshift.paused(pause, later))

    def test_a_pause_that_ended_stays_over_when_the_evening_moves_later(self):
        # Review 05.12. (F-001): read again after every change, an ended pause came back with an evening set later.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00'))
        start, after = dt.datetime(2026, 3, 3, 19, 0).timestamp(), dt.datetime(2026, 3, 3, 20, 15).timestamp()
        with mock.patch.object(sunshift.time, 'time', return_value=start):
            sunshift.pause_action('evening')
        with mock.patch.object(sunshift.time, 'time', return_value=after):
            sunshift.set_config(dict(evening='21:00'), now=after)
            self.assertFalse(sunshift.paused(sunshift.read_pause(), after))

    def test_a_running_pause_keeps_an_evening_moved_later(self):
        # The other half of F-001: the new evening is saved, so the pause does not end at the old one.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00'))
        start, change = dt.datetime(2026, 3, 3, 19, 0).timestamp(), dt.datetime(2026, 3, 3, 19, 57).timestamp()
        with mock.patch.object(sunshift.time, 'time', return_value=start):
            sunshift.pause_action('evening')
        with mock.patch.object(sunshift.time, 'time', return_value=change):
            sunshift.set_config(dict(evening='21:00'), now=change)
        saved = json.loads((sunshift.STATE / 'pause.json').read_text())
        self.assertEqual(saved['until'], dt.datetime(2026, 3, 3, 21, 0).timestamp())
        later = dt.datetime(2026, 3, 3, 20, 30).timestamp()
        with mock.patch.object(sunshift.time, 'time', return_value=later):
            self.assertTrue(sunshift.paused(sunshift.read_pause(), later))

    def test_an_old_pause_finds_an_evening_after_midnight(self):
        # Review 05.12. (F-007): without a saved day, an evening at 00:10 belongs to the day before; moved to 23:50
        # it is that day's 23:50, not the next day's.
        before, c = config(morning='07:00', evening='00:10'), config(morning='07:00', evening='23:50')
        saved = dt.datetime(2026, 6, 22, 0, 10).timestamp()
        self.assertEqual(sunshift.planned_evening(c, None, saved, before), dt.datetime(2026, 6, 21, 23, 50).timestamp())
        # CodeRabbit 05.12.: the day comes from the settings it was saved with, not from the closest new evening.
        before, c = config(morning='07:00', evening='23:00'), config(morning='07:00', evening='09:00')
        saved = dt.datetime(2026, 3, 3, 23, 0).timestamp()
        self.assertEqual(sunshift.planned_evening(c, None, saved, before), dt.datetime(2026, 3, 3, 9, 0).timestamp())

    def test_an_old_pause_gets_its_day_with_the_schedule_change(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='23:00'))
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(
            until=dt.datetime(2026, 3, 3, 23, 0).timestamp(), mode='evening', started=dt.datetime(2026, 3, 3, 8).timestamp()))
        now = dt.datetime(2026, 3, 3, 8, 30).timestamp()
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            sunshift.set_config(dict(evening='10:00'), now=now)
        saved = json.loads((sunshift.STATE / 'pause.json').read_text())
        self.assertEqual((saved['day'], saved['until']), ('2026-03-03', dt.datetime(2026, 3, 3, 10, 0).timestamp()))

    def test_a_pause_saved_before_the_day_was_kept_still_follows(self):
        # pause.json from 1.9.0 or older has no day: the evening of the day the saved end falls on.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='19:45'))
        start = dt.datetime(2026, 3, 3, 19, 55).timestamp()
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(
            until=dt.datetime(2026, 3, 3, 20, 0).timestamp(), mode='evening', started=start))
        with mock.patch.object(sunshift.time, 'time', return_value=start):
            self.assertEqual(sunshift.read_pause()['until'], dt.datetime(2026, 3, 3, 19, 45).timestamp())


class Profiles(TempCase):
    """Quick profiles: one click sets colour (and for some, brightness) until the morning, the schedule stays."""

    def setUp(self):
        super().setUp()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00', brightness=90))
        self.addCleanup(time.tzset)  # registered first, so it runs after the zone below is taken back (T-13)
        self.env(TZ='Europe/Zurich')
        time.tzset()

    def test_the_four_profiles(self):
        self.assertEqual({k: (p['temperature'], p['brightness']) for k, p in sunshift.PROFILES.items()},
                         {'reading': (3400, None), 'movie': (4500, None), 'candlelight': (2300, 60), 'late-night': (2700, 45)})

    def test_lasts_until_the_morning(self):
        for clock, morning in (((2026, 11, 26, 15, 0), (2026, 11, 27, 7, 0)), ((2026, 11, 27, 3, 0), (2026, 11, 27, 7, 0)),
                               ((2026, 11, 26, 22, 0), (2026, 11, 27, 7, 0))):
            with self.subTest(clock=clock):
                now = at('Europe/Zurich', *clock)
                state = sunshift.profile_action('reading', now)
                self.assertEqual(state['until'], at('Europe/Zurich', *morning))
                self.assertEqual(sunshift.active_profile(now)['key'], 'reading')
                self.assertIsNone(sunshift.active_profile(state['until']))

    def test_off_ends_it_and_the_schedule_is_unchanged(self):
        before = (sunshift.CONFIG / 'config.json').read_bytes()
        now = time.time()
        sunshift.profile_action('candlelight', now)
        sunshift.profile_action('off', now)
        self.assertIsNone(sunshift.active_profile(now))
        self.assertEqual((sunshift.CONFIG / 'config.json').read_bytes(), before)

    def test_unknown_profile(self):
        with self.assertRaises(ValueError):
            sunshift.profile_action('disco', time.time())

    def test_targets(self):
        c, now = sunshift.load_config(), at('Europe/Zurich', 2026, 11, 26, 15, 0)
        for key, temperature, gamma in (('reading', 3400, 90), ('movie', 4500, 90), ('candlelight', 2300, 60),
                                        ('late-night', 2700, 45)):
            with self.subTest(key=key):
                profile = sunshift.PROFILES[key] | dict(key=key)
                self.assertEqual(sunshift.target_temperature(c, False, now, profile), temperature)
                self.assertEqual(sunshift.target_gamma(c, False, now, profile), gamma)
                # A pause still wins: neutral and full brightness.
                self.assertEqual((sunshift.target_temperature(c, True, now, profile), sunshift.target_gamma(c, True, now, profile)), (6500, 100))
        self.assertEqual(sunshift.target_temperature(c, False, now), 6500)  # without a profile: the schedule

    def test_turning_up_ends_only_the_profiles_own_brightness(self):
        # Wanting it brighter during Candlelight or Late night: the colour stays, the slider rules again (P8).
        c, now = sunshift.load_config(), time.time()
        for key in ('candlelight', 'late-night'):
            with self.subTest(key=key):
                sunshift.profile_action(key, now)
                self.assertEqual(sunshift.end_profile_brightness(now), sunshift.PROFILES[key]['brightness'])
                profile = sunshift.active_profile(now)
                self.assertEqual(profile['key'], key)
                self.assertEqual(sunshift.target_temperature(c, False, now, profile), sunshift.PROFILES[key]['temperature'])
                self.assertEqual(sunshift.target_gamma(c, False, now, profile), 90)  # the slider's
                self.assertIsNone(sunshift.end_profile_brightness(now))  # already ended
        for key in ('reading', 'movie'):
            with self.subTest(key=key):
                sunshift.profile_action(key, now)
                self.assertIsNone(sunshift.end_profile_brightness(now))  # no own brightness to end
        sunshift.profile_action('off', now)
        self.assertIsNone(sunshift.end_profile_brightness(now))
        self.assertEqual(json.loads((sunshift.STATE / 'profile.json').read_text()), {})

    def test_super_brighter_ends_the_profiles_own_brightness(self):
        sunshift.profile_action('candlelight', time.time())
        sunshift.step_brightness('up')
        self.assertIsNone(sunshift.active_profile(time.time())['brightness'])
        self.assertEqual(sunshift.active_profile(time.time())['key'], 'candlelight')
        self.assertEqual(sunshift.load_config()['brightness'], 95)  # the slider's 90 % + 5

    def test_super_darker_dims_from_the_profiles_brightness(self):
        # Darker means darker than what the screen shows now, the profile's 60 %, not the slider's 90 % (F-001).
        sunshift.profile_action('candlelight', time.time())
        self.assertEqual(sunshift.step_brightness('down')['brightness'], 55)
        self.assertIsNone(sunshift.active_profile(time.time())['brightness'])
        self.assertEqual(sunshift.active_profile(time.time())['temperature'], 2300)

    def test_the_panels_slider_rules_during_a_profile(self):
        # Moving the Brightness slider during Candlelight changes the screen (F-001); other changes leave it.
        sunshift.profile_action('candlelight', time.time())
        sunshift.set_config(dict(transition=90))
        self.assertEqual(sunshift.active_profile(time.time())['brightness'], 60)
        sunshift.set_config(dict(brightness=90))  # the same value as saved: not a move
        self.assertEqual(sunshift.active_profile(time.time())['brightness'], 60)
        sunshift.set_config(dict(brightness=50))
        profile = sunshift.active_profile(time.time())
        self.assertEqual((profile['key'], profile['brightness']), ('candlelight', None))
        self.assertEqual(sunshift.target_gamma(sunshift.load_config(), False, time.time(), profile), 50)

    def test_a_moved_morning_moves_the_profiles_end(self):
        # FEAT-002 (G1): chosen at 22:00, the morning moved from 07:00 to 08:00 at 06:00: it lasts until 08:00.
        sunshift.profile_action('candlelight', at('Europe/Zurich', 2026, 11, 26, 22, 0))
        sunshift.set_config(dict(morning='08:00'), now=at('Europe/Zurich', 2026, 11, 27, 6, 0))
        self.assertEqual(sunshift.active_profile(at('Europe/Zurich', 2026, 11, 27, 7, 30))['key'], 'candlelight')
        self.assertEqual(sunshift.active_profile(at('Europe/Zurich', 2026, 11, 27, 7, 30))['until'],
                         at('Europe/Zurich', 2026, 11, 27, 8, 0))
        self.assertIsNone(sunshift.active_profile(at('Europe/Zurich', 2026, 11, 27, 8, 0)))

    def test_a_morning_moved_behind_us_ends_the_profile(self):
        sunshift.profile_action('late-night', at('Europe/Zurich', 2026, 11, 26, 22, 0))
        sunshift.set_config(dict(morning='05:30'), now=at('Europe/Zurich', 2026, 11, 27, 6, 0))
        self.assertIsNone(sunshift.active_profile(at('Europe/Zurich', 2026, 11, 27, 6, 0)))

    def test_a_morning_moved_before_the_profiles_start_ends_it(self):
        # Antigravity F-001 (27.11.): chosen at 06:00 for the 07:00 morning, moved to 05:45 or 06:00 at 06:15: over,
        # not until tomorrow's morning.
        for morning in ('05:45', '06:00'):
            with self.subTest(morning=morning):
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00'))
                sunshift.profile_action('reading', at('Europe/Zurich', 2026, 11, 27, 6, 0))
                sunshift.set_config(dict(morning=morning), now=at('Europe/Zurich', 2026, 11, 27, 6, 15))
                self.assertIsNone(sunshift.active_profile(at('Europe/Zurich', 2026, 11, 27, 6, 15)))
                self.assertEqual(json.loads((sunshift.STATE / 'profile.json').read_text()), {})

    def test_an_earlier_sunrise_just_before_it_ends_the_profile(self):
        # Sun times: chosen 17 minutes before sunrise, the morning moved 30 minutes earlier: over at once (F-001).
        sunshift.set_config(dict(location=ZURICH, mode='solar'), now=at('Europe/Zurich', 2026, 11, 26, 12, 0))
        sunrise = sunshift.next_morning(at('Europe/Zurich', 2026, 11, 27, 3, 0))
        sunshift.profile_action('reading', sunrise - 17 * 60)
        sunshift.set_config(dict(sunrise_offset=-30), now=sunrise - 12 * 60)
        self.assertIsNone(sunshift.active_profile(sunrise - 12 * 60))
        # Later instead: it follows to the new sunrise of the same morning, not a day on.
        sunshift.profile_action('reading', sunrise - 50 * 60 - 17 * 60)
        sunshift.set_config(dict(sunrise_offset=0), now=sunrise - 60 * 60)
        self.assertAlmostEqual(sunshift.active_profile(sunrise - 60 * 60)['until'], sunrise, delta=120)

    def test_a_morning_moved_across_midnight_keeps_its_day(self):
        # Carbon on 1.9.2 (F-003): with sun times an offset of -360 puts a June morning before midnight, on the date
        # before its day. The same morning is the one of the schedule's day, not the first on the old end's date.
        sunshift.set_config(dict(location=ZURICH, mode='solar'), now=at('Europe/Zurich', 2026, 6, 19, 12, 0))
        sunrise = sunshift.next_morning(at('Europe/Zurich', 2026, 6, 20, 1, 0))
        # Moved behind us: over at once, not until the next day's morning.
        start = at('Europe/Zurich', 2026, 6, 19, 23, 40)
        self.assertEqual(sunshift.profile_action('reading', start)['until'], sunrise)
        sunshift.set_config(dict(sunrise_offset=-360), now=start + 300)
        self.assertIsNone(sunshift.active_profile(start + 300))
        # Moved from before midnight to after it: it lasts until that morning, and does not end at once.
        start = at('Europe/Zurich', 2026, 6, 19, 22, 0)
        self.assertEqual(sunshift.profile_action('reading', start)['until'], sunrise - 360 * 60)
        sunshift.set_config(dict(sunrise_offset=0), now=start + 300)
        self.assertEqual(sunshift.active_profile(start + 300)['until'], sunrise)

    def test_a_far_moved_morning_keeps_the_same_day(self):
        # CodeRabbit (27.11.): morning 20:00, chosen at 06:00 for that evening's 20:00; moved to 07:00 at 06:15, it
        # ends at 07:00 the same day, not tomorrow. The same morning is the one on the old end's day.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='20:00', evening='22:00'))
        state = sunshift.profile_action('movie', at('Europe/Zurich', 2026, 11, 27, 6, 0))
        self.assertEqual(state['until'], at('Europe/Zurich', 2026, 11, 27, 20, 0))
        sunshift.set_config(dict(morning='07:00'), now=at('Europe/Zurich', 2026, 11, 27, 6, 15))
        self.assertEqual(sunshift.active_profile(at('Europe/Zurich', 2026, 11, 27, 6, 15))['until'],
                         at('Europe/Zurich', 2026, 11, 27, 7, 0))

    def test_the_same_day_is_the_places_day(self):
        # CodeRabbit (27.11.): computer in Los Angeles, sun times for Zurich. A sunrise moved two hours later still
        # ends the profile on that Zurich morning, not on the day before it.
        self.env(TZ='America/Los_Angeles')
        time.tzset()
        sunshift.set_config(dict(location=ZURICH, mode='solar'), now=at('Europe/Zurich', 2026, 11, 26, 12, 0))
        sunrise = sunshift.next_morning(at('Europe/Zurich', 2026, 11, 27, 3, 0))
        sunshift.profile_action('reading', at('Europe/Zurich', 2026, 11, 27, 1, 0))
        sunshift.set_config(dict(sunrise_offset=120), now=at('Europe/Zurich', 2026, 11, 27, 6, 0))
        self.assertAlmostEqual(sunshift.active_profile(at('Europe/Zurich', 2026, 11, 27, 6, 0))['until'],
                               sunrise + 120 * 60, delta=120)

    def test_a_new_place_far_west_keeps_the_same_morning(self):
        # Review of 1.9.2 (F-010): the old end's day was read in the new place's zone. In Honolulu the Zurich sunrise
        # falls on the evening before, whose morning had passed, and the profile ended at once.
        honolulu = dict(name='Honolulu', latitude=21.31, longitude=-157.86, timezone='Pacific/Honolulu')
        sunshift.set_config(dict(location=ZURICH, mode='solar'), now=at('Europe/Zurich', 2026, 11, 26, 12, 0))
        sunshift.profile_action('reading', at('Europe/Zurich', 2026, 11, 26, 22, 0))
        moved = at('Europe/Zurich', 2026, 11, 26, 22, 30)
        sunshift.set_config(dict(location=honolulu), now=moved)
        profile = sunshift.active_profile(moved)
        self.assertIsNotNone(profile)
        self.assertEqual(dt.datetime.fromtimestamp(profile['until'], ZoneInfo('Pacific/Honolulu')).date(), dt.date(2026, 11, 27))

    def test_an_ended_profile_does_not_come_back(self):
        # Over at 07:00; moving the morning to 08:00 at 07:30 must not bring it back.
        sunshift.profile_action('reading', at('Europe/Zurich', 2026, 11, 26, 22, 0))
        sunshift.set_config(dict(morning='08:00'), now=at('Europe/Zurich', 2026, 11, 27, 7, 30))
        self.assertIsNone(sunshift.active_profile(at('Europe/Zurich', 2026, 11, 27, 7, 30)))

    def test_choosing_a_profile_reads_the_morning_under_the_lock(self):
        # Else a morning saved meanwhile could leave the profile with the old end (CodeRabbit, 27.11.).
        order, lock, morning = [], sunshift.config_lock, sunshift.next_morning

        @contextlib.contextmanager
        def noted():
            with lock():
                order.append('lock')
                yield
        with mock.patch.object(sunshift, 'config_lock', noted), \
             mock.patch.object(sunshift, 'next_morning', lambda *a: order.append('morning') or morning(*a)):
            sunshift.profile_action('reading', time.time())
        self.assertEqual(order, ['lock', 'morning'])

    def test_other_settings_leave_the_profiles_end(self):
        state = sunshift.profile_action('candlelight', at('Europe/Zurich', 2026, 11, 26, 22, 0))
        sunshift.set_config(dict(night=3000), now=at('Europe/Zurich', 2026, 11, 26, 23, 0))
        profile = sunshift.active_profile(at('Europe/Zurich', 2026, 11, 26, 23, 0))
        self.assertEqual((profile['until'], profile['brightness']), (state['until'], 60))

    def test_a_moved_morning_keeps_the_released_brightness(self):
        sunshift.profile_action('candlelight', at('Europe/Zurich', 2026, 11, 26, 22, 0))
        sunshift.end_profile_brightness(at('Europe/Zurich', 2026, 11, 26, 22, 0))
        sunshift.set_config(dict(morning='08:00'), now=at('Europe/Zurich', 2026, 11, 27, 6, 0))
        profile = sunshift.active_profile(at('Europe/Zurich', 2026, 11, 27, 7, 30))
        self.assertEqual((profile['key'], profile['brightness']), ('candlelight', None))

    def test_keys_save_the_slider_before_the_profile_lets_go(self):
        # Else the daemon could show the slider's old 90 % for a moment between 60 % and 55 % (CodeRabbit, 27.11.).
        sunshift.profile_action('candlelight', time.time())
        written, real = [], sunshift.atomic_json
        with mock.patch.object(sunshift, 'atomic_json', lambda path, data, *read: (written.append(path.name), real(path, data, *read))):
            sunshift.step_brightness('down')
        self.assertEqual(written, ['config.json', 'profile.json'])
        self.assertEqual(sunshift.load_config()['brightness'], 55)

    def test_keys_let_go_only_of_the_profile_they_saw(self):
        # Late night chosen while the key was at work keeps its own 45 % (CodeRabbit, 27.11.).
        sunshift.profile_action('candlelight', time.time())
        real = sunshift.atomic_json

        def meanwhile(path, data, *read):
            real(path, data, *read)
            if path.name == 'config.json':  # chosen meanwhile (written directly: the key holds the lock here)
                real(sunshift.STATE / 'profile.json', dict(key='late-night', until=sunshift.next_morning(time.time())))
        with mock.patch.object(sunshift, 'atomic_json', meanwhile):
            sunshift.step_brightness('down')
        profile = sunshift.active_profile(time.time())
        self.assertEqual((profile['key'], profile['brightness']), ('late-night', 45))

    def test_the_slider_lets_go_only_of_the_profile_it_saw(self):
        # Late night chosen while the slider was saved keeps its own 45 % (Antigravity F-002, 27.11.).
        sunshift.profile_action('candlelight', time.time())
        real = sunshift.atomic_json

        def meanwhile(path, data, *read):
            real(path, data, *read)
            if path.name == 'config.json':
                real(sunshift.STATE / 'profile.json', dict(key='late-night', until=sunshift.next_morning(time.time()),
                                                           started=time.time() + 1))
        with mock.patch.object(sunshift, 'atomic_json', meanwhile):
            sunshift.set_config(dict(brightness=70))
        profile = sunshift.active_profile(time.time())
        self.assertEqual((profile['key'], profile['brightness']), ('late-night', 45))

    def test_the_slider_lets_go_also_when_the_morning_moves_with_it(self):
        # The end moved, the choice is the same: the slider still rules the brightness again.
        sunshift.profile_action('candlelight', time.time())
        sunshift.set_config(dict(morning='08:00', brightness=70))
        profile = sunshift.active_profile(time.time())
        self.assertEqual((profile['key'], profile['brightness']), ('candlelight', None))

    def test_the_same_profile_chosen_again_meanwhile_keeps_its_brightness(self):
        # Each choice is one of its own, even with the same name and the same morning (CodeRabbit, 27.11.).
        sunshift.profile_action('candlelight', time.time())
        seen = sunshift.active_profile(time.time())
        real = sunshift.atomic_json
        real(sunshift.STATE / 'profile.json', dict(key='candlelight', until=seen['until'], started=seen['started'] + 1))
        self.assertIsNone(sunshift.end_profile_brightness(time.time(), seen=seen))
        self.assertEqual(sunshift.active_profile(time.time())['brightness'], 60)
        self.assertEqual(sunshift.end_profile_brightness(time.time(), seen=sunshift.active_profile(time.time())), 60)

    def test_the_daemon_reads_the_profile_before_the_settings(self):
        # The keys and the slider save the settings first and then let go of the profile's brightness; reading in
        # the other order, the daemon always sees a pair that belongs together (CodeRabbit, 27.11.).
        order = []
        with mock.patch.object(sunshift, 'watched_files', lambda: order.append('stamp')), \
             mock.patch.object(sunshift, 'active_profile', lambda now: order.append('profile')), \
             mock.patch.object(sunshift, 'load_config', lambda: order.append('settings') or {}):
            sunshift.read_round(time.time())
        self.assertEqual(order, ['stamp', 'profile', 'settings'])

    def test_ending_the_profiles_brightness_is_a_quick_change(self):
        # With the slider at 100 % nothing else changes, so the fade must know (F-003).
        sunshift.profile_action('late-night', time.time())
        before = sunshift.transition_state(False, sunshift.active_profile(time.time()))
        sunshift.end_profile_brightness(time.time())
        after = sunshift.transition_state(False, sunshift.active_profile(time.time()))
        self.assertEqual(before, (False, 'late-night', 45, 2700))
        self.assertEqual(after, (False, 'late-night', None, 2700))  # the colour stays, only the brightness lets go

    def test_super_brighter_never_gets_darker(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=40))
        sunshift.profile_action('candlelight', time.time())
        self.assertEqual(sunshift.step_brightness('up')['brightness'], 65)  # above the profile's 60 %, not 45 %
        sunshift.profile_action('late-night', time.time())
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=80))
        self.assertEqual(sunshift.step_brightness('up')['brightness'], 85)  # the slider was above the profile anyway

    def test_broken_file_means_no_profile(self):
        for text in ('{', '[]', '{"key": "disco", "until": 9999999999}', '{"key": "reading", "until": "x"}'):
            with self.subTest(text=text):
                sunshift.STATE.mkdir(parents=True, exist_ok=True)
                (sunshift.STATE / 'profile.json').write_text(text)
                self.assertIsNone(sunshift.active_profile(time.time()))

    def test_panel_and_status_name_it(self):
        sunshift.profile_action('movie', time.time())
        data = sunshift.panel_data()
        self.assertEqual(data['profile']['key'], 'movie')
        self.assertEqual([p['key'] for p in data['profiles']], ['reading', 'movie', 'candlelight', 'late-night'])
        self.assertIn('Movie', sunshift.status_text(dict(profile='Movie')))

    def test_command(self):
        done = subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'profile', 'late-night'],
                              env=os.environ | dict(XDG_STATE_HOME=str(self.tmp / 'xs'), XDG_CONFIG_HOME=str(self.tmp / 'xc')),
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads((self.tmp / 'xs/sunshift/profile.json').read_text())['key'], 'late-night')



class Hold(TempCase):
    """A colour held as long as a pause can last, or until the user lets go (the user's choice, 04.12.)."""
    def setUp(self):
        super().setUp()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00', brightness=90))
        self.addCleanup(time.tzset)
        self.env(TZ='Europe/Zurich')
        time.tzset()

    def test_the_same_lengths_as_a_pause(self):
        now = at('Europe/Zurich', 2026, 12, 4, 15, 0)
        for minutes, until, ends in ((15, None, now + 900), (60, None, now + 3600), (180, None, now + 10800),
                                     (60, 'evening', at('Europe/Zurich', 2026, 12, 4, 20, 0)),
                                     (60, 'tomorrow', at('Europe/Zurich', 2026, 12, 5, 20, 0))):
            with self.subTest(minutes=minutes, until=until):
                sunshift.hold_action(4000, minutes, until, now)
                profile = sunshift.active_profile(now + 60)
                self.assertEqual((profile['key'], profile['temperature'], profile['brightness'], profile['until']),
                                 ('hold', 4000, None, ends))
                self.assertIsNone(sunshift.active_profile(ends))

    def test_zero_minutes_holds_until_you_let_go(self):
        now = time.time()
        sunshift.hold_action(4000, 0, None, now)
        self.assertEqual(sunshift.active_profile(now + 400 * 86400)['until'], -1)

    def test_an_evening_moved_before_the_holds_start_ends_it(self):
        # Reaudit 05.12. (F-014): begun at 19:55 until the 20:00 evening, the evening moved to 19:45 at 19:57 meant
        # 19:45 the next day; like a profile's morning, it is the evening of the day the hold was to end: over now.
        start = at('Europe/Zurich', 2026, 12, 4, 19, 55)
        sunshift.hold_action(3500, 60, 'evening', start)
        sunshift.set_config(dict(evening='19:45'), now=start + 120)
        self.assertIsNone(sunshift.active_profile(start + 180))
        self.assertEqual(json.loads((sunshift.STATE / 'profile.json').read_text()), {})
        # Moved later on that day instead, it lasts until then.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00'))
        sunshift.hold_action(3500, 60, 'tomorrow', start)
        sunshift.set_config(dict(evening='20:30'), now=start + 120)
        self.assertEqual(sunshift.active_profile(start + 180)['until'], at('Europe/Zurich', 2026, 12, 5, 20, 30))

    def test_a_sunset_after_midnight_stays_the_same_evening(self):
        # CodeRabbit 05.12.: in Reykjavik the evening of 21 June starts after midnight; moved an hour earlier, before
        # midnight, the hold searched from 22 June and lasted a day longer.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode='solar', location=REYKJAVIK))
        raw = solar.day(sunshift.STATE, REYKJAVIK, dt.date(2026, 6, 21))
        self.assertEqual(dt.datetime.fromtimestamp(raw['sunset'], ZoneInfo('Atlantic/Reykjavik')).date(), dt.date(2026, 6, 22))
        start = at('Atlantic/Reykjavik', 2026, 6, 21, 20, 0)
        self.assertEqual(sunshift.hold_action(3500, 60, 'evening', start)['until'], raw['sunset'])
        sunshift.set_config(dict(sunset_offset=-60), now=start + 60)
        self.assertEqual(sunshift.active_profile(start + 120)['until'], raw['sunset'] - 3600)

    def test_a_hand_edited_schedule_does_not_bring_an_ended_hold_back(self):
        # Reaudit 05.12. (F-006 rest): the daemon read the end again from a config.json changed by hand.
        start = at('Europe/Zurich', 2026, 12, 4, 15, 0)
        sunshift.hold_action(3500, 60, 'evening', start)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='19:00'))
        self.assertEqual(sunshift.active_profile(at('Europe/Zurich', 2026, 12, 4, 19, 30))['until'],
                         at('Europe/Zurich', 2026, 12, 4, 20, 0))  # the end saved, until the settings are saved
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='21:00'))
        self.assertIsNone(sunshift.active_profile(at('Europe/Zurich', 2026, 12, 4, 20, 30)))

    def test_until_the_evening_follows_the_schedule(self):
        now = at('Europe/Zurich', 2026, 12, 4, 15, 0)
        sunshift.hold_action(3600, 60, 'evening', now)
        sunshift.set_config(dict(evening='21:00'), now=now + 60)
        self.assertEqual(sunshift.active_profile(now + 120)['until'], at('Europe/Zurich', 2026, 12, 4, 21, 0))

    def test_a_hold_until_the_evening_that_ended_stays_over(self):
        # Review 04.12. (F-006), both ways: ended by an earlier evening, or by reaching it; a later evening saved
        # afterwards must not bring the old colour back.
        start = at('Europe/Zurich', 2026, 12, 4, 15, 0)
        for moves in (((at('Europe/Zurich', 2026, 12, 4, 19, 30), '19:00'), (at('Europe/Zurich', 2026, 12, 4, 19, 35), '21:00')),
                      ((at('Europe/Zurich', 2026, 12, 4, 20, 15), '21:00'),)):
            with self.subTest(moves=moves):
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00'))
                sunshift.hold_action(3500, 60, 'evening', start)
                for when, evening in moves:
                    sunshift.set_config(dict(evening=evening), now=when)
                    self.assertIsNone(sunshift.active_profile(when + 1))
                self.assertEqual(json.loads((sunshift.STATE / 'profile.json').read_text()), {})

    def test_let_go_ends_only_a_hold(self):
        # Review 04.12. (F-012): a "Let go" waiting in the panel's queue wiped a profile chosen meanwhile.
        now = time.time()
        sunshift.profile_action('movie', now)
        sunshift.hold_action(None, now=now)
        self.assertEqual(sunshift.active_profile(now)['key'], 'movie')

    def test_extend_like_a_pause(self):
        now = time.time()
        sunshift.hold_action(4000, 15, None, now)
        sunshift.hold_extend(5, now)
        self.assertAlmostEqual(sunshift.active_profile(now)['until'], now + 1200, delta=1)
        sunshift.hold_action(4000, 0, None, now)
        with self.assertRaises(ValueError):
            sunshift.hold_extend(5, now)  # until you let go: nothing to extend
        sunshift.hold_action(None, now=now)
        with self.assertRaises(ValueError):
            sunshift.hold_extend(5, now)

    def test_a_new_colour_keeps_the_end(self):
        now = time.time()
        sunshift.hold_action(4000, 60, None, now)
        sunshift.hold_colour(3000, now + 10)
        profile = sunshift.active_profile(now + 20)
        self.assertEqual((profile['temperature'], round(profile['until'])), (3000, round(now + 3600)))
        sunshift.hold_action(None, now=now)
        with self.assertRaises(ValueError):
            sunshift.hold_colour(3000, now)  # no hold to change

    def test_it_rules_day_and_night_but_a_pause_wins(self):
        c, noon = sunshift.load_config(), at('Europe/Zurich', 2026, 12, 4, 12, 0)
        sunshift.hold_action(3000, 0, None, noon)
        profile = sunshift.active_profile(noon)
        self.assertEqual(sunshift.target_temperature(c, False, noon, profile), 3000)
        self.assertEqual(sunshift.target_gamma(c, False, noon, profile), 90)  # the slider's brightness
        self.assertEqual(sunshift.target_temperature(c, True, noon, profile), 6500)

    def test_a_pause_and_a_hold_take_each_others_place(self):
        # The user's choice, 24.12.: only one of the two runs at a time, so nothing comes back after the other.
        for action, minutes in (('pause', 15), ('pause', 0), ('evening', 60), ('tomorrow', 60), ('toggle', 60)):
            with self.subTest(action=action, minutes=minutes):
                sunshift.hold_action(3000, 0)
                sunshift.pause_action(action, minutes)
                self.assertTrue(sunshift.paused(sunshift.read_pause(), time.time()))
                self.assertIsNone(sunshift.active_profile(time.time()))
                sunshift.hold_action(3000, 60)
                self.assertFalse(sunshift.paused(sunshift.read_pause(), time.time()))
                self.assertEqual(sunshift.active_profile(time.time())['temperature'], 3000)
        # Resume with nothing paused leaves a hold alone, and a pause leaves a profile as it was.
        sunshift.pause_action('resume')
        self.assertEqual(sunshift.active_profile(time.time())['key'], 'hold')
        sunshift.profile_action('reading')
        sunshift.pause_action('pause', 15)
        self.assertEqual(sunshift.active_profile(time.time())['key'], 'reading')

    def during(self, first, name, second):
        """first() runs, and as it writes the file name, second() starts beside it. Both take the locks through files of
        their own, as two processes do. The wait gives second() the time to come in between, were it let."""
        write, beside, failed = sunshift.atomic_json, [], []

        def run():
            try:
                second()
            except BaseException as error:  # a thread keeps its own: raised below
                failed.append(error)

        def writing(path, *rest):
            if path.name == name and not beside:
                beside.append(threading.Thread(target=run, daemon=True))
                beside[0].start()
                beside[0].join(.3)
            write(path, *rest)
        with mock.patch.object(sunshift, 'atomic_json', writing):
            first()
            beside[0].join(20)
        self.assertFalse(beside[0].is_alive())
        if failed:
            raise failed[0]
        now = time.time()
        return sunshift.paused(sunshift.read_pause(), now), sunshift.active_profile(now)

    def test_a_pause_and_a_hold_at_the_same_moment_leave_the_later_one(self):
        # External review of 2.4, F-002: each ended the other, and the schedule ruled.
        paused, held = self.during(lambda: sunshift.hold_action(3000, 60), 'profile.json', lambda: sunshift.pause_action('pause', 180))
        self.assertEqual((paused, held), (True, None))
        paused, held = self.during(lambda: sunshift.pause_action('pause', 180), 'pause.json', lambda: sunshift.hold_action(3000, 60))
        self.assertEqual((paused, held['temperature']), (False, 3000))

    def test_a_pause_that_becomes_a_colour_loses_no_change_made_meanwhile(self):
        # External review of 2.4, F-001 and F-006: a pause ended at that moment lived on as a hold, and one extended
        # lost its new end. Now the later command finds what the first one left.
        def late(action):
            with contextlib.suppress(ValueError):  # no pause to extend any more, and it says so
                sunshift.pause_action(action, 60)
        sunshift.pause_action('pause', 15)
        until = sunshift.read_pause()['until']
        paused, held = self.during(lambda: sunshift.hold_colour(3000), 'profile.json', lambda: late('extend'))
        self.assertEqual((paused, held['until']), (False, until))
        sunshift.pause_action('pause', 15)
        until = sunshift.read_pause()['until']
        paused, held = self.during(lambda: late('extend'), 'pause.json', lambda: sunshift.hold_colour(3000))
        self.assertEqual((paused, held['until']), (False, until + 3600))
        sunshift.pause_action('pause', 15)

        def refused():
            with self.assertRaisesRegex(ValueError, 'Hold a colour first'):
                sunshift.hold_colour(3000)
        self.assertEqual(self.during(lambda: sunshift.pause_action('resume'), 'pause.json', refused), (False, None))

    def test_a_pause_that_overtakes_the_wheel_stays(self):
        c, now = sunshift.load_config(), time.time()
        for held in (False, True):
            with self.subTest(held=held):
                sunshift.pause_action('resume')
                if held:
                    sunshift.hold_action(3000, 60)
                seen = sunshift.active_profile(now)
                sunshift.pause_action('pause', 15)
                with mock.patch.object(sunshift, 'active_profile', return_value=seen):
                    answer = holds.wheel_hold(1, c, now)
                self.assertEqual((answer['step'], answer['kelvin'], answer['note']), ('day', c['day'], 'Paused'))
                self.assertTrue(sunshift.paused(sunshift.read_pause(), time.time()))
                self.assertIsNone(sunshift.active_profile(time.time()))

    def test_a_hold_begun_while_the_round_waited_stays(self):
        # CodeRabbit on 2.4: the round looked at the pause with the time from before its wait for the locks.
        now = time.time()
        sunshift.hold_action(3000, 0)
        sunshift.atomic_json(sunshift.STATE / 'pause.json', {'until': now + 1})
        lock = sunshift.config_lock

        @contextlib.contextmanager
        def waited():
            with lock():
                sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='hold', temperature=4000, until=-1, started=now + 2))
                with mock.patch.object(sunshift.time, 'time', return_value=now + 2):
                    yield
        with mock.patch.object(sunshift, 'config_lock', waited):
            sunshift.end_expired(now)
        self.assertEqual(sunshift.active_profile(now + 2)['temperature'], 4000)

    def test_a_pause_leaves_a_damaged_hold_for_the_copy_beside_it(self):
        # CodeRabbit on 2.4: the file was emptied without the copy save_profile keeps.
        broken = dict(key='hold', temperature=3500, until='invalid')
        sunshift.atomic_json(sunshift.STATE / 'profile.json', broken)
        sunshift.pause_action('pause', 15)
        sunshift.end_expired(time.time())
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'profile.json', {}), broken)

    def test_a_colour_left_beside_a_pause_does_not_come_back_after_it(self):
        # External review of 2.4, F-001 and F-007: 2.3 kept both, and a write that failed can leave both.
        def both():
            sunshift.pause_action('resume')
            sunshift.hold_action(3000, 0)
            sunshift.atomic_json(sunshift.STATE / 'pause.json', {'until': -1})
        for ends in (lambda: sunshift.end_expired(time.time()), lambda: sunshift.pause_action('resume')):
            both()
            ends()
            self.assertIsNone(sunshift.active_profile(time.time()))
        both()
        write = sunshift.atomic_json

        def full(path, *rest):
            if path.name == 'profile.json':
                raise OSError('No space left on device')
            write(path, *rest)
        with mock.patch.object(sunshift, 'atomic_json', full):
            sunshift.pause_action('pause', 15)  # saved all the same
        self.assertTrue(sunshift.paused(sunshift.read_pause(), time.time()))
        sunshift.end_expired(time.time())
        self.assertIsNone(sunshift.active_profile(time.time()))

    def test_moved_between_pause_and_colour_the_end_stays(self):
        # The one slider of 2.4: its right end is the pause, the rest a colour, and what runs keeps its end.
        for begin in (lambda: sunshift.pause_action('pause', 15), lambda: sunshift.pause_action('pause', 0),
                      lambda: sunshift.pause_action('evening'), lambda: sunshift.pause_action('tomorrow')):
            begin()
            pause = sunshift.read_pause()
            sunshift.hold_colour(3800)
            hold = sunshift.active_profile(time.time())
            self.assertFalse(sunshift.paused(sunshift.read_pause(), time.time()))
            self.assertEqual([hold['temperature'], hold['until'], hold['mode'], hold['day']],
                             [3800, pause['until'], pause.get('mode'), pause.get('day')])
            sunshift.hold_pause()
            self.assertIsNone(sunshift.active_profile(time.time()))
            back = sunshift.read_pause()
            self.assertTrue(sunshift.paused(back, time.time()))
            self.assertEqual([back.get(k) for k in ('until', 'mode', 'day')], [pause.get(k) for k in ('until', 'mode', 'day')])
        sunshift.pause_action('resume')
        for call in (sunshift.hold_pause, lambda: sunshift.hold_colour(3800)):
            with self.assertRaisesRegex(ValueError, 'Hold a colour first'):
                call()
        sunshift.profile_action('reading')  # a profile is no hold
        with self.assertRaisesRegex(ValueError, 'Hold a colour first'):
            sunshift.hold_pause()

    def test_off_and_profiles_replace_it(self):
        now = time.time()
        sunshift.hold_action(3000, 0, None, now)
        sunshift.profile_action('reading', now)
        self.assertEqual(sunshift.active_profile(now)['key'], 'reading')
        sunshift.hold_action(5000, 60, None, now)
        self.assertEqual(sunshift.active_profile(now)['key'], 'hold')
        sunshift.profile_action('off', now)
        self.assertIsNone(sunshift.active_profile(now))
        sunshift.hold_action(5000, 60, None, now)
        sunshift.hold_action(None, now=now)
        self.assertIsNone(sunshift.active_profile(now))

    def test_values_outside_the_slider_are_refused(self):
        for kelvin, minutes, until in ((900, 60, None), (6600, 60, None), (4050, 60, None), ('4000', 60, None),
                                       (True, 60, None), (4000, -1, None), (4000, 7 * 1440 + 1, None),
                                       (4000, 60, 'week')):
            with self.subTest(kelvin=kelvin, minutes=minutes, until=until), self.assertRaises(ValueError):
                sunshift.hold_action(kelvin, minutes, until, time.time())

    def test_a_broken_file_means_no_hold(self):
        for state in (dict(key='hold', temperature=900, until=-1), dict(key='hold', temperature='4000', until=-1),
                      dict(key='hold', temperature=4000, until='x'), dict(key='hold', until=-1),
                      dict(key='hold', temperature=4000, until=-1, mode='evening')):
            with self.subTest(state=state):
                sunshift.atomic_json(sunshift.STATE / 'profile.json', state)
                self.assertIsNone(sunshift.active_profile(time.time()))

    def test_a_moved_morning_leaves_it(self):
        night = at('Europe/Zurich', 2026, 12, 4, 22, 0)
        sunshift.hold_action(4000, 180, None, night)
        sunshift.set_config(dict(morning='08:00'), now=night + 60)
        self.assertEqual(sunshift.active_profile(night + 120)['until'], night + 10800)

    def test_panel_and_status_name_it(self):
        self.enterContext(mock.patch.object(sunshift, 'snapshot', lambda: {}))  # the daemon runs
        now = time.time()
        sunshift.hold_action(3700, 0, None, now)
        data = sunshift.panel_data()
        self.assertEqual((data['profile']['key'], data['profile']['temperature'], data['profile']['until']),
                         ('hold', 3700, -1))
        self.assertEqual(data['profile']['until_text'], 'until you let go')
        self.assertEqual(data['status'], 'Hold 3700 K · until you let go')
        self.assertEqual(data['hold'], dict(minimum=1000, maximum=6500, step=100))  # hyprsunset's lowest
        sunshift.hold_action(3700, 60, None, now)
        self.assertRegex(sunshift.panel_data()['status'], r'^Hold 3700 K · until (tomorrow )?\d\d:\d\d$')
        self.assertGreater(sunshift.panel_data()['profile']['remaining'], 3500)
        sunshift.profile_action('reading', now)
        self.assertRegex(sunshift.panel_data()['status'], '^Reading · until the morning$')

    def test_a_new_held_colour_fades_quickly(self):
        # Review 04.12. (F-004): changing the held colour kept the key "hold", so the daemon faded slowly in steps.
        hold = lambda k: sunshift.PROFILES['reading'] | dict(key='hold', temperature=k, brightness=None)
        self.assertNotEqual(sunshift.transition_state(False, hold(3000)), sunshift.transition_state(False, hold(4000)))
        self.assertEqual(sunshift.transition_state(False, hold(3000)), sunshift.transition_state(False, hold(3000)))

    def test_brightness_keys_leave_it(self):
        sunshift.hold_action(3500, 0, None, time.time())
        sunshift.step_brightness('down')
        self.assertEqual((sunshift.active_profile(time.time())['temperature'], sunshift.load_config()['brightness']),
                         (3500, 85))

    def test_command(self):
        env = os.environ | dict(XDG_STATE_HOME=str(self.tmp / 'xs'), XDG_CONFIG_HOME=str(self.tmp / 'xc'))
        command = [sys.executable, str(ROOT / 'share/sunshift.py'), 'hold']
        state = lambda: json.loads((self.tmp / 'xs/sunshift/profile.json').read_text())

        def run(*words, ok=True):
            done = subprocess.run([*command, *words], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode == 0, ok, done.stderr)
            return done
        run('4200', '--minutes', '15')
        self.assertEqual((state()['key'], state()['temperature']), ('hold', 4200))
        run('4200', '--minutes', '0')
        self.assertEqual(state()['until'], -1)
        run('4200', '--until', 'evening')
        self.assertEqual(state()['mode'], 'evening')
        run('4200')
        self.assertGreater(state()['until'], time.time() + 3500)  # 60 minutes, as with a pause
        run('extend', '--minutes', '5')
        run('colour', '3300')
        self.assertEqual(state()['temperature'], 3300)
        run('off')
        self.assertEqual(state(), {})
        self.assertIn('1000', run('9000', ok=False).stderr)
        run('4200', '--until', 'week', ok=False)
        # Review 04.12. (F-007): options that do not fit are refused, as with a pause, not passed over.
        for words in (('4200', '--minutes', '15', '--until', 'evening'), ('extend', '--until', 'evening'),
                      ('colour', '3000', '--minutes', '15'), ('off', '--minutes', '15'), ('off', '--until', 'evening')):
            with self.subTest(words=words):
                run(*words, ok=False)

class Events(unittest.TestCase):
    def test_screens_and_windows(self):
        watch = sunshift.Watch()
        self.assertEqual(watch.feed(b'monitoraddedv2>>1,HDMI-A-1,TV\nactivewindow>>mpv,A, film\n'), (True, True))
        self.assertEqual(watch.window, 'mpv')
        self.assertEqual(watch.feed(b'activewindow>>mpv,another title\n'), (False, False))
        self.assertEqual(watch.feed(b'activewindow>>,\n'), (False, True))
        self.assertEqual(watch.window, '')

    def test_events_cut_anywhere(self):
        data = 'activewindow>>gimp,Bild – ä\nmonitoradded>>DP-1\nactivewindow>>foot,x\n'.encode()
        for cut in range(len(data)):
            watch = sunshift.Watch()
            first, second = watch.feed(data[:cut]), watch.feed(data[cut:])
            self.assertTrue(first[0] or second[0])
            self.assertEqual(watch.window, 'foot')

    def test_titles_cannot_fake_events(self):
        added, _ = sunshift.Watch().feed(b'activewindow>>foot,monitoradded>>DP-1\nwindowtitle>>monitoradded\n')
        self.assertFalse(added)

    def test_unending_line_is_dropped(self):
        watch = sunshift.Watch()
        for _ in range(40):
            watch.feed(b'x' * 65536)
        self.assertLess(len(watch.rest), 2 ** 20)

    def test_app_match_ignores_case(self):
        c = dict(pause_apps=['Gimp', 'org.kde.Krita'])
        self.assertEqual(sunshift.pausing_app(c, 'gimp'), 'gimp')
        self.assertEqual(sunshift.pausing_app(c, 'org.kde.krita'), 'org.kde.krita')
        for other in ('gimp2', '', None):
            self.assertIsNone(sunshift.pausing_app(c, other))


class Fullscreen(unittest.TestCase):
    """FEAT-002 (H1): true colours while the window in front fills the screen (Super + F)."""

    def test_only_true_full_screen_counts(self):
        on, off = dict(pause_fullscreen=True), dict(pause_fullscreen=False)
        self.assertEqual(sunshift.fullscreen_app(on, 'mpv', 2), 'mpv')
        self.assertIsNone(sunshift.fullscreen_app(on, 'mpv', 1))  # full width (Super + Alt + F)
        self.assertIsNone(sunshift.fullscreen_app(on, 'mpv', 0))
        self.assertIsNone(sunshift.fullscreen_app(off, 'mpv', 2))
        self.assertIsNone(sunshift.fullscreen_app(on, 'org.omarchy.screensaver', 2))  # it would light up the night
        self.assertIsNone(sunshift.fullscreen_app(on, 'Org.Omarchy.Screensaver', 2))
        self.assertEqual(sunshift.fullscreen_app(on, 'mpv', 3), 'mpv')  # maximized and full screen (Antigravity F-003)
        for window in ('', None):
            self.assertIsNone(sunshift.fullscreen_app(on, window, 2))

    def test_a_full_screen_change_asks_again(self):
        # Hyprland's events do not say which window went full screen: the daemon asks, once per change.
        watch = sunshift.Watch()
        watch.window, watch.ask = 'mpv', True
        self.assertEqual(watch.feed(b'fullscreen>>1\n'), (False, True))
        self.assertIsNone(watch.window)
        watch.window = 'mpv'
        self.assertEqual(watch.feed(b'activewindow>>foot,shell\n'), (False, True))
        self.assertIsNone(watch.window)
        # Without the setting, as before: the class from the event, no question.
        watch = sunshift.Watch()
        self.assertEqual(watch.feed(b'fullscreen>>1\nactivewindow>>foot,x\n'), (False, True))
        self.assertEqual(watch.window, 'foot')


class Brightness(TempCase):
    def setUp(self):
        super().setUp()
        self.patch(sunshift, 'focused_monitor', lambda: 'eDP-1')  # the laptop's own screen has the focus
        self.patch(sunshift, 'panel_device', lambda: None)  # Omarchy did not say: every laptop backlight counts

    def saved(self):
        return sunshift.load_config()['brightness']

    def test_keys_step_by_five_within_the_range(self):
        for start, direction, result in ((100, 'down', 95), (95, 'up', 100), (100, 'up', 100), (40, 'down', 40),
                                         (45, 'down', 40), (42, 'down', 40), (42, 'up', 45), (98, 'down', 95)):
            with self.subTest(start=start, direction=direction):
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=start))
                self.assertEqual(sunshift.step_brightness(direction)['brightness'], result)
                self.assertEqual(self.saved(), result)

    def test_keys_keep_the_other_settings(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(night=3000, pause_apps=['mpv']))
        sunshift.step_brightness('down')
        self.assertEqual((sunshift.load_config()['night'], sunshift.load_config()['pause_apps']), (3000, ['mpv']))

    def test_unknown_direction(self):
        with self.assertRaises(ValueError):
            sunshift.step_brightness('sideways')

    def test_keys_work_with_a_broken_value_elsewhere(self):
        # The keys only move the brightness; another broken value stays for the panel to report (F-001).
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(night=7000, brightness=80))
        self.assertEqual(sunshift.step_brightness('down')['brightness'], 75)
        self.assertEqual(sunshift.read_json(sunshift.CONFIG / 'config.json', {}), dict(night=7000, brightness=75))

    def test_keys_repair_a_broken_brightness(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(brightness=120))
        self.assertEqual(sunshift.step_brightness('down')['brightness'], 95)
        self.assertEqual(self.saved(), 95)

    def test_darker_ends_a_timed_pause(self):
        # The user wants it darker now: a pause that keeps the screen bright would hide that (F-004).
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=80))
        for pause in (-1, time.time() + 600):
            with self.subTest(pause=pause):
                sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=pause))
                sunshift.step_brightness('down')
                self.assertFalse(sunshift.paused(sunshift.read_pause(), time.time()))

    def test_brighter_keeps_the_pause(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=80))
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1))
        self.assertEqual(sunshift.step_brightness('up')['brightness'], 85)
        self.assertTrue(sunshift.paused(sunshift.read_pause(), time.time()))

    def test_keys_do_nothing_while_sunshift_is_quit(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=80))
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1))
        sunshift.atomic_json(sunshift.STATE / 'status.json', dict(updated=time.time(), stopped=True, error=None))
        for direction in ('down', 'up'):
            with self.subTest(direction=direction):
                sunshift.step_brightness(direction)
                self.assertEqual(self.saved(), 80)
                self.assertTrue(sunshift.paused(sunshift.read_pause(), time.time()))
        self.assertEqual(self.desktop_calls(), [])  # no display either

    def test_tests_never_reach_the_desktop(self):
        # A test that found Omarchy's real display showed it on the user's screen, ten times a run.
        self.assertTrue(Path(shutil.which('omarchy-osd')).is_relative_to(self.tmp))
        sunshift.step_brightness('down')
        self.assertEqual(self.desktop_calls(), [f'omarchy-osd -i {sunshift.MOON} -p 95'])

    def screen(self, name, level, maximum=120000):
        device = self.tmp / 'backlight' / name
        device.mkdir(parents=True, exist_ok=True)
        (device / 'max_brightness').write_text(f'{maximum}\n')
        (device / 'brightness').write_text(f'{level}\n')

    def test_backlight_in_percent(self):
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.assertEqual(sunshift.backlight(), {})
        self.screen('intel_backlight', 60000)
        self.screen('broken', 5, maximum=0)
        self.screen('appletb_backlight', 90, maximum=100)  # a Mac's Touch Bar, not a screen
        self.screen('ddcci7', 80, maximum=100)  # an external monitor through the ddcci driver
        self.assertEqual(sunshift.backlight(), {'intel_backlight': 50.0})

    def test_turned_up_above_half(self):
        for before, after, expected in ((30, 80, True), (60, 65, True), (50, 50.1, True), (30, 50, False),
                                        (80, 60, False), (80, 80, False), (100, 100, False)):
            with self.subTest(before=before, after=after):
                self.assertIs(sunshift.turned_up({'x': before}, {'x': after}), expected)
        self.assertFalse(sunshift.turned_up({}, {'x': 90}))  # a screen that just appeared
        self.assertFalse(sunshift.turned_up({'x': 90}, {}))

    def walk(self, *levels, every=60, dips=None):
        """The screen at each of levels in turn, `every` seconds apart: what turned_up said at each change."""
        dips, said = {} if dips is None else dips, []
        for step, (before, after) in enumerate(itertools.pairwise(levels)):
            said.append(sunshift.turned_up({'x': before}, {'x': after}, dips, 1000. + step * every))
        return said

    def test_coming_back_from_a_dip_is_no_turning_up(self):
        # bildschirme-2: an idle dimmer (hypridle with `brightnessctl -s set 10` and `-r`) or a light sensor darkens
        # the screen and brings it back. That looked like the user turning it up and set the slider to 100 % for good.
        self.assertEqual(self.walk(80, 10, 80), [False, False])
        self.assertEqual(self.walk(80, 55, 60), [False, False])  # a sensor that comes back part of the way
        self.assertEqual(self.walk(80, 50, 10, 40, 80), [False] * 4)  # in steps, down and up
        self.assertEqual(self.walk(80, 10, 80, 10, 80), [False] * 4)  # every time the computer was left alone
        self.assertEqual(self.walk(100, 10, 100), [False, False])
        # Past where it stood before, the user did it: as ever.
        self.assertEqual(self.walk(80, 10, 90), [False, True])
        self.assertEqual(self.walk(80, 10, 80, 85), [False, False, True])
        self.assertEqual(self.walk(30, 45, 80), [False, True])  # no dip before
        self.assertEqual(self.walk(80, 70, 90), [False, True])
        # Above the old level and still under half: nothing, and the dip is forgotten.
        self.assertEqual(self.walk(30, 10, 40, 30, 35, 60), [False, False, False, False, True])

    def test_a_dip_counts_for_half_an_hour(self):
        # Turned down in the evening and up again an hour later is the user's wish, not a dimmer's way back.
        late = sunshift.RESTORE_WITHIN + 1
        self.assertEqual(self.walk(80, 10, 80, every=sunshift.RESTORE_WITHIN), [False, False])
        self.assertEqual(self.walk(80, 10, 70, every=late), [False, True])
        self.assertEqual(self.walk(80, 10, 40, 80, every=late), [False, False, True])  # in steps, as the keys do it
        # Review of bildschirme-2: a laptop on mains, dimmed while idle and left alone for an hour. The dimmer puts
        # back exactly what it saved, in one go, however long that takes; this set the slider to 100 % all the same.
        self.assertEqual(self.walk(80, 10, 80, every=late), [False, False])
        self.assertEqual(self.walk(80, 10, 80, 10, 80, every=late), [False] * 4)
        self.assertEqual(self.walk(80, 10, 80, 85, every=late), [False, False, True])  # further up: the user
        self.assertEqual(self.walk(80, 10, 81, every=late), [False, True])
        self.assertEqual(self.walk(80, 40, 10, 80, every=sunshift.RESTORE_WITHIN - 1), [False, False, False])  # from the last fall
        dips = {}
        self.walk(80, 10, dips=dips)
        sunshift.turned_up({'x': 10}, {}, dips, 2000.)  # the screen went (a lid, a dock): its dip goes with it
        self.assertEqual(dips, {})

    def test_a_dip_is_kept_across_a_restart(self):
        # dienst-2: Sunshift started while an idle dimmer held the screen down did not know the level from before, and
        # the way back counted as turning up. The dips are saved and read again at the start.
        self.patch(sunshift, 'STATE', self.tmp / 'st')
        path = self.tmp / 'st' / sunshift.DIMMER
        dips = {}
        sunshift.turned_up({'x': 80}, {'x': 10}, dips, 500.)
        sunshift.save_dips(dips, 500., 1_000_000.)
        self.assertEqual(sunshift.read_json(path, {}), {'x': [80, 1_000_000]})
        found = sunshift.load_dips({'x': 10.}, 40., 1_000_030.)  # a start 30 seconds later, still dimmed
        self.assertEqual(found, {'x': (80, 10.)})
        self.assertEqual(sunshift.turned_up({'x': 10}, {'x': 80}, found, 60.), False)  # the dimmer's way back
        self.assertEqual(sunshift.dimmer_problem(), None)
        # Later than half an hour only the exact return counts, as in a run that never stopped.
        late = sunshift.load_dips({'x': 10.}, 5000., 1_000_000. + 4000)
        self.assertEqual(sunshift.turned_up({'x': 10}, {'x': 70}, dict(late), 5001.), True)
        self.assertEqual(sunshift.turned_up({'x': 10}, {'x': 80}, dict(late), 5001.), False)

    def test_a_dip_that_is_over_is_not_kept(self):
        self.patch(sunshift, 'STATE', self.tmp / 'st')
        sunshift.atomic_json(self.tmp / 'st' / sunshift.DIMMER, {'x': [80, 1_000_000], 'gone': [60, 1_000_000]})
        self.assertEqual(sunshift.load_dips({'x': 80.}, 0., 1_000_010.), {})  # the screen is back where it stood
        self.assertEqual(sunshift.load_dips({'x': 90.}, 0., 1_000_010.), {})  # even brighter
        self.assertEqual(sunshift.load_dips({}, 0., 1_000_010.), {})  # the screen is not there
        self.assertEqual(sunshift.load_dips({'x': 30.}, 0., 1_000_010.), {'x': (80, 0. - 10)})  # the age is kept

    def test_a_damaged_dimmer_file_is_ignored_and_named(self):
        self.patch(sunshift, 'STATE', self.tmp / 'st')
        path = self.tmp / 'st' / sunshift.DIMMER
        path.parent.mkdir(parents=True)
        self.assertEqual(sunshift.dimmer_problem(), None)  # no file: nothing to name
        for text in ('{', '[]', '{"x": 80}', '{"x": [80]}', '{"x": ["a", 1]}', '{"x": [150, 1]}', '{"x": [-1, 1]}',
                     '{"x": [NaN, 1]}', '{"x": [80, Infinity]}', '{"x": [true, 1]}', '{"x": [80, 1e999]}'):
            with self.subTest(text=text):
                path.write_text(text)
                self.assertEqual(sunshift.load_dips({'x': 10.}, 0., 100.), {})
                self.assertEqual(sunshift.dimmer_problem(), sunshift.DIMMER_DAMAGED)
        path.write_text('{}')
        self.assertEqual(sunshift.dimmer_problem(), None)
        self.assertEqual(sunshift.localize(sunshift.DIMMER_DAMAGED, lang='de')[:12], 'dimmer.json ')

    def test_each_screen_has_its_own_dip(self):
        dips = {}
        self.assertFalse(sunshift.turned_up({'a': 80, 'b': 30}, {'a': 10, 'b': 30}, dips, 0.))
        self.assertTrue(sunshift.turned_up({'a': 10, 'b': 30}, {'a': 80, 'b': 60}, dips, 60.))  # b was turned up
        self.assertFalse(sunshift.turned_up({'a': 10, 'b': 30}, {'a': 80, 'b': 30}, {'a': (80, 0.)}, 60.))

    def test_brightness_key_at_full_asks_the_daemon(self):
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        request = sunshift.STATE / 'undim'
        for level, asks in ((120000, True), (114000, False)):  # 100 %: the key cannot turn it up any more
            with self.subTest(level=level):
                request.unlink(missing_ok=True)
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=60))
                self.screen('intel_backlight', level)
                sunshift.brightness_key()
                # Only the daemon resets the slider, in the same round as the jump to full brightness.
                self.assertEqual(self.saved(), 60)
                self.assertIs(request.exists(), asks)
                self.assertIs(sunshift.undim_on_request(), asks)
                self.assertEqual(self.saved(), 100 if asks else 60)
                self.assertFalse(request.exists())  # used up

    def test_brightness_key_on_an_external_monitor_leaves_the_dimming(self):
        """Omarchy's key turns up the focused monitor; on an external one the laptop's 100 % says nothing."""
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.screen('intel_backlight', 120000)
        for monitor, asks in (('DP-1', False), ('HDMI-A-1', False), ('eDP-1', True), ('LVDS-1', True),
                              ('DSI-1', True), (None, True)):  # None: Hyprland did not say, Omarchy uses the laptop
            with self.subTest(monitor=monitor):
                (sunshift.STATE / 'undim').unlink(missing_ok=True)
                self.patch(sunshift, 'focused_monitor', lambda: monitor)
                sunshift.brightness_key()
                self.assertIs((sunshift.STATE / 'undim').exists(), asks)

    def test_brightness_key_looks_at_the_backlight_omarchy_turns_up(self):
        """Dual-GPU Macs: the backlight of the GPU that no longer drives the screen may stay at 100 %."""
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.screen('gmux_backlight', 30, maximum=100)
        self.screen('intel_backlight', 120000)
        for device, asks in (('gmux_backlight', False), ('intel_backlight', True), ('gone', True), (None, True)):
            with self.subTest(device=device):
                (sunshift.STATE / 'undim').unlink(missing_ok=True)
                self.patch(sunshift, 'panel_device', lambda: device)
                sunshift.brightness_key()
                self.assertIs((sunshift.STATE / 'undim').exists(), asks)

    def test_a_slider_move_while_the_key_looks_at_the_focus_wins(self):
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.screen('intel_backlight', 120000)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=60))

        def moved_meanwhile():
            sunshift.set_config(dict(brightness=50))
            return 'eDP-1'
        self.patch(sunshift, 'focused_monitor', moved_meanwhile)
        sunshift.brightness_key()
        self.assertFalse((sunshift.STATE / 'undim').exists())
        self.assertEqual(self.saved(), 50)

    def test_settings_stamp_tells_two_saves_apart_with_the_same_time(self):
        path = sunshift.CONFIG / 'config.json'
        sunshift.atomic_json(path, config(brightness=60))
        first = sunshift.config_stamp()
        sunshift.atomic_json(path, config(brightness=50))
        os.utime(path, ns=(first[0], first[0]))  # a coarse clock, or one set back
        self.assertNotEqual(sunshift.config_stamp(), first)
        self.assertEqual(json.loads(json.dumps(first)), first)  # the request file keeps it as it is

    def test_request_without_settings_file_or_broken(self):
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.screen('intel_backlight', 120000)
        sunshift.brightness_key()  # no settings saved yet: the defaults count
        self.assertTrue(sunshift.undim_on_request())
        self.assertEqual(self.saved(), 100)
        for broken in ('{', '[]', '{"other": 1}', '{"config": "x"}'):
            with self.subTest(broken=broken):
                (sunshift.STATE / 'undim').write_text(broken)
                self.assertFalse(sunshift.undim_on_request())
                self.assertFalse((sunshift.STATE / 'undim').exists())

    def test_a_later_slider_move_wins_over_the_key(self):
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.screen('intel_backlight', 120000)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=60))
        sunshift.brightness_key()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=50))
        self.assertFalse(sunshift.undim_on_request())
        self.assertEqual(self.saved(), 50)
        self.assertFalse((sunshift.STATE / 'undim').exists())
        self.assertFalse(sunshift.undim_on_request())  # nothing asked

    def test_the_key_waits_for_the_daemon_and_the_daemon_for_the_key(self):
        """Request and slider share the settings lock: while one holds it, the other waits."""
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.screen('intel_backlight', 120000)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=60))
        done = threading.Event()
        with sunshift.config_lock():
            key = threading.Thread(target=lambda: (sunshift.brightness_key(), done.set()))
            key.start()
            self.assertFalse(done.wait(.3))
            self.assertFalse((sunshift.STATE / 'undim').exists())
        key.join(5)
        self.assertTrue(sunshift.undim_on_request())

    def test_brightness_key_without_a_laptop_screen(self):
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=60))
        sunshift.brightness_key()
        self.assertEqual(self.saved(), 60)
        self.assertFalse((sunshift.STATE / 'undim').exists())

    def test_keys_show_the_level(self):
        fake = self.tmp / 'bin'
        fake.mkdir()
        (fake / 'omarchy-osd').write_text(f'#!/bin/bash\necho "$*" > {self.tmp}/osd\n')
        (fake / 'omarchy-osd').chmod(0o755)
        env = dict(PATH=self.path(fake), HOME=str(self.tmp), XDG_CONFIG_HOME=str(self.tmp / 'cfg'),
                   XDG_STATE_HOME=str(self.tmp / 'st'), **PYTHON_ENV)
        for args, level in ((['down'], 95), (['down'], 90), (['up'], 95)):
            done = subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'brightness', *args], env=env,
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual((self.tmp / 'osd').read_text().split()[-2:], ['-p', str(level)])
        self.assertEqual(json.loads((self.tmp / 'cfg/sunshift/config.json').read_text())['brightness'], 95)
        (fake / 'omarchy-osd').unlink()  # without Omarchy's display the keys still work
        alone = env | dict(PATH=str(fake))  # not even the system's: that one is Omarchy's real display
        done = subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'brightness', 'down'], env=alone,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.desktop_calls(), [])
        wrong = subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'brightness', 'sideways'], env=env,
                               capture_output=True, text=True)
        self.assertNotEqual(wrong.returncode, 0)


class FocusedMonitor(TempCase):
    def test_focused_monitor(self):
        fake = self.tmp / 'bin'
        fake.mkdir()
        (fake / 'hyprctl').write_text('#!/bin/bash\n[[ $* == "monitors -j" ]] && cat "$(dirname "$0")/answer"\n'
                                      'exit "$(cat "$(dirname "$0")/code" 2>/dev/null || echo 0)"\n')
        (fake / 'hyprctl').chmod(0o755)
        self.env(PATH=self.path(fake))
        for answer, name in (('[{"name": "eDP-1", "focused": false}, {"name": "DP-1", "focused": true}]', 'DP-1'),
                             ('[{"name": "eDP-1", "focused": true}]', 'eDP-1'), ('[]', None), ('', None),
                             ('{"error": 1}', None), ('[{"name": null, "focused": true}]', None),
                             ('[{"name": "", "focused": true}]', None), ('[{"name": 7, "focused": true}]', None)):
            with self.subTest(answer=answer):
                (fake / 'answer').write_text(answer)
                self.assertEqual(sunshift.focused_monitor(), name)
        (fake / 'answer').write_text('[{"name": "DP-1", "focused": true}]')
        (fake / 'code').write_text('1')
        self.assertIsNone(sunshift.focused_monitor())  # hyprctl failed: its answer does not count


class PanelDevice(TempCase):
    def test_asks_omarchy_with_sunshifts_backlight_folder(self):
        fake = self.tmp / 'bin'
        fake.mkdir()
        (fake / 'omarchy-hw-display').write_text('#!/bin/bash\necho "$OMARCHY_BACKLIGHT_PATH" > "$(dirname "$0")/asked"\n'
                                                 'cat "$(dirname "$0")/answer"\n'
                                                 'exit "$(cat "$(dirname "$0")/code" 2>/dev/null || echo 0)"\n')
        (fake / 'omarchy-hw-display').chmod(0o755)
        self.env(PATH=self.path(fake))
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        for answer, name in (('gmux_backlight\n', 'gmux_backlight'), ('', None), ('../x\n', None)):
            with self.subTest(answer=answer):
                (fake / 'answer').write_text(answer)
                self.assertEqual(sunshift.panel_device(), name)
        self.assertEqual((fake / 'asked').read_text().strip(), str(self.tmp / 'backlight'))
        (fake / 'answer').write_text('intel_backlight\n')
        (fake / 'code').write_text('1')
        self.assertIsNone(sunshift.panel_device())  # failed: its answer does not count
        (fake / 'omarchy-hw-display').unlink()
        self.assertIsNone(sunshift.panel_device())  # not Omarchy, or an older one


class Sleeping(TempCase):
    """Where the daemon sleeps (gate N3): until something is due, or until something happens."""

    def sleeper(self, **changes):
        self.patch(sunshift, 'SHARE', self.tmp / 'share')
        (self.tmp / 'share').mkdir(exist_ok=True)
        (self.tmp / 'share/VERSION').write_text('2.0.0\n')
        sleeper = sunshift.Sleeper(sunshift.watched_names(), **changes)
        self.addCleanup(sleeper.close)
        return sleeper

    def test_without_inotify_the_files_are_compared(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        self.addCleanup(ours.close)
        sleeper = self.sleeper()
        sleeper.fd = None
        self.assertFalse(sleeper.watching)
        for sock in (None, ours):
            with self.subTest(sock=sock):
                calls = []
                started = time.monotonic()
                found = sleeper.wait(sock, 30, sunshift.Watch(), lambda: calls.append(1) or len(calls) > 2)  # noqa: B023
                self.assertLess(time.monotonic() - started, 10)
                self.assertEqual((len(calls), found[2]), (3, 'files'))

    def test_focus_change_ends_the_wait(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        self.addCleanup(ours.close)
        theirs.sendall(b'activewindow>>mpv,film\n')
        started = time.monotonic()
        sock, added, why = self.sleeper().wait(ours, 30, sunshift.Watch())
        self.assertLess(time.monotonic() - started, 10)
        self.assertIs(sock, ours)
        self.assertEqual((added, why), (False, 'window'))

    def test_a_screen_plugged_in_ends_the_wait(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        self.addCleanup(ours.close)
        theirs.sendall(b'monitoraddedv2>>2,HDMI-A-1,TV\n')
        self.assertEqual(self.sleeper().wait(ours, 30, sunshift.Watch())[1:], (True, 'screen'))

    def test_closed_socket(self):
        ours, theirs = socket.socketpair()
        theirs.close()
        self.assertEqual(self.sleeper().wait(ours, 30, sunshift.Watch()), (None, False, 'screen'))

    def test_nothing_happening_is_a_whole_sleep(self):
        started = time.monotonic()
        self.assertEqual(self.sleeper().wait(None, .05, sunshift.Watch()), (None, False, 'time'))
        self.assertGreaterEqual(time.monotonic() - started, .05)

    def test_a_saved_setting_pause_profile_or_request_wakes_it_at_once(self):
        sunshift.STATE.mkdir(parents=True)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config())
        changes = dict(settings=lambda: sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=60)),
                       pause=lambda: sunshift.pause_action('pause'),
                       profile=lambda: sunshift.profile_action('reading'),
                       hold=lambda: sunshift.hold_action(3000),
                       key=lambda: sunshift.atomic_json(sunshift.RUNTIME / sunshift.TOGGLE_REQUEST, {}),
                       brightness_key=lambda: sunshift.atomic_json(sunshift.RUNTIME / sunshift.UNDIM_REQUEST, {}),
                       quit=lambda: sunshift.atomic_json(sunshift.RUNTIME / sunshift.QUIT, {}),
                       late_brightness=lambda: sunshift.atomic_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS,
                                                                    dict(until=time.time() + 3600)),
                       hand_edit=lambda: (sunshift.CONFIG / 'config.json').write_text(json.dumps(config(night=3000))),
                       removed=lambda: (sunshift.STATE / 'pause.json').unlink())
        sleeper = self.sleeper()
        self.assertTrue(sleeper.watching)
        for name, change in changes.items():
            with self.subTest(name):
                change()
                started = time.monotonic()
                self.assertEqual(sleeper.wait(None, 30, sunshift.Watch())[2], 'files')
                self.assertLess(time.monotonic() - started, 10)

    def test_its_own_status_and_the_lock_files_do_not_wake_it(self):
        sunshift.STATE.mkdir(parents=True)
        sleeper = self.sleeper()
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(temperature=4000))
        with sunshift.config_lock():
            pass
        sunshift.atomic_json(sunshift.STATE / 'locate.json', {})
        self.assertEqual(sleeper.wait(None, .05, sunshift.Watch())[2], 'time')

    def test_a_folder_made_later_is_watched_too(self):
        # No settings saved yet: the settings folder does not exist when the daemon starts.
        sunshift.STATE.mkdir(parents=True)
        sleeper = self.sleeper()
        self.assertFalse((sunshift.CONFIG).exists())
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config())
        self.assertEqual(sleeper.wait(None, 30, sunshift.Watch())[2], 'files')
        self.assertTrue(sleeper.watching)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(night=3000))
        self.assertEqual(sleeper.wait(None, 30, sunshift.Watch())[2], 'files')

    def test_a_new_version_on_disk_wakes_it(self):
        sleeper = self.sleeper()
        (self.tmp / 'share/VERSION').unlink()  # as git replaces a file: away, then a new one
        (self.tmp / 'share/VERSION').write_text('2.0.1\n')
        self.assertEqual(sleeper.wait(None, 30, sunshift.Watch())[2], 'version')
        self.assertEqual(sunshift.code_version(self.tmp / 'share'), '2.0.1')

    def test_a_signal_ends_the_wait(self):
        sleeper = self.sleeper()
        old = signal.signal(signal.SIGUSR1, lambda *_: None)
        self.addCleanup(signal.signal, signal.SIGUSR1, old)
        os.kill(os.getpid(), signal.SIGUSR1)
        self.assertEqual(sleeper.wait(None, 30, sunshift.Watch())[2], 'signal')

    @unittest.skipUnless(hasattr(os, 'timerfd_create'), 'no timerfd in this Python')
    def test_the_timer_runs_on_the_wall_clock_through_a_suspend(self):
        # The monotonic clock stands still while the computer sleeps; the timer is set on the wall clock, absolute,
        # and is cancelled when the clock is set, so a resume or a clock change wakes the daemon at once.
        sleeper = self.sleeper()
        self.assertIsNotNone(sleeper.timer)
        with mock.patch.object(os, 'timerfd_settime', wraps=os.timerfd_settime) as settime:
            sleeper.arm(100)
        self.assertEqual(settime.call_args.kwargs['flags'], os.TFD_TIMER_ABSTIME | os.TFD_TIMER_CANCEL_ON_SET)
        self.assertAlmostEqual(settime.call_args.kwargs['initial'], time.time() + 100, delta=5)
        self.assertAlmostEqual(os.timerfd_gettime(sleeper.timer)[0], 100, delta=5)

    def test_the_end_of_the_bar_or_a_lookup_ends_the_wait(self):
        for role in ('parent', 'child'):
            with self.subTest(role):
                process = subprocess.Popen(['cat'], stdin=subprocess.PIPE)
                self.addCleanup(process.wait)
                fd = sunshift.pidfd(process.pid)
                self.addCleanup(sunshift.close_fd, fd)
                sleeper = self.sleeper(parent=process.pid) if role == 'parent' else self.sleeper()
                process.stdin.close()  # cat ends
                self.assertEqual(sleeper.wait(None, 30, sunshift.Watch(), children=(fd,))[2], role)


def tied(*command):
    """The command, ended by the kernel should the test run be killed (a time limit): seen on 22.12., a daemon of its
    own process group stayed behind, held the checker's pipe open and would have run on for good."""
    setpriv = shutil.which('setpriv')
    return [*([setpriv, '--pdeathsig', 'KILL'] if setpriv else []), *command]


class Tied(unittest.TestCase):
    @unittest.skipUnless(shutil.which('setpriv'), 'setpriv is not installed')
    def test_what_a_test_started_ends_when_the_run_is_killed(self):
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        run = subprocess.Popen([sys.executable, '-P', '-c', f"""import sys, time, subprocess
sys.path.insert(0, {str(ROOT / 'tests')!r})
from test_sunshift import tied
subprocess.Popen(tied('sh', '-c', 'echo up; exec sleep 40'), stdout={write}, pass_fds=({write},), process_group=0)
time.sleep(40)"""], pass_fds=(write,))
        os.close(write)
        try:
            self.assertTrue(select.select([read], [], [], 60)[0])
            self.assertEqual(os.read(read, 9), b'up\n')
        finally:
            run.kill()
            run.wait()
        self.assertTrue(select.select([read], [], [], 15)[0], 'it goes on after the run was killed')
        self.assertEqual(os.read(read, 9), b'')


class Daemon(TempCase):
    """The real daemon process, started as the bar starts it (share/run.py), with stand-ins for hyprctl, nmcli and
    the programs that look for, end and start hyprsunset."""

    def tearDownDaemon(self):
        """Lets one test start the daemon again with fresh stand-ins."""
        for name in ('bin', 'calls', 'st', 'cfg', 'sunset-gone', 'kelvin'):
            shutil.rmtree(self.tmp / name, ignore_errors=True)
            (self.tmp / name).unlink(missing_ok=True)

    def start(self, gamma_reply='100', prepare=None, arguments=(), remembers=False, environment=None, **changes):
        """remembers: hyprsunset answers with the colour it was given last, as the real one does; otherwise it
        always says 6000."""
        fake, self.log = self.tmp / 'bin', self.tmp / 'calls'
        fake.mkdir(exist_ok=True)
        self.log.touch()
        kelvin = self.tmp / 'kelvin'
        answer = f'cat {kelvin} 2>/dev/null || echo 6000' if remembers else 'echo 6000'
        tools = dict(
            # A colour is set before the call is logged: a test that waits for the call then finds it on the screen.
            hyprctl=f'''(( $# == 3 )) && [[ $2 == temperature ]] && echo "$3" > {kelvin}
echo "$*" >> {self.log}
[[ $1 == activewindow ]] && {{ cat {self.tmp}/window 2>/dev/null || echo '{{}}'; exit; }}
[[ $* == "monitors -j" ]] && {{ echo '[{{"name": "eDP-1", "focused": true}}]'; exit; }}
(( $# == 2 )) && [[ $2 == temperature ]] && {{ {answer}; }}
(( $# == 2 )) && [[ $2 == gamma ]] && echo {gamma_reply}
[[ $* == "hyprsunset identity get" ]] && echo true
exit 0''',
            # hyprsunset is there until pkill ended it, and again once uwsm-app started it.
            pgrep=f'[[ ! -e {self.tmp}/sunset-gone ]]',
            pkill=f'echo "pkill $*" >> {self.log}; touch {self.tmp}/sunset-gone',
            **{'uwsm-app': f'echo "uwsm-app $*" >> {self.log}; rm -f {self.tmp}/sunset-gone'},
            systemctl=f'echo "systemctl $*" >> {self.log}',
            **{'omarchy-shell': 'exit 0', 'omarchy-restart-hyprsunset': 'exit 0'},  # never the real ones
            # Its parent is the Wi-Fi lookup process the daemon started.
            nmcli=f'echo $PPID > {self.tmp}/lookup.new; mv {self.tmp}/lookup.new {self.tmp}/lookup; exec sleep 60')
        for name, body in tools.items():
            (fake / name).write_text(f'#!/bin/bash\n{body}\n')
            (fake / name).chmod(0o755)
        sunshift.atomic_json(self.tmp / 'cfg/sunshift/config.json', config(**changes))
        if prepare:
            prepare()
        env = dict(PATH=self.path(fake), HOME=str(self.tmp), XDG_CONFIG_HOME=str(self.tmp / 'cfg'),
                   XDG_STATE_HOME=str(self.tmp / 'st'), XDG_RUNTIME_DIR=str(self.tmp / 'run'), TZ='Europe/Zurich',
                   HYPRLAND_INSTANCE_SIGNATURE='test', **PYTHON_ENV,
                   SUNSHIFT_BACKLIGHT=str(self.tmp / 'backlight'), SUNSHIFT_FADE_SPEED='20') | (environment or {})
        self.daemon_env = env
        # A group of its own: at the end the stand-ins it started go with it, so none of them writes into the test's
        # folder while that is removed (seen under the load of a parallel run).
        process = subprocess.Popen(tied(sys.executable, '-P', str(ROOT / 'share/run.py'), 'daemon', *arguments), env=env,
                                   process_group=0)
        self.addCleanup(process.wait)
        self.addCleanup(self.end_group, process)
        return process

    @staticmethod
    def end_group(process):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)

    def stop(self, process):
        """Ends the daemon as the bar's service does; it must clean up and exit cleanly (T-07)."""
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(15), 0)

    def status(self):
        return sunshift.read_json(self.tmp / 'run/sunshift/status.json', {})

    def calls(self):
        return self.log.read_text().splitlines()

    def until(self, check, seconds=30):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if check():
                return
            threading.Event().wait(.02)
        self.fail(f'timed out; status {self.status()}, calls {self.calls()[-12:]}')

    @staticmethod
    def night():
        """Fixed times that make it night now, whatever the clock says."""
        now = dt.datetime.now(ZoneInfo('Europe/Zurich'))
        return dict(evening=(now - dt.timedelta(hours=4)).strftime('%H:%M'),
                    morning=(now + dt.timedelta(hours=4)).strftime('%H:%M'))

    def test_invalid_settings_do_not_keep_it_busy(self):
        # All four reviews of 28.11.: with a value out of range the stamps never advanced, so the daemon woke up at
        # once, every round, at nearly a full core and thousands of status writes a second.
        # D-3 (29.11.): a settings file that cannot be read is reported the same way, not followed as the defaults.
        path = self.tmp / 'cfg/sunshift/config.json'

        def out_of_range():
            path.write_text(json.dumps(json.loads(path.read_text()) | dict(night=7000)))

        def unreadable():
            path.unlink()
            path.mkdir()  # unreadable as a file, also for root
        for broken, said in ((out_of_range, 'night'), (unreadable, str(path))):
            with self.subTest(said=said):
                self.tearDownDaemon()
                process = self.start(prepare=broken)
                self.until(lambda: said in str(self.status().get('error')))  # noqa: B023
                def cpu():
                    fields = Path(f'/proc/{process.pid}/stat').read_text().rsplit(')', 1)[1].split()  # noqa: B023
                    return (int(fields[11]) + int(fields[12])) / os.sysconf('SC_CLK_TCK')
                before, start = cpu(), time.monotonic()
                threading.Event().wait(1.5)  # a measuring window, not a wait for something to happen
                self.assertLess((cpu() - before) / (time.monotonic() - start), .25)
                self.stop(process)

    def test_warms_dims_and_comes_back(self):
        process = self.start(**self.night(), brightness=70)
        self.until(lambda: self.status().get('target') == 4000 and 'hyprsunset gamma 70' in self.calls())
        self.stop(process)
        self.assertEqual(set(self.calls()[-2:]), {'hyprsunset identity', 'hyprsunset gamma 100'})
        self.assertTrue(self.status()['stopped'])

    def test_handing_over_leaves_the_colours(self):
        # SIGUSR1 from the bar's service as it goes (a reload of its settings): the next process goes on from the
        # colours, so the screen does not go neutral and fade back. The service resets them should none take over.
        process = self.start(**self.night(), brightness=70)
        self.until(lambda: self.status().get('target') == 4000 and 'hyprsunset gamma 70' in self.calls())
        before = len(self.calls())
        process.send_signal(signal.SIGUSR1)
        self.assertEqual(process.wait(15), 0)
        self.assertNotIn('hyprsunset identity', self.calls()[before:])
        self.assertNotIn('hyprsunset gamma 100', self.calls()[before:])
        self.assertFalse(self.status().get('stopped'))
        # The next one takes the lock at once.
        (self.tmp / 'run/sunshift/status.json').unlink()
        second = self.start(**self.night(), brightness=70)
        self.until(lambda: self.status().get('target') == 4000)
        self.stop(second)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_switched_off_during_a_fade_the_screens_go_neutral(self):
        # bildschirme-1 = leiste-1, the whole way: the evening fade runs, the bar's service goes (SIGUSR1) and no next
        # process comes. What the service leaves behind (its command, word for word) finds the colour on the screen
        # in the status and sets the screens neutral. Before, in about every second moment of a fade, it did not.
        import test_service
        # In UTC: no hour comes twice there. In the one of Zurich's autumn the fade stood still for 15 minutes.
        now = dt.datetime.now(dt.UTC)
        process = self.start(remembers=True, transition=60, environment=dict(TZ='UTC'),
                             evening=(now - dt.timedelta(minutes=15)).strftime('%H:%M'),
                             morning=(now + dt.timedelta(hours=8)).strftime('%H:%M'))
        kelvin = self.tmp / 'kelvin'

        def between():
            said = self.status()
            return said.get('sent') and said['sent'] != said.get('temperature') and kelvin.read_text().strip() == str(said['sent'])
        self.until(between)
        process.send_signal(signal.SIGUSR1)
        self.assertEqual(process.wait(15), 0)
        # Whatever the last round did (it may have sent the next colour), the status ends with the one on the screen.
        self.assertEqual(kelvin.read_text().strip(), str(self.status()['sent']))
        (self.tmp / 'bin/sleep').write_text('#!/bin/bash\nexit 0\n')  # the 15 seconds of looks at the lock pass at once
        (self.tmp / 'bin/sleep').chmod(0o755)
        before = len(self.calls())
        subprocess.run(['sh', '-c', test_service.teardown_command(), 'sunshift-teardown', '', str(self.tmp / 'run/sunshift/status.json'),
                        str(self.tmp / 'st/sunshift/daemon.lock'), sunshift.NOT_NEUTRAL], env=dict(os.environ, **self.daemon_env),
                       check=True, timeout=30)
        self.assertEqual(self.calls()[before:], test_service.Teardown.RESET)
        self.assertEqual((self.status()['stopped'], self.status()['error']), (True, None))

    def test_a_stop_that_could_not_reset_the_screens_says_so(self):
        # Review of 1.9.2: stopped by systemd while hyprsunset did not answer, the daemon still said "all screens
        # neutral"; `sunshift quit` already said the truth (F-009).
        process = self.start(**self.night(), brightness=70)
        self.until(lambda: self.status().get('target') == 4000 and 'hyprsunset gamma 70' in self.calls())
        (self.tmp / 'bin/hyprctl').write_text('#!/bin/bash\nexit 1\n')
        self.stop(process)
        self.assertEqual(self.status()['error'], sunshift.NOT_NEUTRAL)
        self.assertTrue(self.status()['stopped'])

    def test_dimming_left_by_a_crash_is_undone(self):
        for reply in ('60', '60.000000', '0', '0.000000'):
            with self.subTest(reply=reply):
                process = self.start(gamma_reply=reply)
                self.until(lambda: 'hyprsunset gamma 100' in self.calls())
                self.stop(process)
                self.tearDownDaemon()

    def run_command(self, *words):
        """A command of the program, as the bar's service and panel run it."""
        return subprocess.run([sys.executable, '-P', str(ROOT / 'share/run.py'), *words], env=self.daemon_env,
                              capture_output=True, text=True, timeout=60)

    def test_a_second_daemon_says_that_one_runs(self):
        # Its own exit code, so the bar's service can tell it from a crash; also beside the service of Sunshift 1.9.
        process = self.start()
        self.until(lambda: self.status().get('updated'))
        second = self.run_command('daemon')
        self.assertEqual(second.returncode, sunshift.LOCKED)
        self.assertIsNone(process.poll())
        self.stop(process)

    def test_quit_ends_the_daemon_until_it_is_started_again(self):
        process = self.start(**self.night(), day=6500, night=4000, brightness=60)
        self.until(lambda: self.status().get('brightness') == 60)
        done = self.run_command('quit')
        self.assertEqual((done.returncode, json.loads(done.stdout)), (0, dict(ok=True)))
        self.assertEqual(process.wait(15), 0)  # asked to end: the service does not start it again
        self.assertEqual(self.status(), dict(self.status(), stopped=True, error=None))
        calls = self.calls()
        # hyprsunset afresh (every screen neutral, also one it no longer reaches), then neutral said once more.
        restart = calls.index(f'pkill -x -u {os.getuid()} hyprsunset')
        self.assertIn('uwsm-app -- hyprsunset', calls[restart:])
        self.assertIn('hyprsunset identity', calls[restart:])
        self.assertIn('hyprsunset gamma 100', calls[restart:])
        # The bar restarts: its service starts the daemon, which ends at once and stays off.
        again = self.run_command('daemon', '--child')
        self.assertEqual(again.returncode, 0)
        self.assertTrue(self.status()['stopped'])
        # Start (the panel, the key, a right-click): the mark no longer counts.
        process = self.start(arguments=('--resume',), **self.night(), day=6500, night=4000)
        self.until(lambda: not self.status().get('stopped') and self.status().get('temperature'))
        self.assertFalse((self.tmp / 'run/sunshift/quit').exists())
        self.stop(process)

    def test_the_night_light_key_pauses_and_resumes(self):
        process = self.start(remembers=True, **self.night(), day=6500, night=4000)
        self.until(lambda: self.status().get('temperature') == 4000)
        # Someone asks (the bar after a restart): the screen shows Sunshift's own colour, and nothing changes.
        sends = self.calls().count('hyprsunset temperature 4000')
        self.assertEqual(json.loads(self.run_command('nightlight', 'refresh').stdout), dict(ok=True, start=False))
        # The refresh has Sunshift set its colour again in the round that takes the request: the key below comes only
        # once that colour is sent, or the daemon would overwrite the key's colour, and a slow machine
        # could take more than KEY_WINDOW until the key's own refresh (CI on 14.12.).
        self.until(lambda: self.calls().count('hyprsunset temperature 4000') > sends)
        self.assertFalse((self.tmp / 'run/sunshift/toggle-request').exists())
        self.assertFalse(self.status().get('paused'))
        # Omarchy's key: its script sets the screen neutral itself, then says refresh.
        (self.tmp / 'kelvin').write_text('6500\n')
        self.run_command('nightlight', 'refresh')
        self.until(lambda: self.status().get('paused') and self.status().get('temperature') == 6500)
        pause = sunshift.read_json(self.tmp / 'st/sunshift/pause.json', {})
        self.assertAlmostEqual(pause['until'] - time.time(), 3600, delta=120)  # the key's hour
        # The key again: its script sets 4000 K over the neutral screen.
        (self.tmp / 'kelvin').write_text('4000\n')
        self.run_command('nightlight', 'refresh')
        self.until(lambda: not self.status().get('paused') and self.status().get('temperature') == 4000)
        self.stop(process)

    def test_the_daemon_ends_with_the_bar_that_started_it(self):
        # --child: the bar crashed without stopping it. It ends and sets the screens neutral, instead of running on
        # beside the daemon of the next bar.
        first = self.start(**self.night(), day=6500, night=4000)  # for the stand-ins and settings
        self.until(lambda: self.status().get('temperature') == 4000)
        self.stop(first)
        self.log.write_text('')
        (self.tmp / 'run/sunshift/status.json').unlink()
        # The daemon as the child of a parent that is then killed.
        script = f'{sys.executable} -P {ROOT}/share/run.py daemon --child & echo $! > {self.tmp}/pid; read -r _; kill -KILL $$'
        parent = subprocess.Popen(['/bin/bash', '-c', script], env=self.daemon_env, stdin=subprocess.PIPE)
        self.addCleanup(parent.wait)
        self.addCleanup(parent.kill)
        self.until(lambda: (self.tmp / 'pid').exists() and self.status().get('temperature') == 4000)
        pid = int((self.tmp / 'pid').read_text())

        def gone():
            try:
                return Path(f'/proc/{pid}/stat').read_text().split()[2] == 'Z'
            except OSError:
                return True

        def end():
            if not gone():
                os.kill(pid, signal.SIGKILL)
        self.addCleanup(end)
        parent.stdin.close()
        parent.wait(15)
        self.until(gone)
        self.assertEqual(self.calls()[-1], 'hyprsunset identity')
        self.assertTrue(sunshift.read_json(self.tmp / 'run/sunshift/status.json', {}).get('updated'))

    def test_pause_after_a_dimmed_night_never_flashes(self):
        for night, restarts in ((5500, 1), (6500, 1)):
            with self.subTest(night=night):
                process = self.start(**self.night(), day=6500, night=night, brightness=40)
                self.until(lambda: self.status().get('brightness') == 40)
                sunshift.atomic_json(self.tmp / 'st/sunshift/pause.json', dict(until=-1))
                self.until(lambda: self.status().get('brightness') == 100 and self.status().get('temperature') == 6500)
                self.until(lambda: len([c for c in self.calls() if c.startswith('uwsm-app')]) >= restarts)
                calls = self.calls()
                restart = next(i for i, c in enumerate(calls) if c.startswith('pkill'))
                # Only once the screen is fully back: no dimming sent after the restart.
                self.assertEqual([c for c in calls[restart:] if c.startswith('hyprsunset gamma ') and c != 'hyprsunset gamma 100'], [])
                self.assertIn('hyprsunset gamma 100', calls[:restart])
                self.stop(process)
                self.tearDownDaemon()

    def screen(self, percent):
        """The laptop's own brightness, as the kernel shows it."""
        device = self.tmp / 'backlight/intel_backlight'
        device.mkdir(parents=True, exist_ok=True)
        (device / 'max_brightness').write_text('1000\n')
        (device / 'brightness.new').write_text(f'{percent * 10}\n')
        (device / 'brightness.new').replace(device / 'brightness')

    def settled(self):
        """Wait until the daemon has started a round after now, so it has seen every change made before. A pause that
        ended long ago wakes it at once and shows in the status ('until') without pausing anything; waiting for the
        status heartbeat took up to 10 seconds a call (T-10). The round that shows the second mark began after the one
        that showed the first had ended, and that one read a mark written after every change before."""
        for _ in range(2):
            self.marks = getattr(self, 'marks', 0) + 1
            sunshift.atomic_json(self.tmp / 'st/sunshift/pause.json', dict(until=self.marks))
            self.until(lambda: self.status().get('until') == self.marks)

    def gammas(self, since=0):
        return [c for c in self.calls()[since:] if c.startswith('hyprsunset gamma ')]

    def test_dims_by_day_too(self):
        now = dt.datetime.now(ZoneInfo('Europe/Zurich'))
        self.start(morning=(now - dt.timedelta(hours=4)).strftime('%H:%M'),
                   evening=(now + dt.timedelta(hours=4)).strftime('%H:%M'), brightness=70, gamma_reply='70')
        self.until(lambda: self.status().get('phase') == 'day')
        self.until(lambda: self.status().get('brightness') == 70)

    def test_turning_the_screen_up_ends_the_dimming_at_once(self):
        self.screen(30)
        self.start(**self.night(), brightness=60, gamma_reply='60')
        self.until(lambda: self.status().get('brightness') == 60 and 'hyprsunset gamma 60' in self.calls())
        self.screen(45)   # brighter, but not above half: the dimming stays
        self.settled()
        self.assertEqual(sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {})['brightness'], 60)
        mark = len(self.calls())
        self.screen(80)
        self.until(lambda: sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {}).get('brightness') == 100
                   and 'hyprsunset gamma 100' in self.calls()[mark:])
        # At once: no steps in between.
        self.assertEqual(set(self.gammas(mark)), {'hyprsunset gamma 100'})
        # The slider stays at 100 % until the user moves it, and then holds while the screen stays bright.
        sunshift.atomic_json(self.tmp / 'cfg/sunshift/config.json',
                             sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {}) | dict(brightness=50))
        self.until(lambda: self.status().get('brightness') == 50)
        self.screen(70)   # darker: nothing changes
        self.settled()
        self.assertEqual(self.status()['brightness'], 50)
        self.assertEqual(sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {})['brightness'], 50)
        self.screen(90)   # brighter again: back to 100 %
        self.until(lambda: sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {}).get('brightness') == 100
                   and self.status().get('brightness') == 100)

    def test_a_screen_dimmed_while_idle_and_brought_back_keeps_the_slider(self):
        # bildschirme-2, with the real process: the screen at 80 %, an idle dimmer takes it to 10 % and back. The
        # slider stays where the user put it and no full brightness is sent. Brought back further than it stood, it is
        # the user's hand: the dimming ends as ever.
        self.screen(80)
        self.start(**self.night(), brightness=60, gamma_reply='60')
        self.until(lambda: self.status().get('brightness') == 60 and 'hyprsunset gamma 60' in self.calls())
        mark = len(self.calls())
        for level in (10, 80, 55, 60, 10):
            self.screen(level)
            self.settled()
            self.assertEqual(sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {})['brightness'], 60)
        self.assertEqual(self.status()['brightness'], 60)
        self.assertNotIn('hyprsunset gamma 100', self.calls()[mark:])
        self.screen(90)
        self.until(lambda: sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {}).get('brightness') == 100
                   and 'hyprsunset gamma 100' in self.calls()[mark:])

    def test_started_while_the_screen_is_dimmed_the_way_back_keeps_the_slider(self):
        # dienst-2: the idle dimmer held the screen at 10 % when Sunshift started (after a crash, an update or a bar
        # restart). The level from before was saved, so the way back is the dimmer's, not a turning up.
        self.start(**self.night(), brightness=60, gamma_reply='60', prepare=lambda: (
            self.screen(10), sunshift.atomic_json(self.tmp / 'st/sunshift/dimmer.json',
                                                  {'intel_backlight': [80, time.time() - 60]})))
        self.until(lambda: self.status().get('brightness') == 60 and 'hyprsunset gamma 60' in self.calls())
        mark = len(self.calls())
        self.screen(80)
        self.settled()
        self.assertEqual(sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {})['brightness'], 60)
        self.assertNotIn('hyprsunset gamma 100', self.calls()[mark:])
        self.screen(95)  # further than it stood: the user, and the dip is forgotten
        self.until(lambda: sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {}).get('brightness') == 100
                   and sunshift.read_json(self.tmp / 'st/sunshift/dimmer.json', None) == {})

    def test_started_while_dimmed_without_a_saved_level_it_is_as_before(self):
        # Nothing is known about the level from before: the way back past half counts as turning up, as the limit says.
        self.start(**self.night(), brightness=60, gamma_reply='60', prepare=lambda: self.screen(10))
        self.until(lambda: self.status().get('brightness') == 60 and 'hyprsunset gamma 60' in self.calls())
        self.screen(80)
        self.until(lambda: sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {}).get('brightness') == 100)

    def test_a_dip_seen_while_running_is_saved_for_the_next_start(self):
        self.screen(80)
        self.start(**self.night(), brightness=60, gamma_reply='60')
        self.until(lambda: self.status().get('brightness') == 60 and 'hyprsunset gamma 60' in self.calls())
        self.settled()
        self.assertFalse((self.tmp / 'st/sunshift/dimmer.json').exists())  # no dimming, no file
        self.screen(10)
        self.until(lambda: sunshift.read_json(self.tmp / 'st/sunshift/dimmer.json', {}).get('intel_backlight', [0])[0] == 80)
        self.screen(95)  # further than it stood: the user, and the dip is forgotten
        self.until(lambda: sunshift.read_json(self.tmp / 'st/sunshift/dimmer.json', None) == {})

    def test_a_damaged_dimmer_file_is_named_in_the_status(self):
        self.screen(10)
        self.start(**self.night(), brightness=60, gamma_reply='60',
                   prepare=lambda: (self.tmp / 'st/sunshift').mkdir(parents=True) or
                   (self.tmp / 'st/sunshift/dimmer.json').write_text('{"intel_backlight": "much"}'))
        self.until(lambda: self.status().get('error') == sunshift.DIMMER_DAMAGED)
        self.assertEqual((self.tmp / 'st/sunshift/dimmer.json').read_text(), '{"intel_backlight": "much"}')  # kept
        self.screen(80)  # unknown level before: the old behaviour
        self.until(lambda: sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {}).get('brightness') == 100)

    def test_brightness_key_at_full_ends_the_dimming_at_once(self):
        self.screen(100)
        self.start(**self.night(), brightness=60, gamma_reply='60')
        self.until(lambda: self.status().get('brightness') == 60 and 'hyprsunset gamma 60' in self.calls())
        mark = len(self.calls())
        subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'brightness', 'key'], env=self.daemon_env,
                       check=True)
        self.until(lambda: self.status().get('brightness') == 100 and 'hyprsunset gamma 100' in self.calls()[mark:])
        self.assertEqual(set(self.gammas(mark)), {'hyprsunset gamma 100'})  # no fade
        self.assertEqual(sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {})['brightness'], 100)
        self.until(lambda: not (self.tmp / 'st/sunshift/undim').exists())

    def test_a_request_left_while_sunshift_was_off_is_dropped(self):
        def left_over():
            found = (self.tmp / 'cfg/sunshift/config.json').stat()
            sunshift.atomic_json(self.tmp / 'run/sunshift/undim', dict(config=[found.st_mtime_ns, found.st_ino]))
        self.screen(100)
        self.start(**self.night(), brightness=60, gamma_reply='60', prepare=left_over)
        self.until(lambda: self.status().get('brightness') == 60)
        self.settled()
        self.assertFalse((self.tmp / 'run/sunshift/undim').exists())
        self.assertEqual(sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {})['brightness'], 60)

    def test_without_dimming_gamma_is_never_set(self):
        process = self.start(**self.night())
        self.until(lambda: self.status().get('temperature', 6500) < 6000)
        self.stop(process)
        self.assertEqual([c for c in self.calls() if c.startswith('hyprsunset gamma ')], [])

    def test_app_pause(self):
        (self.tmp / 'window').write_text(json.dumps(dict({'class': 'mpv'}, title='private title')))
        (self.tmp / 'run/hypr/test').mkdir(parents=True)
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(self.tmp / 'run/hypr/test/.socket2.sock'))
        server.listen()
        server.settimeout(20)
        self.start(**self.night(), pause_apps=['MPV'])
        connection, _ = server.accept()
        self.addCleanup(connection.close)
        self.until(lambda: self.status().get('app') == 'mpv')
        self.assertTrue(self.status()['paused'])
        self.assertEqual(self.status()['target'], 6500)
        self.assertNotIn('private', (self.tmp / 'run/sunshift/status.json').read_text())
        connection.sendall(b'activewindow>>foot,shell\n')
        self.until(lambda: self.status().get('app') is None and self.status().get('target') == 4000
                   and self.status().get('temperature', 6500) < 6000)
        connection.sendall(b'activewindow>>mpv,film\n')
        self.until(lambda: self.status().get('app') == 'mpv' and self.status().get('temperature') == 6500)
        self.assertEqual([c for c in self.calls() if c.startswith(('pkill', 'uwsm-app', 'systemctl'))], [])  # no hyprsunset restart

    def test_profile_is_followed_and_ends(self):
        def reading():
            sunshift.atomic_json(self.tmp / 'st/sunshift/profile.json', dict(key='candlelight', until=time.time() + 3600))
        now = dt.datetime.now(ZoneInfo('Europe/Zurich'))
        # By day, so the schedule alone would stay at 6500 K.
        process = self.start(morning=(now - dt.timedelta(hours=4)).strftime('%H:%M'),
                             evening=(now + dt.timedelta(hours=4)).strftime('%H:%M'), prepare=reading)
        self.until(lambda: self.status().get('temperature') == 2300 and self.status().get('brightness') == 60)
        self.assertEqual(self.status()['profile'], 'Candlelight')
        sunshift.atomic_json(self.tmp / 'st/sunshift/profile.json', {})
        self.until(lambda: self.status().get('temperature') == 6500 and self.status().get('brightness') == 100)
        self.assertIsNone(self.status()['profile'])
        self.stop(process)

    def test_a_held_colour_is_followed_by_day_and_let_go(self):
        def hold():
            sunshift.atomic_json(self.tmp / 'st/sunshift/profile.json', dict(key='hold', temperature=3300, until=-1))
        now = dt.datetime.now(ZoneInfo('Europe/Zurich'))
        process = self.start(morning=(now - dt.timedelta(hours=4)).strftime('%H:%M'),
                             evening=(now + dt.timedelta(hours=4)).strftime('%H:%M'), prepare=hold)
        self.until(lambda: self.status().get('temperature') == 3300)
        self.assertEqual(self.status()['profile'], 'Hold 3300 K')
        sunshift.atomic_json(self.tmp / 'st/sunshift/profile.json', {})
        self.until(lambda: self.status().get('temperature') == 6500)
        self.stop(process)

    def test_turning_up_during_a_profile_ends_only_its_brightness(self):
        def candlelight():
            sunshift.atomic_json(self.tmp / 'st/sunshift/profile.json', dict(key='candlelight', until=time.time() + 3600))
        now = dt.datetime.now(ZoneInfo('Europe/Zurich'))
        day = dict(morning=(now - dt.timedelta(hours=4)).strftime('%H:%M'),
                   evening=(now + dt.timedelta(hours=4)).strftime('%H:%M'))
        for how in ('screen', 'key'):
            with self.subTest(how=how):
                self.tearDownDaemon()
                self.screen(30 if how == 'screen' else 100)
                process = self.start(**day, brightness=80, prepare=candlelight)
                self.until(lambda: self.status().get('temperature') == 2300 and self.status().get('brightness') == 60)
                mark = len(self.calls())
                if how == 'screen':
                    self.screen(80)
                else:
                    subprocess.run([sys.executable, str(ROOT / 'share/sunshift.py'), 'brightness', 'key'],
                                   env=self.daemon_env, check=True)
                # Turning up resets the slider to 100 %, as always; the profile's colour stays.
                self.until(lambda: self.status().get('brightness') == 100 and 'hyprsunset gamma 100' in self.calls()[mark:])
                self.assertEqual(set(self.gammas(mark)), {'hyprsunset gamma 100'})  # at once
                self.assertEqual((self.status()['temperature'], self.status()['profile']), (2300, 'Candlelight'))
                # From now on the slider rules the brightness.
                sunshift.atomic_json(self.tmp / 'cfg/sunshift/config.json',
                                     sunshift.read_json(self.tmp / 'cfg/sunshift/config.json', {}) | dict(brightness=70))
                self.until(lambda: self.status().get('brightness') == 70)
                self.assertEqual(self.status()['temperature'], 2300)
                self.stop(process)

    def test_full_screen_pause(self):
        (self.tmp / 'window').write_text(json.dumps({'class': 'mpv', 'title': 'private title', 'fullscreen': 2}))
        (self.tmp / 'run/hypr/test').mkdir(parents=True)
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(self.tmp / 'run/hypr/test/.socket2.sock'))
        server.listen()
        server.settimeout(20)
        self.start(**self.night(), pause_fullscreen=True)
        connection, _ = server.accept()
        self.addCleanup(connection.close)
        self.until(lambda: self.status().get('app') == 'mpv' and self.status().get('target') == 6500)
        self.assertNotIn('private', (self.tmp / 'run/sunshift/status.json').read_text())
        for window, mode, paused in (('mpv', 1, False), ('mpv', 2, True), ('org.omarchy.screensaver', 2, False)):
            (self.tmp / 'window').write_text(json.dumps({'class': window, 'fullscreen': mode}))
            connection.sendall(b'fullscreen>>%d\n' % (mode > 0))
            self.until(lambda: (self.status().get('target') == 6500) == paused
                       and (self.status().get('app') is not None) == paused)

    def test_turning_full_screen_on_asks_again(self):
        # Antigravity F-001 (27.11.): with an app list, the full-screen state from before must not count.
        (self.tmp / 'window').write_text(json.dumps({'class': 'mpv', 'fullscreen': 2}))
        (self.tmp / 'run/hypr/test').mkdir(parents=True)
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(self.tmp / 'run/hypr/test/.socket2.sock'))
        server.listen()
        server.settimeout(20)
        self.start(**self.night(), pause_apps=['gimp'], pause_fullscreen=True)
        connection, _ = server.accept()
        self.addCleanup(connection.close)
        self.until(lambda: self.status().get('app') == 'mpv')
        cfg = self.tmp / 'cfg/sunshift/config.json'
        sunshift.atomic_json(cfg, sunshift.read_json(cfg, {}) | dict(pause_fullscreen=False))
        self.until(lambda: self.status().get('app') is None and self.status().get('target') == 4000)
        (self.tmp / 'window').write_text(json.dumps({'class': 'foot', 'fullscreen': 0}))
        connection.sendall(b'fullscreen>>0\nactivewindow>>foot,shell\n')
        self.settled()  # the events above are all Hyprland says; turning the setting on must ask again
        sunshift.atomic_json(cfg, sunshift.read_json(cfg, {}) | dict(pause_fullscreen=True))
        self.settled()
        self.assertEqual((self.status()['app'], self.status()['target']), (None, 4000))
        # and the other way round: on while a window is already in full screen
        sunshift.atomic_json(cfg, sunshift.read_json(cfg, {}) | dict(pause_fullscreen=False))
        (self.tmp / 'window').write_text(json.dumps({'class': 'foot', 'fullscreen': 2}))
        connection.sendall(b'fullscreen>>1\n')
        sunshift.atomic_json(cfg, sunshift.read_json(cfg, {}) | dict(pause_fullscreen=True))
        self.until(lambda: self.status().get('app') == 'foot' and self.status().get('target') == 6500)

    def test_windows_are_not_looked_at_without_a_list(self):
        self.start(**self.night())
        self.until(lambda: self.status().get('temperature', 6500) < 6400)
        self.assertEqual([c for c in self.calls() if 'activewindow' in c], [])

    def test_stopping_ends_a_running_wifi_lookup(self):
        process = self.start(auto_locate=True, mode='solar', location=ZURICH)
        self.until((self.tmp / 'lookup').exists)
        lookup = Path('/proc') / (self.tmp / 'lookup').read_text().strip()
        self.assertTrue(lookup.exists())
        self.stop(process)
        self.assertFalse(lookup.exists())

    def test_switching_wifi_location_off_ends_a_running_lookup(self):
        # F-011: switched off, a lookup that had started still sent the Wi-Fi networks nearby.
        self.start(auto_locate=True, mode='solar', location=ZURICH)
        self.until((self.tmp / 'lookup').exists)
        lookup = Path('/proc') / (self.tmp / 'lookup').read_text().strip()
        self.assertTrue(lookup.exists())
        cfg = self.tmp / 'cfg/sunshift/config.json'
        sunshift.atomic_json(cfg, sunshift.read_json(cfg, {}) | dict(auto_locate=False))
        # Well before nmcli's own 15-second limit would end the lookup anyway.
        self.until(lambda: not lookup.exists(), seconds=8)

    def test_a_lookup_left_by_a_killed_daemon_notes_nothing(self):
        # processes-3, with the real processes: Quickshell kills the daemon as the service goes, so it cannot end its
        # lookup. That one finds itself alone and leaves everything as it is.
        def slow():
            (self.tmp / 'bin/nmcli').write_text(f'''#!/bin/bash
echo $PPID > {self.tmp}/lookup.new; mv {self.tmp}/lookup.new {self.tmp}/lookup
until [[ -e {self.tmp}/go ]]; do sleep .05; done
''')
        process = self.start(prepare=slow, auto_locate=True, mode='solar', location=ZURICH)
        self.until((self.tmp / 'lookup').exists)
        lookup = Path('/proc') / (self.tmp / 'lookup').read_text().strip()
        process.kill()
        process.wait()
        self.assertTrue(lookup.exists())
        (self.tmp / 'go').touch()  # no networks listed: a lookup that failed, noted as one while the daemon runs

        def ended():
            try:
                return lookup.joinpath('stat').read_text().rpartition(')')[2].split()[0] == 'Z'
            except (FileNotFoundError, ProcessLookupError):
                return True
        self.until(ended)
        self.assertFalse((self.tmp / 'st/sunshift/locate.json').exists())

    def test_fixed_times_end_a_running_lookup_and_sun_times_start_one_again(self):
        # Final review of 2.1, datenschutz-1: with fixed times the place plays no part, so nothing is sent; Wi-Fi
        # location stays switched on and looks the place up again once sun times are back.
        self.start(auto_locate=True, mode='solar', location=ZURICH)
        self.until((self.tmp / 'lookup').exists)
        first = (self.tmp / 'lookup').read_text().strip()
        lookup = Path('/proc') / first
        cfg = self.tmp / 'cfg/sunshift/config.json'
        sunshift.atomic_json(cfg, sunshift.read_json(cfg, {}) | dict(mode='manual'))
        self.until(lambda: not lookup.exists(), seconds=8)
        (self.tmp / 'lookup').unlink()
        sunshift.atomic_json(cfg, sunshift.read_json(cfg, {}) | dict(mode='solar'))
        self.until((self.tmp / 'lookup').exists)
        self.assertNotEqual((self.tmp / 'lookup').read_text().strip(), first)
        self.assertIs(sunshift.read_json(cfg, {})['auto_locate'], True)

    def test_slider_and_colour_changes_are_followed_at_once(self):
        before = config()
        for key, value in (('brightness', 70), ('day', 5000), ('night', 3000)):
            with self.subTest(key=key):
                self.assertNotEqual(sunshift.chosen_values(before), sunshift.chosen_values(before | {key: value}))
        # Times and places keep the gentle pace.
        self.assertEqual(sunshift.chosen_values(before), sunshift.chosen_values(before | dict(evening='21:00', transition=90)))

    def test_switching_wifi_location_on_asks_once(self):
        # The switch has just looked the place up: the daemon waits its 12 hours instead of asking again (F-004).
        # A failed lookup is followed by the 15 minutes the panel names, also across a restart: until 2.0.0 it was
        # asked again at once here, which this test had written down (release audit 14.12., A16, P3).
        now, every, retry = 1_800_000_000., sunshift.RELOCATE_EVERY, sunshift.RELOCATE_RETRY
        for located, due in (({}, now), (dict(time=now - 2, error=None), now - 2 + every),
                             (dict(time=now - 5, error='No Wi-Fi'), now - 5 + retry), (dict(time=now - retry - 1, error='No Wi-Fi'), now),
                             (dict(time=now + 60, error='No Wi-Fi'), now), (dict(time=now - every - 1, error=None), now),
                             (dict(time=now + 60, error=None), now), (dict(time='x', error=None), now), ([], now)):
            with self.subTest(located=located):
                self.assertEqual(sunshift.next_wifi_lookup(now, located), due)

    def test_a_retry_after_a_failed_save_keeps_its_time(self):
        # A lookup that found the place but could not save it is tried again in 15 minutes, not 12 hours.
        now, every = 1_800_000_000., sunshift.RELOCATE_EVERY
        found = dict(time=now - 60, error=None)
        self.assertEqual(sunshift.wifi_due(0., now, found), now - 60 + every)  # just switched on: once is enough
        retry = now - 1
        self.assertEqual(sunshift.wifi_due(retry, now, found), retry)

    def test_fade_speed_is_normal_unless_a_test_sets_it(self):
        for value, speed in ((None, 1), ('20', 20), ('0', 1), ('1000', 100), ('x', 1), ('nan', 1), ('inf', 1)):
            with self.subTest(value=value):
                with mock.patch.dict(os.environ, {} if value is None else dict(SUNSHIFT_FADE_SPEED=value)):
                    if value is None:
                        os.environ.pop('SUNSHIFT_FADE_SPEED', None)
                    self.assertEqual(sunshift.fade_speed(), speed)

    def test_app_pause_without_the_event_socket(self):
        # DeepSeek R-002, Neon F-011, Carbon F-016: no Hyprland event socket must not switch the app pause off;
        # the window in front is asked once a round instead.
        (self.tmp / 'window').write_text(json.dumps({'class': 'mpv'}))
        self.start(**self.night(), pause_apps=['mpv'])
        self.until(lambda: self.status().get('app') == 'mpv' and self.status().get('temperature') == 6500)
        (self.tmp / 'window').write_text(json.dumps({'class': 'foot'}))
        self.until(lambda: self.status().get('app') is None and self.status().get('target') == 4000)

    def test_status_is_not_rewritten_while_nothing_changes(self):
        # DeepSeek R-005, Neon F-003, Carbon F-019, Fable R-015: a new status file every second, around the clock.
        self.start(day=6500, night=6500)
        self.until(lambda: self.status().get('updated'))
        path = self.tmp / 'run/sunshift/status.json'
        writes, last = 0, path.stat().st_ino
        deadline = time.monotonic() + 3  # a measuring window
        while time.monotonic() < deadline:
            threading.Event().wait(.05)
            if path.stat().st_ino != last:
                writes, last = writes + 1, path.stat().st_ino
        self.assertLessEqual(writes, 1)


    def each_screen(self, fail_first=0):
        """A stand-in pywayland, so screens of their own are offered, and a stand-in helper that notes its start and
        its end, and ends at once by accident for its first fail_first starts."""
        site = self.tmp / 'site'
        (site / 'pywayland').mkdir(parents=True, exist_ok=True)
        (site / 'pywayland/__init__.py').write_text('')
        helper, starts = self.tmp / 'helper.py', self.tmp / 'helper-starts'
        helper.write_text(f"""import signal, sys, threading
from pathlib import Path
log, starts = Path({str(self.tmp / 'calls')!r}), Path({str(starts)!r})
done = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: done.set())  # before it says it started: a test may end it then
count = len(starts.read_text()) if starts.exists() else 0
starts.write_text('x' * (count + 1))
with log.open('a') as f:
    f.write('helper ' + ' '.join(sys.argv[1:]) + '\\n')
if count < {fail_first}:
    sys.exit(1)
while not done.wait(.05):
    pass
with log.open('a') as f:
    f.write('helper end\\n')
""")
        return dict(PYTHONPATH=str(site), SUNSHIFT_CTM_HELPER=str(helper))

    def test_screens_of_their_own_run_the_helper_in_hyprsunsets_place(self):
        process = self.start(**self.night(), neutral_screens=['DP-1'], environment=self.each_screen())
        def started():
            return [c for c in self.calls() if c.startswith('helper --config')]
        self.until(lambda: self.status().get('each_screen') is True and self.status().get('target') == 4000 and started())
        started = started()
        self.assertEqual(len(started), 1)
        self.assertIn(f'--parent {process.pid}', started[0])
        # The colour still goes to hyprsunset's socket, which the helper answers.
        mark = len(self.calls())
        self.until(lambda: 'hyprsunset temperature 4000' in self.calls()[mark:])
        # No screens to keep neutral: the helper ends and hyprsunset is in charge again.
        sunshift.atomic_json(self.tmp / 'cfg/sunshift/config.json', config(**self.night()))
        self.until(lambda: self.status().get('each_screen') is False and 'helper end' in self.calls())
        self.stop(process)
        self.assertEqual(self.calls()[-2:], ['hyprsunset temperature 6500', 'hyprsunset identity'])  # full brightness already

    def test_a_helper_that_ends_by_accident_is_started_again(self):
        process = self.start(**self.night(), neutral_screens=['DP-1'], environment=self.each_screen(fail_first=1))
        self.until(lambda: len([c for c in self.calls() if c.startswith('helper --config')]) == 2
                   and self.status().get('each_screen') is True, seconds=30)
        self.assertIsNone(self.status().get('screens_error'))
        # Stopped by the bar: the helper ends, which sets every screen neutral; nothing is asked of hyprsunset then.
        mark = len(self.calls())
        self.stop(process)
        self.assertEqual(self.calls()[mark:], ['helper end'])
        self.assertTrue(self.status()['stopped'])
        self.assertIsNone(self.status()['error'])

    def test_quit_hands_the_screens_back_to_hyprsunset(self):
        process = self.start(**self.night(), neutral_screens=['DP-1'], environment=self.each_screen())
        self.until(lambda: self.status().get('each_screen') is True and any(c.startswith('helper --config') for c in self.calls()))
        done = self.run_command('quit')
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(process.wait(15), 0)
        calls = self.calls()
        restart = calls.index(f'pkill -x -u {os.getuid()} hyprsunset')
        self.assertLess(calls.index('helper end'), restart)
        self.assertIn('uwsm-app -- hyprsunset', calls[restart:])
        self.assertIn('hyprsunset identity', calls[restart:])

    def real_helper(self):
        """The helper itself (share/ctm.py: its socket, its requests, whose it is), with a stand-in for Wayland only,
        which notes when the screens' colours are let go of."""
        environment = self.each_screen()
        helper = self.tmp / 'helper.py'
        helper.write_text(f"""import os, sys
from pathlib import Path
sys.path.insert(0, {str(ROOT / 'share')!r})
import ctm
log = Path({str(self.tmp / 'calls')!r})
def say(text):
    with log.open('a') as f:
        f.write(text + '\\n')
class Screens:
    manager, blocked = object(), False
    def __init__(self, *_):
        self.pipe = os.pipe()
    def fileno(self):
        return self.pipe[0]
    def apply(self, plan):
        pass
    def pending(self):
        pass
    def read(self):
        return True
    def close(self):
        say('helper end')
ctm.load_protocol, ctm.Wayland, ctm.stop_hyprsunset = lambda cache: None, Screens, lambda: True
say('helper ' + ' '.join(sys.argv[1:]))
sys.exit(ctm.main())
""")
        return environment

    def test_a_reload_of_the_bar_keeps_the_colours_of_screens_of_their_own(self):
        # Codex on 2.0, F-002: with a screen that stays neutral the helper holds the colours, and ending it with the
        # old daemon set every screen neutral until the next daemon had started its own.
        environment = self.real_helper()
        process = self.start(**self.night(), neutral_screens=['DP-1'], environment=environment)

        def helpers():
            return [c for c in self.calls() if c.startswith('helper --config')]
        # Until the helper answers its socket: asked to stay before that, it is ended as before.
        self.until(lambda: self.status().get('each_screen') is True and self.status().get('target') == 4000 and helpers()
                   and (self.tmp / 'run/hypr/test/.hyprsunset.sock').exists())
        process.send_signal(signal.SIGUSR1)
        self.assertEqual(process.wait(15), 0)
        self.assertNotIn('helper end', self.calls())
        (self.tmp / 'run/sunshift/status.json').unlink()
        second = self.start(**self.night(), neutral_screens=['DP-1'], environment=environment)
        self.until(lambda: self.status().get('each_screen') is True and self.status().get('target') == 4000)
        self.assertNotIn('helper end', self.calls())
        # It now ends with the second daemon, which started none of its own, and no hyprsunset beside it.
        self.stop(second)
        self.until(lambda: 'helper end' in self.calls())
        self.assertEqual(len(helpers()), 1)
        self.assertEqual(self.calls().count('helper end'), 1)
        self.assertFalse([c for c in self.calls() if c.startswith('uwsm-app')])
        self.assertTrue(self.status()['stopped'])

    def killed_with_the_bar(self):
        """A daemon with a screen of its own and the real helper, killed as Quickshell does it when the bar's service
        goes: it can say nothing first. hyprctl reaches the helper through the socket, as the real one does."""
        environment = self.real_helper()
        process = self.start(**self.night(), neutral_screens=['DP-1'], environment=environment)
        place = self.tmp / 'run/hypr/test/.hyprsunset.sock'
        self.until(lambda: self.status().get('each_screen') is True and self.status().get('target') == 4000 and place.exists())
        (self.tmp / 'bin/hyprctl').write_text(f'''#!{sys.executable}
import sys
sys.path.insert(0, {str(ROOT / 'share')!r})
import ctm
if sys.argv[1:2] != ['hyprsunset']:
    sys.exit(1)
with open({str(self.log)!r}, 'a') as log:
    log.write(' '.join(sys.argv[1:]) + '\\n')
answer = ctm.ask_socket({str(place)!r}, ' '.join(sys.argv[2:]))
print(answer or '')
sys.exit(answer is None)
''')
        # Once more with a hyprctl that reaches the helper: it holds the colour the status names.
        self.until(lambda: self.asked('temperature') == str(self.status().get('sent')) == '4000')
        process.kill()
        process.wait()
        return environment

    def asked(self, request):
        import ctm
        return ctm.ask_socket(self.tmp / 'run/hypr/test/.hyprsunset.sock', request)

    def test_a_daemon_killed_with_the_bar_leaves_the_helper_to_the_next_one(self):
        # processes-2: Quickshell kills the daemon as the service goes. The helper ended half a second later and every
        # screen went neutral; it now waits for the next daemon, which takes it over with its colours.
        environment = self.killed_with_the_bar()
        time.sleep(1.2)  # longer than the helper takes to notice
        self.assertEqual(self.asked('temperature'), '4000')
        (self.tmp / 'run/sunshift/status.json').unlink()
        second = self.start(**self.night(), neutral_screens=['DP-1'], environment=environment)
        self.until(lambda: self.status().get('each_screen') is True and self.status().get('target') == 4000)
        self.assertNotIn('helper end', self.calls())
        self.assertEqual(len([c for c in self.calls() if c.startswith('helper --config')]), 1)
        self.stop(second)
        self.until(lambda: 'helper end' in self.calls())

    def test_the_services_last_command_reaches_the_waiting_helper_so_no_screen_stays_warm(self):
        # The same with no next daemon (switched off, removed): what the service leaves behind sets the colours neutral
        # through the helper that still waits. (That it then ends by itself: test_ctm.)
        import test_service
        self.killed_with_the_bar()
        (self.tmp / 'bin/sleep').write_text('#!/bin/bash\nexit 0\n')  # the 15 seconds of looks at the lock pass at once
        (self.tmp / 'bin/sleep').chmod(0o755)
        self.assertEqual(self.asked('identity get'), 'false')
        subprocess.run(['sh', '-c', test_service.teardown_command(), 'sunshift-teardown', '', str(self.tmp / 'run/sunshift/status.json'),
                        str(self.tmp / 'st/sunshift/daemon.lock'), sunshift.NOT_NEUTRAL], env=dict(os.environ, **self.daemon_env),
                       check=True, timeout=30)
        self.assertEqual(self.asked('identity get'), 'true')
        self.assertEqual((self.status()['stopped'], self.status()['error']), (True, None))


class Runtime(TempCase):
    CLI = [sys.executable, str(ROOT / 'share/sunshift.py')]

    def where(self, **env):
        code = 'import sys; sys.path.insert(0, sys.argv[1]); import sunshift; print(sunshift.RUNTIME)'
        base = {k: v for k, v in os.environ.items() if k != 'XDG_RUNTIME_DIR'}
        return subprocess.run([sys.executable, '-c', code, str(ROOT / 'share')], env=base | env, capture_output=True,
                              text=True, check=True).stdout.strip()

    def test_a_shell_without_the_variable_finds_the_same_folder(self):
        # Review F-008: a script or ssh without XDG_RUNTIME_DIR read the old place and took the service for stopped.
        users = self.tmp / 'users'
        (users / str(os.getuid())).mkdir(parents=True)
        self.assertEqual(sunshift.runtime_dir({}, users), users / str(os.getuid()) / 'sunshift')
        self.assertEqual(sunshift.runtime_dir({'XDG_RUNTIME_DIR': ''}, users), users / str(os.getuid()) / 'sunshift')
        self.assertEqual(sunshift.runtime_dir({}, self.tmp / 'none'), sunshift.STATE)
        self.assertEqual(sunshift.runtime_dir({'XDG_RUNTIME_DIR': '/r'}, users), Path('/r/sunshift'))

    def test_the_status_lives_in_memory(self):
        # IMP-04: status.json was written to the disk every 5 seconds, 17,280 times a day. The session's runtime
        # folder is kept in memory and emptied at logout, as "off until the next login" wants it.
        run = self.tmp / 'run'
        self.assertEqual(self.where(XDG_RUNTIME_DIR=str(run), XDG_STATE_HOME=str(self.tmp / 's')), str(run / 'sunshift'))
        # A relative path is no runtime folder: the user's own one, else the state folder.
        expected = {str(Path('/run/user', str(os.getuid()), 'sunshift')), str(self.tmp / 's/sunshift')}
        self.assertIn(self.where(XDG_RUNTIME_DIR='relative/run', XDG_STATE_HOME=str(self.tmp / 's')), expected)

    def test_the_status_and_the_key_request_use_it(self):
        source = program_text()
        # Only the clean-up of the old place names it (versions up to 1.8.3 wrote it there).
        self.assertEqual(source.count("STATE / 'status.json'"), 1)
        self.assertIn("(S.STATE / 'status.json').unlink(missing_ok=True)", source)
        self.assertNotIn('STATE / UNDIM_REQUEST', source)

    def test_the_panel_reads_the_same_place(self):
        qml = panel_text()
        self.assertIn('readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") && Quickshell.env("XDG_RUNTIME_DIR").startsWith("/") ? Quickshell.env("XDG_RUNTIME_DIR") + "/sunshift" : root.stateDir', qml)
        self.assertIn('path: root.runtimeDir + "/status.json"', qml)


class OpenPanel(TempCase):
    def open(self, answers):
        """Runs `sunshift` without a command against a stand-in omarchy-shell; answers: summon id -> its reply."""
        fake = self.tmp / 'bin'
        fake.mkdir()
        cases = ''.join(f'  "shell summon {key} ") echo {value} ;;\n' for key, value in answers.items())
        (fake / 'omarchy-shell').write_text(f'#!/bin/bash\necho "$*" >> {self.tmp}/calls\ncase "$*" in\n{cases}esac\nexit 0\n')
        (fake / 'omarchy-shell').chmod(0o755)
        self.env(PATH=self.path(fake))
        with self.assertRaises(SystemExit) as done:
            sunshift.open_panel()
        return done.exception.code, (self.tmp / 'calls').read_text().splitlines()

    def test_the_shell_opens_the_panel_on_the_screen_in_use(self):
        # IMP-09: the shell's own route finds the live widget of the active bar; the panel's IPC target picks one of
        # the widgets on all monitors.
        self.assertEqual(self.open({'passport0819.sunshift': 'ok'}), (0, ['shell summon passport0819.sunshift ']))

    def test_without_omarchy_shell_there_is_a_message_not_a_traceback(self):
        # Neon on 1.9.2 (F-009).
        self.env(PATH=str(self.tmp / 'nothing'))
        with self.assertRaises(SystemExit) as done:
            sunshift.open_panel()
        self.assertRegex(str(done.exception.code), r'^sunshift: .*omarchy-shell')

    def test_an_older_shell_uses_the_panels_own_target(self):
        code, calls = self.open({})
        self.assertEqual(calls[-1], 'sunshift open')
        self.assertEqual(code, 0)


def sleeping(wait):
    """A stand-in for the daemon's Sleeper that calls wait(sock, seconds, watch, check) instead of sleeping, as if
    inotify were missing (check is then what the daemon compares)."""
    class Sleeper:
        fd, version_changed, watching = None, False, False

        def __init__(self, folders, parent=None, refresh=None):
            self.folders = folders

        def wait(self, sock, seconds, watch, check=None, children=(), screens=()):
            found = wait(sock, seconds, watch, check)
            return (*found, 'time') if len(found) == 2 else found

        def close(self):
            pass
    return Sleeper


class DaemonRound(TempCase):
    """One round of the daemon in this process, with hyprctl and the clock as stand-ins: what it writes, and what it
    wakes up for while it waits (T-02, T-15)."""

    class Stop(Exception):
        pass

    def round(self, hyprctl=lambda *args: '', **changes):
        """Runs the daemon until it waits after its first round. Returns its wake-up check."""
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(**changes))
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.patch(sunshift, 'hyprland_events', lambda: None)
        self.patch(sunshift, 'restart_colors', lambda: None)
        self.patch(sunshift, 'ensure_hyprsunset', lambda: True)
        self.patch(sunshift, 'ipc', hyprctl)
        for number in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        checks = []

        def wait(sock, seconds, watch, check=None):
            checks.append(check)
            raise self.Stop
        self.patch(sunshift, 'Sleeper', sleeping(wait))
        # The daemon keeps its lock file open for its lifetime; here it ends with the round, so close it.
        locks, flock = [], sunshift.fcntl.flock
        self.patch(sunshift.fcntl, 'flock', lambda file, how: (locks.append(file), flock(file, how))[1])
        try:
            with self.assertRaises(self.Stop):
                sunshift.daemon()
        finally:
            for lock in locks:  # the others are closed already (the lock files carry no name since open_lock)
                lock.close()
        return checks[0]

    def screen(self, level):
        device = self.tmp / 'backlight/intel_backlight'
        device.mkdir(parents=True, exist_ok=True)
        (device / 'max_brightness').write_text('100\n')
        (device / 'brightness').write_text(f'{level}\n')

    def test_a_status_file_that_is_gone_is_written_again_in_the_next_round(self):
        # opencode review 15.12., F-204: nothing changed, so nothing was written, and the panel showed no colour.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config())
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.patch(sunshift, 'hyprland_events', lambda: None)
        self.patch(sunshift, 'restart_colors', lambda: None)
        self.patch(sunshift, 'ensure_hyprsunset', lambda: True)
        self.patch(sunshift, 'ipc', lambda *args: '')
        for number in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        status, seen = sunshift.RUNTIME / 'status.json', []

        def wait(sock, seconds, watch, check=None):
            seen.append(json.loads(status.read_text()) if status.exists() else None)
            if len(seen) == 3:
                raise self.Stop
            if len(seen) == 1:
                status.unlink()
            return sock, False
        self.patch(sunshift, 'Sleeper', sleeping(wait))
        locks, flock = [], sunshift.fcntl.flock
        self.patch(sunshift.fcntl, 'flock', lambda file, how: (locks.append(file), flock(file, how))[1])
        # A fixed noon: by day the colour stands still. At the hour the tests happen to run, in the evening or at
        # night, the colour moves between two rounds and the status changes for that reason alone.
        now = dt.datetime(2026, 6, 1, 12).timestamp()
        try:
            with mock.patch.object(sunshift.time, 'time', lambda: now), self.assertRaises(self.Stop):
                sunshift.daemon()
        finally:
            for lock in locks:
                lock.close()
        self.assertIsNotNone(seen[1])  # back after the round that found it gone
        self.assertEqual(seen[1], seen[0])
        self.assertEqual(seen[2], seen[1])  # and with the file there, an unchanged status is not written again

    def live(self, wait, hyprctl=lambda *args: '', **stand_ins):
        """The daemon in this process, by day, until wait(round number) raises or it ends by itself. Returns how it
        ended: an exception, an exit code, or None for a plain end."""
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config())
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.patch(sunshift, 'hyprland_events', lambda: None)
        self.patch(sunshift, 'ensure_hyprsunset', lambda: True)
        self.patch(sunshift, 'ipc', hyprctl)
        for name, stand_in in dict(dict(restart_colors=lambda: True), **stand_ins).items():
            self.patch(sunshift, name, stand_in)
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGUSR1):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        rounds = itertools.count(1)

        def waits(sock, seconds, watch, check=None):
            wait(next(rounds))
            return sock, False
        self.patch(sunshift, 'Sleeper', sleeping(waits))
        locks, flock = [], sunshift.fcntl.flock
        self.patch(sunshift.fcntl, 'flock', lambda file, how: (locks.append(file), flock(file, how))[1])
        now = dt.datetime(2026, 6, 1, 12).timestamp()
        try:
            with mock.patch.object(sunshift.time, 'time', lambda: now):
                sunshift.daemon()
        except SystemExit as ended:
            return ended.code
        except Exception as error:  # noqa: BLE001 - how it ended is what the test asks
            return error
        finally:
            for lock in locks:
                lock.close()
        return None

    def said(self):
        return json.loads((sunshift.RUNTIME / 'status.json').read_text())

    def test_a_crash_is_not_shown_as_switched_off(self):
        # robustheit-1: an error the round does not expect (here a KeyError) left the same mark as Quit, and the panel
        # said "Off · all screens neutral" as if the user had ended it, while the bar started it again and again. Now
        # the last status names what happened and carries no "stopped"; the screens are still set neutral.
        sent = []

        def broken(now):
            raise KeyError('profile')
        ended = self.live(lambda n: None, hyprctl=lambda *args: sent.append(args) or '', read_round=broken)
        self.assertIsInstance(ended, KeyError)
        said = self.said()
        self.assertNotIn('stopped', said)
        self.assertEqual(said['error'], "Sunshift ended unexpectedly (KeyError: 'profile'). The bar starts it again. "
                                        'If this keeps happening, remove the plugin and install it again.')
        with mock.patch.object(sunshift.time, 'time', lambda: said['updated'] + 5):
            self.assertEqual(sunshift.snapshot()['error'], said['error'])  # read back within its 12 seconds
        self.assertIn(('identity',), sent)
        self.assertEqual(sunshift.localize(said['error'], lang='de'),
                         "Sunshift wurde unerwartet beendet (KeyError: 'profile'). Die Leiste startet es neu. "
                         'Passiert das immer wieder, entferne das Plugin und installiere es neu.')
        # An error without words of its own is named by its kind alone.
        self.assertIn('(ZeroDivisionError). ', sunshift.crash_message(ZeroDivisionError()))

    def test_a_crash_while_waiting_is_told_the_same_way(self):
        def wait(n):
            raise LookupError('no such thing')
        self.assertIsInstance(self.live(wait), LookupError)
        self.assertNotIn('stopped', self.said())
        self.assertIn('(LookupError: no such thing)', self.said()['error'])

    def test_a_start_that_fails_before_the_first_round_says_why(self):
        # A request file that is a folder (made by hand) cannot be removed: the process ended before its first status,
        # and the panel said "not running" with no reason.
        (sunshift.RUNTIME / sunshift.PREVIEW).mkdir(parents=True)
        ended = self.live(lambda n: None)
        self.assertIsInstance(ended, OSError)
        self.assertNotIn('stopped', self.said())
        self.assertIn('Sunshift ended unexpectedly (IsADirectoryError: ', self.said()['error'])

    def test_an_end_that_was_asked_for_still_says_stopped(self):
        # The other side of robustheit-1: SIGTERM (the bar's service stops it) and Quit leave "stopped" as before, and
        # another Sunshift holding the lock leaves the status of that one alone.
        def wait(n):
            signal.raise_signal(signal.SIGTERM)
        self.assertIsNone(self.live(wait))
        self.assertEqual((self.said()['stopped'], self.said()['error']), (True, None))
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(temperature=4000))
        with sunshift.open_lock(sunshift.STATE / 'daemon.lock') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.live(lambda n: None), sunshift.LOCKED)
        self.assertEqual(self.said(), dict(temperature=4000))

    def test_a_last_status_that_cannot_be_written_changes_no_end(self):
        # A full disk at the end: the process still ends as asked, and an accident still shows as the error it was,
        # not as the failed write.
        real = sunshift.atomic_json

        def full(path, data, *read):
            if 'stopped' in data or 'unexpectedly' in str(data.get('error')):
                raise OSError(28, 'No space left on device')
            return real(path, data, *read)

        def wait(n):
            signal.raise_signal(signal.SIGTERM)
        self.assertIsNone(self.live(wait, atomic_json=full))
        self.assertNotIn('stopped', self.said())

        def broken(n):
            raise LookupError('no such thing')
        self.assertIsInstance(self.live(broken, atomic_json=full), LookupError)

    def test_a_quit_given_up_on_meanwhile_starts_again(self):
        # leiste-2: `quit` waits for the process to end and, when that takes too long, takes its mark away and says
        # "it stays on". The process had seen the mark and ended all the same, with 0, so the bar left it off: the
        # message was wrong. A process that finds the mark gone at its end says so with its exit code, the bar starts
        # it again, and no status says "stopped".
        def quit_now(n):
            sunshift.atomic_json(sunshift.RUNTIME / sunshift.QUIT, dict(time=1))

        def slow_reset():
            (sunshift.RUNTIME / sunshift.QUIT).unlink()  # the command's patience ended while the screens were reset
            return True
        self.assertEqual(self.live(quit_now, restart_colors=slow_reset), sunshift.QUIT_WITHDRAWN)
        self.assertNotIn('stopped', self.said())
        self.assertNotIn(sunshift.QUIT_WITHDRAWN, (0, sunshift.LOCKED, sunshift.UPDATED))
        # With the mark still there it is a Quit as ever.
        (sunshift.RUNTIME / 'status.json').unlink()
        self.assertIsNone(self.live(quit_now))
        self.assertEqual((self.said()['stopped'], self.said()['error']), (True, None))

    def test_quit_waits_as_long_as_a_slow_end_can_take(self):
        # leiste-2: a round caught with a hyprsunset that hangs (two calls of 3 seconds), then the end: hyprsunset
        # started afresh (up to 3 seconds for the old one to go, 6 for the new one to answer) and two more calls.
        # Measured on 15.12.: 14.6 seconds, with a patience of 12. Under the 30 seconds the bar gives a command.
        self.assertGreaterEqual(sunshift.QUIT_PATIENCE, 2 * 3 + 3 + 6 + 2 * 3)
        self.assertLess(sunshift.QUIT_PATIENCE, 30)
        self.assertIn('Timer { id: jobLimit; interval: 30000;', (ROOT / 'Service.qml').read_text())
        clock, asked = [0.], time.time()

        def runs():
            if clock[0] < 14.6:
                return True
            sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=asked + 15, stopped=True, error=sunshift.NOT_NEUTRAL))
            return False

        def sleep(seconds):
            clock[0] += seconds
        self.patch(sunshift, 'time', types.SimpleNamespace(time=lambda: asked, monotonic=lambda: clock[0], sleep=sleep))
        with mock.patch.object(sunshift, 'daemon_runs', runs), \
                self.assertRaisesRegex(ValueError, r'^Sunshift stopped, but the screen colours could not be reset\.'):
            sunshift.quit_sunshift()
        self.assertTrue(sunshift.quit_marked())  # off, as the message says

    def without_hyprsunset(self, installed, rounds, runs=False, answers=()):
        """The daemon while hyprctl finds no hyprsunset to talk to, one round every 10 seconds. Returns the error of
        each round's status and the programs it started. answers: the rounds in which hyprsunset is there after all."""
        mono, errors, started = [1000.], [], []
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])
        self.patch(sunshift.shutil, 'which', lambda name: None if name == 'hyprsunset' and not installed else f'/usr/bin/{name}')

        class Program:
            def __init__(self, args, **_):
                started.append(args)

            def poll(self):
                return 1

        self.patch(subprocess, 'Popen', Program)

        turn = [1]

        def hyprctl(*args):
            if turn[0] not in answers:
                raise RuntimeError("Couldn't connect to hyprsunset socket")
            return ''

        def wait(n):
            errors.append(self.said().get('error'))
            mono[0] += 10
            turn[0] = n + 1
            # Something to send in every round, as during a fade: only a send finds out that hyprsunset is gone.
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=90 - n))
            if n == rounds:
                signal.raise_signal(signal.SIGTERM)
        self.assertIsNone(self.live(wait, hyprctl=hyprctl, hyprsunset_runs=lambda: runs))
        return errors, started

    def test_a_missing_hyprsunset_is_named_and_not_started_over_and_over(self):
        # robustheit-4: the panel showed hyprctl's own "Couldn't connect to hyprsunset socket" with no word on what to
        # do, and `uwsm-app -- hyprsunset` was started every 10 seconds for as long as Sunshift ran.
        errors, started = self.without_hyprsunset(installed=False, rounds=12)
        self.assertEqual(set(errors), {sunshift.NO_HYPRSUNSET})
        self.assertEqual(started, [])
        # The package is named, not a command: the marketplace's scan takes one for an install by Sunshift itself.
        self.assertTrue(sunshift.NO_HYPRSUNSET.endswith('Install the package hyprsunset.'))
        self.assertTrue(sunshift.localize(sunshift.NO_HYPRSUNSET, lang='de').endswith('Installiere das Paket hyprsunset.'))
        self.assertNotIn('pkg add', program_text())
        self.assertFalse(sunshift.start_hyprsunset())  # nor by any other way in

    def test_a_hyprsunset_that_does_not_start_is_tried_again_less_often(self):
        # Installed, but it is not running and does not come up: said in a sentence, and tried again, as that is what lets Sunshift go
        # on by itself once hyprsunset works. Every 10 seconds for the first minute, then once a minute.
        errors, started = self.without_hyprsunset(installed=True, rounds=12)
        self.assertEqual(set(errors), {sunshift.HYPRSUNSET_SILENT})
        self.assertEqual(started, [['/usr/bin/uwsm-app', '--', 'hyprsunset']] * 7)  # at 0 to 50 seconds, and at 110
        self.assertEqual(len(self.without_hyprsunset(installed=True, rounds=24)[1]), 9)  # then at 170 and 230

    def test_a_hyprsunset_that_goes_again_right_after_coming_back_is_started_at_once(self):
        # Review of robustheit-4: gone for a minute (the next start a minute away), back for one round, gone again.
        # The old minute still counted: no start for 30 seconds, and hyprctl's own words in the panel meanwhile.
        errors, started = self.without_hyprsunset(installed=True, rounds=11, answers={8})
        self.assertEqual(errors[7:], [None] + [sunshift.HYPRSUNSET_SILENT] * 3)
        self.assertEqual(len(started), 6 + 3)  # at 0 to 50 seconds, then at 80, 90 and 100

    def test_an_error_of_a_running_hyprsunset_is_said_in_its_own_words(self):
        # One that runs and answers with an error is not "missing": its own text stays, as before.
        errors, started = self.without_hyprsunset(installed=True, rounds=3, runs=True)
        self.assertEqual(set(errors), {"Couldn't connect to hyprsunset socket"})
        self.assertEqual(started, [])

    def test_once_hyprsunset_answers_the_sentence_goes(self):
        mono, errors, down = [1000.], [], [True]
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])
        self.patch(sunshift.shutil, 'which', lambda name: None)

        def hyprctl(*args):
            if down[0]:
                raise RuntimeError("Couldn't connect to hyprsunset socket")
            return ''

        def wait(n):
            errors.append(self.said().get('error'))
            mono[0] += 10
            down[0] = False
            if n == 2:
                signal.raise_signal(signal.SIGTERM)
        self.live(wait, hyprctl=hyprctl, hyprsunset_runs=lambda: False)
        self.assertEqual(errors, [sunshift.NO_HYPRSUNSET, None])

    def test_a_click_or_key_wakes_the_daemon(self):
        # A click in the panel is followed within a fifth of a second, not at the next round a second later.
        for name, change in (('pause', lambda: sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1))),
                             ('profile', lambda: sunshift.profile_action('reading')),
                             ('settings', lambda: sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(brightness=60))),
                             ('brightness key', lambda: sunshift.atomic_json(sunshift.STATE / 'undim', dict(config=None))),
                             ('screen turned up', lambda: self.screen(80))):
            with self.subTest(name):
                self.screen(30)
                (sunshift.STATE / 'pause.json').unlink(missing_ok=True)
                check = self.round(brightness=70)
                self.assertFalse(check())
                change()
                self.assertTrue(check())

    def test_the_screen_matters_only_with_dimming_to_end(self):
        self.screen(30)
        check = self.round(brightness=100)
        self.screen(80)
        self.assertFalse(check())  # nothing to undim: the backlight is not read five times a second

    LATE = dict(morning='07:00', evening='20:00', transition=60, bedtime=True, bedtime_start='23:00',
                bedtime_brightness=60, brightness=100)

    def test_in_the_late_stage_the_screen_matters_too(self):
        # Antigravity on 2.0, F-001: with the slider at 100 % the late stage still dims, and turning the screen up
        # ends that; the backlight is read for it.
        self.patch(sunshift.time, 'time', lambda: dt.datetime(2026, 6, 1, 23, 45).timestamp())
        self.screen(30)
        check = self.round(**self.LATE)
        self.screen(80)
        self.assertTrue(check())

    def test_without_a_laptop_screen_the_late_stage_is_not_looked_at(self):
        # Only a laptop's own backlight can be turned up: without one, the late stage does not wake the daemon every
        # two seconds to read it.
        self.patch(sunshift.time, 'time', lambda: dt.datetime(2026, 6, 1, 23, 45).timestamp())
        check = self.round(**self.LATE)
        self.screen(80)
        self.assertFalse(check())

    def test_turning_the_screen_up_ends_the_late_dimming_also_with_the_slider_at_full(self):
        # Antigravity on 2.0, F-001: the slider already stands at 100 %, so undimming saved nothing, and nothing noted
        # that the user wants it bright: the late stage kept the screen at 60 %. Now it counts as choosing Brightness,
        # at once and until the next evening.
        night = dt.datetime(2026, 6, 1, 23, 45).timestamp()
        self.patch(sunshift.time, 'time', lambda: night)
        self.patch(sunshift, 'undim_on_request', lambda: True)  # the brightness key at full, the slider at 100 %
        calls = []
        self.round(lambda *args: (calls.append(args), '60' if args == ('gamma',) else '')[1], **self.LATE)
        self.assertIn(('gamma', 100), calls)
        self.assertNotIn(('gamma', 60), calls)
        self.assertTrue(sunshift.late_brightness_set(night))
        self.assertEqual(sunshift.load_config()['brightness'], 100)

    def test_after_a_suspend_the_screen_fades_quickly(self):
        # IMP-07: closed by day, opened in the evening: a jerk of 150 K a second for half a minute before. Now the
        # quick fade (ten steps a second) runs when the laptop slept between two rounds and the goal is far off.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(day=3000, night=3000))
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.patch(sunshift, 'hyprland_events', lambda: None)
        self.patch(sunshift, 'restart_colors', lambda: None)
        self.patch(sunshift, 'ipc', lambda *args: '6500' if args == ('temperature',) else '')
        slept = iter([0., 0., 3600., 3600.])
        self.patch(sunshift, 'asleep_so_far', lambda: next(slept))
        for number in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        waits = []

        def wait(sock, seconds, watch, check=None):
            waits.append(seconds)
            if len(waits) == 2:
                raise self.Stop
            return sock, False
        self.patch(sunshift, 'Sleeper', sleeping(wait))
        locks, flock = [], sunshift.fcntl.flock
        self.patch(sunshift.fcntl, 'flock', lambda file, how: (locks.append(file), flock(file, how))[1])
        try:
            with self.assertRaises(self.Stop):
                sunshift.daemon()
        finally:
            for lock in locks:  # the others are closed already (the lock files carry no name since open_lock)
                lock.close()
        self.assertEqual(waits, [1, .1])

    def test_the_schedule_is_worked_out_again_only_after_a_change(self):
        # Neon I-005, Carbon I-003: every second the same seven days of mornings and evenings, three times over (the
        # goal, the phase and the phase a minute on). Now once, and again when the settings, the date or the time
        # zone changed; the goal stays what a fresh calculation gives.
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(evening='12:30', transition=60))
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.patch(sunshift, 'hyprland_events', lambda: None)
        self.patch(sunshift, 'restart_colors', lambda: None)
        self.patch(sunshift, 'ipc', lambda *args: '')
        zone = ['first']
        self.patch(sunshift, 'notice_zone_change', lambda known: zone[0])
        for number in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        real, calls = sunshift.schedule_events, []
        self.patch(sunshift, 'schedule_events', lambda c, now: calls.append(now) or real(c, now))
        clock = [dt.datetime(2026, 6, 1, 12, 0).timestamp()]
        targets = []

        def later(seconds):
            clock[0] += seconds
        steps = iter([lambda: later(1), lambda: later(1),
                      lambda: sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(evening='11:30', transition=60)),
                      lambda: later(86400), lambda: zone.__setitem__(0, 'second'), lambda: later(1)])
        counts = []

        def wait(sock, seconds, watch, check=None):
            counts.append(len(calls))
            status = json.loads((sunshift.RUNTIME / 'status.json').read_text())
            c = sunshift.load_config()
            targets.append((status['target'], round(sunshift.schedule_temperature(c, clock[0], real(c, clock[0])))))
            try:
                next(steps)()
            except StopIteration:
                raise self.Stop from None
            return sock, False
        self.patch(sunshift, 'Sleeper', sleeping(wait))
        self.patch(sunshift, 'status_due', lambda *args: True)
        locks, flock = [], sunshift.fcntl.flock
        self.patch(sunshift.fcntl, 'flock', lambda file, how: (locks.append(file), flock(file, how))[1])
        try:
            with mock.patch.object(sunshift.time, 'time', lambda: clock[0]), self.assertRaises(self.Stop):
                sunshift.daemon()
        finally:
            for lock in locks:  # the others are closed already (the lock files carry no name since open_lock)
                lock.close()
        self.assertEqual(counts, [1, 1, 1, 2, 3, 4, 4])
        self.assertEqual([goal for goal, _ in targets], [fresh for _, fresh in targets])
        self.assertNotEqual(targets[2][0], targets[3][0])  # the earlier evening shows at once

    def test_sleep_time_is_what_the_boot_clock_counts_beyond_the_monotonic_one(self):
        self.assertGreater(sunshift.asleep_so_far(), -.01)  # the two clocks are read one after the other

    def test_status_time_is_taken_when_it_is_written(self):
        # Restarting the colours can take seconds; a status stamped with the round's start looked old to the panel.
        clock = [time.time()]

        def hyprctl(*args):
            clock[0] += 2  # each call takes its time
            return ''
        written, real = [], sunshift.atomic_json
        self.patch(sunshift, 'time', types.SimpleNamespace(time=lambda: clock[0], monotonic=time.monotonic, sleep=time.sleep,
                                                            tzset=time.tzset))
        self.patch(sunshift, 'atomic_json', lambda path, data, *read: (written.append((path.name, dict(data), clock[0])),
                                                                real(path, data, *read)))
        start = clock[0]
        self.round(hyprctl, brightness=70)
        status, at_write = next((data, when) for name, data, when in written if name == 'status.json')
        self.assertGreater(at_write, start + 4)  # later than the round's start: two calls come before the first round
        self.assertEqual(status['updated'], at_write)


class Asleep(TempCase):
    """Gate N3: the daemon over a simulated hour, on a clock of its own that jumps to whenever the daemon asks to be
    woken (nothing real waits). hyprsunset is a stand-in that remembers what it was told; every hyprctl call and
    every other program the daemon starts is counted."""

    class Stop(Exception):
        pass

    def live(self, start, seconds=3600, happen=(), share_version='2.0.0', **changes):
        """Runs the daemon from start (a local time) for seconds. happen: (seconds after start, what, wakes) where
        wakes is how the daemon notices ('files', 'version', ...; None: it does not). Returns the record."""
        self.clock = [start]
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(**changes))
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.patch(sunshift, 'SHARE', self.tmp / 'share')
        (self.tmp / 'share').mkdir(exist_ok=True)
        (self.tmp / 'share/VERSION').write_text(share_version + '\n')
        ours, theirs = socket.socketpair()  # Hyprland's event socket, quiet: nobody touches the computer
        self.addCleanup(theirs.close)
        self.addCleanup(ours.close)
        self.patch(sunshift, 'hyprland_events', lambda: ours)
        night = sunshift.schedule_temperature(sunshift.load_config(), start) < 6500
        self.screen = dict(temperature=4000 if night else 6500, identity=not night, gamma=100)
        record = types.SimpleNamespace(wakeups=[], hyprctl=[], programs=[], writes=[], stopped=False)
        self.record = record
        tick = [1000.]

        def now():
            return self.clock[0]

        def later(seconds):
            self.clock[0] += seconds
            tick[0] += seconds
        self.patch(sunshift, 'time', types.SimpleNamespace(time=now, monotonic=lambda: tick[0], tzset=time.tzset,
                                                            localtime=time.localtime, sleep=later))

        def hyprctl(*args):
            if record.stopped:
                return ''
            record.hyprctl.append((now() - start, args))
            words = [str(a) for a in args]
            if words == ['temperature']:
                return str(self.screen['temperature'])
            if words[0] == 'temperature':
                self.screen.update(temperature=int(words[1]), identity=False)
            elif words == ['identity']:
                self.screen['identity'] = True
            elif words == ['identity', 'get']:
                return 'true' if self.screen['identity'] else 'false'
            elif words == ['gamma']:
                return str(self.screen['gamma'])
            elif words[0] == 'gamma':
                self.screen['gamma'] = int(words[1])
            return ''
        self.patch(sunshift, 'ipc', hyprctl)

        class Program:
            pid, returncode = os.getpid(), None

            def __init__(self, args, **_):
                record.programs.append((now() - start, args))

            def poll(self):
                self.returncode = 1  # a Wi-Fi lookup that found nothing
                return 1
        self.patch(subprocess, 'Popen', Program)
        self.patch(subprocess, 'run', lambda args, **_: (record.programs.append((now() - start, args)),
                                                         subprocess.CompletedProcess(args, 1, '', ''))[1])
        real = sunshift.atomic_json
        self.patch(sunshift, 'atomic_json', lambda path, data, *read: (record.stopped or record.writes.append((now() - start, path.name)),
                                                                real(path, data, *read))[1])
        coming = sorted(happen, key=lambda item: item[0])
        test = self

        class Sleeper:
            fd, version_changed, watching = 3, False, True

            def __init__(self, folders, parent=None, refresh=None):
                pass

            def wait(self, sock, seconds, watch, check=None, children=(), screens=()):
                record.wakeups.append((now() - start, seconds))
                if children:
                    seconds = min(seconds, 5)  # a Wi-Fi lookup takes five seconds and its end wakes the daemon
                    why = 'child'
                else:
                    why = 'time'
                while coming and coming[0][0] <= now() - start + seconds:
                    at, what, wakes = coming.pop(0)
                    seconds -= at - (now() - start)
                    later(at - (now() - start))
                    what()
                    if wakes:
                        return sock, False, wakes
                if now() - start + seconds > test.end:
                    record.stopped = True
                    raise test.Stop
                later(seconds)
                return sock, False, why

            def close(self):
                pass
        self.end = seconds
        self.patch(sunshift, 'Sleeper', Sleeper)
        for number in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        locks, flock = [], sunshift.fcntl.flock
        self.patch(sunshift.fcntl, 'flock', lambda file, how: (locks.append(file), flock(file, how))[1])
        try:
            with self.assertRaises(self.Stop):
                sunshift.daemon()
        finally:
            for lock in locks:
                lock.close()
        return record

    def sent(self, record, after=0):
        """The colours set on the screen, with when."""
        return [(when, args[1]) for when, args in record.hyprctl if args[0] == 'temperature' and len(args) == 2
                and when >= after]

    @staticmethod
    def local(*when):
        return dt.datetime(*when).timestamp()

    def test_an_idle_hour_by_day_and_by_night(self):
        # Sunshift 1.9.3 and 2.0.0 before this: a round every second and a look at the files five times a second
        # (20551 wakeups an hour), the colour set again every 10 seconds (1083 programs by day, 723 at night), the
        # status written every 5 seconds (720 writes).
        for name, start in (('day', self.local(2026, 6, 1, 12, 30)), ('night', self.local(2026, 6, 1, 23, 30))):
            with self.subTest(name):
                record = self.live(start)
                rounds = 3600 // sunshift.REASSERT_EVERY + 1  # the first round, and one at each reassertion
                self.assertEqual(len(record.wakeups), rounds)
                # Four calls to start with; then a look at the screen and the colour (and neutral by day) each time, and
                # at full brightness a look at the brightness, for a status that says what the screen shows (A10).
                self.assertLessEqual(len(record.hyprctl), 4 + 4 * rounds)
                self.assertEqual(record.programs, [])
                self.assertEqual([name for _, name in record.writes], ['status.json'])  # the first status only
                self.assertEqual(self.screen['temperature'], 6500 if name == 'day' else 4000)

    def test_a_resting_wifi_lookup_does_not_keep_it_awake(self):
        # Wi-Fi location on and fixed times chosen: the lookup rests, and the daemon sleeps as without it. Before this,
        # a due time of 0 woke it every 0.05 s, about 72,000 times an hour (external review of 2.1, F-001).
        record = self.live(self.local(2026, 6, 1, 12, 30), auto_locate=True, mode='manual')
        self.assertEqual(len(record.wakeups), 3600 // sunshift.REASSERT_EVERY + 1)
        self.assertTrue(all(seconds > 1 for _, seconds in record.wakeups), record.wakeups[:5])
        self.assertEqual(record.programs, [])  # no lookup was started

    def test_it_sleeps_until_the_evening_and_follows_its_fade(self):
        record = self.live(self.local(2026, 6, 1, 19, 30), seconds=7200)
        c = sunshift.load_config()
        start = self.local(2026, 6, 1, 19, 30)
        evening = self.local(2026, 6, 1, 20, 0) - start
        # Asleep until the evening starts: the reassertions only.
        self.assertLessEqual(len([w for w, _ in record.wakeups if w < evening]), 1800 // sunshift.REASSERT_EVERY + 1)
        self.assertIn(evening, [w + s for w, s in record.wakeups])
        sent = self.sent(record, after=evening)
        self.assertGreater(len(sent), 100)  # small steps, as before
        for when, kelvin in sent:
            self.assertLessEqual(abs(kelvin - sunshift.schedule_temperature(c, start + when)), 8, when)
        self.assertEqual(sent[-1][1], 4000)
        self.assertEqual(self.screen['temperature'], 4000)
        # Fewer rounds than sends would be impossible; a round every second (3600 in the fade's hour) would be wasteful.
        self.assertLess(len(record.wakeups), 2 * len(sent) + 30)

    def test_it_sleeps_until_the_bedtime_and_follows_its_fade(self):
        start = self.local(2026, 6, 1, 22, 30)
        record = self.live(start, seconds=4200, bedtime=True, bedtime_start='23:00', bedtime_night=2500, bedtime_brightness=60)
        c = sunshift.load_config()
        bedtime = self.local(2026, 6, 1, 23, 0) - start
        self.assertLessEqual(len([w for w, _ in record.wakeups if w < bedtime]), 1800 // sunshift.REASSERT_EVERY + 1)
        self.assertIn(bedtime, [w + s for w, s in record.wakeups])  # woken when the late fade begins
        sent = self.sent(record, after=bedtime)
        self.assertGreater(len(sent), 50)  # small steps, as in the evening
        for when, kelvin in sent:
            self.assertLessEqual(abs(kelvin - sunshift.schedule_temperature(c, start + when)), 8, when)
        self.assertEqual(self.screen['temperature'], 2500)
        self.assertEqual(self.screen['gamma'], 60)
        dims = [when for when, args in record.hyprctl if args[0] == 'gamma' and len(args) == 2]
        self.assertGreater(len(dims), 20)  # darker step by step with the colour, not at once
        self.assertGreaterEqual(min(dims), bedtime)
        self.assertLess(len(record.wakeups), 2 * (len(sent) + len(dims)) + 30)

    def test_a_preview_shows_at_once_and_ends_on_time_while_it_sleeps(self):
        start = self.local(2026, 6, 1, 12, 30)

        def preview():
            sunshift.atomic_json(sunshift.RUNTIME / sunshift.PREVIEW, dict(temperature=3000, until=start + 600 + 10))
        record = self.live(start, seconds=1200, happen=[(600, preview, 'files')])
        sent = self.sent(record, after=600)
        self.assertEqual(sent[0], (600, 3000))  # at once, when the file changes
        back = [when for when, kelvin in sent if kelvin == 6500]
        self.assertTrue(back)
        self.assertLessEqual(back[0], 610 + 3)  # the quick way back starts when the ten seconds are over
        self.assertIn(610, [round(w + s, 3) for w, s in record.wakeups])
        self.assertEqual(self.screen['temperature'], 6500)

    def test_what_the_schedule_and_hyprsunset_make_due(self):
        c = config()
        noon, evening = self.local(2026, 6, 1, 12, 0), self.local(2026, 6, 1, 20, 0)
        self.assertEqual(sunshift.schedule_wait(c, noon), evening - noon)  # nothing moves until the evening
        # Mid-fade 2500 K in an hour move about 1 K a second: of the steps tried (1, 2, 4 ... seconds), the last below 4 K.
        self.assertEqual(sunshift.schedule_wait(c, evening + 1800), 2)
        self.assertEqual(sunshift.schedule_wait(c, evening), 60)  # the fade's slow start
        self.assertEqual(sunshift.profile_wait([7 * 60], self.local(2026, 6, 1, 6, 0)), 3600.5)
        self.assertEqual(sunshift.profile_wait([7 * 60], self.local(2026, 6, 1, 7, 0, 2)), 1)
        self.assertEqual(sunshift.profile_wait([7 * 60], self.local(2026, 6, 1, 7, 1)), 86340.5)
        self.assertIsNone(sunshift.profile_wait([], noon))
        self.assertEqual(sunshift.next_wait(a=300, b=None, c=12.5), 12.5)
        self.assertEqual(sunshift.next_wait(a=-3), .05)  # overdue: at once, but never a busy loop

    def test_a_foreign_colour_is_corrected(self):
        # Someone sets a colour without telling Sunshift (hyprctl by hand): it is put right at the next reassertion.
        record = self.live(self.local(2026, 6, 1, 23, 30),
                           happen=[(100, lambda: self.screen.update(temperature=5000), None)])
        corrected = [when for when, kelvin in self.sent(record, after=100) if kelvin == 4000]
        self.assertTrue(corrected)
        self.assertLessEqual(corrected[0], 100 + sunshift.REASSERT_EVERY)
        self.assertEqual(self.screen['temperature'], 4000)

    def test_hyprsunsets_own_morning_profile_is_overridden_at_once(self):
        # Omarchy's hyprsunset.conf sets the screen neutral at 07:00; with a later morning Sunshift sets its colour
        # right after, not minutes later.
        conf = sunshift.hyprsunset_conf()
        conf.parent.mkdir(parents=True)
        conf.write_text('profile {\n    time = 7:00\n    identity = true\n}\n')
        start = self.local(2026, 6, 1, 6, 30)
        seven = self.local(2026, 6, 1, 7, 0) - start
        record = self.live(start, morning='08:00', happen=[(seven, lambda: self.screen.update(temperature=6000, identity=True), None)])
        again = [when for when, kelvin in self.sent(record, after=seven) if kelvin == 4000]
        self.assertTrue(again)
        self.assertLess(again[0] - seven, sunshift.REASSERT_AFTER_PROFILE)

    def test_a_refresh_is_handled_at_once(self):
        night = self.local(2026, 6, 1, 23, 30)

        def key():
            # Omarchy's night-light key: its script sets 6500 K over the warm screen, then says `refresh`.
            self.screen.update(temperature=6500)
            sunshift.atomic_json(sunshift.RUNTIME / sunshift.TOGGLE_REQUEST, {})
        record = self.live(night, seconds=600, happen=[(100, key, 'files')])
        self.assertTrue(sunshift.paused(sunshift.read_pause(), night + 101))
        self.assertIn((100, 6500), self.sent(record))
        self.doCleanups()
        self.setUp()
        # A refresh that finds Sunshift's own colour is no key press, but the colour is set again at once all the same.
        record = self.live(night, seconds=600, happen=[(100, lambda: sunshift.atomic_json(
            sunshift.RUNTIME / sunshift.TOGGLE_REQUEST, {}), 'files')])
        self.assertFalse(sunshift.paused(sunshift.read_pause(), night + 101))
        self.assertIn((100, 4000), self.sent(record))

    def test_the_end_of_a_pause_or_profile_is_kept_to_the_second(self):
        night = self.local(2026, 6, 1, 23, 30)
        for name, begin in (('pause', lambda: sunshift.pause_action('pause', 30)),
                            ('hold', lambda: sunshift.hold_action(3000, 30))):
            with self.subTest(name):
                record = self.live(night, happen=[(0, begin, None)])
                self.assertIn(1800, [w + s for w, s in record.wakeups])
                self.assertEqual(self.sent(record, after=1800)[0][0], 1800)
                self.assertEqual(self.screen['temperature'], 4000)
                self.doCleanups()
                self.setUp()

    def test_wifi_location_is_tried_again_after_a_failure(self):
        # Sun times go by the place's clock, so the night is Zurich's, whatever this computer's time zone: on a computer
        # east or west of it, 23:30 by its own clock fell into Zurich's evening or morning fade, whose extra rounds
        # moved the lookups (wartbarkeit-1, found by running the tests under other time zones).
        record = self.live(at('Europe/Zurich', 2026, 6, 1, 23, 30), mode='solar', location=ZURICH, auto_locate=True)
        lookups = [when for when, args in record.programs if 'relocate' in args]
        self.assertEqual(lookups, [0, 905, 1810, 2715])  # its end wakes the daemon; again RELOCATE_RETRY later
        self.assertLessEqual(len(record.wakeups), 3600 // sunshift.REASSERT_EVERY + 2 * len(lookups) + 2)

    def test_sun_times_chosen_again_look_the_place_up_at_once(self):
        # Final review of 2.1: the panel says the place is looked up again once sun times are chosen, but the daemon
        # waited 12 hours after the last lookup that found it. Back from fixed times, it looks the place up in that
        # round; a start of the daemon itself keeps the usual 12 hours.
        start = at('Europe/Zurich', 2026, 6, 1, 23, 30)
        for mode, switch in (('manual', [(100, lambda: sunshift.set_config(dict(mode='solar')), 'files')]), ('solar', [])):
            with self.subTest(mode=mode):
                sunshift.STATE.mkdir(parents=True, exist_ok=True)
                sunshift.atomic_json(sunshift.STATE / 'locate.json', dict(time=start - 3600, error=None))
                record = self.live(start, seconds=600, happen=switch, mode=mode, location=ZURICH, auto_locate=True)
                lookups = [when for when, args in record.programs if 'relocate' in args]
                self.assertEqual(lookups, [100] if switch else [])
                self.doCleanups()
                self.setUp()

    def test_the_wifi_lookup_starts_through_run_py_so_no_bytecode_lands_in_the_plugin_folder(self):
        # Codex on 2.0, F-008: the child ran sunshift.py directly, with no pycache prefix, so __pycache__ could appear in
        # the plugin's folder. run.py sets the prefix, as for every other start.
        record = self.live(at('Europe/Zurich', 2026, 6, 1, 23, 30), mode='solar', location=ZURICH, auto_locate=True)
        argv = [args for _, args in record.programs if 'relocate' in args][0]
        self.assertEqual(argv[1:], ['-P', str(Path(sunshift.__file__).resolve().with_name('run.py')), 'relocate', '--parent', str(os.getpid())])

    def test_a_new_version_on_disk_restarts_the_daemon_without_resetting_the_screen(self):
        def update():
            (self.tmp / 'share/VERSION').write_text('2.0.1\n')
        with self.assertRaises(SystemExit) as ended:
            self.live(self.local(2026, 6, 1, 23, 30), happen=[(100, update, 'version')])
        self.assertEqual(ended.exception.code, sunshift.UPDATED)
        self.assertEqual(self.screen, dict(temperature=4000, identity=False, gamma=100))  # left as it was
        self.assertLessEqual(self.clock[0] - self.local(2026, 6, 1, 23, 30), 100 + sunshift.SETTLE + 1)
        self.assertNotIn('stopped', sunshift.read_json(sunshift.RUNTIME / 'status.json', {}))

    def test_an_update_rolled_back_in_time_changes_nothing(self):
        # omarchy plugin update puts the old version back when the new one fails its check.
        share = self.tmp / 'share'
        record = self.live(self.local(2026, 6, 1, 23, 30), seconds=600,
                           happen=[(100, lambda: (share / 'VERSION').write_text('2.0.1\n'), 'version'),
                                   (101, lambda: (share / 'VERSION').write_text('2.0.0\n'), 'version')])
        self.assertEqual(self.screen['temperature'], 4000)
        self.assertFalse(record.writes[1:])


class Snapshot(TempCase):
    def test_an_old_status_counts_while_the_daemon_holds_its_lock(self):
        # Gate N3: the status is written only when it changes; whether the daemon runs is its lock's to say.
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(temperature=4000, error=None, updated=time.time() - 7200))
        self.assertEqual(sunshift.snapshot()['error'], sunshift.NOT_RUNNING)
        with sunshift.open_lock(sunshift.STATE / 'daemon.lock') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(sunshift.snapshot(), dict(temperature=4000, error=None, updated=mock.ANY))
            # The night-light key then asks the running daemon, instead of starting Sunshift.
            self.assertEqual(sunshift.nightlight_refresh(), dict(start=False))
            self.assertTrue((sunshift.RUNTIME / sunshift.TOGGLE_REQUEST).exists())


class Robustness(TempCase):
    CLI = [sys.executable, str(ROOT / 'share/sunshift.py')]

    def test_an_empty_runtime_variable_is_no_folder_of_its_own(self):
        # Neon on 1.9.2 (F-009): XDG_RUNTIME_DIR="" made Hyprland's socket a path below the folder Sunshift runs in.
        self.env(XDG_RUNTIME_DIR='', HYPRLAND_INSTANCE_SIGNATURE='x')
        with mock.patch.object(sunshift.socket, 'socket') as made:
            sunshift.hyprland_events()
        made.return_value.connect.assert_called_once_with(f'/run/user/{os.getuid()}/hypr/x/.socket2.sock')

    def test_the_last_status_cannot_fail_the_shutdown(self):
        # Neon on 1.9.2 (F-009): the status written when the daemon ends was the one write without a guard.
        end = inspect.getsource(loop.Loop.end)
        self.assertIn("with contextlib.suppress(OSError):\n                    S.atomic_json(S.RUNTIME / 'status.json', dict(updated=S.time.time(), stopped=True, error=None if reset else NOT_NEUTRAL))", end)

    def cli(self, *args):
        env = os.environ | dict(XDG_CONFIG_HOME=str(self.tmp / 'xc'), XDG_STATE_HOME=str(self.tmp / 'xs'), HOME=str(self.tmp))
        return subprocess.run([*self.CLI, *args], env=env, capture_output=True, text=True, cwd=self.tmp)

    def test_a_pause_command_that_cannot_write_says_so_in_one_line(self):
        # robustheit-2: the pause commands caught ValueError only, so a full disk or a folder that cannot be written
        # ended them with a traceback; profile and hold said one line.
        real = sunshift.atomic_json

        def full(path, data, *read):
            if path.name == 'pause.json':
                raise OSError(28, 'No space left on device')
            real(path, data, *read)
        self.patch(sunshift, 'atomic_json', full)
        for words in (('pause', '10'), ('resume',), ('toggle',), ('evening',), ('tomorrow',)):
            with self.subTest(words=words):
                code, _ = self.main(*words)
                self.assertEqual(code, 'sunshift: [Errno 28] No space left on device')
        self.assertFalse((sunshift.STATE / 'pause.json').exists())

    def test_a_pause_that_is_saved_is_not_reported_as_failed(self):
        # robustheit-2: the pause was written, then ending the preview failed (a runtime folder that cannot be
        # written), and the command reported an error for a pause that counted.
        def locked(asked=None):
            raise PermissionError(13, 'Permission denied')
        self.patch(sunshift, 'end_preview', locked)
        now = time.time()
        self.assertEqual(self.main('pause', '10'), (0, ''))
        self.assertGreater(sunshift.read_pause()['until'], now + 500)
        self.assertTrue(sunshift.paused(sunshift.read_pause(), now))
        self.assertEqual(self.main('resume'), (0, ''))
        self.assertFalse(sunshift.paused(sunshift.read_pause(), now))
        sunshift.pause_action('evening')
        self.assertEqual(sunshift.read_pause().get('mode'), 'evening')

    def test_a_preview_file_that_is_a_folder_does_not_fail_a_pause(self):
        # The same with the real function: preview-ended.json as a folder cannot be replaced.
        (sunshift.RUNTIME / sunshift.PREVIEW_ENDED).mkdir(parents=True)
        now = time.time()
        self.assertEqual(self.main('pause', '10'), (0, ''))
        self.assertTrue(sunshift.paused(sunshift.read_pause(), now))

    # robustheit-3: JSON nested too deeply raises RecursionError, which is no ValueError: it passed every reader, the
    # panel answered "Unexpected answer (RecursionError)" without naming a file, and the service took it for a
    # colour control that does not answer. Such a file counts as damaged, like any other that is no JSON.
    DEEP = '[' * 200000

    def test_settings_nested_too_deeply_are_named_like_any_broken_file(self):
        sunshift.CONFIG.mkdir(parents=True)
        (sunshift.CONFIG / 'config.json').write_text(self.DEEP)
        with self.assertRaisesRegex(ValueError, r'^config\.json is not valid JSON \(nested too deeply\)\. Fix or remove .*config\.json first\.$'):
            sunshift.read_config()
        with self.assertRaises(sunshift.BrokenSettings):
            sunshift.read_round(time.time())
        data = sunshift.panel_data()
        self.assertEqual((data['config_unreadable'], data['consent_unknown']), (True, True))
        code, said = self.main('app', 'list')
        self.assertTrue(str(code).startswith('sunshift: config.json is not valid JSON (nested too deeply)'), (code, said))

    def test_settings_nested_too_deeply_are_named_in_german_throughout(self):
        # Review of P3: the reason is the program's own wording, and it stayed English inside the German sentence.
        sunshift.CONFIG.mkdir(parents=True)
        path = sunshift.CONFIG / 'config.json'
        path.write_text(self.DEEP)
        with self.assertRaises(ValueError) as raised:
            sunshift.read_config()
        self.assertEqual(sunshift.localize(str(raised.exception), lang='de'),
                         f'config.json ist kein gültiges JSON (zu tief verschachtelt). Korrigiere oder entferne zuerst {path}.')
        # A reason from the JSON reader itself stays as that reader words it.
        path.write_text('{')
        with self.assertRaises(ValueError) as raised:
            sunshift.read_config()
        self.assertRegex(sunshift.localize(str(raised.exception), lang='de'),
                         r'^config\.json ist kein gültiges JSON \(Expecting .*\)\. Korrigiere oder entferne zuerst ')

    def test_state_files_nested_too_deeply_count_as_damaged(self):
        sunshift.STATE.mkdir(parents=True)
        for name in ('pause.json', 'profile.json', 'status.json', 'locate.json', sunshift.LATE_BRIGHTNESS):
            (sunshift.STATE / name).write_text(self.DEEP)
            self.assertEqual(sunshift.read_json(sunshift.STATE / name, dict(default=True)), dict(default=True), name)
        self.assertEqual(sunshift.read_pause(), {})
        self.assertEqual(sunshift.profile_problem(), sunshift.PROFILE_DAMAGED)
        self.assertIsNone(sunshift.active_profile(time.time()))
        self.assertEqual(sunshift.panel_data()['paused'], False)
        self.assertEqual(self.main('pause', '10'), (0, ''))  # the pause replaces the file
        self.assertTrue(sunshift.paused(sunshift.read_pause(), time.time()))
        self.assertEqual(self.main('resume'), (0, ''))

    def test_empty_xdg_variables_mean_the_default(self):
        # DeepSeek R-003
        code = 'import sys; sys.path.insert(0, sys.argv[1]); import sunshift; print(sunshift.CONFIG); print(sunshift.STATE)'
        env = os.environ | dict(XDG_CONFIG_HOME='', XDG_STATE_HOME='', HOME=str(self.tmp))
        done = subprocess.run([sys.executable, '-c', code, str(ROOT / 'share')], env=env, capture_output=True, text=True)
        self.assertEqual(done.stdout.split('\n')[:2], [str(self.tmp / '.config/sunshift'), str(self.tmp / '.local/state/sunshift')],
                         done.stderr)

    def test_a_linked_settings_file_stays_linked(self):
        # DeepSeek R-004: dotfiles setups link config.json; a save must write through the link.
        target = self.tmp / 'dotfiles/sunshift.json'
        sunshift.atomic_json(target, config(night=3000))
        link = sunshift.CONFIG / 'config.json'
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        sunshift.set_config(dict(day=6000))
        self.assertTrue(link.is_symlink())
        self.assertEqual(json.loads(target.read_text())['day'], 6000)

    def test_a_syntax_error_in_the_settings_is_reported_not_overwritten(self):
        # Fable R-006
        path = sunshift.CONFIG / 'config.json'
        path.parent.mkdir(parents=True)
        broken = '{"night": 3000,, "mode": "manual"}'
        path.write_text(broken)
        for call in (sunshift.load_config, lambda: sunshift.set_config(dict(day=6400)), lambda: sunshift.step_brightness('down'),
                     lambda: sunshift.remove_app('mpv')):
            with self.assertRaises(ValueError) as caught:
                call()
            self.assertIn('config.json', str(caught.exception))
        with mock.patch.object(sunshift, 'front_info', lambda: ('mpv', 0)), self.assertRaises(ValueError):
            sunshift.add_front_app()
        self.assertEqual(path.read_text(), broken)
        sunshift.atomic_json(sunshift.STATE / 'status.json', dict(updated=time.time(), error=None))
        data = sunshift.panel_data()
        self.assertIn('config.json', data['error'])
        # UX K1: the panel must not take the defaults for a first start, nor suggest a place over the user's.
        self.assertTrue(data['config_unreadable'])
        self.assertIsNone(data['suggestion'])
        path.unlink()  # no file at all is the first start: the defaults
        self.assertFalse(sunshift.panel_data()['config_unreadable'])
        self.assertEqual(sunshift.load_config(), sunshift.DEFAULT)

    def test_odd_web_answers_give_a_clean_error(self):
        # Fable R-011
        import http.client
        for error in (KeyError(('AT', float('nan'), 16.3)), http.client.BadStatusLine('x'), http.client.IncompleteRead(b'')):
            def work():
                raise error
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                sunshift.answer(work)
            shown = json.loads(out.getvalue())
            self.assertIs(shown['ok'], False)
            self.assertTrue(shown['error'])

    def test_a_last_wifi_lookup_with_a_number_json_cannot_hold_leaves_the_panel_readable(self):
        # External review of 2.1, F-012: a time of 1e400 (read as infinity) or NaN in locate.json went out as
        # Infinity or NaN, which the panel's JSON.parse refuses, and the whole panel stayed empty.
        def strict(word):
            raise ValueError(f'{word} is not JSON')
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        # CodeRabbit on the fix: a whole number too big for a float (positive or negative) made isfinite raise.
        for text in ('{"time": 1e400, "error": null}', '{"time": NaN, "error": 5}', '{"time": -Infinity}',
                     '{"time": "noon", "error": "No Wi-Fi"}', '{"time": 1' + '0' * 400 + '}', '{"time": -1' + '0' * 400 + '}'):
            with self.subTest(text=text):
                (sunshift.STATE / 'locate.json').write_text(text)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    sunshift.answer(sunshift.panel_data)
                shown = json.loads(out.getvalue(), parse_constant=strict)
                self.assertIs(shown['ok'], True)
                self.assertEqual(shown['located'], {})
        (sunshift.STATE / 'locate.json').write_text('{"time": 1780000000, "error": 5, "other": [1]}')
        self.assertEqual(sunshift.panel_data()['located'], dict(time=1780000000, error=None))
        # Whatever else a command answers with, a number JSON cannot hold never reaches the panel.
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            sunshift.answer(lambda: dict(value=float('inf')))
        self.assertIs(json.loads(out.getvalue(), parse_constant=strict)['ok'], False)

    def test_a_last_wifi_lookup_at_a_time_no_clock_can_show_is_left_out(self):
        # Independent grading of 2.1: a finite but absurd time (1e29 seconds) passed, the panel's Date could not
        # hold it, and the note read "Last found ." with no time. Only a time a clock can show goes to the panel.
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        for time_ in (1e29, 8.64e12 + 1, -1, -1e29):
            with self.subTest(time=time_):
                (sunshift.STATE / 'locate.json').write_text(json.dumps(dict(time=time_, error=None)))
                self.assertEqual(sunshift.panel_data()['located'], {})
        for time_ in (0, 1780000000, 1780000000.5, 8.64e12):
            with self.subTest(time=time_):
                (sunshift.STATE / 'locate.json').write_text(json.dumps(dict(time=time_, error=None)))
                self.assertEqual(sunshift.panel_data()['located'], dict(time=time_, error=None))

    def test_commands_that_fail_exit_non_zero(self):
        # Carbon F-018: the answer is still the JSON the panel reads; the exit code is for scripts.
        done = self.cli('set', '{"night": 9999}')
        self.assertNotEqual(done.returncode, 0)
        self.assertIs(json.loads(done.stdout)['ok'], False)
        done = self.cli('set', '{"day": 6400}')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIs(json.loads(done.stdout)['ok'], True)

    def test_a_pause_has_an_upper_limit(self):
        # Fable R-014
        for minutes_ in (10 ** 11, 7 * 24 * 60 + 1):
            with self.assertRaises(ValueError):
                sunshift.pause_action('pause', minutes_)
        sunshift.pause_action('pause', 7 * 24 * 60)
        with self.assertRaises(ValueError):
            sunshift.pause_action('extend', 60)
        self.assertNotEqual(self.cli('pause', '--minutes', '100000000000').returncode, 0)

    def main(self, *args):
        """Run the command line in this process: its exit code (0 without one) and what it printed as an error."""
        with mock.patch.object(sys, 'argv', ['sunshift', *args]), contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                sunshift.main()
            except SystemExit as exit_:
                return exit_.code, err.getvalue() or str(exit_.code)
        return 0, err.getvalue()

    def test_minutes_after_the_pause_command_count(self):
        # D-2 (29.11.): 'sunshift pause 30' paused for an hour without a word, 'extend 15' extended by one.
        self.assertEqual(self.main('pause', '30'), (0, ''))
        self.assertAlmostEqual(sunshift.read_pause()['until'] - time.time(), 30 * 60, delta=5)
        before = sunshift.read_pause()['until']
        self.assertEqual(self.main('extend', '15'), (0, ''))
        self.assertAlmostEqual(sunshift.read_pause()['until'] - before, 15 * 60, delta=1)
        self.assertEqual(self.main('pause', '0'), (0, ''))
        self.assertEqual(sunshift.read_pause()['until'], -1)
        self.assertEqual(self.main('pause', '--minutes', '20'), (0, ''))  # as the panel calls it
        self.assertAlmostEqual(sunshift.read_pause()['until'] - time.time(), 20 * 60, delta=5)

    def test_a_value_the_pause_commands_cannot_use_is_an_error(self):
        # D-2 (29.11.): anything else after them was passed over, with exit code 0.
        sunshift.pause_action('pause', 10)
        before = (sunshift.STATE / 'pause.json').read_text()
        for args in (('pause', 'x'), ('pause', '1.5'), ('pause', '-5'), ('pause', '30', '40'), ('pause', '30', '--minutes', '5'),
                     ('pause', str(sunshift.MAX_PAUSE_MINUTES + 1)), ('pause', '9' * 5000), ('extend', 'abc'), ('extend', '0'),
                     ('resume', 'now'), ('toggle', 'x'), ('evening', '19:00'), ('tomorrow', 'x'), ('pause', '--minutes', '-1')):
            with self.subTest(args=' '.join(args)[:40]):
                code, said = self.main(*args)
                self.assertNotIn(code, (0, None))
                self.assertTrue(said.strip())
                self.assertEqual((sunshift.STATE / 'pause.json').read_text(), before)
        self.assertNotEqual(self.cli('resume', 'now').returncode, 0)  # the real command line too

    def test_an_unreadable_settings_file_is_an_error_naming_it(self):
        # D-3 (29.11.): a file that is there but cannot be read counted as the defaults, like a missing one.
        path = sunshift.CONFIG / 'config.json'
        path.mkdir(parents=True)  # unreadable as a file, also for root
        with self.assertRaises(ValueError) as caught:
            sunshift.load_config()
        self.assertIn(str(path), str(caught.exception))
        sunshift.atomic_json(sunshift.STATE / 'status.json', dict(updated=time.time(), error=None))
        self.assertIn(str(path), sunshift.panel_data()['error'])

    def test_a_settings_file_that_is_not_text_is_an_error_naming_it(self):
        # Antigravity F-006 (29.11.): bytes that are not UTF-8 gave Python's own message, without the file.
        path = sunshift.CONFIG / 'config.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'\xff\xfe{}')
        with self.assertRaises(ValueError) as caught:
            sunshift.load_config()
        self.assertIn(str(path), str(caught.exception))
        self.assertEqual(path.read_bytes(), b'\xff\xfe{}')

    @unittest.skipIf(os.geteuid() == 0, 'root reads a file without read permission')
    def test_an_unreadable_settings_file_is_not_overwritten(self):
        # D-3 (29.11.): the next change wrote the defaults plus the change over the user's own settings.
        path = sunshift.CONFIG / 'config.json'
        sunshift.atomic_json(path, config(evening='22:00', night=3000, pause_apps=['gimp']))
        saved = path.read_bytes()
        sunshift.atomic_json(sunshift.STATE / 'undim', dict(config=sunshift.config_stamp()))
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        self.patch(sunshift, 'wifi_location', lambda allowed=None: ZURICH)
        self.patch(solar, 'locate_wifi', lambda build=False, allowed=None: ZURICH)
        with mock.patch.object(sunshift, 'front_info', lambda: ('mpv', 0)):
            for call in (sunshift.load_config, lambda: sunshift.set_config(dict(brightness=80)),
                         lambda: sunshift.set_config(dict(auto_locate=True)), lambda: sunshift.step_brightness('down'),
                         sunshift.add_front_app, lambda: sunshift.remove_app('gimp')):
                with self.subTest(call=call), self.assertRaisesRegex(ValueError, re.escape(str(path))):
                    call()
        # Turning the screen up leaves such a file alone without an error of its own: the daemon's round reports it
        # as broken settings right after, with a pause kept (external review of 2.1, F-005).
        for call in (sunshift.undim, sunshift.undim_on_request):
            with self.subTest(call=call):
                call()
        with self.assertRaises(SystemExit):
            sunshift.relocate()
        path.chmod(0o600)
        self.assertEqual(path.read_bytes(), saved)

    def test_hyprsunset_errors_are_found_in_its_answer(self):
        # T-06 (29.11.): hyprctl says 'ok' by its exit code also when hyprsunset refused.
        fake = self.tmp / 'bin'
        fake.mkdir()
        (fake / 'hyprctl').write_text('#!/bin/bash\ncat "$(dirname "$0")/answer"\nexit "$(cat "$(dirname "$0")/code")"\n')
        (fake / 'hyprctl').chmod(0o755)
        self.env(PATH=self.path(fake))
        for answer, code, fails in (('6000', 0, False), ('invalid argument', 0, True), ('Error: no such screen', 0, True),
                                    ("couldn't connect", 0, True), ('unknown request', 0, True), ('', 1, True)):
            with self.subTest(answer=answer):
                (fake / 'answer').write_text(answer)
                (fake / 'code').write_text(str(code))
                if fails:
                    with self.assertRaisesRegex(RuntimeError, re.escape(answer) if answer else 'Cannot reach'):
                        sunshift.ipc('temperature')
                else:
                    self.assertEqual(sunshift.ipc('temperature'), answer)

    def quit_with(self, **stand_ins):
        """Quit with no daemon running, so the command itself sets the screens neutral."""
        with mock.patch.multiple(sunshift, daemon_runs=lambda: False, **stand_ins):
            return sunshift.quit_sunshift()

    def test_quit_leaves_the_stopped_state_even_if_the_daemon_was_dead(self):
        # Carbon F-013
        sunshift.atomic_json(sunshift.STATE / 'status.json', dict(temperature=4000, updated=time.time() - 500, error=None))
        self.assertEqual(sunshift.snapshot()['error'], 'Sunshift is not running.')
        self.quit_with(restart_colors=lambda: True, ipc=lambda *a: 'ok')
        self.assertEqual(sunshift.snapshot(), dict(stopped=True, error=None))
        self.assertTrue(sunshift.quit_marked())  # the bar's service does not start it again

    def test_quit_says_neutral_only_when_hyprsunset_confirmed_it(self):
        # F-008: "all screens neutral" showed even when hyprsunset did not come back.
        asked = []
        self.assertEqual(self.quit_with(restart_colors=lambda: True, ipc=lambda *a: asked.append(a) or '6500'), {})
        self.assertEqual(asked, [('temperature',), ('identity',), ('gamma', 100)])
        # The new hyprsunset may stand at a time of its own profile, which Omarchy's night light reads as switched on.
        asked.clear()
        self.quit_with(restart_colors=lambda: True, ipc=lambda *a: asked.append(a) or '4000')
        self.assertEqual(asked, [('temperature',), ('temperature', 6500), ('identity',), ('gamma', 100)])

        def unreachable(*_):
            raise RuntimeError('Cannot reach the color service.')
        for restarted, ipc in ((False, lambda *a: 'ok'), (True, unreachable)):
            with self.subTest(restarted=restarted), \
                    self.assertRaisesRegex(ValueError, r'^Sunshift stopped, but the screen colours could not be reset\.'):
                self.quit_with(restart_colors=lambda restarted=restarted: restarted, ipc=ipc)
            # Stopped all the same, and the status keeps saying the colours were not reset (review of 1.9.2, F-009).
            self.assertEqual(sunshift.snapshot(), dict(stopped=True, error=sunshift.NOT_NEUTRAL))
            self.assertEqual(sunshift.status_text(sunshift.snapshot()), 'Off · ' + sunshift.NOT_NEUTRAL)
        self.assertEqual(sunshift.status_text(dict(stopped=True, error=None)), 'Off · all screens neutral')

    def test_quit_takes_the_daemons_word_for_the_screens(self):
        # The daemon ends for the mark, sets the screens neutral itself and says in its last status how that went.
        for error in (None, sunshift.NOT_NEUTRAL):
            with self.subTest(error=error):
                (sunshift.RUNTIME / sunshift.QUIT).unlink(missing_ok=True)
                answers = iter([True, True, False])

                def runs(error=error):
                    alive = next(answers)
                    if not alive:
                        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=time.time() + 1, stopped=True, error=error))
                    return alive
                self.patch(sunshift, 'time', types.SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=lambda _: None))
                with mock.patch.multiple(sunshift, daemon_runs=runs, restart_colors=mock.DEFAULT, ipc=mock.DEFAULT) as used:
                    if error:
                        with self.assertRaisesRegex(ValueError, 'omarchy-restart-hyprsunset'):
                            sunshift.quit_sunshift()
                    else:
                        self.assertEqual(sunshift.quit_sunshift(), {})
                used['restart_colors'].assert_not_called()  # the daemon did it
                used['ipc'].assert_not_called()

    def test_quit_that_is_not_obeyed_leaves_no_mark(self):
        # Left behind, the mark would keep Sunshift off after the next start of the bar with nothing said.
        clock = itertools.count()
        self.patch(sunshift, 'time', types.SimpleNamespace(time=time.time, monotonic=lambda: next(clock), sleep=lambda _: None))
        with mock.patch.object(sunshift, 'daemon_runs', return_value=True), \
                self.assertRaisesRegex(ValueError, 'did not stop in time'):
            sunshift.quit_sunshift()
        self.assertFalse(sunshift.quit_marked())

    def test_daemon_runs_reads_the_lock(self):
        self.assertIs(sunshift.daemon_runs(), False)
        sunshift.STATE.mkdir(parents=True, exist_ok=True)
        with sunshift.open_lock(sunshift.STATE / 'daemon.lock') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIs(sunshift.daemon_runs(), True)
        self.assertIs(sunshift.daemon_runs(), False)

    def hyprsunset(self, pgrep, pkill='exit 0', launcher='exit 0'):
        """Stand-ins for the programs that look for, end and start hyprsunset; each call is noted."""
        fake = self.tmp / 'sunset'
        fake.mkdir(exist_ok=True)
        for name, body in (('pgrep', pgrep), ('pkill', pkill), ('uwsm-app', launcher)):
            (fake / name).write_text(f'#!/bin/bash\necho "{name} $*" >> "{self.tmp}/sunset-calls"\n{body}\n')
            (fake / name).chmod(0o755)
        (self.tmp / 'sunset-calls').write_text('')
        self.env(PATH=self.path(fake))
        def calls():
            for process in sunshift._started:  # the launcher is not waited for by the program itself
                process.wait()
            return (self.tmp / 'sunset-calls').read_text().splitlines()
        self.addCleanup(calls)
        return calls

    def test_restart_colors_ends_hyprsunset_before_it_starts_a_new_one(self):
        # Without systemd: pkill, wait until it is gone, then start it the way Omarchy does.
        gone = self.tmp / 'gone'
        calls = self.hyprsunset(f'[[ ! -e {gone} ]]', f'touch {gone}', f'rm {gone}')
        with mock.patch.object(sunshift, 'ipc', return_value='6000'):
            self.assertTrue(sunshift.restart_colors())
        uid = os.getuid()
        self.assertEqual(calls()[0], f'pkill -x -u {uid} hyprsunset')
        self.assertEqual(calls()[-1], 'uwsm-app -- hyprsunset')
        self.assertEqual(set(calls()[1:-1]), {f'pgrep -x -u {uid} hyprsunset'})

    def test_restart_colors_reports_a_failed_restart(self):
        clock = itertools.count()
        self.patch(sunshift, 'time', types.SimpleNamespace(time=time.time, monotonic=lambda: next(clock), sleep=lambda _: None))
        # It does not end: no second one is started beside it.
        calls = self.hyprsunset('exit 0')
        self.assertFalse(sunshift.restart_colors())
        self.assertNotIn('uwsm-app -- hyprsunset', calls())
        # It ended, but the new one never answers.
        calls = self.hyprsunset('exit 1')
        with mock.patch.object(sunshift, 'ipc', side_effect=RuntimeError('Cannot reach the color service.')):
            self.assertFalse(sunshift.restart_colors())
        self.assertIn('uwsm-app -- hyprsunset', calls())

    def test_hyprsunset_is_started_only_when_none_runs(self):
        # Omarchy starts hyprsunset on demand, not at login: Sunshift starts one when none is there.
        calls = self.hyprsunset('exit 0')
        with mock.patch.object(sunshift, 'ipc', return_value='6000'):
            self.assertTrue(sunshift.ensure_hyprsunset())
        self.assertEqual(calls(), [])  # it answers: nothing is looked up or started
        answers = iter([RuntimeError('Cannot reach the color service.'), '6000'])

        def ipc(*_):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer
        with mock.patch.object(sunshift, 'ipc', side_effect=ipc):
            self.assertTrue(sunshift.ensure_hyprsunset())
        self.assertEqual(len(calls()), 1)  # one runs and was still starting: no second one beside it
        calls = self.hyprsunset('exit 1')
        answers = iter([RuntimeError('Cannot reach the color service.'), '6000'])
        with mock.patch.object(sunshift, 'ipc', side_effect=ipc):
            self.assertTrue(sunshift.ensure_hyprsunset())
        self.assertEqual(calls()[-1], 'uwsm-app -- hyprsunset')

    def test_the_night_light_key_is_told_from_a_question(self):
        # Omarchy's key sets 4000 K or 6500 K itself and then says `refresh`: the screen shows a colour Sunshift
        # did not set. A refresh that finds Sunshift's own colour is no key.
        self.assertTrue(sunshift.key_pressed(6500, 3400, None))   # warm evening, key: neutral
        self.assertTrue(sunshift.key_pressed(4000, 6500, None))   # paused or day, key: warm
        self.assertFalse(sunshift.key_pressed(3400, 3400, None))  # a question
        self.assertFalse(sunshift.key_pressed(None, 3400, None))  # hyprsunset does not say
        self.assertFalse(sunshift.key_pressed(4000, None, None))  # nothing set yet
        # The key's colour was overwritten by a regular send just before its refresh arrived.
        self.assertTrue(sunshift.key_pressed(3400, 3400, 1.5))
        self.assertFalse(sunshift.key_pressed(3400, 3400, sunshift.KEY_WINDOW + 1))

    def test_refresh_asks_the_daemon_or_says_start(self):
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(temperature=4000, updated=time.time(), error=None))
        self.assertEqual(sunshift.nightlight_refresh(), dict(start=False))
        self.assertTrue((sunshift.RUNTIME / sunshift.TOGGLE_REQUEST).exists())
        (sunshift.RUNTIME / sunshift.TOGGLE_REQUEST).unlink()
        # Off: the key starts Sunshift again when it turned the night light on, not when it turned it off.
        for state in (dict(updated=time.time(), stopped=True, error=None), dict(updated=time.time() - 500, error=None)):
            sunshift.atomic_json(sunshift.RUNTIME / 'status.json', state)
            for seen, start in (('4000', True), ('6500', False), ('', False)):
                with self.subTest(state=state, seen=seen), mock.patch.object(sunshift, 'ipc', return_value=seen):
                    self.assertEqual(sunshift.nightlight_refresh(), dict(start=start))
            self.assertFalse((sunshift.RUNTIME / sunshift.TOGGLE_REQUEST).exists())

    def test_hyprsunsets_own_profile_times_are_read(self):
        text = 'max-gamma = 150\nprofile {\n    time = 07:00\n    identity = true\n}\nprofile {\n  time=20:30 # evening\n}\n# time = 03:00\ntime = 25:00\n'
        self.assertEqual(sunshift.profile_times(text), [420, 1230])
        self.assertEqual(sunshift.profile_times(''), [])
        at = lambda clock: time.mktime(time.strptime('2026-12-10 ' + clock, '%Y-%m-%d %H:%M:%S'))  # noqa: E731
        self.assertTrue(sunshift.after_profile_time([420], at('07:00:00')))
        self.assertTrue(sunshift.after_profile_time([420], at('07:00:04')))
        self.assertFalse(sunshift.after_profile_time([420], at('07:00:05')))
        self.assertFalse(sunshift.after_profile_time([420], at('06:59:59')))
        self.assertFalse(sunshift.after_profile_time([], at('07:00:00')))
        self.assertEqual(sunshift.read_profile_times(), [])  # no file
        path = sunshift.hyprsunset_conf()
        path.parent.mkdir(parents=True)
        path.write_text(text)
        self.assertEqual(sunshift.read_profile_times(), [420, 1230])

    def command(self, *words):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['sunshift', *words]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(io.StringIO()):
            try:
                sunshift.main()
            except SystemExit as done:
                return done.code, out.getvalue()
        return 0, out.getvalue()

    def test_commands_of_the_installed_program_are_gone_or_new(self):
        self.assertEqual(self.command('start')[0], 2)  # the bar's service starts Sunshift
        self.assertEqual(self.command('nightlight', 'status')[0], 2)
        self.assertEqual(self.command('keys', 'press')[0], 2)
        with mock.patch.object(sunshift, 'daemon') as daemon:
            self.command('daemon', '--resume', '--child')
            self.command('daemon')
        self.assertEqual(daemon.call_args_list, [mock.call(resume=True, child=True), mock.call(resume=False, child=False)])
        with mock.patch.object(sunshift, 'pause_action') as pause:
            # After Quit, `toggle` no longer starts anything itself: the bar's service does, before it runs this.
            sunshift.atomic_json(sunshift.STATE / 'status.json', dict(updated=time.time() - 500, error=None))
            self.command('toggle')
        pause.assert_called_once()

    def test_a_changed_time_zone_is_noticed(self):
        # Fable R-002: the running daemon must call time.tzset() when the system zone changes.
        zones = self.tmp / 'zones'
        zones.mkdir()
        (zones / 'a').write_text('a')
        (zones / 'b').write_text('b')
        localtime = self.tmp / 'localtime'
        localtime.symlink_to(zones / 'a')
        self.patch(sunshift, 'LOCALTIME', localtime)
        with mock.patch.object(sunshift.time, 'tzset') as tzset:
            known = sunshift.notice_zone_change(None)
            self.assertEqual(sunshift.notice_zone_change(known), known)
            tzset.assert_not_called()
            localtime.unlink()
            localtime.symlink_to(zones / 'b')
            self.assertNotEqual(sunshift.notice_zone_change(known), known)
            tzset.assert_called_once()

    def test_status_is_written_only_when_it_changes(self):
        # Gate N3: no heartbeat any more. Whether the daemon runs is told by its lock and its process.
        status = dict(temperature=4000, error=None)
        self.assertTrue(sunshift.status_due(None, status))
        self.assertFalse(sunshift.status_due(status, dict(status)))
        self.assertTrue(sunshift.status_due(status, status | dict(temperature=3999)))
        # opencode review 15.12., F-204: a status file that is gone is written again, whatever it said.
        self.assertTrue(sunshift.status_due(status, dict(status), True))
        self.assertFalse(sunshift.status_due(status, dict(status), False))


    def test_small_colour_steps_wait_during_a_slow_fade(self):
        # Fable R-008: one hyprctl call per Kelvin in a scheduled fade. Quick changes are exact; the goal of a slow
        # fade comes with the reassertion every 10 seconds (D-1, 29.11.).
        self.assertFalse(sunshift.send_temperature(5000, 5001, False))
        self.assertTrue(sunshift.send_temperature(5000, 5004, False))
        self.assertFalse(sunshift.send_temperature(4001, 4000, False))
        self.assertTrue(sunshift.send_temperature(5000, 5001, True))
        self.assertFalse(sunshift.send_temperature(5000, 5000, True))
        self.assertTrue(sunshift.send_temperature(None, 5000, False))

    def test_a_scheduled_fade_calls_hyprctl_about_every_fourth_kelvin(self):
        # D-1 (29.11.): the goal moves with the fade and the colour catches up with it every second, so "always send
        # the goal" sent every Kelvin. A 60-minute fade from 6500 to 4000 K, one round a second, as in the daemon.
        c = config(morning='07:00', evening='20:00', transition=60, day=6500, night=4000)
        start = dt.datetime(2026, 3, 3, 19, 59).timestamp()
        current, sent, last_sent, sends, apart = 6500., None, float('-inf'), 0, 0
        for second in range(62 * 60):
            goal = sunshift.schedule_temperature(c, start + second)
            current = sunshift.ramp(current, goal, 1)
            value = round(current)
            if second - last_sent >= 10 or sunshift.send_temperature(sent, value, False):
                sends, sent, last_sent = sends + 1, value, second
            apart = max(apart, abs(value - sent))
        self.assertLess(sends, .3 * (6500 - 4000))  # every Kelvin was about 2500 calls
        self.assertLessEqual(apart, 3)  # imperceptible
        self.assertEqual(sent, 4000)  # the reassertion brings the exact goal

    def test_the_backlight_matters_only_with_something_to_undim(self):
        # Fewer sysfs reads: only a dimmed slider or a profile's own brightness can be ended by turning the screen up.
        noon = dt.datetime(2026, 6, 1, 12, 0).timestamp()
        self.assertFalse(sunshift.dimming_to_end(config(), None, noon))
        self.assertTrue(sunshift.dimming_to_end(config(brightness=70), None, noon))
        self.assertTrue(sunshift.dimming_to_end(config(), dict(brightness=60), noon))
        self.assertFalse(sunshift.dimming_to_end(config(), dict(brightness=None), noon))
        # The late stage dims with the slider at 100 % too (Antigravity on 2.0, F-001), until the user sets Brightness.
        night = dt.datetime(2026, 6, 1, 23, 45).timestamp()
        late = config(morning='07:00', evening='20:00', transition=60, bedtime=True, bedtime_start='23:00',
                      bedtime_brightness=60)
        self.assertTrue(sunshift.dimming_to_end(late, None, night))
        self.assertTrue(sunshift.dimming_to_end(late, None, night, sunshift.schedule_events(late, night)))
        self.assertFalse(sunshift.dimming_to_end(late, None, noon))
        self.assertFalse(sunshift.dimming_to_end(late | dict(bedtime_brightness=100), None, night))
        sunshift.note_late_brightness(late, night)
        self.assertFalse(sunshift.dimming_to_end(late, None, night))


def running(**values):
    """A status as the daemon writes it, fresh: by day, following the schedule."""
    sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(
        updated=time.time(), temperature=6500, target=6500, paused=False, app=None, profile=None, phase='day', error=None,
        night=4000, day=6500, preview=None) | values)


class Preview(TempCase):
    """A colour shown for ten seconds after a slider moved (N5): by day the evening colour is not on the screen."""

    def setUp(self):
        super().setUp()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config())
        self.now = time.time()
        running()

    def test_shows_the_colour_for_ten_seconds(self):
        self.assertEqual(sunshift.preview_action(3000, now=self.now), dict(temperature=3000, until=self.now + 10))
        self.assertEqual(sunshift.active_preview(self.now + 9.9), dict(temperature=3000, until=self.now + 10))
        self.assertIsNone(sunshift.active_preview(self.now + 10))

    def test_ten_seconds_after_the_last_move(self):
        sunshift.preview_action(3000, now=self.now)
        sunshift.preview_action(3100, now=self.now + 6)
        self.assertEqual(sunshift.active_preview(self.now + 15)['temperature'], 3100)
        self.assertIsNone(sunshift.active_preview(self.now + 16))

    def test_a_clock_set_back_does_not_keep_it_for_long(self):
        # A wall clock stepped back an hour would otherwise show the colour for an hour and ten seconds.
        sunshift.atomic_json(sunshift.RUNTIME / 'preview.json', dict(temperature=3000, until=self.now + 3600))
        self.assertIsNone(sunshift.active_preview(self.now))

    def test_a_broken_file_is_no_preview(self):
        path = sunshift.RUNTIME / 'preview.json'
        for text in ('{', '[]', '{"temperature": 3000}', '{"temperature": "3000", "until": 1e12}',
                     json.dumps(dict(temperature=900, until=self.now + 5)), json.dumps(dict(temperature=True, until=self.now + 5)),
                     json.dumps(dict(temperature=3000, until='soon'))):
            with self.subTest(text=text):
                path.write_text(text)
                self.assertIsNone(sunshift.active_preview(self.now))

    def test_values_outside_the_sliders_are_refused(self):
        for value in (900, 999, 6600, '3000', True, 3000.5, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                sunshift.preview_action(value, now=self.now)
        self.assertFalse((sunshift.RUNTIME / 'preview.json').exists())
        sunshift.preview_action(1000, now=self.now)
        sunshift.preview_action(6500, now=self.now)
        sunshift.preview_action(3450, now=self.now)  # any Kelvin of the range, not only the sliders' steps

    def test_off_ends_it(self):
        sunshift.preview_action(3000, now=self.now)
        self.assertEqual(sunshift.preview_action('off', now=self.now), {})
        self.assertIsNone(sunshift.active_preview(self.now))
        self.assertEqual(sunshift.preview_action('off', now=self.now), {})  # nothing to end is no error

    def test_nothing_to_show_on_while_sunshift_is_off(self):
        for status in (dict(stopped=True, updated=time.time()), dict(updated=time.time() - 60, error=None), {}):
            with self.subTest(status=status):
                sunshift.atomic_json(sunshift.RUNTIME / 'status.json', status)
                with self.assertRaisesRegex(ValueError, 'not running'):
                    sunshift.preview_action(3000, now=self.now)
                self.assertFalse((sunshift.RUNTIME / 'preview.json').exists())

    def test_a_pause_profile_hold_or_key_ends_it(self):
        # Whatever the user does next decides what the screen shows; the preview does not linger over it.
        sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='hold', temperature=3300, until=-1))
        actions = dict(pause=lambda: sunshift.pause_action('pause', 30), resume=lambda: sunshift.pause_action('resume'),
                       toggle=lambda: sunshift.pause_action('toggle'), evening=lambda: sunshift.pause_action('evening'),
                       profile=lambda: sunshift.profile_action('reading'), profile_off=lambda: sunshift.profile_action('off'),
                       hold=lambda: sunshift.hold_action(3000, 60), hold_colour=lambda: sunshift.hold_colour(3200),
                       hold_extend=lambda: sunshift.hold_extend(5), hold_off=lambda: sunshift.hold_action(None))
        for name, action in actions.items():
            with self.subTest(name):
                if name.startswith('hold_'):
                    sunshift.hold_action(3000, 60)
                sunshift.preview_action(3000)
                action()
                self.assertIsNone(sunshift.active_preview(time.time()))

    def test_saving_a_setting_or_a_brightness_key_keeps_it(self):
        # The evening slider saves when it is let go: by day the colour stays in view for its ten seconds.
        sunshift.preview_action(3000)
        sunshift.set_config(dict(night=3000))
        sunshift.step_brightness('down')
        self.assertEqual(sunshift.active_preview(time.time())['temperature'], 3000)

    def test_quit_ends_it(self):
        self.patch(sunshift, 'restart_colors', lambda: True)
        self.patch(sunshift, 'ipc', lambda *args: '')
        sunshift.preview_action(3000)
        sunshift.quit_sunshift(patience=1)
        self.assertFalse((sunshift.RUNTIME / 'preview.json').exists())

    def test_a_preview_wakes_the_daemon(self):
        before = sunshift.watched_files()
        sunshift.preview_action(3000)
        self.assertNotEqual(sunshift.watched_files(), before)
        # With inotify the file's change itself wakes it (gate N3), not a look every second.
        self.assertIn(sunshift.PREVIEW, sunshift.watched_names()[str(sunshift.RUNTIME)])

    def test_every_file_it_polls_for_also_wakes_it_by_itself(self):
        # Without inotify the daemon compares watched_files(); with inotify only watched_names() wakes it. A file in
        # one list but not the other wakes it in one mode and is missed in the other.
        stamped = []
        self.patch(sunshift, 'file_stamp', lambda path: stamped.append(path))
        sunshift.watched_files()
        names = sunshift.watched_names()
        for path in stamped:
            with self.subTest(path.name):
                self.assertIn(path.name, names.get(str(path.parent), set()))

    def test_command(self):
        def command(*args):
            with mock.patch.object(sys, 'argv', ['sunshift', *args]), contextlib.redirect_stdout(io.StringIO()) as out, \
                    contextlib.redirect_stderr(io.StringIO()):
                try:
                    sunshift.main()
                    code = 0
                except SystemExit as done:
                    code = done.code
            return code, out.getvalue()
        code, out = command('preview', '3400')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['temperature'], 3400)
        self.assertEqual(sunshift.active_preview(time.time())['temperature'], 3400)
        self.assertEqual(command('preview', 'off')[0], 0)
        self.assertIsNone(sunshift.active_preview(time.time()))
        code, out = command('preview', '9000')
        self.assertEqual((code, json.loads(out)['ok']), (1, False))
        self.assertEqual(command('preview')[0], 2)
        self.assertEqual(command('preview', '3000', '4000')[0], 2)
        self.assertEqual(command('preview', '3000', '--minutes', '5')[0], 2)
        self.assertEqual(command('warmer', '--minutes', '5')[0], 2)


class EveningSteps(TempCase):
    """The wheel over the bar icon from the evening on: the evening colour 100 K warmer or cooler a step (N6)."""

    def setUp(self):
        super().setUp()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(night=4000, day=6000))
        running(phase='night')
        self.now = dt.datetime(2026, 6, 1, 23, 30).timestamp()  # at night: the evening colour

    def night(self):
        return sunshift.load_config()['night']

    def step(self, steps):
        return sunshift.night_step(steps, now=self.now)

    def test_warmer_and_cooler_in_steps_of_100_kelvin(self):
        self.assertEqual(self.step(1)['night'], 3900)
        self.assertEqual(self.step(3)['night'], 3600)
        self.assertEqual(self.step(-5)['night'], 4100)
        self.assertEqual(self.night(), 4100)
        answer = self.step(1)
        self.assertEqual((answer['step'], answer['kelvin'], answer['note']), ('evening', 4000, 'Evening colour 4000 K'))

    def test_kept_within_the_sliders_range_and_below_the_day(self):
        self.assertEqual(self.step(sunshift.MAX_NIGHT_STEPS)['night'], sunshift.HOLD['minimum'])
        self.assertEqual(self.step(1)['night'], sunshift.HOLD['minimum'])
        self.assertEqual(self.step(-sunshift.MAX_NIGHT_STEPS)['night'], 6000)  # the evening is never cooler than the day
        self.assertEqual(self.night(), 6000)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(night=4050, day=6500))
        self.assertEqual(self.step(-1)['night'], 4150)  # a value set by hand steps on from where it is

    def late(self, **changes):
        """The late stage from 22:00 with 2700 K; the wheel is turned at 23:30, when it has arrived."""
        settings = dict(night=4000, day=6000, morning='07:00', evening='20:00', bedtime=True, bedtime_start='22:00',
                        bedtime_night=2700) | changes
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(**settings))
        return sunshift.load_config()

    def test_in_the_late_stage_a_step_warmer_shows_no_cooler_colour(self):
        # zustand-2: the screen has the late colour (2700 K) then, and a step warmer showed the evening colour
        # (3900 K) for ten seconds: cooler by 1200 K, then back.
        c = self.late()
        self.assertEqual(sunshift.schedule_temperature(c, self.now), 2700)
        running(phase='night', temperature=2700, target=2700)
        answer = self.step(1)
        self.assertEqual((answer['step'], answer['kelvin'], answer['night'], answer['preview']), ('evening', 3900, 3900, True))
        self.assertEqual(self.night(), 3900)  # the evening colour is what the wheel changes, and the number it names
        self.assertEqual(sunshift.active_preview(self.now)['temperature'], 2700)  # what the screen has with it
        self.step(-3)  # cooler: the evening colour moves, the screen stays at the late colour
        self.assertEqual((self.night(), sunshift.active_preview(self.now)['temperature']), (4200, 2700))

    def test_an_evening_colour_below_the_late_colour_shows_as_it_is_set(self):
        # The late stage is never cooler than the evening colour, so there the wheel moves the screen.
        self.late(night=2600)
        running(phase='night', temperature=2600, target=2600)
        self.step(1)
        self.assertEqual((self.night(), sunshift.active_preview(self.now)['temperature']), (2500, 2500))

    def test_while_the_late_stage_fades_in_the_preview_is_the_schedules_colour(self):
        c = self.late()
        self.now = dt.datetime(2026, 6, 1, 22, 10).timestamp()
        before = sunshift.schedule_temperature(c, self.now)
        self.assertTrue(2700 < before < 4000)  # on the way from the evening colour to the late one
        running(phase='night', temperature=round(before), target=round(before))
        self.step(1)
        shown = sunshift.active_preview(self.now)['temperature']
        self.assertEqual(shown, round(sunshift.schedule_temperature(sunshift.load_config(), self.now)))
        self.assertLess(shown, before)  # warmer than the screen was
        self.assertGreater(shown, 2700)
        self.step(-2)
        self.assertGreater(sunshift.active_preview(self.now)['temperature'], before)  # and cooler when turned that way

    def test_in_the_late_stage_under_a_pause_or_a_profile_the_evening_colour_shows(self):
        # The schedule does not rule the screen then: the preview shows the colour that is being changed, as before.
        for name, begin in (('pause', lambda: sunshift.pause_action('pause', 30)),
                            ('app', lambda: running(phase='night', paused=True, app='mpv')),
                            ('profile', lambda: sunshift.profile_action('reading', self.now)),
                            ('hold', lambda: sunshift.hold_action(3000, 30, now=self.now))):
            with self.subTest(name), mock.patch.object(sunshift.time, 'time', return_value=self.now):
                self.late()
                running(phase='night')
                begin()
                self.step(1)
                self.assertEqual(sunshift.active_preview(self.now)['temperature'], 3900)
                sunshift.pause_action('resume')
                sunshift.profile_action('off', self.now)

    def test_at_night_the_screen_shows_it_at_once(self):
        # Left to the schedule, the screen fades to the new colour and trails behind the wheel.
        running(phase='night', temperature=4000, target=4000)
        answer = self.step(2)
        self.assertTrue(answer['preview'])
        self.assertEqual(sunshift.active_preview(self.now)['temperature'], 3800)
        self.assertEqual(self.night(), 3800)
        self.assertEqual(sunshift.read_json(sunshift.STATE / 'profile.json', {}), {})  # nothing held

    def test_from_the_evening_fade_on_and_in_the_morning_fade_it_is_the_evening_colour(self):
        for when in ((2026, 6, 1, 20, 0, 30), (2026, 6, 1, 20, 30), (2026, 6, 2, 3, 0), (2026, 6, 2, 7, 30),
                     (2026, 6, 2, 7, 59)):
            with self.subTest(when=when):
                self.now = dt.datetime(*when).timestamp()
                self.assertEqual(self.step(1)['step'], 'evening')
                self.assertEqual(sunshift.read_json(sunshift.STATE / 'profile.json', {}), {})

    def test_a_pause_an_app_or_a_profile_keeps_the_evening_colour_by_day_too(self):
        self.now = dt.datetime(2026, 6, 1, 12, 0).timestamp()
        cases = (('pause', lambda: sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1)), {}),
                 ('app', lambda: None, dict(app='mpv', paused=True)),
                 ('profile', lambda: sunshift.atomic_json(sunshift.STATE / 'profile.json',
                                                          dict(key='reading', until=self.now + 3600, started=self.now)), {}))
        for name, prepare, status in cases:
            with self.subTest(name):
                sunshift.atomic_json(sunshift.STATE / 'pause.json', {})
                sunshift.atomic_json(sunshift.STATE / 'profile.json', {})
                prepare()
                running(phase='day', **status)
                answer = self.step(1)
                self.assertEqual((answer['step'], answer['preview']), ('evening', True))
                self.assertNotEqual(sunshift.read_json(sunshift.STATE / 'profile.json', {}).get('key'), 'hold')

    def test_while_sunshift_is_off_it_is_only_saved(self):
        for when in ((2026, 6, 1, 12, 0), (2026, 6, 1, 23, 30)):  # by day too: no hold while it is off
            with self.subTest(when=when):
                self.now = dt.datetime(*when).timestamp()
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(night=4000, day=6000))
                sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(stopped=True, updated=time.time()))
                answer = self.step(1)
                self.assertEqual((answer['step'], answer['night'], answer['preview']), ('evening', 3900, False))
                self.assertFalse((sunshift.RUNTIME / 'preview.json').exists())
                self.assertFalse((sunshift.STATE / 'profile.json').exists())

    def test_steps_that_make_no_sense_are_refused(self):
        for steps in (0, sunshift.MAX_NIGHT_STEPS + 1, -sunshift.MAX_NIGHT_STEPS - 1, '1', True, 1.0):
            with self.subTest(steps=steps), self.assertRaises(ValueError):
                self.step(steps)
        self.assertEqual(self.night(), 4000)

    def test_a_broken_settings_file_is_not_overwritten(self):
        path = sunshift.CONFIG / 'config.json'
        path.write_text('{"night": 7000}')
        for when in ((2026, 6, 1, 12, 0), (2026, 6, 1, 23, 30)):
            with self.subTest(when=when), self.assertRaisesRegex(ValueError, 'night'):
                self.now = dt.datetime(*when).timestamp()
                self.step(1)
        self.assertEqual(path.read_text(), '{"night": 7000}')

    def command(self, *args):
        with mock.patch.object(sys, 'argv', ['sunshift', *args]), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()), mock.patch.object(sunshift.time, 'time', lambda: self.now):
            running(phase='night')
            try:
                sunshift.main()
                code = 0
            except SystemExit as done:
                code = done.code
        return code, out.getvalue()

    def test_command(self):
        code, out = self.command('warmer')
        self.assertEqual((code, json.loads(out)['night'], json.loads(out)['step']), (0, 3900, 'evening'))
        code, out = self.command('cooler', '3')
        self.assertEqual((code, json.loads(out)['night']), (0, 4200))
        self.assertEqual(self.command('warmer', 'x')[0], 2)
        code, out = self.command('cooler', '0')
        self.assertEqual((code, json.loads(out)['ok']), (1, False))
        self.assertEqual(self.night(), 4200)


class WheelByDay(TempCase):
    """The wheel over the bar icon by day: a colour of its own on the screen at once, held until the evening starts."""

    def setUp(self):
        super().setUp()
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(night=4000, day=6000))
        running(phase='day', day=6000)
        self.now = dt.datetime(2026, 6, 1, 12, 0).timestamp()
        self.evening = dt.datetime(2026, 6, 1, 20, 0).timestamp()

    def step(self, steps, now=None):
        return sunshift.night_step(steps, now=self.now if now is None else now)

    def held(self):
        return sunshift.read_json(sunshift.STATE / 'profile.json', {})

    def test_holds_a_warmer_colour_until_the_evening(self):
        answer = self.step(2)
        self.assertEqual((answer['step'], answer['kelvin'], answer['until'], answer['preview']), ('hold', 5800, self.evening, False))
        self.assertEqual(answer['note'], 'Holding 5800 K until the evening')
        state = self.held()
        self.assertEqual((state['key'], state['temperature'], state['mode'], state['until'], state['wheel']),
                         ('hold', 5800, 'evening', self.evening, True))
        self.assertEqual(sunshift.load_config()['night'], 4000)  # the evening colour stays
        self.assertFalse((sunshift.RUNTIME / 'preview.json').exists())  # held, not previewed
        # Then the schedule again, with its evening.
        self.assertEqual(sunshift.active_profile(self.evening - 1)['temperature'], 5800)
        self.assertIsNone(sunshift.active_profile(self.evening))

    def test_further_steps_change_the_held_colour_not_its_end(self):
        self.step(2)
        answer = self.step(3, now=self.now + 600)
        self.assertEqual((answer['kelvin'], answer['until']), (5500, self.evening))
        self.assertEqual((self.held()['temperature'], self.held()['started']), (5500, self.now))
        self.assertEqual(self.step(-1, now=self.now + 700)['kelvin'], 5600)

    def test_a_hold_from_the_panel_changes_its_colour_and_keeps_its_length(self):
        sunshift.hold_action(3000, 60, now=self.now)
        answer = self.step(-4, now=self.now + 60)  # cooler
        self.assertEqual((answer['step'], answer['kelvin'], answer['until']), ('hold', 3400, self.now + 3600))
        self.assertEqual(answer['note'], 'Holding 3400 K')
        self.assertNotIn('mode', self.held())
        self.assertNotIn('wheel', self.held())

    def test_back_at_the_day_colour_it_lets_go(self):
        self.step(2)
        self.assertEqual(self.step(-1)['step'], 'hold')
        answer = self.step(-1)
        self.assertEqual((answer['step'], answer['kelvin'], answer['note']), ('day', 6000, 'Back to your schedule'))
        self.assertEqual(self.held(), {})
        self.assertEqual(self.step(-3)['step'], 'day')  # cooler than the day: nothing to hold
        self.assertEqual(self.held(), {})
        sunshift.hold_action(5000, 0, now=self.now)  # also one from the panel, turned past the day colour
        self.assertEqual(self.step(-20)['step'], 'day')
        self.assertEqual(self.held(), {})

    def test_a_day_colour_between_the_steps_counts_as_the_step_above(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(night=4000, day=6450))
        self.assertEqual(self.step(1)['kelvin'], 6400)
        self.assertEqual(self.step(-1)['step'], 'day')

    def test_kept_within_the_holds_range(self):
        self.assertEqual(self.step(sunshift.MAX_NIGHT_STEPS)['kelvin'], sunshift.HOLD['minimum'])
        self.assertEqual(self.step(1)['kelvin'], sunshift.HOLD['minimum'])

    def test_only_once_the_morning_fade_is_over(self):
        for when, kind in (((2026, 6, 1, 7, 59, 59), 'evening'), ((2026, 6, 1, 8, 0, 1), 'hold'),
                           ((2026, 6, 1, 19, 59, 59), 'hold'), ((2026, 6, 1, 20, 0, 0), 'evening')):
            with self.subTest(when=when):
                sunshift.atomic_json(sunshift.STATE / 'profile.json', {})
                self.assertEqual(self.step(1, now=dt.datetime(*when).timestamp())['step'], kind)

    def test_with_sun_times_and_twilight(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(mode='solar', location=ZURICH, twilight=True))
        noon = at('Europe/Zurich', 2026, 6, 1, 13, 0)
        answer = self.step(1, now=noon)
        self.assertEqual(answer['step'], 'hold')
        self.assertEqual(answer['until'], sunshift.next_evening(noon, sunshift.load_config()))
        self.assertEqual(self.step(1, now=at('Europe/Zurich', 2026, 6, 1, 23, 0))['step'], 'evening')

    def test_the_mode_rules(self):
        c = config()
        noon, night = self.now, self.evening + 3 * 3600
        self.assertTrue(sunshift.full_day(c, noon))
        self.assertFalse(sunshift.full_day(c, night))
        self.assertFalse(sunshift.full_day(c, self.evening + 30))  # the phase still says "day" there
        self.assertEqual(sunshift.phase(c, self.evening + 30), 'day')
        hold = dict(key='hold', temperature=3000)
        reading = dict(key='reading', temperature=3400)
        self.assertEqual([sunshift.wheel_mode(c, noon, *case) for case in
                          ((False, None, None), (False, None, hold), (True, None, None), (False, 'mpv', None),
                           (False, None, reading))], ['hold', 'hold', 'evening', 'evening', 'evening'])
        self.assertEqual(sunshift.wheel_mode(c, night, False, None, hold), 'evening')

    def test_command(self):
        with mock.patch.object(sys, 'argv', ['sunshift', 'warmer', '2']), contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(sunshift.time, 'time', lambda: self.now):
            running(phase='day')
            sunshift.main()
        answer = json.loads(out.getvalue())
        self.assertEqual((answer['step'], answer['kelvin']), ('hold', 5800))


class DaemonPreview(TempCase):
    """The daemon with the clock and hyprctl as stand-ins: what the screen shows during a preview and after it."""

    class Stop(Exception):
        pass

    def run_daemon(self, steps, prepare=None, **changes):
        """Runs the daemon by day; after each round one of steps runs (with the clock as argument). Returns, for each
        round, the status written and how long the daemon then waits."""
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(morning='07:00', evening='20:00', **changes))
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')
        self.patch(sunshift, 'hyprland_events', lambda: None)
        self.patch(sunshift, 'restart_colors', lambda: True)
        self.patch(sunshift, 'ensure_hyprsunset', lambda: True)
        self.sent = []
        self.patch(sunshift, 'ipc', lambda *args: self.sent.append(args) or ('6500' if args == ('temperature',) else ''))
        self.patch(sunshift, 'status_due', lambda *args: True)
        for number in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        clock = [dt.datetime(2026, 6, 1, 12, 0).timestamp()]
        rounds, steps = [], iter(steps)

        def wait(sock, seconds, watch, check=None):
            rounds.append((json.loads((sunshift.RUNTIME / 'status.json').read_text()), seconds))
            try:
                next(steps)(clock)
            except StopIteration:
                raise self.Stop from None
            return sock, False
        self.patch(sunshift, 'Sleeper', sleeping(wait))
        locks, flock = [], sunshift.fcntl.flock
        self.patch(sunshift.fcntl, 'flock', lambda file, how: (locks.append(file), flock(file, how))[1])
        try:
            with mock.patch.object(sunshift.time, 'time', lambda: clock[0]), self.assertRaises(self.Stop):
                if prepare:
                    prepare(clock)
                sunshift.daemon()
        finally:
            for lock in locks:
                lock.close()
        return rounds

    @staticmethod
    def later(seconds):
        def step(clock):
            clock[0] += seconds
        return step

    def test_a_hold_that_ends_glides_back_over_a_minute(self):
        # The user's choice (10.12.): the end of a hold, which comes unasked at its time, is a glide of about a minute
        # back to the schedule, not the quick fade of a pause (350 K a second) or a jump.
        mono = [1000.]
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])

        def second(clock):
            clock[0] += 1
            mono[0] += 1

        def let_go(clock):
            sunshift.hold_action(None)
            second(clock)
        rounds = self.run_daemon([lambda clock: sunshift.hold_action(3500, wheel=True), *[second] * 3, let_go,
                                  *[second] * 70])
        shown = [r['temperature'] for r, _ in rounds]
        start = shown.index(3500, 1)
        self.assertEqual(shown[start:start + 4], [3500] * 4)  # held, shown at once (wheel)
        after = shown[start + 4:]
        steps = [b - a for a, b in itertools.pairwise(after)]
        self.assertTrue(all(0 <= s <= 60 for s in steps), steps)  # 3000 K over 60 s: 50 K a second
        self.assertEqual(after[-1], 6500)
        self.assertGreater(len([v for v in after if v < 6500]), 50)  # about a minute on the way

    def test_the_status_names_the_colour_sent_through_a_slow_fade(self):
        # bildschirme-1 = leiste-1: the evening fade moves under a Kelvin a second and is sent only every 4 K. The
        # status named the step between, which the screen never showed; what tidies up after the plugin was switched
        # off then took the screen's colour for someone else's. "sent" is the colour hyprsunset was told last.
        mono = [1000.]
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])
        told = []

        def second(clock):
            told.append([args[1] for args in self.sent if len(args) == 2 and args[0] == 'temperature'][-1])
            clock[0] += 1
            mono[0] += 1

        def evening(clock):
            clock[0] = dt.datetime(2026, 6, 1, 20, 15).timestamp()
        rounds = self.run_daemon([second] * 40, prepare=evening, transition=60)
        said = [status for status, _ in rounds][:len(told)]
        self.assertEqual([status['sent'] for status in said], told)
        between = [status for status in said if status['temperature'] != status['sent']]
        self.assertTrue(between)  # the fade stood between two colours sent, and the status told the two apart
        self.assertTrue(all(abs(status['temperature'] - status['sent']) < 4 for status in between))

    def test_the_toggle_during_a_pause_for_an_app_leaves_none_behind(self):
        # zustand-1, through the running daemon: by the right-click (the command) and by Omarchy's night-light key,
        # whose script sets 4000 K over the neutral screen and then says `refresh`.
        def right_click(clock):
            sunshift.pause_action('toggle')

        def key(clock):
            self.patch(sunshift, 'ipc', lambda *args: self.sent.append(args) or ('4000' if args == ('temperature',) else ''))
            sunshift.atomic_json(sunshift.RUNTIME / sunshift.TOGGLE_REQUEST, {})
        for name, toggle in (('right-click', right_click), ('key', key)):
            with self.subTest(name):
                front = ['mpv']
                self.patch(sunshift, 'front_info', lambda: (front[0], 0))
                rounds = self.run_daemon([self.later(1), toggle, self.later(1), lambda clock: front.__setitem__(0, 'kitty'),
                                          self.later(1), self.later(1)], pause_apps=['mpv'])
                seen = [(r['paused'], r['app'], r['until']) for r, _ in rounds]
                self.assertEqual(seen[:4], [(True, 'mpv', 0)] * 4)  # the app's pause, before and after the toggle
                self.assertEqual(seen[4:], [(False, None, 0)] * 3)  # the app left: the schedule again, no hour's pause
                self.assertFalse(sunshift.paused(sunshift.read_pause(), dt.datetime(2026, 6, 1, 12, 1).timestamp()))
                self.assertFalse((sunshift.RUNTIME / sunshift.TOGGLE_REQUEST).exists())
            self.doCleanups()
            self.setUp()

    def test_a_new_time_zone_moves_the_end_of_a_running_profile(self):
        # zeitplan-1: the daemon noticed the new zone but left the profile's morning on the old clock: chosen in
        # New York, "until the morning" lasted until 13:00 in Berlin.
        self.addCleanup(time.tzset)
        self.env(TZ='America/New_York')
        time.tzset()
        zones = self.tmp / 'zones'
        zones.mkdir()
        (zones / 'a').write_text('a')
        (zones / 'b').write_text('b')
        localtime = self.tmp / 'localtime'
        localtime.symlink_to(zones / 'a')
        self.patch(sunshift, 'LOCALTIME', localtime)
        ends = []

        def note(clock):
            ends.append(sunshift.read_json(sunshift.STATE / 'profile.json', {}).get('until'))
            clock[0] += 1

        def travel(clock):
            os.environ['TZ'] = 'Europe/Berlin'  # taken back with self.env above
            localtime.unlink()
            localtime.symlink_to(zones / 'b')
            note(clock)
        rounds = self.run_daemon([note, travel, note, note], prepare=lambda clock: sunshift.profile_action('reading', clock[0]))
        self.assertEqual(ends, [at('America/New_York', 2026, 6, 2, 7, 0)] * 2 + [at('Europe/Berlin', 2026, 6, 2, 7, 0)] * 2)
        self.assertEqual([r['profile'] for r, _ in rounds][-1], 'Reading')  # still in use, with its new end

    def test_by_day_the_colour_shows_at_once_and_ten_seconds_later_the_schedule_again(self):
        rounds = self.run_daemon([lambda clock: sunshift.preview_action(3000), self.later(4), self.later(5.5),
                                  self.later(.6)])
        (first, _), (shown, wait), (still, _), (end, short), (back, _) = rounds
        self.assertEqual((first['temperature'], first['preview']), (6500, None))
        self.assertEqual(shown['temperature'], 3000)  # at once, not a fade of several seconds
        self.assertEqual(shown['preview']['temperature'], 3000)
        self.assertEqual(shown['target'], 3000)
        self.assertAlmostEqual(wait, 10)  # asleep until the preview ends (gate N3), not a round every second
        self.assertEqual(still['temperature'], 3000)
        self.assertAlmostEqual(short, .5)  # it wakes when the ten seconds are over, not up to a second later
        self.assertEqual(end['temperature'], 3000)
        self.assertIsNone(back['preview'])
        self.assertEqual(back['target'], 6500)
        self.assertIn(('temperature', 3000), self.sent)

    def test_status_names_the_evening_and_day_colours(self):
        (status, _), = self.run_daemon([], night=3300, day=6000)
        self.assertEqual((status['night'], status['day']), (3300, 6000))

    def test_a_preview_left_from_before_a_restart_of_the_bar_ends(self):
        def left(clock):
            sunshift.atomic_json(sunshift.RUNTIME / 'preview.json', dict(temperature=3000, until=clock[0] + 8))
        (status, _), = self.run_daemon([], prepare=left)
        self.assertIsNone(status['preview'])
        self.assertEqual(status['temperature'], 6500)
        self.assertFalse((sunshift.RUNTIME / 'preview.json').exists())

    def test_it_shows_over_a_pause_and_the_pause_goes_on_after_it(self):
        def paused(clock):
            sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1))
        rounds = self.run_daemon([lambda clock: sunshift.preview_action(3000), self.later(10)], prepare=paused, night=3000)
        (first, _), (shown, _), (after, _) = rounds
        self.assertTrue(first['paused'])
        self.assertEqual((shown['temperature'], shown['paused']), (3000, True))
        self.assertEqual((after['target'], after['paused'], after['preview']), (6500, True, None))

    def test_a_preview_of_neutral_starts_no_fresh_hyprsunset(self):
        # 27.12.: after a warm colour the first neutral one restarts hyprsunset, up to 3 seconds in which the slider was
        # let go and the screen did not go back. A pause after it still does.
        def hold(clock):
            sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='hold', temperature=3300, until=-1))
            self.patch(sunshift, 'restart_colors', lambda: self.sent.append(('restart',)) or True)
        self.run_daemon([lambda clock: sunshift.preview_action(6500), lambda clock: sunshift.preview_action('off')], prepare=hold)
        self.assertIn(('temperature', 6500), self.sent)
        self.assertNotIn(('restart',), self.sent)

    def test_it_shows_over_a_hold_and_the_hold_comes_back(self):
        def hold(clock):
            sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='hold', temperature=3300, until=-1))
        rounds = self.run_daemon([lambda clock: sunshift.preview_action(2500), self.later(11)], prepare=hold)
        self.assertEqual([status['target'] for status, _ in rounds], [3300, 2500, 3300])

    def test_by_day_the_wheel_holds_its_colour_on_the_screen_at_once(self):
        # A fade, even the quick one, would leave the screen trailing behind a turning wheel.
        rounds = self.run_daemon([lambda clock: sunshift.night_step(3, now=clock[0]),
                                  lambda clock: sunshift.night_step(2, now=clock[0]),
                                  lambda clock: sunshift.night_step(5, now=clock[0])])
        self.assertEqual([(status['temperature'], status['held'], status['wheel']) for status, _ in rounds],
                         [(6500, None, 'hold'), (6200, 6200, 'hold'), (6000, 6000, 'hold'), (5500, 5500, 'hold')])
        self.assertEqual(sunshift.load_config()['night'], 4000)
        self.assertIn(('temperature', 6200), self.sent)

    def test_a_held_colour_that_changes_shows_at_once_but_a_new_one_from_the_panel_fades_in(self):
        rounds = self.run_daemon([lambda clock: sunshift.hold_action(3300, 60, now=clock[0]),
                                  lambda clock: sunshift.hold_colour(3100, now=clock[0])])
        (_, _), (fading, _), (changed, _) = rounds
        self.assertEqual(fading['target'], 3300)
        self.assertGreater(fading['temperature'], 3300)  # the quick fade, as before
        self.assertEqual(changed['temperature'], 3100)

    def test_after_the_restart_at_the_neutral_colour_neutral_is_sent_again(self):
        # Review F-001: a fresh hyprsunset applies its own profile (warm in the evening); the daemon must send 6500 and
        # identity again in the next round, not only at the next reassert minutes later.
        mono = [1000.]
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])

        def second(clock):
            clock[0] += 1
            mono[0] += 1

        def prepare(clock):
            self.patch(sunshift, 'restart_colors', lambda: self.sent.append(('restart',)) or True)
        self.run_daemon([lambda clock: sunshift.preview_action(3000), second, lambda clock: (
            clock.__setitem__(0, clock[0] + 11), mono.__setitem__(0, mono[0] + 11)), *[second] * 8], prepare=prepare)
        self.assertIn(('restart',), self.sent)
        after = self.sent[len(self.sent) - 1 - self.sent[::-1].index(('restart',)):]
        self.assertIn(('temperature', 6500), after)
        self.assertIn(('identity',), after[after.index(('temperature', 6500)):])

    def test_a_slow_restart_at_the_neutral_colour_is_not_repeated(self):
        # CodeRabbit 14.12.: a new hyprsunset that does not answer within three seconds made the send after the restart
        # fail before warm_sent was cleared, so the next round ended the one still starting and restarted it again.
        mono = [1000.]
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])

        def second(clock):
            clock[0] += 1
            mono[0] += 1

        starting = [False]  # the new hyprsunset does not answer yet: the first send after the restart fails

        def restart():
            self.sent.append(('restart',))
            starting[0] = True
            return False

        def ipc(*args):
            self.sent.append(args)
            if starting[0] and (len(args) == 2 or args == ('identity',)):
                starting[0] = False
                raise RuntimeError('Cannot reach the color service.')
            return '6500' if args == ('temperature',) else ''

        def prepare(clock):
            self.patch(sunshift, 'restart_colors', restart)
            self.patch(sunshift, 'ipc', ipc)
        self.run_daemon([lambda clock: sunshift.preview_action(3000), second, lambda clock: (
            clock.__setitem__(0, clock[0] + 11), mono.__setitem__(0, mono[0] + 11)), *[second] * 8], prepare=prepare)
        self.assertEqual(self.sent.count(('restart',)), 1)
        after = self.sent[self.sent.index(('restart',)):]
        self.assertEqual(after.pop(), ('identity',))  # the end of the daemon
        self.assertEqual(after.count(('identity',)), 2)  # refused by the one still starting, and again once it answers

    def test_a_reassert_does_not_make_a_held_wheel_colour_jump(self):
        # Review F-003: the reassert's reading of the screen overwrote the variable that tracks the hold's start, so
        # after a pause the wheel's colour was taken for a new one and shown at once instead of fading in. A pause
        # for an app, the one that still runs over a hold.
        mono, app = [1000.], ['mpv']
        self.patch(loop, 'pausing_app', lambda *args: app[0])
        self.patch(sunshift.time, 'monotonic', lambda: mono[0])

        def second(clock):
            clock[0] += 1
            mono[0] += 1

        def reassert_later(clock):
            clock[0] += 400
            mono[0] += 400

        def resume(clock):
            app[0] = None
            second(clock)

        def paused(clock):
            sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='hold', temperature=3000, until=-1,
                                                                        started=clock[0], wheel=True))
        rounds = self.run_daemon([second, reassert_later, resume, second, second], prepare=paused)
        shown = [r['temperature'] for r, _ in rounds]
        self.assertEqual(shown[:3], [6500] * 3)  # paused, also over the reassert
        self.assertGreater(shown[3], 3000, shown)  # fading in, not at once
        self.assertEqual(shown[-1] < shown[3], True, shown)

    def test_status_says_what_the_wheel_changes(self):
        (status, _), = self.run_daemon([], prepare=lambda clock: sunshift.atomic_json(
            sunshift.STATE / 'profile.json', dict(key='reading', until=clock[0] + 3600, started=clock[0])))
        self.assertEqual((status['wheel'], status['held']), ('evening', None))

    def test_status_names_the_late_stage_unless_a_pause_or_hold_rules(self):
        def late(clock):
            clock[0] = dt.datetime(2026, 6, 1, 23, 45).timestamp()
        rounds = self.run_daemon([lambda clock: sunshift.hold_action(3300, 60, now=clock[0]),
                                  lambda clock: sunshift.pause_action('pause', 30)], prepare=late,
                                 bedtime=True, bedtime_start='23:00', bedtime_night=2500)
        self.assertEqual([(status['late'], status['target']) for status, _ in rounds],
                         [(True, 2500), (False, 3300), (False, 6500)])

    def test_the_status_carries_the_reason_for_the_screens_brightness(self):
        def late(clock):
            clock[0] = dt.datetime(2026, 6, 1, 23, 45).timestamp()
        rounds = self.run_daemon([lambda clock: sunshift.hold_action(3300, 60, now=clock[0]),
                                  lambda clock: sunshift.pause_action('pause', 30)], prepare=late,
                                 bedtime=True, bedtime_start='23:00', bedtime_night=2500, bedtime_brightness=50)
        self.assertEqual([status['brightness_by'] for status, _ in rounds], ['late', 'hold', 'pause'])

    def test_a_pause_during_it_wins_at_once(self):
        rounds = self.run_daemon([lambda clock: sunshift.preview_action(3000),
                                  lambda clock: sunshift.pause_action('pause', 30)])
        self.assertEqual([(status['target'], status['paused']) for status, _ in rounds],
                         [(6500, False), (3000, False), (6500, True)])


class Version(unittest.TestCase):
    def test_one_version_everywhere(self):
        version = (ROOT / 'share/VERSION').read_text().strip()
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        self.assertEqual(manifest['version'], version)
        self.assertIn(f'## {version} ', (ROOT / 'CHANGELOG.md').read_text())
        shown = subprocess.run([sys.executable, '-B', str(ROOT / 'share/sunshift.py'), '--version'],
                               capture_output=True, text=True, check=True)
        self.assertEqual(shown.stdout.strip(), f'Sunshift {version}')


class Startup(TempCase):
    """What a press of a key or a look of the panel loads: Python starts anew each time, so modules only the
    service, the network or a pause need are loaded where they are used (Neon review I-002, Carbon I-005)."""
    # Not shutil and threading: argparse and Python's own start load them anyway.
    HEAVY = ('subprocess', 'socket', 'select', 'tempfile', 'urllib.request', 'http.client')

    def loaded(self, *args):
        code = ('import sys\n'
                f'sys.path.insert(0, {str(ROOT / "share")!r})\n'
                f'sys.argv = ["sunshift", *{list(args)!r}]\n'
                'import sunshift\n'
                'try:\n    sunshift.main()\n'
                'finally:\n'
                f'    sys.stderr.write("LOADED " + " ".join(m for m in {self.HEAVY!r} if m in sys.modules) + "\\n")\n')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=os.environ)
        line = [x for x in done.stderr.splitlines() if x.startswith('LOADED')]
        self.assertTrue(line, done.stderr)
        return line[-1].split()[1:]

    def test_the_panel_and_the_status_load_only_what_they_use(self):
        self.loaded('locate', '--prepare')  # the index is there, whichever test came first: building it needs more
        for args in (['status'], ['panel'], ['locate', '--live', 'Bern'], ['--version']):
            self.assertEqual(self.loaded(*args), [], args)

    def test_modules_loaded_later_are_still_reachable_by_name(self):
        # Tests and callers reach them as sunshift.subprocess, solar.socket and so on.
        for module in (sunshift, solar):
            for name in ('subprocess', 'socket', 'tempfile', 'select'):
                self.assertIs(getattr(module, name), __import__(name))
        with self.assertRaises(AttributeError):
            sunshift.no_such_thing  # noqa: B018


# Package Q2: sun times at polar day and night transitions (Carbon F-015), checked across whole years.
import bisect  # noqa: E402
TROMSO = dict(name='Tromso', latitude=69.65, longitude=18.96, timezone='Europe/Oslo')
INUVIK = dict(name='Inuvik', latitude=68.36, longitude=-133.72, timezone='America/Inuvik')
SUN_PLACES = (ZURICH, REYKJAVIK, TROMSO, INUVIK,
              dict(name='Longyearbyen', latitude=78.22, longitude=15.65, timezone='Arctic/Longyearbyen'),
              dict(name='Delhi', latitude=28.61, longitude=77.21, timezone='Asia/Kolkata'),
              dict(name='Tokyo', latitude=35.68, longitude=139.69, timezone='Asia/Tokyo'),
              dict(name='McMurdo', latitude=-77.85, longitude=166.67, timezone='Antarctica/McMurdo'))


class PolarTransitions(TempCase):
    def test_late_fallback_evening_keeps_the_night_after_polar_night(self):
        # The last polar night day used 08:00 and 01:00 on the same date: the 01:00 sunset came first, and the
        # night after 08:00 was taken for day until the next real sunrise, 28 hours on.
        c = config(mode='solar', location=TROMSO, morning='08:00', evening='01:00', day=6500, night=3000)
        self.assertEqual(round(sunshift.schedule_temperature(c, at('Europe/Oslo', 2026, 1, 16, 2, 0))), 3000)
        self.assertEqual(round(sunshift.schedule_temperature(c, at('Europe/Oslo', 2026, 1, 15, 12, 0))), 6500)

    def test_early_fallback_morning_keeps_the_midnight_sun(self):
        # The last real sunset (24 May, 02:34) fell after the first fixed morning (01:00) and turned noon into night.
        c = config(mode='solar', location=INUVIK, morning='01:00', evening='20:00', day=6500, night=3000)
        self.assertEqual(round(sunshift.schedule_temperature(c, at('America/Inuvik', 2026, 5, 24, 12, 0))), 6500)
        self.assertEqual(round(sunshift.schedule_temperature(c, at('America/Inuvik', 2026, 5, 24, 23, 0))), 3000)

    def test_events_alternate_all_year_everywhere(self):
        settings = (dict(), dict(morning='08:00', evening='01:00'), dict(morning='01:00', evening='20:00'),
                    dict(sunrise_offset=60, sunset_offset=-60), dict(twilight=True),
                    dict(twilight=True, sunrise_offset=-60, sunset_offset=60))  # twilight: review 04.12. (F-009)
        for location in SUN_PLACES:
            tz = ZoneInfo(location['timezone'])
            for changes in settings:
                c = config(mode='solar', location=location, **changes)
                with self.subTest(place=location['name'], **changes):
                    try:
                        solar.check_offsets(sunshift.STATE, location, 2026, c['sunrise_offset'], c['sunset_offset'],
                                            c['twilight'])
                    except ValueError:
                        continue  # the settings refuse these offsets here
                    # The truth: every event of the year and a bit, each taken from the middle of a window,
                    # where the days before and after it are known.
                    whole = set()
                    start = dt.date(2025, 12, 25)
                    for n in range(380):
                        noon = dt.datetime.combine(start + dt.timedelta(days=n), dt.time(12), tzinfo=tz).timestamp()
                        whole.update(e for e in sunshift.schedule_events(c, noon) if abs(e[0] - noon) <= 18 * 3600)
                    whole = sorted(whole)
                    stamps = [stamp for stamp, *_ in whole]
                    kinds = [kind for _, kind, *_ in whole]
                    self.assertTrue(all(a != b for a, b in zip(kinds, kinds[1:])), 'two equal events in a row')  # noqa: B905
                    for hours in range(0, 366 * 24, 5):
                        now = dt.datetime(2026, 1, 1, tzinfo=tz).timestamp() + hours * 3600 + 1
                        events = sunshift.schedule_events(c, now)
                        previous = max(e for e in events if e[0] <= now)
                        following = min(e for e in events if e[0] > now)
                        at_now = bisect.bisect_right(stamps, now)
                        self.assertEqual((previous, following), (whole[at_now - 1], whole[at_now]))
                        self.assertNotEqual(previous[1], following[1])

    def test_real_sun_decides_on_days_that_have_one(self):
        # Halfway between a real sunrise and sunset it is day; halfway between a sunset and the next sunrise, night.
        settings = (dict(), dict(morning='08:00', evening='01:00'), dict(morning='01:00', evening='20:00'))
        for location in SUN_PLACES:
            for changes in settings:
                c = config(mode='solar', location=location, day=6500, night=3000, **changes)
                with self.subTest(place=location['name'], **changes):
                    for date in solar.dates(2026):
                        today = solar.day(sunshift.STATE, location, date)
                        tomorrow = solar.day(sunshift.STATE, location, date + dt.timedelta(days=1))
                        # Sun times only: dawn and dusk are missing in white nights, which must be checked too (F-009).
                        if None in (today['sunrise'], today['sunset']):
                            continue
                        noon = (today['sunrise'] + today['sunset']) / 2
                        if today['sunset'] - today['sunrise'] > 2 * 3600 + 60:
                            self.assertEqual(round(sunshift.schedule_temperature(c, noon)), 6500, date)
                        if None not in (tomorrow['sunrise'], tomorrow['sunset']) and tomorrow['sunrise'] - today['sunset'] > 2 * 3600 + 60:
                            midnight = (today['sunset'] + tomorrow['sunrise']) / 2
                            self.assertEqual(round(sunshift.schedule_temperature(c, midnight)), 3000, date)


class FakeHelper:
    """A stand-in for the helper's process."""

    def __init__(self):
        self.returncode, self.signals = None, []

    def poll(self):
        return self.returncode

    def terminate(self):
        self.signals.append('TERM')
        self.returncode = 0

    def kill(self):
        self.signals.append('KILL')
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


class EachScreen(TempCase):
    """When the daemon runs the helper for screens of their own (share/ctm.py), and when hyprsunset instead."""

    def setUp(self):
        super().setUp()
        import ctm
        self.ctm = ctm
        self.helpers = []
        self.offered = True
        self.patch(ctm, 'available', lambda: self.offered)

    def spawn(self):
        self.helpers.append(FakeHelper())
        return self.helpers[-1]

    def test_the_helper_runs_only_for_a_neutral_screen_and_with_pywayland(self):
        each = sunshift.EachScreen(self.spawn)
        self.assertFalse(each.step([], 0))
        self.offered = False
        self.assertFalse(each.step(['DP-1'], 0))
        self.assertEqual(self.helpers, [])
        self.offered = True
        self.assertTrue(each.step(['DP-1'], 1))  # the colours changed hands: send them again
        self.assertTrue(each.active)
        self.assertFalse(each.step(['DP-1'], 2))
        self.assertTrue(each.step([], 3))
        self.assertFalse(each.active)
        self.assertEqual(self.helpers[0].signals, ['TERM'])
        self.assertEqual(len(self.helpers), 1)

    def test_after_repeated_failures_hyprsunset_is_in_charge_and_the_panel_is_told(self):
        each, now = sunshift.EachScreen(self.spawn), 0
        each.step(['DP-1'], now)
        for _ in range(self.ctm.Guard.TRIES):
            self.helpers[-1].returncode = 1
            now += 1
            self.assertTrue(each.step(['DP-1'], now))  # ended: hyprsunset takes over
            self.assertFalse(each.active)
            now += 100
            each.step(['DP-1'], now)
        self.assertEqual(len(self.helpers), self.ctm.Guard.TRIES)
        self.assertFalse(each.active)
        self.assertIn('click the button of the screen that is to stay neutral, wait until its text changes', each.error)
        # A new choice in the panel tries again.
        self.assertTrue(each.step(['DP-1', 'HDMI-A-1'], now))
        self.assertTrue(each.active)
        self.assertIsNone(each.error)

    def test_what_the_message_says_to_click_starts_the_helper_again(self):
        # bedienung-3: the message asks for two clicks on the screen's button, off and then on again. The same
        # choice alone starts nothing, however long one waits.
        each, now = sunshift.EachScreen(self.spawn), 0
        each.step(['DP-1'], now)
        for _ in range(self.ctm.Guard.TRIES):
            self.helpers[-1].returncode = 1
            now += 101
            each.step(['DP-1'], now)
            each.step(['DP-1'], now + 50)
        tried = len(self.helpers)
        for later in (1, 1000, 100_000):
            each.step(['DP-1'], now + later)
        self.assertEqual((len(self.helpers), each.active, bool(each.error)), (tried, False, True))
        each.step([], now + 100_001)  # the first click: the screen follows the schedule
        self.assertEqual((len(self.helpers), each.error), (tried, None))
        each.step(['DP-1'], now + 100_002)  # the second: it is to stay neutral again
        self.assertEqual((len(self.helpers), each.active, each.error), (tried + 1, True, None))

    def test_two_clicks_before_the_panel_redraws_start_nothing_so_the_message_says_to_wait(self):
        # The panel takes the command from what the button shows at the click, and shows the new choice only after
        # the command ran and the panel loaded again. Two clicks faster than that both say "follow": the screen is
        # no longer chosen, nothing is tried, and the message is gone. So the message names the wait.
        self.assertIn('onClicked: root.run(["screen", screenRow.modelData.name, screenRow.modelData.neutral '
                      '? "follow" : "neutral"], "")', panel_text())

        def click(shown):
            """What the panel sends for a click while it shows `shown`, and what the daemon reads next."""
            return sunshift.set_screen('DP-1', 'follow' if 'DP-1' in shown else 'neutral')['config']['neutral_screens']

        def failed():
            each, now = sunshift.EachScreen(self.spawn), 0
            chosen = click([])
            each.step(chosen, now)
            for _ in range(self.ctm.Guard.TRIES):
                self.helpers[-1].returncode = 1
                now += 101
                each.step(chosen, now)
                each.step(chosen, now + 50)
            self.assertTrue(each.error)
            return each, now + 100, chosen

        each, now, shown = failed()
        tried = len(self.helpers)
        click(shown)
        chosen = click(shown)  # the button still showed the old choice
        each.step(chosen, now)
        self.assertEqual((chosen, len(self.helpers), each.active, each.error), ([], tried, False, None))

        each, now, shown = failed()
        tried = len(self.helpers)
        self.assertIn('wait until its text changes, then click it again', each.error)
        self.assertNotIn('twice', each.error)
        shown = click(shown)
        each.step(shown, now)  # the panel shows "Follows schedule" by now
        shown = click(shown)
        each.step(shown, now + 1)
        self.assertEqual((shown, len(self.helpers), each.active, each.error), (['DP-1'], tried + 1, True, None))

    def test_a_helper_that_no_longer_answers_counts_as_failed(self):
        each = sunshift.EachScreen(self.spawn)
        each.step(['DP-1'], 0)
        self.assertFalse(each.unanswered(1))
        each.answered()
        self.assertFalse(each.unanswered(2))
        self.assertFalse(each.unanswered(3))
        self.assertTrue(each.unanswered(4))
        self.assertFalse(each.active)
        self.assertEqual(self.helpers[0].signals, ['TERM'])
        self.assertFalse(each.step(['DP-1'], 5))  # later, not at once
        self.assertTrue(each.step(['DP-1'], 4 + self.ctm.Guard.DELAYS[0]))

    def test_a_helper_that_cannot_start_counts_as_failed(self):
        def broken():
            raise OSError('no python')
        each = sunshift.EachScreen(broken)
        self.assertFalse(each.step(['DP-1'], 0))
        self.assertFalse(each.active)

    def test_a_hyprsunset_the_helper_ended_is_collected(self):
        # The helper ends a hyprsunset this daemon started; until it is collected, pgrep still finds it, and the
        # daemon would never start hyprsunset again once the helper is gone.
        ended = subprocess.Popen([sys.executable, '-c', 'pass'])
        os.waitid(os.P_PID, ended.pid, os.WEXITED | os.WNOWAIT)
        self.patch(sunshift, '_started', [ended])
        sunshift.hyprsunset_runs()
        self.assertEqual(sunshift._started, [])
        self.assertEqual(ended.returncode, 0)

    def test_the_sleeping_daemon_knows_when_a_helper_starts_again(self):
        each, now = sunshift.EachScreen(self.spawn), 100
        self.assertIsNone(each.due(now))  # no screen stays neutral
        each.step(['DP-1'], now)
        self.assertIsNone(each.due(now))  # it runs
        self.helpers[-1].returncode = 1
        each.step(['DP-1'], now + 1)
        self.assertEqual(each.due(now + 1), self.ctm.Guard.DELAYS[0])
        self.assertEqual(each.due(now + 5), 0)
        each.step(['DP-1'], now + 5)
        self.assertIsNone(each.due(now + 5))  # started again
        self.helpers[-1].returncode = self.ctm.EXIT_BLOCKED
        each.step(['DP-1'], now + 6)
        self.assertIsNone(each.due(now + 6))  # blocked: hyprsunset stays in charge, nothing to wait for

    def test_the_end_of_a_helper_wakes_the_sleeping_daemon(self):
        started = []

        def spawn():
            started.append(subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE))
            self.addCleanup(started[-1].stdin.close)
            return started[-1]
        each = sunshift.EachScreen(spawn)
        each.step(['DP-1'], 0)
        self.addCleanup(each.stop)
        first = each.fd
        self.assertIsNotNone(first)
        self.assertEqual(select.select([first], [], [], 0)[0], [])
        started[0].stdin.close()  # the helper ends
        self.assertEqual(select.select([first], [], [], 30)[0], [first])
        self.assertTrue(each.step(['DP-1'], 1))  # noticed; it ended without a failure, so a new one starts at once
        self.assertEqual(len(started), 2)
        self.assertEqual(select.select([each.fd], [], [], 0)[0], [])  # the new helper's end is watched now

    def test_stop_says_whether_the_helper_held_the_screens(self):
        each = sunshift.EachScreen(self.spawn)
        self.assertFalse(each.stop())
        each.step(['DP-1'], 0)
        self.assertTrue(each.stop())
        self.assertFalse(each.active)

    def test_a_reload_of_the_bar_leaves_the_helper_to_the_next_daemon(self):
        # Codex on 2.0, F-002: ending the helper sets every screen neutral, so across a reload of the bar it is asked
        # to stay, and the next daemon takes it over instead of starting its own.
        asked = []

        def ask(request):
            asked.append(request)
            return 'ok'
        each = sunshift.EachScreen(self.spawn, ask)
        each.step(['DP-1'], 0)
        asked.clear()
        self.assertTrue(each.hand_over())
        self.assertEqual(asked, ['sunshift handover'])
        self.assertEqual(self.helpers[0].signals, [])  # not ended
        self.assertFalse(each.active)
        self.assertFalse(each.hand_over())  # none runs: nothing was handed over

    def test_a_helper_that_does_not_take_the_handover_is_ended(self):
        for answer in (None, 'invalid command'):
            with self.subTest(answer=answer):
                each = sunshift.EachScreen(self.spawn, lambda request: answer)  # noqa: B023
                each.step(['DP-1'], 0)
                self.assertTrue(each.hand_over())
                self.assertEqual(self.helpers[-1].signals, ['TERM'])
                self.assertFalse(each.active)

    def test_the_next_daemon_takes_a_waiting_helper_over(self):
        waiting = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE)
        self.addCleanup(waiting.wait)
        self.addCleanup(waiting.stdin.close)
        asked = []

        def ask(request):
            asked.append(request)
            return f'ok {waiting.pid}'
        each = sunshift.EachScreen(self.spawn, ask)
        self.assertTrue(each.step(['DP-1'], 0))  # the daemon sends its colour to it
        self.assertEqual(asked, [f'sunshift keeper {os.getpid()}'])
        self.assertEqual(self.helpers, [])  # none of its own was started
        self.assertTrue(each.active)
        self.assertEqual(each.process.pid, waiting.pid)
        self.assertIsNotNone(each.fd)  # its end wakes the daemon
        self.assertFalse(each.step(['DP-1'], 1))
        self.assertEqual(asked, [f'sunshift keeper {os.getpid()}'])  # asked once, when it had none
        # No screen stays neutral any more: it is ended like one of the daemon's own.
        self.assertTrue(each.step([], 2))
        self.assertFalse(each.active)
        self.assertEqual(waiting.wait(10), -signal.SIGTERM)

    def test_a_waiting_helper_nobody_needs_is_ended_at_the_start(self):
        # The neutral screen was taken out of the settings during the reload: the helper left waiting would end on
        # its own seconds later and leave the screens neutral without a hyprsunset.
        waiting = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE)
        self.addCleanup(waiting.wait)
        self.addCleanup(waiting.stdin.close)
        answers = [f'ok {waiting.pid}']
        each = sunshift.EachScreen(self.spawn, lambda request: answers.pop() if answers else None)
        self.assertTrue(each.step([], 0))  # the colours changed hands: hyprsunset is started and gets them
        self.assertFalse(each.active)
        self.assertEqual(waiting.wait(10), -signal.SIGTERM)
        self.assertFalse(each.step([], 1))
        # With pywayland gone the same.
        self.assertEqual(sunshift.EachScreen(self.spawn, lambda request: None).step([], 0), False)

    def test_a_helper_taken_over_that_ended_is_started_again(self):
        gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        gone.wait()
        taken = sunshift.Adopted(gone.pid)
        self.assertEqual(taken.poll(), 1)  # how it ended is not known: it counts as an accident
        self.assertEqual(taken.wait(1), 1)
        taken.terminate()  # no error for one that is gone
        taken.kill()
        answers = [f'ok {gone.pid}']
        each = sunshift.EachScreen(self.spawn, lambda request: answers.pop() if answers else None)
        self.assertTrue(each.step(['DP-1'], 0))
        self.assertTrue(each.step(['DP-1'], 1))  # noticed
        self.assertFalse(each.active)
        self.assertEqual(each.due(1), self.ctm.Guard.DELAYS[0] - 0)
        self.assertTrue(each.step(['DP-1'], 1 + self.ctm.Guard.DELAYS[0]))
        self.assertEqual(len(self.helpers), 1)  # its own now

    def test_a_helper_taken_over_is_never_mistaken_for_another_process_with_its_number(self):
        # processes-4: only the number was kept. The helper ended, its number went to another program, and that one
        # counted as the helper: it was waited for, and ended in its place. Also where the kernel gives no pidfd.
        def running():
            process = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE)
            self.addCleanup(process.wait)
            self.addCleanup(process.stdin.close)
            return process
        for pidfd in (True, False):
            with self.subTest(pidfd=pidfd), contextlib.ExitStack() as stack:
                if not pidfd:
                    stack.enter_context(mock.patch.object(os, 'pidfd_open', mock.Mock(side_effect=PermissionError)))
                helper = running()
                taken, spare = sunshift.Adopted(helper.pid), sunshift.Adopted(helper.pid)
                self.assertIsNone(taken.poll())
                helper.stdin.close()
                helper.wait(10)
                other = running()
                taken.pid = spare.pid = other.pid  # the number now belongs to another program
                taken.terminate()
                taken.kill()
                self.assertEqual((taken.poll(), taken.wait(1)), (1, 1))
                self.assertEqual(spare.poll(), 1)
                with self.assertRaises(subprocess.TimeoutExpired):
                    other.wait(.3)
                # The helper itself still gets its signals, never by its number where there is a pidfd.
                with mock.patch.object(os, 'kill', mock.Mock(side_effect=AssertionError)) if pidfd else contextlib.nullcontext():
                    sunshift.Adopted(other.pid).terminate()
                self.assertEqual(other.wait(10), -signal.SIGTERM)

    def test_a_helper_that_ended_but_was_not_collected_yet_counts_as_ended(self):
        zombie = subprocess.Popen([sys.executable, '-c', 'pass'])
        self.addCleanup(zombie.wait)
        os.waitid(os.P_PID, zombie.pid, os.WEXITED | os.WNOWAIT)
        self.assertEqual(sunshift.Adopted(zombie.pid).poll(), 1)
        with mock.patch.object(os, 'pidfd_open', mock.Mock(side_effect=PermissionError)):
            self.assertEqual(sunshift.Adopted(zombie.pid).poll(), 1)

    def test_tests_never_ask_the_desktops_own_helper(self):
        # With a stand-in for the helper's start and nothing said about asking, no socket is asked at all.
        self.patch(self.ctm, 'ask_socket', mock.Mock(side_effect=AssertionError('asked')))
        each = sunshift.EachScreen(self.spawn)
        each.step(['DP-1'], 0)
        self.assertTrue(each.hand_over())
        self.assertEqual(self.helpers[0].signals, ['TERM'])

    def test_the_setting_holds_screen_names(self):
        self.assertEqual(sunshift.DEFAULT['neutral_screens'], [])
        self.assertEqual(config(neutral_screens=['DP-1', 'HDMI-A-1', 'DP-1'])['neutral_screens'], ['DP-1', 'HDMI-A-1'])
        for wrong in ('DP-1', ['../DP-1'], [''], [5], ['DP 1'], ['x'] * 17):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, 'neutral_screens'):
                config(neutral_screens=wrong)

    def test_a_screen_is_chosen_by_its_name(self):
        said = sunshift.set_screen('DP-1', 'neutral')
        self.assertEqual(said['config']['neutral_screens'], ['DP-1'])
        self.assertEqual(said['note'], 'DP-1 stays neutral')
        sunshift.set_screen('HDMI-A-1', 'neutral')
        sunshift.set_screen('DP-1', 'neutral')  # once only
        self.assertEqual(sunshift.load_config()['neutral_screens'], ['HDMI-A-1', 'DP-1'])
        self.assertEqual(sunshift.set_screen('DP-1', 'follow')['note'], 'DP-1 follows the schedule')
        self.assertEqual(sunshift.load_config()['neutral_screens'], ['HDMI-A-1'])
        for name, choice in (('DP-1', 'off'), ('--all', 'neutral'), ('', 'follow')):
            with self.subTest(name=name, choice=choice), self.assertRaises(ValueError):
                sunshift.set_screen(name, choice)
        self.offered = False
        self.assertIn('python-pywayland', sunshift.set_screen('DP-2', 'neutral')['note'])

    def test_the_panel_lists_the_screens(self):
        (self.desktop / 'hyprctl').write_text('#!/bin/bash\n[[ $* == "monitors -j" ]] || exit 1\n'
                                              'echo \'[{"name": "eDP-1", "description": "Laptop panel"}, '
                                              '{"name": "DP-1", "description": "Dell U2720Q"}, {"name": "bad name"}]\'\n')
        sunshift.set_screen('DP-1', 'neutral')
        sunshift.set_screen('HDMI-A-1', 'neutral')  # not plugged in now: its choice stays, and is shown
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=time.time(), each_screen=True, screens_error=None))
        screens = sunshift.panel_data()['screens']
        self.assertEqual(screens['available'], True)
        self.assertEqual(screens['active'], True)
        self.assertEqual(screens['list'], [
            dict(name='eDP-1', description='Laptop panel', connected=True, neutral=False, state='follows', kelvin=None),
            dict(name='DP-1', description='Dell U2720Q', connected=True, neutral=True, state='neutral', kelvin=None),
            dict(name='HDMI-A-1', description='', connected=False, neutral=True, state='away', kelvin=None)])
        self.offered = False
        screens = sunshift.panel_data()['screens']
        self.assertEqual((screens['available'], screens['list']), (False, []))
        self.assertIn('python-pywayland', screens['hint'])

    def listed(self, **status):
        """The panel's screens for three connected ones (laptop panel, DP-1, HDMI-A-1) and the status the daemon wrote."""
        (self.desktop / 'hyprctl').write_text('#!/bin/bash\n[[ $* == "monitors -j" ]] || exit 1\n'
                                              'echo \'[{"name": "eDP-1"}, {"name": "DP-1"}, {"name": "HDMI-A-1"}]\'\n')
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=time.time()) | status)
        return {m['name']: (m['state'], m['kelvin']) for m in sunshift.panel_data()['screens']['list']}

    def test_each_screen_shows_the_colour_it_really_gets(self):
        # FEAT-002: from what the service sent (status.json), not worked out again in the panel.
        sunshift.set_screen('DP-1', 'neutral')
        shown = self.listed(each_screen=True, screens_error=None, temperature=3801, sent=3800)
        # A slow fade sends every 4 K: the colour sent counts, not the one the schedule is at.
        self.assertEqual(shown, {'eDP-1': ('follows', 3800), 'DP-1': ('neutral', None), 'HDMI-A-1': ('follows', 3800)})

    def test_a_screen_that_does_not_follow_its_choice_is_marked(self):
        sunshift.set_screen('DP-1', 'neutral')
        sunshift.set_screen('HDMI-A-1', 'neutral')
        # The helper failed: hyprsunset gives every screen the schedule's colour, the two neutral ones included.
        failed = self.listed(each_screen=False, screens_error='The helper ended three times.', temperature=3500, sent=3500)
        self.assertEqual(failed, {'eDP-1': ('follows', 3500), 'DP-1': ('failed', 3500), 'HDMI-A-1': ('failed', 3500)})
        # Not yet started and no error: the same colour, told apart from a failure.
        waiting = self.listed(each_screen=False, screens_error=None, temperature=3500, sent=3500)
        self.assertEqual(waiting['DP-1'], ('waiting', 3500))
        # The helper holds the colours: both chosen screens are neutral.
        held = self.listed(each_screen=True, screens_error=None, temperature=3500, sent=3500)
        self.assertEqual((held['DP-1'], held['HDMI-A-1'], held['eDP-1']), (('neutral', None), ('neutral', None), ('follows', 3500)))

    def test_a_screen_not_plugged_in_and_a_stopped_service(self):
        sunshift.set_screen('DP-2', 'neutral')  # chosen, not connected: no colour to name
        shown = self.listed(each_screen=True, screens_error=None, temperature=3500, sent=3500)
        self.assertEqual(shown['DP-2'], ('away', None))
        # Switched off: every screen is neutral, the daemon says nothing else.
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=time.time(), stopped=True))
        stopped = {m['name']: (m['state'], m['kelvin']) for m in sunshift.panel_data()['screens']['list']}
        self.assertEqual((stopped['eDP-1'], stopped['DP-2']), (('follows', 6500), ('away', None)))
        # Nothing sent yet: no colour is claimed.
        self.assertEqual(self.listed(each_screen=True, screens_error=None)['eDP-1'], ('follows', None))

    def test_the_command_line_sets_and_lists_screens(self):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['sunshift', 'screen', 'DP-1', 'neutral']), contextlib.redirect_stdout(out):
            sunshift.main()
        self.assertEqual(json.loads(out.getvalue())['config']['neutral_screens'], ['DP-1'])
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['sunshift', 'screens']), contextlib.redirect_stdout(out):
            sunshift.main()
        self.assertEqual(json.loads(out.getvalue())['screens']['list'],
                         [dict(name='DP-1', description='', connected=False, neutral=True, state='away', kelvin=None)])


if __name__ == '__main__':
    unittest.main()


class Bedtime(TempCase):
    """The late stage of the evening: from a bedtime on, warmer still and, if wanted, darker, until the morning."""

    @staticmethod
    def local(*when):
        return dt.datetime(*when).timestamp()

    def c(self, **changes):
        return config(**dict(dict(morning='07:00', evening='20:00', day=6500, night=4000, transition=60, bedtime=True,
                                  bedtime_start='23:00', bedtime_night=2500), **changes))

    def kelvin(self, c, *when):
        return round(sunshift.schedule_temperature(c, self.local(*when)))

    def test_off_by_default_and_old_files_stay_valid(self):
        self.assertEqual((sunshift.DEFAULT['bedtime'], sunshift.DEFAULT['bedtime_start'], sunshift.DEFAULT['bedtime_night'],
                          sunshift.DEFAULT['bedtime_brightness']), (False, '23:00', 2700, 100))
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(morning='06:30', evening='21:00', night=3000))
        self.assertFalse(sunshift.load_config()['bedtime'])
        c = config()
        for hour in range(24):
            now = self.local(2026, 6, 1, hour, 17)
            self.assertEqual(sunshift.late_share(c, now), 0)
            self.assertEqual(sunshift.schedule_temperature(c, now), 6500 + (4000 - 6500) * sunshift.schedule_night(c, now))
            self.assertEqual(sunshift.schedule_gamma(c, now), 100)

    def test_settings_are_checked(self):
        for changes, valid in ((dict(bedtime=True), True), (dict(bedtime='yes'), False), (dict(bedtime_start='00:30'), True),
                               (dict(bedtime_start='24:00'), False), (dict(bedtime_start=2300), False),
                               (dict(bedtime_night=1000), True), (dict(bedtime_night=999), False), (dict(bedtime_night=6500), True),
                               (dict(bedtime_night=6501), False), (dict(bedtime_night='2700'), False),
                               (dict(bedtime_brightness=40), True), (dict(bedtime_brightness=39), False),
                               (dict(bedtime_brightness=101), False), (dict(bedtime_brightness=100), True)):
            with self.subTest(**changes):
                if valid:
                    config(**changes)
                else:
                    with self.assertRaises(ValueError):
                        config(**changes)
        # A later colour cooler than the evening is no error (the evening slider may move below it): it counts as the
        # evening colour.
        c = self.c(bedtime_night=5000)
        self.assertEqual(sunshift.late_kelvin(c), 4000)
        self.assertEqual(self.kelvin(c, 2026, 6, 2, 2, 0), 4000)
        saved = sunshift.set_config(dict(bedtime=True, bedtime_start='00:30', bedtime_night=2200, bedtime_brightness=70))
        self.assertEqual((saved['bedtime'], saved['bedtime_start'], saved['bedtime_night'], saved['bedtime_brightness']),
                         (True, '00:30', 2200, 70))

    def test_from_the_bedtime_warmer_still_until_the_morning(self):
        c = self.c()
        self.assertEqual(self.kelvin(c, 2026, 6, 1, 22, 59), 4000)
        self.assertEqual(self.kelvin(c, 2026, 6, 1, 23, 0), 4000)
        self.assertEqual(self.kelvin(c, 2026, 6, 1, 23, 15), 3250)  # half way after 15 of its 30 minutes
        self.assertEqual(self.kelvin(c, 2026, 6, 1, 23, 30), 2500)
        self.assertEqual(self.kelvin(c, 2026, 6, 2, 6, 59), 2500)
        self.assertEqual(self.kelvin(c, 2026, 6, 2, 7, 30), 4500)  # the morning fades from the late colour
        self.assertEqual(self.kelvin(c, 2026, 6, 2, 8, 0), 6500)
        kelvins = [self.kelvin(c, 2026, 6, 1, 20, 0) - 1] + [self.kelvin(c, 2026, 6, 1, 23, m) for m in range(31)]
        self.assertTrue(all(a >= b for a, b in itertools.pairwise(kelvins)))  # never cooler again on the way

    def test_a_bedtime_after_midnight(self):
        c = self.c(bedtime_start='01:00')
        self.assertEqual(self.kelvin(c, 2026, 6, 2, 0, 59), 4000)
        self.assertEqual(self.kelvin(c, 2026, 6, 2, 1, 30), 2500)
        self.assertEqual(self.kelvin(c, 2026, 6, 2, 6, 0), 2500)
        self.assertEqual(self.kelvin(c, 2026, 6, 1, 23, 0), 4000)  # the evening before is the evening's colour

    def test_a_bedtime_before_the_evening_has_fully_begun(self):
        # In the evening's fade: from the bedtime on the fade leads to the late colour instead.
        c = self.c(bedtime_start='20:30')
        plain = self.c(bedtime=False)
        self.assertEqual(self.kelvin(c, 2026, 6, 1, 20, 30), self.kelvin(plain, 2026, 6, 1, 20, 30))
        self.assertEqual(self.kelvin(c, 2026, 6, 1, 21, 0), 2500)
        kelvins = [self.kelvin(c, 2026, 6, 1, 20, m) for m in range(60)] + [self.kelvin(c, 2026, 6, 1, 21, 0)]
        self.assertTrue(all(a >= b for a, b in itertools.pairwise(kelvins)))
        # Before the evening (19:00, or 15:00): the evening fades straight to the late colour.
        for start in ('19:00', '15:00', '07:30'):
            with self.subTest(start=start):
                c = self.c(bedtime_start=start)
                self.assertEqual(self.kelvin(c, 2026, 6, 1, 19, 0), 6500)
                self.assertEqual(self.kelvin(c, 2026, 6, 1, 20, 30), 4500)  # half way from the day to the late colour
                self.assertEqual(self.kelvin(c, 2026, 6, 1, 21, 0), 2500)
                self.assertEqual(self.kelvin(c, 2026, 6, 1, 12, 0), 6500)

    def test_a_bedtime_in_the_morning_fade(self):
        c = self.c(bedtime_start='06:50')
        kelvins = [self.kelvin(c, 2026, 6, 2, 6, m) for m in range(50, 60)] + [self.kelvin(c, 2026, 6, 2, 7, m) for m in range(60)] + [self.kelvin(c, 2026, 6, 2, 8, 0)]
        self.assertTrue(all(2500 <= k <= 6500 for k in kelvins))
        self.assertEqual(kelvins[-1], 6500)

    def test_brightness_the_darker_of_the_two(self):
        c = self.c(bedtime_brightness=60, brightness=80)
        gamma = [sunshift.schedule_gamma(c, self.local(2026, 6, 1, 23, m)) for m in range(0, 31, 5)]
        self.assertEqual(gamma[0], 80)  # the slider's, until the late brightness is darker
        self.assertEqual(gamma[-1], 60)
        self.assertTrue(all(a >= b for a, b in itertools.pairwise(gamma)))
        self.assertEqual(sunshift.schedule_gamma(c, self.local(2026, 6, 2, 12, 0)), 80)
        self.assertEqual(sunshift.schedule_gamma(self.c(bedtime_brightness=90, brightness=70), self.local(2026, 6, 2, 2, 0)), 70)
        self.assertEqual(sunshift.schedule_gamma(self.c(brightness=70), self.local(2026, 6, 2, 2, 0)), 70)  # 100 %: unchanged

    def test_brightness_set_in_the_late_stage_counts_until_the_morning(self):
        # The user's choice (10.12.): set during the late stage, the slider counts, also brighter than the late one.
        c = self.c(bedtime_brightness=60, brightness=80)
        night = self.local(2026, 6, 1, 23, 45)
        self.assertEqual(sunshift.schedule_gamma(c, night), 60)
        self.assertEqual(sunshift.late_gamma(c, night), 60)
        self.assertFalse(sunshift.note_late_brightness(c, self.local(2026, 6, 1, 12, 0)))  # by day: nothing noted
        self.assertFalse((sunshift.STATE / sunshift.LATE_BRIGHTNESS).exists())
        self.assertTrue(sunshift.note_late_brightness(c, night))
        self.assertEqual(sunshift.schedule_gamma(c, night), 80)
        self.assertEqual(sunshift.schedule_gamma(c, self.local(2026, 6, 2, 3, 0)), 80)
        self.assertIsNone(sunshift.late_gamma(c, night))
        # The next night the late brightness counts again.
        self.assertEqual(sunshift.schedule_gamma(c, self.local(2026, 6, 2, 23, 45)), 60)

    def test_brightness_set_in_the_late_stage_also_counts_through_the_morning_fade(self):
        # Codex on 2.0, F-004: the note ended when the morning fade began, where the late stage still counts in full:
        # the screen went from 100 % down to 60 % at 07:00 and only then brightened with the fade.
        c = self.c(bedtime_brightness=60, brightness=100)
        self.assertTrue(sunshift.note_late_brightness(c, self.local(2026, 6, 1, 23, 45)))
        for when in ((2, 6, 59), (2, 7, 0), (2, 7, 1), (2, 7, 30), (2, 7, 59), (2, 8, 0), (2, 12, 0)):
            with self.subTest(when=when):
                self.assertEqual(sunshift.schedule_gamma(c, self.local(2026, 6, *when)), 100)
        # Without the note the morning fades from the late brightness, as before; and the next night it counts again.
        self.assertEqual(sunshift.schedule_gamma(c, self.local(2026, 6, 2, 23, 45)), 60)
        (sunshift.STATE / sunshift.LATE_BRIGHTNESS).unlink()
        self.assertEqual(sunshift.schedule_gamma(c, self.local(2026, 6, 2, 7, 0)), 60)
        # A bedtime before the evening: the next late stage starts with the evening, and the note ends there.
        early = self.c(bedtime_brightness=60, brightness=100, bedtime_start='19:00')
        self.assertTrue(sunshift.note_late_brightness(early, self.local(2026, 6, 1, 23, 45)))
        self.assertEqual(sunshift.schedule_gamma(early, self.local(2026, 6, 2, 7, 0)), 100)
        self.assertEqual(sunshift.schedule_gamma(early, self.local(2026, 6, 2, 19, 59)), 100)
        self.assertEqual(sunshift.schedule_gamma(early, self.local(2026, 6, 2, 21, 0)), 60)

    def test_choosing_the_brightness_already_set_ends_the_late_dimming(self):
        # Codex on 2.0, F-003: the slider stands at 100 % while the late stage dims to 60 %. Choosing 100 % again
        # saved nothing new, the daemon saw no change, and the screen stayed dark under "Brightness saved". The
        # choice is noted where it is saved, so it also counts when the daemon restarts at that moment.
        night, noon = self.local(2026, 6, 1, 23, 45), self.local(2026, 6, 1, 12, 0)
        note = sunshift.STATE / sunshift.LATE_BRIGHTNESS
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.c(bedtime_brightness=60, brightness=100))
        self.assertEqual(sunshift.schedule_gamma(sunshift.load_config(), night), 60)
        sunshift.set_config(dict(night=3900), now=night)  # another setting is no choice of brightness
        self.assertFalse(note.exists())
        sunshift.set_config(dict(brightness=100), now=noon)  # by day there is nothing to end
        self.assertFalse(note.exists())
        c = sunshift.set_config(dict(brightness=100), now=night)
        self.assertEqual(c['brightness'], 100)
        self.assertEqual(sunshift.schedule_gamma(c, night), 100)
        self.assertEqual(sunshift.schedule_gamma(c, self.local(2026, 6, 2, 23, 45)), 60)  # the next night dims again

    def test_a_new_late_brightness_counts_over_a_brightness_set_before(self):
        # Antigravity on 2.0, F-003: Brightness set in the late stage counted for the rest of the night, and a late
        # brightness chosen after it was saved but ignored. The newest choice wins.
        night = self.local(2026, 6, 1, 23, 45)
        note = sunshift.STATE / sunshift.LATE_BRIGHTNESS
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.c(bedtime_brightness=60, brightness=100))
        c = sunshift.set_config(dict(brightness=90), now=night)
        self.assertEqual(sunshift.schedule_gamma(c, night), 90)
        self.assertTrue(note.exists())
        c = sunshift.set_config(dict(bedtime_brightness=50), now=night)
        self.assertFalse(note.exists())
        self.assertEqual(sunshift.schedule_gamma(c, night), 50)
        self.assertEqual(sunshift.late_gamma(c, night), 50)

    def test_switching_or_moving_the_bedtime_ends_the_noted_brightness(self):
        night = self.local(2026, 6, 1, 23, 45)
        note = sunshift.STATE / sunshift.LATE_BRIGHTNESS
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.c(bedtime_brightness=50, brightness=100))
        sunshift.set_config(dict(brightness=90), now=night)
        self.assertEqual(sunshift.schedule_gamma(sunshift.set_config(dict(bedtime=False), now=night), night), 90)
        self.assertEqual(sunshift.schedule_gamma(sunshift.set_config(dict(bedtime=True), now=night), night), 50)
        sunshift.set_config(dict(brightness=90), now=night)
        sunshift.set_config(dict(bedtime_start='23:15'), now=night)  # a bedtime moved later would else never dim
        self.assertFalse(note.exists())
        # The late colour alone has nothing to do with the brightness.
        sunshift.set_config(dict(brightness=90), now=night)
        self.assertEqual(sunshift.schedule_gamma(sunshift.set_config(dict(bedtime_night=2600), now=night), night), 90)
        # Chosen together, the brightness wins, as it does alone.
        (sunshift.STATE / sunshift.LATE_BRIGHTNESS).unlink()
        c = sunshift.set_config(dict(brightness=90, bedtime_brightness=40), now=night)
        self.assertTrue(note.exists())
        self.assertEqual(sunshift.schedule_gamma(c, night), 90)

    def test_the_keys_step_from_the_late_brightness_and_it_then_counts(self):
        for direction, slider in (('up', 100), ('down', 55)):
            with self.subTest(direction):
                (sunshift.STATE / sunshift.LATE_BRIGHTNESS).unlink(missing_ok=True)
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.c(bedtime_brightness=60, brightness=100))
                night = self.local(2026, 6, 1, 23, 45)
                with mock.patch.object(sunshift.time, 'time', lambda: night):  # noqa: B023
                    sunshift.step_brightness(direction)
                c = sunshift.load_config()
                self.assertEqual(c['brightness'], slider)
                self.assertEqual(sunshift.schedule_gamma(c, night), slider)

    def test_the_keys_step_from_the_slider_while_a_hold_or_profile_shows_it(self):
        # opencode review 15.12., F-201: under a held colour or a profile without its own brightness the screen shows
        # the slider's brightness, also in the late stage. The keys stepped from the late 60 % all the same: one press
        # went from 100 % to 55 %.
        night = self.local(2026, 6, 1, 23, 45)
        starts = dict(hold=lambda: sunshift.hold_action(3300, minutes=30, now=night),
                      reading=lambda: sunshift.profile_action('reading', night))
        for name, start in starts.items():
            for direction, slider, want in (('down', 100, 95), ('up', 90, 95)):
                with self.subTest(name=name, direction=direction):
                    (sunshift.STATE / sunshift.LATE_BRIGHTNESS).unlink(missing_ok=True)
                    sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.c(bedtime_brightness=60, brightness=slider))
                    with mock.patch.object(sunshift.time, 'time', lambda: night):
                        start()  # noqa: B023
                        profile = sunshift.active_profile(night)
                        self.assertEqual(sunshift.target_gamma(sunshift.load_config(), False, night, profile), slider)
                        self.assertEqual(sunshift.step_brightness(direction)['brightness'], want)  # noqa: B023
                    # The late stage still comes back once the hold or profile is over.
                    self.assertEqual(sunshift.schedule_gamma(sunshift.load_config(), night), 60)

    def test_the_late_stage_example_of_the_details_is_what_the_keys_do(self):
        # Astra on 2.0, A18 (D5): the details said the keys step from what the screen shows; from 60 % late with the
        # slider at 100 %, brightness up gives 100 % at once. The example is read from the text and run.
        text = " ".join((Path(__file__).resolve().parents[1] / "docs" / "DETAILS.md").read_text().split())
        late, slider, up, down = map(int, re.search(
            r'with a late brightness of (\d+) % and the slider at (\d+) %, brightness up gives (\d+) % at once and '
            r'brightness down (\d+) %', text).groups())
        for direction, want in (('up', up), ('down', down)):
            with self.subTest(direction):
                (sunshift.STATE / sunshift.LATE_BRIGHTNESS).unlink(missing_ok=True)
                sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.c(bedtime_brightness=late, brightness=slider))
                night = self.local(2026, 6, 1, 23, 45)
                self.assertEqual(sunshift.schedule_gamma(sunshift.load_config(), night), late)
                with mock.patch.object(sunshift.time, 'time', lambda: night):  # noqa: B023
                    sunshift.step_brightness(direction)
                self.assertEqual(sunshift.schedule_gamma(sunshift.load_config(), night), want)

    def test_pause_profile_and_hold_still_win(self):
        c = self.c(bedtime_brightness=50)
        late = self.local(2026, 6, 2, 2, 0)
        hold = dict(key='hold', temperature=3300, brightness=None)
        candle = dict(key='candlelight', temperature=2300, brightness=60)
        self.assertEqual(sunshift.target_temperature(c, True, late), 6500)
        self.assertEqual(sunshift.target_temperature(c, False, late, hold), 3300)
        self.assertEqual(sunshift.target_temperature(c, False, late), 2500)
        self.assertEqual(sunshift.target_gamma(c, True, late), 100)
        self.assertEqual(sunshift.target_gamma(c, False, late, hold), 100)
        self.assertEqual(sunshift.target_gamma(c, False, late, candle), 60)
        self.assertEqual(sunshift.target_gamma(c, False, late), 50)

    def test_the_brightness_rule_names_what_rules_the_screen(self):
        # One rule for the screen and for the panel's words: the percent is target_gamma's, the reason says why.
        night, noon = self.local(2026, 6, 2, 2, 0), self.local(2026, 6, 1, 12, 0)
        hold = dict(key='hold', temperature=3300, brightness=None)
        candle = dict(key='candlelight', temperature=2300, brightness=60)
        reading = dict(key='reading', temperature=3400, brightness=None)
        for name, c, args, want in (
                ('late stage', self.c(bedtime_brightness=50), (False, night), (50, 'late')),
                ('late stage, slider darker', self.c(bedtime_brightness=50, brightness=40), (False, night), (40, None)),
                ('nothing', self.c(bedtime_brightness=50, brightness=80), (False, noon), (80, None)),
                ('pause', self.c(brightness=70), (True, noon), (100, 'pause')),
                ('pause beats late stage', self.c(bedtime_brightness=50), (True, night), (100, 'pause')),
                ('pause for an app', self.c(brightness=70), (True, noon, None, None, 'mpv'), (100, 'app')),
                ('profile with its own brightness', self.c(brightness=90), (False, noon, candle), (60, 'profile')),
                ('profile beats late stage', self.c(bedtime_brightness=50), (False, night, candle), (60, 'profile')),
                ('profile without one keeps the slider', self.c(brightness=90), (False, noon, reading), (90, None)),
                ('hold beats late stage', self.c(bedtime_brightness=50), (False, night, hold), (100, 'hold')),
                ('hold on a darker slider', self.c(brightness=70), (False, noon, hold), (70, 'hold'))):
            with self.subTest(name):
                percent, why = sunshift.brightness_rule(c, *args)
                self.assertEqual((percent, why), want)
                self.assertEqual(sunshift.target_gamma(c, *args[:4]), percent)  # the very same rule

    def test_pause_until_the_evening_is_the_same_evening(self):
        c = self.c(bedtime_start='15:00')
        noon = self.local(2026, 6, 1, 12, 0)
        self.assertEqual(sunshift.next_evening(noon, c), self.local(2026, 6, 1, 20, 0))
        self.assertEqual(sunshift.tomorrow_evening(noon, c), self.local(2026, 6, 2, 20, 0))

    def test_the_clocks_changing(self):
        # Sun times: the bedtime is on the place's clock. In the hour skipped in spring it starts when the clocks jump;
        # in autumn the first 02:30, and the late stage comes only once.
        for day, start in (((2026, 3, 28), '02:30'), ((2026, 10, 24), '02:30'), ((2026, 3, 28), '23:30'), ((2026, 10, 24), '01:30')):
            with self.subTest(day=day, start=start):
                c = self.c(mode='solar', location=ZURICH, bedtime_start=start)
                evening = sunshift.dated_schedule(c, dt.date(*day))['sunset']
                morning = sunshift.next_morning(evening, c)
                begin = sunshift.bedtime_before(c, morning)
                self.assertTrue(evening < begin < morning)
                self.assertEqual(dt.datetime.fromtimestamp(begin, ZoneInfo('Europe/Zurich')).strftime('%H:%M'),
                                 '03:00' if day == (2026, 3, 28) and start == '02:30' else start)
                shares = [sunshift.late_share(c, t) for t in range(int(evening), int(morning), 300)]
                rising = [a < b for a, b in itertools.pairwise(shares) if a != b]
                self.assertTrue(all(rising), shares)
                self.assertEqual(sunshift.late_share(c, begin + sunshift.BEDTIME_FADE), 1)

    def test_polar_days_and_nights_and_twilight_all_year(self):
        # Whatever the sun does, the colour stays between the late colour and the day, the late stage never comes by
        # day, and it is there half an hour after the bedtime whenever the night itself has fully come.
        for location in (ZURICH, TROMSO, INUVIK, SUN_PLACES[4]):
            tz = ZoneInfo(location['timezone'])
            for changes in (dict(), dict(twilight=True), dict(bedtime_start='01:30'), dict(bedtime_start='18:00')):
                c = self.c(mode='solar', location=location, **changes)
                with self.subTest(place=location['name'], **changes):
                    for hours in range(0, 366 * 24, 7):
                        now = dt.datetime(2026, 1, 1, tzinfo=tz).timestamp() + hours * 3600 + 1
                        events = sunshift.schedule_events(c, now)
                        share = sunshift.schedule_night(c, now, events)
                        late = sunshift.late_share(c, now, events)
                        self.assertTrue(0 <= late <= share, (now, late, share))
                        self.assertTrue(2500 - 1e-6 <= sunshift.schedule_temperature(c, now, events) <= 6500 + 1e-6)

    def test_the_daemon_wakes_for_the_late_fade(self):
        c = self.c(bedtime_brightness=60)
        before = self.local(2026, 6, 1, 22, 0)
        self.assertEqual(sunshift.schedule_wait(c, before), self.local(2026, 6, 1, 23, 0) - before)
        self.assertLessEqual(sunshift.schedule_wait(c, self.local(2026, 6, 1, 23, 15)), 8)
        # Darker only, the colour the same: still woken for each step of the brightness.
        same = self.c(bedtime_night=4000, bedtime_brightness=40)
        self.assertEqual(sunshift.schedule_wait(same, before), self.local(2026, 6, 1, 23, 0) - before)
        self.assertLessEqual(sunshift.schedule_wait(same, self.local(2026, 6, 1, 23, 15)), 30)
        after = self.local(2026, 6, 2, 1, 0)
        self.assertEqual(sunshift.schedule_wait(c, after), self.local(2026, 6, 2, 7, 0) - after)

    def test_status_and_panel_name_it(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.c(bedtime_brightness=70))
        self.assertEqual(sunshift.status_text(dict(late=True)), 'Bedtime · until the morning')
        self.assertEqual(sunshift.status_text(dict(late=True, paused=True, until=-1)), 'Paused · until you resume')
        with mock.patch.object(sunshift.time, 'time', return_value=self.local(2026, 6, 1, 12, 0)):
            data = sunshift.panel_data()
        self.assertEqual(data['bedtime'], dict(start='23:00', kelvin=2500, evening=4000, brightness=70))
        self.assertEqual(min(data['curve']), 2500)  # the curve shows the late stage
        self.assertEqual(data['curve'][23 * 12 + 6], 2500)  # 23:30
        sunshift.set_config(dict(bedtime=False))
        with mock.patch.object(sunshift.time, 'time', return_value=self.local(2026, 6, 1, 12, 0)):
            self.assertIsNone(sunshift.panel_data()['bedtime'])


class ReleaseAuditPause(TempCase):
    """Astra's probes D1, D2, D4, D6 and I2 from the release audit of 14.12. (package 3, A05 A08 A10 A11 A12), on the
    simulated daemon of Asleep and on the program's own functions."""
    Stop, live, sent, local = Asleep.Stop, Asleep.live, Asleep.sent, staticmethod(Asleep.local)

    def status_at(self, seconds, into):
        return (seconds, lambda: into.update(sunshift.read_json(sunshift.RUNTIME / 'status.json', {})), None)

    # ---------------------------------------------------------------- A05 (D2)
    def test_a_pause_with_broken_settings_sets_the_screen_neutral_and_keeps_the_error(self):
        status = {}
        self.live(self.local(2026, 6, 1, 23, 30), seconds=90, brightness=60, happen=[
            (30, lambda: sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(transition='invalid')), 'files'),
            (33, lambda: sunshift.pause_action('pause'), 'files'), self.status_at(80, status)])
        self.assertEqual(self.screen, dict(temperature=6500, identity=True, gamma=100))
        self.assertIs(status.get('paused'), True)
        self.assertEqual((status.get('temperature'), status.get('brightness')), (6500, 100))
        self.assertIn('transition', status.get('error') or '')

    def test_a_pause_with_broken_settings_is_set_again_when_the_screen_was_coloured_behind_it(self):
        # Codex release review 15.12., F-008: with settings that cannot be used, the pause set neutral once and then
        # went by what it had sent. A colour set behind it (hyprsunset's own profile time) stayed, under "Paused".
        status = {}
        later = 40 + sunshift.REASSERT_EVERY + 30
        self.live(self.local(2026, 6, 1, 23, 30), seconds=later + 10, brightness=60, happen=[
            (30, lambda: sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(transition='invalid')), 'files'),
            (33, lambda: sunshift.pause_action('pause'), 'files'),
            (40, lambda: self.screen.update(temperature=4000, identity=False, gamma=60), None),
            self.status_at(later, status)])
        self.assertEqual(self.screen, dict(temperature=6500, identity=True, gamma=100))
        self.assertIs(status.get('paused'), True)
        self.assertIn('transition', status.get('error') or '')

    def test_before_the_pause_broken_settings_leave_the_screen_as_it_was(self):
        # The counter case: no pause, nothing to work out the schedule from, nothing changes and the error is said.
        status = {}
        self.live(self.local(2026, 6, 1, 23, 30), seconds=90, brightness=60, happen=[
            (30, lambda: sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(transition='invalid')), 'files'),
            self.status_at(80, status)])
        self.assertEqual((self.screen['temperature'], self.screen['gamma']), (4000, 60))
        self.assertNotIn('paused', status)
        self.assertIn('transition', status.get('error') or '')

    def test_turning_up_during_a_pause_with_broken_settings_keeps_the_pause_and_ends_the_profile_brightness(self):
        # External review of 2.1, F-005: the slider could not be set in settings that cannot be read, and that error
        # left the round before the pause was set again (paused missing from the status for a round) and before a
        # profile's own dimming ended. The turn-up was used up, so the dimming came back once the file was repaired.
        device = self.tmp / 'backlight/intel_backlight'
        device.mkdir(parents=True)
        (device / 'max_brightness').write_text('100\n')

        def level(percent):
            (device / 'brightness').write_text(f'{percent}\n')
        level(30)

        def broken():
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(transition='invalid'))

        def key():
            sunshift.atomic_json(sunshift.RUNTIME / sunshift.UNDIM_REQUEST, dict(config=sunshift.config_stamp()))
        for name, turn_up, wakes in (('turned up past half', lambda: level(80), None),
                                     ('brightness key at full', key, 'files')):
            with self.subTest(name):
                (sunshift.STATE / 'profile.json').unlink(missing_ok=True)
                level(30)
                seen = []
                self.live(self.local(2026, 6, 1, 23, 30), seconds=60, brightness=60, happen=[
                    (20, lambda: sunshift.profile_action('candlelight'), 'files'), (30, broken, 'files'),
                    (33, lambda: sunshift.pause_action('pause'), 'files'), (50, turn_up, wakes)] + [
                    (at + .5, lambda: seen.append(sunshift.read_json(sunshift.RUNTIME / 'status.json', {})), None)
                    for at in range(45, 58)])
                for status in seen:
                    self.assertIs(status.get('paused'), True, status)
                    self.assertEqual(status.get('brightness'), 100, status)
                    self.assertIn('transition', status.get('error') or '')
                self.assertIs(sunshift.read_json(sunshift.STATE / 'profile.json', {}).get('slider'), True)
                sunshift.pause_action('resume')

    def test_old_searches_leave_also_while_the_settings_are_broken(self):
        # External review of 2.1, F-011: the hourly clean-up came after reading the settings, so with settings that
        # cannot be used a search older than 30 days stayed for as long as they stayed broken.
        path = sunshift.STATE / 'search-cache.json'

        def old_search():
            sunshift.atomic_json(path, {'5:0::old': [time.time() - (solar.SEARCH_CACHE_DAYS + 1) * 86400, [1]]})
        self.live(self.local(2026, 6, 1, 12, 30), seconds=3700, happen=[
            (30, lambda: sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(transition='invalid')), 'files'),
            (31, old_search, None)])
        self.assertFalse(path.exists())

    def test_a_pause_that_cannot_reach_the_screen_is_not_reported_as_one(self):
        status = {}

        def broken(*args):
            raise RuntimeError('hyprsunset does not answer')
        self.live(self.local(2026, 6, 1, 23, 30), seconds=90, happen=[
            (30, lambda: sunshift.atomic_json(sunshift.CONFIG / 'config.json', dict(transition='invalid')), 'files'),
            (32, lambda: setattr(sunshift, 'ipc', broken), None),
            (33, lambda: sunshift.pause_action('pause'), 'files'), self.status_at(80, status)])
        self.assertNotIn('paused', status)
        self.assertIn('transition', status['error'])
        self.assertIn('hyprsunset does not answer', status['error'])

    # ---------------------------------------------------------------- A10 (D1)
    def foreign_brightness(self, start, **changes):
        status = {}
        # Reaching neutral after a warm start restarts hyprsunset: its stand-in is noted in a list of this test's own.
        self.patch(sunshift, '_started', [])
        record = self.live(start, seconds=920, happen=[(30, lambda: self.screen.update(gamma=45), None),
                                                       self.status_at(910, status)], **changes)
        return record, status

    def test_a_full_brightness_set_elsewhere_is_left_alone_and_shown(self):
        # The user's choice of 14.12.: left as it is, but the status says what the screen shows by the next reassertion.
        record, status = self.foreign_brightness(self.local(2026, 6, 1, 12, 30))
        self.assertEqual(self.screen['gamma'], 45)
        self.assertEqual(status['brightness'], 45)
        self.assertNotIn(('gamma', 100), [args for _, args in record.hyprctl])

    def test_a_reduced_brightness_set_elsewhere_is_put_right(self):
        record, status = self.foreign_brightness(self.local(2026, 6, 1, 12, 30), brightness=60)
        self.assertEqual(self.screen['gamma'], 60)
        self.assertEqual(status['brightness'], 60)
        put_right = [when for when, args in record.hyprctl if args == ('gamma', 60) and when > 30]
        self.assertTrue(put_right)
        self.assertLessEqual(put_right[0], 30 + sunshift.REASSERT_EVERY)

    def test_during_a_pause_the_status_names_a_brightness_set_elsewhere(self):
        sunshift.pause_action('pause', 0)
        record, status = self.foreign_brightness(self.local(2026, 6, 1, 23, 30), brightness=60)
        self.assertIs(status['paused'], True)
        self.assertEqual((self.screen['gamma'], status['brightness']), (45, 45))

    def test_the_brightness_is_looked_up_only_at_a_reassertion(self):
        # No tight loop: one look every REASSERT_EVERY seconds.
        record, _ = self.foreign_brightness(self.local(2026, 6, 1, 12, 30))
        looks = [when for when, args in record.hyprctl if args == ('gamma',)]
        self.assertLessEqual(len(looks), 920 // sunshift.REASSERT_EVERY + 2)

    # ---------------------------------------------------------------- A12 (D4)
    def only_copy(self):
        found = list(sunshift.STATE.glob('profile.json.broken*'))
        self.assertEqual(len(found), 1, found)
        return found[0]

    def test_a_damaged_profile_blocks_nothing_and_is_named(self):
        path = sunshift.STATE / 'profile.json'
        for content in (dict(key=[]), dict(key={}), dict(key='no-such-profile'), [1, 2]):
            with self.subTest(content=content):
                [p.unlink() for p in sunshift.STATE.glob('profile.json.broken*')]
                sunshift.atomic_json(path, content) if isinstance(content, dict) else path.write_text(json.dumps(content))
                stamp, profile, c = sunshift.read_round(time.time())
                self.assertIsNone(profile)
                self.assertEqual(sunshift.set_config({'night': 3300})['night'], 3300)
                self.assertEqual(sunshift.profile_problem(), sunshift.PROFILE_DAMAGED)
                self.assertEqual(json.loads(path.read_text()), content)  # not overwritten without a word
                sunshift.profile_action('reading')
                self.assertEqual(sunshift.active_profile(time.time())['key'], 'reading')
                self.assertEqual(json.loads(self.only_copy().read_text()), content)
                self.assertIsNone(sunshift.profile_problem())

    def test_two_damaged_profile_files_in_a_row_leave_two_copies(self):
        path = sunshift.STATE / 'profile.json'
        copies = lambda: sorted(p.name for p in sunshift.STATE.glob('profile.json.broken*'))
        for content in (dict(key=[]), dict(key='no-such-profile')):
            sunshift.atomic_json(path, content)
            sunshift.profile_action('reading')
        names = copies()
        self.assertEqual(len(names), 2)
        self.assertTrue(all(n.startswith('profile.json.broken-') for n in names), names)
        kept = sorted(json.dumps(json.loads((sunshift.STATE / n).read_text())) for n in names)
        self.assertEqual(kept, sorted(json.dumps(c) for c in (dict(key=[]), dict(key='no-such-profile'))))
        self.assertIn('profile.json.broken-<time>', sunshift.PROFILE_DAMAGED)

    def test_damaged_profile_files_are_kept_where_the_folder_takes_no_hard_links_too(self):
        # A folder on a file system without hard links (FAT, some network shares) refuses os.link: the damaged file
        # is renamed to its free name instead of being lost under the new profile.
        path = sunshift.STATE / 'profile.json'
        refused = mock.patch.object(os, 'link', side_effect=PermissionError(1, 'Operation not permitted'))
        with refused:
            for content in (dict(key=[]), dict(key='no-such-profile')):
                sunshift.atomic_json(path, content)
                sunshift.profile_action('reading')
        names = sorted(p.name for p in sunshift.STATE.glob('profile.json.broken*'))
        self.assertEqual(len(names), 2, names)
        kept = sorted(json.dumps(json.loads((sunshift.STATE / n).read_text())) for n in names)
        self.assertEqual(kept, sorted(json.dumps(c) for c in (dict(key=[]), dict(key='no-such-profile'))))

    def test_the_no_hard_links_fallback_never_takes_a_name_that_appears_meanwhile(self):
        # The fallback must claim its name exclusively: a file that appears after any look at the folder is not
        # replaced. The existence check is made blind here, so only an exclusive create can keep the other file.
        path = sunshift.STATE / 'profile.json'
        sunshift.atomic_json(path, dict(key=[]))
        stamp = '20260101-000000'
        taken = sunshift.STATE / f'profile.json.broken-{stamp}'
        taken.write_text('somebody else')
        blind = mock.patch.object(os.path, 'lexists', return_value=False)
        refused = mock.patch.object(os, 'link', side_effect=PermissionError(1, 'Operation not permitted'))
        with refused, blind, mock.patch.object(sunshift.time, 'strftime', return_value=stamp):
            sunshift.set_profile_aside()
        self.assertEqual(taken.read_text(), 'somebody else')
        second = sunshift.STATE / f'profile.json.broken-{stamp}-2'
        self.assertEqual(json.loads(second.read_text()), dict(key=[]))
        self.assertFalse(path.exists())

    def test_a_profile_or_hold_with_unusable_fields_is_named_too(self):
        # opencode review 15.12., F-205: a known key with fields nothing can use ended the hold or profile without a
        # word. Named like any damage, unless its end is readable and over: then nothing is lost.
        path = sunshift.STATE / 'profile.json'
        later = time.time() + 600
        for content in (dict(key='hold'), dict(key='hold', temperature='3300', until=-1),
                        dict(key='hold', temperature=3300, until='soon'), dict(key='hold', temperature=3300, until=True),
                        dict(key='hold', temperature=3300, until=later, mode='weird'),
                        dict(key='hold', temperature=3300, until=later, mode='evening'),  # no start
                        dict(key='hold', temperature=3350, until=later), dict(key='reading'),
                        dict(key='reading', until='soon'), dict(key='hold', temperature='3300', until=1.5),
                        # Astra re-audit 15.12., F-018: an end no calendar holds (milliseconds, not a number) counted
                        # as valid, and the panel then failed on its clock time.
                        dict(key='reading', until=later * 1000), dict(key='hold', temperature=3300, until=later * 1000),
                        dict(key='reading', until=float('inf')), dict(key='hold', temperature=3300, until=float('nan')),
                        dict(key='reading', until=1e300), dict(key='reading', until=-1)):
            with self.subTest(content=content):
                sunshift.atomic_json(path, content)
                [p.unlink() for p in sunshift.STATE.glob('profile.json.broken*')]
                self.assertIsNone(sunshift.active_profile(time.time()))
                self.assertIsNone(sunshift.panel_data()['profile'])  # and the panel still loads
                if content.get('until') == 1.5:  # over long ago: nothing to report
                    self.assertIsNone(sunshift.profile_problem())
                    continue
                self.assertEqual(sunshift.profile_problem(), sunshift.PROFILE_DAMAGED)
                sunshift.hold_action(3000, minutes=30)
                kept = json.loads(self.only_copy().read_text())
                self.assertEqual(repr(kept), repr(content))  # repr: not a number is not equal to itself
                self.assertIsNone(sunshift.profile_problem())

    def test_every_state_sunshift_saves_itself_is_sound(self):
        now = time.time()
        for save in (lambda: sunshift.profile_action('reading'), lambda: sunshift.profile_action('candlelight'),
                     lambda: sunshift.hold_action(3000, minutes=30), lambda: sunshift.hold_action(3000, minutes=0),
                     lambda: sunshift.hold_action(3000, until='evening'), lambda: sunshift.hold_action(3000, until='tomorrow'),
                     lambda: sunshift.hold_action(None), lambda: sunshift.profile_action('off')):
            save()
            self.assertIsNone(sunshift.profile_problem(), (sunshift.STATE / 'profile.json').read_text())
        # Over, with an end only, as versions before 2.1 saved it.
        sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='hold', temperature=3000, until=now - 5))
        self.assertIsNone(sunshift.profile_problem())
        sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key='movie', until=now - 5))
        self.assertIsNone(sunshift.profile_problem())

    def test_valid_profiles_and_holds_work_as_before(self):
        self.assertIsNone(sunshift.profile_problem())  # no file
        sunshift.profile_action('off')
        self.assertIsNone(sunshift.profile_problem())  # {}: no profile
        sunshift.hold_action(3000, minutes=30)
        self.assertEqual(sunshift.active_profile(time.time())['temperature'], 3000)
        self.assertIsNone(sunshift.profile_problem())
        self.assertEqual(list(sunshift.STATE.glob('profile.json.broken*')), [])

    def test_the_daemon_says_the_profile_is_damaged_and_follows_the_schedule(self):
        status = {}
        sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key=[]))
        self.live(self.local(2026, 6, 1, 23, 30), seconds=60, happen=[self.status_at(50, status)])
        self.assertEqual(status['error'], sunshift.PROFILE_DAMAGED)
        self.assertEqual(self.screen['temperature'], 4000)

    def test_the_daemon_says_the_pause_is_damaged_and_follows_the_schedule(self):
        # F-306: an end in milliseconds kept the screen neutral for good, and one too large for a float ended the
        # service. Like the damaged profile: named in the status, and the schedule goes on.
        for until in (1800000000000, 10 ** 400, float('inf'), None):
            with self.subTest(until=until):
                status = {}
                sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=until))
                self.live(self.local(2026, 6, 1, 23, 30), seconds=60, happen=[self.status_at(50, status)])
                self.assertEqual(status['error'], sunshift.PAUSE_DAMAGED)
                self.assertEqual((status['paused'], status['until']), (False, 0))
                self.assertEqual(self.screen['temperature'], 4000)

    def test_a_damaged_profile_is_named_before_a_damaged_pause(self):
        status = {}
        sunshift.atomic_json(sunshift.STATE / 'profile.json', dict(key=[]))
        sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=1800000000000))
        self.live(self.local(2026, 6, 1, 23, 30), seconds=60, happen=[self.status_at(50, status)])
        self.assertEqual(status['error'], sunshift.PROFILE_DAMAGED)
        self.assertEqual(self.screen['temperature'], 4000)

    # ---------------------------------------------------------------- A11 (D6)
    def zone(self, name):
        self.addCleanup(time.tzset)
        self.env(TZ=name)
        time.tzset()

    def late(self, **changes):
        c = sunshift.validate(dict(bedtime=True, bedtime_brightness=60, brightness=100) | changes)
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', c)
        return c

    def test_a_brightness_set_late_counts_for_that_night_only_when_the_evening_moves_earlier(self):
        self.zone('UTC')
        c = self.late(bedtime_start='19:00')
        clock = self.local(2026, 1, 1, 23, 55)
        self.assertTrue(sunshift.note_late_brightness(c, clock))
        updated = sunshift.set_config(dict(evening='17:00'), now=clock)
        self.assertTrue(sunshift.late_brightness_set(self.local(2026, 1, 2, 3, 0), updated))  # still that night
        following = self.local(2026, 1, 2, 19, 45)
        self.assertFalse(sunshift.late_brightness_set(following, updated))
        self.assertEqual(sunshift.schedule_gamma(updated, following), updated['bedtime_brightness'])

    def test_a_brightness_set_late_counts_for_that_night_only_when_the_evening_moves_later(self):
        self.zone('UTC')
        c = self.late(bedtime_start='23:00')
        clock = self.local(2026, 1, 1, 23, 30)
        self.assertTrue(sunshift.note_late_brightness(c, clock))
        updated = sunshift.set_config(dict(evening='21:00'), now=clock)
        self.assertTrue(sunshift.late_brightness_set(self.local(2026, 1, 2, 0, 30), updated))  # after midnight
        following = self.local(2026, 1, 2, 23, 45)
        self.assertFalse(sunshift.late_brightness_set(following, updated))
        self.assertEqual(sunshift.schedule_gamma(updated, following), 60)

    def test_a_brightness_set_late_ends_with_the_next_evening_across_a_clock_change(self):
        self.zone('Europe/Berlin')  # summer time begins on 29.03.2026
        c = self.late(bedtime_start='23:00')
        clock = self.local(2026, 3, 28, 23, 30)
        self.assertTrue(sunshift.note_late_brightness(c, clock))
        self.assertTrue(sunshift.late_brightness_set(self.local(2026, 3, 29, 3, 30), c))
        self.assertEqual(sunshift.schedule_gamma(c, self.local(2026, 3, 29, 3, 30)), 100)
        self.assertFalse(sunshift.late_brightness_set(self.local(2026, 3, 29, 23, 30), c))
        self.assertEqual(sunshift.schedule_gamma(c, self.local(2026, 3, 29, 23, 59)), 60)

    def test_a_brightness_set_late_ends_with_the_evening_of_a_new_place(self):
        # Moved far west: the evening of the new place, not the old end saved, closes the night.
        self.zone('UTC')
        place = dict(name='Example', latitude=60.17, longitude=24.94, timezone='Europe/Helsinki')
        c = self.late(bedtime_start='23:00', mode='solar', location=place)
        clock = self.local(2026, 1, 1, 21, 30)
        self.assertTrue(sunshift.note_late_brightness(c, clock))
        west = dict(name='Far west', latitude=21.3, longitude=-157.8, timezone='Pacific/Honolulu')
        updated = sunshift.set_config(dict(location=west), now=clock)
        evening = sunshift.next_evening(clock, updated)
        self.assertTrue(sunshift.late_brightness_set(evening - 60, updated))
        self.assertFalse(sunshift.late_brightness_set(evening + 60, updated))

    def test_a_note_from_before_keeps_its_end(self):
        clock = self.local(2026, 1, 1, 23, 55)
        sunshift.atomic_json(sunshift.STATE / sunshift.LATE_BRIGHTNESS, dict(until=clock + 3600))
        self.assertTrue(sunshift.late_brightness_set(clock, self.late()))
        self.assertFalse(sunshift.late_brightness_set(clock + 3600, self.late()))

    # ---------------------------------------------------------------- A08 (I2)
    def running(self):
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=time.time()))

    def test_a_preview_asked_for_before_a_pause_does_not_come_back(self):
        self.running()
        asked = time.time()
        sunshift.preview_action(3500, asked=asked)
        for end, pausing in ((lambda: sunshift.pause_action('pause'), True),
                             (lambda: sunshift.profile_action('reading'), True),
                             (lambda: sunshift.hold_action(3000), False),  # a hold ends the pause
                             (lambda: sunshift.preview_action('off'), False)):
            with self.subTest(end=end):
                end()
                self.assertEqual(sunshift.preview_action(3000, asked=asked), dict(late=True))  # the slow one
                self.assertIsNone(sunshift.active_preview(time.time()))
                self.assertIs(sunshift.paused(sunshift.read_pause(), time.time()), pausing)

    def test_a_preview_asked_for_after_the_pause_shows(self):
        self.running()
        sunshift.pause_action('pause')
        later = time.time() + .01
        self.assertEqual(sunshift.preview_action(3000, asked=later)['temperature'], 3000)
        self.assertEqual(sunshift.active_preview(time.time())['temperature'], 3000)
        sunshift.pause_action('resume')
        self.assertEqual(sunshift.preview_action(2800)['temperature'], 2800)  # the wheel: no ask time, as before

    def test_an_end_noted_in_the_future_does_not_block_previews(self):
        # The wall clock was set back after the pause.
        self.running()
        sunshift.atomic_json(sunshift.RUNTIME / sunshift.PREVIEW_ENDED, dict(at=time.time() + 3600))
        self.assertEqual(sunshift.preview_action(3000, asked=time.time())['temperature'], 3000)

    def test_a_slider_taken_again_shows_its_colour_though_the_end_before_it_ran_late(self):
        # 27.12.: "preview off" carries the moment the slider was let go. Noted with the time it ran, it left out the
        # colour of the next drag, asked for while it was on its way.
        self.running()
        now = time.time()
        sunshift.preview_action(3000, asked=now - 3)
        sunshift.preview_action('off', asked=now - 2)
        self.assertIsNone(sunshift.active_preview(time.time()))
        self.assertEqual(sunshift.preview_action(2900, asked=now - 2.5), dict(late=True))
        self.assertEqual(sunshift.preview_action(2800, asked=now - 1)['temperature'], 2800)

    def test_a_slider_let_go_leaves_a_colour_asked_for_after_it(self):
        # Review of 2.5, F-006: the end waits for the slider's own command, and a preview from a terminal came meanwhile.
        self.running()
        left = time.time() - 1
        for asked in (None, left + .5, float('nan')):
            with self.subTest(asked=asked):
                (sunshift.RUNTIME / sunshift.PREVIEW_ENDED).unlink(missing_ok=True)
                sunshift.preview_action(3000, asked=asked)
                sunshift.preview_action('off', asked=left)
                self.assertEqual(sunshift.active_preview(time.time())['temperature'], 3000)
                sunshift.preview_action('off')  # one that names no time, and a pause, end every colour
                self.assertIsNone(sunshift.active_preview(time.time()))
        # One noted for later than now is from before the clock was set back.
        sunshift.atomic_json(sunshift.RUNTIME / sunshift.PREVIEW, dict(temperature=3000, until=time.time() + 9, asked=time.time() + 3600))
        sunshift.preview_action('off', asked=left)
        self.assertIsNone(sunshift.active_preview(time.time()))

    def test_a_command_that_waited_leaves_a_colour_asked_for_after_the_click(self):
        # Re-audit of 2.5, F-006: a command of the panel or the bar waits while another runs (a place looked up over
        # Wi-Fi). A colour shown meanwhile, from a terminal or with the slider taken again, came after it and stays.
        self.running()
        self.zone('UTC')
        hold, pause = (lambda: sunshift.hold_action(3400, 30)), (lambda: sunshift.pause_action('pause', 30))
        for prepare, words in ((hold, ('hold', 'colour', '3000')), (hold, ('hold', 'pause')), (hold, ('hold', 'extend')), (hold, ('hold', 'off')),
                               (pause, ('hold', 'colour', '3000')), (pause, ('hold', '3000')), (pause, ('resume',)), (pause, ('extend',)),
                               (pause, ('toggle',)), (pause, ('evening',)), (pause, ('brightness', 'down')), (hold, ('profile', 'reading')),
                               (hold, ('profile', 'off')), (hold, ('warmer',)), (lambda: sunshift.hold_action(6400, 30), ('cooler', '1'))):
            with self.subTest(words=words):
                # By day, so that the wheel holds a colour.
                clock = self.local(2026, 6, 1, 12, 0)
                with mock.patch.object(sunshift.time, 'time', lambda: clock):
                    self.running()
                    for shown, stays in ((clock - 1, True), (clock - 3, False)):
                        prepare()
                        (sunshift.RUNTIME / sunshift.PREVIEW_ENDED).unlink(missing_ok=True)
                        sunshift.preview_action(2700, asked=shown)
                        with mock.patch.object(sys, 'argv', ['sunshift', *words, '--asked', str(clock - 2)]), contextlib.redirect_stdout(io.StringIO()):
                            sunshift.main()
                        self.assertIs(sunshift.active_preview(clock) is not None, stays)
                        # Noted for the moment of the click: one from before it, still on its way, comes too late.
                        self.assertEqual(sunshift.preview_action(2700, asked=clock - 2.5), dict(late=True))
                        self.assertEqual(sunshift.preview_action(2700, asked=clock - 1.5)['temperature'], 2700)

    def test_a_slider_let_go_does_not_take_back_a_later_end(self):
        self.running()
        now = time.time()
        sunshift.pause_action('pause')
        sunshift.preview_action('off', asked=now - 2)
        self.assertEqual(sunshift.preview_action(2800, asked=now - 1), dict(late=True))  # from before the pause
        # An end from the future (the clock was set back) or a time that is none does not stay.
        for noted, asked in ((time.time() + 3600, time.time()), (None, float('nan')), (None, float('-inf')), (None, time.time() + 3600)):
            with self.subTest(noted=noted, asked=asked):
                sunshift.atomic_json(sunshift.RUNTIME / sunshift.PREVIEW_ENDED, dict(at=noted))
                before = time.time()
                sunshift.preview_action('off', asked=asked)
                at = sunshift.read_json(sunshift.RUNTIME / sunshift.PREVIEW_ENDED, {})['at']
                self.assertTrue(before - 1 <= at <= time.time(), at)

    def test_quit_lets_no_waiting_preview_back(self):
        self.running()
        asked = time.time()
        sunshift.end_preview()  # what quit_sunshift does, as it ends
        sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=time.time()))  # started again at once
        self.assertEqual(sunshift.preview_action(3000, asked=asked), dict(late=True))

    def test_the_command_line_takes_the_ask_time(self):
        self.running()
        sunshift.pause_action('pause')
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['sunshift', 'preview', '3000', '--asked', str(time.time() - 5)]), \
                contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            sunshift.main()
        self.assertIs(json.loads(out.getvalue())["late"], True)

    # ---------------------------------------------------------------- F-303: the wheel and a pause
    def words(self, *words):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['sunshift', *words]), contextlib.redirect_stdout(out), \
                contextlib.suppress(SystemExit):
            sunshift.main()
        return json.loads(out.getvalue())

    def pause_right_after_the_save(self):
        """A pause that overtakes a wheel step: it lands between the step's save and its preview, as soon as the step
        lets go of the settings lock."""
        change = sunshift.change_config

        def interleave(save):
            saved = change(save)
            sunshift.pause_action('pause')
            return saved
        return mock.patch.object(sunshift, 'change_config', interleave)

    def test_a_wheel_step_overtaken_by_a_pause_shows_no_preview(self):
        # F-303: the step was turned before the right-click, and its process got to the preview after the pause.
        now = self.local(2026, 1, 1, 22, 0)
        with mock.patch.object(sunshift.time, 'time', return_value=now), self.pause_right_after_the_save():
            self.running()
            result = sunshift.night_step(1, asked=now - 1)
            self.assertIs(result['preview'], False)
            self.assertEqual(sunshift.load_config()['night'], 3900)  # saved all the same
            self.assertTrue(sunshift.paused(sunshift.read_pause(), now))
            self.assertIsNone(sunshift.active_preview(now))
        with mock.patch.object(sunshift.time, 'time', return_value=now + 1):
            self.assertIs(sunshift.night_step(1, asked=now + 1)['preview'], True)  # turned after the pause: shown over it
            self.assertEqual(sunshift.active_preview(now + 1)['temperature'], 3800)

    def test_a_wheel_step_without_an_ask_time_counts_from_its_start(self):
        # From a terminal, or under an older service: no --asked. The step still knows when it started, so a pause
        # that overtakes it wins.
        ticks = itertools.count()
        base = self.local(2026, 1, 1, 22, 0)
        with mock.patch.object(sunshift.time, 'time', lambda: base + next(ticks) / 1000), self.pause_right_after_the_save():
            self.running()
            result = sunshift.night_step(1)
            self.assertIs(result['preview'], False)
            self.assertIsNone(sunshift.active_preview(sunshift.time.time()))
            self.assertEqual(sunshift.load_config()['night'], 3900)
            self.assertTrue(sunshift.paused(sunshift.read_pause(), sunshift.time.time()))

    def test_the_command_line_takes_the_ask_time_of_a_wheel_step(self):
        self.running()
        sunshift.pause_action('pause')
        self.assertIs(self.words('warmer', '--asked', str(time.time() - 5))['preview'], False)
        self.assertIsNone(sunshift.active_preview(time.time()))
        self.assertIs(self.words('cooler', '--asked', str(time.time() + .01))['preview'], True)
        self.assertEqual(sunshift.active_preview(time.time())['temperature'], 4000)

    def test_a_preview_or_wheel_step_from_the_command_line_after_a_pause_shows(self):
        # What the details promise ("a preview shows over a pause"), for a script that pauses and then previews: the
        # commands of the bar carry no ask time of their own (F-303, S1).
        self.running()
        sunshift.pause_action('pause')
        self.assertEqual(self.words('preview', '3000')['temperature'], 3000)
        sunshift.pause_action('extend', 5)
        answer = self.words('warmer')
        self.assertIs(answer['preview'], True)
        self.assertEqual(sunshift.active_preview(time.time())['temperature'], answer['kelvin'])

    def test_by_day_a_wheel_step_from_before_the_pause_shows_no_preview(self):
        # Turned by day to hold a colour, run after the pause: during a pause the wheel changes the evening colour.
        # No preview comes back over the pause. That such a step, already started when the pause came, still changes
        # the evening colour is a known rest (the bar drops the steps that had not started yet).
        now = self.local(2026, 6, 1, 12, 0)
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            self.running()
            self.assertEqual(sunshift.night_step(1, now=now, asked=now)['step'], 'hold')
            sunshift.pause_action('pause')
            late = sunshift.night_step(2, now=now, asked=now - 1)
            self.assertEqual((late['step'], late['preview']), ('evening', False))
            self.assertIsNone(sunshift.active_preview(now))
            self.assertTrue(sunshift.paused(sunshift.read_pause(), now))


class Repair(TempCase):
    """FEAT-202: a settings file that cannot be used is set aside by one click and Sunshift starts over with the
    defaults, with both consents off (user's choice after the final review of 2.1)."""

    def setUp(self):
        super().setUp()
        # The copies are named by the local time, whatever zone this computer is in (GitHub's runners: UTC).
        self.addCleanup(time.tzset)
        self.env(TZ='Europe/Zurich')
        time.tzset()

    def settings(self):
        return sunshift.CONFIG / 'config.json'

    def backups(self):
        return sorted(p.name for p in sunshift.CONFIG.glob('config.json.broken-*'))

    def words(self, *words):
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['sunshift', *words]), contextlib.redirect_stdout(out), \
                contextlib.suppress(SystemExit):
            sunshift.main()
        return json.loads(out.getvalue())

    def test_repair_keeps_a_night_workers_schedule(self):
        for morning, evening, fade in [('20:00', '07:00', 60), ('20:15', '06:50', 90), ('20:00', '20:15', 5)]:
            with self.subTest(morning=morning, evening=evening):
                good = config(morning=morning, evening=evening, transition=fade, day=3000, night=2500)
                sunshift.atomic_json(self.settings(), good | dict(brightness=101, osm_search=True))
                sunshift.repair_config()
                self.assertEqual(sunshift.load_config(), sunshift.validate(good))
                self.assertEqual(sunshift.config_reset(), ['Brightness'])

    def test_a_file_that_is_no_json_is_kept_beside_and_the_defaults_start(self):
        self.settings().parent.mkdir(parents=True)
        self.settings().write_text('{ not json')
        done = sunshift.repair_config(now=at('Europe/Zurich', 2026, 12, 17, 19, 1, 2))
        name = 'config.json.broken-20261217-190102'
        self.assertEqual(self.backups(), [name])
        self.assertEqual((sunshift.CONFIG / name).read_text(), '{ not json')
        self.assertEqual(done['backup'], name)
        self.assertIn(name, done['note'])
        self.assertEqual(sunshift.read_config(), sunshift.DEFAULT)
        self.assertFalse(sunshift.panel_data()['config_unreadable'])

    def test_a_value_that_does_not_pass_is_repaired_too(self):
        sunshift.atomic_json(self.settings(), dict(night=7000, mode='solar'))
        sunshift.repair_config()
        self.assertEqual(json.loads((sunshift.CONFIG / self.backups()[0]).read_text()), dict(night=7000, mode='solar'))
        self.assertEqual(sunshift.load_config(), sunshift.DEFAULT)

    def test_a_value_that_does_not_pass_costs_only_itself(self):
        # One bad time must not throw away the place, the pause list and the rest (release audit, repair-behaelt).
        place = dict(name='Zurich', latitude=47.37, longitude=8.54, timezone='Europe/Zurich')
        sunshift.atomic_json(self.settings(), dict(evening='25:99', night=3000, brightness=70, pause_apps=['gimp', 'mpv'],
                                                   location=place, mode='solar', twilight=True, hints=False))
        done = sunshift.repair_config()
        saved = sunshift.load_config()
        self.assertEqual(saved['evening'], sunshift.DEFAULT['evening'])
        self.assertEqual((saved['night'], saved['brightness'], saved['pause_apps']), (3000, 70, ['gimp', 'mpv']))
        self.assertEqual((saved['mode'], saved['twilight'], saved['hints']), ('solar', True, False))
        self.assertEqual(saved['location']['name'], 'Zurich')
        self.assertIn('Evening starts', done['note'])
        self.assertNotIn('Evening colour', done['note'])
        self.assertEqual(json.loads((sunshift.CONFIG / self.backups()[0]).read_text())['evening'], '25:99')

    def test_a_value_that_only_fails_beside_another_is_kept_when_the_other_goes(self):
        # day=3000 is fine with night=2500, so the pair in the file is kept as long as both pass in the end
        sunshift.atomic_json(self.settings(), dict(day=3000, night=2500, transition=999))
        done = sunshift.repair_config()
        saved = sunshift.load_config()
        self.assertEqual((saved['day'], saved['night'], saved['transition']), (3000, 2500, sunshift.DEFAULT['transition']))
        self.assertIn('reset to the default: Fade.', done['note'])

    def test_a_mode_without_a_place_is_reset_and_the_rest_stays(self):
        sunshift.atomic_json(self.settings(), dict(mode='solar', location=dict(name='x'), night=3100))
        sunshift.repair_config()
        saved = sunshift.load_config()
        self.assertEqual((saved['mode'], saved['location'], saved['night']), ('manual', None, 3100))

    def test_a_file_whose_only_flaw_is_a_consent_does_not_say_everything_was_lost(self):
        for bad in (dict(auto_locate='yes'), dict(osm_search=1)):
            with self.subTest(bad=bad):
                sunshift.atomic_json(self.settings(), dict(bad, night=3000))
                done = sunshift.repair_config()
                saved = sunshift.load_config()
                self.assertEqual((saved['night'], saved['auto_locate'], saved['osm_search']), (3000, False, False))
                self.assertNotIn('starts over', done['note'])
                self.assertIn('Every setting that was fine stays', done['note'])
                self.assertNotIn('reset to the default', done['note'])

    def test_a_file_that_ends_up_as_the_defaults_says_it_starts_over(self):
        sunshift.atomic_json(self.settings(), dict(auto_locate='yes'))
        self.assertIn('starts over', sunshift.repair_config()['note'])

    def test_the_consents_stay_off_while_the_rest_is_kept(self):
        sunshift.atomic_json(self.settings(), dict(evening='25:99', auto_locate=True, osm_search=True, night=3000))
        sunshift.repair_config()
        saved = sunshift.load_config()
        self.assertEqual((saved['auto_locate'], saved['osm_search'], saved['night']), (False, False, 3000))

    def test_both_consents_are_off_after_the_repair_whatever_the_old_file_said(self):
        # G2: never silently on. The broken file asked for Wi-Fi location and OpenStreetMap; the repair does not.
        sunshift.atomic_json(self.settings(), dict(night=7000, auto_locate=True, osm_search=True))
        self.assertTrue(sunshift.panel_data()['config']['auto_locate'])
        sunshift.repair_config()
        data = sunshift.panel_data()
        self.assertEqual((data['config']['auto_locate'], data['config']['osm_search']), (False, False))
        self.assertEqual((sunshift.wifi_allowed(), sunshift.osm_search()), (False, False))
        self.assertFalse(data['consent_unknown'])

    def german(self):
        path = self.tmp / 'language'
        path.write_text('de\n')
        self.env(OMARCHY_LANGUAGE_FILE=str(path))

    def test_the_note_names_the_reset_values_with_the_words_of_the_panel_not_the_keys(self):
        sunshift.atomic_json(self.settings(), dict(evening='25:99', bedtime_night=1, night=3000, brightness=70))
        done = sunshift.repair_config()
        self.assertIn('reset to the default: Evening starts, Late colour.', done['note'])
        for key in ('evening', 'bedtime_night'):
            self.assertNotIn(key, done['note'])
        self.assertEqual(done['reset'], ['Evening starts', 'Late colour'])

    def test_the_note_is_german_in_the_german_panel_with_no_key_left_in_it(self):
        self.german()
        sunshift.atomic_json(self.settings(), dict(evening='25:99', bedtime_night=1, night=3000))
        said = self.words('repair')['note']
        self.assertIn('auf den Grundwert zurückgesetzt wurden: Abend beginnt, Spätfarbe.', said)
        for key in ('evening', 'bedtime_night', 'reset'):
            self.assertNotIn(key, said)

    def test_every_setting_has_a_name_in_both_languages(self):
        for key in sunshift.DEFAULT:
            self.assertIn(key, sunshift.SETTING_NAMES)
        self.assertEqual(set(sunshift.SETTING_NAMES), set(sunshift.DEFAULT))
        self.assertEqual(len(set(sunshift.SETTING_NAMES.values())), len(sunshift.SETTING_NAMES))

    def test_what_was_reset_stays_in_the_panel_data_after_the_note_is_gone(self):
        sunshift.atomic_json(self.settings(), dict(evening='25:99', night=3000))
        self.assertEqual(sunshift.panel_data()['config_reset'], [])
        sunshift.repair_config()
        self.assertEqual(sunshift.panel_data()['config_reset'], ['Evening starts'])
        self.german()
        self.assertEqual(sunshift.panel_data()['config_reset'], ['Abend beginnt'])

    def test_a_reset_setting_is_named_only_while_it_still_holds_the_default(self):
        sunshift.atomic_json(self.settings(), dict(evening='25:99', night=3000, bedtime_night=1))
        sunshift.repair_config()
        self.assertEqual(sunshift.panel_data()['config_reset'], ['Evening starts', 'Late colour'])
        sunshift.set_config(dict(evening='21:30'))  # the user set one of them again
        self.assertEqual(sunshift.panel_data()['config_reset'], ['Late colour'])
        sunshift.set_config(dict(bedtime_night=2800))  # and the other: the line has nothing left to name
        self.assertEqual(sunshift.panel_data()['config_reset'], [])
        self.assertIsNotNone(sunshift.panel_data()['config_backup'])  # the kept-copy line stays

    def test_the_names_of_the_two_flags_are_the_words_the_panel_shows(self):
        self.assertEqual(sunshift.SETTING_NAMES['preview_tried'], 'Day preview hint')
        self.assertEqual(sunshift.SETTING_NAMES['place_later'], 'Keep fixed times')
        self.german()
        self.assertEqual(sunshift.setting_names(['preview_tried', 'place_later']),
                         ['Hinweis zur Tagesvorschau', 'Feste Zeiten behalten'])

    def test_the_panel_data_names_nothing_for_a_copy_that_is_no_settings_object(self):
        self.settings().parent.mkdir(parents=True)
        self.settings().write_text('{ not json')
        sunshift.repair_config()
        self.assertEqual(sunshift.panel_data()['config_reset'], [])
        self.settings().write_text('[1]')
        sunshift.repair_config()
        self.assertEqual(sunshift.panel_data()['config_reset'], [])

    def test_kept_values_that_equal_the_defaults_do_not_say_it_starts_over(self):
        # Only the evening is wrong; the night colour is the default's own value. The file did not start over:
        # what was fine stays, and the one setting that was reset is named.
        sunshift.atomic_json(self.settings(), dict(evening='25:99', night=sunshift.DEFAULT['night']))
        done = sunshift.repair_config()
        self.assertNotIn('starts over', done['note'])
        self.assertIn('Every setting that was fine stays', done['note'])
        self.assertIn('reset to the default: Evening starts.', done['note'])

    def test_a_file_in_which_nothing_passes_says_it_starts_over_and_still_names_what_was_reset(self):
        sunshift.atomic_json(self.settings(), dict(evening='25:99', night=7000))
        done = sunshift.repair_config()
        self.assertIn('starts over', done['note'])
        self.assertNotIn('Every setting that was fine stays', done['note'])
        self.assertEqual(sunshift.panel_data()['config_reset'], ['Evening starts', 'Evening colour'])

    def test_a_backup_is_never_overwritten(self):
        now = at('Europe/Zurich', 2026, 12, 17, 19, 1, 2)
        self.settings().parent.mkdir(parents=True)
        for text in ('{ first', '{ second', '{ third'):
            self.settings().write_text(text)
            sunshift.repair_config(now=now)
        self.assertEqual(self.backups(), ['config.json.broken-20261217-190102', 'config.json.broken-20261217-190102-2',
                                          'config.json.broken-20261217-190102-3'])
        self.assertEqual([(sunshift.CONFIG / b).read_text() for b in self.backups()], ['{ first', '{ second', '{ third'])

    def test_only_real_repair_copies_are_named_in_numeric_order(self):
        for _ in range(10):
            sunshift.atomic_json(self.settings(), {'night': 9000})
            newest = sunshift.repair_config(now=1800000000)['backup']
        (sunshift.CONFIG / 'config.json.broken-20991231-235959').symlink_to(self.settings())
        (sunshift.CONFIG / 'config.json.broken-notes').write_text('not a repair')
        self.assertTrue(newest.endswith('-10'))
        self.assertEqual(sunshift.newest_config_backup(), newest)
        self.assertEqual(sunshift.config_reset(), ['Evening colour'])

    def test_a_good_file_is_not_touched_and_it_is_said(self):
        sunshift.atomic_json(self.settings(), config(night=3000))
        before = self.settings().read_bytes()
        with self.assertRaisesRegex(ValueError, 'fine'):
            sunshift.repair_config()
        self.assertEqual((self.settings().read_bytes(), self.backups()), (before, []))
        self.settings().unlink()  # no file at all is the first start, also nothing to repair
        with self.assertRaisesRegex(ValueError, 'fine'):
            sunshift.repair_config()
        self.assertFalse(self.settings().exists())

    @unittest.skipIf(os.geteuid() == 0, 'root can write to any folder')
    def test_a_folder_that_cannot_be_written_changes_nothing_and_says_so(self):
        self.settings().parent.mkdir(parents=True)
        self.settings().write_text('{')
        self.settings().parent.chmod(0o500)
        self.addCleanup(self.settings().parent.chmod, 0o700)
        with self.assertRaisesRegex(ValueError, 'Nothing was changed'):
            sunshift.repair_config()
        self.assertEqual((self.settings().read_text(), self.backups()), ('{', []))

    def test_a_failed_write_of_the_defaults_leaves_the_file_and_no_stray_copy(self):
        self.settings().parent.mkdir(parents=True)
        self.settings().write_text('{')

        def full(path, data, *read):
            raise OSError(28, 'No space left on device')
        self.patch(sunshift, 'atomic_json', full)
        with self.assertRaisesRegex(ValueError, r'No space left on device\). Nothing was changed'):
            sunshift.repair_config()
        self.assertEqual((self.settings().read_text(), self.backups()), ('{', []))

    def test_a_folder_in_the_place_of_the_file_changes_nothing(self):
        self.settings().mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, 'Nothing was changed'):
            sunshift.repair_config()
        self.assertTrue(self.settings().is_dir())
        self.assertEqual(self.backups(), [])

    def test_a_linked_file_stays_a_link(self):
        # Dotfiles keep the settings elsewhere and link them: the repair writes through the link, as every save does.
        target = self.tmp / 'dotfiles' / 'config.json'
        target.parent.mkdir(parents=True)
        target.write_text('{')
        self.settings().parent.mkdir(parents=True)
        self.settings().symlink_to(target)
        sunshift.repair_config()
        self.assertTrue(self.settings().is_symlink())
        self.assertEqual(json.loads(target.read_text()), sunshift.DEFAULT)
        self.assertEqual((sunshift.CONFIG / self.backups()[0]).read_text(), '{')

    def test_the_panel_names_the_newest_copy_and_none_without_one(self):
        self.assertIsNone(sunshift.panel_data()['config_backup'])
        self.settings().parent.mkdir(parents=True)
        self.settings().write_text('{')
        sunshift.repair_config(now=at('Europe/Zurich', 2026, 12, 17, 19, 1, 2))
        self.settings().write_text('{')
        sunshift.repair_config(now=at('Europe/Zurich', 2026, 12, 18, 8, 0, 0))
        self.assertEqual(sunshift.panel_data()['config_backup'], 'config.json.broken-20261218-080000')

    def test_the_command_answers_for_the_panel_and_a_refusal_is_a_message(self):
        self.settings().parent.mkdir(parents=True)
        self.settings().write_text('{')
        done = self.words('repair')
        self.assertEqual((done['ok'], done['backup']), (True, self.backups()[0]))
        self.assertIn('Wi-Fi location and OpenStreetMap are off', done['note'])
        refused = self.words('repair')  # now fine: the answer says so and changes nothing
        self.assertEqual(refused['ok'], False)
        self.assertIn('fine', refused['error'])
        self.assertEqual(len(self.backups()), 1)

    def test_the_command_takes_no_value(self):
        self.assertNotEqual(self.main_code('repair', 'now'), 0)

    def main_code(self, *args):
        with mock.patch.object(sys, 'argv', ['sunshift', *args]), contextlib.redirect_stderr(io.StringIO()):
            try:
                sunshift.main()
            except SystemExit as exit_:
                return exit_.code
        return 0
