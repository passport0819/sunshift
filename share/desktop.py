"""The desktop around Sunshift: hyprsunset, Hyprland's events, the files the daemon watches and the loop's
sleep.

Part of the program in sunshift.py, which imports this file once its own names exist and gives them out again:
a name that a test (or another part) may replace is looked up as `S.name` when it is used."""
import contextlib
import datetime as dt
import errno
import json
import math
import os
import re
import shutil
import signal
import solar
import time as _clock
from pathlib import Path
import sunshift as S
from sunshift import (
    LATE_BRIGHTNESS, PREVIEW, QUIT, TOGGLE_REQUEST, UNDIM_REQUEST, bedtime_starts, schedule_gamma,
    schedule_temperature, wall_stamp
)


def stop_process(process):
    """End a helper process, forcibly if it does not end within a second. Returns None, the process that is left. One
    that the kernel cannot end is left alone after a few seconds more, so the daemon never waits for it for good."""
    import subprocess
    process.terminate()
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=3)


_started = []  # launchers this daemon started itself, collected once they ended, so none is left as a zombie


def hyprsunset_runs():
    """Whether this user runs a hyprsunset, asked the way Omarchy's own night-light toggle asks (pgrep). None when
    that cannot be said."""
    import subprocess
    # One this daemon started and someone else ended (the helper for screens of their own, Omarchy's restart) is
    # found by pgrep until it is collected.
    S._started[:] = [process for process in S._started if process.poll() is None]
    try:
        found = subprocess.run(['pgrep', '-x', '-u', str(os.getuid()), 'hyprsunset'], capture_output=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return found.returncode == 0 if found.returncode in (0, 1) else None


def start_hyprsunset():
    """Start hyprsunset the way Omarchy's own night-light toggle does (uwsm-app -- hyprsunset), in a session of its
    own, so it outlives this process and the bar. False if it could not be started."""
    import subprocess
    S._started[:] = [process for process in S._started if process.poll() is None]
    if not shutil.which('hyprsunset'):
        return False  # not installed: nothing to start, and no launcher that fails every few seconds (robustheit-4)
    launcher = shutil.which('uwsm-app')
    try:
        S._started.append(subprocess.Popen([launcher, '--', 'hyprsunset'] if launcher else ['hyprsunset'],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, start_new_session=True))
    except OSError:
        return False
    return True


def hyprsunset_answers(seconds=3):
    """Wait until hyprsunset answers, for a few seconds at most."""
    import subprocess
    deadline = S.time.monotonic() + seconds
    while True:
        try:
            if S.ipc('temperature').isdigit():
                return True
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            pass
        if S.time.monotonic() >= deadline:
            return False
        S.time.sleep(.1)


def ensure_hyprsunset():
    """Sunshift needs a running hyprsunset, and Omarchy starts none at login: start one when none answers and
    none runs. True once one answers."""
    import subprocess
    try:
        if S.ipc('temperature').isdigit():
            return True
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        pass
    if S.hyprsunset_runs():
        return hyprsunset_answers()  # one is there and may still be starting
    return start_hyprsunset() and hyprsunset_answers()


def restart_colors():
    """Start hyprsunset afresh. Hyprland keeps the last colour hyprsunset gave each screen for as
    long as hyprsunset runs, also for a screen hyprsunset no longer reaches (a TV that was plugged
    in again stayed warm). When it exits, Hyprland sets every screen back to neutral, and the new
    one binds the screens connected now. True once the new one answers. Without systemd, as Omarchy's own
    omarchy-restart-hyprsunset does it, but the new one starts only once the old one is gone."""
    import subprocess
    try:
        subprocess.run(['pkill', '-x', '-u', str(os.getuid()), 'hyprsunset'], capture_output=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return False
    deadline = S.time.monotonic() + 3
    while S.hyprsunset_runs() is not False:
        for process in S._started:
            process.poll()  # one this daemon started directly is gone only once it is collected
        if S.time.monotonic() >= deadline:
            return False  # it did not end: a second one beside it would not get the screens
        S.time.sleep(.05)
    return start_hyprsunset() and hyprsunset_answers()


def hyprland_events():
    """Hyprland's event socket, where it announces screens being plugged in, or None."""
    import socket
    # An empty variable counts as unset, as everywhere else (Neon on 1.9.2, F-009).
    root = Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}') / 'hypr'
    signature = os.environ.get('HYPRLAND_INSTANCE_SIGNATURE')
    try:
        path = root / signature / '.socket2.sock' if signature else max(root.glob('*/.socket2.sock'), key=lambda p: p.stat().st_mtime)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    except (OSError, ValueError):
        return None
    try:
        sock.connect(str(path))
    except OSError:
        sock.close()
        return None
    return sock


class Watch:
    """Reads Hyprland's events: screens plugged in, and the class of the window in front."""

    def __init__(self):
        self.rest = b''      # start of an event whose end has not arrived yet
        self.window = None   # None: not known
        self.follow = True   # whether the window in front matters
        self.ask = False     # whether its full screen matters: then each change is asked from Hyprland
        self.mode = 0        # its full-screen mode, when asked

    def feed(self, data):
        """Take what arrived. Returns whether a screen was added and whether the window changed."""
        before, added, asked = self.window, False, False
        *lines, self.rest = (self.rest + data).split(b'\n')
        if len(self.rest) > 2 ** 16:
            self.rest = b''
        for line in lines:
            name, _, value = line.partition(b'>>')
            if name in (b'monitoradded', b'monitoraddedv2'):
                added = True
            elif name in (b'activewindow', b'fullscreen') and self.ask:  # which window, and how, is asked
                self.window, asked = None, True
            elif name == b'activewindow' and self.follow:  # CLASS,TITLE; only the class is kept
                self.window = value.partition(b',')[0].decode(errors='replace')
        return added, self.window != before or asked


def front_info():
    """Class and full-screen mode of the window in front, (None, 0) if Hyprland does not say. No title."""
    import subprocess
    try:
        result = subprocess.run(['hyprctl', 'activewindow', '-j'], capture_output=True, text=True, timeout=3)
        if result.returncode:
            return None, 0
        found = json.loads(result.stdout)
        mode = found.get('fullscreen')
        return str(found.get('class') or ''), mode if type(mode) is int else 0
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return None, 0


SHARE = Path(__file__).resolve().parent  # the program's own folder, which `omarchy plugin update` changes in place


# inotify: what happened to a file in a watched folder (linux/inotify.h).
IN_CLOSE_WRITE, IN_MOVED_FROM, IN_MOVED_TO, IN_CREATE, IN_DELETE = 0x8, 0x40, 0x80, 0x100, 0x200


IN_DELETE_SELF, IN_MOVE_SELF, IN_IGNORED = 0x400, 0x800, 0x8000


WATCH_MASK = IN_CLOSE_WRITE | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE | IN_DELETE_SELF | IN_MOVE_SELF


POLL_FILES = .5  # seconds: without inotify the files are compared this often instead


def watched_names():
    """The files whose change wakes the daemon at once, by folder: the settings, a pause, a profile, a preview and the
    brightness the user set in the late stage (the panel, the keys and the commands save them; the late brightness is
    written just after the settings, so a round that read the settings in between must be woken again), the requests of
    the night-light key, the brightness key and Quit, hyprsunset's own settings, the system's time zone, and the
    program's version (an update)."""
    folders = {}
    for folder, name in ((S.CONFIG, 'config.json'), (S.STATE, 'pause.json'), (S.STATE, 'profile.json'),
                         (S.STATE, LATE_BRIGHTNESS), (S.RUNTIME, TOGGLE_REQUEST), (S.RUNTIME, UNDIM_REQUEST), (S.RUNTIME, QUIT),
                         (S.RUNTIME, PREVIEW),
                         (hyprsunset_conf().parent, hyprsunset_conf().name), (S.LOCALTIME.parent, S.LOCALTIME.name),
                         (S.SHARE, 'VERSION')):
        folders.setdefault(str(folder), set()).add(name)
    config = S.CONFIG / 'config.json'
    if config.is_symlink():
        # A linked settings file (dotfiles) is saved into its target's folder: that folder is watched too, so a change
        # made there wakes the daemon at once; a link moved to another target is followed (release audit 14.12., A04).
        target = Path(os.path.realpath(config))
        folders.setdefault(str(target.parent), set()).add(target.name)
    return folders


def code_version(folder=None):
    """The version of the program on disk, None while there is none (the plugin is being removed)."""
    try:
        return ((folder or S.SHARE) / 'VERSION').read_text().strip() or None
    except OSError:
        return None


class Sleeper:
    """Where the daemon sleeps between rounds. It sleeps until the time it asks for, and wakes before that only when
    something happened: a file it watches changed (inotify), Hyprland said something (the event socket), a signal
    arrived, the bar that started it ended, a Wi-Fi lookup ended, the wall clock was set, or the computer woke from a
    suspend. The timer runs on the wall clock (timerfd, CLOCK_REALTIME): the monotonic clock stands still during a
    suspend, so a nap of five minutes would otherwise end five minutes after waking up."""

    def __init__(self, folders, parent=None, refresh=None):
        self.folders = {Path(folder): set(names) for folder, names in folders.items()}
        self.refresh = refresh  # gives the folders anew after a change: a linked settings file may point elsewhere now
        self.fd = self.timer = self.parent = self._libc = None
        self.wds, self.names = {}, {}  # watch number -> folder; folder watched -> names that count there
        self.version_changed = False
        self.slept = None  # the sleep clock as the round before the wait read it (S.asleep_so_far)
        try:
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if fd >= 0:
                self.fd, self._libc = fd, libc
        except (OSError, AttributeError):
            pass
        self.watch_folders()
        with contextlib.suppress(AttributeError, OSError):
            self.timer = os.timerfd_create(_clock.CLOCK_REALTIME, flags=os.TFD_NONBLOCK | os.TFD_CLOEXEC)
        if parent is not None:
            with contextlib.suppress(AttributeError, OSError):
                self.parent = os.pidfd_open(parent)
        # A signal (SIGTERM from the bar) ends the sleep at once: Python writes a byte to this pipe for it.
        self.wake_r, self.wake_w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            self.old_wakeup = signal.set_wakeup_fd(self.wake_w, warn_on_full_buffer=False)
        except ValueError:  # not the main thread
            self.old_wakeup = None

    @property
    def watching(self):
        """Whether every folder that counts is watched itself, not only through a parent that waits for it."""
        return self.fd is not None and all(folder in self.names and self.names[folder] >= names
                                           for folder, names in self.folders.items() if folder.is_dir())

    def watch_folders(self):
        """Watch each folder, or, while it does not exist (no settings saved yet, a folder taken away), the nearest
        folder above it for the one that leads there."""
        if self.fd is None:
            return
        wanted = {}
        for folder, names in self.folders.items():
            below, at = None, folder
            while not at.is_dir() and at.parent != at:
                below, at = at.name, at.parent
            wanted.setdefault(at, set()).update(names if below is None else {below})
        for wd, folder in list(self.wds.items()):
            if folder not in wanted:
                self._libc.inotify_rm_watch(self.fd, wd)
                del self.wds[wd]
        self.names = {}
        for folder, names in wanted.items():
            wd = self._libc.inotify_add_watch(self.fd, os.fsencode(folder), WATCH_MASK)
            if wd >= 0:
                self.wds[wd], self.names[folder] = folder, names

    def file_events(self):
        """Read what inotify says. Returns whether a file that counts changed."""
        import struct
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return False
        counts, offset = False, 0
        while offset + 16 <= len(data):
            wd, mask, _, size = struct.unpack_from('iIII', data, offset)
            name = data[offset + 16:offset + 16 + size].rstrip(b'\0').decode(errors='replace')
            offset += 16 + size
            folder = self.wds.get(wd)
            if mask & IN_IGNORED:
                self.wds.pop(wd, None)
            if folder is None:
                continue
            if mask & (IN_IGNORED | IN_DELETE_SELF | IN_MOVE_SELF) or name in self.names.get(folder, ()):
                counts = True
                if folder == S.SHARE and (name == 'VERSION' or not name):
                    self.version_changed = True
        if counts:
            if self.refresh is not None:
                self.folders = {Path(folder): set(names) for folder, names in self.refresh().items()}
            self.watch_folders()
        return counts

    def arm(self, seconds):
        """The timer on the wall clock: due after this many seconds awake or asleep. Cancelled when the clock is set or
        the computer wakes. False when that happened since the timer was armed last and nobody has read it yet
        (another event came first, or it was during the round): the kernel arms the timer, but says ECANCELED."""
        if self.timer is not None:
            try:
                os.timerfd_settime(self.timer, flags=os.TFD_TIMER_ABSTIME | os.TFD_TIMER_CANCEL_ON_SET,
                                   initial=max(_clock.time() + seconds, 1.))
            except OSError as error:
                if error.errno != errno.ECANCELED:
                    raise
                return False
        return True

    def wait(self, sock, seconds, watch, check=None, children=(), screens=()):
        """Sleep for seconds or until something happened. sock: Hyprland's event socket or None; watch: what was
        read from it; check: asked every POLL_FILES seconds while the files cannot be watched (no inotify), says
        whether one changed; children: process files (pidfd) of helpers whose end counts; screens: open backlight
        files whose change the kernel announces. Returns the socket (None once Hyprland closed it), whether a
        screen was plugged in, and what woke it ('time', 'files', 'version', 'signal', 'parent', 'child', 'clock',
        'window', 'screen', 'backlight')."""
        import select
        deadline = S.time.monotonic() + seconds
        polling = check is not None and not self.watching
        # A suspend or a clock set during the round itself, before the timer was armed: the next round comes at once.
        # The sleep clock says it also without such a timer. What comes from here on cancels the timer.
        if not self.arm(seconds) or self.slept is not None and S.asleep_so_far() - self.slept > S.WOKE_AFTER:
            return sock, False, 'clock'
        while (left := deadline - S.time.monotonic()) > 0:
            if polling and check():
                return sock, False, 'files'
            reads = [x for x in (sock, self.fd, self.timer, self.wake_r, self.parent, *children) if x is not None]
            # Without a timer on the wall clock a suspend is noticed within a minute.
            slice_ = min(left, POLL_FILES) if polling else left if self.timer is not None else min(left, 60)
            ready, _, flagged = select.select(reads, [], list(screens), slice_)
            if flagged:
                return sock, False, 'backlight'
            for item in ready:
                if item == self.wake_r:
                    with contextlib.suppress(OSError):
                        os.read(self.wake_r, 4096)
                    return sock, False, 'signal'
                if item == self.parent and self.parent is not None:
                    return sock, False, 'parent'
                if item in children:
                    return sock, False, 'child'
                if item == self.timer and self.timer is not None:
                    try:
                        os.read(self.timer, 8)
                    except BlockingIOError:
                        continue
                    except OSError:  # ECANCELED: the wall clock was set
                        return sock, False, 'clock'
                    return sock, False, 'time'
                if item == self.fd and self.fd is not None and self.file_events():
                    return sock, False, 'version' if self.version_changed else 'files'
                if item is sock:
                    try:
                        data = sock.recv(65536)
                    except OSError:
                        data = b''
                    if not data:
                        sock.close()
                        return None, False, 'screen'  # reconnected in the next round
                    plugged, moved = watch.feed(data)
                    if plugged or moved:
                        return sock, plugged, 'screen' if plugged else 'window'
        return sock, False, 'time'

    def close(self):
        if self.old_wakeup is not None:
            with contextlib.suppress(ValueError):
                signal.set_wakeup_fd(self.old_wakeup)
        for fd in (self.fd, self.timer, self.parent, self.wake_r, self.wake_w):
            close_fd(fd)


LOOK_AGAIN = 2  # seconds: what has no event of its own is looked at this often while it matters (a dimmed backlight)


def next_wait(**waits):
    """Seconds until the first of these is due (None: not at all): how long the daemon may sleep."""
    return max(.05, min(wait for wait in waits.values() if wait is not None))


def pidfd(pid):
    """A file that becomes readable when the process ends, None where there is none."""
    try:
        return os.pidfd_open(pid)
    except (AttributeError, OSError):
        return None


def close_fd(fd):
    """Close a file number, if there is one. Returns None."""
    if fd is not None:
        with contextlib.suppress(OSError):
            os.close(fd)


def backlight_files():
    """The backlights' current level, opened and read: the kernel marks such a file when the level changes (sysfs
    notifies actual_brightness), which wakes the daemon at once where that works."""
    files = []
    try:
        devices = list(S.BACKLIGHT.iterdir())
    except OSError:
        return files
    for device in devices:
        if device.name == 'appletb_backlight' or device.name.startswith('ddcci'):
            continue
        try:
            file = open(device / 'actual_brightness', 'rb', buffering=0)  # noqa: SIM115 - closed after the sleep
        except OSError:
            continue
        try:
            file.read()
        except OSError:
            file.close()
            continue
        files.append(file)
    return files


def schedule_wait(c, now, events=None):
    """Seconds until the scheduled colour has moved by the 4 K the daemon sends at a time while it fades, a minute at
    most; while it stays, until the next morning or evening starts."""
    events = events or S.schedule_events(c, now)
    here, light, last = schedule_temperature(c, now, events), schedule_gamma(c, now, events), None
    for step in (1, 2, 4, 8, 15, 30, 60):
        # The late stage may darken without warming (a late colour the same as the evening's): 1 % counts as well.
        if abs(schedule_temperature(c, now + step, events) - here) >= 4 or abs(schedule_gamma(c, now + step, events) - light) >= 1:
            return last or step
        last = step
    if schedule_temperature(c, now + 60, events) != here or schedule_gamma(c, now + 60, events) != light:
        return 60  # the slow start or end of a fade
    coming = [event[0] for event in events if event[0] > now] + bedtime_starts(c, now, events)
    return max(1., min(coming, default=now + 3600) - now)


def profile_wait(times, now):
    """Seconds until hyprsunset's next own profile time, after which the colour is set again; one second while in
    the few seconds after one, so it is set in each of them. None without such times."""
    if not times:
        return None
    if after_profile_time(times, now):
        return 1.
    today = dt.datetime.fromtimestamp(now).date()
    coming = [stamp for days in (0, 1, 2) for minute in times
              if (stamp := wall_stamp(today + dt.timedelta(days=days), minute // 60, minute % 60)) > now]
    return min(coming) - now + .5 if coming else None


def forget_old_searches():
    """Online searches older than 30 days leave also for someone who never opens the panel again (review F-008)."""
    try:
        solar.has_searches(S.STATE)
    except OSError:
        pass


def screen_temperature():
    """The colour hyprsunset shows now in Kelvin, None if it does not say."""
    import subprocess
    try:
        answer = S.ipc('temperature')
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return None
    return int(answer) if answer.isdigit() else None


def leave_neutral():
    """The screen neutral for good, and 6500 K as the number hyprsunset names: `identity` keeps the number it had, and
    Omarchy's night light reads one below 6000 K as switched on. Tried up to three times. False when hyprsunset refused
    or did not answer; the screen may be neutral all the same."""
    import subprocess
    seen = None
    for tried in range(3):
        if tried:
            S.time.sleep(.2)
        seen = screen_temperature()
        try:
            if seen not in (None, 6500):  # 6500 K is a trace warmer than neutral (F-420)
                S.ipc('temperature', 6500)
            S.ipc('identity')
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            if seen is None:
                return False  # it answers nothing at all
            continue
        if seen is not None:
            return True
    if seen is not None:
        with contextlib.suppress(RuntimeError, OSError, subprocess.TimeoutExpired):
            S.ipc('identity')
    return seen is None  # it never said its number, but took each command


def stands_neutral():
    """Whether hyprsunset stands at neutral, with 6500 K as its number. One that does not say is told both."""
    import subprocess
    try:
        return screen_temperature() == 6500 and S.ipc('identity', 'get') == 'true'
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return False


KEY_WINDOW = 3  # seconds: a colour set by someone else and overwritten this shortly before the request still counts


def screen_gamma():
    """The software brightness hyprsunset (or Sunshift's helper) shows now, in whole percent, or None when it does not
    say."""
    import subprocess
    try:
        found = float(S.ipc('gamma'))
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
        return None
    return round(found) if math.isfinite(found) and 0 <= found <= 200 else None


def key_pressed(seen, sent, since_foreign):
    """Whether a `nightlight refresh` came from Omarchy's night-light key or menu entry. Their script
    (omarchy-toggle-nightlight) sets 4000 K or 6500 K on hyprsunset itself and only then says `refresh`, so the
    screen then shows a colour Sunshift did not set: never its own, as the script sets 6500 K only over a warm screen
    and 4000 K only over a neutral one. seen: the screen's colour now; sent: the one Sunshift set last (None: none
    yet); since_foreign: seconds since Sunshift last found a foreign colour just before overwriting it with its
    own, for a key pressed in the moment before a regular send. A refresh that finds Sunshift's own colour and no such
    moment is someone asking for the state, not a key."""
    if since_foreign is not None and 0 <= since_foreign <= KEY_WINDOW:
        return True
    return seen is not None and sent is not None and seen != sent


def hyprsunset_conf():
    """hyprsunset's own settings, which Sunshift only reads."""
    return S.CONFIG.parent / 'hypr' / 'hyprsunset.conf'


PROFILE_TIME = re.compile(r'^\s*time\s*=\s*(\d{1,2}):(\d{2})\s*(?:#.*)?$')


REASSERT_AFTER_PROFILE = 5  # seconds after one of hyprsunset's own profile times in which every round sets the colour


def profile_times(text):
    """The times of day, in minutes, at which hyprsunset applies a profile of its own settings file. Omarchy's
    file has one that sets the screen neutral at 07:00; Sunshift leaves the file alone and sets its colour again
    right after each of these times."""
    found = set()
    for line in text.splitlines():
        match = PROFILE_TIME.match(line)
        if match and int(match[1]) < 24 and int(match[2]) < 60:
            found.add(int(match[1]) * 60 + int(match[2]))
    return sorted(found)


def read_profile_times():
    try:
        return profile_times(hyprsunset_conf().read_text(errors='replace'))
    except OSError:
        return []


def after_profile_time(times, now, within=REASSERT_AFTER_PROFILE):
    """Whether now is within a few seconds after one of hyprsunset's profile times, on this computer's clock, which
    hyprsunset goes by."""
    if not times:
        return False
    clock = S.time.localtime(now)
    second = clock.tm_hour * 3600 + clock.tm_min * 60 + clock.tm_sec
    return any(0 <= second - minute * 60 < within for minute in times)


def quit_marked():
    return (S.RUNTIME / QUIT).exists()
