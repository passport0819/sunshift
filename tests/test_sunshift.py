import datetime as dt
import fcntl
import json
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from common import ROOT, TempCase, solar, sunshift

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

    def test_pause_apps(self):
        for value in ('gimp', [''], [5], ['x' * 121], [f'a{n}' for n in range(51)], None, [' ']):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config(pause_apps=value)
        self.assertEqual(config(pause_apps=['Gimp', ' gimp ', 'mpv'])['pause_apps'], ['Gimp', 'mpv'])

    def test_choosing_a_suggestion_drops_its_source(self):
        c = sunshift.set_config(dict(location=ZURICH | dict(source='weather'), mode='solar'))
        self.assertEqual(c['location'], ZURICH)

    def test_reykjavik_can_be_chosen(self):
        self.assertEqual(sunshift.set_config(dict(location=REYKJAVIK, mode='solar'))['mode'], 'solar')


class Locking(TempCase):
    def assert_unlocked(self):
        with (sunshift.STATE / 'config.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises if someone holds it

    def test_wifi_refresh_keeps_a_change_made_meanwhile(self):
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', config(auto_locate=True, mode='solar', location=ZURICH))
        slow, go = threading.Event(), threading.Event()
        real = sunshift.solar_settings

        def settings(c):
            if threading.current_thread().name == 'relocate':
                slow.set()
                go.wait(10)
            return real(c)
        elsewhere = ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)
        self.patch(sunshift, 'solar_settings', settings)
        self.patch(solar, 'locate_wifi', lambda: elsewhere)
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

        def lookup():
            sunshift.set_config(dict(auto_locate=False))
            return ZURICH | dict(name='Bern', latitude=46.95, longitude=7.45)
        self.patch(solar, 'locate_wifi', lookup)
        sunshift.relocate()
        self.assertEqual((sunshift.load_config()['auto_locate'], sunshift.load_config()['location']), (False, ZURICH))

    def test_network_lookup_does_not_hold_the_lock(self):
        sunshift.STATE.mkdir(parents=True)

        def lookup():
            self.assert_unlocked()
            return ZURICH
        self.patch(solar, 'locate_wifi', lookup)
        self.assertTrue(sunshift.set_config(dict(auto_locate=True))['auto_locate'])
        sunshift.relocate()

    def test_lock_is_released_after_an_error(self):
        with self.assertRaises(ValueError):
            sunshift.set_config(dict(night=99))
        self.assert_unlocked()


class Schedule(TempCase):
    def test_night_share(self):
        c = config(morning='07:00', evening='20:00', transition=60)
        for hour, minute, share in ((12, 0, 0), (20, 30, .5), (21, 0, 1), (3, 0, 1), (7, 30, .5), (8, 0, 0)):
            now = dt.datetime(2026, 3, 3, hour, minute).timestamp()
            with self.subTest(hour=hour, minute=minute):
                self.assertAlmostEqual(sunshift.schedule_night(c, now), share)

    def test_brightness_follows_the_schedule_and_the_pause(self):
        c = config(morning='07:00', evening='20:00', transition=60, brightness=60)
        noon, half, night = (dt.datetime(2026, 3, 3, h, m).timestamp() for h, m in ((12, 0), (20, 30), (23, 0)))
        self.assertEqual(sunshift.target_gamma(c, False, noon), 100)
        self.assertAlmostEqual(sunshift.target_gamma(c, False, half), 80)
        self.assertEqual(sunshift.target_gamma(c, False, night), 60)
        self.assertEqual(sunshift.target_gamma(c, True, night), 100)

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

    def test_tomorrow_with_evening_at_midnight(self):
        c = config(evening='00:00', morning='08:00')
        now = dt.datetime(2026, 6, 21, 12, 0).timestamp()
        self.assertEqual(dt.datetime.fromtimestamp(sunshift.tomorrow_evening(now, c)), dt.datetime(2026, 6, 22, 0, 0))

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

    def test_status_is_short_enough_for_the_panel(self):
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


class Pause(TempCase):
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


class WaitForScreens(unittest.TestCase):
    def test_focus_change_ends_the_wait(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        self.addCleanup(ours.close)
        theirs.sendall(b'activewindow>>mpv,film\n')
        started = time.monotonic()
        sock, added = sunshift.wait_for_screens(ours, 30, sunshift.Watch())
        self.assertLess(time.monotonic() - started, 10)
        self.assertIs(sock, ours)
        self.assertFalse(added)

    def test_closed_socket(self):
        ours, theirs = socket.socketpair()
        theirs.close()
        self.assertEqual(sunshift.wait_for_screens(ours, .05, sunshift.Watch()), (None, False))


class Daemon(TempCase):
    """The real daemon process, with fake hyprctl, systemctl and nmcli."""

    def tearDownDaemon(self):
        """Lets one test start the daemon again with fresh stand-ins."""
        import shutil
        for name in ('bin', 'calls', 'st', 'cfg'):
            shutil.rmtree(self.tmp / name, ignore_errors=True)
            (self.tmp / name).unlink(missing_ok=True)

    def start(self, gamma_reply='100', **changes):
        fake, self.log = self.tmp / 'bin', self.tmp / 'calls'
        fake.mkdir()
        self.log.touch()
        tools = dict(
            hyprctl=f'''echo "$*" >> {self.log}
[[ $1 == activewindow ]] && {{ cat {self.tmp}/window 2>/dev/null || echo '{{}}'; exit; }}
(( $# == 2 )) && [[ $2 == temperature ]] && echo 6000
(( $# == 2 )) && [[ $2 == gamma ]] && echo {gamma_reply}
[[ $* == "hyprsunset identity get" ]] && echo true
exit 0''',
            systemctl=f'echo "systemctl $*" >> {self.log}',
            # Its parent is the Wi-Fi lookup process the daemon started.
            nmcli=f'echo $PPID > {self.tmp}/lookup.new; mv {self.tmp}/lookup.new {self.tmp}/lookup; exec sleep 60')
        for name, body in tools.items():
            (fake / name).write_text(f'#!/bin/bash\n{body}\n')
            (fake / name).chmod(0o755)
        sunshift.atomic_json(self.tmp / 'cfg/sunshift/config.json', config(**changes))
        env = dict(PATH=f'{fake}:/usr/bin:/bin', HOME=str(self.tmp), XDG_CONFIG_HOME=str(self.tmp / 'cfg'),
                   XDG_STATE_HOME=str(self.tmp / 'st'), XDG_RUNTIME_DIR=str(self.tmp / 'run'), TZ='Europe/Zurich',
                   HYPRLAND_INSTANCE_SIGNATURE='test', PYTHONDONTWRITEBYTECODE='1')
        process = subprocess.Popen([sys.executable, str(ROOT / 'share/sunshift.py'), 'daemon'], env=env)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def status(self):
        return sunshift.read_json(self.tmp / 'st/sunshift/status.json', {})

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

    def test_warms_dims_and_comes_back(self):
        process = self.start(**self.night(), brightness=70)
        self.until(lambda: self.status().get('target') == 4000 and 'hyprsunset gamma 70' in self.calls())
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(15), 0)
        self.assertEqual(set(self.calls()[-2:]), {'hyprsunset identity', 'hyprsunset gamma 100'})
        self.assertTrue(self.status()['stopped'])

    def test_dimming_left_by_a_crash_is_undone(self):
        for reply in ('60', '60.000000', '0', '0.000000'):
            with self.subTest(reply=reply):
                self.tmp_reply = reply
                process = self.start(gamma_reply=reply)
                self.until(lambda: 'hyprsunset gamma 100' in self.calls())
                process.send_signal(signal.SIGTERM)
                process.wait(15)
                self.tearDownDaemon()

    def test_pause_after_a_dimmed_night_never_flashes(self):
        for night, restarts in ((5500, 1), (6500, 1)):
            with self.subTest(night=night):
                process = self.start(**self.night(), day=6500, night=night, brightness=40)
                self.until(lambda: self.status().get('brightness') == 40)
                sunshift.atomic_json(self.tmp / 'st/sunshift/pause.json', dict(until=-1))
                self.until(lambda: self.status().get('brightness') == 100 and self.status().get('temperature') == 6500)
                self.until(lambda: len([c for c in self.calls() if c.startswith('systemctl')]) >= restarts)
                calls = self.calls()
                restart = next(i for i, c in enumerate(calls) if c.startswith('systemctl'))
                # Only once the screen is fully back: no dimming sent after the restart.
                self.assertEqual([c for c in calls[restart:] if c.startswith('hyprsunset gamma ') and c != 'hyprsunset gamma 100'], [])
                self.assertIn('hyprsunset gamma 100', calls[:restart])
                process.send_signal(signal.SIGTERM)
                process.wait(15)
                self.tearDownDaemon()

    def test_without_dimming_gamma_is_never_set(self):
        process = self.start(**self.night())
        self.until(lambda: self.status().get('temperature', 6500) < 6000)
        process.send_signal(signal.SIGTERM)
        process.wait(15)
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
        self.assertNotIn('private', (self.tmp / 'st/sunshift/status.json').read_text())
        connection.sendall(b'activewindow>>foot,shell\n')
        self.until(lambda: self.status().get('app') is None and self.status().get('target') == 4000
                   and self.status().get('temperature', 6500) < 6000)
        connection.sendall(b'activewindow>>mpv,film\n')
        self.until(lambda: self.status().get('app') == 'mpv' and self.status().get('temperature') == 6500)
        self.assertEqual([c for c in self.calls() if c.startswith('systemctl')], [])  # no hyprsunset restart

    def test_windows_are_not_looked_at_without_a_list(self):
        self.start(**self.night())
        self.until(lambda: self.status().get('temperature', 6500) < 6400)
        self.assertEqual([c for c in self.calls() if 'activewindow' in c], [])

    def test_stopping_ends_a_running_wifi_lookup(self):
        process = self.start(auto_locate=True, mode='solar', location=ZURICH)
        self.until((self.tmp / 'lookup').exists)
        lookup = Path('/proc') / (self.tmp / 'lookup').read_text().strip()
        self.assertTrue(lookup.exists())
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(15), 0)
        self.assertFalse(lookup.exists())

    def test_status_time_is_taken_when_it_is_written(self):
        self.assertIsNone(re.search(r'dict\(updated=now\)', (ROOT / 'share/sunshift.py').read_text()))


class Version(unittest.TestCase):
    def test_one_version_everywhere(self):
        version = (ROOT / 'share/VERSION').read_text().strip()
        manifest = json.loads((ROOT / 'panel/sunshift.panel/manifest.json').read_text())
        self.assertEqual(manifest['version'], version)
        self.assertIn(f'## {version} ', (ROOT / 'CHANGELOG.md').read_text())
        shown = subprocess.run([sys.executable, '-B', str(ROOT / 'share/sunshift.py'), '--version'],
                               capture_output=True, text=True, check=True)
        self.assertEqual(shown.stdout.strip(), f'Sunshift {version}')


if __name__ == '__main__':
    unittest.main()
