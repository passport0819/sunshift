#!/usr/bin/python3
"""Sunshift: night light on a schedule for the Omarchy bar.

The bar runs this program from the plugin's own folder: `daemon` as a child of the bar's Sunshift service
(Service.qml), everything else for a click in the panel or a command sent through the bar
(omarchy-shell passport0819.sunshift ...)."""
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
               preview_tried=False, place_later=False)
RELOCATE_EVERY, RELOCATE_RETRY = 12 * 3600, 15 * 60
NOT_RUNNING = 'Sunshift is not running.'  # the panel shows its Start button for exactly this text
NO_HYPRSUNSET = 'hyprsunset is not installed, so Sunshift cannot colour the screen. Install it with: omarchy pkg add hyprsunset'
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


def atomic_json(path, data):
    import tempfile
    path = Path(os.path.realpath(path))  # a linked file (dotfiles) stays a link, as the menu file does (DeepSeek R-004)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.tmp-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())  # on the disk before the old file is replaced, not an empty one after a power cut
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
    for key in ('pause_fullscreen', 'hints', 'osm_search', 'twilight', 'bedtime', 'preview_tried', 'place_later'):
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


def step_brightness(direction):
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
        pause_action('resume')
    # During Candlelight the screen shows the profile's brightness, not the slider's. The profile lets go of it only
    # after the new slider value is saved, so the screen never shows the old slider value in between.
    profile = active_profile(time.time())
    ended = profile and profile['brightness']
    with config_lock():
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
        atomic_json(CONFIG / 'config.json', c)
        if ended is None and not profile:
            with contextlib.suppress(ValueError, KeyError, TypeError):
                note_late_brightness(validate(c), time.time())  # the key's brightness counts until the morning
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
    with config_lock():
        slider_full()


def slider_full():
    """The slider back to 100 %. Under the settings lock. Settings that cannot be read are left alone: the slider
    cannot be set in them, and the round reports them as broken right after, with a pause still kept (external
    review of 2.1, F-005)."""
    try:
        c = load_config()
    except (ValueError, TypeError, ArithmeticError):
        return
    if c['brightness'] != 100:
        atomic_json(CONFIG / 'config.json', c | dict(brightness=100))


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
        slider_full()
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


WOKE_AFTER = 5  # seconds asleep between two rounds that count as a suspend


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


def snapshot():
    state = read_json(RUNTIME / 'status.json', {})
    if state.get('stopped'):
        error = state.get('error')
        return dict(stopped=True, error=error if isinstance(error, str) and error else None)
    updated = state.get('updated')
    # The daemon writes its status only when it changes: an old one is still the current one while the daemon runs.
    # Only a status written within the last 12 seconds counts without asking, as Sunshift 1.9 wrote one every 5.
    if (not isinstance(updated, (int, float)) or time.time() - updated > 12) and daemon_runs() is not True:
        return state | dict(error=NOT_RUNNING)
    return state


def _next_turn(now, config, key, kind):
    """Next start of the user's evening or morning transition, in the system's local timezone."""
    c = load_config() if config is None else config
    if c.get('mode') == 'solar':
        return min(stamp for stamp, found, _ in schedule_events(c, now) if found == kind and stamp > now)
    hour, minute = map(int, c[key].split(':'))
    today = dt.datetime.fromtimestamp(now).date()
    for offset in (0, 1, 2):
        when = wall_stamp(today + dt.timedelta(days=offset), hour, minute)  # the same moment the ramp starts
        if when > now:
            return when
    raise ValueError(f'Could not determine the next {key} transition.')


def next_evening(now, config=None):
    """Next start of the user's warm transition."""
    return _next_turn(now, config, 'evening', 'sunset')


def tomorrow_evening(now, config=None):
    """Start of the warm transition on the next calendar day, not just the next one."""
    c = load_config() if config is None else config
    zone = schedule_zone(c)
    date = dt.datetime.fromtimestamp(now, zone).date()
    # By date, not by the clock: in summer a sunset in Iceland falls after midnight, and so does a fixed evening
    # at 01:00 (Neon on 1.9.2, F-006). Just before such an evening, the one still to come belongs to yesterday.
    if next_evening(now, c) == dated_schedule(c, date - dt.timedelta(days=1))['sunset']:
        return dated_schedule(c, date)['sunset']
    return dated_schedule(c, date + dt.timedelta(days=1))['sunset']


def next_morning(now, config=None):
    """Next start of the user's morning transition."""
    return _next_turn(now, config, 'morning', 'sunrise')


def hold_kelvin(value):
    """A held colour as the slider gives it: whole hundreds of Kelvin within its range."""
    if type(value) is not int or not HOLD['minimum'] <= value <= HOLD['maximum'] or value % HOLD['step']:
        raise ValueError(f"Hold a colour between {HOLD['minimum']} and {HOLD['maximum']} K, in steps of {HOLD['step']}.")
    return value


def end_stamp(until):
    """Whether a saved end is a moment a clock can show: a number of seconds before the year 3000 (or -1, a hold's
    "until the user lets go"). Not milliseconds, infinity or not-a-number: such an end counted as valid and the panel
    then failed on its clock time (Astra re-audit 15.12., F-018)."""
    return type(until) in (int, float) and -1 <= until < 32503680000


def active_hold(state, now):
    """The held colour in use now, or None; -1 is until the user lets go. The end is the one saved: a hold until an
    evening follows a schedule saved in Sunshift (hold_follows_schedule), never a file changed by hand, which could
    bring an ended hold back (reaudit 05.12., F-006)."""
    try:
        temperature = hold_kelvin(state.get('temperature'))
    except ValueError:
        return None
    until, mode, started = state.get('until'), state.get('mode'), state.get('started')
    if not end_stamp(until) or mode not in (None, 'evening', 'tomorrow'):
        return None
    if mode and type(started) not in (int, float):
        return None
    if until != -1 and until <= now:
        return None
    return dict(key='hold', name=f'Hold {temperature} K', temperature=temperature, brightness=None, until=until,
                started=started if type(started) in (int, float) else None, mode=mode,
                day=state.get('day') if mode and isinstance(state.get('day'), str) else None,
                wheel=state.get('wheel') is True)


def evening_day(c, stamp):
    """The day of the schedule whose evening starts at stamp: in Iceland a June evening can start after midnight."""
    date = dt.datetime.fromtimestamp(stamp, schedule_zone(c)).date()
    for day in (date, date - dt.timedelta(days=1)):
        try:
            if dated_schedule(c, day)['sunset'] == stamp:
                return day.isoformat()
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            pass
    return None


def morning_day(c, stamp):
    """The day of the schedule whose morning starts at stamp: with sun times an early offset can put a June morning
    before midnight, on the date before its day (Carbon on 1.9.2, F-003)."""
    date = dt.datetime.fromtimestamp(stamp, schedule_zone(c)).date()
    for day in (date, date + dt.timedelta(days=1)):
        try:
            if dated_schedule(c, day)['sunrise'] == stamp:
                return day
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            pass
    return None


def planned_evening(c, day, saved, before=None):
    """When an evening a pause or hold was set for starts now: that of the day saved when it began, wherever it now
    falls (CodeRabbit 05.12.). Without a day (saved by 1.9.0 or older) the day is found with the settings it was saved
    under (before, if they just changed): an evening at 00:10 belongs to the day before (review 05.12., F-007; CodeRabbit
    05.12.). Failing that, the first evening of the day the saved end falls on. None if the saved end is no time."""
    valid = type(saved) in (int, float) and saved > 0
    if not isinstance(day, str) and valid:
        day = evening_day(c if before is None else before, saved)
    if isinstance(day, str):
        return dated_schedule(c, dt.date.fromisoformat(day))['sunset']
    if not valid:
        return None
    zone = schedule_zone(c)
    date = dt.datetime.fromtimestamp(saved, zone).date()
    return next_evening(dt.datetime.combine(date, dt.time(), tzinfo=zone).timestamp() - 1, c)


def _with_day(state, saved, before, config):
    """The state with its evening's day, found once under the settings it was saved with (CodeRabbit 05.12.)."""
    if isinstance(state.get('day'), str):
        return state
    day = evening_day(config if before is None else before, saved)
    return state | dict(day=day) if day else state


def hold_follows_schedule(state, now, config, before=None):
    """Under the settings lock, after the schedule changed: a colour held until an evening lasts until the evening of
    the day it was to end, at its new time, or ends now if that has passed; like a profile's morning (reaudit 05.12.,
    F-014: from the hold's start an evening moved before it meant the next day). One that has ended stays over (F-006)."""
    if state.get('mode') not in ('evening', 'tomorrow') or type(state.get('started')) not in (int, float):
        return
    saved = state.get('until')
    if type(saved) not in (int, float) or saved <= now:
        atomic_json(STATE / 'profile.json', {})
        return
    try:
        state = _with_day(state, saved, before, config)
        until = planned_evening(config, state.get('day'), saved)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return
    if until <= now:
        atomic_json(STATE / 'profile.json', {})
    elif until != saved or state != read_json(STATE / 'profile.json', {}):
        atomic_json(STATE / 'profile.json', state | dict(until=until))


def hold_action(kelvin, minutes=60, until=None, now=None, wheel=False):
    """Hold a colour for some minutes (0: until the user lets go), until the evening starts or until tomorrow's
    evening, the lengths of a pause. None lets go. A held colour takes the place of a quick profile and the other
    way round. wheel: started by the wheel over the bar icon, so the screen shows it at once instead of fading."""
    now = time.time() if now is None else now
    if kelvin is not None:
        hold_kelvin(kelvin)
        if type(minutes) is not int or not 0 <= minutes <= MAX_PAUSE_MINUTES:
            raise ValueError(f'Hold a colour for 0 to {MAX_PAUSE_MINUTES} minutes; 0 holds it until you let go.')
        if until not in (None, 'evening', 'tomorrow'):
            raise ValueError('Hold until evening or tomorrow.')
    with config_lock():
        if kelvin is None:
            # Only a hold lets go: a profile chosen meanwhile, while this waited in the panel's queue, stays (F-012).
            if read_json(STATE / 'profile.json', {}).get('key') == 'hold':
                atomic_json(STATE / 'profile.json', {})
                end_preview()
            return {}
        if until:
            end = (next_evening if until == 'evening' else tomorrow_evening)(now)
            state = dict(key='hold', temperature=kelvin, mode=until, started=now, until=end)
            try:
                day = evening_day(load_config(), end)
            except (ValueError, TypeError, OSError):
                day = None
            if day:
                state['day'] = day
        else:
            state = dict(key='hold', temperature=kelvin, started=now, until=-1 if minutes == 0 else now + minutes * 60)
        if wheel:
            state['wheel'] = True
        save_profile(state)
        end_preview()
    return state


def _change_hold(now, change):
    with config_lock():
        hold = active_profile(now)
        if not hold or hold['key'] != 'hold':
            raise ValueError('Hold a colour first.')
        state = dict(key='hold', temperature=hold['temperature'], until=hold['until'], started=hold['started'] or now)
        if hold['mode']:
            state['mode'] = hold['mode']
            if isinstance(hold.get('day'), str):
                state['day'] = hold['day']
        if hold.get('wheel'):
            state['wheel'] = True
        state = change(state)
        atomic_json(STATE / 'profile.json', state)
        end_preview()
        return state


def hold_extend(minutes, now=None):
    """Like extending a pause: a held colour with an end lasts some minutes longer, from then on to a fixed time."""
    now = time.time() if now is None else now
    if type(minutes) is not int or minutes <= 0:
        raise ValueError('Extension must be positive.')

    def extend(state):
        if state['until'] == -1:
            raise ValueError('This colour is held until you let go; there is nothing to extend.')
        state.pop('mode', None)
        state.pop('day', None)
        state['until'] += minutes * 60
        if state['until'] - now > MAX_PAUSE_MINUTES * 60:
            raise ValueError(f'A colour can be held for at most {MAX_PAUSE_MINUTES // 1440} days, or until you let go.')
        return state
    return _change_hold(now, extend)


def hold_colour(kelvin, now=None):
    """Another colour for the hold in use, which ends when it would have ended."""
    hold_kelvin(kelvin)
    return _change_hold(time.time() if now is None else now, lambda state: state | dict(temperature=kelvin))


def preview_kelvin(value):
    """A colour to preview: any whole Kelvin within the sliders' range."""
    if type(value) is not int or not HOLD['minimum'] <= value <= HOLD['maximum']:
        raise ValueError(f"Preview a colour between {HOLD['minimum']} and {HOLD['maximum']} K.")
    return value


def sunshift_runs(state=None):
    """Whether the daemon runs, as its status says."""
    state = snapshot() if state is None else state
    return not state.get('stopped') and state.get('error') != NOT_RUNNING


@contextmanager
def preview_lock():
    """Held while a preview starts or ends, so a pause between the check and the write cannot be overtaken."""
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with open_lock(RUNTIME / 'preview.lock') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def end_preview():
    """A preview ends at once: the user paused, chose a profile or a hold, quit, or the daemon started anew. The time
    is noted, so a preview asked for before it, still on its way (a slow start, one waiting in the bar), does not
    come back over the pause (release audit 14.12., A08)."""
    with preview_lock():
        (RUNTIME / PREVIEW).unlink(missing_ok=True)
        atomic_json(RUNTIME / PREVIEW_ENDED, dict(at=time.time()))


def preview_action(kelvin, now=None, asked=None):
    """Show a colour for PREVIEW_SECONDS, then what the schedule says again; each call starts the time anew, so a
    slider shows its colour until ten seconds after it last moved. 'off' ends it. Over everything that was there
    before: the schedule, a pause, a profile or a hold. What the user does next (a pause, a profile, a hold, Quit)
    ends it. asked: when the user moved the slider (the bar says so); a preview asked for before the last end comes
    too late and is left out, with the answer {'late': True}. One asked for after it shows as always."""
    now = time.time() if now is None else now
    if kelvin == 'off':
        end_preview()
        return {}
    preview_kelvin(kelvin)
    if not sunshift_runs():
        raise ValueError('Sunshift is not running, so there is no screen colour to preview.')
    with preview_lock():
        ended = read_json(RUNTIME / PREVIEW_ENDED, {}).get('at')
        # An end noted in the future is a wall clock set back since: it no longer says what came first.
        if type(asked) in (int, float) and type(ended) in (int, float) and asked < ended <= time.time() + 1:
            return dict(late=True)
        state = dict(temperature=kelvin, until=now + PREVIEW_SECONDS)
        atomic_json(RUNTIME / PREVIEW, state)
    return state


def active_preview(now):
    """The colour previewed now, or None. One that would end later than a fresh preview could (a wall clock set back)
    counts as over."""
    state = read_json(RUNTIME / PREVIEW, {})
    try:
        temperature = preview_kelvin(state.get('temperature'))
    except ValueError:
        return None
    until = state.get('until')
    if type(until) not in (int, float) or not now < until <= now + PREVIEW_SECONDS:
        return None
    return dict(temperature=temperature, until=until)


def night_step(steps, now=None, asked=None):
    """The wheel over the bar icon, so many 100 K steps warmer (negative: cooler). By day (wheel_mode) it holds a colour
    until the evening starts, from the day colour or the colour held now; one back at the day colour or cooler lets
    go. Otherwise it changes the evening colour, within the slider's range and never cooler than the day, and the
    screen shows that at once for PREVIEW_SECONDS, also at night: left to the schedule, the screen would fade to it and
    trail behind the wheel. Once the late stage has begun and the schedule rules the screen, the screen shows what
    the schedule gives with the new evening colour: the late colour, or the colour on the way to it. Shown as the
    evening colour, a step warmer made a screen at 2700 K cooler for those seconds (zustand-2). While Sunshift is off
    the evening colour is only saved. The answer says which happened (step: hold, day or evening) and the colour
    (kelvin; in the late stage still the evening colour, which is what changed). asked: when the wheel was turned
    (the bar says so; without it, when this call started). A pause, a profile, a hold or Quit that came after it
    wins: the evening colour is saved all the same, only its preview is left out, as preview_action does (preview:
    False; F-303)."""
    if type(steps) is not int or not 0 < abs(steps) <= MAX_NIGHT_STEPS:
        raise ValueError(f'Steps must be a whole number from 1 to {MAX_NIGHT_STEPS}.')
    if asked is None:
        asked = time.time()  # the wall clock, as the end of a preview is noted by it
    now = time.time() if now is None else now
    state = snapshot()
    shown, scheduled = sunshift_runs(state), False
    if shown:
        c = load_config()  # a broken file is reported, not overwritten
        app = state.get('app') if isinstance(state.get('app'), str) else None
        timed, profile = paused(read_pause(c), now), active_profile(now)
        if wheel_mode(c, now, timed, app, profile) == 'hold':
            return wheel_hold(steps, c, now)
        scheduled = not (timed or app or profile)
    with config_lock():
        c = load_config()
        night = max(HOLD['minimum'], min(c['day'], c['night'] - steps * HOLD['step']))
        if night != c['night']:
            c = c | dict(night=night)
            atomic_json(CONFIG / 'config.json', c)
    if shown:
        seen = night
        if scheduled and late_share(c, now) > 0:
            seen = round(schedule_temperature(c, now))
        shown = not preview_action(seen, now, asked=asked).get('late', False)
    return dict(step='evening', kelvin=night, night=night, preview=shown, config=c, note=f'Evening colour {night} K')


def wheel_step(start, steps):
    """A held colour so many wheel steps warmer, from start on the hold's 100 K steps (a day colour between them counts
    as the step above it, so one step is always warmer), within the hold's range."""
    start = -(-start // HOLD['step']) * HOLD['step']
    return max(HOLD['minimum'], min(HOLD['maximum'], start - steps * HOLD['step']))


def wheel_hold(steps, c, now):
    """By day: hold the colour the wheel chose until the evening starts, or let go once it is back at the day colour.
    A hold already running (from the wheel or the panel) only changes its colour; its end stays."""
    hold = active_profile(now)
    held = hold['temperature'] if hold and hold['key'] == 'hold' else None
    kelvin = wheel_step(c['day'] if held is None else held, steps)
    if kelvin >= c['day']:
        if held is not None:
            hold_action(None)
        return dict(step='day', kelvin=c['day'], night=c['night'], preview=False, config=c, note='Back to your schedule')
    if held is not None:
        try:
            state = hold_colour(kelvin, now)
        except ValueError:  # let go meanwhile: a new one
            held, state = None, None
    if held is None:
        state = hold_action(kelvin, until='evening', now=now, wheel=True)
    note = f'Holding {kelvin} K until the evening' if state.get('mode') == 'evening' else f'Holding {kelvin} K'
    return dict(step='hold', kelvin=kelvin, until=state.get('until'), night=c['night'], preview=False, config=c, note=note)


def active_profile(now):
    """The quick profile or held colour in use now, with its key, or None. A damaged file (a key that is no profile's
    name) counts as none: the daemon and the panel stay usable, and profile_problem() names it (release audit 14.12.,
    A12)."""
    return active_profile_of(read_json(STATE / 'profile.json', {}), now)


def active_profile_of(state, now):
    """active_profile() for a state that is read already."""
    key = state.get('key')
    if key == 'hold':
        return active_hold(state, now)
    if not isinstance(key, str) or key not in PROFILES:
        return None
    until = state.get('until')
    if not end_stamp(until) or until <= now:
        return None
    # When it was chosen: tells two choices of the same profile apart. Files from before have none.
    started = state.get('started') if type(state.get('started')) in (int, float) else None
    profile = PROFILES[state['key']] | dict(key=state['key'], until=until, started=started)
    if state.get('slider') is True:
        profile['brightness'] = None  # the user turned it up: the colour stays, the slider rules the brightness
    return profile


PROFILE_DAMAGED = ('profile.json is damaged and is ignored. Choosing a profile or a held colour replaces it; '
                   'the damaged file is kept as profile.json.broken.')


def profile_problem():
    """What is wrong with the saved profile, or None: a file that is no JSON object, whose key names no profile, or
    whose fields nothing can use (a held colour without its Kelvin, an end that is no number: opencode review 15.12.,
    F-205). No file and an empty one ({}: no profile) are fine, and so is one whose end is readable and over, whatever
    else it holds: nothing is lost with it."""
    path = STATE / 'profile.json'
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        return PROFILE_DAMAGED
    if not isinstance(state, dict):
        return PROFILE_DAMAGED
    key = state.get('key')
    if 'key' not in state:
        return None
    if not (isinstance(key, str) and (key in PROFILES or key == 'hold')):
        return PROFILE_DAMAGED
    until = state.get('until')
    if type(until) not in (int, float):
        return PROFILE_DAMAGED
    if until != -1 and until <= time.time():
        return None
    # Still in use by its end: then it must be one active_profile() can use, at a time before that end.
    return None if active_profile_of(state, until - 1 if until != -1 else time.time()) else PROFILE_DAMAGED


def save_profile(state):
    """A new profile state, written over the old file; a damaged one is kept beside it first, not lost without a
    trace (release audit 14.12., A12)."""
    if profile_problem():
        with contextlib.suppress(OSError):
            os.replace(STATE / 'profile.json', STATE / 'profile.json.broken')  # a rename of a file; the write below syncs the folder
    atomic_json(STATE / 'profile.json', state)


def end_profile_brightness(now, seen=None):
    """Turning the screen up during a profile with its own brightness (Candlelight, Late night) ends only that
    brightness: the colour stays until the morning, the slider rules the brightness again. With seen, only that
    profile lets go: one chosen meanwhile keeps its own. Under the settings lock, like choosing a profile.
    Returns the brightness that ended, or None."""
    with config_lock():
        profile = active_profile(now)
        if not profile or profile['brightness'] is None:
            return None
        # One choice: the same profile and start. Its end may have moved with the morning meanwhile.
        same = ('key', 'started') if seen and seen['started'] is not None else ('key', 'until', 'started')
        if seen and [seen[k] for k in same] != [profile[k] for k in same]:
            return None
        state = read_json(STATE / 'profile.json', {})
        atomic_json(STATE / 'profile.json', dict(key=profile['key'], until=profile['until'], started=profile['started'],
                                                  slider=True) | {k: state[k] for k in ('day',) if k in state})
        return profile['brightness']


def pause_follows_schedule(now, config, before=None):
    """Under the settings lock, after the schedule changed: a pause until an evening keeps the new time of that evening,
    so it does not end at the old one; one that has ended stays over (review 05.12., F-001)."""
    STATE.mkdir(parents=True, exist_ok=True)
    with open_lock(STATE / 'pause.lock') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_json(STATE / 'pause.json', {})
        saved = state.get('until')
        if state.get('mode') not in ('evening', 'tomorrow') or not end_stamp(saved) or saved <= now:
            return  # also a damaged end: it is not given a new one, the file stays as it is (F-306)
        try:
            changed = _with_day(state, saved, before, config)
            until = planned_evening(config, changed.get('day'), saved)
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            return
        if until is not None and (until != saved or changed != state):
            atomic_json(STATE / 'pause.json', changed | dict(until=until))


def profile_follows_morning(now, config, before=None, moved=False):
    """Under the settings lock, after the schedule changed: a running profile ends at the same morning under the new
    schedule, or now if that one has passed. A profile already over stays over. The same morning is the first one on
    the old end's day: a morning moved before the profile's start ends it, not a day later. Where the old schedule
    names the day the old end is the morning of, it is that day's morning. moved: this computer's clock is another
    one now (follow_zone), so the old end tells its day no longer and the day saved with the profile is taken, as a
    hold's is: 07:00 on the 16th is the evening of the 15th on a clock far west, and read as the morning of the 15th
    the profile ended there in the afternoon (review of zeitplan-1)."""
    state = read_json(STATE / 'profile.json', {})
    if state.get('key') == 'hold':
        hold_follows_schedule(state, now, config, before)
        return
    profile = active_profile(now)
    if not profile or profile['started'] is None:
        return
    try:
        zone = schedule_zone(config)  # the place's day with sun times, the computer's with fixed times
        # The old end's day as the old schedule counted it: a place far west would put it on the evening before
        # (review of 1.9.2, F-010).
        day = morning_day(before, profile['until']) if before else None
        if moved and isinstance(state.get('day'), str):
            day = dt.date.fromisoformat(state['day'])
        if day is not None:
            # The morning of the same day of the schedule, also where it falls before midnight (F-003).
            until = dated_schedule(config, day)['sunrise']
        else:
            day = dt.datetime.fromtimestamp(profile['until'], schedule_zone(before) if before else zone).date()
            until = next_morning(dt.datetime.combine(day, dt.time(), tzinfo=zone).timestamp() - 1, config)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return
    if until == profile['until']:
        return
    if until <= now:
        atomic_json(STATE / 'profile.json', {})
        return
    atomic_json(STATE / 'profile.json', profile_state(profile, config, until))


def profile_state(profile, config, until=None):
    """What profile.json holds for a running profile: its key, end and start, the day of the schedule its morning
    belongs to (what a new time zone is read against), and whether the user turned its brightness up."""
    state = dict(key=profile['key'], until=profile['until'] if until is None else until, started=profile['started'])
    day = None if config is None else morning_day(config, state['until'])
    if day is not None:
        state['day'] = day.isoformat()
    if profile['brightness'] is None and PROFILES[profile['key']]['brightness'] is not None:
        state['slider'] = True
    return state


def follow_zone(now):
    """After this computer's time zone changed under the running daemon (a trip): with fixed times the schedule runs
    on the computer's clock, so a profile's morning and the evening a colour is held until are those of the new
    clock, or over if that time has passed there, as a pause until the evening is read (zeitplan-1). Before, both
    kept the moment of the old clock: a profile chosen at 21:00 in New York lasted until 13:00 in Berlin. Ends by the
    clock (a hold for an hour) stay, and so does everything under sun times, which run on the place's clock.
    Settings that cannot be read change nothing: the daemon names them, and the saved end stays as it is."""
    try:
        with config_lock():
            c = load_config()
            profile_follows_morning(now, c, c, moved=True)
    except (ValueError, OSError):
        pass


def profile_action(key, now=None):
    """Use a quick profile until the next morning, or end it with 'off'. The schedule is not changed."""
    if key != 'off' and key not in PROFILES:
        raise ValueError(f"Use: sunshift profile {'|'.join([*PROFILES, 'off'])}")
    now = time.time() if now is None else now
    with config_lock():  # the morning is read under the lock, so one saved meanwhile is not missed
        state = {}
        if key != 'off':
            c = load_config()
            # Its brightness is its own again, whatever the slider did in the profile before.
            state = profile_state(PROFILES[key] | dict(key=key, until=next_morning(now, c), started=now), c)
        save_profile(state)
        end_preview()
    return state


# Names what is within reach: an ignored pause counts as none, so the panel shows no Resume, only the ways to pause.
PAUSE_DAMAGED = 'pause.json has an invalid end and is ignored. A new pause replaces it, and so does the command "omarchy-shell passport0819.sunshift resume".'


def read_pause(config=None):
    """The saved pause. One whose end no clock can show (milliseconds, infinity, a text, a negative number) is
    treated like a damaged profile (F-018): ignored and named (damaged), so the schedule goes on, and the file is kept
    until a pause command replaces it. Counted as a pause, it kept the screen neutral for good and the panel failed
    on its clock time (F-306)."""
    state = read_json(STATE / 'pause.json', {})
    until = state.get('until')
    if 'until' in state and not (end_stamp(until) and (until == -1 or until >= 0)):
        return {} if state.get('ended') is True else dict(damaged=True)
    if state.get('mode') not in ('evening', 'tomorrow'):
        return state
    if type(state.get('until')) not in (int, float) or state['until'] <= time.time():
        return state  # over is over: a later evening does not bring it back (review 05.12., F-001)
    try:
        # Follows schedule changes; the time saved at pause start stays if that fails. The evening of the day it was
        # for, like a hold: from the pause's start an evening moved before it meant the next day (F-014).
        until = planned_evening(load_config() if config is None else config, state.get('day'), state['until'])
        if until is not None:
            state['until'] = until
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        pass
    return state


def end_expired(now):
    """A pause, profile or held colour whose end has passed is written down as over, so a clock set back afterwards
    (by hand, or by a time service after a suspend) does not bring it back: only its end time was saved (Astra on 2.0,
    open risks). Each under the lock its own commands take, so a new pause or profile chosen meanwhile stays."""
    try:
        with open_lock(STATE / 'pause.lock') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = read_pause()
            until = state.get('until')
            if type(until) in (int, float) and until not in (0, -1) and until <= now and state.get('ended') is not True:
                atomic_json(STATE / 'pause.json', read_json(STATE / 'pause.json', {}) | {'ended': True})
        with config_lock():
            state = read_json(STATE / 'profile.json', {})
            until = state.get('until')
            if isinstance(state.get('key'), str) and type(until) in (int, float) and until != -1 and until <= now:
                atomic_json(STATE / 'profile.json', {})
    except OSError:
        pass  # a full disk keeps the old file: the next round tries again


PAUSE_COMMANDS = ('pause', 'resume', 'toggle', 'extend', 'evening', 'tomorrow')


def pause_action(action, duration=60):
    """The one check of the minutes, for the command line too."""
    too_long = f'A pause can last at most {MAX_PAUSE_MINUTES // 1440} days. Use 0 minutes for until you resume.'
    if duration > MAX_PAUSE_MINUTES:
        raise ValueError(too_long)
    if duration < 0:
        raise ValueError('Minutes cannot be negative. Use 0 minutes for until you resume.')
    STATE.mkdir(parents=True, exist_ok=True)
    # Serialize panel and shortcut changes so rapid extensions are not lost.
    with open_lock(STATE / 'pause.lock') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = read_pause()
        now = time.time()
        active = paused(current, now)
        shown = active
        if action == 'toggle' and not active:
            # A pause for an app or a full-screen window shows as a pause too, and the icon offers "resume" then: the
            # toggle starts no hour of its own under it, which would keep the screen neutral after the app has gone
            # (zustand-1). As the daemon says it; a status left by one that is gone names no pause.
            state = snapshot()
            shown = sunshift_runs(state) and state.get('paused') is True and isinstance(state.get('app'), str)
        if action == 'resume' or (action == 'toggle' and shown):
            until = 0
        elif action == 'extend':
            if not active or current.get('until', 0) == -1:
                raise ValueError('Start a timed pause before extending it.')
            if duration <= 0:
                raise ValueError('Extension must be positive.')
            until = current['until'] + duration * 60
            if until - now > MAX_PAUSE_MINUTES * 60:
                raise ValueError(too_long)
        elif action == 'evening':
            until = next_evening(now)
        elif action == 'tomorrow':
            until = tomorrow_evening(now)
        else:
            until = -1 if duration == 0 else now + duration * 60
        state = {'until': until}
        if action in ('evening', 'tomorrow'):
            state.update(mode=action, started=now)
            try:
                day = evening_day(load_config(), until)
            except (ValueError, TypeError, OSError):
                day = None
            if day:
                state['day'] = day
        atomic_json(STATE / 'pause.json', state)
        # The pause is saved and counts: a preview that cannot be ended (a runtime folder that cannot be written)
        # does not make the command a failed one. That preview then runs out by itself within its ten seconds.
        with contextlib.suppress(OSError):
            end_preview()


def stop_process(process):
    """End a helper process, forcibly if it does not end within a second. Returns None, the process that is left."""
    import subprocess
    process.terminate()
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


_started = []  # launchers this daemon started itself, collected once they ended, so none is left as a zombie


def hyprsunset_runs():
    """Whether this user runs a hyprsunset, asked the way Omarchy's own night-light toggle asks (pgrep). None when
    that cannot be said."""
    import subprocess
    # One this daemon started and someone else ended (the helper for screens of their own, Omarchy's restart) is
    # found by pgrep until it is collected.
    _started[:] = [process for process in _started if process.poll() is None]
    try:
        found = subprocess.run(['pgrep', '-x', '-u', str(os.getuid()), 'hyprsunset'], capture_output=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return found.returncode == 0 if found.returncode in (0, 1) else None


def start_hyprsunset():
    """Start hyprsunset the way Omarchy's own night-light toggle does (uwsm-app -- hyprsunset), in a session of its
    own, so it outlives this process and the bar. False if it could not be started."""
    import subprocess
    _started[:] = [process for process in _started if process.poll() is None]
    if not shutil.which('hyprsunset'):
        return False  # not installed: nothing to start, and no launcher that fails every few seconds (robustheit-4)
    launcher = shutil.which('uwsm-app')
    try:
        _started.append(subprocess.Popen([launcher, '--', 'hyprsunset'] if launcher else ['hyprsunset'],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, start_new_session=True))
    except OSError:
        return False
    return True


def hyprsunset_answers(seconds=3):
    """Wait until hyprsunset answers, for a few seconds at most."""
    import subprocess
    deadline = time.monotonic() + seconds
    while True:
        try:
            if ipc('temperature').isdigit():
                return True
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(.1)


def ensure_hyprsunset():
    """Sunshift needs a running hyprsunset, and Omarchy starts none at login: start one when none answers and
    none runs. True once one answers."""
    import subprocess
    try:
        if ipc('temperature').isdigit():
            return True
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        pass
    if hyprsunset_runs():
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
    deadline = time.monotonic() + 3
    while hyprsunset_runs() is not False:
        for process in _started:
            process.poll()  # one this daemon started directly is gone only once it is collected
        if time.monotonic() >= deadline:
            return False  # it did not end: a second one beside it would not get the screens
        time.sleep(.05)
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
    for folder, name in ((CONFIG, 'config.json'), (STATE, 'pause.json'), (STATE, 'profile.json'),
                         (STATE, LATE_BRIGHTNESS), (RUNTIME, TOGGLE_REQUEST), (RUNTIME, UNDIM_REQUEST), (RUNTIME, QUIT),
                         (RUNTIME, PREVIEW),
                         (hyprsunset_conf().parent, hyprsunset_conf().name), (LOCALTIME.parent, LOCALTIME.name),
                         (SHARE, 'VERSION')):
        folders.setdefault(str(folder), set()).add(name)
    config = CONFIG / 'config.json'
    if config.is_symlink():
        # A linked settings file (dotfiles) is saved into its target's folder: that folder is watched too, so a change
        # made there wakes the daemon at once; a link moved to another target is followed (release audit 14.12., A04).
        target = Path(os.path.realpath(config))
        folders.setdefault(str(target.parent), set()).add(target.name)
    return folders


def code_version(folder=None):
    """The version of the program on disk, None while there is none (the plugin is being removed)."""
    try:
        return ((folder or SHARE) / 'VERSION').read_text().strip() or None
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
                if folder == SHARE and (name == 'VERSION' or not name):
                    self.version_changed = True
        if counts:
            if self.refresh is not None:
                self.folders = {Path(folder): set(names) for folder, names in self.refresh().items()}
            self.watch_folders()
        return counts

    def arm(self, seconds):
        """The timer on the wall clock: due after this many seconds awake or asleep. Cancelled when the clock is set."""
        if self.timer is not None:
            os.timerfd_settime(self.timer, flags=os.TFD_TIMER_ABSTIME | os.TFD_TIMER_CANCEL_ON_SET,
                               initial=max(_clock.time() + seconds, 1.))

    def wait(self, sock, seconds, watch, check=None, children=(), screens=()):
        """Sleep for seconds or until something happened. sock: Hyprland's event socket or None; watch: what was
        read from it; check: asked every POLL_FILES seconds while the files cannot be watched (no inotify), says
        whether one changed; children: process files (pidfd) of helpers whose end counts; screens: open backlight
        files whose change the kernel announces. Returns the socket (None once Hyprland closed it), whether a
        screen was plugged in, and what woke it ('time', 'files', 'version', 'signal', 'parent', 'child', 'clock',
        'window', 'screen', 'backlight')."""
        import select
        deadline = time.monotonic() + seconds
        polling = check is not None and not self.watching
        self.arm(seconds)
        while (left := deadline - time.monotonic()) > 0:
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
        devices = list(BACKLIGHT.iterdir())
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
    events = events or schedule_events(c, now)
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
        solar.has_searches(STATE)
    except OSError:
        pass


def screen_temperature():
    """The colour hyprsunset shows now in Kelvin, None if it does not say."""
    import subprocess
    try:
        answer = ipc('temperature')
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return None
    return int(answer) if answer.isdigit() else None


KEY_WINDOW = 3  # seconds: a colour set by someone else and overwritten this shortly before the request still counts


def screen_gamma():
    """The software brightness hyprsunset (or Sunshift's helper) shows now, in whole percent, or None when it does not
    say."""
    import subprocess
    try:
        found = float(ipc('gamma'))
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
    return CONFIG.parent / 'hypr' / 'hyprsunset.conf'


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
    clock = time.localtime(now)
    second = clock.tm_hour * 3600 + clock.tm_min * 60 + clock.tm_sec
    return any(0 <= second - minute * 60 < within for minute in times)


def quit_marked():
    return (RUNTIME / QUIT).exists()


# The helper for screens of their own (ctm.py); a test puts a stand-in here.
CTM_HELPER = os.environ.get('SUNSHIFT_CTM_HELPER') or str(Path(__file__).resolve().with_name('ctm.py'))
SCREENS_HINT = 'To leave one screen without the filter, for example a TV, install the extra package python-pywayland.'
UNANSWERED = 3  # rounds in a row in which the helper did not answer: then it counts as failed


class Adopted:
    """A helper the daemon before this one started, taken over with the colours it holds (EachScreen). Not a child
    of this process, so its end shows only by its number, and how it ended is not known: 1, an accident."""

    def __init__(self, pid):
        self.pid, self.returncode = pid, None

    def poll(self):
        import ctm
        if self.returncode is None and ctm._ended(self.pid):
            self.returncode = 1
        return self.returncode

    def wait(self, timeout=None):
        import subprocess
        deadline = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(['sunshift-ctm'], timeout)
            time.sleep(.02)
        return self.returncode

    def _signal(self, number):
        with contextlib.suppress(ProcessLookupError):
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

    @staticmethod
    def _spawn():
        import subprocess
        return subprocess.Popen([sys.executable, '-P', CTM_HELPER, '--config', str(CONFIG / 'config.json'),
                                 '--parent', str(os.getpid())],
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


def daemon(resume=False, child=False):
    """The schedule, kept by one process. Ends with 0 when it was asked to (SIGTERM, Quit; SIGUSR1 leaves the colours
    on the screens for the next process), with LOCKED when another
    Sunshift already runs, with QUIT_WITHDRAWN when the Quit it ended for was given up on meanwhile, and with anything
    else only by accident: the bar's service starts it again then, and the last status names the accident.
    resume: started by the user (Start, the key, a right-click), so a Quit from before no longer counts.
    child: started by the bar, and to end with it: when the bar is gone without having stopped it (a crash), this
    process has another parent, ends and sets the screens neutral, instead of running on beside the next bar's own."""
    STATE.mkdir(parents=True, exist_ok=True)
    lock = open_lock(STATE / 'daemon.lock')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        # Also the service of Sunshift 1.9, until "Finish the update" took it away: never two at the screens.
        lock.close()
        raise SystemExit(LOCKED) from None
    if resume:
        (RUNTIME / QUIT).unlink(missing_ok=True)
    elif quit_marked():
        return  # quit by the user, and the bar restarted since: off until started again or the next login
    try:
        keep_schedule(child)
    except Exception as error:
        # An accident, not an end that was asked for: the last status says so and carries no "stopped", which is the
        # mark of a Quit and made the panel say "Off · all screens neutral" (robustheit-1). Only with the lock held:
        # a second process that fails earlier must not write over the status of the one that runs.
        with contextlib.suppress(OSError):
            atomic_json(RUNTIME / 'status.json', dict(updated=time.time(), error=crash_message(error)))
        raise


def crash_message(error):
    """What the status says after the daemon ended by an accident: the kind of error and its own words."""
    what = f'{type(error).__name__}: {error}' if str(error) else type(error).__name__
    message = f'Sunshift ended unexpectedly ({what}). The bar starts it again. If this keeps happening, remove the plugin and install it again.'
    return message


QUIT_WITHDRAWN = 4  # the daemon's exit code when it ended for a Quit that was given up on meanwhile: started again


def keep_schedule(child):
    """The daemon's work once it holds the lock: its rounds until it is asked to end, then the screens' reset."""
    import subprocess
    running, quitting, handing, crashed, withdrawn = True, False, False, False, False

    def stop(*_):
        nonlocal running
        running = False

    def hand_over(*_):
        # SIGUSR1 from the bar's service when it goes: perhaps only for a reload of the bar's settings, after which the
        # next service starts a new process at once. The colours stay for it, so the screen does not go neutral and
        # fade back for half a minute; should none take over, the service's own command sets them neutral.
        nonlocal running, handing
        running, handing = False, True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGUSR1, hand_over)
    parent = os.getppid() if child else None

    def orphaned():
        return parent is not None and os.getppid() != parent

    ensure_hyprsunset()
    current, previous, last_sent, neutral = 6500., time.monotonic(), float('-inf'), False
    sent_value = None
    was_paused, quick_transition, warm_sent = transition_state(False, None), False, False
    glide = False  # True for the round a hold ended; then the speed of its glide, in K a second
    gamma, gamma_sent, gamma_seen = 100., 100, None  # gamma_seen: a brightness set elsewhere, left as it is (A10)
    speed = fade_speed()
    slept = asleep_so_far()
    screens, chosen, stamp = backlight(), None, None
    # Screens that got darker: where they stood before (turned_up). Those a run before saw and that still hold are kept.
    dips = load_dips(screens, time.monotonic(), time.time())
    stored = read_dimmer()
    dips_saved = dict(dips) if stored is None or set(stored) == set(dips) else None  # None: the file holds old ones
    (RUNTIME / UNDIM_REQUEST).unlink(missing_ok=True)  # left from a key press while Sunshift was off
    (RUNTIME / PREVIEW).unlink(missing_ok=True)  # left by the bar before it restarted: back to the schedule
    preview, previewed, returning = None, None, False
    ruled, seen_hold = None, None  # the hold that ruled the screen last round (its start and colour); the last one seen
    if RUNTIME != STATE:
        (STATE / 'status.json').unlink(missing_ok=True)  # where versions up to 1.8.3 wrote it
    locator, locate_due, resting = None, 0., False  # resting: Wi-Fi location on, fixed times chosen, last round
    events, events_due, restart_due, tidy_due = None, 0., 0., 0.
    foreign_at, revive_due, profiles, profiles_due = None, 0., [], 0.
    missing, revives = None, 0  # hyprsunset is not there: the sentence that says so, and the starts tried in a row
    days, days_for = None, None
    watch = Watch()
    each = EachScreen()
    zone, written, written_at, failing, matters = notice_zone_change(None), None, 0., False, True
    started_version, version_due, updating, why = code_version(), None, False, 'time'
    child_fd, seconds = None, 1.
    try:
        # hyprsunset started with --identity still reports its default 6000 K.
        response = ipc('temperature')
        if response.isdigit() and ipc('identity', 'get') != 'true':
            current = float(response)
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        pass
    try:
        # Left dimmed by a Sunshift that could not clean up: brought back below.
        # hyprsunset 0.4 answers '60'; accept '60.000000' as well.
        found = float(ipc('gamma'))
        if math.isfinite(found) and 0 <= found <= 200 and round(found) != 100:
            gamma, gamma_sent, quick_transition = found, None, True
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
        pass
    with contextlib.suppress(OSError):
        RUNTIME.mkdir(parents=True, exist_ok=True)  # watched from the start, before the first status is written
    sleeper = Sleeper(watched_names(), parent, refresh=watched_names)
    try:
        while running:
            # The sleep clock first, then the time: a suspend between the two counts in the next round, whose time
            # is then after it (review F-010).
            slept, before = asleep_so_far(), slept
            woke = slept - before > WOKE_AFTER
            now = time.time()
            try:
                if quit_marked():
                    running, quitting = False, True
                    break
                if orphaned():
                    break
                # `omarchy plugin update` changed the program on disk: the bar's service starts the new one, which
                # goes on from the colour on the screen. Once the files have settled; an update that is rolled back
                # leaves the old version, and nothing happens.
                if why == 'version' or sleeper.fd is None and version_due is None and \
                        code_version() not in (None, started_version):
                    sleeper.version_changed, version_due = False, time.monotonic() + SETTLE
                if version_due is not None and time.monotonic() >= version_due:
                    version_due = None
                    if code_version() not in (None, started_version):
                        running, updating = False, True
                        break
                if (RUNTIME / TOGGLE_REQUEST).exists():
                    # Omarchy's night-light key or menu entry: pause for an hour or resume, as `toggle` does, and go
                    # on from the colour their script left on the screen instead of jumping back first.
                    (RUNTIME / TOGGLE_REQUEST).unlink(missing_ok=True)
                    seen = screen_temperature()
                    if key_pressed(seen, sent_value, None if foreign_at is None else time.monotonic() - foreign_at):
                        pause_action('toggle')
                        if seen is not None:
                            current = float(seen)
                        last_sent, sent_value, foreign_at, quick_transition = float('-inf'), None, None, True
                    # Either way the colour is set again now: a `refresh` says someone else may have set one.
                    last_sent = float('-inf')
                if now >= profiles_due or why == 'files':
                    profiles, profiles_due = read_profile_times(), now + 60
                known, zone = zone, notice_zone_change(zone)
                if known is not None and zone != known:
                    follow_zone(now)  # before this round reads the profile: its end is that of the new clock
                if now >= tidy_due:
                    # Before the settings are read: it needs none, and settings that cannot be used must not keep
                    # old searches (external review of 2.1, F-011).
                    forget_old_searches()
                    tidy_due = now + 3600
                levels = backlight()
                requested = undim_on_request()
                rose = turned_up(screens, levels, dips, time.monotonic())  # every round: it also notes what fell
                if dips != dips_saved and save_dips(dips, time.monotonic(), time.time()):
                    dips_saved = dict(dips)
                undimmed = requested or rose
                screens = levels
                if undimmed and not requested:
                    undim()
                if undimmed:
                    end_profile_brightness(now)  # a profile's own dimming ends too; its colour stays
                stamp, profile, c = read_round(now)
                if undimmed:
                    # Turned up, the screen is set to full brightness: in the late stage that counts until the morning
                    # as choosing Brightness, also when the slider already stood at 100 % and so did not change
                    # (Antigravity on 2.0, F-001). Noted before the goal below, so it jumps to it at once.
                    note_late_brightness(c, now)
                if each.step(c['neutral_screens'], time.monotonic()):
                    # The helper started or ended: the one now in charge gets the colour anew.
                    if each.active:
                        hyprsunset_answers()
                    else:
                        ensure_hyprsunset()
                    last_sent, sent_value, gamma_sent = float('-inf'), None, None
                if chosen is not None and chosen_values(c) != chosen:
                    quick_transition = True  # the user moved a slider or pressed a key: follow at once
                    if c['brightness'] != chosen[0] and c['bedtime'] == chosen[3]:
                        note_late_brightness(c, now)  # set in the late stage: counts until the morning
                chosen = chosen_values(c)
                if locator and locator.poll() is not None:
                    locate_due = now + (RELOCATE_EVERY if locator.returncode == 0 else RELOCATE_RETRY)
                    locator, child_fd = None, close_fd(child_fd)
                wants_wifi = wifi_wanted(c)
                if wants_wifi and resting:
                    # Sun times chosen again: the place is looked up now, as the panel says, not 12 hours after the
                    # last lookup. A start of the daemon keeps the usual wait (final review of 2.1).
                    locate_due = now
                resting = c.get('auto_locate') is True and c.get('mode') == 'manual'
                if locator and not wants_wifi:
                    # Switched off, or fixed times chosen, while a lookup runs: it stops now instead of sending its
                    # request (F-011, datenschutz-1 of the final review of 2.1).
                    locator, child_fd = stop_process(locator), close_fd(child_fd)
                if wants_wifi and not locator and now >= locate_due:
                    locate_due = wifi_due(locate_due, now, read_json(STATE / 'locate.json', {}))
                if wants_wifi and not locator and now >= locate_due:
                    # Network lookups run in their own process so the colour ramp never waits.
                    # Through run.py like every other start: it keeps compiled files out of the plugin's folder (F-008).
                    locator = subprocess.Popen([sys.executable, '-P', str(Path(__file__).resolve().with_name('run.py')),
                                                'relocate'],
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    child_fd = pidfd(locator.pid)  # its end wakes the daemon
                elif not wants_wifi:
                    locate_due = 0.
                end_expired(now)
                pause = read_pause(c)
                timed = paused(pause, now)
                watch.follow = bool(c['pause_apps']) or c['pause_fullscreen']
                if watch.ask != c['pause_fullscreen']:
                    # The full-screen state known so far may be old: ask again, or forget it.
                    watch.window, watch.mode = None, 0
                watch.ask = c['pause_fullscreen']
                if not watch.follow:
                    watch.window = None
                elif watch.window is None and events or not events:
                    # Without the event socket nothing says when the window changes: ask once a round (DeepSeek R-002,
                    # Carbon F-016). Else only once after a change, which the events announce.
                    watch.window, watch.mode = front_info()
                app = pausing_app(c, watch.window) or fullscreen_app(c, watch.window, watch.mode)
                is_paused = timed or app is not None
                if transition_state(is_paused, profile) != was_paused:
                    # A pause or profile began or ended: a quick fade. A hold that ended glides back to the schedule
                    # over a minute instead (the user's choice, 10.12.): it ends unasked, at its time.
                    if was_paused[1] == 'hold' and not profile and not is_paused:
                        glide = True
                    else:
                        quick_transition = True
                was_paused = transition_state(is_paused, profile)
                # The same seven days of mornings and evenings every second, three times over, were two thirds of an
                # idle round: worked out again only when the settings, the date or the time zone changed (Neon I-005,
                # Carbon I-003).
                key = (json.dumps(c, sort_keys=True), dt.datetime.fromtimestamp(now, schedule_zone(c)).date(), zone)
                if key != days_for:
                    days = schedule_events(c, now)
                    days_for = key
                # After the days, so the late stage's share is not worked out from fresh events every round. Without a
                # laptop's own screen nothing can be turned up: no look every two seconds through the late stage.
                matters = bool(screens) and dimming_to_end(c, profile, now, days)
                goal = target_temperature(c, is_paused, now, profile, days)
                gamma_goal, brightness_by = brightness_rule(c, is_paused, now, profile, days, None if timed else app)
                # A preview shows its colour at once, over everything else, and leaves quickly when it ends.
                preview = active_preview(now)
                if preview:
                    goal = preview['temperature']
                elif previewed is not None:
                    returning = quick_transition = True
                previewed = preview and preview['temperature']
                # A held colour that changed (the wheel turned, the slider was let go) or one the wheel just started
                # shows at once: a fade, even a quick one, would trail behind the wheel.
                hold_now = (profile['started'], profile['temperature']) if profile and profile['key'] == 'hold' else None
                rules = hold_now is not None and not is_paused and not preview
                jump = rules and (ruled is not None and ruled[0] == hold_now[0] and ruled[1] != hold_now[1]
                                  or profile['wheel'] and seen_hold != hold_now[0])
                ruled, seen_hold = hold_now if rules else None, hold_now and hold_now[0]
                # Opened in the evening after a day closed: the quick fade, not 150 K a second for half a minute
                # (IMP-07).
                if woke and abs(goal - current) > 150:
                    quick_transition = True
                if glide is True:
                    glide = max(abs(goal - current) / HOLD_GLIDE, 1.)
                if quick_transition or preview:
                    glide = False
                tick = time.monotonic()
                next_value = goal if preview or jump else ramp(current, goal, tick - previous,
                                                       (2500 if returning else 350 if quick_transition else glide or 150) * speed)
                next_gamma = ramp(gamma, gamma_goal, tick - previous, (14 if quick_transition else 6) * speed)
                if undimmed:
                    next_gamma = gamma_goal  # the user wants it bright now, not after a fade
                previous = tick
                value = round(next_value)
                if restart_due and tick >= restart_due:
                    restart_due = 0.
                    if not each.active:  # the helper gives a new screen its colour itself
                        restart_colors()
                        gamma_sent, gamma_seen = 100, None
                    last_sent, neutral, sent_value = float('-inf'), False, None
                # Reassert every few minutes (REASSERT_EVERY), and at once after a screen came or a `refresh`. The
                # monotonic clock, so a wall clock stepped back does not pause it (Fable R-013).
                # hyprsunset's own profile times set its colour behind Sunshift's back (07:00 in Omarchy's file).
                due = tick - last_sent >= REASSERT_EVERY or after_profile_time(profiles, now)
                percent = round(next_gamma)
                if due or neutral != (value == 6500) or send_temperature(sent_value, value, quick_transition):
                    if sent_value is not None and not quick_transition:
                        # A colour someone else set is noted before it is overwritten: the night-light key may have
                        # been pressed a moment ago, and its `refresh` is still on its way (key_pressed).
                        seen = screen_temperature()
                        if seen is not None and seen != sent_value:
                            foreign_at = tick
                    ipc('temperature', value)
                    if value == 6500:
                        ipc('identity')
                    last_sent, neutral, sent_value = tick, value == 6500, value
                # Brightness is left alone until the user dims the night. A full one set elsewhere (hyprctl by hand,
                # another program) stays as it is, the user's choice of 14.12.; but the status says what the screen
                # shows, looked up at each reassertion, not every round (release audit 14.12., A10).
                if percent != gamma_sent or due and percent != 100 or undimmed and gamma_seen is not None:
                    ipc('gamma', percent)
                    gamma_sent, gamma_seen = percent, None
                elif due and percent == 100:
                    gamma_seen = screen_gamma()
                    if gamma_seen == 100:
                        gamma_seen = None
                current, gamma = next_value, next_gamma
                warm_sent = warm_sent or value < 6500 or percent < 100
                if warm_sent and value == 6500 and percent == 100 and app is None:
                    # Fully neutral now, after a pause or in the morning: make sure every screen is,
                    # not only the ones hyprsunset still knows. Not halfway (the screen would flash
                    # bright), and not for a listed app, which comes and goes: the screens are the same.
                    # The helper sets every screen at each change, also those it holds neutral.
                    warm_sent = False  # first: a send that fails below must not restart it again next round
                    if not each.active:
                        if restart_colors():
                            # A fresh hyprsunset applies its own profile: neutral again right away, in this round
                            # (F-001). Not a round later: a night-light key pressed meanwhile would be overwritten
                            # without being seen.
                            ipc('temperature', 6500)
                            ipc('identity')
                            last_sent = tick
                        else:
                            last_sent = float('-inf')  # still starting: neutral once it answers, without a restart
                if current == goal:
                    returning = glide = False
                if current == goal and gamma == gamma_goal:
                    quick_transition = False
                # sent: the colour hyprsunset was told last. A slow fade sends only every 4 K (send_temperature), so
                # "temperature" may stand a few Kelvin beside what the screen shows; what tidies up after the bar's
                # service compares the screen with this one (bildschirme-1).
                status = dict(temperature=value, sent=sent_value, target=round(goal), paused=is_paused, app=None if timed else app,
                              profile=profile['name'] if profile else None,
                              until=pause.get('until', 0), brightness=percent if gamma_seen is None else gamma_seen,
                              brightness_by=brightness_by,
                              phase=phase(c, now, days),
                              error=profile_problem() or (PAUSE_DAMAGED if pause.get('damaged') else None) or dimmer_problem(),
                              preview=preview, night=c['night'], day=c['day'], each_screen=each.active, screens_error=each.error,
                              wheel=wheel_mode(c, now, timed, app, profile, days),
                              late=not is_paused and not profile and late_share(c, now, days) >= .0005,
                              held=profile['temperature'] if profile and profile['key'] == 'hold' else None)
                failing, missing, revives, revive_due = False, None, 0, 0.  # one that goes again is started at once
                each.answered()
                # Asleep until the next thing is due (next_wait); a step of a fade is due soon.
                if quick_transition:
                    seconds = .1
                elif current != goal or gamma != gamma_goal:
                    seconds = 1.
                else:
                    seconds = next_wait(
                        reassert=REASSERT_EVERY - (time.monotonic() - last_sent),
                        schedule=None if is_paused or profile else schedule_wait(c, now, days),
                        pause_end=pause['until'] - now if timed and pause.get('until', 0) != -1 else None,
                        profile_end=profile['until'] - now if profile and profile['until'] != -1 else None,
                        hyprsunset_profile=profile_wait(profiles, now),
                        # A lookup that rests (fixed times) is not due at all (external review of 2.1, F-001).
                        wifi=(locate_due - now if wants_wifi and not locator else
                              LOOK_AGAIN if locator and child_fd is None else None),
                        backlight=LOOK_AGAIN if matters else None,
                        preview=preview['until'] - now if preview else None,  # back to the schedule on time
                        helper=each.due(time.monotonic()))  # a screen helper that ended is started again
            except (ValueError, TypeError, OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                status = dict(error=str(error))
                failing, seconds, was_missing, missing = True, 1., missing, None
                if isinstance(error, BrokenSettings):
                    # The schedule cannot be worked out, but a pause needs none of it: neutral colour and full
                    # brightness, set at once, while the error stays in the status. Only a pause that was really set
                    # is reported as one (release audit 14.12., A05).
                    pause = read_pause()
                    if paused(pause, now):
                        try:
                            # Set again as on a good day: every few minutes, and right after one of hyprsunset's
                            # own profile times, which would colour the screen behind the pause (Codex release
                            # review 15.12., F-008).
                            if (sent_value != 6500 or gamma_sent != 100 or not neutral
                                    or time.monotonic() - last_sent >= REASSERT_EVERY or after_profile_time(profiles, now)):
                                ipc('temperature', 6500)
                                ipc('identity')
                                ipc('gamma', 100)
                                last_sent, neutral, sent_value, gamma_sent = time.monotonic(), True, 6500, 100
                                gamma_seen = None
                            current, gamma, warm_sent = 6500., 100., False
                            status = dict(status, temperature=6500, sent=6500, target=6500, brightness=100, brightness_by='pause', paused=True,
                                          until=pause.get('until', 0), app=None, profile=None, preview=None)
                        except (RuntimeError, OSError, subprocess.TimeoutExpired) as failed:
                            status = dict(error=f'{error} {failed}')
                # The helper does not answer: after a few rounds it is ended, and hyprsunset takes over for now.
                if isinstance(error, RuntimeError) and each.unanswered(time.monotonic()):
                    ensure_hyprsunset()
                    last_sent, sent_value, gamma_sent = float('-inf'), None, None
                # hyprsunset gone (ended by hand, crashed): started again, every 10 seconds for a minute, then once
                # a minute. One that is not there says so in a sentence instead of hyprctl's own words, and one that
                # is not installed is not started at all (robustheit-4).
                elif isinstance(error, RuntimeError) and not each.active:
                    missing = was_missing
                    if time.monotonic() >= revive_due:
                        missing, again = None, 10
                        if hyprsunset_runs() is False:
                            revives += 1
                            again = 10 if revives < REVIVE_QUICKLY else 60
                            missing = HYPRSUNSET_SILENT if shutil.which('hyprsunset') else NO_HYPRSUNSET
                            if start_hyprsunset():
                                last_sent, sent_value = float('-inf'), None
                        revive_due = time.monotonic() + again
                    if missing:
                        status = dict(error=missing)
                # Wake again for the next change only: with the old stamps a broken settings file woke every round
                # at once and kept a core busy (all four reviews of 28.11.).
                with contextlib.suppress(OSError):
                    stamp = watched_files()
            # The time of writing: restarting the colors above can take seconds. A full disk must not end the daemon.
            # Only when it changed, else as a heartbeat (Neon F-003, Fable R-015).
            if status_due(written, status, written_at, time.monotonic(), not (RUNTIME / 'status.json').exists()):
                with contextlib.suppress(OSError):
                    atomic_json(RUNTIME / 'status.json', status | dict(updated=time.time()))
                    written, written_at = status, time.monotonic()
            if not events and time.monotonic() >= events_due:
                events, events_due = hyprland_events(), time.monotonic() + 10
                # A new socket starts with a new event. What is followed stays: the next round may be minutes away.
                watch.rest = b''
            mono = time.monotonic()
            # Not every tenth of a second while something fails: the next round would only fail again (Fable R-008).
            others = [w for w in (restart_due - mono if restart_due else None, version_due - mono if version_due else None,
                                  None if events else LOOK_AGAIN * 5) if w is not None]
            seconds = max(.05, min([seconds, *others]))
            screen_files = backlight_files() if matters and not failing else []
            try:
                # Without inotify the files are compared instead, as often as POLL_FILES says.
                events, added, why = sleeper.wait(
                    events, seconds, watch,
                    lambda: not running or matters and backlight() != screens  # noqa: B023
                    or watched_files() != stamp or (RUNTIME / UNDIM_REQUEST).exists()  # noqa: B023
                    or (RUNTIME / TOGGLE_REQUEST).exists() or quit_marked() or orphaned(),
                    tuple(fd for fd in (child_fd, each.fd) if fd is not None), screen_files)
            finally:
                for file in screen_files:
                    file.close()
            if added:
                # A screen came (back): wait until it has settled, then bind all screens again.
                restart_due = time.monotonic() + 2
    except Exception:
        crashed = True  # the screens are still set neutral below; daemon() writes the status
        raise
    finally:
        sleeper.close()
        close_fd(child_fd)
        if events:
            events.close()
        if locator:
            stop_process(locator)
        # Ending the helper set every screen neutral; a quit then hands them to a new hyprsunset, as without it.
        # Also before an update: the new version starts it again and sends the colour anew. For a reload of the bar
        # the helper stays and keeps the colours for the next process.
        handed = each.hand_over() if handing and not quitting and not updating else each.stop()
        if not updating and not (handing and not quitting):
            # A reset that failed is said, as Quit says it: the screen may stay warm (review of 1.9.2).
            # Quit also starts hyprsunset afresh, so screens it no longer reaches are neutral too; not when the bar
            # or the session ends, where a new hyprsunset would only get in the way.
            reset = restart_colors() if quitting else True
            for command in [] if handed and not quitting else [('identity',)] + ([('gamma', 100)] if gamma_sent != 100 or quitting else []):
                try:
                    ipc(*command)
                except (RuntimeError, OSError, subprocess.TimeoutExpired):
                    reset = False
            # `quit` gave up waiting while the screens were reset (a hyprsunset that hangs), took its mark away and
            # said "it stays on": no "stopped" then, and an exit code the bar starts Sunshift again for (leiste-2).
            withdrawn = quitting and not quit_marked()
            if not crashed and not withdrawn:
                with contextlib.suppress(OSError):
                    atomic_json(RUNTIME / 'status.json', dict(updated=time.time(), stopped=True, error=None if reset else NOT_NEUTRAL))
    if withdrawn:
        raise SystemExit(QUIT_WITHDRAWN)
    if updating:
        # The colours stay as they are: the new version goes on from them (screens of their own are neutral until it
        # has started the helper again).
        raise SystemExit(UPDATED)


def notice_zone_change(known):
    """The running daemon keeps the time zone it started with unless told: call time.tzset() when the system zone
    (the link or file at /etc/localtime) is another one now. Returns the stamp to pass in next time (Fable R-002)."""
    try:
        found = os.lstat(LOCALTIME)
        stamp = (found.st_mtime_ns, found.st_ino, os.readlink(LOCALTIME) if LOCALTIME.is_symlink() else None)
    except OSError:
        stamp = None
    if known is not None and stamp != known:
        time.tzset()
    return stamp


def status_due(written, status, written_at, now, gone=False):
    """Whether status.json needs writing: only when its content (without the time) changed, or the file is gone
    (deleted by hand or a clean-up: the panel would show a running Sunshift without its colour until the next change;
    opencode review 15.12., F-204). Whether the daemon runs is told by its lock (daemon_runs) and, in the bar, by its
    process, not by the age of this file."""
    return written is None or status != written or gone


def send_temperature(sent, value, quick):
    """Whether to tell hyprsunset this colour. A slow scheduled fade moves about a Kelvin a second, one hyprctl process
    each: it waits for 4 K, imperceptible. Not for the goal either, which moves with the fade, so the colour reaches it
    every round; the next reassertion brings the exact value (D-1). Quick changes send every step
    (Fable R-008)."""
    return sent is None or value != sent and (quick or abs(value - sent) >= 4)


def dimming_to_end(c, profile, now, events=None):
    """Whether there is dimming that turning the screen up would end: the slider below 100, the late stage's
    brightness (also with the slider at 100, Antigravity on 2.0, F-001) or a profile's own brightness. Otherwise the
    backlight need not be read five times a second."""
    return schedule_gamma(c, now, events) < 100 or bool(profile and profile['brightness'] is not None)


WEEKDAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')


def until_clock(until, tz=None, now=None):
    """'18:34' today, 'tomorrow 18:34', or 'Tue 18:34' further ahead (in the desktop's language); on the schedule's
    clock (tz), like the other times in the panel (review F-004). Seen from now, the moment the panel's other values
    were taken at, so a reading across midnight does not mix two days (Carbon on 1.9.2, F-008)."""
    when = dt.datetime.fromtimestamp(until, tz)
    days = (when.date() - dt.datetime.fromtimestamp(time.time() if now is None else now, tz).date()).days
    clock = when.strftime('%H:%M')
    return clock if days <= 0 else tr('tomorrow %1', clock) if days == 1 else tr('%1 %2', tr(WEEKDAYS[when.weekday()]), clock)


def status_text(s, tz=None):
    """The panel's state line, in the desktop's language; the English messages it holds are put into it as well."""
    if s.get('stopped'):
        return tr('Off · %1', localize(s['error'])) if s.get('error') else tr('Off · all screens neutral')
    if s.get('error'):
        return localize(s['error'])
    if s.get('paused'):
        until = s.get('until', -1)
        return tr('Paused · until you resume') if until == -1 else tr('Paused · until %1', until_clock(until, tz))
    if s.get('app'):
        return tr('Paused · %1 is in front', s['app'])
    if s.get('profile'):
        return f"{localize(s['profile'])} · {localize(s.get('profile_until')) or tr('until the morning')}"
    if s.get('late'):
        return tr('Bedtime · until the morning')
    return tr('Following your schedule')


def zone_hint(c, now):
    """With sun times the schedule runs on the place's clock, which a traveller's laptop may not show (IMP-05): say
    so, and by how much. Empty when both clocks agree or the times are fixed ones of this computer."""
    if c['mode'] != 'solar' or not c['location']:
        return ''
    place = dt.datetime.fromtimestamp(now, ZoneInfo(c['location']['timezone'])).utcoffset()
    here = dt.datetime.fromtimestamp(now).astimezone().utcoffset()
    minutes = round((place - here).total_seconds() / 60)
    if not minutes:
        return ''
    hours, rest = divmod(abs(minutes), 60)
    size = tr('%1 hours', hours) if not rest else tr('%1 h %2 min', hours, rest) if hours else tr('%1 min', rest)
    # The zone, not the place's name: a Wi-Fi place is called "Near … · Wi-Fi" or coordinates (review F-004).
    zone = c['location']['timezone']
    return (tr("Times here are on %1 time, %2 ahead of this computer's clock.", zone, size) if minutes > 0 else
            tr("Times here are on %1 time, %2 behind this computer's clock.", zone, size))


def twilight_minutes(c, schedule):
    """How long today's fades through twilight last, in minutes; None for a fade without twilight that day (white
    nights), and no answer at all when the fades do not follow twilight (FEAT-001)."""
    if c['mode'] != 'solar' or not c['twilight']:
        return None
    return {name: round(schedule[span] / 60) if schedule.get(span) else None
            for name, span in (('morning', 'rise_span'), ('evening', 'set_span'))}


def panel_data():
    """Everything the Omarchy bar panel shows, in one JSON object."""
    now = time.time()
    s = snapshot()
    try:
        saved = read_config()
    except (ValueError, TypeError) as error:
        # Not readable at all: what the two consents say is not known (the panel locks their switches).
        saved, c, config_error = None, DEFAULT.copy(), str(error)
    else:
        try:
            c, config_error = validate(saved), None
        except (ValueError, TypeError, ArithmeticError) as error:  # ArithmeticError: as in read_round
            # One value that does not pass puts the defaults on show, but never for the two consents: shown as off
            # while saved as on, "off" did nothing, and mending the value brought them back unasked (F-304). As on
            # counts what the checks before a request go by: a saved true (wifi_allowed, osm_search).
            c, config_error = DEFAULT.copy(), str(error)
            for key in CONSENTS:
                c[key] = saved.get(key) is True
    pause = read_pause(c)
    active = paused(pause, now)
    until = pause.get('until', 0) if active else 0
    profile = active_profile(now)
    tz = schedule_zone(c)
    date = dt.datetime.fromtimestamp(now, tz).date()

    def hm(stamp):
        return dt.datetime.fromtimestamp(stamp, tz).strftime('%H:%M')

    profile_until = profile_until_text = None
    if profile and profile['key'] == 'hold':
        profile_until = profile_until_text = (tr('until you let go') if profile['until'] == -1
                                              else tr('until %1', until_clock(profile['until'], tz, now)))
    elif profile:
        profile_until_text = tr('until %1', hm(profile['until']))

    effective = dated_schedule(c, date)
    clock = dt.datetime.fromtimestamp(now, tz)  # what the labels under the curve mean, also when the clocks change
    midnight = dt.datetime.combine(date, dt.time(), tzinfo=tz)
    # Every 5 minutes, so a 5-minute fade looks like one; the day's events are worked out once, at noon, for all
    # points (IMP-03: 700 calendar reads per call before).
    events = schedule_events(c, (midnight + dt.timedelta(hours=12)).timestamp())

    def sample(step):
        # The hour that comes twice in autumn: during its second pass the curve, and the preview started from
        # now, follow that pass (F-308). In spring the hour that does not exist reads as the one after it.
        wall = midnight + dt.timedelta(minutes=5 * step)
        return round(schedule_temperature(c, wall.replace(fold=clock.fold).timestamp(), events))
    curve = [sample(step) for step in range(289)]
    sun = None
    if c['location']:
        location_tz = ZoneInfo(c['location']['timezone'])
        local_date = dt.datetime.fromtimestamp(now, location_tz).date()
        # solar.day() makes a missing calendar itself; the next year's is made when the settings are saved.
        raw = solar.day(STATE, c['location'], local_date)
        sun = {key: dt.datetime.fromtimestamp(raw[key], location_tz).strftime('%H:%M') if raw.get(key) is not None else None
               for key in ('sunrise', 'sunset', 'dawn', 'dusk')}
    try:
        evening_next, evening_tomorrow = next_evening(now, c), tomorrow_evening(now, c)
        sunset_next, sunset_tomorrow = hm(evening_next), hm(evening_tomorrow)
        next_is_today = evening_next < evening_tomorrow
    except ValueError:
        sunset_next, sunset_tomorrow, next_is_today = None, None, False
    # Only a time that is a real number and a message are passed on: one of 1e400 (infinity) or NaN went out as
    # Infinity or NaN, which the panel cannot read, and the whole panel stayed empty (external review of 2.1, F-012).
    # A whole number too big for a float makes isfinite raise (CodeRabbit on the fix); it is no time either. Nor is
    # one before 1970 or past what the panel's Date holds (8.64e15 ms): the note then read "Last found ." with no
    # time (independent grading of 2.1).
    raw = read_json(STATE / 'locate.json', {})
    found, said = raw.get('time'), raw.get('error')
    try:
        usable = type(found) in (int, float) and math.isfinite(found) and 0 <= found <= LAST_CLOCK_TIME
    except OverflowError:
        usable = False
    located = dict(time=found, error=localize(said) if isinstance(said, str) else None) if usable else {}
    # What the panel shows is in the desktop's language; the values it computes with stay as they are.
    return dict(
        # The damaged pause is named here too: the service says so only from its next round on.
        error=localize(s.get('error') or config_error or (PAUSE_DAMAGED if pause.get('damaged') else None) or dimmer_problem()),
        stopped=bool(s.get('stopped')),
        temperature=s.get('temperature'),
        target=s.get('target'),
        paused=active,
        app=s.get('app'),
        until=until,
        until_text=('' if not active else tr('until you resume') if until == -1 else tr('until %1', until_clock(until, tz, now))),
        remaining=(0 if not active else -1 if until == -1 else max(0, math.ceil(until - now))),
        status=status_text(s | dict(paused=active, until=until, profile=profile and profile['name'],
                                    profile_until=profile_until,
                                    error=s.get('error') or (PAUSE_DAMAGED if pause.get('damaged') else None) or dimmer_problem()), tz),
        profile=profile and dict(key=profile['key'], name=profile['name'], temperature=profile['temperature'],
                                 until=profile['until'], until_text=profile_until_text,
                                 remaining=-1 if profile['until'] == -1 else max(0, math.ceil(profile['until'] - now))),
        hold=HOLD,
        twilight=twilight_minutes(c, effective),
        # The late stage, for the curve's words: its start on the schedule's clock, its colour, the evening colour.
        bedtime=dict(start=c['bedtime_start'], kelvin=late_kelvin(c), evening=c['night'],
                     brightness=c['bedtime_brightness']) if c['bedtime'] else None,
        profiles=[dict(key=key, name=tr(p['name']), temperature=p['temperature'], brightness=p['brightness'])
                  for key, p in PROFILES.items()],
        config=c,
        schedule=dict(morning=hm(effective['sunrise']), evening=hm(effective['sunset']), fallback=effective['fallback']),
        sun=sun,
        # A broken settings file is not a first start: no place is suggested over the user's own (UX K1).
        config_unreadable=config_error is not None,
        config_backup=newest_config_backup(),  # the copy a repair kept, named by the panel
        consent_unknown=saved is None,  # no file is the first start, not this
        suggestion=None if c['location'] or config_error else solar.suggestion(),
        located=located,
        search_history=solar.has_searches(STATE),  # shows "Forget searches" (F-023)
        curve=curve,
        now_minute=round(clock.hour * 60 + clock.minute + clock.second / 60, 1),
        phase=phase(c, now),
        next_sunset=sunset_next,
        next_sunset_today=next_is_today,
        tomorrow_sunset=sunset_tomorrow,
        zone_hint=zone_hint(c, now),
        shortcuts=shortcuts_installed(),
        indicator=indicator_status(),
        screens=screens_info(c, s),
    )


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
    with config_lock():
        saved = read_config()
        before = saved.get('neutral_screens') if isinstance(saved.get('neutral_screens'), list) else []
        chosen = [n for n in before if n != name] + ([name] if choice == 'neutral' else [])
        c = solar_settings(saved | dict(neutral_screens=chosen))
        if chosen != before:
            atomic_json(CONFIG / 'config.json', c)
    if choice == 'follow':
        note = f'{name} follows the schedule'
    else:
        note = f'{name} stays neutral' if ctm.available() else f'{name} stays neutral once python-pywayland is installed'
    return dict(config=c, note=note)


def shortcuts_installed():
    """Whether the optional Super + brightness shortcuts are set up, for the panel's button."""
    import keys
    try:
        return keys.installed()
    except OSError:
        return False


def indicator_status():
    """Omarchy's night-light icon in the bar: shown, hidden or absent (no indicators), for the panel's button."""
    import indicator
    try:
        return indicator.status()
    except OSError:
        return 'absent'


def add_front_app():
    """Add the class of the window in front to the apps that pause Sunshift. From the panel, that is the window used
    last before it opened. Asked only on this click; no title is read."""
    window = (front_info()[0] or '').strip()
    if not window:
        raise ValueError('No app is in front.')
    with config_lock():
        saved = read_config()
        apps = saved.get('pause_apps') if isinstance(saved.get('pause_apps'), list) else []
        known = any(isinstance(a, str) and a.strip().lower() == window.lower() for a in apps)  # keeps the order
        c = solar_settings(saved | dict(pause_apps=apps if known else [*apps, window]))
        atomic_json(CONFIG / 'config.json', c)
    note = f'{window} is already on the list' if known else f'{window} added · true colours while it is in front'
    return dict(config=c, added=window, known=known, note=note)


def remove_app(name):
    """Take one app off the list that pauses Sunshift, under the settings lock, so an app added meanwhile stays."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError('Name the app to remove.')
    with config_lock():
        saved = read_config()
        apps = saved.get('pause_apps') if isinstance(saved.get('pause_apps'), list) else []
        kept = [a for a in apps if not (isinstance(a, str) and a.strip().lower() == name.strip().lower())]
        c = solar_settings(saved | dict(pause_apps=kept))
        if kept != apps:
            atomic_json(CONFIG / 'config.json', c)
    return dict(config=c, removed=name.strip())


def list_apps():
    """Print the apps that pause Sunshift, one window class a line, for the command line."""
    apps = load_config()['pause_apps']
    if not apps:
        print('sunshift: ' + tr('no app pauses Sunshift yet. Add the app in front with: sunshift app add'), file=sys.stderr)
    for app in apps:
        print(app)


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
    off after it (F-302). Without a time (the panel, which waits for its own revokes, and a terminal) nothing is known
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
    # or search under way asks consent_off() right before it sends (Codex re-audit 15.12., F-010).
    with contextlib.suppress(OSError):
        RUNTIME.mkdir(parents=True, exist_ok=True)
        for key in changes:
            (RUNTIME / f'{key}.off').touch()
    with config_lock():
        saved = read_config()  # a dict, or it raises
        atomic_json(CONFIG / 'config.json', saved | changes)
        # Saved as off: the settings say it now. Only here: a switching-on that saves at this moment must not take
        # away the note of a newer revoke still waiting behind it (Codex re-audit 15.12., F-010). What stays is when
        # it was asked for, so a switching-on asked for before it, and run after it, is refused (F-302).
        for key in changes:
            note_revoked(key, when)
            with contextlib.suppress(OSError):
                (RUNTIME / f'{key}.off').unlink(missing_ok=True)
    try:
        return load_config()
    except (ValueError, TypeError):
        return DEFAULT | saved | changes


CHANGED_MEANWHILE = 'Settings changed meanwhile, so Wi-Fi location stays off. Try again.'


def set_config(changes, now=None, asked=None):
    """Merge validated changes into the saved schedule. asked: when the user asked for it (the bar's `set` says so):
    a consent switched on before it was last taken back stays off."""
    if not isinstance(changes, dict) or not changes or not set(changes) <= set(DEFAULT):
        raise ValueError('Unknown setting.')
    if set(changes) <= set(CONSENTS) and all(value is False for value in changes.values()):
        return revoke(changes, asked)
    grants = [key for key in CONSENTS if changes.get(key) is True]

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
    with config_lock():
        saved = read_config()
        guard_grants()
        if looked_up and config_stamp() != stamp:
            # Settings saved during the Wi-Fi lookup (another window or terminal): a place chosen or Wi-Fi location
            # switched off then is newer and stays; Wi-Fi location is never switched on against it (Codex on 1.9.2, F-003).
            raise ValueError(CHANGED_MEANWHILE)
        try:
            before = load_config()  # the schedule an older pause or hold was saved under
        except (ValueError, TypeError, OSError):
            before = None
        seen = active_profile(time.time())  # the profile the slider moved in: only that one lets go
        with checked_settings(saved | changes) as c:
            atomic_json(CONFIG / 'config.json', c)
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


def newest_config_backup():
    """The name of the newest settings file a repair set aside (config.json.broken-<time>), or None."""
    try:
        names = [p.name for p in CONFIG.glob('config.json.broken-*') if p.is_file()]
    except OSError:
        return None
    return max(names, default=None)


def repair_config(now=None):
    """The panel's Repair button (FEAT-202): a settings file that cannot be used is kept as a copy beside it
    (config.json.broken-<time>, never over an older one) and the defaults are saved in its place, so Sunshift starts
    over. Both consents (Wi-Fi location, OpenStreetMap) are off then, as in the defaults. A file that is fine is left
    alone, and whatever goes wrong changes nothing."""
    path = CONFIG / 'config.json'
    try:
        with config_lock():
            try:
                validate(read_config())
            except (ValueError, TypeError, ArithmeticError):
                pass
            else:
                raise ValueError('The settings file is fine, so nothing was changed.')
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
                atomic_json(path, DEFAULT)
            except BaseException:
                with contextlib.suppress(OSError):
                    backup.unlink()  # the file is as it was, so no copy of it is left lying about
                raise
    except OSError as error:
        raise ValueError(f'Cannot repair the settings file ({getattr(error, "strerror", None) or error}). '
                         'Nothing was changed.') from None
    return dict(backup=backup.name,
                note=f'Your old settings were kept as {backup.name}. Sunshift starts over with the default settings; '
                     'Wi-Fi location and OpenStreetMap are off.')


# The last second a JavaScript Date can show (8.64e15 milliseconds after 1970), and so the panel.
LAST_CLOCK_TIME = 8.64e12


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
    """The background lookup was held back only because fixed times were chosen: nothing failed, nothing is noted."""


def wifi_location(build=False, allowed=None, found=True, resting=None):
    """Look the place up via Wi-Fi and note when, so the panel can say so. found=False: the caller notes a place
    that was found itself, once it has taken it over (relocate). The lookup takes up to 20 seconds: when
    uninstall.sh took the state folder away meanwhile, nothing is written and the caller saves nothing either, or the
    place just found would bring the removed folders back (Neon on 1.9.2, F-002). resting: says whether a lookup held
    back by allowed only rests (Wi-Fi location still on); then Resting is raised and no failure noted."""
    STATE.mkdir(parents=True, exist_ok=True)
    try:
        location = solar.locate_wifi(build=build, allowed=allowed)
    except ValueError as error:
        if resting is not None and str(error) == solar.WIFI_OFF and resting():
            raise Resting from None
        if STATE.is_dir():
            atomic_json(STATE / 'locate.json', dict(time=time.time(), error=str(error)))
        raise
    if not STATE.is_dir():
        raise ValueError(REMOVED)
    if found:
        atomic_json(STATE / 'locate.json', dict(time=time.time(), error=None))
    return location


def relocate():
    """Background refresh while Wi-Fi location is on and sun times are chosen; exits non-zero so the daemon retries
    sooner."""
    try:
        if not wifi_wanted(load_config()):
            return
        # In the background: this one may build the index of the place list. The consent is asked again right before
        # the request leaves, so a switch turned off while the networks are listed stops it (release audit 14.12., A04).
        # Noted as found only once the place is taken over: ended while it waits for the settings (the bar restarts),
        # the lookup has not counted, and the next start asks again instead of waiting 12 hours (Codex re-audit 15.12.).
        # Held back only because fixed times were chosen meanwhile (the switch is still on): it ends quietly, noted
        # neither as a failure nor as found, so sun times chosen again bring a lookup at once (final review of 2.1).
        location = wifi_location(build=True, allowed=relocate_allowed, found=False, resting=wifi_allowed)
        try:
            with config_lock():
                before = c = load_config()
                if not wifi_wanted(c):
                    return  # fixed times chosen or the switch turned off meanwhile: not taken over, so not found
                if c['location'] != location:
                    with checked_settings(c | dict(location=location)) as c:
                        atomic_json(CONFIG / 'config.json', c)
                    profile_follows_morning(time.time(), c, before)
                    pause_follows_schedule(time.time(), c, before)
            if STATE.is_dir():
                atomic_json(STATE / 'locate.json', dict(time=time.time(), error=None))
        except (ValueError, TypeError, OSError) as error:
            # Found, but not taken over (the sun times there do not fit the settings, the file could not be written):
            # noted as a lookup that failed, so the next one follows in 15 minutes also after the bar restarted, not
            # in 12 hours (Codex release review 15.12., F-007).
            if STATE.is_dir():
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
        if neutral:
            try:
                ipc('identity')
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


def main():
    parser = argparse.ArgumentParser(prog='sunshift', description=__doc__)
    parser.add_argument('command', nargs='?', default='open', choices=['open', 'daemon', 'status', 'pause', 'resume', 'toggle', 'extend', 'evening', 'tomorrow', 'panel', 'set', 'locate', 'relocate', 'quit', 'brightness', 'profile', 'hold', 'app', 'keys', 'indicator', 'nightlight', 'preview', 'warmer', 'cooler', 'screen', 'screens', 'repair'])
    parser.add_argument('value', nargs='?', help='set: JSON object of settings · locate: city or postal code · brightness: up, down or key (the plain brightness-up key) · profile: ' + ', '.join([*PROFILES, 'off']) + ' · hold: a colour in Kelvin (1000-6500), off, extend, or colour <Kelvin> for the hold in use · app: add (the app in front pauses Sunshift), list or remove · keys: add, remove or status (the optional Super + brightness shortcuts) · indicator: hide, show or status (the night-light icon of Omarchy in the bar) · nightlight: refresh (said by the bar when the night-light key of Omarchy was used) · screen: the name of a screen (see screens) · pause, extend: minutes, as with --minutes · preview: a colour in Kelvin (1000-6500) to show for ten seconds, or off · warmer, cooler: how many 100 K steps, 1 if not given (by day for a colour held until the evening, else for the evening colour)')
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
    parser.add_argument('--asked', type=float, help='preview, warmer, cooler: when the slider or wheel moved (seconds since 1970); the preview is left out when a pause or profile came after it · set: when it was asked for; a permission taken back after that stays off')
    parser.add_argument('--version', action='version', version=f'Sunshift {solar.APP_VERSION}')
    args = parser.parse_args()

    def refuse(text):
        parser.error(localize(text))

    timed = args.command in ('pause', 'extend')
    if args.command in PAUSE_COMMANDS and args.value is not None:
        # Passed over in silence before: 'sunshift pause 30' paused for an hour (D-2).
        if not timed or args.name is not None or args.minutes is not None or not re.fullmatch(r'[0-9]{1,9}', args.value):
            refuse(f'Use: sunshift {args.command} [minutes], a whole number' if timed else f'{args.command} takes no value')
        args.minutes = int(args.value)
    if args.command == 'panel':
        answer(panel_data)
    elif args.command == 'set':
        answer(lambda: set_answer(json.loads(args.value or 'null'), asked=args.asked))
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
            answer(lambda: dict(results=solar.suggest_locations(args.value or ''), live=True))
        else:
            def search():
                results, online = solar.find_locations(args.value or '', STATE, online=args.online, osm=not args.no_osm and osm_search(),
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
            pause_action(args.command, 60 if args.minutes is None else args.minutes)
        except (ValueError, OSError) as error:  # a full disk is a message too, as for a profile
            raise SystemExit(said(error)) from None
    elif args.command == 'app':
        if args.value == 'add' and args.name is None:
            answer(add_front_app)
        elif args.value == 'remove' and args.name is not None:
            answer(lambda: remove_app(args.name))
        elif args.value == 'list' and args.name is None:
            try:
                list_apps()
            except (ValueError, OSError) as error:
                raise SystemExit(said(error)) from None
        else:
            refuse('Use: sunshift app add, sunshift app list, or: sunshift app remove <window class>')
    elif args.command == 'profile':
        try:
            profile_action(args.value or '')
        except (ValueError, OSError) as error:
            raise SystemExit(said(error)) from None
    elif args.command == 'hold':
        try:
            # Options that do not fit are refused, as with a pause, not passed over (review 04.12., F-007).
            if args.value == 'off' and args.name is None and args.minutes is None and args.until is None:
                hold_action(None)
            elif args.value == 'extend' and args.name is None and args.until is None:
                hold_extend(60 if args.minutes is None else args.minutes)
            elif (args.value == 'colour' and args.name and re.fullmatch(r'[0-9]{1,5}', args.name)
                  and args.minutes is None and args.until is None):
                hold_colour(int(args.name))
            elif (args.value and args.name is None and re.fullmatch(r'[0-9]{1,5}', args.value)
                  and (args.minutes is None or args.until is None)):
                hold_action(int(args.value), 60 if args.minutes is None else args.minutes, args.until)
            else:
                refuse('Use: sunshift hold <Kelvin> [--minutes N | --until evening|tomorrow], '
                       'sunshift hold extend [--minutes N], sunshift hold colour <Kelvin> or sunshift hold off')
        except (ValueError, OSError) as error:
            raise SystemExit(said(error)) from None
    elif args.command == 'brightness' and args.value == 'key':
        try:
            brightness_key()
        except OSError as error:
            raise SystemExit(said(error)) from None
    elif args.command == 'brightness':
        try:
            step_brightness(args.value)
        except (ValueError, TypeError, OSError) as error:
            raise SystemExit(said(error)) from None
    elif args.command == 'status':
        print(json.dumps(snapshot(), indent=2, ensure_ascii=False))
    elif args.command == 'daemon':
        daemon(resume=args.resume, child=args.child)
    else:
        {'open': open_panel, 'relocate': relocate}[args.command]()


if __name__ == '__main__':
    main()
