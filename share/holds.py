"""Holds, previews, profiles and pauses: what the user asks Sunshift to do for a while, kept in files of the
state folder, and the rules that end it.

Part of the program in sunshift.py, which imports this file once its own names exist and gives them out again:
a name that a test (or another part) may replace is looked up as `S.name` when it is used."""
import contextlib
import datetime as dt
import fcntl
import itertools
import json
import os
from contextlib import contextmanager
import sunshift as S
from sunshift import (
    HOLD, MAX_NIGHT_STEPS, MAX_PAUSE_MINUTES, NOT_RUNNING, PREVIEW, PREVIEW_ENDED, PREVIEW_SECONDS,
    PROFILES, dated_schedule, late_share, open_lock, schedule_temperature, schedule_zone, wall_stamp, wheel_mode
)


def _next_turn(now, config, key, kind):
    """Next start of the user's evening or morning transition, in the system's local timezone."""
    c = S.load_config() if config is None else config
    if c.get('mode') == 'solar':
        return min(stamp for stamp, found, _ in S.schedule_events(c, now) if found == kind and stamp > now)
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
    c = S.load_config() if config is None else config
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
        S.atomic_json(S.STATE / 'profile.json', {})
        return
    try:
        state = _with_day(state, saved, before, config)
        until = planned_evening(config, state.get('day'), saved)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return
    if until <= now:
        S.atomic_json(S.STATE / 'profile.json', {})
    elif until != saved or state != S.read_json(S.STATE / 'profile.json', {}):
        S.atomic_json(S.STATE / 'profile.json', state | dict(until=until))


def hold_action(kelvin, minutes=60, until=None, now=None, wheel=False, asked=None):
    """Hold a colour for some minutes (0: until the user lets go), until the evening starts or until tomorrow's
    evening, the lengths of a pause. None lets go. A held colour takes the place of a quick profile and the other
    way round. wheel: started by the wheel over the bar icon, so the screen shows it at once instead of fading; the
    wheel holds a colour only while nothing is paused, so a pause found here came after it and wins ({}).
    asked: when the user asked for it (the bar says so), for end_preview; so in every function below that has it."""
    now = S.time.time() if now is None else now
    if kelvin is not None:
        hold_kelvin(kelvin)
        if type(minutes) is not int or not 0 <= minutes <= MAX_PAUSE_MINUTES:
            raise ValueError(f'Hold a colour for 0 to {MAX_PAUSE_MINUTES} minutes; 0 holds it until you let go.')
        if until not in (None, 'evening', 'tomorrow'):
            raise ValueError('Hold until evening or tomorrow.')
    with S.config_lock():
        if kelvin is None:
            # Only a hold lets go: a profile chosen meanwhile, while this waited in the panel's queue, stays (F-012).
            if S.read_json(S.STATE / 'profile.json', {}).get('key') == 'hold':
                S.atomic_json(S.STATE / 'profile.json', {})
                S.end_preview(asked)
            return {}
        if until:
            end = (next_evening if until == 'evening' else tomorrow_evening)(now)
            state = dict(key='hold', temperature=kelvin, mode=until, started=now, until=end)
            try:
                day = evening_day(S.load_config(), end)
            except (ValueError, TypeError, OSError):
                day = None
            if day:
                state['day'] = day
        else:
            state = dict(key='hold', temperature=kelvin, started=now, until=-1 if minutes == 0 else now + minutes * 60)
        if wheel:
            state['wheel'] = True
        with _pause_lock():
            pausing = S.paused(read_pause(), S.time.time())
            if wheel and pausing:
                return {}
            save_profile(state)
            if pausing:
                S.atomic_json(S.STATE / 'pause.json', {'until': 0})
        S.end_preview(asked)
    return state


@contextlib.contextmanager
def _pause_lock():
    """The pause's own lock. Only one of pause and hold runs at a time (the user's choice, 24.12.), so what starts one,
    ends the other or turns one into the other holds the settings lock and in it this one, from the look at both files
    until both are written: two commands at the same moment end neither both nor a pause just extended (external
    review of 2.4, F-001, F-002, F-006)."""
    with open_lock(S.STATE / 'pause.lock') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _kept_end(state, now):
    """The end of a running pause or hold, as the other one takes it over: the evening it was set for goes along."""
    kept = dict(until=state['until'], started=now)
    if state.get('mode') in ('evening', 'tomorrow'):
        kept['mode'] = state['mode']
        if isinstance(state.get('day'), str):
            kept['day'] = state['day']
    return kept


def _end_hold(now):
    """Beside a pause no colour is held: it is let go, under both locks. The pause is saved and rules by then, so a file
    that cannot be written does not fail it; the daemon's next round tries again (end_expired). A
    damaged file holds nothing and stays as it is, for save_profile to set aside."""
    with contextlib.suppress(OSError):
        if (S.active_profile(now) or {}).get('key') == 'hold':
            S.atomic_json(S.STATE / 'profile.json', {})


def hold_pause(now=None, asked=None):
    """The held colour becomes a pause with the same end: the panel's slider moved to its right end."""
    now = S.time.time() if now is None else now
    with S.config_lock():
        hold = S.active_profile(now)
        if not hold or hold['key'] != 'hold':
            raise ValueError('Hold a colour first.')
        with _pause_lock():
            state = _kept_end(hold, now)
            S.atomic_json(S.STATE / 'pause.json', state)
            _end_hold(now)
        S.end_preview(asked)
    return state


def _change_hold(now, change, asked=None):
    """Under the settings lock: the hold in use with the change made to it."""
    hold = S.active_profile(now)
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
    S.atomic_json(S.STATE / 'profile.json', state)
    S.end_preview(asked)
    return state


def hold_extend(minutes, now=None, asked=None):
    """Like extending a pause: a held colour with an end lasts some minutes longer, from then on to a fixed time."""
    now = S.time.time() if now is None else now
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
    with S.config_lock():
        return _change_hold(now, extend, asked)


def hold_colour(kelvin, now=None, wheel=False, asked=None):
    """Another colour for the hold in use, which ends when it would have ended. A running pause becomes a hold of that
    colour, with the pause's end; not by the wheel, over which a pause wins, as in hold_action ({})."""
    hold_kelvin(kelvin)
    now = S.time.time() if now is None else now
    with S.config_lock():
        with _pause_lock():
            pause = read_pause()
            pausing = S.paused(pause, now)
            if pausing and wheel:
                return {}
            if pausing:
                state = dict(key='hold', temperature=kelvin) | _kept_end(pause, now)
                save_profile(state)
                S.atomic_json(S.STATE / 'pause.json', {'until': 0})
        if not pausing:
            return _change_hold(now, lambda state: state | dict(temperature=kelvin), asked)
        S.end_preview(asked)
        return state


def preview_kelvin(value):
    """A colour to preview: any whole Kelvin within the sliders' range."""
    if type(value) is not int or not HOLD['minimum'] <= value <= HOLD['maximum']:
        raise ValueError(f"Preview a colour between {HOLD['minimum']} and {HOLD['maximum']} K.")
    return value


def sunshift_runs(state=None):
    """Whether the daemon runs, as its status says."""
    state = S.snapshot() if state is None else state
    return not state.get('stopped') and state.get('error') != NOT_RUNNING


@contextmanager
def preview_lock():
    """Held while a preview starts or ends, so a pause between the check and the write cannot be overtaken."""
    S.RUNTIME.mkdir(parents=True, exist_ok=True)
    with open_lock(S.RUNTIME / 'preview.lock') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def end_preview(asked=None):
    """A preview ends at once: the user paused, chose a profile or a hold, quit, or the daemon started anew. The time
    is noted, so a preview asked for before it, still on its way (a slow start, one waiting in the bar), does not
    come back over the pause (release audit 14.12., A08). asked: when the user let the slider go or gave the command, which
    may have waited behind another (the bar says so); that time is noted then, so a colour shown right after it, before
    this ran, still shows, and one that shows already and was asked for later (from a terminal, the slider taken again)
    stays (review of 2.5, F-006). A later end stays noted."""
    with preview_lock():
        now = S.time.time()
        known = type(asked) in (int, float) and 0 < asked < now
        at = asked if known else now
        shown = S.read_json(S.RUNTIME / PREVIEW, {}).get('asked')
        if not (known and type(shown) in (int, float) and at < shown <= now):
            (S.RUNTIME / PREVIEW).unlink(missing_ok=True)
        ended = S.read_json(S.RUNTIME / PREVIEW_ENDED, {}).get('at')
        if type(ended) in (int, float) and at < ended <= now:
            at = ended
        S.atomic_json(S.RUNTIME / PREVIEW_ENDED, dict(at=at))


def preview_action(kelvin, now=None, asked=None):
    """Show a colour for PREVIEW_SECONDS, then what the schedule says again; each call starts the time anew, so a
    slider nobody lets go shows its colour until ten seconds after it last moved. 'off' ends it. Over everything that was there
    before: the schedule, a pause, a profile or a hold. What the user does next (a pause, a profile, a hold, Quit)
    ends it. asked: when the user moved the slider (the bar says so); a preview asked for before the last end comes
    too late and is left out, with the answer {'late': True}. One asked for after it shows as always."""
    now = S.time.time() if now is None else now
    if kelvin == 'off':
        S.end_preview(asked)
        return {}
    preview_kelvin(kelvin)
    if not S.sunshift_runs():
        raise ValueError('Sunshift is not running, so there is no screen colour to preview.')
    with preview_lock():
        clock = S.time.time()
        ended = S.read_json(S.RUNTIME / PREVIEW_ENDED, {}).get('at')
        # An end noted in the future is a wall clock set back since: it no longer says what came first.
        if type(asked) in (int, float) and type(ended) in (int, float) and asked < ended <= clock + 1:
            return dict(late=True)
        state = dict(temperature=kelvin, until=now + PREVIEW_SECONDS)
        known = type(asked) in (int, float) and 0 < asked < clock
        S.atomic_json(S.RUNTIME / PREVIEW, state | dict(asked=asked if known else clock))
    return state


def active_preview(now):
    """The colour previewed now, or None. One that would end later than a fresh preview could (a wall clock set back)
    counts as over."""
    state = S.read_json(S.RUNTIME / PREVIEW, {})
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
        asked = S.time.time()  # the wall clock, as the end of a preview is noted by it
    now = S.time.time() if now is None else now
    state = S.snapshot()
    shown, scheduled = S.sunshift_runs(state), False
    if shown:
        c = S.load_config()  # a broken file is reported, not overwritten
        app = state.get('app') if isinstance(state.get('app'), str) else None
        timed, profile = S.paused(read_pause(c), now), S.active_profile(now)
        if wheel_mode(c, now, timed, app, profile) == 'hold':
            return wheel_hold(steps, c, now, asked)
        scheduled = not (timed or app or profile)

    def save(read):
        c = S.load_config()
        night = max(HOLD['minimum'], min(c['day'], c['night'] - steps * HOLD['step']))
        if night != c['night']:
            c = c | dict(night=night)
            S.atomic_json(S.CONFIG / 'config.json', c, read)
        return c, night
    c, night = S.change_config(save)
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


def wheel_hold(steps, c, now, asked=None):
    """By day: hold the colour the wheel chose until the evening starts, or let go once it is back at the day colour.
    A hold already running (from the wheel or the panel) only changes its colour; its end stays."""
    hold = S.active_profile(now)
    held = hold['temperature'] if hold and hold['key'] == 'hold' else None
    kelvin = wheel_step(c['day'] if held is None else held, steps)
    if kelvin >= c['day']:
        if held is not None:
            hold_action(None, asked=asked)
        return dict(step='day', kelvin=c['day'], night=c['night'], preview=False, config=c, note='Back to your schedule')
    if held is not None:
        try:
            state = S.hold_colour(kelvin, now, wheel=True, asked=asked)
        except ValueError:  # let go meanwhile: a new one
            held, state = None, None
    if held is None:
        state = hold_action(kelvin, until='evening', now=now, wheel=True, asked=asked)
    if not state:  # a pause began after the wheel was turned
        return dict(step='day', kelvin=c['day'], night=c['night'], preview=False, config=c, note='Paused')
    note = f'Holding {kelvin} K until the evening' if state.get('mode') == 'evening' else f'Holding {kelvin} K'
    return dict(step='hold', kelvin=kelvin, until=state.get('until'), night=c['night'], preview=False, config=c, note=note)


def active_profile(now):
    """The quick profile or held colour in use now, with its key, or None. A damaged file (a key that is no profile's
    name) counts as none: the daemon and the panel stay usable, and profile_problem() names it (release audit 14.12.,
    A12)."""
    return active_profile_of(S.read_json(S.STATE / 'profile.json', {}), now)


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
                   'the damaged file is kept as profile.json.broken-<time>.')


def profile_problem():
    """What is wrong with the saved profile, or None: a file that is no JSON object, whose key names no profile, or
    whose fields nothing can use (a held colour without its Kelvin, an end that is no number: opencode review 15.12.,
    F-205). No file and an empty one ({}: no profile) are fine, and so is one whose end is readable and over, whatever
    else it holds: nothing is lost with it."""
    path = S.STATE / 'profile.json'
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
    if until != -1 and until <= S.time.time():
        return None
    # Still in use by its end: then it must be one active_profile() can use, at a time before that end.
    return None if active_profile_of(state, until - 1 if until != -1 else S.time.time()) else PROFILE_DAMAGED


def set_profile_aside():
    """The damaged profile file, renamed to profile.json.broken-<date>-<time> (a counter after it if that name is taken):
    a copy that is there is never replaced, so a second damaged file does not cost the first."""
    stamp = S.time.strftime('%Y%m%d-%H%M%S', S.time.localtime(S.time.time()))
    path = S.STATE / 'profile.json'
    for number in itertools.count(1):
        candidate = S.STATE / (f'profile.json.broken-{stamp}' + ('' if number == 1 else f'-{number}'))
        try:
            os.link(path, candidate)  # fails when the name is taken: nothing is overwritten
        except FileExistsError:
            continue
        except OSError:
            # A file system without hard links (FAT, some network shares): claim the free name exclusively (a name
            # that appears at any moment is never taken over), copy the bytes into it, then remove the original.
            try:
                fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, os.stat(path).st_mode & 0o777)
            except FileExistsError:
                continue
            try:
                with os.fdopen(fd, 'wb') as out:
                    out.write(path.read_bytes())
                    out.flush()
                    os.fsync(out.fileno())
            except BaseException:  # a copy that fails half way is removed again, the original stays
                with contextlib.suppress(OSError):
                    os.unlink(candidate)
                raise
            path.unlink()
            return
        path.unlink()  # the write that follows syncs the folder
        return


def save_profile(state):
    """A new profile state, written over the old file; a damaged one is kept beside it first, not lost without a
    trace (release audit 14.12., A12), each under a name of its own."""
    if profile_problem():
        with contextlib.suppress(OSError):
            set_profile_aside()
    S.atomic_json(S.STATE / 'profile.json', state)


def end_profile_brightness(now, seen=None):
    """Turning the screen up during a profile with its own brightness (Candlelight, Late night) ends only that
    brightness: the colour stays until the morning, the slider rules the brightness again. With seen, only that
    profile lets go: one chosen meanwhile keeps its own. Under the settings lock, like choosing a profile.
    Returns the brightness that ended, or None."""
    with S.config_lock():
        profile = S.active_profile(now)
        if not profile or profile['brightness'] is None:
            return None
        # One choice: the same profile and start. Its end may have moved with the morning meanwhile.
        same = ('key', 'started') if seen and seen['started'] is not None else ('key', 'until', 'started')
        if seen and [seen[k] for k in same] != [profile[k] for k in same]:
            return None
        state = S.read_json(S.STATE / 'profile.json', {})
        S.atomic_json(S.STATE / 'profile.json', dict(key=profile['key'], until=profile['until'], started=profile['started'],
                                                  slider=True) | {k: state[k] for k in ('day',) if k in state})
        return profile['brightness']


def pause_follows_schedule(now, config, before=None):
    """Under the settings lock, after the schedule changed: a pause until an evening keeps the new time of that evening,
    so it does not end at the old one; one that has ended stays over (review 05.12., F-001)."""
    S.STATE.mkdir(parents=True, exist_ok=True)
    with open_lock(S.STATE / 'pause.lock') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = S.read_json(S.STATE / 'pause.json', {})
        saved = state.get('until')
        if state.get('mode') not in ('evening', 'tomorrow') or not end_stamp(saved) or saved <= now:
            return  # also a damaged end: it is not given a new one, the file stays as it is (F-306)
        try:
            changed = _with_day(state, saved, before, config)
            until = planned_evening(config, changed.get('day'), saved)
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            return
        if until is not None and (until != saved or changed != state):
            S.atomic_json(S.STATE / 'pause.json', changed | dict(until=until))


def profile_follows_morning(now, config, before=None, moved=False):
    """Under the settings lock, after the schedule changed: a running profile ends at the same morning under the new
    schedule, or now if that one has passed. A profile already over stays over. The same morning is the first one on
    the old end's day: a morning moved before the profile's start ends it, not a day later. Where the old schedule
    names the day the old end is the morning of, it is that day's morning. moved: this computer's clock is another
    one now (follow_zone), so the old end tells its day no longer and the day saved with the profile is taken, as a
    hold's is: 07:00 on the 16th is the evening of the 15th on a clock far west, and read as the morning of the 15th
    the profile ended there in the afternoon (review of zeitplan-1)."""
    state = S.read_json(S.STATE / 'profile.json', {})
    if state.get('key') == 'hold':
        hold_follows_schedule(state, now, config, before)
        return
    profile = S.active_profile(now)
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
            until = S.next_morning(dt.datetime.combine(day, dt.time(), tzinfo=zone).timestamp() - 1, config)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return
    if until == profile['until']:
        return
    if until <= now:
        S.atomic_json(S.STATE / 'profile.json', {})
        return
    S.atomic_json(S.STATE / 'profile.json', profile_state(profile, config, until))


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
        with S.config_lock():
            c = S.load_config()
            profile_follows_morning(now, c, c, moved=True)
    except (ValueError, OSError):
        pass


def profile_action(key, now=None, asked=None):
    """Use a quick profile until the next morning, or end it with 'off'. The schedule is not changed."""
    if key != 'off' and key not in PROFILES:
        raise ValueError(f"Use: sunshift profile {'|'.join([*PROFILES, 'off'])}")
    now = S.time.time() if now is None else now
    with S.config_lock():  # the morning is read under the lock, so one saved meanwhile is not missed
        state = {}
        if key != 'off':
            c = S.load_config()
            # Its brightness is its own again, whatever the slider did in the profile before.
            state = profile_state(PROFILES[key] | dict(key=key, until=S.next_morning(now, c), started=now), c)
        save_profile(state)
        S.end_preview(asked)
    return state


# Names what is within reach: an ignored pause counts as none, so the panel shows no Resume, only the ways to pause.
PAUSE_DAMAGED = 'pause.json has an invalid end and is ignored. A new pause replaces it, and so does the command "omarchy-shell passport0819.sunshift resume".'


def read_pause(config=None):
    """The saved pause. One whose end no clock can show (milliseconds, infinity, a text, a negative number) is
    treated like a damaged profile (F-018): ignored and named (damaged), so the schedule goes on, and the file is kept
    until a pause command replaces it. Counted as a pause, it kept the screen neutral for good and the panel failed
    on its clock time (F-306)."""
    state = S.read_json(S.STATE / 'pause.json', {})
    until = state.get('until')
    if 'until' in state and not (end_stamp(until) and (until == -1 or until >= 0)):
        return {} if state.get('ended') is True else dict(damaged=True)
    if state.get('mode') not in ('evening', 'tomorrow'):
        return state
    if type(state.get('until')) not in (int, float) or state['until'] <= S.time.time():
        return state  # over is over: a later evening does not bring it back (review 05.12., F-001)
    try:
        # Follows schedule changes; the time saved at pause start stays if that fails. The evening of the day it was
        # for, like a hold: from the pause's start an evening moved before it meant the next day (F-014).
        until = planned_evening(S.load_config() if config is None else config, state.get('day'), state['until'])
        if until is not None:
            state['until'] = until
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        pass
    return state


def end_expired(now):
    """A pause, profile or held colour whose end has passed is written down as over, so a clock set back afterwards
    (by hand, or by a time service after a suspend) does not bring it back: only its end time was saved (Astra on 2.0,
    open risks). Each under the lock its own commands take, so a new pause or profile chosen meanwhile stays.
    A colour held beside a running pause is let go: 2.3 kept both, and a write that failed can leave both (external
    review of 2.4, F-001, F-007)."""
    try:
        if (S.active_profile(now) or {}).get('key') == 'hold' and S.paused(read_pause(), now):
            with S.config_lock(), _pause_lock():
                later = max(now, S.time.time())  # it may have waited: a hold begun after the pause's end stays
                if S.paused(read_pause(), later):
                    _end_hold(later)
        with open_lock(S.STATE / 'pause.lock') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = read_pause()
            until = state.get('until')
            if type(until) in (int, float) and until not in (0, -1) and until <= now and state.get('ended') is not True:
                S.atomic_json(S.STATE / 'pause.json', S.read_json(S.STATE / 'pause.json', {}) | {'ended': True})
        with S.config_lock():
            state = S.read_json(S.STATE / 'profile.json', {})
            until = state.get('until')
            if isinstance(state.get('key'), str) and type(until) in (int, float) and until != -1 and until <= now:
                S.atomic_json(S.STATE / 'profile.json', {})
    except OSError:
        pass  # a full disk keeps the old file: the next round tries again


PAUSE_COMMANDS = ('pause', 'resume', 'toggle', 'extend', 'evening', 'tomorrow')


def pause_action(action, duration=60, asked=None):
    """The one check of the minutes, for the command line too."""
    too_long = f'A pause can last at most {MAX_PAUSE_MINUTES // 1440} days. Use 0 minutes for until you resume.'
    if duration > MAX_PAUSE_MINUTES:
        raise ValueError(too_long)
    if duration < 0:
        raise ValueError('Minutes cannot be negative. Use 0 minutes for until you resume.')
    S.STATE.mkdir(parents=True, exist_ok=True)
    # Serialize panel and shortcut changes so rapid extensions are not lost. The settings lock first, as a pause ends a
    # held colour. It can be held for a moment while a new place is worked out; the daemon waits for it too then, so
    # the pause would not show earlier without it.
    with S.config_lock(), _pause_lock():
        current = read_pause()
        now = S.time.time()
        active = S.paused(current, now)
        shown = active
        if action == 'toggle' and not active:
            # A pause for an app or a full-screen window shows as a pause too, and the icon offers "resume" then: the
            # toggle starts no hour of its own under it, which would keep the screen neutral after the app has gone
            # (zustand-1). As the daemon says it; a status left by one that is gone names no pause.
            state = S.snapshot()
            shown = S.sunshift_runs(state) and state.get('paused') is True and isinstance(state.get('app'), str)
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
                day = evening_day(S.load_config(), until)
            except (ValueError, TypeError, OSError):
                day = None
            if day:
                state['day'] = day
        S.atomic_json(S.STATE / 'pause.json', state)
        if until or active:  # resume with nothing paused leaves a held colour alone
            _end_hold(now)
        # The pause is saved and counts: a preview that cannot be ended (a runtime folder that cannot be written)
        # does not make the command a failed one. That preview then runs out by itself within its ten seconds.
        with contextlib.suppress(OSError):
            S.end_preview(asked)
