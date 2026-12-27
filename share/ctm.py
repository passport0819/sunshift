#!/usr/bin/python3
"""Sunshift's helper for screens of their own. Optional: it needs python-pywayland.

hyprsunset 0.4 gives every screen the same colour. Hyprland's protocol hyprland-ctm-control-v1 sets a colour matrix
for each screen, but only one program may hold it, so this helper takes hyprsunset's place while at least one screen
is to stay neutral (`neutral_screens` in Sunshift's settings). It takes over the colour the user's own hyprsunset
shows, ends that hyprsunset, and answers hyprsunset's socket as hyprsunset 0.4.0 does: `hyprctl hyprsunset ...`,
Omarchy's night-light key and Sunshift's daemon work as before. Every screen gets hyprsunset's matrix, except the
neutral ones, which get none. When the helper ends, Hyprland sets every screen back to neutral. So across a reload of
the bar, where one daemon ends and the next starts, the helper stays: it waits once the old daemon is gone or said so
(`sunshift handover` on the socket), and the new one takes it over (`sunshift keeper <pid>`).

Everything but the Wayland binding at the end is plain Python, tested without a desktop (tests/test_ctm.py)."""
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
import time

# socket, select, signal and subprocess are imported where they are used: the panel and the settings read this
# module on every look, and need none of them.

PROTOCOL = Path(__file__).resolve().with_name('protocols') / 'hyprland-ctm-control-v1.xml'
EXIT_BLOCKED = 4       # another program holds the screens' colour matrices
EXIT_UNAVAILABLE = 5   # python-pywayland is missing, cannot read the protocol, or this is not Hyprland
EXIT_BUSY = 6          # the user's hyprsunset did not end
IDENTITY = (1., 0., 0., 0., 1., 0., 0., 0., 1.)
SCREEN_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,62}')  # how Hyprland names outputs: eDP-1, DP-2, HDMI-A-1
NO_PROFILE = 'No profile is currently loaded'
# Seconds the helper waits for the next daemon once its own is gone or asked it to hand the colours over. Longer than
# the bar's leftover command waits (3 seconds for the daemon to end, then 15 for a next one; Service.qml) before it
# resets the colours: that reset still reaches the helper, and a next daemon that comes late still finds it (review of
# 13.12., Antigravity F-005).
HANDOVER = 20


def available():
    """Whether python-pywayland is installed, for the panel: cheap, nothing is imported."""
    try:
        return importlib.util.find_spec('pywayland') is not None
    except (ImportError, ValueError):
        return False


# ------------------------------------------------------------------ colours

def _f32(value):
    """A float of C++: hyprsunset keeps its gamma as one, and its answers show it."""
    return struct.unpack('f', struct.pack('f', value))[0]


def matrix(kelvin, gamma=1., identity=False):
    """The colour matrix hyprsunset 0.4.0 sets for every screen (src/Hyprsunset.cpp, calculateMatrix and
    matrixForKelvin): red, green and blue from Tanner Helland's approximation of a black body
    (https://tannerhelland.com/2012/09/18/convert-temperature-rgb-algorithm-code.html), with the Kelvin divided by
    100 as whole numbers first, as hyprsunset does, then every channel times the gamma (also without colour). Row-major,
    3x3, as the protocol wants it."""
    if identity:
        r = g = b = 1.
    else:
        t = int(kelvin) // 100
        if t <= 66:
            r = 255.
            g = min(255., max(0., 99.4708025861 * math.log(t) - 161.1195681661))
            b = 0. if t <= 19 else min(255., max(0., math.log(t - 10) * 138.5177312231 - 305.0447927307))
        else:
            r = min(255., max(0., 329.698727446 * (t - 60) ** -0.1332047592))
            g = min(255., max(0., 288.1221695283 * (t - 60) ** -0.0755148492))
            b = 255.
        r, g, b = r / 255, g / 255, b / 255
    return (r * gamma, 0., 0., 0., g * gamma, 0., 0., 0., b * gamma)


# ------------------------------------------------------------------ hyprsunset's socket

_WHOLE = re.compile(r'\s*\+?(\d+)')                                       # what std::stoull reads
_NUMBER = re.compile(r'\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)')   # what std::stof reads


class Sunset:
    """hyprsunset's state and its socket commands, answered as hyprsunset 0.4.0 answers them (src/IPCSocket.cpp).
    Two differences: hyprsunset's profiles (its own settings file) are not kept, as Sunshift's schedule is in charge,
    and a relative temperature below 1000 K stays at 1000 K instead of wrapping round to 20000 K."""

    def __init__(self, kelvin=6000, gamma=1., identity=False, max_gamma=1.):
        self.kelvin, self.gamma, self.identity, self.max_gamma = kelvin, _f32(gamma), identity, max_gamma

    def matrix(self):
        return matrix(self.kelvin, self.gamma, self.identity)

    def handle(self, request):
        """The answer to one request, and whether the screens need new matrices."""
        text = request.rstrip('\r\n')
        _, space, args = text.partition(' ')
        if text.startswith('gamma'):
            return self._gamma(args) if space else (f'{_f32(self.gamma * 100):f}', False)
        if text.startswith('temperature'):
            return self._temperature(args) if space else (str(self.kelvin), False)
        if text.startswith('identity'):
            if not space or args == 'true':
                self.identity = True
                return 'ok', True
            if args == 'get':
                return ('true' if self.identity else 'false'), False
            if args == 'false':
                self.identity = False
                return 'ok', True
            return 'Invalid identity value (should be true or false)', False
        if text.startswith('reset'):
            return ('ok', True) if not space else (NO_PROFILE, False)
        if text.startswith('profile'):
            return NO_PROFILE, False
        return 'invalid command', False

    def _temperature(self, args):
        invalid = 'Invalid temperature (should be an integer in range 1000-20000)'
        found = _WHOLE.match(args[1:] if args[:1] in '+-' and args else args)
        if not found:
            return invalid, False
        value = int(found[1])
        if args[:1] in ('+', '-'):
            kelvin = min(20000, max(1000, self.kelvin + (value if args[0] == '+' else -value)))
        elif 1000 <= value <= 20000:
            kelvin = value
        else:
            return invalid, False
        self.kelvin, self.identity = kelvin, False
        return 'ok', True

    def _gamma(self, args):
        maximum = _f32(self.max_gamma * 100)
        invalid = f'Invalid gamma value (should be in range 0-{maximum:f}%)'
        found = _NUMBER.match(args[1:] if args[:1] in ('+', '-') else args)
        if not found:
            return invalid, False
        value = float(found[1])
        if args[:1] in ('+', '-'):
            percent = min(maximum, max(0., self.gamma * 100 + (value if args[0] == '+' else -value)))
        else:
            percent = value
        if not 0 <= percent <= maximum:
            return invalid, False
        self.gamma = _f32(percent / 100)
        return 'ok', True


def state_of(ask):
    """The state of the hyprsunset that runs now, asked through ask(request) -> answer or None. Without an answer the
    screens start neutral: the daemon sends its colour at once."""
    kelvin, gamma, identity = ask('temperature'), ask('gamma'), ask('identity get')
    if not (kelvin or '').strip().isdigit():
        return Sunset(identity=True)
    try:
        percent = float(gamma)
    except (TypeError, ValueError):
        percent = 100.
    if not math.isfinite(percent) or not 0 <= percent <= 100:
        percent = 100.
    return Sunset(kelvin=min(20000, max(1000, int(kelvin))), gamma=percent / 100, identity=identity == 'true')


def socket_path(env):
    """Where hyprsunset 0.4.0 listens (src/IPCSocket.cpp)."""
    runtime = env.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}'
    signature = env.get('HYPRLAND_INSTANCE_SIGNATURE')
    return Path(runtime) / 'hypr' / signature / '.hyprsunset.sock' if signature else Path(runtime) / 'hypr' / '.hyprsunset.sock'


def ask_socket(path, request, timeout=1.):
    """One request to whoever listens at path, as hyprctl sends it. None without an answer."""
    import socket
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect(str(path))
            client.sendall(request.encode())
            return client.recv(1024).decode(errors='replace').strip()
    except OSError:
        return None


def serve(conn, sunset, changed, own=None):
    """Answer what arrived on one connection; changed(sunset) when the screens need new matrices. False once the
    connection is done, so the caller closes and forgets it. own(request): the helper's own requests, which
    hyprsunset does not know; its answer, or None for a request that is hyprsunset's."""
    try:
        data = conn.recv(1024)
    except OSError:
        data = b''
    if not data:
        conn.close()
        return False
    request = data.decode(errors='replace')
    reply, change = own(request.rstrip('\r\n')) if own else None, False
    if reply is None:
        reply, change = sunset.handle(request)
    if change:
        changed(sunset)
    try:
        conn.sendall(reply.encode())
    except OSError:
        conn.close()
        return False
    return True


class Listener:
    """hyprsunset's socket, held by the helper. A hyprsunset started meanwhile (Omarchy's night-light key starts one
    when it finds none) takes the path before Hyprland turns it away; the helper takes it back (reclaim)."""

    def __init__(self, path):
        self.path = path
        self.sock = None
        self.inode = None
        self.open()

    def open(self):
        if self.sock:
            self.sock.close()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        import socket
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(self.path))
        self.sock.listen(10)
        self.inode = self.path.stat().st_ino

    def reclaim(self):
        try:
            if self.path.stat().st_ino == self.inode:
                return False
        except OSError:
            pass
        self.open()
        return True

    def close(self):
        if self.sock:
            self.sock.close()
        try:
            if self.path.stat().st_ino == self.inode:
                self.path.unlink()
        except OSError:
            pass


# ------------------------------------------------------------------ screens

def valid_screens(names):
    """Whether this is a list the settings take: up to 16 names as Hyprland gives them. The one rule for the
    settings (sunshift.validate) and the helper, so both refuse the same lists."""
    return isinstance(names, list) and len(names) <= 16 and all(
        isinstance(name, str) and SCREEN_NAME.fullmatch(name) for name in names)


def neutral_screens(config, last=frozenset()):
    """The screens that stay neutral, from Sunshift's settings file. No file, or none named, is none. A file that
    cannot be read or is half written (not JSON, no object, no list, an entry that is no screen name, more than 16)
    keeps the last choice that could be read: a broken file is no choice to make every screen warm (release audit
    14.12., A06). A list counts as a whole or not at all: the daemon refuses a list with one damaged entry, and
    the helper that took the rest of it coloured a screen that was to stay neutral (F-305)."""
    try:
        settings = json.loads(Path(config).read_text())
    except FileNotFoundError:
        return frozenset()
    except (OSError, ValueError, UnicodeError, RecursionError):  # RecursionError: nested too deeply
        return last
    if not isinstance(settings, dict):
        return last
    found = settings.get('neutral_screens', [])
    return frozenset(found) if valid_screens(found) else last


class Outputs:
    """The screens Hyprland announced, by their global number, in the order they came; plugged in again, a screen
    gets a new number, and its name brings its choice back."""

    def __init__(self):
        self.known = {}  # global -> [proxy, name or None]

    def add(self, global_id, proxy):
        self.known[global_id] = [proxy, None]

    def named(self, global_id, name):
        entry = self.known.get(global_id)
        if entry is None or entry[1] == name:
            return False
        entry[1] = name
        return True

    def remove(self, global_id):
        return self.known.pop(global_id, None) is not None

    def names(self):
        return sorted(name for _, name in self.known.values() if name)

    def plan(self, sunset, neutral):
        """(proxy, matrix) for every screen: none for a neutral one, hyprsunset's for the others. A screen not named
        yet follows the schedule, as all screens do with hyprsunset."""
        colour = sunset.matrix()
        return [(proxy, IDENTITY if name in neutral else colour) for proxy, name in self.known.values()]


# ------------------------------------------------------------------ hyprsunset

def _run(*args):
    import subprocess
    try:
        return subprocess.run(list(args), capture_output=True, timeout=3).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


def _ended(pid):
    """Whether a process found by pgrep has ended: gone, or a zombie its parent has not collected yet (the daemon
    collects a hyprsunset it started itself only in its next round, and pgrep still finds it until then)."""
    try:
        return Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[0] == 'Z'
    except (OSError, IndexError):
        return True


def _hyprsunset_runs(uid):
    """Whether the user runs a hyprsunset that has not ended; False also when pgrep cannot say."""
    import subprocess
    try:
        found = subprocess.run(['pgrep', '-x', '-u', uid, 'hyprsunset'], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return False
    pids = [pid for pid in found.stdout.split() if pid.isdigit()]
    return found.returncode == 0 and (not pids or not all(_ended(pid) for pid in pids))


def stop_hyprsunset(patience=3.):
    """End the user's own hyprsunset, never another user's, as the daemon and Omarchy's restart do it (pkill -x -u).
    True once none runs."""
    uid = str(os.getuid())
    if not _hyprsunset_runs(uid):
        return True
    _run('pkill', '-x', '-u', uid, 'hyprsunset')
    deadline = time.monotonic() + patience
    while _hyprsunset_runs(uid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(.05)
    return True


# ------------------------------------------------------------------ for the daemon

class Guard:
    """When the daemon starts the helper again after it ended by accident: later each time, and not at all after
    TRIES failures within WINDOW seconds, or at once for a failure that would only repeat. Then all screens follow
    the schedule through hyprsunset again, and error says why, for the panel. forgive() when the user chooses anew."""
    DELAYS = (2, 10, 30)
    TRIES = 3
    WINDOW = 600

    def __init__(self):
        self.forgive()

    def forgive(self):
        self.failures, self.next_start, self.error = [], 0., None

    def ended(self, code, now):
        if code == 0:
            return  # asked to end
        if code == EXIT_BLOCKED:
            self.error = ('Another program controls the screen colours, so every screen follows the schedule '
                          'through hyprsunset.')
            return
        if code == EXIT_UNAVAILABLE:
            self.error = ("python-pywayland could not reach Hyprland's colour protocol, so every screen follows the "
                          'schedule through hyprsunset.')
            return
        self.failures = [when for when in self.failures if now - when < self.WINDOW] + [now]
        if len(self.failures) >= self.TRIES:
            # What is seen and what to do, without a button's name: the button reads "Neutral · not yet" by then
            # (bedienung-3). The same choice alone starts nothing; off and on again does (EachScreen.step). The wait
            # is part of it: the panel takes the command from what the button shows, so two clicks before it has
            # redrawn both switch the screen off.
            self.error = ('A screen could not be set on its own, so all screens show the same colour for now. To try '
                          'again, click the button of the screen that is to stay neutral, wait until its text '
                          'changes, then click it again.')
        self.next_start = now + self.DELAYS[min(len(self.failures), len(self.DELAYS)) - 1]

    def may_start(self, now):
        return self.error is None and now >= self.next_start


class Keeper:
    """Whose helper this is. It does not outlive its daemon for long, so none is left holding the screens. Nor does it
    end at once: that sets every screen neutral, and across a reload of the bar the next daemon would start a helper
    only seconds later (Codex on 2.0, F-002). It waits HANDOVER seconds for the next daemon, which says `sunshift
    keeper <its pid>` and is the one it belongs to from then on. A daemon that ends for a reload can say `sunshift
    handover` first; Quickshell usually kills it before that, so a daemon that vanished is waited for in the same way.
    When none comes, the helper ends, and the screens go neutral as they do without it."""

    def __init__(self, parent, ppid=os.getppid, ended=None):
        self.parent, self.taken, self.until = parent, False, None
        self.ppid, self.ended = ppid, ended or _ended

    def handle(self, request, now):
        """The answer to one of the helper's own requests, None for any other."""
        if request == 'sunshift handover':
            self.until = now + HANDOVER
            return 'ok'
        found = re.fullmatch(r'sunshift keeper ([1-9]\d{0,9})', request)
        if found and int(found[1]) > 1:
            self.parent, self.taken, self.until = int(found[1]), True, None
            return f'ok {os.getpid()}'  # the daemon ends the helper by this number
        return None

    def gone(self, now):
        """Whether the helper is to end: its daemon is gone, and no next one is waited for any longer."""
        if self.parent is None:
            return False
        if not (self.ended(self.parent) if self.taken else self.ppid() != self.parent):
            return False
        if self.until is None:
            self.until = now + HANDOVER
        return now >= self.until


# ------------------------------------------------------------------ Wayland (needs python-pywayland; no test runs it)

def load_protocol(cache):
    """The Python classes of hyprland-ctm-control-v1, written by pywayland's own scanner from the shipped XML into
    Sunshift's cache folder, once per pywayland version. The generated code imports wl_output from a package
    `wayland` beside it, which here is pywayland's own."""
    import pywayland
    from pywayland.scanner import Protocol
    package = 'sunshift_ctm_' + re.sub(r'\W', '_', str(getattr(pywayland, '__version__', '0')))
    root = Path(cache) / package
    if not (root / 'hyprland_ctm_control_v1' / '__init__.py').exists():
        (root / 'wayland').mkdir(parents=True, exist_ok=True)
        (root / '__init__.py').write_text('')
        (root / 'wayland' / '__init__.py').write_text('from pywayland.protocol.wayland import *  # noqa: F403\n')
        Protocol.parse_file(str(PROTOCOL)).output(str(root), {'wl_output': 'wayland',
                                                                'hyprland_ctm_control_manager_v1': 'hyprland_ctm_control_v1'})
    if str(root.parent) not in sys.path:
        sys.path.insert(0, str(root.parent))
    return importlib.import_module(f'{package}.hyprland_ctm_control_v1').HyprlandCtmControlManagerV1


class Wayland:
    """The thin binding: the manager, the screens, and setting their matrices."""

    def __init__(self, manager_class, outputs, on_change):
        from pywayland.client import Display
        from pywayland.protocol.wayland import WlOutput
        self.outputs, self.on_change, self.blocked, self.manager = outputs, on_change, False, None
        self.display = Display()
        self.display.connect()
        self.registry = self.display.get_registry()

        def announced(registry, global_id, interface, version):
            if interface == 'hyprland_ctm_control_manager_v1' and self.manager is None:
                self.manager = registry.bind(global_id, manager_class, min(version, 2))
                self.manager.dispatcher['blocked'] = lambda *_: setattr(self, 'blocked', True)
            elif interface == 'wl_output':
                output = registry.bind(global_id, WlOutput, min(version, 4))
                output.dispatcher['name'] = lambda proxy, name: self.outputs.named(global_id, name)
                output.dispatcher['done'] = lambda proxy: self.on_change()
                self.outputs.add(global_id, output)
                self.on_change()

        def gone(registry, global_id):
            if self.outputs.remove(global_id):
                self.on_change()

        self.registry.dispatcher['global'] = announced
        self.registry.dispatcher['global_remove'] = gone
        self.display.roundtrip()  # the globals
        self.display.roundtrip()  # the screens' names, and `blocked`

    def apply(self, plan):
        if not self.manager or self.blocked:
            return
        for output, values in plan:
            self.manager.set_ctm_for_output(output, *values)
        self.manager.commit()
        self.display.flush()

    def fileno(self):
        return self.display.get_fd()

    def pending(self):
        """Handle what was read already (by a round trip), and send what waits, before the next wait."""
        self._dispatch(block=False)
        self.display.flush()

    def read(self):
        """Take what Hyprland sent."""
        self._dispatch(block=True)

    def _dispatch(self, block):
        try:
            self.display.dispatch(block=block)
        except RuntimeError as error:  # how python-pywayland reports a lost connection
            raise ConnectionError(f'Hyprland is gone: {error}') from error

    def close(self):
        if self.manager:
            self.manager.destroy()
        self.display.flush()
        self.display.disconnect()


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog='sunshift-ctm', description=__doc__.split('\n\n')[0])
    parser.add_argument('--config', required=True, help="Sunshift's settings file, for neutral_screens")
    parser.add_argument('--cache', default=str(Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'sunshift'))
    parser.add_argument('--parent', type=int, help='end when this process (the daemon) is gone')
    parser.add_argument('--neutral', action='append', default=[], help='a screen that stays neutral while the settings file cannot be read')
    args = parser.parse_args(argv)
    # Everything that can fail without changing the screens first: a failure here leaves hyprsunset in charge.
    try:
        manager_class = load_protocol(args.cache)
    except Exception as error:  # noqa: BLE001 - missing, or a pywayland whose scanner works otherwise
        print(f'sunshift-ctm: python-pywayland cannot load the protocol: {error}', file=sys.stderr)
        return EXIT_UNAVAILABLE
    path = socket_path(os.environ)
    sunset = state_of(lambda request: ask_socket(path, request))
    if not stop_hyprsunset():
        print("sunshift-ctm: hyprsunset did not end", file=sys.stderr)
        return EXIT_BUSY
    outputs, dirty = Outputs(), [True]
    try:
        wayland = Wayland(manager_class, outputs, lambda: dirty.__setitem__(0, True))
    except Exception as error:  # noqa: BLE001 - no Wayland display, or not Hyprland
        print(f'sunshift-ctm: {error}', file=sys.stderr)
        return EXIT_UNAVAILABLE
    # From here on the connection is closed on every way out: python-pywayland crashes as the process ends when it is
    # left open (signal 11), and the daemon would not learn why the helper ended (F-421).
    try:
        if wayland.manager is None:
            print('sunshift-ctm: this compositor has no hyprland-ctm-control-v1', file=sys.stderr)
            return EXIT_UNAVAILABLE
        if wayland.blocked:
            print('sunshift-ctm: another program holds the colour matrices', file=sys.stderr)
            return EXIT_BLOCKED
        return hold(wayland, outputs, sunset, dirty, args, path)
    except ConnectionError as error:
        print(f'sunshift-ctm: {error}', file=sys.stderr)
        return 1
    finally:
        wayland.close()  # Hyprland sets every screen neutral


def hold(wayland, outputs, sunset, dirty, args, path):
    """Hold the screens' colours and answer the socket, until the helper is asked to end. The exit code."""
    import select
    import signal
    running = [True]
    signal.signal(signal.SIGTERM, lambda *_: running.__setitem__(0, False))
    signal.signal(signal.SIGINT, lambda *_: running.__setitem__(0, False))
    listener, clients, keeper = Listener(path), [], Keeper(args.parent)
    neutral, stamp, checked = neutral_screens(args.config, frozenset(args.neutral if valid_screens(args.neutral) else ())), None, 0.
    try:
        while running[0]:
            if dirty[0]:
                wayland.apply(outputs.plan(sunset, neutral))
                dirty[0] = False
            wayland.pending()
            try:
                ready = select.select([wayland, listener.sock, *clients], [], [], .5)[0]
            except InterruptedError:
                continue
            for item in ready:
                if item is wayland:
                    wayland.read()
                elif item is listener.sock:
                    conn, _ = listener.sock.accept()
                    clients.append(conn)
                elif not serve(item, sunset, lambda _: dirty.__setitem__(0, True),
                               lambda request: keeper.handle(request, time.monotonic())):
                    clients.remove(item)
            if wayland.blocked:
                return EXIT_BLOCKED
            if time.monotonic() - checked >= .5:
                checked = time.monotonic()
                if keeper.gone(checked):
                    break
                listener.reclaim()
                try:
                    info = os.stat(args.config)
                    # As the daemon: a coarse clock, or one set back. And the time of the last change of its rights: a
                    # file that could not be read is read again once it can be.
                    found = (info.st_mtime_ns, info.st_ino, info.st_ctime_ns)
                except OSError:
                    found = None
                if found != stamp:
                    stamp, before = found, neutral
                    neutral = neutral_screens(args.config, neutral)
                    dirty[0] = dirty[0] or neutral != before
    finally:
        for conn in clients:
            conn.close()
        listener.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
