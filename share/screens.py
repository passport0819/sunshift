"""One colour for all screens, or a screen left out of the filter (the helper that talks to Hyprland's
colour management).

Part of the program in sunshift.py, which imports this file once its own names exist and gives them out again:
a name that a test (or another part) may replace is looked up as `S.name` when it is used."""
import contextlib
import json
import math
import os
import re
import signal
import sys
from i18n import localize, tr
from pathlib import Path
import sunshift as S
from sunshift import solar_settings
from desktop import close_fd, pidfd, stop_process


# The helper for screens of their own (ctm.py); a test puts a stand-in here.
CTM_HELPER = os.environ.get('SUNSHIFT_CTM_HELPER') or str(Path(__file__).resolve().with_name('ctm.py'))


SCREENS_HINT = 'To leave one screen without the filter, for example a TV, install the extra package python-pywayland.'


UNANSWERED = 3  # rounds in a row in which the helper did not answer: then it counts as failed


class Adopted:
    """A helper the daemon before this one started, taken over with the colours it holds (EachScreen). Not a child
    of this process, so how it ended is not known: 1, an accident. Its number alone is no hold on it, as another
    process may get that number once it ended: a pidfd, opened right after it answered, stays with this one process.
    Where there is none, the time it started tells it from another."""

    def __init__(self, pid):
        self.pid, self.returncode, self.fd, self.born = pid, None, None, None
        try:
            self.fd = os.pidfd_open(pid)
        except ProcessLookupError:
            self.returncode = 1
        except (AttributeError, OSError):
            self.born = self._birth()

    def _birth(self):
        """When the process with this number started, in the kernel's own count; None once it ended."""
        try:
            fields = Path(f'/proc/{self.pid}/stat').read_text().rpartition(')')[2].split()
            return None if fields[0] == 'Z' else fields[19]
        except (OSError, IndexError):
            return None

    def poll(self):
        import select
        if self.returncode is None:
            if self.fd is not None:
                ended = bool(select.select([self.fd], [], [], 0)[0])
            else:
                ended = self.born is None or self._birth() != self.born
            if ended:
                self.returncode, self.fd = 1, close_fd(self.fd)
        return self.returncode

    def wait(self, timeout=None):
        import subprocess
        deadline = None if timeout is None else S.time.monotonic() + timeout
        while self.poll() is None:
            if deadline is not None and S.time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(['sunshift-ctm'], timeout)
            S.time.sleep(.02)
        return self.returncode

    def _signal(self, number):
        if self.poll() is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            if self.fd is not None:
                signal.pidfd_send_signal(self.fd, number)
            else:
                os.kill(self.pid, number)

    def terminate(self):
        self._signal(signal.SIGTERM)

    def kill(self):
        self._signal(signal.SIGKILL)


class EachScreen:
    """Screens of their own (optional): while at least one screen is to stay neutral and python-pywayland is
    installed, the helper (ctm.py) holds the screens' colours in hyprsunset's place and answers its socket, so the
    daemon talks to it as to hyprsunset. Started again when it ends by accident; after repeated failures hyprsunset
    is in charge again and error says why (ctm.Guard).
    Across a reload of the bar the helper stays, as ending it sets every screen neutral: the daemon that goes asks it
    to wait (hand_over), and the next one takes it over instead of starting its own (Codex on 2.0, F-002).
    ask(request): one of the helper's own requests on hyprsunset's socket, its answer or None. With a stand-in for
    spawn and none for ask, nothing is asked: a test must not reach the helper of the desktop it runs on."""

    def __init__(self, spawn=None, ask=None):
        import ctm
        self.guard, self.process, self.wish, self.missed = ctm.Guard(), None, (), 0
        self.ask = ask or (self._ask if spawn is None else lambda request: None)
        self.spawn = spawn or self._spawn
        self.fd = None  # readable once the helper ended: its end wakes the sleeping daemon
        self.looked = False  # whether a helper left waiting by the daemon before was looked for

    @staticmethod
    def _ask(request):
        import ctm
        return ctm.ask_socket(ctm.socket_path(os.environ), request)

    def _waiting(self):
        """The helper the daemon before this one left waiting, now this daemon's; None when there is none."""
        self.looked = True
        found = re.fullmatch(r'ok ([1-9]\d*)', self.ask(f'sunshift keeper {os.getpid()}') or '')
        return Adopted(int(found[1])) if found else None

    def _forget(self):
        self.process, self.fd = None, close_fd(self.fd)

    def due(self, now):
        """Seconds until a helper that ended may be started again, None when none is waiting to start."""
        if not self.wish or self.process or self.guard.error is not None:
            return None
        return max(0., self.guard.next_start - now)

    @property
    def active(self):
        return self.process is not None

    @property
    def error(self):
        return self.guard.error

    def _spawn(self):
        import subprocess
        return subprocess.Popen([sys.executable, '-P', CTM_HELPER, '--config', str(S.CONFIG / 'config.json'),
                                 '--parent', str(os.getpid()), *(f'--neutral={name}' for name in self.wish)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def step(self, neutral, now):
        """Start or end the helper as the settings ask. True when the colours changed hands: whoever let go of them
        left every screen neutral, so the daemon sends its colour again (and starts hyprsunset when it is in charge)."""
        import ctm
        wish = tuple(neutral) if neutral and ctm.available() else ()
        if wish != self.wish:
            self.wish = wish
            self.guard.forgive()  # a new choice: worth another try
        switched = False
        if self.process and self.process.poll() is not None:
            self.guard.ended(self.process.returncode, now)
            self._forget()
            switched = True
        waiting = None if self.looked or self.process else self._waiting()
        if waiting and not wish:
            # Nobody needs it any more (the settings changed during the reload): ended now, with hyprsunset taking
            # over at once, instead of on its own seconds later.
            stop_process(waiting)
            return True
        if wish and not self.process and (waiting or self.guard.may_start(now)):
            try:
                self.process, self.missed = waiting or self.spawn(), 0
                pid = getattr(self.process, 'pid', None)
                self.fd = pidfd(pid) if pid else None
            except OSError:
                self.guard.ended(1, now)
                return switched
            return True
        if not wish and self.process:
            return self.stop()
        return switched

    def answered(self):
        self.missed = 0

    def unanswered(self, now):
        """The helper runs but did not answer. True once it was ended for that, as a failure."""
        if not self.process:
            return False
        self.missed += 1
        if self.missed < UNANSWERED:
            return False
        self.stop()
        self.guard.ended(1, now)
        return True

    def hand_over(self):
        """The daemon ends for a reload of the bar: the helper stays with the colours and waits for the next daemon.
        One that does not take the request is ended instead. True if it ran."""
        if not self.process:
            return False
        if self.process.poll() is None and self.ask('sunshift handover') == 'ok':
            self._forget()
            return True
        return self.stop()

    def stop(self):
        """End the helper; Hyprland then sets every screen neutral. True if it ran."""
        if not self.process:
            return False
        stop_process(self.process)
        self._forget()
        return True


def monitors():
    """The screens connected now, as Hyprland names and describes them; none when it does not say."""
    import ctm
    import subprocess
    try:
        result = subprocess.run(['hyprctl', 'monitors', '-j'], capture_output=True, text=True, timeout=3)
        found = json.loads(result.stdout) if result.returncode == 0 else []
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    if not isinstance(found, list):
        return []
    return [dict(name=m['name'], description=m.get('description') if isinstance(m.get('description'), str) else '')
            for m in found if isinstance(m, dict) and isinstance(m.get('name'), str) and ctm.SCREEN_NAME.fullmatch(m['name'])]


def screens_info(c, s):
    """The panel's Screens part: whether screens of their own can be had (python-pywayland), and if so every screen
    connected now and every one chosen to stay neutral, also while it is unplugged; whether the helper holds the
    colours now (active), and why not after it failed (error)."""
    import ctm
    if not ctm.available():
        return dict(available=False, hint=tr(SCREENS_HINT), list=[], active=False, error=None)
    neutral = c['neutral_screens']
    connected = monitors()
    names = {m['name'] for m in connected}
    error = s.get('screens_error')
    active = s.get('each_screen') is True
    sent = s.get('sent')
    # The colour the service sent last (status.json), which every screen that follows gets; a stopped service has set
    # every screen neutral. Nothing sent yet: none is claimed.
    kelvin = 6500 if s.get('stopped') else round(sent) if type(sent) in (int, float) and math.isfinite(sent) else None

    def colour(name, is_connected):
        """State and kelvin of one screen. A screen chosen to stay neutral is so only while the helper holds the colours
        (active); until then (waiting) and after it failed (failed), hyprsunset gives it the schedule's colour."""
        if name not in neutral:
            return dict(state='follows', kelvin=kelvin)
        if not is_connected:
            return dict(state='away', kelvin=None)
        if s.get('stopped') or active:
            return dict(state='neutral', kelvin=None)
        return dict(state='failed' if error else 'waiting', kelvin=kelvin)

    shown = [m | dict(connected=True, neutral=m['name'] in neutral) for m in connected]
    shown += [dict(name=name, description='', connected=False, neutral=True) for name in neutral if name not in names]
    shown = [m | colour(m['name'], m['connected']) for m in shown]
    return dict(available=True, hint='', list=shown, active=active,
                error=localize(error) if isinstance(error, str) and error else None)


def set_screen(name, choice):
    """One screen follows the schedule or stays neutral, kept by its name, so a screen plugged in later keeps its
    choice. Under the settings lock, so another change made meanwhile stays."""
    import ctm
    if choice not in ('follow', 'neutral'):
        raise ValueError('Use follow or neutral.')
    if not isinstance(name, str) or not ctm.SCREEN_NAME.fullmatch(name):
        raise ValueError('Name the screen as Hyprland does, e.g. DP-1 (see: sunshift screens).')

    def save(read):
        saved = S.read_config()
        before = saved.get('neutral_screens') if isinstance(saved.get('neutral_screens'), list) else []
        chosen = [n for n in before if n != name] + ([name] if choice == 'neutral' else [])
        c = solar_settings(saved | dict(neutral_screens=chosen))
        if chosen != before:
            S.atomic_json(S.CONFIG / 'config.json', c, read)
        return c
    c = S.change_config(save)
    if choice == 'follow':
        note = f'{name} follows the schedule'
    else:
        note = f'{name} stays neutral' if ctm.available() else f'{name} stays neutral once python-pywayland is installed'
    return dict(config=c, note=note)
