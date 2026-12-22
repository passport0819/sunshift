"""What the panel and the bar icon read: the status text, the panel's one JSON object, the apps list.

Part of the program in sunshift.py, which imports this file once its own names exist and gives them out again:
a name that a test (or another part) may replace is looked up as `S.name` when it is used."""
import datetime as dt
import math
import shutil
import solar
import sys
from i18n import localize, tr
from zoneinfo import ZoneInfo
import sunshift as S
from sunshift import (
    CONSENTS, DEFAULT, HOLD, LAST_CLOCK_TIME, PROFILES, dated_schedule, dimmer_problem,
    config_reset, late_kelvin, newest_config_backup, schedule_temperature, schedule_zone, solar_settings, validate
)
from holds import PAUSE_DAMAGED, next_evening, read_pause, tomorrow_evening
from screens import screens_info


WEEKDAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')


def until_clock(until, tz=None, now=None):
    """'18:34' today, 'tomorrow 18:34', or 'Tue 18:34' further ahead (in the desktop's language); on the schedule's
    clock (tz), like the other times in the panel (review F-004). Seen from now, the moment the panel's other values
    were taken at, so a reading across midnight does not mix two days (Carbon on 1.9.2, F-008)."""
    when = dt.datetime.fromtimestamp(until, tz)
    days = (when.date() - dt.datetime.fromtimestamp(S.time.time() if now is None else now, tz).date()).days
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
    now = S.time.time()
    s = S.snapshot()
    try:
        saved = S.read_config()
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
    active = S.paused(pause, now)
    until = pause.get('until', 0) if active else 0
    profile = S.active_profile(now)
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
    events = S.schedule_events(c, (midnight + dt.timedelta(hours=12)).timestamp())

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
        raw = solar.day(S.STATE, c['location'], local_date)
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
    raw = S.read_json(S.STATE / 'locate.json', {})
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
        config_reset=config_reset(),  # what that repair reset to the default, in the panel's words
        consent_unknown=saved is None,  # no file is the first start, not this
        suggestion=None if c['location'] or config_error else solar.suggestion(),
        located=located,
        search_history=solar.has_searches(S.STATE),  # shows "Forget searches" (F-023)
        curve=curve,
        now_minute=round(clock.hour * 60 + clock.minute + clock.second / 60, 1),
        phase=S.phase(c, now),
        next_sunset=sunset_next,
        next_sunset_today=next_is_today,
        tomorrow_sunset=sunset_tomorrow,
        zone_hint=zone_hint(c, now),
        laptop=bool(S.backlight()) and shutil.which('brightnessctl') is not None,  # a screen of its own that can be set
        shortcuts=shortcuts_installed(),
        indicator=indicator_status(),
        screens=screens_info(c, s),
    )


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
    window = (S.front_info()[0] or '').strip()
    if not window:
        raise ValueError('No app is in front.')

    def save(read):
        saved = S.read_config()
        apps = saved.get('pause_apps') if isinstance(saved.get('pause_apps'), list) else []
        known = any(isinstance(a, str) and a.strip().lower() == window.lower() for a in apps)  # keeps the order
        c = solar_settings(saved | dict(pause_apps=apps if known else [*apps, window]))
        S.atomic_json(S.CONFIG / 'config.json', c, read)
        return c, known
    c, known = S.change_config(save)
    note = f'{window} is already on the list' if known else f'{window} added · true colours while it is in front'
    return dict(config=c, added=window, known=known, note=note)


def remove_app(name):
    """Take one app off the list that pauses Sunshift, under the settings lock, so an app added meanwhile stays."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError('Name the app to remove.')

    def save(read):
        saved = S.read_config()
        apps = saved.get('pause_apps') if isinstance(saved.get('pause_apps'), list) else []
        kept = [a for a in apps if not (isinstance(a, str) and a.strip().lower() == name.strip().lower())]
        c = solar_settings(saved | dict(pause_apps=kept))
        if kept != apps:
            S.atomic_json(S.CONFIG / 'config.json', c, read)
        return c
    return dict(config=S.change_config(save), removed=name.strip())


def list_apps():
    """Print the apps that pause Sunshift, one window class a line, for the command line."""
    apps = S.load_config()['pause_apps']
    if not apps:
        print('sunshift: ' + tr('no app pauses Sunshift yet. Add the app in front with: sunshift app add'), file=sys.stderr)
    for app in apps:
        print(app)
