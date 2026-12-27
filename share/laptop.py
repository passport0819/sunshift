"""The laptop's own brightness while Sunshift dims: at 1 % as long as a quick profile or the bedtime dims the
screen, and back where it stood afterwards (the setting laptop_low, off until the user switches it on).

It is set once when the dimming begins. Whoever changes it after that has the last word: it is not pulled down again
before the next dimming begins, and it is not put back at the end. A file in the state folder holds where it stood, so a
restart, a crash or the plugin's end (Service.qml, onDestruction) finds the way back."""
import contextlib
import math
from pathlib import Path
import re
import sunshift as S

LAPTOP = 'laptop.json'


def level(device):
    """The backlight's own count, not a percentage: only that says whether somebody changed it."""
    try:
        return int((S.BACKLIGHT / device / 'brightness').read_text())
    except (OSError, ValueError):
        return None


def put(device, count):
    """Through brightnessctl, as Omarchy does: the kernel's file belongs to root. Whether it went through."""
    import subprocess
    try:
        return subprocess.run(['brightnessctl', '-q', '-d', device, 'set', str(count)], capture_output=True, timeout=3).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def remembered():
    """What the file says: the device, where it stood, and what Sunshift set; None when there is nothing to put back."""
    saved = S.read_json(S.STATE / LAPTOP, {})
    if not isinstance(saved, dict) or not isinstance(saved.get('device'), str) or not re.fullmatch(r'\w[\w.:-]*', saved['device']):
        return None
    return saved if all(type(saved.get(key)) is int and saved[key] >= 0 for key in ('before', 'low')) else None


def least(device):
    """1 % on the backlight's own scale, the least Omarchy's brightness keys set too, and never 0: many screens are
    black there, and look switched off or crashed (the user's choice, 24.12.)."""
    try:
        return max(1, round(int((S.BACKLIGHT / device / 'max_brightness').read_text()) / 100))
    except (OSError, ValueError):
        return 1


def ask_again(saved, now):
    """The screen stands at now, not at the level Sunshift set (saved['low']): because its driver goes no lower (or rounds
    down to 0), or because the user set that. Told once more, a driver stops at the same level again; what the user set
    gives way, and is put back at once. Notes in saved what it was. False when that is still not known."""
    device, seen = saved['device'], level(saved['device'])
    if seen is None:
        return False
    if seen != now:
        return True  # changed since: the user's
    done, seen = put(device, saved['low']), level(device)
    if done and seen == now:
        saved['low'] = now
        return True
    if not done and seen == now:
        return False
    if not put(device, now) and seen is not None:
        saved.update(before=now, low=seen)  # the user's level is the one to go back to, as soon as that works
        return True
    return done and seen is not None


def lower():
    """Remember where the laptop's screen stands and set it to 1 %. Nothing when it is no brighter already, or when
    Omarchy names no screen of the laptop's own."""
    device = S.panel_device()
    before = level(device) if device else None
    if before is None or before <= (count := least(device)):
        return
    # First, and also kept when the call fails: a run cut off right after finds it, and so does the end when the change
    # arrives after brightnessctl was given up on. pending: which level it came to is not known yet (settle).
    saved = dict(device=device, before=before, low=count, since=S.time.time())
    S.atomic_json(S.STATE / LAPTOP, saved | dict(pending=True))
    low = level(device) if put(device, count) else None
    if low is None:
        return  # which level it came to, or will yet, is not known: looked at when it is put back
    if low != count and not ask_again(saved, low):
        return  # still not known: asked again when it is put back
    try:
        S.atomic_json(S.STATE / LAPTOP, saved)
    except OSError:
        if level(device) == saved['low']:
            put(device, saved['before'])  # not without knowing the way back
        if level(device) not in (None, saved['low']):  # else what the file says is still needed
            with contextlib.suppress(OSError):
                (S.STATE / LAPTOP).unlink(missing_ok=True)
        raise


def settle():
    """A run was cut off before it noted which level the screen came to: that is the one it stands at, unless the user set
    it since. What the file says after that, or None; still pending when the screen could not be asked."""
    saved = remembered()
    if saved and saved.get('pending') is True:
        now = level(saved['device'])
        if now is None:
            return saved
        if now not in (saved['low'], saved['before']) and not ask_again(saved, now):
            return saved
        del saved['pending']
        with contextlib.suppress(OSError):  # still pending there, and asked again; what comes after this has to go on
            S.atomic_json(S.STATE / LAPTOP, saved)
    return saved


def began(profile, late, now, events):
    """When the dimming now in force began, at the earliest: the profile, or in the bedtime the night it belongs to; 0 when
    that is not known."""
    starts = []
    if profile:
        starts.append(profile.get('started'))
    if late:
        morning = S.night_morning(now, events)
        starts.append(morning and morning - 86400)
    return min(starts) if starts and all(type(start) in (int, float) for start in starts) else 0


def forget_older(start):
    """What an earlier dimming left (the user changed the level, and the computer went off before it was over) does not
    stand for the one that began at start: without this the next night's was never set. A level that is still Sunshift's
    own stays noted, as the way back is the same."""
    saved = settle()
    if not saved or saved.get('pending') is True or not since(saved) < start:
        return
    if level(saved['device']) not in (None, saved['low']):
        with contextlib.suppress(OSError):
            (S.STATE / LAPTOP).unlink(missing_ok=True)


def since(saved):
    """When the dimming in the file was last known to be in force; a file of 2.4 or older does not say: never too old."""
    return saved['since'] if type(saved.get('since')) in (int, float) else math.inf


def still_on():
    """Another profile or the bedtime took the dimming over: what the file says holds for that one too."""
    saved = remembered()
    if saved:
        with contextlib.suppress(OSError):
            S.atomic_json(S.STATE / LAPTOP, saved | dict(since=S.time.time()))


def gone(device):
    """Whether the screen the file names is no longer there and another has taken its place. One that only cannot be read
    just now is not gone."""
    return not (S.BACKLIGHT / device).is_dir() and S.panel_device() not in (None, device)


def restore(keep=False):
    """Back where it stood, unless somebody changed it meanwhile: then what the file said, with that level as `held`.
    What did not go through, or a level that cannot be read just now (review of 2.5, F-009), leaves the file for the next
    try. keep: leave it too when somebody changed the level, for the process that starts after this one in the same
    dimming."""
    saved, path = settle(), S.STATE / LAPTOP
    now = level(saved['device']) if saved else None
    if saved and (now is None or saved.get('pending') is True) and not (now is None and gone(saved['device'])):
        return None
    if saved and now == saved['low']:
        if not put(saved['device'], saved['before']):
            return None
        now = saved['before']
    changed = now is not None and now != saved['before']
    if not (keep and changed):
        with contextlib.suppress(OSError):  # left where it is, it is looked at again
            Path(path).unlink(missing_ok=True)
    return dict(saved, held=now) if changed else None


def allowed(c):
    """Whether the user wants it, and does not keep the laptop's own screen out of all of Sunshift's changes."""
    return c['laptop_low'] and not any(S.INTERNAL_SCREEN.match(name) for name in c['neutral_screens'])


def wanted(percent, why):
    """Whether Sunshift's own dimming rules the screen now: a quick profile's, or the bedtime's (brightness_rule)."""
    return why in ('profile', 'late') and round(percent) < 100


class Laptop:
    """Follows the dimming from round to round."""

    def __init__(self):
        self.low = None  # not known: the first round finds what a run before left; also while putting it back fails
        self.shown = 100  # the dimming's own brightness, as last seen
        self.held = None  # the dimming ended with a level that was not Sunshift's: an idle dimmer may be holding it
        self.tries, self.again = 0, 0.
        self.start = 0  # when the dimming in force began, as last said

    def step(self, want, percent=100, within=False, start=0):
        """True when the screen's brightness was set, so the caller does not take the change for the user's.
        within: a profile still runs, or the night's bedtime, whoever rules the brightness. When the user makes it
        darker still, Brightness takes over from them, and the laptop stays down until they end or it gets brighter.
        start: when the dimming in force began (began)."""
        if want or self.low and within and round(percent) < 100 and percent <= self.shown:
            want, self.shown = True, percent
        if want and self.low and start > self.start:
            still_on()
        elif want and self.low is None:
            forget_older(start)
        self.start = start
        if want == self.low:
            return self.after_a_dimmer() if self.held else False
        if want:
            fresh = self.low is not None or not remembered()
            self.low, self.held, self.tries = True, None, 0
            if fresh:  # else still in the dimming a run before began; what the user did since then counts
                lower()
            else:
                settle()
            return fresh
        if not (S.STATE / LAPTOP).exists():
            self.low = False
            return False
        if S.time.monotonic() < self.again:
            return False
        self.held = restore()
        failed = (S.STATE / LAPTOP).exists()
        self.tries = self.tries + 1 if failed else 0
        self.again = S.time.monotonic() + min(60, 2 ** self.tries) if failed else 0.
        self.low = None if failed else False
        return True

    def after_a_dimmer(self):
        """hypridle saved the 1 % and set a little more, the dimming ended, and now it puts the 1 % back: in one go from
        the level it held to exactly that. Any other change is the user's."""
        now = level(self.held['device'])
        if now is None or now == self.held['held']:  # not to be read just now: looked at again
            return False
        saved, self.held = self.held, None
        if now != saved['low']:
            return False
        S.atomic_json(S.STATE / LAPTOP, {key: saved[key] for key in ('device', 'before', 'low', 'since') if key in saved})
        self.low = None  # as at the end of the dimming, and tried again in the same way
        return self.step(False)
