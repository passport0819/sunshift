#!/usr/bin/python3
"""Sunshift: night light on a schedule for the Omarchy bar.

The bar runs this program from the plugin's own folder: `daemon` as a child of the bar's Sunshift service
(Service.qml), everything else for a click in the panel or a command sent through the bar
(omarchy-shell passport0819.sunshift ...).

The program is split by task. This file holds the settings, the schedule and what the screen's colour and brightness
should be; the other parts are imported at its end, give their names out again, and are written the same way:
holds.py        holds, previews, profiles and pauses
desktop.py      hyprsunset, Hyprland's events, the watched files and the loop's sleep
screens.py      a colour for each screen, or a screen left out
loop.py         the daemon: one round after the other
panel_data.py   what the panel and the bar icon read
Callers and tests reach every name as `sunshift.name`; a part looks a name that may be replaced up in this module."""
import argparse
from contextlib import contextmanager
import contextlib
import datetime as dt
import fcntl
import itertools
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import time
import time as _clock  # the real clocks, also where a test stands in for time
from zoneinfo import ZoneInfo
from i18n import localize, tr
import solar

if __name__ == '__main__':  # run as a script: the parts import `sunshift`, which must be this very module
    sys.modules['sunshift'] = sys.modules['__main__']

# Imported where they are used: Python starts anew for every key press and every look of the panel, and these are
# needed only by the service, a search online, a pause or a write (Neon review I-002). Callers and tests still
# reach them as module attributes.
_LATER = frozenset({'select', 'socket', 'subprocess', 'tempfile'})


def __getattr__(name):
    if name in _LATER:
        return __import__(name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')

# An empty variable counts as unset, as in the panel and the installer (DeepSeek R-003).
CONFIG = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'sunshift'
STATE = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'sunshift'


def runtime_dir(env, users=Path('/run/user')):
    """What changes every few seconds (the status) or lives only until it is read (a key's request) is kept in the
    session's runtime folder, which lies in memory and is emptied at logout: no disk writes around the clock (IMP-04).
    A shell without the variable (a script, ssh) finds the same folder by the user's number, as systemd makes it, so
    it reads the status the service writes (review F-008); without any, the state folder as before."""
    run = env.get('XDG_RUNTIME_DIR') or ''
    if run.startswith('/'):
        return Path(run) / 'sunshift'
    own = users / str(os.getuid())
    try:
        if own.is_dir() and own.stat().st_uid == os.getuid():
            return own / 'sunshift'
    except OSError:
        pass
    return STATE


RUNTIME = runtime_dir(os.environ)
DEFAULT = dict(morning='07:00', evening='20:00', day=6500, night=4000, transition=60,
               mode='manual', location=None, sunrise_offset=0, sunset_offset=0, auto_locate=False,
               brightness=100, pause_apps=[], pause_fullscreen=False, hints=True, osm_search=False, twilight=False,
               neutral_screens=[], bedtime=False, bedtime_start='23:00', bedtime_night=2700, bedtime_brightness=100,
               preview_tried=False, place_later=False, laptop_low=False)
RELOCATE_EVERY, RELOCATE_RETRY = 12 * 3600, 15 * 60
NOT_RUNNING = 'Sunshift is not running.'  # the panel shows its Start button for exactly this text
NO_HYPRSUNSET = 'hyprsunset is not installed, so Sunshift cannot colour the screen. Install the package hyprsunset.'
HYPRSUNSET_SILENT = 'hyprsunset is not running, so Sunshift cannot colour the screen. Sunshift keeps trying to start it.'
REVIVE_QUICKLY = 6  # starts of hyprsunset tried 10 seconds apart; after that one a minute
NOT_NEUTRAL = 'colours not reset; run: omarchy-restart-hyprsunset'  # kept while off (review of 1.9.2, F-009)
# Marks and requests in the runtime folder, which is emptied at logout. QUIT: the user quit Sunshift, and it stays off
# until started again or the next login, also when the bar restarts. TOGGLE_REQUEST: Omarchy's night-light key or menu
# entry was used (the bar's service writes it when `nightlight refresh` arrives).
QUIT = 'quit'
TOGGLE_REQUEST = 'toggle-request'
LOCKED = 3  # the daemon's exit code when another Sunshift already runs: the bar tries again later
UPDATED = 75  # the daemon's exit code when the program on disk is a newer version: the bar starts it again at once
# Seconds between two settings of the colour when nothing else is due. hyprsunset keeps the colour by itself, and
# whatever is known to change it wakes the daemon at once: the night-light key (its `refresh`), a screen plugged in,
# hyprsunset's own profile times, the settings, a pause, a profile. Left over is someone setting a colour without
# saying so (hyprctl typed by hand, a hyprsunset restarted by another program): put right within five minutes, for
# one or two hyprctl calls each time instead of two or three every 10 seconds.
REASSERT_EVERY = 300
SETTLE = 3  # seconds after the program's version changed before it counts: an update writes many files
MAX_PAUSE_MINUTES = 7 * 24 * 60  # a longer pause is "until you resume" (0): a huge end time breaks the panel's read
LOCALTIME = Path('/etc/localtime')
BACKLIGHT = Path(os.environ.get('SUNSHIFT_BACKLIGHT', '/sys/class/backlight'))
MOON = '\U000f0594'  # the panel's night icon, for the on-screen display
# Quick profiles: a colour, and for some a brightness, until the next morning. None keeps the slider's brightness.
PROFILES = {
    'reading': dict(name='Reading', temperature=3400, brightness=None),
    'movie': dict(name='Movie', temperature=4500, brightness=None),
    'candlelight': dict(name='Candlelight', temperature=2300, brightness=60),
    'late-night': dict(name='Late night', temperature=2700, brightness=45),
}
# A colour of the user's own, held as long as a pause can last or until the user lets go; the slider's range. The
# lowest is hyprsunset's own (0.4.0: "an integer in range 1000-20000"), which the helper for single screens keeps too.
HOLD = dict(minimum=1000, maximum=6500, step=100)
# A colour shown for a moment while a colour slider moves or the wheel turns over the bar icon, in the runtime folder:
# a restart of the bar or the session never leaves it on the screen.
PREVIEW = 'preview.json'
PREVIEW_ENDED = 'preview-ended.json'  # when a preview was last ended: one asked for before that comes too late
PREVIEW_SECONDS = 10
MAX_NIGHT_STEPS = (HOLD['maximum'] - HOLD['minimum']) // HOLD['step']
# The late stage of the evening ("bedtime"): from the bedtime on, the screen fades over this many seconds to the late
# colour and brightness, and keeps them until the morning fade. A fixed half hour, not the Fade setting: that can be
# three hours, or follow the twilight, and the late stage is meant to have arrived soon after the bedtime.
BEDTIME_FADE = 30 * 60
HOLD_GLIDE = 60  # seconds from a held colour back to the schedule when the hold ends (the user's choice)
LATE_BRIGHTNESS = 'late-brightness.json'  # the user set the brightness in the late stage: it counts until morning


def fade_speed():
    """How many times faster colours fade. Only the tests set it, so they need not wait half a minute per fade."""
    try:
        value = float(os.environ.get('SUNSHIFT_FADE_SPEED', 1))
    except ValueError:
        return 1.
    return min(100., max(1., value)) if math.isfinite(value) else 1.


class Outdated(Exception):
    """The file on the disk is no longer the one the new content was made from."""


def atomic_json(path, data, read=False):
    """Replace a file in one step. read: the file_stamp() taken before it was read; when an editor or another program
    has saved it since, nothing is written (Outdated)."""
    import tempfile
    path = Path(os.path.realpath(path))  # a linked file (dotfiles) stays a link (DeepSeek R-004)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.tmp-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())  # on the disk before the old file is replaced, not an empty one after a power cut
        solar.set_mode(name, path)
        if read is not False and file_stamp(path) != read:
            raise Outdated
        os.replace(name, path)
        solar.sync_folder(path.parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read_json(path, default):
    """A state file, or the default when it is not there or damaged. RecursionError: JSON nested too deeply, which
    is no ValueError and passed every reader as an "unexpected answer" (robustheit-3)."""
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else default.copy()
    except (OSError, ValueError, RecursionError):
        return default.copy()


def read_config():
    """The saved settings. No file is the first start: the defaults. A file that is not valid JSON or cannot be
    read is an error, not the defaults, which the next save would write over the user's file (Fable R-006, D-3)."""
    path = CONFIG / 'config.json'
    try:
        text = path.read_text()
    except FileNotFoundError:
        return DEFAULT.copy()
    except (OSError, UnicodeError) as error:  # UnicodeError: bytes that are not UTF-8
        raise ValueError(f'Cannot read {path} ({getattr(error, "strerror", None) or error}). Fix or remove it first.') from None
    try:
        value = json.loads(text)
    except RecursionError:  # no ValueError (robustheit-3). A message of its own, so its reason is translated too.
        raise ValueError(f'{path.name} is not valid JSON (nested too deeply). Fix or remove {path} first.') from None
    except ValueError as error:
        raise ValueError(f'{path.name} is not valid JSON ({error}). Fix or remove {path} first.') from None
    if not isinstance(value, dict):
        raise ValueError(f'{path.name} must hold a JSON object. Fix or remove {path} first.')
    return value


def open_lock(path):
    """A lock file of Sunshift's own, opened without emptying it and never through a link put in its place, which
    could empty another file (Fable on 1.9.2). A link fails with OSError."""
    return os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), 'a')


@contextmanager
def config_lock():
    """Held while settings are read, changed and saved, so no change overwrites another."""
    STATE.mkdir(parents=True, exist_ok=True)
    with open_lock(STATE / 'config.lock') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


CHANGED_BY_OTHERS = 'The settings were changed by another program meanwhile, so nothing was saved. Try again.'


def change_config(change):
    """Run change(read) under the settings lock: it reads config.json, puts its change in and saves the file with
    atomic_json(..., read). The lock keeps only Sunshift's own processes apart, so when an editor saved the file in
    between, change runs once more on what is there now, and its edit stays; the second time it is given up. Left is
    the moment between the last look and the replacement."""
    with config_lock():
        for _ in range(2):
            with contextlib.suppress(Outdated):
                return change(config_stamp())
    raise ValueError(CHANGED_BY_OTHERS)


def minutes(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
        raise ValueError('Enter times as HH:MM, e.g. 07:00.')
    hour, minute = map(int, value.split(':'))
    return hour * 60 + minute


def validate(config):
    c = DEFAULT | config
    morning, evening = minutes(c['morning']), minutes(c['evening'])
    minutes(c['bedtime_start'])
    for key, lo, hi in [('day', 2500, 6500), ('night', HOLD['minimum'], 6500), ('transition', 5, 180),
                        ('bedtime_night', HOLD['minimum'], 6500), ('bedtime_brightness', 40, 100)]:
        if type(c[key]) is not int or not lo <= c[key] <= hi:
            raise ValueError(f'{key}: Value must be between {lo} and {hi}.')
    if type(c['brightness']) is not int or not 40 <= c['brightness'] <= 100:
        raise ValueError('brightness: Value must be between 40 and 100.')
    apps = c['pause_apps']
    if not isinstance(apps, list) or len(apps) > 50 or not all(isinstance(a, str) and 0 < len(a.strip()) <= 120 for a in apps):
        raise ValueError('pause_apps: List up to 50 window classes, e.g. ["gimp", "mpv"].')
    c['pause_apps'] = list({a.strip().lower(): a.strip() for a in reversed(apps)}.values())[::-1]
    # hints: the panel's grey notes; preview_tried: the panel's one-time line on the day preview goes for good;
    # place_later: "Keep fixed times" folded the first-start place box for good (sun times still need a place)
    for key in ('pause_fullscreen', 'hints', 'osm_search', 'twilight', 'bedtime', 'preview_tried', 'place_later', 'laptop_low'):
        if type(c[key]) is not bool:
            raise ValueError(f'{key}: Use true or false.')
    if c['night'] > c['day']:
        raise ValueError('Night temperature must be lower than or equal to day temperature.')
    if min((evening - morning) % 1440, (morning - evening) % 1440) < c['transition']:
        raise ValueError('Transitions must not overlap. Move the start times further apart.')
    if c['mode'] not in ('manual', 'solar'):
        raise ValueError('Choose Manual times or Sun times.')
    if c['location'] is not None:
        c['location'] = solar.validate_location(c['location'])
    if c['mode'] == 'solar' and c['location'] is None:
        raise ValueError('Choose a location under Location first.')
    if type(c['auto_locate']) is not bool:
        raise ValueError('Wi-Fi location must be on or off.')
    for key in ('sunrise_offset', 'sunset_offset'):
        if type(c[key]) is not int or not -360 <= c[key] <= 360 or c[key] % 30:
            raise ValueError('Offsets must be in 30-minute steps, between −6 and +6 hours.')
    import ctm
    screens = c['neutral_screens']
    if not ctm.valid_screens(screens):
        raise ValueError('neutral_screens: List up to 16 screens by the names Hyprland gives them, e.g. ["DP-1"].')
    c['neutral_screens'] = list(dict.fromkeys(screens))
    return {key: c[key] for key in DEFAULT}


def load_config():
    return validate(read_config())


def paused(state, now):
    until = state.get('until', 0)
    if state.get('ended') is True:
        return False  # written down as over by end_expired: a clock set back does not bring it back
    return end_stamp(until) and (until == -1 or until > now)  # an end no clock can show is no pause (F-306)


def schedule_zone(c):
    return ZoneInfo(c['location']['timezone']) if c.get('mode') == 'solar' else None


def wall_stamp(date, hour, minute, tz=None):
    """The moment a clock in tz (None: this computer's) shows that time. A time in the hour the clocks skip in
    spring is the moment they jump, not an hour later, where it could fall after the evening and leave no day at
    all (review F-010); in autumn the first of the two."""
    wall = dt.datetime.combine(date, dt.time(hour, minute))
    for _ in range(180):
        stamp = wall.replace(tzinfo=tz).timestamp()
        if dt.datetime.fromtimestamp(stamp, tz).replace(tzinfo=None) == wall:
            return stamp
        wall += dt.timedelta(minutes=1)
    return stamp


def dated_schedule(c, date):
    """Actual timestamps, including offsets crossing midnight and local DST."""
    tz = schedule_zone(c)
    def manual(key, days=0):
        hour, minute = map(int, c[key].split(':'))
        return wall_stamp(date + dt.timedelta(days=days), hour, minute, tz)
    def fixed(fallback):
        # An evening at or before the morning (01:00 and 08:00) ends this date's day after midnight; on the
        # same date it came before the sunrise and swapped day and night (Carbon F-015).
        sunrise = manual('morning')
        sunset = manual('evening') if c['evening'] > c['morning'] else manual('evening', 1)
        return dict(sunrise=sunrise, sunset=sunset, fallback=fallback)
    if c.get('mode') != 'solar':
        return fixed(False)
    raw = solar.day(STATE, c['location'], date)
    if None in (raw['sunrise'], raw['sunset']):
        return fixed(True)
    # With twilight (the user's choice, 04.12.) the morning fades from civil dawn until sunrise and the evening
    # from sunset until civil dusk; in white nights, without dawn or dusk, the fade length stays.
    rise_span = raw['sunrise'] - raw['dawn'] if c.get('twilight') and raw.get('dawn') is not None else None
    set_span = raw['dusk'] - raw['sunset'] if c.get('twilight') and raw.get('dusk') is not None else None
    return dict(sunrise=raw['sunrise'] + c['sunrise_offset'] * 60 - (rise_span or 0),
                sunset=raw['sunset'] + c['sunset_offset'] * 60, fallback=False,
                raw_sunrise=raw['sunrise'], raw_sunset=raw['sunset'], rise_span=rise_span, set_span=set_span)


def schedule_events(c, now):
    """Sunrises and sunsets around now, strictly alternating, each with the seconds its fade lasts (None: the fade
    length of the settings). Next to polar day or night a real sunset after midnight can fall after the next day's
    fixed morning; overlapping days then count as one long day (Carbon F-015)."""
    date = dt.datetime.fromtimestamp(now, schedule_zone(c)).date()
    days = []
    for offset in range(-3, 4):
        schedule = dated_schedule(c, date + dt.timedelta(days=offset))
        sunrise, sunset = schedule['sunrise'], schedule['sunset']
        spans = [schedule.get('rise_span'), schedule.get('set_span')]
        if sunrise > sunset:  # offsets that leave no day at all, which check_offsets refuses: an empty day
            sunrise = sunset = (sunrise + sunset) / 2
        days.append([sunrise, sunset, *spans])
    merged = []
    for sunrise, sunset, rise_span, set_span in sorted(days, key=lambda day: day[:2]):
        if merged and sunrise <= merged[-1][1]:
            if sunset > merged[-1][1]:
                merged[-1][1], merged[-1][3] = sunset, set_span
        else:
            merged.append([sunrise, sunset, rise_span, set_span])
    return [event for sunrise, sunset, rise_span, set_span in merged
            for event in ((sunrise, 'sunrise', rise_span), (sunset, 'sunset', set_span))]


def schedule_night(c, now, events=None):
    """0 by day, 1 at night; smoothstep ramps start at each morning and evening. Fixed times count as dated
    events too, so a ramp between 02:00 and 03:00 runs once on the night the clocks change (F-006). events:
    schedule_events() of a moment less than a day away, worked out once for many moments (the panel's curve)."""
    events = events or schedule_events(c, now)
    # On a tie the later event wins: a morning and an evening both in the hour skipped in spring start together at
    # 03:00, and the evening must not be lost to the morning (Codex on 1.9.2, F-004).
    before = [event for event in events if event[0] <= now]
    previous = max(reversed(before), key=lambda event: event[0])
    if len(before) > 1 and previous[1] == 'sunset' and before[before.index(previous) - 1][0] == previous[0]:
        return 1.  # a day that lasted no time at all (both in the skipped hour, or offsets): no fade from its colour
    following = min((event for event in events if event[0] > now), key=lambda event: event[0])
    span = min(previous[2] or c['transition'] * 60, following[0] - previous[0])
    progress = min(1., (now - previous[0]) / max(1., span))
    eased = progress * progress * (3 - 2 * progress)
    return 1 - eased if previous[1] == 'sunrise' else eased


def bedtime_before(c, morning):
    """The bedtime of the night that ends with the morning fade starting at morning: the last time the schedule's
    clock (the place's with sun times) shows the bedtime before then. One after midnight belongs to the night before
    it; one between the morning and the evening (19:00 with an evening at 20:00) comes before the evening, so the late
    stage starts with the evening. In the hour the clocks skip in spring, the moment they jump (wall_stamp)."""
    tz = schedule_zone(c)
    hour, minute = map(int, c['bedtime_start'].split(':'))
    date = dt.datetime.fromtimestamp(morning, tz).date()
    return max(stamp for days in (0, 1, 2) if (stamp := wall_stamp(date - dt.timedelta(days=days), hour, minute, tz)) < morning)


def late_kelvin(c):
    """The late stage's colour: never cooler than the evening colour, also after the evening colour moved below it."""
    return min(c['bedtime_night'], c['night'])


def late_share(c, now, events=None):
    """0 until the late stage, 1 once it has arrived; a smoothstep over BEDTIME_FADE seconds from the bedtime, and never
    ahead of the evening's own fade (schedule_night): a bedtime before the evening has fully begun makes the evening
    fade to the late colour, and the morning fades from it. 0 while the late stage is off."""
    if not c.get('bedtime'):
        return 0.
    events = events or schedule_events(c, now)
    share = schedule_night(c, now, events)
    if share <= 0:
        return 0.
    # The night now belongs to: the first morning after the last evening that has begun.
    morning = night_morning(now, events)
    if morning is None:
        return 0.
    progress = min(1., max(0., (now - bedtime_before(c, morning)) / BEDTIME_FADE))
    return min(share, progress * progress * (3 - 2 * progress))


def night_morning(now, events):
    """The morning the night now belongs to: the first after the last evening that has begun; None by day before it."""
    evenings = [stamp for stamp, kind, _ in events if kind == 'sunset' and stamp <= now]
    mornings = [stamp for stamp, kind, _ in events if kind == 'sunrise' and evenings and stamp > max(evenings)]
    return min(mornings) if mornings else None


def late_brightness_set(now, c=None, events=None):
    """Whether the user set the brightness during this night's late stage: then it counts, also when brighter than the
    late brightness, through the morning fade (the user's choice, 10.12.). Only for that night: once an evening of the
    schedule in use now has begun since it was set, it is over, also when the evening, the place or the time zone
    moved meanwhile and the end saved then still lies ahead (release audit 14.12., A11)."""
    saved = read_json(STATE / LATE_BRIGHTNESS, {})
    until, since = saved.get('until'), saved.get('since')
    if not isinstance(until, (int, float)) or now >= until:
        return False
    if c is None or type(since) not in (int, float) or since > now:
        return True  # a note from before 2.1 has its end only; a clock set back keeps it to its end
    try:
        events = events or schedule_events(c, now)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return True
    return not any(kind == 'sunset' and since < stamp <= now for stamp, kind, _ in events)


def late_gamma(saved, now):
    """The brightness the late stage shows now, rounded to the slider's 5 % steps, or None outside it, after the user
    set one, or with settings that do not validate."""
    try:
        c = validate(saved)
    except (ValueError, KeyError, TypeError):
        return None
    if not c.get('bedtime') or c['bedtime_brightness'] >= 100 or late_brightness_set(now, c) or late_share(c, now) <= 0:
        return None
    return round(schedule_gamma(c, now) / 5) * 5


def note_late_brightness(c, now, events=None):
    """The brightness was set by the user: in the late stage it now counts through this night and its morning fade,
    until the next evening begins. Not only until the morning fade begins: there the late stage still counts in full,
    and the screen would darken again before it brightens with the fade (Codex on 2.0, F-004)."""
    events = events or schedule_events(c, now)
    if late_share(c, now, events) <= 0:
        return False
    morning = night_morning(now, events)
    evenings = [stamp for stamp, kind, _ in events if kind == 'sunset' and stamp > morning]
    atomic_json(STATE / LATE_BRIGHTNESS, dict(until=min(evenings) if evenings else morning, since=now))
    return True


def bedtime_starts(c, now, events=None):
    """When the late fades still to come in these events begin, for the sleeping daemon to wake."""
    if not c.get('bedtime'):
        return []
    events = events or schedule_events(c, now)
    return [start for stamp, kind, _ in events if kind == 'sunrise' and (start := bedtime_before(c, stamp)) > now]


def schedule_temperature(c, now, events=None):
    events = events or schedule_events(c, now)
    share = schedule_night(c, now, events)
    kelvin = c['day'] + (c['night'] - c['day']) * share
    if c.get('bedtime'):
        kelvin += (late_kelvin(c) - c['night']) * late_share(c, now, events)
    return kelvin


def schedule_gamma(c, now, events=None):
    """Brightness in percent by the schedule: the slider's, and in the late stage the darker of it and the late
    brightness, which fades in with the late colour (the user's slider is never made brighter). Set by the user
    during the late stage, the slider's counts alone until the morning."""
    if not c.get('bedtime') or c['bedtime_brightness'] >= 100 or late_brightness_set(now, c, events):
        return c['brightness']
    return min(c['brightness'], 100 + (c['bedtime_brightness'] - 100) * late_share(c, now, events))


def phase(c, now, events=None):
    """Where the schedule stands: day, sunset (getting warmer), night or sunrise."""
    events = events or schedule_events(c, now)
    share = schedule_night(c, now, events)
    if share <= .0005:
        return 'day'
    if share >= .9995:
        return 'night'
    return 'sunset' if schedule_night(c, now + 60, events) > share else 'sunrise'


def full_day(c, now, events=None):
    """Whether the screen shows the day colour by the schedule: the morning fade is over and the evening has not begun.
    Not the phase's "day", which a fade's first minute still counts as day: a hold until the evening, started then,
    would last until the next day's evening."""
    events = events or schedule_events(c, now)
    before = [event for event in events if event[0] <= now]
    if not before:
        return False
    previous = max(reversed(before), key=lambda event: event[0])  # on a tie the later event, as schedule_night
    return previous[1] == 'sunrise' and schedule_night(c, now, events) == 0


def wheel_mode(c, now, is_paused, app, profile, events=None):
    """What the wheel over the bar icon changes now: 'hold' by day while the schedule or a hold rules the screen (a
    colour held until the evening, or the hold's colour), 'evening' otherwise (the evening colour, with a preview):
    from the evening fade on, during a pause, a pause for an app, or a quick profile."""
    if is_paused or app or (profile and profile['key'] != 'hold'):
        return 'evening'
    return 'hold' if full_day(c, now, events) else 'evening'


def target_temperature(c, is_paused, now, profile=None, events=None):
    if is_paused:
        return 6500
    return profile['temperature'] if profile else schedule_temperature(c, now, events)


def brightness_rule(c, is_paused, now, profile=None, events=None, app=None):
    """What rules the screen's brightness now: (percent, why). The one rule of the service (target_gamma is its
    percent) and of the panel's words, so the panel does not work the order out a second time. why is 'pause' (a
    timed pause or pause until you resume), 'app' (a pause for an app), 'profile' (a quick profile's own brightness),
    'hold' (a held colour, which keeps the slider's brightness and so is not dimmed by the late stage), 'late' (the
    late stage is darker than the slider), or None when the slider rules."""
    if is_paused:
        return 100, 'app' if app else 'pause'
    if profile:
        if profile['brightness'] is not None:
            return profile['brightness'], 'profile'
        return c['brightness'], 'hold' if profile['key'] == 'hold' else None
    percent = schedule_gamma(c, now, events)
    return percent, 'late' if percent < c['brightness'] else None


def target_gamma(c, is_paused, now, profile=None, events=None):
    """Brightness in percent: the chosen one day and night (in the late stage the darker of it and the late
    brightness), full while paused, or the profile's own; a profile or hold without one keeps the slider's."""
    return brightness_rule(c, is_paused, now, profile, events)[0]


def step_brightness(direction, asked=None):
    """Super + brightness keys: 5 % brighter or darker, on the 5 % steps of the panel's slider.
    Darker also ends a timed pause, which would keep the screen bright; a pause for an app stays until the app
    goes. Both keys end a profile's own dimming and step from what the screen shows. While Sunshift is quit, the
    keys do nothing."""
    import subprocess
    if direction not in ('up', 'down'):
        raise ValueError('Use: sunshift brightness up|down')
    if read_json(RUNTIME / 'status.json', {}).get('stopped'):
        return read_config()
    if direction == 'down' and paused(read_pause(), time.time()):
        pause_action('resume', asked=asked)
    # During Candlelight the screen shows the profile's brightness, not the slider's. The profile lets go of it only
    # after the new slider value is saved, so the screen never shows the old slider value in between.
    profile = active_profile(time.time())
    ended = profile and profile['brightness']

    def step(read):
        saved = read_config()
        level = saved.get('brightness', 100)
        if type(level) is not int or not 40 <= level <= 100:
            level = 100  # a broken value counts as full brightness, the default
        # Under a held colour or a profile without its own brightness the screen shows the slider's, also in the late
        # stage (target_gamma): the late brightness is then not what a step starts from (opencode review 15.12., F-201).
        shown = ended if ended is not None else None if profile else late_gamma(saved, time.time())
        if shown is not None:
            # From what the screen shows: brighter never gets darker, darker never brighter.
            level = max(level, shown) if direction == 'up' else min(level, shown)
        level = min(100, level // 5 * 5 + 5) if direction == 'up' else max(40, -(-level // 5) * 5 - 5)
        try:
            c = validate(saved | dict(brightness=level))
        except ValueError:
            # Another value is broken: keep it as it is, for the panel to report, and change only this one.
            c = saved | dict(brightness=level)
        atomic_json(CONFIG / 'config.json', c, read)
        if ended is None and not profile:
            with contextlib.suppress(ValueError, KeyError, TypeError):
                note_late_brightness(validate(c), time.time())  # the key's brightness counts until the morning
        return c, level
    c, level = change_config(step)
    if ended is not None:
        end_profile_brightness(time.time(), seen=profile)
    osd = shutil.which('omarchy-osd')
    if osd:
        try:
            subprocess.run([osd, '-i', MOON, '-p', str(level)], capture_output=True, timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return c


def backlight():
    """Each built-in screen's own brightness in percent, e.g. {'intel_backlight': 80.0}. External monitors
    (DDC/CI, Apple displays) do not show up here, so only a laptop's own screen ends the dimming."""
    levels = {}
    try:
        devices = list(BACKLIGHT.iterdir())
    except OSError:
        return levels
    for device in devices:
        # A Mac's Touch Bar (skipped like Omarchy does) and external monitors through the ddcci driver.
        if device.name == 'appletb_backlight' or device.name.startswith('ddcci'):
            continue
        try:
            levels[device.name] = 100 * int((device / 'brightness').read_text()) / int((device / 'max_brightness').read_text())
        except (OSError, ValueError, ZeroDivisionError):
            pass
    return levels


RESTORE_WITHIN = 30 * 60  # seconds after a screen got darker in which coming back to where it stood is no turning up


def turned_up(before, after, dips=None, now=0.):
    """Whether the user turned a screen up to more than half its brightness.
    dips: for each screen that got darker, the level it stood at before and when it fell last (on the clock of now),
    kept by the caller from round to round. A screen that comes back to at most that level within RESTORE_WITHIN was
    not turned up: an idle dimmer (hypridle: `brightnessctl -s set 10`, then `-r`) or a light sensor brought it back,
    and that set the slider to 100 % for good each time the computer was left alone (bildschirme-2). Later, only a
    return to just that level in one go is the dimmer's: it puts back what it saved, however long the computer was
    left alone, while keys go in steps. Past that level it counts as before. Without dips every rise counts."""
    dips = {} if dips is None else dips
    for name in [name for name in dips if name not in after]:
        del dips[name]  # the screen is gone
    up = False
    for name, level in after.items():
        if name not in before:
            continue
        stood, fell = dips.get(name, (None, 0.))
        late = stood is not None and now - fell > RESTORE_WITHIN
        if level < before[name]:
            dips[name] = (before[name] if stood is None or late else max(stood, before[name]), now)
        elif level > before[name]:
            if stood is not None and level <= stood + .5 and (not late or level >= stood - .5):
                continue  # on its way back; the dip stays for the steps that follow
            dips.pop(name, None)
            up = up or level > 50
    return up


DIMMER = 'dimmer.json'  # in the state folder: for each screen that got darker, the level it stood at and when it fell
DIMMER_DAMAGED = ('dimmer.json is damaged and is ignored. Sunshift writes it anew the next time the screen gets darker; '
                  'until then it does not know the level from before a dip.')


def read_dimmer():
    """The saved dips as {screen: (level it stood at, wall-clock time it fell)}, or None when the file is damaged: not a
    JSON object, or an entry that is not two finite numbers with a level from 0 to 100. No file is no dips."""
    path = STATE / DIMMER
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(raw, dict):
        return None
    found = {}
    for name, entry in raw.items():
        if not (isinstance(entry, list) and len(entry) == 2 and all(type(x) in (int, float) for x in entry)):
            return None
        try:
            if not (math.isfinite(entry[0]) and math.isfinite(entry[1]) and 0 <= entry[0] <= 100):
                return None
        except OverflowError:
            return None
        found[name] = tuple(entry)
    return found


def dimmer_problem():
    """DIMMER_DAMAGED when the saved dips cannot be used, else None (no file is fine)."""
    return DIMMER_DAMAGED if read_dimmer() is None else None


def load_dips(levels, now, wall):
    """The dips saved by an earlier run that still hold: the screen is there and still darker than it stood (dienst-2).
    Started while an idle dimmer or a light sensor holds the screen down, Sunshift did not know the level from before,
    and the way back past half counted as turning up. now: the monotonic clock of the dips, wall: the wall clock."""
    dips = {}
    for name, (stood, fell) in (read_dimmer() or {}).items():
        if name in levels and levels[name] < stood - .5:
            dips[name] = (stood, now - max(0., wall - fell))
    return dips


def save_dips(dips, now, wall):
    """Writes the dips down (atomically), so a start while they hold knows them. An error is no reason to stop: the
    next change tries again."""
    try:
        atomic_json(STATE / DIMMER, {name: [round(stood, 1), round(wall - (now - fell), 1)]
                                     for name, (stood, fell) in dips.items()})
    except OSError:
        return False
    return True


def undim():
    """Turning the screen up past half sets the slider back to 100 %, until the user moves it again."""
    with contextlib.suppress(ValueError):  # another program keeps saving the settings: what it saved counts
        change_config(slider_full)


def slider_full(read):
    """The slider back to 100 %. Under the settings lock. Settings that cannot be read are left alone: the slider
    cannot be set in them, and the round reports them as broken right after, with a pause still kept (external
    review of 2.1, F-005)."""
    try:
        c = load_config()
    except (ValueError, TypeError, ArithmeticError):
        return
    if c['brightness'] != 100:
        atomic_json(CONFIG / 'config.json', c | dict(brightness=100), read)


UNDIM_REQUEST = 'undim'
INTERNAL_SCREEN = re.compile(r'(eDP|LVDS|DSI)-')  # how Omarchy tells a laptop's own screen from a monitor


def focused_monitor():
    """Name of the monitor that has the focus, e.g. 'eDP-1'; None if Hyprland does not say."""
    import subprocess
    try:
        result = subprocess.run(['hyprctl', 'monitors', '-j'], capture_output=True, text=True, timeout=3)
        if result.returncode:
            return None
        name = next((m.get('name') for m in json.loads(result.stdout) if m.get('focused')), None)
        return name if isinstance(name, str) and name else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.TimeoutExpired):
        return None


def panel_device():
    """The backlight Omarchy turns up with its key, e.g. 'intel_backlight'; None if Omarchy does not say. On
    dual-GPU Macs the backlight of the GPU that no longer drives the screen can stay where it was."""
    import subprocess
    try:
        result = subprocess.run(['omarchy-hw-display'], capture_output=True, text=True, timeout=3,
                                env=os.environ | dict(OMARCHY_BACKLIGHT_PATH=str(BACKLIGHT)))
    except (OSError, subprocess.TimeoutExpired):
        return None
    name = result.stdout.strip()
    return name if result.returncode == 0 and re.fullmatch(r'[\w.:-]+', name) and name not in ('.', '..') else None


def brightness_key():
    """Omarchy's own brightness-up key, pressed while a laptop screen is already at full brightness: the screen
    cannot get brighter, so the daemon would not notice. Ask the daemon to end the dimming at once: it resets the
    slider and skips the fade in the same round. The request names the settings as they are now, so a slider move
    made before the daemon gets to it wins. Written under the settings lock, like every settings change.
    Omarchy's key turns up the focused screen, so with an external monitor in focus it is left alone, as when
    turning up past half. When Hyprland does not say, Omarchy turns up the laptop's screen, and so does this."""
    pressed = config_stamp()  # the settings as they were when the key was pressed
    monitor = focused_monitor()
    if monitor and not INTERNAL_SCREEN.match(monitor):
        return
    levels = backlight()
    device = panel_device()
    if device in levels:
        levels = {device: levels[device]}
    if any(level >= 99.5 for level in levels.values()):
        with config_lock():
            if config_stamp() == pressed:  # else the slider moved meanwhile, and that later move wins
                atomic_json(RUNTIME / UNDIM_REQUEST, dict(config=pressed))


def undim_on_request():
    """If the brightness key asked to end the dimming and the settings have not changed since, set the slider back
    to 100 % and say so. The request is used up. Under the settings lock, so no slider move or key press slips in
    between reading the request and saving the slider."""
    if not (RUNTIME / UNDIM_REQUEST).exists():
        return False  # the usual case: no lock taken every round
    with config_lock():
        request = read_json(RUNTIME / UNDIM_REQUEST, {})
        try:
            (RUNTIME / UNDIM_REQUEST).unlink()
        except FileNotFoundError:
            return False
        if 'config' not in request or request['config'] != config_stamp():
            return False
        try:
            slider_full(request['config'])
        except Outdated:
            return False  # changed at this very moment
        return True


def file_stamp(path):
    """Which saved file this is: time and file number, as every save writes a new file. The number tells two
    saves apart even when a coarse or reset clock gives both the same time. A list, so it survives JSON."""
    try:
        found = path.stat()
    except OSError:
        return None
    return [found.st_mtime_ns, found.st_ino]


def config_stamp():
    """Which saved settings these are."""
    return file_stamp(CONFIG / 'config.json')


def watched_files():
    """What the daemon wakes up for at once: the settings, a pause, a profile and a preview, from the panel or a key."""
    return (config_stamp(), file_stamp(STATE / 'pause.json'), file_stamp(STATE / 'profile.json'),
            file_stamp(RUNTIME / PREVIEW), file_stamp(STATE / LATE_BRIGHTNESS))


@contextmanager
def checked_settings(c):
    """Validate a user change across two complete years, around the save: the caller writes config.json inside the
    `with`. The calendars of a new place move in only after that write, so a write that fails leaves nothing of a
    place that was never saved (F-307). What a killed run left of such a place goes with any save, with fixed times
    too: the first place may have been tried while the schedule still had them."""
    c = validate(c)
    solar.drop_candidates(STATE)
    if c['mode'] == 'solar':
        year = dt.datetime.now(schedule_zone(c)).year
        with solar.prepare_checked(STATE, c['location'], year, c['sunrise_offset'], c['sunset_offset'], c['twilight']):
            yield c
    else:
        yield c


def solar_settings(c):
    """checked_settings() for edits that never change the place (a screen, an app). The place is the saved one, so
    its calendars may move in before the caller writes."""
    with checked_settings(c) as checked:
        return checked


# Full screen by design: pausing for them would light the screen up at night.
NOT_FOR_FULLSCREEN = {'org.omarchy.screensaver'}


def fullscreen_app(c, window, mode):
    """The window class in front, if it fills the screen (Hyprland's full-screen bit 2, Super + F, also together with
    1, full width, as 3) and the user wants true colours then."""
    return (window if c.get('pause_fullscreen') and mode & 2 and window and window.lower() not in NOT_FOR_FULLSCREEN
            else None)


def pausing_app(c, window):
    """The window class in front, if the user listed it for pausing."""
    return window if window and window.lower() in {a.lower() for a in c['pause_apps']} else None


class BrokenSettings(ValueError):
    """The saved settings cannot be used: the daemon says why, and a pause still sets the screens neutral."""


def read_round(now):
    """What one round of the daemon goes by: the files' stamps first (a change after them wakes the next round),
    then the profile, then the settings. The keys and the slider save the settings before a profile lets go of its
    brightness, so in this order the daemon never pairs the old slider with a released profile."""
    stamp, profile = watched_files(), active_profile(now)
    try:
        return stamp, profile, load_config()
    # ArithmeticError: a number in the file that a check could not work with, as any other broken setting (external
    # review of 2.1, F-005b).
    except (ValueError, TypeError, ArithmeticError) as error:
        raise BrokenSettings(str(error)) from None


def transition_state(is_paused, profile):
    """What starts a quick fade when it changes: a pause, a profile, the end of a profile's own brightness, or another
    held colour (review 04.12., F-004)."""
    return is_paused, profile and profile['key'], profile and profile['brightness'], profile and profile['temperature']


def chosen_values(c):
    """What the user sets with the panel's sliders or the keys. A change there is followed at once."""
    return c['brightness'], c['day'], c['night'], c['bedtime'], c['bedtime_start'], c['bedtime_night'], c['bedtime_brightness']


def asleep_so_far():
    """Seconds this computer was suspended since it started: the boot clock counts them, the monotonic one does not.
    Taken from the time module itself, so a test that stands in for sunshift.time does not see a suspend."""
    return _clock.clock_gettime(_clock.CLOCK_BOOTTIME) - _clock.clock_gettime(_clock.CLOCK_MONOTONIC)


WOKE_AFTER = .5  # seconds asleep between two rounds that count as a suspend: the two clocks part only then
# Seconds after a wake at which the colour is set again, besides at once: a screen comes back a moment after the
# computer (Omarchy switches it on a second later, an external one can take several), and may lose its filter then.
WAKE_SENDS = (2, 5, 15, 30)


def ramp(current, goal, elapsed, rate=150):
    # Cap elapsed time after suspend. The daily schedule itself is much slower.
    delta = rate * min(max(elapsed, 0), 1)
    return current + max(-delta, min(delta, goal - current))


def ipc(*args):
    import subprocess
    result = subprocess.run(['hyprctl', 'hyprsunset', *map(str, args)], capture_output=True, text=True, timeout=3)
    if result.returncode or any(x in result.stdout.lower() for x in ('error', "couldn't", 'unknown', 'invalid')):
        raise RuntimeError((result.stderr or result.stdout).strip() or 'Cannot reach the color service.')
    return result.stdout.strip()


# The last second a JavaScript Date can show (8.64e15 milliseconds after 1970), and so the panel.
LAST_CLOCK_TIME = 8.64e12

# What the panel reads of a status, as each number may be at most: a colour in Kelvin is up to hyprsunset's own limit, a
# brightness what screen_gamma() takes (someone else may have set more than 100 %, F-412). ServiceLogic.js has the same.
STATUS_NUMBERS = dict(temperature=(1, 20000), sent=(1, 20000), target=(1, 20000), held=(1, 20000), night=(1, 20000),
                      day=(1, 20000), brightness=(0, 200), until=(-1, LAST_CLOCK_TIME), updated=(0, LAST_CLOCK_TIME))


def status_readable(state):
    """Whether every number a status holds is one the panel can be sent: a real number inside its range. A file of
    valid JSON with 1e999 (infinity) or NaN written by hand, or with a colour that no screen has, is as damaged as
    one that does not parse: before, it went out as Infinity or NaN, which the panel cannot read, and it stayed
    empty until the daemon wrote a new status. None is no number (a colour not set yet); a whole number too big for
    a float is compared as it is."""
    for key, (low, high) in STATUS_NUMBERS.items():
        value = state.get(key)
        if value is not None and not (type(value) in (int, float) and low <= value <= high):
            return False
    # The daemon writes the entire active preview, not just its end time.
    preview = state.get('preview')
    if preview is None:
        return True
    if not isinstance(preview, dict):
        return False
    colour, end = preview.get('temperature'), preview.get('until')
    return (type(colour) in (int, float) and 1 <= colour <= 20000
            and type(end) in (int, float) and 0 <= end <= LAST_CLOCK_TIME)


def snapshot():
    state = read_json(RUNTIME / 'status.json', {})
    if not status_readable(state):
        state = {}  # as an unreadable one: the daemon is not reporting
    if state.get('stopped'):
        error = state.get('error')
        return dict(stopped=True, error=error if isinstance(error, str) and error else None)
    updated = state.get('updated')
    # The daemon writes its status only when it changes: an old one is still the current one while the daemon runs.
    # Only a status written within the last 12 seconds counts without asking, as Sunshift 1.9 wrote one every 5.
    if (not isinstance(updated, (int, float)) or time.time() - updated > 12) and daemon_runs() is not True:
        return state | dict(error=NOT_RUNNING)
    return state


# Switches whose "off" takes back a consent to send something: saved at once, whatever else the file holds.
CONSENTS = ('auto_locate', 'osm_search')


def consent_off(key):
    """Whether this consent is being taken back right now: revoke() is on its way to saving it. Its note counts for
    two minutes, far longer than the settings' lock is ever held: one left behind by a revoke that was ended must not
    keep a switch that shows "on" from working until the next login."""
    try:
        return abs(time.time() - (RUNTIME / f'{key}.off').stat().st_mtime) < 120
    except OSError:
        return False


def grant_expired(key, asked):
    """Whether a switching-on asked for at that time (the bar says when, with --asked) came before this consent was
    last taken back: it waited behind a revoke that overtook it, and must not switch on again what the user switched
    off after it (F-302). Without a time (a direct terminal command or a legacy panel) nothing is known
    of the order. A note from the future is a wall clock set back since: it no longer says what came first."""
    if type(asked) not in (int, float):
        return False
    try:
        revoked = (RUNTIME / f'{key}.revoked').stat().st_mtime
    except OSError:
        return False
    return asked <= revoked <= time.time() + 1


def note_revoked(key, when):
    """Note when this consent was taken back, for grant_expired: the moment the user asked for it, and of two revokes
    the later one, also when they are saved the other way round. The note holds nothing but its time."""
    path = RUNTIME / f'{key}.revoked'
    with contextlib.suppress(OSError):
        try:
            before = path.stat().st_mtime
        except OSError:
            before = 0
        if before > time.time() + 1:
            before = 0  # from the future: the clock was set back
        path.touch()
        when = max(before, when)
        os.utime(path, (when, when))


def revoke_stamp(key):
    """Which revoke of this consent was noted last (None: none): set_config tells by it whether one came meanwhile."""
    try:
        found = (RUNTIME / f'{key}.revoked').stat()
    except OSError:
        return None
    return found.st_mtime_ns, found.st_ctime_ns


def revoke(changes, asked=None):
    """Switch Wi-Fi location or the online search off without checking the rest of the settings: a schedule that would
    no longer pass (a hand edit, an older file) must not keep a consent alive (release audit 14.12., A03). Only these
    keys change; the file is otherwise saved as it is. asked: when the user asked for it, as the bar says it; this
    process started a little later. Returns the settings as the panel shows them."""
    began = time.time()
    when = min(asked, began) if type(asked) in (int, float) and asked == asked else began  # NaN is no time
    # From this moment, before the wait for the settings' lock, which another command may hold for seconds: a lookup
    # or search under way asks consent_off() right before it sends (Codex re-audit 15.12., F-010). Not for the second
    # copy of a click that is saved already (below): it stopped a newer search, or took a newer revoke's note (F-416).
    asking = [key for key in changes if not grant_expired(key, asked)]
    with contextlib.suppress(OSError):
        RUNTIME.mkdir(parents=True, exist_ok=True)
        for key in asking:
            (RUNTIME / f'{key}.off').touch()

    def save(read):
        saved = read_config()  # a dict, or it raises
        # A panel click runs immediately and again in its regular queue for the reply.
        # Once the first copy was saved, replaying it must not cancel a newer grant from the bar.
        pending = {key: False for key in asking if not grant_expired(key, asked)}
        if pending:
            atomic_json(CONFIG / 'config.json', saved | pending, read)
        # Saved as off: the settings say it now. Only here: a switching-on that saves at this moment must not take
        # away the note of a newer revoke still waiting behind it (Codex re-audit 15.12., F-010). What stays is when
        # it was asked for, so a switching-on asked for before it, and run after it, is refused (F-302).
        for key in asking:
            if key in pending:
                note_revoked(key, when)
            with contextlib.suppress(OSError):
                (RUNTIME / f'{key}.off').unlink(missing_ok=True)
        return saved | pending
    saved = change_config(save)
    try:
        return load_config()
    except (ValueError, TypeError):
        return DEFAULT | saved


CHANGED_MEANWHILE = 'Settings changed meanwhile, so Wi-Fi location stays off. Try again.'


def set_config(changes, now=None, asked=None):
    """Merge validated changes into the saved schedule. asked: when the user asked for it (the bar's `set` says so):
    a consent switched on before it was last taken back stays off."""
    if not isinstance(changes, dict) or not changes or not set(changes) <= set(DEFAULT):
        raise ValueError('Unknown setting.')
    if set(changes) <= set(CONSENTS) and all(value is False for value in changes.values()):
        return revoke(changes, asked)
    grants = [key for key in CONSENTS if changes.get(key) is True]
    revokes = [key for key in CONSENTS if changes.get(key) is False]

    def guard_grants():
        if any(grant_expired(key, asked) for key in grants):
            raise ValueError('This permission was withdrawn. Turn it on again if needed.')
    guard_grants()  # before a lookup starts, and once more under the lock, before it is saved
    if 'location' in changes and 'auto_locate' not in changes:
        # A chosen city wins over Wi-Fi location, which would overwrite it later.
        changes = changes | dict(auto_locate=False)
    # The saved file is checked only together with the change, so a change that fixes a broken value
    # (a hand edit, a newer version's file) gets through instead of failing on that same value.
    looked_up, stamp = False, config_stamp()  # before reading: a save in between counts as a change (Codex on 1.9.2)
    if changes.get('auto_locate') is True and read_config().get('auto_locate') is not True:
        # Nothing is sent for a save that is sure to be refused: the rest of the settings is checked first, without
        # the place and the mode, which the lookup brings (F-304).
        validate(read_config() | changes | dict(location=None, mode='manual'))
        looked_up, noted = True, revoke_stamp('auto_locate')

        def still_granted():
            # The click allows this one lookup, and only while nothing took it back: no revoke on its way (its note is
            # there before it waits for the settings), none noted since the click, and the settings still the ones the
            # click was made on. Asked again when the request connects and right before it sends (F-302).
            return not consent_off('auto_locate') and not grant_expired('auto_locate', asked) and config_stamp() == stamp
        try:
            changes = changes | dict(location=wifi_location(allowed=still_granted), mode='solar')
        except ValueError as error:
            if str(error) != solar.WIFI_OFF or consent_off('auto_locate') or revoke_stamp('auto_locate') != noted:
                raise
            # Held back because another setting was saved meanwhile: nobody switched Wi-Fi location off.
            if STATE.is_dir():
                with contextlib.suppress(OSError):
                    atomic_json(STATE / 'locate.json', dict(time=time.time(), error=CHANGED_MEANWHILE))
            raise ValueError(CHANGED_MEANWHILE) from None

    def save(read):
        nonlocal changes
        saved = read_config()
        guard_grants()
        # The bar takes a consent back at once and runs the whole `set` in its turn: what is switched on since stays (F-415).
        changes = {key: value for key, value in changes.items() if key not in revokes or not grant_expired(key, asked)}
        if looked_up and read != stamp:
            # Settings saved during the Wi-Fi lookup (another window or terminal): a place chosen or Wi-Fi location
            # switched off then is newer and stays; Wi-Fi location is never switched on against it (Codex on 1.9.2, F-003).
            raise ValueError(CHANGED_MEANWHILE)
        try:
            before = load_config()  # the schedule an older pause or hold was saved under
        except (ValueError, TypeError, OSError):
            before = None
        seen = active_profile(time.time())  # the profile the slider moved in: only that one lets go
        with checked_settings(saved | changes) as c:
            atomic_json(CONFIG / 'config.json', c, read)
        profile_follows_morning(time.time() if now is None else now, c, before)
        pause_follows_schedule(time.time() if now is None else now, c, before)
        if 'brightness' in changes:
            # A brightness chosen in the late stage counts until the morning, also the value the slider already had:
            # the daemon sees no change then, and noted here a daemon that restarts now cannot miss it (Codex on
            # 2.0, F-003).
            note_late_brightness(c, time.time() if now is None else now)
        elif changes.keys() & {'bedtime', 'bedtime_start', 'bedtime_brightness'}:
            # A newer choice for the late stage counts again over a brightness set earlier this night; else a late
            # brightness saved, or a bedtime moved later, did nothing until the next evening (Antigravity on 2.0, F-003).
            (STATE / LATE_BRIGHTNESS).unlink(missing_ok=True)
        return c, saved, seen
    c, saved, seen = change_config(save)
    if 'brightness' in changes and changes['brightness'] != saved.get('brightness') and seen:
        end_profile_brightness(time.time(), seen=seen)  # the slider moved: it rules the brightness again
    return c


def set_answer(changes, now=None, asked=None):
    """The `set` command's answer: the saved settings, and after a place is saved the evening's start today as the
    panel's "Evening starts" shows it, so the panel can name it at once (UX C2)."""
    c = set_config(changes, now, asked=asked)
    done = dict(config=c)
    if 'location' in changes and c['location']:
        try:
            tz = schedule_zone(c)
            date = dt.datetime.fromtimestamp(time.time() if now is None else now, tz).date()
            done['evening'] = dt.datetime.fromtimestamp(dated_schedule(c, date)['sunset'], tz).strftime('%H:%M')
        except (ValueError, TypeError, KeyError, OSError):
            pass  # the place is saved; the panel then says so without the time
    return done


# The words the panel uses for each setting, for a message that has to name one (the repair's note and the line under
# the location): never the key of the settings file.
SETTING_NAMES = dict(
    morning='Day starts', evening='Evening starts', day='Day colour', night='Evening colour', transition='Fade',
    mode='Schedule', location='Location', sunrise_offset='Morning offset', sunset_offset='Evening offset',
    auto_locate='Find location via Wi-Fi', brightness='Brightness', pause_apps='Pause for apps',
    pause_fullscreen='Pause in full screen', hints='Hints', osm_search='Online search also asks OpenStreetMap',
    twilight='Fade through twilight', neutral_screens='Neutral screens', bedtime='Bedtime',
    bedtime_start='Bedtime starts', bedtime_night='Late colour', bedtime_brightness='Late brightness',
    preview_tried='Day preview hint', place_later='Keep fixed times', laptop_low='Laptop screen at 1 % while dimmed')


def setting_names(keys):
    """The keys of settings as the panel's words, in the desktop's language."""
    return [tr(SETTING_NAMES[key]) for key in keys]


def config_reset():
    """What the newest repair reset to the default, in the panel's words: the settings of the copy it kept that do not
    pass, found the way the repair found them. Empty when there is no copy, or the copy was no settings object (the
    repair then started over with the defaults, and there is nothing to name). A setting that has been set to another value
    since is not named any more, so the line goes once every one named was changed."""
    name = newest_config_backup()
    if name is None:
        return []
    try:
        broken = json.loads((CONFIG / name).read_text())
    except (OSError, ValueError, RecursionError):  # ValueError: not JSON, or bytes that are not UTF-8
        return []
    if not isinstance(broken, dict):
        return []
    try:
        now = read_config()
    except ValueError:  # the settings file cannot be read now: the panel shows the repair button, not this line
        return []
    # Named only while the settings file still holds the default for it: one set again is no longer "reset".
    return setting_names([k for k in salvage_config(broken)[1]
                          if k not in now or (now[k] == DEFAULT[k] and type(now[k]) is type(DEFAULT[k]))])


def newest_config_backup():
    """The name of the newest settings file a repair set aside (config.json.broken-<time>), or None."""
    latest = None
    try:
        for path in CONFIG.glob('config.json.broken-*'):
            match = re.fullmatch(r'config\.json\.broken-([0-9]{8}-[0-9]{6})(?:-([0-9]+))?', path.name)
            if match and not path.is_symlink() and path.is_file():
                stamp = (match[1], int(match[2] or 1), path.name)
                if latest is None or stamp > latest:
                    latest = stamp
    except OSError:
        return None
    return latest[2] if latest else None


def salvage_config(broken):
    """The settings of a file that does not pass as a whole: every value that passes validation is kept, the others are
    left out, so they come back as the defaults. Returns (the settings, the names of the values that were reset). A value
    that fails only beside another one (night above day, a mode that needs a place) is tried again after the others, so
    the order in the file does not decide. The consents never come over: they are off after a repair."""
    kept = {}
    pending = [k for k in DEFAULT if k in broken and k not in CONSENTS]
    # A night worker may have two valid times that each collide with the opposite default.
    # Take the largest valid subset together, preferring the times over the fade on a tie.
    times = [k for k in ('morning', 'evening', 'transition') if k in pending]
    for size in range(len(times), 0, -1):
        for group in itertools.combinations(times, size):
            candidate = {k: broken[k] for k in group}
            try:
                validate(candidate)
            except (ValueError, TypeError):
                continue
            kept.update(candidate)
            pending = [k for k in pending if k not in group]
            break
        if kept:
            break
    progress = True
    while pending and progress:
        progress = False
        for key in list(pending):
            try:
                validate(kept | {key: broken[key]})
            except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
                continue
            kept[key] = broken[key]
            pending.remove(key)
            progress = True
    return validate(kept), pending


def repair_config(now=None):
    """The panel's Repair button (FEAT-202): a settings file that cannot be used is kept as a copy beside it
    (config.json.broken-<time>, never over an older one). In its place go the settings of the file that pass the
    program's own checks, each on its own, and the defaults for the rest; a file that is no JSON gets the defaults.
    Both consents (Wi-Fi location, OpenStreetMap) are off then, as in the defaults. A file that is fine is left
    alone, and whatever goes wrong changes nothing."""
    path = CONFIG / 'config.json'
    try:
        def repair(read):
            try:
                validate(read_config())
            except (ValueError, TypeError, ArithmeticError):
                pass
            else:
                raise ValueError('The settings file is fine, so nothing was changed.')
            try:
                old = read_config()
                repaired, reset = salvage_config(old)
                # Whether any value of the file came through (a consent never does): kept values that merely equal the
                # defaults are still the file's own, so the note must not say that Sunshift starts over.
                kept = any(k in old and k not in reset and k not in CONSENTS for k in DEFAULT)
            except ValueError:  # no JSON, no object, cannot be read: nothing to keep
                repaired, reset, kept = DEFAULT, [], False
            stamp = time.strftime('%Y%m%d-%H%M%S', time.localtime(time.time() if now is None else now))
            data = Path(os.path.realpath(path)).read_bytes()  # a linked file is read through its link, as every save
            backup = None
            for number in itertools.count(1):
                candidate = CONFIG / (f'config.json.broken-{stamp}' + ('' if number == 1 else f'-{number}'))
                try:
                    fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
                except FileExistsError:
                    continue  # never over a copy that is there
                backup = candidate
                break
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                solar.sync_folder(CONFIG)
                atomic_json(path, repaired, read)
            except BaseException:
                with contextlib.suppress(OSError):
                    backup.unlink()  # the file is as it was, so no copy of it is left lying about
                raise
            return backup, reset, kept
        backup, reset, kept = change_config(repair)
    except OSError as error:
        raise ValueError(f'Cannot repair the settings file ({getattr(error, "strerror", None) or error}). '
                         'Nothing was changed.') from None
    names = setting_names(reset)
    if not kept:
        return dict(backup=backup.name, reset=names, note=f'Your old settings were kept as {backup.name}. Sunshift starts over with the default settings; '
                                                           'Wi-Fi location and OpenStreetMap are off.')
    if not reset:  # only a consent was not valid (it is never carried over): everything else came through
        return dict(backup=backup.name, reset=names, note=f'Your old settings were kept as {backup.name}. Every setting that was fine stays. '
                                                           'Wi-Fi location and OpenStreetMap are off.')
    return dict(backup=backup.name, reset=names,
                note=f'Your old settings were kept as {backup.name}. Every setting that was fine stays; these were '
                     f'reset to the default: {", ".join(names)}. Wi-Fi location and OpenStreetMap are off.')


def next_wifi_lookup(now, located):
    """When the daemon looks the place up via Wi-Fi next: now, unless the last lookup was within the wait that follows
    it: 12 hours after one that found the place, as the panel's switch does when it is turned on, and 15 minutes after
    one that failed, so a restart of the bar or a new login does not ask again at once (release audit 14.12., A16).
    A lookup that seems to lie in the future (the clock was set back) waits for nothing."""
    stamp = located.get('time') if isinstance(located, dict) else None
    if type(stamp) in (int, float) and stamp <= now:
        wait = RELOCATE_EVERY if located.get('error') is None else RELOCATE_RETRY
        if now - wait < stamp:
            return stamp + wait
    return now


def wifi_due(locate_due, now, located):
    """The daemon's next Wi-Fi lookup. Not planned yet (0: the service started or the switch was turned on): skip
    one the panel just made. Planned, as after a failed save: keep that time."""
    return locate_due if locate_due else next_wifi_lookup(now, located)


REMOVED = 'Sunshift was removed meanwhile, so nothing was saved.'


def wifi_allowed():
    """Whether Wi-Fi location is still switched on, as saved: read without the rest of the checks."""
    try:
        return not consent_off('auto_locate') and read_config().get('auto_locate') is True
    except (ValueError, TypeError, OSError, AttributeError):
        return False


def wifi_wanted(c):
    """Whether the background Wi-Fi lookup runs: switched on, and with sun times, the only schedule the place is used
    for. With fixed times it rests and the switch stays as saved, so sun times chosen again bring it back (final
    review of 2.1, datenschutz-1)."""
    return c.get('auto_locate') is True and c.get('mode') == 'solar'


def relocate_allowed():
    """The background lookup's check right before its request leaves: Wi-Fi location still on, sun times still
    chosen."""
    try:
        return wifi_allowed() and wifi_wanted(read_config())
    except (ValueError, TypeError, OSError, AttributeError):
        return False


class Resting(Exception):
    """The background lookup was held back only because fixed times were chosen, or its daemon is gone: nothing failed,
    nothing is noted."""


def wifi_location(build=False, allowed=None, found=True, resting=None, gone=lambda: False):
    """Look the place up via Wi-Fi and note when, so the panel can say so. found=False: the caller notes a place
    that was found itself, once it has taken it over (relocate). The lookup takes up to 20 seconds: when
    uninstall.sh took the state folder away meanwhile, nothing is written and the caller saves nothing either, or the
    place just found would bring the removed folders back (Neon on 1.9.2, F-002). resting: says whether a lookup held
    back by allowed only rests (Wi-Fi location still on); then Resting is raised and no failure noted. gone: says
    whether nobody waits for this lookup any more; then the same, whatever failed."""
    STATE.mkdir(parents=True, exist_ok=True)
    try:
        location = solar.locate_wifi(build=build, allowed=allowed)
    except ValueError as error:
        if gone() or resting is not None and str(error) == solar.WIFI_OFF and resting():
            raise Resting from None
        if STATE.is_dir():
            atomic_json(STATE / 'locate.json', dict(time=time.time(), error=str(error)))
        raise
    if not STATE.is_dir():
        raise ValueError(REMOVED)
    if found:
        atomic_json(STATE / 'locate.json', dict(time=time.time(), error=None))
    return location


def relocate(parent=None):
    """Background refresh while Wi-Fi location is on and sun times are chosen; exits non-zero so the daemon retries
    sooner. parent: the daemon that started it. That one is killed at once when the plugin is switched off or removed,
    with Wi-Fi location still saved as on: nothing is sent, saved or noted once it is gone."""
    def gone():
        return parent is not None and os.getppid() != parent
    try:
        if gone() or not wifi_wanted(load_config()):
            return
        # In the background: this one may build the index of the place list. The consent is asked again right before
        # the request leaves, so a switch turned off while the networks are listed stops it (release audit 14.12., A04).
        # Noted as found only once the place is taken over: ended while it waits for the settings (the bar restarts),
        # the lookup has not counted, and the next start asks again instead of waiting 12 hours (Codex re-audit 15.12.).
        # Held back only because fixed times were chosen meanwhile (the switch is still on): it ends quietly, noted
        # neither as a failure nor as found, so sun times chosen again bring a lookup at once (final review of 2.1).
        location = wifi_location(build=True, allowed=lambda: not gone() and relocate_allowed(),
                                 found=False, resting=wifi_allowed, gone=gone)
        try:
            def take_over(read):
                before = c = load_config()
                if gone() or not wifi_wanted(c):
                    return False  # fixed times chosen or the switch turned off meanwhile: not taken over, so not found
                if c['location'] != location:
                    with checked_settings(c | dict(location=location)) as c:
                        if gone():  # the sun times took a moment; raised, so that they are dropped too
                            raise Resting
                        atomic_json(CONFIG / 'config.json', c, read)
                    profile_follows_morning(time.time(), c, before)
                    pause_follows_schedule(time.time(), c, before)
                return True
            if not change_config(take_over):
                return
            if STATE.is_dir():
                atomic_json(STATE / 'locate.json', dict(time=time.time(), error=None))
        except (ValueError, TypeError, OSError) as error:
            # Found, but not taken over (the sun times there do not fit the settings, the file could not be written):
            # noted as a lookup that failed, so the next one follows in 15 minutes also after the bar restarted, not
            # in 12 hours (Codex release review 15.12., F-007).
            if STATE.is_dir() and not gone():
                with contextlib.suppress(OSError):
                    atomic_json(STATE / 'locate.json', dict(time=time.time(), error=str(error)))
            raise
    except Resting:
        return
    except (ValueError, TypeError, OSError):
        raise SystemExit(1)  # noqa: B904


def said(error):
    """An error for the command line, in the desktop's language."""
    return 'sunshift: ' + localize(str(error))


def answer(work):
    """Panel commands always print JSON, so the bar can show the message: a message for people (note, error) in the
    desktop's language, everything else as it is."""
    try:
        done = dict(ok=True) | work()
        if isinstance(done.get('note'), str):
            done['note'] = localize(done['note'])
        try:
            text = json.dumps(done, ensure_ascii=False, allow_nan=False)
        except ValueError:  # infinity or NaN, which the panel's JSON.parse refuses (external review of 2.1, F-012)
            raise ArithmeticError('a number JSON cannot hold') from None
        print(text)
    except Exception as error:  # noqa: BLE001 - whatever a web service's odd answer raises
        # An odd answer from a web service (a KeyError, a garbled status line) is a message too, not a traceback
        # (Fable R-011). The JSON is what the panel reads; the exit code is for scripts (Carbon F-018).
        message = str(error) if isinstance(error, (ValueError, TypeError, OSError)) and str(error) else \
            f'Unexpected answer ({type(error).__name__}). Try again.'
        # unreadable: the place list, whose message advises Search online, which the panel then offers (F-010).
        said = dict(ok=False, error=localize(message)) | (dict(unreadable=True) if isinstance(error, solar.PlaceListError) else {})
        print(json.dumps(said, ensure_ascii=False))
        raise SystemExit(1) from None


def daemon_runs():
    """Whether a Sunshift daemon holds its lock, None if that cannot be said."""
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with open_lock(STATE / 'daemon.lock') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False
    except OSError:
        return None


# How long `quit` waits for the daemon to end. With a hyprsunset that hangs, the round it is caught in takes two calls
# of 3 seconds, and its end up to 15 more: the old hyprsunset ended (3), the new one answering (6), and two calls.
# Measured 14.6 seconds; 12 were too few, and `quit` said "it stays on" about a Sunshift that then went off
# (leiste-2). Under the 30 seconds the bar's service gives one command (jobLimit).
QUIT_PATIENCE = 24


def quit_sunshift(patience=QUIT_PATIENCE):
    """Off until started again or the next login, with every screen neutral. The mark is what the daemon ends for
    (within a fifth of a second) and what keeps the bar from starting it again; the daemon sets the screens neutral and
    says in its last status whether that worked. A daemon that outlasts the patience finds the mark gone at its end
    and has the bar start it again (QUIT_WITHDRAWN), so "it stays on" holds."""
    import subprocess
    asked = time.time()
    atomic_json(RUNTIME / QUIT, dict(time=asked))
    end_preview()
    deadline = time.monotonic() + patience
    while daemon_runs() is not False:
        if time.monotonic() >= deadline:
            # Not left behind: the mark would keep Sunshift off after the next start of the bar, with nothing said.
            (RUNTIME / QUIT).unlink(missing_ok=True)
            raise ValueError('Sunshift did not stop in time, so it stays on.')
        time.sleep(.1)
    import laptop
    laptop.restore()  # when the daemon was dead already, or could not
    state = read_json(RUNTIME / 'status.json', {})
    updated = state.get('updated')
    if state.get('stopped') and isinstance(updated, (int, float)) and updated >= asked:
        neutral = not state.get('error')  # the daemon ended for this Quit and said how
    else:
        # The daemon was dead already and could not say so itself (Carbon F-013).
        with contextlib.suppress(OSError):
            atomic_json(RUNTIME / 'status.json', dict(updated=time.time(), stopped=True, error=None))
        # The panel says "all screens neutral" only when hyprsunset confirmed it (F-008).
        neutral = restart_colors()
        neutral = leave_neutral() and neutral  # also one that did not end may still take a colour
        try:
            ipc('gamma', 100)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            neutral = False
    if not neutral:
        # Said also later, when the panel is opened again: the screen may still be warm or dim (review of 1.9.2, F-009).
        with contextlib.suppress(OSError):
            atomic_json(RUNTIME / 'status.json', dict(updated=time.time(), stopped=True, error=NOT_NEUTRAL))
        raise ValueError('Sunshift stopped, but the screen colours could not be reset. '
                         'Run: omarchy-restart-hyprsunset')
    return {}


def nightlight_refresh():
    """Omarchy's night-light key or menu entry was used: their script set a colour on hyprsunset itself and then
    said `nightlight refresh` to the bar, whose Sunshift service runs this. While Sunshift runs, the daemon is asked to
    look (it knows what it set last): a key press pauses or resumes. While Sunshift is off, the key starts it again if
    it turned the night light on (start: true)."""
    state = snapshot()
    if state.get('stopped') or state.get('error') == NOT_RUNNING:
        seen = screen_temperature()
        return dict(start=seen is not None and seen < 6000)  # below 6000 K is "on" to Omarchy's script
    atomic_json(RUNTIME / TOGGLE_REQUEST, dict(time=time.time()))
    return dict(start=False)


def osm_search():
    """The OpenStreetMap switch alone: a broken other setting must not stop the search that fixes the location."""
    try:
        return not consent_off('osm_search') and read_config().get('osm_search') is True
    except (ValueError, AttributeError, OSError):
        return False


PANEL_IDS = ('passport0819.sunshift',)


def open_panel():
    """Open the Sunshift panel in the Omarchy bar: through the shell, which finds the widget of the active bar
    (IMP-09), else through the panel's own target, as before 1.8.4 and with shells that lack `shell summon`."""
    import subprocess
    for plugin in PANEL_IDS:
        try:
            done = subprocess.run(['omarchy-shell', 'shell', 'summon', plugin, ''], capture_output=True, text=True,
                                  timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            break
        if done.returncode == 0 and done.stdout.strip() == 'ok':
            raise SystemExit(0)
    try:
        raise SystemExit(subprocess.run(['omarchy-shell', 'sunshift', 'open'], timeout=10).returncode)
    except (OSError, subprocess.TimeoutExpired):
        raise SystemExit(said('could not open the panel: omarchy-shell is missing or does not answer.')) from None


# The program's other parts. Each of them needs the names above, so they are imported here, at the end, and give
# their names out again: callers and tests reach every function as `sunshift.name`, and a test that replaces one
# there is seen by the parts, which look such names up in this module (`S.name`).
from holds import (
    _next_turn, next_evening, tomorrow_evening, next_morning, hold_kelvin, end_stamp, active_hold,
    evening_day, morning_day, planned_evening, _with_day, hold_follows_schedule, hold_action, _change_hold,
    hold_extend, hold_colour, hold_pause, _pause_lock, _kept_end, _end_hold,
    preview_kelvin, sunshift_runs, preview_lock, end_preview, preview_action,
    active_preview, night_step, wheel_step, wheel_hold, active_profile, active_profile_of, PROFILE_DAMAGED,
    profile_problem, save_profile, set_profile_aside, end_profile_brightness, pause_follows_schedule, profile_follows_morning,
    profile_state, follow_zone, profile_action, PAUSE_DAMAGED, read_pause, end_expired, PAUSE_COMMANDS, pause_action
)  # noqa: E402,F401
from desktop import (
    stop_process, _started, hyprsunset_runs, start_hyprsunset, hyprsunset_answers,
    ensure_hyprsunset, restart_colors, hyprland_events, Watch, front_info, SHARE, IN_CLOSE_WRITE, IN_MOVED_FROM,
    IN_MOVED_TO, IN_CREATE, IN_DELETE, IN_DELETE_SELF, IN_MOVE_SELF, IN_IGNORED, WATCH_MASK, POLL_FILES,
    watched_names, code_version, Sleeper, LOOK_AGAIN, next_wait, pidfd, close_fd, backlight_files, schedule_wait,
    profile_wait, forget_old_searches, leave_neutral, stands_neutral, screen_temperature, KEY_WINDOW, screen_gamma, key_pressed, hyprsunset_conf,
    PROFILE_TIME, REASSERT_AFTER_PROFILE, profile_times, read_profile_times, after_profile_time, quit_marked
)  # noqa: E402,F401
from screens import (
    CTM_HELPER, SCREENS_HINT, UNANSWERED, Adopted, EachScreen, monitors, screens_info, set_screen
)  # noqa: E402,F401
from panel_data import (
    WEEKDAYS, until_clock, status_text, zone_hint, twilight_minutes, panel_data,
    shortcuts_installed, indicator_status, add_front_app, remove_app, list_apps
)  # noqa: E402,F401
from loop import (
    daemon, crash_message, QUIT_WITHDRAWN, Round, Loop, keep_schedule, notice_zone_change, status_due,
    send_temperature, dimming_to_end
)  # noqa: E402,F401


STDIN_LIMIT = 64 * 1024  # bytes: many times the longest settings the panel saves
STDIN_PATIENCE = 10  # seconds: the panel sends its text as the program starts


def read_stdin():
    """The text on standard input, up to its end. The panel and the bar hand over what a person typed or chose this way:
    every account on the computer can read the arguments of a process while it runs."""
    import select  # not at the start: the panel's read and the status never need it
    if sys.stdin is None:  # closed before the program started
        raise ValueError('Standard input is closed.')
    data, end = b'', time.monotonic() + STDIN_PATIENCE
    while select.select([sys.stdin], [], [], max(0, end - time.monotonic()))[0]:
        part = os.read(sys.stdin.fileno(), STDIN_LIMIT + 1)
        if not part:
            return data.decode(errors='replace').removesuffix('\n')
        data += part
        if len(data) > STDIN_LIMIT:
            raise ValueError('The text on standard input is too long.')
    raise ValueError('The text on standard input did not end in time.')


def main():
    parser = argparse.ArgumentParser(prog='sunshift', description=__doc__)
    parser.add_argument('command', nargs='?', default='open', choices=['open', 'daemon', 'status', 'pause', 'resume', 'toggle', 'extend', 'evening', 'tomorrow', 'panel', 'set', 'locate', 'relocate', 'quit', 'brightness', 'profile', 'hold', 'app', 'keys', 'indicator', 'nightlight', 'preview', 'warmer', 'cooler', 'screen', 'screens', 'repair'])
    parser.add_argument('value', nargs='?', help='set: JSON object of settings · locate: city or postal code · brightness: up, down or key (the plain brightness-up key) · profile: ' + ', '.join([*PROFILES, 'off']) + ' · hold: a colour in Kelvin (1000-6500), off, extend, colour <Kelvin> for the hold in use (a pause becomes a hold), or pause (the hold becomes a pause) · app: add (the app in front pauses Sunshift), list or remove · keys: add, remove or status (the optional Super + brightness shortcuts) · indicator: hide, show or status (the night-light icon of Omarchy in the bar) · nightlight: refresh (said by the bar when the night-light key of Omarchy was used) · screen: the name of a screen (see screens) · pause, extend: minutes, as with --minutes · preview: a colour in Kelvin (1000-6500) to show for ten seconds, or off · warmer, cooler: how many 100 K steps, 1 if not given (by day for a colour held until the evening, else for the evening colour)')
    parser.add_argument('name', nargs='?', help='app remove: the window class to take off the list · hold colour: the new Kelvin · screen: follow or neutral')
    parser.add_argument('--minutes', type=int, help='pause, extend, hold: how long, 60 if not given; 0 = until you resume or let go')
    parser.add_argument('--until', choices=['evening', 'tomorrow'], help='hold: until the evening starts, today or tomorrow')
    parser.add_argument('--live', action='store_true', help='locate: quick suggestions while typing, from the place list on this computer')
    parser.add_argument('--online', action='store_true', help='locate: also ask the network (Open-Meteo; OpenStreetMap if osm_search is on)')
    parser.add_argument('--no-osm', action='store_true', help='locate --online: do not ask OpenStreetMap, whatever osm_search says (the panel says so right after its switch was turned off)')
    parser.add_argument('--offline', action='store_true', help='locate: only the place list on this computer (the default; said by the panel, so a program older than 1.9.1 refuses instead of going online)')
    parser.add_argument('--forget', action='store_true', help='locate: remove the saved online searches')
    parser.add_argument('--prepare', action='store_true', help='locate: build the index of the place list now (once per version)')
    parser.add_argument('--resume', action='store_true', help='daemon: started by the user, so a Quit from before no longer counts')
    parser.add_argument('--child', action='store_true', help='daemon: started by the bar, and to end with it')
    parser.add_argument('--parent', type=int, help='relocate: the process that asks (the daemon); once it is gone, nothing is sent or saved')
    parser.add_argument('--asked', type=float, help='preview, warmer, cooler: when the slider or wheel moved (seconds since 1970); the preview is left out when a pause or profile came after it; preview off: when it was let go · pause, resume, toggle, extend, evening, tomorrow, profile, hold, brightness: when it was asked for; a preview shown after that stays · set: when it was asked for; a permission taken back after that stays off')
    parser.add_argument('--stdin', action='store_true', help='set, locate, app remove: read the settings, the place or the app from standard input, as the panel does; an argument is visible to every account on this computer while the command runs')
    parser.add_argument('--version', action='version', version=f'Sunshift {solar.APP_VERSION}')
    args = parser.parse_args()

    def refuse(text):
        parser.error(localize(text))

    if args.stdin and not (args.value is None and args.command in ('set', 'locate') or
                           args.name is None and (args.command, args.value) == ('app', 'remove')):
        refuse('--stdin goes with set, locate or app remove, and without the settings, the place or the app as an argument.')

    def text():
        return read_stdin() if args.stdin else args.value or ''

    def settings():
        given = text()
        if args.stdin and not given.strip():
            raise ValueError('No settings came in on standard input.')
        return json.loads(given or 'null')

    timed = args.command in ('pause', 'extend')
    if args.command in PAUSE_COMMANDS and args.value is not None:
        # Passed over in silence before: 'sunshift pause 30' paused for an hour (D-2).
        if not timed or args.name is not None or args.minutes is not None or not re.fullmatch(r'[0-9]{1,9}', args.value):
            refuse(f'Use: sunshift {args.command} [minutes], a whole number' if timed else f'{args.command} takes no value')
        args.minutes = int(args.value)
    if args.command == 'panel':
        answer(panel_data)
    elif args.command == 'set':
        answer(lambda: set_answer(settings(), asked=args.asked))
    elif args.command == 'locate':
        if args.offline and args.online:
            refuse('Use --online or --offline, not both.')
        if args.forget:
            answer(lambda: solar.forget_searches(STATE) or {})
        elif args.prepare:
            import places

            def prepare():
                # Not ok without the list: the panel would unlock Use, and the suggestion would take the nearest main
                # city's time zone, an hour off near a zone border (Codex on 2.0, F-005). Said in words, as the error
                # of a missing file would name the install path.
                if not places.available():
                    raise ValueError('The place list that comes with Sunshift is incomplete. Reinstall Sunshift.')
                places.connect().close()
                return {}
            answer(prepare)
        elif args.live:
            answer(lambda: dict(results=solar.suggest_locations(text()), live=True))
        else:
            def search():
                results, online = solar.find_locations(text(), STATE, online=args.online, osm=not args.no_osm and osm_search(),
                                                        osm_allowed=osm_search)
                return dict(results=results, online=online)
            answer(search)
    elif args.command == 'quit':
        answer(quit_sunshift)
    elif args.command == 'nightlight':
        if args.value != 'refresh' or args.name is not None:
            refuse('Use: sunshift nightlight refresh')
        answer(nightlight_refresh)
    elif args.command == 'preview':
        if (args.name is not None or args.minutes is not None or args.until is not None or args.value is None
                or not re.fullmatch(r'[0-9]{1,5}|off', args.value)):
            refuse('Use: sunshift preview <Kelvin> or sunshift preview off')
        answer(lambda: preview_action(args.value if args.value == 'off' else int(args.value), asked=args.asked))
    elif args.command in ('warmer', 'cooler'):
        if (args.name is not None or args.minutes is not None or args.until is not None
                or args.value is not None and not re.fullmatch(r'[0-9]{1,3}', args.value)):
            refuse(f'Use: sunshift {args.command} [steps of 100 K]')
        steps = 1 if args.value is None else int(args.value)
        answer(lambda: night_step(steps if args.command == 'warmer' else -steps, asked=args.asked))
    elif args.command == 'screen':
        if args.value is None or args.name is None:
            refuse('Use: sunshift screen <name> follow|neutral')
        answer(lambda: set_screen(args.value, args.name))
    elif args.command == 'repair':
        if args.value is not None:
            refuse('repair takes no value')
        answer(repair_config)
    elif args.command == 'screens':
        if args.value is not None:
            refuse('screens takes no value')
        answer(lambda: dict(screens=screens_info(load_config(), snapshot())))
    elif args.command == 'keys':
        import keys
        if args.name is not None or args.value not in ('add', 'remove', 'status'):
            refuse('Use: sunshift keys add, sunshift keys remove or sunshift keys status')
        answer(dict(add=keys.add, remove=keys.remove, status=lambda: dict(shortcuts=keys.installed()))[args.value])
    elif args.command == 'indicator':
        import indicator
        if args.name is not None or args.value not in ('hide', 'show', 'status'):
            refuse('Use: sunshift indicator hide, sunshift indicator show or sunshift indicator status')
        answer(dict(hide=indicator.hide, show=indicator.show, status=lambda: dict(indicator=indicator.status()))[args.value])
    elif args.command in PAUSE_COMMANDS:
        try:
            pause_action(args.command, 60 if args.minutes is None else args.minutes, asked=args.asked)
        except (ValueError, OSError) as error:  # a full disk is a message too, as for a profile
            raise SystemExit(said(error)) from None
    elif args.command == 'app':
        if args.value == 'add' and args.name is None:
            answer(add_front_app)
        elif args.value == 'remove' and (args.stdin or args.name is not None):
            answer(lambda: remove_app(read_stdin() if args.stdin else args.name))
        elif args.value == 'list' and args.name is None:
            try:
                list_apps()
            except (ValueError, OSError) as error:
                raise SystemExit(said(error)) from None
        else:
            refuse('Use: sunshift app add, sunshift app list, or: sunshift app remove <window class>')
    elif args.command == 'profile':
        try:
            profile_action(args.value or '', asked=args.asked)
        except (ValueError, OSError) as error:
            raise SystemExit(said(error)) from None
    elif args.command == 'hold':
        try:
            # Options that do not fit are refused, as with a pause, not passed over (review 04.12., F-007).
            if args.value == 'off' and args.name is None and args.minutes is None and args.until is None:
                hold_action(None, asked=args.asked)
            elif args.value == 'pause' and args.name is None and args.minutes is None and args.until is None:
                hold_pause(asked=args.asked)
            elif args.value == 'extend' and args.name is None and args.until is None:
                hold_extend(60 if args.minutes is None else args.minutes, asked=args.asked)
            elif (args.value == 'colour' and args.name and re.fullmatch(r'[0-9]{1,5}', args.name)
                  and args.minutes is None and args.until is None):
                hold_colour(int(args.name), asked=args.asked)
            elif (args.value and args.name is None and re.fullmatch(r'[0-9]{1,5}', args.value)
                  and (args.minutes is None or args.until is None)):
                hold_action(int(args.value), 60 if args.minutes is None else args.minutes, args.until, asked=args.asked)
            else:
                refuse('Use: sunshift hold <Kelvin> [--minutes N | --until evening|tomorrow], '
                       'sunshift hold extend [--minutes N], sunshift hold colour <Kelvin>, sunshift hold pause or sunshift hold off')
        except (ValueError, OSError) as error:
            raise SystemExit(said(error)) from None
    elif args.command == 'brightness' and args.value == 'key':
        try:
            brightness_key()
        except OSError as error:
            raise SystemExit(said(error)) from None
    elif args.command == 'brightness':
        try:
            step_brightness(args.value, asked=args.asked)
        except (ValueError, TypeError, OSError) as error:
            raise SystemExit(said(error)) from None
    elif args.command == 'status':
        print(json.dumps(snapshot(), indent=2, ensure_ascii=False))
    elif args.command == 'daemon':
        daemon(resume=args.resume, child=args.child)
    else:
        {'open': open_panel, 'relocate': lambda: relocate(args.parent)}[args.command]()


if __name__ == '__main__':
    main()
