"""The helper for screens of their own (share/ctm.py): everything but the thin Wayland binding, which needs
python-pywayland and a running Hyprland and is checked by hand (see the README)."""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import unittest

from common import PYTHON_ENV, ROOT, TempCase
import ctm

# Worked out by hand from Tanner Helland's formula as hyprsunset 0.4.0 uses it (src/Hyprsunset.cpp,
# matrixForKelvin): the Kelvin are divided by 100 as whole numbers first.
KNOWN = {1000: (1.0, 0.26635, 0.0), 4000: (1.0, 0.80712, 0.65130), 4050: (1.0, 0.80712, 0.65130),
         6500: (1.0, 0.99651, 0.98056), 6600: (1.0, 1.0, 0.99034), 20000: (0.66943, 0.77799, 1.0)}


class Colours(unittest.TestCase):
    def test_the_matrix_is_hyprsunsets(self):
        for kelvin, rgb in KNOWN.items():
            with self.subTest(kelvin=kelvin):
                m = ctm.matrix(kelvin)
                for got, want in zip((m[0], m[4], m[8]), rgb, strict=True):
                    self.assertAlmostEqual(got, want, places=4)
                self.assertEqual([m[i] for i in (1, 2, 3, 5, 6, 7)], [0.0] * 6)

    def test_every_colour_sunshift_sets_has_a_matrix(self):
        # The sliders and the wheel go down to hyprsunset's own lowest, 1000 K; the helper takes the same range.
        import sunshift
        self.assertEqual(sunshift.HOLD['minimum'], 1000)
        for kelvin in range(sunshift.HOLD['minimum'], sunshift.HOLD['maximum'] + 1, sunshift.HOLD['step']):
            m = ctm.matrix(kelvin)
            self.assertTrue(all(0 <= v <= 1 for v in m), kelvin)
            self.assertEqual(ctm.Sunset().handle(f'temperature {kelvin}'), ('ok', True))
        self.assertGreater(ctm.matrix(1000)[0], ctm.matrix(1000)[4])  # red above green, no blue: as warm as it gets

    def test_brightness_scales_every_channel_also_without_colour(self):
        # hyprsunset multiplies the matrix by the gamma, the identity matrix too.
        warm, dim = ctm.matrix(4000), ctm.matrix(4000, gamma=.6)
        for i in (0, 4, 8):
            self.assertAlmostEqual(dim[i], warm[i] * .6, places=6)
        self.assertEqual(ctm.matrix(4000, identity=True), ctm.IDENTITY)
        self.assertEqual(ctm.matrix(4000, gamma=.5, identity=True), (.5, 0., 0., 0., .5, 0., 0., 0., .5))


class Protocol(unittest.TestCase):
    """The socket's commands, answered as hyprsunset 0.4.0 answers them (src/IPCSocket.cpp)."""

    def test_temperature(self):
        s = ctm.Sunset()
        self.assertEqual(s.handle('temperature'), ('6000', False))  # hyprsunset's default
        self.assertEqual(s.handle('temperature 4000'), ('ok', True))
        self.assertEqual(s.handle('temperature'), ('4000', False))
        self.assertEqual(s.handle('temperature +500'), ('ok', True))
        self.assertEqual(s.kelvin, 4500)
        self.assertEqual(s.handle('temperature -100000'), ('ok', True))
        self.assertEqual(s.kelvin, 1000)  # relative changes stay in range
        invalid = 'Invalid temperature (should be an integer in range 1000-20000)'
        for wrong in ('temperature 999', 'temperature 20001', 'temperature warm', 'temperature '):
            with self.subTest(wrong=wrong):
                self.assertEqual(s.handle(wrong), (invalid, False))
        self.assertEqual(s.kelvin, 1000)

    def test_a_temperature_ends_the_identity(self):
        s = ctm.Sunset(identity=True)
        self.assertEqual(s.handle('identity get'), ('true', False))
        s.handle('temperature 3000')
        self.assertEqual(s.handle('identity get'), ('false', False))
        self.assertEqual(s.handle('identity'), ('ok', True))
        self.assertTrue(s.identity)
        self.assertEqual(s.handle('identity false'), ('ok', True))
        self.assertEqual(s.handle('identity maybe'), ('Invalid identity value (should be true or false)', False))

    def test_gamma(self):
        s = ctm.Sunset()
        self.assertEqual(s.handle('gamma'), ('100.000000', False))
        self.assertEqual(s.handle('gamma 60'), ('ok', True))
        self.assertEqual(s.handle('gamma'), ('60.000004', False))  # a float of C++, printed by std::to_string
        self.assertEqual(s.handle('gamma +10'), ('ok', True))
        self.assertEqual(s.handle('gamma +100'), ('ok', True))
        self.assertEqual(s.handle('gamma'), ('100.000000', False))  # relative: held at the maximum
        invalid = 'Invalid gamma value (should be in range 0-100.000000%)'
        self.assertEqual(s.handle('gamma 150'), (invalid, False))
        self.assertEqual(s.handle('gamma dark'), (invalid, False))

    def test_profiles_and_the_rest(self):
        # The helper keeps no profiles of hyprsunset's own settings: Sunshift's schedule is the one in charge.
        s = ctm.Sunset()
        self.assertEqual(s.handle('profile'), ('No profile is currently loaded', False))
        self.assertEqual(s.handle('reset temperature'), ('No profile is currently loaded', False))
        self.assertEqual(s.handle('sunrise'), ('invalid command', False))
        self.assertEqual(s.handle(''), ('invalid command', False))
        self.assertEqual(s.handle('temperature 3500\n'), ('ok', True))  # a line end, as from a shell

    def test_the_daemon_reads_the_answers(self):
        # What the daemon's ipc() takes for a refusal must not be in an accepted answer.
        s = ctm.Sunset()
        for request in ('temperature 4000', 'gamma 70', 'identity', 'temperature', 'gamma', 'identity get'):
            reply = s.handle(request)[0].lower()
            self.assertFalse(any(word in reply for word in ('error', "couldn't", 'unknown', 'invalid')), request)


class Screens(unittest.TestCase):
    def test_each_screen_gets_its_matrix(self):
        outputs, s = ctm.Outputs(), ctm.Sunset(kelvin=4000)
        outputs.add(10, 'laptop')
        outputs.add(11, 'monitor')
        self.assertTrue(outputs.named(10, 'eDP-1'))
        self.assertTrue(outputs.named(11, 'DP-1'))
        self.assertFalse(outputs.named(11, 'DP-1'))  # nothing new
        plan = dict(outputs.plan(s, {'DP-1'}))
        self.assertEqual(plan['monitor'], ctm.IDENTITY)
        self.assertEqual(plan['laptop'], ctm.matrix(4000))
        self.assertEqual(outputs.names(), ['DP-1', 'eDP-1'])

    def test_a_screen_plugged_in_again_keeps_its_choice(self):
        outputs, s = ctm.Outputs(), ctm.Sunset(kelvin=3000)
        outputs.add(11, 'monitor')
        outputs.named(11, 'HDMI-A-1')
        self.assertTrue(outputs.remove(11))
        self.assertFalse(outputs.remove(11))
        self.assertEqual(outputs.plan(s, {'HDMI-A-1'}), [])
        outputs.add(12, 'monitor again')  # Hyprland gives it a new global
        # Until Hyprland names it, it follows the schedule, as all screens did before.
        self.assertEqual(outputs.plan(s, {'HDMI-A-1'}), [('monitor again', ctm.matrix(3000))])
        outputs.named(12, 'HDMI-A-1')
        self.assertEqual(outputs.plan(s, {'HDMI-A-1'}), [('monitor again', ctm.IDENTITY)])

    def test_neutral_screens_also_stay_undimmed_and_the_rest_follow_the_identity(self):
        outputs = ctm.Outputs()
        outputs.add(1, 'a')
        outputs.named(1, 'DP-1')
        outputs.add(2, 'b')
        outputs.named(2, 'DP-2')
        s = ctm.Sunset(kelvin=3000, gamma=.5)
        self.assertEqual(dict(outputs.plan(s, {'DP-1'})), {'a': ctm.IDENTITY, 'b': ctm.matrix(3000, .5)})
        s.handle('identity')
        self.assertEqual(dict(outputs.plan(s, {'DP-1'})), {'a': ctm.IDENTITY, 'b': ctm.matrix(3000, .5, True)})


class Settings(TempCase):
    def test_the_neutral_screens_come_from_sunshifts_settings(self):
        path = self.tmp / 'config.json'
        self.assertEqual(ctm.neutral_screens(path), frozenset())
        for content, found in ((dict(neutral_screens=['DP-1', 'HDMI-A-1']), {'DP-1', 'HDMI-A-1'}),
                               (dict(neutral_screens='DP-1'), set()), (dict(neutral_screens=['DP-1', 5, '../x']), set()),
                               ([], set()), (dict(night=3000), set())):
            with self.subTest(content=content):
                path.write_text(json.dumps(content))
                self.assertEqual(ctm.neutral_screens(path), found)
        path.write_text('{broken')
        self.assertEqual(ctm.neutral_screens(path), frozenset())  # nothing read before: none
        self.assertEqual(ctm.neutral_screens(path, frozenset({'DP-1'})), {'DP-1'})  # the last choice stays (A06)

    def test_settings_nested_too_deeply_keep_the_last_neutral_screen(self):
        # robustheit-3: RecursionError is no ValueError; it ended the helper that holds the screens' colours.
        path = self.tmp / 'config.json'
        path.write_text('[' * 200000)
        self.assertEqual(ctm.neutral_screens(path, frozenset({'DP-1'})), {'DP-1'})

    def test_a_broken_settings_file_keeps_the_last_neutral_screen(self):
        # Astra's probe D3 (release audit 14.12., A06): the real choice of screens and the real colour matrix.
        path = self.tmp / 'config.json'
        outputs = ctm.Outputs()
        outputs.add(1, 'dp1')
        outputs.named(1, 'DP-1')
        outputs.add(2, 'hdmi')
        outputs.named(2, 'HDMI-A-1')
        warm = ctm.Sunset(kelvin=4000)

        def shown(neutral):
            return {proxy: matrix == ctm.IDENTITY for proxy, matrix in outputs.plan(warm, neutral)}
        path.write_text(json.dumps(dict(neutral_screens=['DP-1'])))
        neutral = ctm.neutral_screens(path)
        self.assertEqual(shown(neutral), dict(dp1=True, hdmi=False))
        # F-305: a list with a damaged entry, or longer than the settings take, counts as a whole or not at all.
        for broken in ('{"neutral_screens":[null]}', '{"neutral_screens":["HDMI-A-1",3]}',
                       json.dumps(dict(neutral_screens=['HDMI-A-1'] * 17)), '{"neutral_screens":[["DP-1"]]}',
                       '{"neutral_screens":[""]}', '{"neutral_screens":["DP-1\\n"]}', '{"neutral_screens":null}',
                       '{', '{"neutral_screens": ["DP-1"', '[]', '"DP-1"', '{"neutral_screens": "DP-1"}', b'\xff'):
            with self.subTest(broken=broken):
                path.write_bytes(broken) if isinstance(broken, bytes) else path.write_text(broken)
                self.assertEqual(shown(ctm.neutral_screens(path, neutral)), dict(dp1=True, hdmi=False))
        path.write_text(json.dumps(dict(neutral_screens=['HDMI-A-1'])))  # a new choice, complete
        neutral = ctm.neutral_screens(path, neutral)
        self.assertEqual(shown(neutral), dict(dp1=False, hdmi=True))
        path.write_text(json.dumps(dict(neutral_screens=[])))  # emptied on purpose: every screen follows the plan
        neutral = ctm.neutral_screens(path, neutral)
        self.assertEqual(shown(neutral), dict(dp1=False, hdmi=False))
        path.write_text(json.dumps(dict(neutral_screens=['DP-1'])))
        path.unlink()  # settings removed: the defaults, none neutral
        self.assertEqual(ctm.neutral_screens(path, frozenset({'DP-1'})), frozenset())

    def test_sixteen_screens_are_taken_and_seventeen_keep_the_last_choice(self):
        path = self.tmp / 'config.json'
        last = frozenset({'DP-1'})
        names = [f'HDMI-A-{n}' for n in range(1, 18)]
        path.write_text(json.dumps(dict(neutral_screens=names[:16])))
        self.assertEqual(ctm.neutral_screens(path, last), frozenset(names[:16]))
        path.write_text(json.dumps(dict(neutral_screens=names)))
        self.assertEqual(ctm.neutral_screens(path, last), last)

    def test_the_settings_and_the_helper_refuse_the_same_lists(self):
        # F-305: two rules let the daemon call a file broken while the helper took half of its list.
        import sunshift
        names = [f'HDMI-A-{n}' for n in range(1, 18)]
        for screens, valid in (([], True), (['DP-1'], True), (['DP-1', 'DP-1'], True), (names[:16], True),
                               (['DP-1'] * 16, True), (names, False), (['DP-1'] * 17, False), ([None], False),
                               (['DP-1', 5], False), ([['DP-1']], False), ([''], False), (['DP-1\n'], False),
                               ('DP-1', False), (None, False), (dict.fromkeys(['DP-1'], 1), False)):
            with self.subTest(screens=screens):
                self.assertIs(bool(ctm.valid_screens(screens)), valid)
                try:
                    sunshift.validate(sunshift.DEFAULT | dict(neutral_screens=screens))
                    taken = True
                except ValueError:
                    taken = False
                self.assertIs(taken, valid)

    def test_the_socket_is_where_hyprsunset_has_it(self):
        self.assertEqual(ctm.socket_path(dict(XDG_RUNTIME_DIR='/run/user/7', HYPRLAND_INSTANCE_SIGNATURE='abc')),
                         Path('/run/user/7/hypr/abc/.hyprsunset.sock'))
        self.assertEqual(ctm.socket_path(dict(XDG_RUNTIME_DIR='/run/user/7')), Path('/run/user/7/hypr/.hyprsunset.sock'))
        self.assertEqual(ctm.socket_path({}), Path(f'/run/user/{os.getuid()}/hypr/.hyprsunset.sock'))


class Loop(TempCase):
    """The helper's own loop (ctm.main) with a stand-in for the Wayland binding: what it hands to the screens when
    the settings file changes under it. No waiting: the stand-in drives the steps and the clock."""

    def run_loop(self, contents, same_time=False, code=0, arguments=(), first=None, rights=None, **state):
        """The plans the loop applies while the settings file takes each of `contents` in turn, one per pass.
        state: attributes of the stand-in; code: how the helper ends; arguments: more for its command line."""
        import signal
        import types
        test, config, plans = self, self.tmp / 'config.json', []
        wake, poke = os.pipe()
        self.addCleanup(os.close, wake)
        self.addCleanup(os.close, poke)
        steps = iter(contents)

        def save(content):
            fresh = self.tmp / 'config.json.new'
            fresh.write_text(content)
            if same_time:  # a coarse clock, or one set back: two saves that carry the same time
                os.utime(fresh, ns=(10**18, 10**18))
            os.replace(fresh, config)

        class Wayland:
            manager, blocked = object(), False

            def __init__(self, manager_class, outputs, on_change):
                outputs.add(1, 'dp1')
                outputs.named(1, 'DP-1')
                outputs.add(2, 'hdmi')
                outputs.named(2, 'HDMI-A-1')

            def apply(self, plan):
                plans.append({proxy: matrix == ctm.IDENTITY for proxy, matrix in plan})

            def fileno(self):
                return wake

            def pending(self):  # once per pass, after the plan of that pass: the next step of the test
                content = next(steps, None)
                if content is None:
                    os.kill(os.getpid(), signal.SIGTERM)
                elif callable(content):
                    content()
                else:
                    save(content)
                os.write(poke, b'x')  # the loop does not wait for the screens

            def read(self):
                os.read(wake, 1)

            def close(self):
                test.closed = True

        for name, value in state.items():
            setattr(Wayland, name, value)
        self.closed = False
        ticks = iter(range(1, 10**6))
        self.patch(ctm, 'time', types.SimpleNamespace(monotonic=lambda: float(next(ticks))))  # every pass looks at the file
        self.patch(ctm, 'load_protocol', lambda cache: object)
        self.patch(ctm, 'state_of', lambda ask: ctm.Sunset(kelvin=4000))
        self.patch(ctm, 'stop_hyprsunset', lambda: True)
        self.patch(ctm, 'Wayland', Wayland)
        self.env(XDG_RUNTIME_DIR=str(self.tmp / 'run'), HYPRLAND_INSTANCE_SIGNATURE='test')
        for number in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        save(json.dumps(dict(neutral_screens=['DP-1'])) if first is None else first)
        if rights is not None:
            config.chmod(rights)
        self.assertEqual(ctm.main(['--config', str(config), '--cache', str(self.tmp / 'cache'), *arguments]), code)
        self.assertTrue(self.closed, 'python-pywayland crashes at the end of the process with a connection left open')
        return plans

    def test_colours_held_by_another_program_are_let_go_of_before_the_end(self):
        # Seen with a real Hyprland on 22.12. (F-421): the connection was left open, python-pywayland crashed as the
        # process ended (signal 11), and the daemon took that for an accident: it tried three times, ending hyprsunset
        # each time, and then named the wrong reason.
        self.assertEqual(self.run_loop([], code=ctm.EXIT_BLOCKED, blocked=True), [])
        self.assertEqual(self.run_loop([], code=ctm.EXIT_UNAVAILABLE, manager=None), [])

    def test_the_end_of_hyprland_ends_the_helper_without_a_traceback(self):
        def gone(wayland):
            raise ConnectionError('Hyprland is gone')
        for name in ('read', 'pending'):
            with self.subTest(name):
                self.run_loop(['{}'], code=1, **{name: gone})

    def test_the_binding_reports_a_lost_connection_as_one(self):
        # python-pywayland raises RuntimeError for it (F-421).
        class Display:
            def dispatch(self, block):
                raise RuntimeError('Failed with error: 32')
        binding = object.__new__(ctm.Wayland)
        binding.display = Display()
        for look in (binding.read, binding.pending):
            with self.assertRaises(ConnectionError):
                look()

    def test_a_damaged_list_keeps_the_neutral_screen_until_it_is_repaired(self):
        # F-305: the loop hands the last choice on. Without that, a screen that was to stay neutral was coloured
        # half a second after a list with a damaged entry was saved, and no test noticed.
        dp1, hdmi = dict(dp1=True, hdmi=False), dict(dp1=False, hdmi=True)
        for broken in ('{"neutral_screens":[null]}', '{"neutral_screens":["HDMI-A-1",3]}', '{'):
            with self.subTest(broken=broken):
                plans = self.run_loop([broken, broken, json.dumps(dict(neutral_screens=['HDMI-A-1'])), '{}'])
                self.assertEqual(plans, [dp1, hdmi, dict(dp1=False, hdmi=False)])

    def test_started_while_the_settings_are_broken_it_goes_by_the_daemons_last_choice(self):
        plans = self.run_loop(['{', json.dumps(dict(neutral_screens=['HDMI-A-1']))], first='{', arguments=['--neutral=DP-1'])
        self.assertEqual(plans, [dict(dp1=True, hdmi=False), dict(dp1=False, hdmi=True)])
        # Settings that can be read count, whatever the daemon said.
        self.assertEqual(self.run_loop([], first='{}', arguments=['--neutral=DP-1']), [dict(dp1=False, hdmi=False)])

    @unittest.skipIf(os.geteuid() == 0, 'root reads every file')
    def test_a_file_whose_rights_are_repaired_is_read_again(self):
        # External review of 2.4.2, F-013: the same contents, the same time and the same file, only readable now.
        config, seen = self.tmp / 'config.json', []

        def repaired():
            before = config.stat()
            config.chmod(0o600)
            after = config.stat()
            seen.append((before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns))
        plans = self.run_loop([lambda: None, repaired, lambda: None], first=json.dumps(dict(neutral_screens=['HDMI-A-1'])), rights=0,
                              arguments=['--neutral=DP-1'])
        self.assertEqual(seen, [True])
        self.assertEqual(plans, [dict(dp1=True, hdmi=False), dict(dp1=False, hdmi=True)])

    def test_a_helper_whose_daemon_is_gone_waits_for_the_next_one_and_then_ends(self):
        # processes-2. The clock of this loop moves on by a second or two with each pass.
        steps = iter(['{}'] * 200)
        self.run_loop(steps, arguments=['--parent', str(os.getpid())])  # never the parent of the helper, which runs here
        passes = 200 - len(list(steps))
        self.assertGreater(passes, ctm.HANDOVER / 4)
        self.assertLess(passes, ctm.HANDOVER * 2)

    def test_two_saves_at_the_same_time_are_both_seen(self):
        # The file's time alone misses a save where the clock is coarse or was set back; the daemon reads by time
        # and file number for the same reason.
        plans = self.run_loop([json.dumps(dict(neutral_screens=['HDMI-A-1'])), json.dumps(dict(neutral_screens=[]))],
                              same_time=True)
        self.assertEqual(plans, [dict(dp1=True, hdmi=False), dict(dp1=False, hdmi=True), dict(dp1=False, hdmi=False)])


class TakeOver(TempCase):
    def test_the_colour_of_the_running_hyprsunset_is_kept(self):
        answers = {'temperature': '3400', 'gamma': '70.000000', 'identity get': 'false'}
        s = ctm.state_of(answers.get)
        self.assertEqual((s.kelvin, round(s.gamma * 100), s.identity), (3400, 70, False))
        s = ctm.state_of(lambda request: 'true' if request == 'identity get' else answers.get(request))
        self.assertTrue(s.identity)

    def test_without_a_hyprsunset_the_screens_start_neutral(self):
        s = ctm.state_of(lambda request: None)
        self.assertEqual((s.kelvin, s.gamma, s.identity), (6000, 1.0, True))
        s = ctm.state_of({'temperature': 'invalid command', 'gamma': 'x', 'identity get': ''}.get)
        self.assertEqual((s.kelvin, s.gamma, s.identity), (6000, 1.0, True))

    def test_only_the_users_own_hyprsunset_is_ended(self):
        gone = self.tmp / 'gone'
        (self.desktop / 'pgrep').write_text(f'#!/bin/bash\necho "pgrep $*" >> "{self.tmp}/desktop-calls"\n'
                                            f'[[ ! -e {gone} ]] && echo {os.getpid()}\n')
        (self.desktop / 'pkill').write_text(f'#!/bin/bash\necho "pkill $*" >> "{self.tmp}/desktop-calls"\ntouch {gone}\n')
        self.assertTrue(ctm.stop_hyprsunset())
        self.assertEqual(self.desktop_calls()[:2], [f'pgrep -x -u {os.getuid()} hyprsunset', f'pkill -x -u {os.getuid()} hyprsunset'])

    def test_none_running_is_left_alone(self):
        (self.desktop / 'pgrep').write_text('#!/bin/bash\nexit 1\n')
        self.assertTrue(ctm.stop_hyprsunset())
        self.assertEqual(self.desktop_calls(), [])

    def test_one_that_does_not_end_is_said(self):
        (self.desktop / 'pgrep').write_text('#!/bin/bash\nexit 0\n')
        (self.desktop / 'pkill').write_text('#!/bin/bash\nexit 0\n')
        self.assertFalse(ctm.stop_hyprsunset(patience=0))

    def test_one_that_ended_but_was_not_collected_yet_counts_as_ended(self):
        # A hyprsunset the daemon started itself stays a zombie until the daemon collects it, and pgrep still
        # finds it then; waiting for it would make the helper fail.
        zombie = subprocess.Popen([sys.executable, '-c', 'pass'])
        self.addCleanup(zombie.wait)
        os.waitid(os.P_PID, zombie.pid, os.WEXITED | os.WNOWAIT)  # ended, not collected
        (self.desktop / 'pgrep').write_text(f'#!/bin/bash\necho {zombie.pid}\n')
        (self.desktop / 'pkill').write_text(f'#!/bin/bash\necho "pkill $*" >> "{self.tmp}/desktop-calls"\n')
        self.assertTrue(ctm.stop_hyprsunset(patience=0))
        self.assertEqual(self.desktop_calls(), [])
        # One still running is waited for, as before.
        (self.desktop / 'pgrep').write_text(f'#!/bin/bash\necho {zombie.pid}; echo {os.getpid()}\n')
        self.assertFalse(ctm.stop_hyprsunset(patience=0))


class Connections(unittest.TestCase):
    """One connection carries one request or several, as hyprctl and scripts send them."""

    def test_requests_are_answered_on_their_connection(self):
        s, changes = ctm.Sunset(), []
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        theirs.sendall(b'temperature 3000')
        self.assertTrue(ctm.serve(ours, s, changes.append))
        self.assertEqual(theirs.recv(64), b'ok')
        theirs.sendall(b'temperature')
        self.assertTrue(ctm.serve(ours, s, changes.append))
        self.assertEqual(theirs.recv(64), b'3000')
        self.assertEqual(changes, [s])  # only the change asks for new matrices
        theirs.close()
        self.assertFalse(ctm.serve(ours, s, changes.append))  # closed: the caller forgets it

    def test_a_request_without_room_for_an_answer_ends_only_that_connection(self):
        ours, theirs = socket.socketpair()
        theirs.sendall(b'gamma')
        theirs.shutdown(socket.SHUT_RD)
        theirs.close()
        self.assertFalse(ctm.serve(ours, ctm.Sunset(), lambda s: None))

    def test_the_helpers_own_requests_come_before_hyprsunsets(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        self.addCleanup(ours.close)
        theirs.sendall(b'sunshift handover')
        self.assertTrue(ctm.serve(ours, ctm.Sunset(), lambda s: None, lambda text: 'ok' if text == 'sunshift handover' else None))
        self.assertEqual(theirs.recv(64), b'ok')
        theirs.sendall(b'temperature')
        self.assertTrue(ctm.serve(ours, ctm.Sunset(), lambda s: None, lambda text: None))
        self.assertEqual(theirs.recv(64), b'6000')
        # hyprsunset itself knows none of them: a daemon asking it gets no helper to take over.
        self.assertEqual(ctm.Sunset().handle('sunshift keeper 5')[0], 'invalid command')


class Keeper(unittest.TestCase):
    """Whose helper it is (Codex on 2.0, F-002): once its daemon is gone, it keeps the colours for the next one for a
    while, and then ends."""

    def keeper(self, parent=100):
        self.parent, self.ended = parent, set()
        return ctm.Keeper(parent, ppid=lambda: self.parent, ended=lambda pid: pid in self.ended)

    def test_a_daemon_that_vanished_is_waited_for_as_after_a_handover(self):
        # processes-2: Quickshell kills the daemon as the bar's service goes, before it can ask for anything. The helper
        # ended within half a second then, and every screen went neutral until the next daemon had started its own.
        keeper = self.keeper()
        self.assertFalse(keeper.gone(0))
        self.parent = 1  # the daemon is gone: the helper has another parent
        self.assertFalse(keeper.gone(100))
        self.assertFalse(keeper.gone(100 + ctm.HANDOVER - .1))
        self.assertTrue(keeper.gone(100 + ctm.HANDOVER))  # none came: it ends, and the screens go neutral
        self.assertFalse(ctm.Keeper(None).gone(10**6))  # started by hand, without a daemon

    def test_the_next_daemon_takes_a_helper_over_whose_daemon_vanished(self):
        keeper = self.keeper()
        self.parent = 1
        self.assertFalse(keeper.gone(100))
        self.assertEqual(keeper.handle('sunshift keeper 200', 105), f'ok {os.getpid()}')
        self.assertFalse(keeper.gone(100 + 10 * ctm.HANDOVER))
        self.ended.add(200)  # and that one vanishes too: the wait starts anew
        self.assertFalse(keeper.gone(5000))
        self.assertTrue(keeper.gone(5000 + ctm.HANDOVER))

    def test_asked_to_hand_over_it_waits_for_the_next_daemon(self):
        keeper = self.keeper()
        self.assertEqual(keeper.handle('sunshift handover', 50), 'ok')
        self.assertFalse(keeper.gone(50))
        self.parent = 1
        self.assertFalse(keeper.gone(51))
        self.assertFalse(keeper.gone(50 + ctm.HANDOVER - .1))
        self.assertTrue(keeper.gone(50 + ctm.HANDOVER))  # none came: it ends, and the screens go neutral

    def test_it_waits_longer_than_the_bar_waits_before_it_resets(self):
        # Review of 13.12., Antigravity F-005: when the plugin goes, the bar's leftover command waits for the daemon
        # to end, then up to 15 seconds for a next one, then resets the colours. A helper that waits longer still
        # answers that reset, and a next daemon that comes late in those 15 seconds still finds it.
        service = (ROOT / 'Service.qml').read_text()
        end = service[service.index('Component.onDestruction'):]
        waits = [int(n) for n in re.findall(r'\[ "\$n" -lt (\d+) \]', end)]
        self.assertEqual((waits, end.count('sleep 0.1;')), ([30, 150], 2))  # two loops of tenths of a second
        self.assertGreater(ctm.HANDOVER, sum(waits) * .1 + 1)

    def test_the_next_daemon_takes_it_over(self):
        keeper = self.keeper()
        keeper.handle('sunshift handover', 50)
        self.parent = 1
        self.assertEqual(keeper.handle('sunshift keeper 200', 52), f'ok {os.getpid()}')
        self.assertFalse(keeper.gone(50 + ctm.HANDOVER + 100))  # it now stays for daemon 200, however long that runs
        # And that daemon can hand it over again.
        keeper = self.keeper()
        keeper.handle('sunshift keeper 200', 1)
        keeper.handle('sunshift handover', 2)
        self.ended.add(200)
        self.assertFalse(keeper.gone(3))
        keeper.handle('sunshift keeper 300', 4)
        self.assertFalse(keeper.gone(2 + ctm.HANDOVER))

    def test_other_requests_are_not_its_own(self):
        keeper = self.keeper()
        for request in ('temperature 3000', 'sunshift', 'sunshift keeper', 'sunshift keeper x', 'sunshift keeper 0',
                        'sunshift keeper 1', 'sunshift keeper -5', 'sunshift handover now', 'identity'):
            with self.subTest(request=request):
                self.assertIsNone(keeper.handle(request, 0))
        self.assertEqual((keeper.parent, keeper.taken, keeper.until), (100, False, None))  # it is still the same daemon's


class Guard(unittest.TestCase):
    def test_a_helper_that_dies_is_started_again_later_each_time(self):
        g = ctm.Guard()
        self.assertTrue(g.may_start(0))
        g.ended(1, 10)
        self.assertFalse(g.may_start(10.5))
        self.assertTrue(g.may_start(10 + ctm.Guard.DELAYS[0]))
        g.ended(1, 20)
        self.assertFalse(g.may_start(20 + ctm.Guard.DELAYS[0]))
        self.assertTrue(g.may_start(20 + ctm.Guard.DELAYS[1]))
        self.assertIsNone(g.error)

    def test_after_repeated_failures_hyprsunset_takes_over_again(self):
        g = ctm.Guard()
        for when in (0, 10, 20):
            g.ended(1, when)
        self.assertFalse(g.may_start(10_000))
        # bedienung-3: "Screens of their own stopped working" read like a broken monitor, and "Choose again" named
        # nothing to click. The sentence says what is seen and what to do, without a button's name (that changes).
        # It names the wait between the two clicks: "click twice" read like a double click, which starts nothing
        # (EachScreen.test_two_clicks_before_the_panel_redraws_start_nothing_so_the_message_says_to_wait).
        self.assertEqual(g.error, 'A screen could not be set on its own, so all screens show the same colour for now. '
                                  'To try again, click the button of the screen that is to stay neutral, wait until '
                                  'its text changes, then click it again.')
        german = json.loads((ROOT / 'i18n/de.json').read_text())[g.error]
        self.assertEqual(german, 'Ein Bildschirm ließ sich nicht einzeln einstellen, darum haben gerade alle dieselbe '
                                 'Farbe. Für einen neuen Versuch klick auf den Knopf des Bildschirms, der neutral '
                                 'bleiben soll, warte, bis sein Text wechselt, und klick dann noch einmal.')
        g.forgive()  # the user changed the screens' choice: try again
        self.assertTrue(g.may_start(10_000))
        self.assertIsNone(g.error)

    def test_failures_long_apart_do_not_add_up(self):
        g = ctm.Guard()
        for when in (0, 4000, 8000, 12000):
            g.ended(1, when)
        self.assertIsNone(g.error)
        self.assertTrue(g.may_start(12000 + ctm.Guard.DELAYS[0]))

    def test_some_failures_end_it_at_once(self):
        for code, words in ((ctm.EXIT_BLOCKED, 'Another program'), (ctm.EXIT_UNAVAILABLE, 'python-pywayland')):
            with self.subTest(code=code):
                g = ctm.Guard()
                g.ended(code, 0)
                self.assertFalse(g.may_start(10_000))
                self.assertIn(words, g.error)

    def test_a_helper_asked_to_end_is_no_failure(self):
        g = ctm.Guard()
        g.ended(0, 0)
        self.assertTrue(g.may_start(0))


class Available(TempCase):
    def test_the_feature_is_offered_only_with_pywayland(self):
        self.assertFalse(ctm.available())  # not installed where the tests run
        fake = self.tmp / 'site'
        (fake / 'pywayland').mkdir(parents=True)
        (fake / 'pywayland/__init__.py').write_text('')
        sys.path.insert(0, str(fake))
        self.addCleanup(sys.path.remove, str(fake))
        self.assertTrue(ctm.available())

    def test_the_protocol_is_shipped_with_its_licence(self):
        text = ctm.PROTOCOL.read_text()
        self.assertIn('<interface name="hyprland_ctm_control_manager_v1" version="2">', text)
        self.assertIn('Redistribution and use in source and binary forms', text)
        notice = (ROOT / 'NOTICE').read_text()
        self.assertIn('share/protocols/hyprland-ctm-control-v1.xml', notice)
        self.assertIn('BSD 3-Clause', notice)

    def test_without_pywayland_the_helper_leaves_hyprsunset_alone(self):
        # It ends before it asks for, or ends, a hyprsunset: the daemon falls back at once and the screens stay as
        # they are.
        env = dict(os.environ, **PYTHON_ENV, PATH=self.path())
        done = subprocess.run([sys.executable, '-P', str(ROOT / 'share/ctm.py'), '--config', str(self.tmp / 'c.json')],
                              env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, ctm.EXIT_UNAVAILABLE, done.stderr)
        self.assertIn('python-pywayland', done.stderr)
        self.assertEqual(self.desktop_calls(), [])


if __name__ == '__main__':
    unittest.main()
