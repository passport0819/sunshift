"""The laptop's own brightness while Sunshift dims: at its lowest as long as a quick profile or the bedtime dims the
screen, and back where it stood afterwards (the setting laptop_low, off until the user switches it on).

It is set once when the dimming begins. Whoever changes it after that has the last word: it is not pulled down again
before the next dimming begins, and it is not put back at the end. A file in the state folder holds where it stood, so a
restart, a crash or the plugin's end (Service.qml, onDestruction) finds the way back."""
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


def lower():
    """Remember where the laptop's screen stands and set it to its lowest. Nothing when it is there already, or when
    Omarchy names no screen of the laptop's own."""
    device = S.panel_device()
    before = level(device) if device else None
    if not before:
        return
    path = S.STATE / LAPTOP
    S.atomic_json(path, dict(device=device, before=before, low=0))  # first: a run cut off right after finds it
    if not put(device, 0):
        path.unlink(missing_ok=True)
        return
    low = level(device)
    if low:  # a driver that goes no lower than this
        S.atomic_json(path, dict(device=device, before=before, low=low))


def restore():
    """Back where it stood, unless somebody changed it meanwhile. What did not go through is tried again later."""
    saved = remembered()
    if saved and level(saved['device']) == saved['low'] and not put(saved['device'], saved['before']):
        return
    (S.STATE / LAPTOP).unlink(missing_ok=True)


def wanted(c, percent, why):
    """Whether Sunshift's own dimming rules the screen now: a quick profile's, or the bedtime's (brightness_rule)."""
    return c['laptop_low'] and why in ('profile', 'late') and round(percent) < 100


class Laptop:
    """Follows the dimming from round to round."""

    def __init__(self):
        self.low = None  # not known yet: the first round finds what a run before left

    def step(self, want):
        """True when the screen's brightness was set, so the caller does not take the change for the user's."""
        if want == self.low:
            return False
        first, self.low = self.low is None, want
        if want and first and remembered():
            return False  # still in the dimming a run before began; what the user did since then counts
        if not want and not (S.STATE / LAPTOP).exists():
            return False
        lower() if want else restore()
        return True
