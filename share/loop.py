"""The daemon's loop: one round after the other, until it is told to end or a new version is on disk.

Part of the program in sunshift.py, which imports this file once its own names exist and gives them out again:
a name that a test (or another part) may replace is looked up as `S.name` when it is used."""
import contextlib
import datetime as dt
import fcntl
import json
import math
import os
import shutil
import signal
import sys
from pathlib import Path
import sunshift as S
from sunshift import (
    BrokenSettings, HOLD_GLIDE, HYPRSUNSET_SILENT, LOCKED, NOT_NEUTRAL, NO_HYPRSUNSET, PREVIEW,
    QUIT, REASSERT_EVERY, RELOCATE_EVERY, RELOCATE_RETRY, REVIVE_QUICKLY, SETTLE, TOGGLE_REQUEST, UNDIM_REQUEST,
    UPDATED, WAKE_SENDS, WOKE_AFTER, backlight, brightness_rule, chosen_values, dimmer_problem, fade_speed, fullscreen_app,
    late_share, load_dips, note_late_brightness, open_lock, pausing_app, ramp, read_dimmer, save_dips,
    schedule_gamma, schedule_zone, target_temperature, transition_state, turned_up, undim, wheel_mode, wifi_due,
    wifi_wanted
)
from holds import (
    PAUSE_DAMAGED, active_preview, end_expired, end_profile_brightness, follow_zone, profile_problem,
    read_pause
)
import laptop
from desktop import (
    LOOK_AGAIN, Watch, after_profile_time, backlight_files, close_fd, code_version,
    forget_old_searches, hyprsunset_answers, key_pressed, next_wait, pidfd, profile_wait, quit_marked,
    read_profile_times, schedule_wait, screen_gamma, screen_temperature, start_hyprsunset, stop_process,
    watched_names
)
from screens import EachScreen


def daemon(resume=False, child=False):
    """The schedule, kept by one process. Ends with 0 when it was asked to (SIGTERM, Quit; SIGUSR1 leaves the colours
    on the screens for the next process), with LOCKED when another
    Sunshift already runs, with QUIT_WITHDRAWN when the Quit it ended for was given up on meanwhile, and with anything
    else only by accident: the bar's service starts it again then, and the last status names the accident.
    resume: started by the user (Start, the key, a right-click), so a Quit from before no longer counts.
    child: started by the bar, and to end with it: when the bar is gone without having stopped it (a crash), this
    process has another parent, ends and sets the screens neutral, instead of running on beside the next bar's own."""
    S.STATE.mkdir(parents=True, exist_ok=True)
    lock = open_lock(S.STATE / 'daemon.lock')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        # Also the service of Sunshift 1.9, until "Finish the update" took it away: never two at the screens.
        lock.close()
        raise SystemExit(LOCKED) from None
    if resume:
        (S.RUNTIME / QUIT).unlink(missing_ok=True)
    elif quit_marked():
        return  # quit by the user, and the bar restarted since: off until started again or the next login
    try:
        keep_schedule(child)
    except Exception as error:
        # An accident, not an end that was asked for: the last status says so and carries no "stopped", which is the
        # mark of a Quit and made the panel say "Off · all screens neutral" (robustheit-1). Only with the lock held:
        # a second process that fails earlier must not write over the status of the one that runs.
        with contextlib.suppress(OSError):
            S.atomic_json(S.RUNTIME / 'status.json', dict(updated=S.time.time(), error=crash_message(error)))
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
        # fade back for half a minute; should none take over, the service's own command sets them neutral. Quickshell
        # usually kills this process before the signal comes, which leaves the colours as well (ctm.Keeper).
        nonlocal running, handing
        running, handing = False, True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGUSR1, hand_over)
    parent = os.getppid() if child else None

    def orphaned():
        return parent is not None and os.getppid() != parent

    S.ensure_hyprsunset()
    current, previous, last_sent, neutral = 6500., S.time.monotonic(), float('-inf'), False
    sent_value = None
    was_paused, quick_transition, warm_sent = transition_state(False, None), False, False
    glide = False  # True for the round a hold ended; then the speed of its glide, in K a second
    gamma, gamma_sent, gamma_seen = 100., 100, None  # gamma_seen: a brightness set elsewhere, left as it is (A10)
    speed = fade_speed()
    slept = S.asleep_so_far()
    screens, chosen, stamp = backlight(), None, None
    # Screens that got darker: where they stood before (turned_up). Those a run before saw and that still hold are kept.
    dips = load_dips(screens, S.time.monotonic(), S.time.time())
    stored = read_dimmer()
    dips_saved = dict(dips) if stored is None or set(stored) == set(dips) else None  # None: the file holds old ones
    (S.RUNTIME / UNDIM_REQUEST).unlink(missing_ok=True)  # left from a key press while Sunshift was off
    (S.RUNTIME / PREVIEW).unlink(missing_ok=True)  # left by the bar before it restarted: back to the schedule
    preview, previewed, returning = None, None, False
    ruled, seen_hold = None, None  # the hold that ruled the screen last round (its start and colour); the last one seen
    if S.RUNTIME != S.STATE:
        (S.STATE / 'status.json').unlink(missing_ok=True)  # where versions up to 1.8.3 wrote it
    locator, locate_due, resting = None, 0., False  # resting: Wi-Fi location on, fixed times chosen, last round
    events, events_due, restart_due, tidy_due = None, 0., 0., 0.
    foreign_at, revive_due, profiles, profiles_due = None, 0., [], 0.
    missing, revives = None, 0  # hyprsunset is not there: the sentence that says so, and the starts tried in a row
    days, days_for = None, None
    watch = Watch()
    each, dark = EachScreen(), laptop.Laptop()
    zone, written, failing, matters = S.notice_zone_change(None), None, False, True
    started_version, version_due, updating, why = code_version(), None, False, 'time'
    child_fd, seconds = None, 1.
    resends = []  # when the colour is set again after a wake (WAKE_SENDS)
    try:
        # hyprsunset started with --identity still reports its default 6000 K.
        response = S.ipc('temperature')
        if response.isdigit() and S.ipc('identity', 'get') != 'true':
            current = float(response)
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        pass
    try:
        # Left dimmed by a Sunshift that could not clean up: brought back below.
        # hyprsunset 0.4 answers '60'; accept '60.000000' as well.
        found = float(S.ipc('gamma'))
        if math.isfinite(found) and 0 <= found <= 200 and round(found) != 100:
            gamma, gamma_sent, quick_transition = found, None, True
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
        pass
    with contextlib.suppress(OSError):
        S.RUNTIME.mkdir(parents=True, exist_ok=True)  # watched from the start, before the first status is written
    sleeper = S.Sleeper(watched_names(), parent, refresh=watched_names)
    try:
        while running:
            # The sleep clock first, then the time: a suspend between the two counts in the next round, whose time
            # is then after it (review F-010).
            slept, before = S.asleep_so_far(), slept
            woke = slept - before > WOKE_AFTER
            now = S.time.time()
            if woke:
                # Nothing sent before counts any more, until a send succeeds: one that fails here (hyprsunset does not
                # answer yet) is tried again in the next round, not at the next reassertion minutes later (F-410).
                last_sent = float('-inf')
                resends = [S.time.monotonic() + wait for wait in WAKE_SENDS]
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
                    sleeper.version_changed, version_due = False, S.time.monotonic() + SETTLE
                if version_due is not None and S.time.monotonic() >= version_due:
                    version_due = None
                    if code_version() not in (None, started_version):
                        running, updating = False, True
                        break
                if (S.RUNTIME / TOGGLE_REQUEST).exists():
                    # Omarchy's night-light key or menu entry: pause for an hour or resume, as `toggle` does, and go
                    # on from the colour their script left on the screen instead of jumping back first.
                    (S.RUNTIME / TOGGLE_REQUEST).unlink(missing_ok=True)
                    seen = screen_temperature()
                    if key_pressed(seen, sent_value, None if foreign_at is None else S.time.monotonic() - foreign_at):
                        S.pause_action('toggle')
                        if seen is not None:
                            current = float(seen)
                        last_sent, sent_value, foreign_at, quick_transition = float('-inf'), None, None, True
                    # Either way the colour is set again now: a `refresh` says someone else may have set one.
                    last_sent = float('-inf')
                if now >= profiles_due or why == 'files':
                    profiles, profiles_due = read_profile_times(), now + 60
                known, zone = zone, S.notice_zone_change(zone)
                if known is not None and zone != known:
                    follow_zone(now)  # before this round reads the profile: its end is that of the new clock
                if now >= tidy_due:
                    # Before the settings are read: it needs none, and settings that cannot be used must not keep
                    # old searches (external review of 2.1, F-011).
                    forget_old_searches()
                    tidy_due = now + 3600
                levels = backlight()
                requested = S.undim_on_request()
                rose = turned_up(screens, levels, dips, S.time.monotonic())  # every round: it also notes what fell
                if dips != dips_saved and save_dips(dips, S.time.monotonic(), S.time.time()):
                    dips_saved = dict(dips)
                undimmed = requested or rose
                screens = levels
                if undimmed and not requested:
                    undim()
                if undimmed:
                    end_profile_brightness(now)  # a profile's own dimming ends too; its colour stays
                stamp, profile, c = S.read_round(now)
                if undimmed:
                    # Turned up, the screen is set to full brightness: in the late stage that counts until the morning
                    # as choosing Brightness, also when the slider already stood at 100 % and so did not change
                    # (Antigravity on 2.0, F-001). Noted before the goal below, so it jumps to it at once.
                    note_late_brightness(c, now)
                if each.step(c['neutral_screens'], S.time.monotonic()):
                    # The helper started or ended: the one now in charge gets the colour anew.
                    if each.active:
                        hyprsunset_answers()
                    else:
                        S.ensure_hyprsunset()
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
                    locate_due = wifi_due(locate_due, now, S.read_json(S.STATE / 'locate.json', {}))
                if wants_wifi and not locator and now >= locate_due:
                    # Network lookups run in their own process so the colour ramp never waits.
                    # Through run.py like every other start: it keeps compiled files out of the plugin's folder (F-008).
                    # It is told whose it is: killed with the bar's service, this process cannot end it.
                    locator = subprocess.Popen([sys.executable, '-P', str(Path(__file__).resolve().with_name('run.py')),
                                                'relocate', '--parent', str(os.getpid())],
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    child_fd = pidfd(locator.pid)  # its end wakes the daemon
                elif not wants_wifi:
                    locate_due = 0.
                end_expired(now)
                pause = read_pause(c)
                timed = S.paused(pause, now)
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
                    watch.window, watch.mode = S.front_info()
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
                    days = S.schedule_events(c, now)
                    days_for = key
                # After the days, so the late stage's share is not worked out from fresh events every round. Without a
                # laptop's own screen nothing can be turned up: no look every two seconds through the late stage.
                matters = bool(screens) and dimming_to_end(c, profile, now, days)
                goal = target_temperature(c, is_paused, now, profile, days)
                gamma_goal, brightness_by = brightness_rule(c, is_paused, now, profile, days, None if timed else app)
                may = laptop.allowed(c)
                if dark.step(may and laptop.wanted(gamma_goal, brightness_by), gamma_goal,
                             may and not is_paused and (bool(profile) or late_share(c, now, days) > 0)):
                    screens = backlight()  # set by Sunshift: not the user turning the screen up or down
                matters = matters or dark.low is None  # putting it back failed: again soon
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
                tick = S.time.monotonic()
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
                        S.restart_colors()
                        gamma_sent, gamma_seen = 100, None
                    last_sent, neutral, sent_value = float('-inf'), False, None
                # Reassert every few minutes (REASSERT_EVERY), and at once after a screen came or a `refresh`. The
                # monotonic clock, so a wall clock stepped back does not pause it (Fable R-013).
                # hyprsunset's own profile times set its colour behind Sunshift's back (07:00 in Omarchy's file).
                # After a wake at once (last_sent, above) and a few times more: the display may have lost its filter.
                due = (tick - last_sent >= REASSERT_EVERY or bool(resends) and tick >= resends[0]
                       or after_profile_time(profiles, now))
                percent = round(next_gamma)
                told = due or neutral != (value == 6500) or send_temperature(sent_value, value, quick_transition)
                if told:
                    seen = None
                    if sent_value is not None and not quick_transition:
                        # A colour someone else set is noted before it is overwritten: the night-light key may have
                        # been pressed a moment ago, and its `refresh` is still on its way (key_pressed).
                        seen = screen_temperature()
                        if seen is not None and seen != sent_value:
                            foreign_at = tick
                    # hyprsunset's 6500 K is a trace warmer than neutral: a neutral screen is not sent through it (F-420).
                    if not value == sent_value == seen == 6500:
                        S.ipc('temperature', value)
                    if value == 6500:
                        S.ipc('identity')
                    neutral, sent_value = value == 6500, value
                # Brightness is left alone until the user dims the night. A full one set elsewhere (hyprctl by hand,
                # another program) stays as it is, the user's choice of 14.12.; but the status says what the screen
                # shows, looked up at each reassertion, not every round (release audit 14.12., A10).
                if percent != gamma_sent or due and percent != 100 or undimmed and gamma_seen is not None:
                    S.ipc('gamma', percent)
                    gamma_sent, gamma_seen = percent, None
                elif due and percent == 100:
                    gamma_seen = screen_gamma()
                    if gamma_seen == 100:
                        gamma_seen = None
                if told:  # only now: a brightness that fails after its colour is due again in the next round (F-419)
                    last_sent = tick
                current, gamma = next_value, next_gamma
                resends = [at for at in resends if at > tick]
                warm_sent = warm_sent or value < 6500 or percent < 100
                if warm_sent and value == 6500 and percent == 100 and app is None:
                    # Fully neutral now, after a pause or in the morning: make sure every screen is,
                    # not only the ones hyprsunset still knows. Not halfway (the screen would flash
                    # bright), and not for a listed app, which comes and goes: the screens are the same.
                    # The helper sets every screen at each change, also those it holds neutral.
                    warm_sent = False  # first: a send that fails below must not restart it again next round
                    if not each.active:
                        if S.restart_colors():
                            # A fresh hyprsunset applies its own profile: neutral again right away, in this round
                            # (F-001). Not a round later: a night-light key pressed meanwhile would be overwritten
                            # without being seen.
                            S.ipc('temperature', 6500)
                            S.ipc('identity')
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
                              phase=S.phase(c, now, days),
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
                        reassert=REASSERT_EVERY - (S.time.monotonic() - last_sent),
                        wake=resends[0] - S.time.monotonic() if resends else None,
                        schedule=None if is_paused or profile else schedule_wait(c, now, days),
                        pause_end=pause['until'] - now if timed and pause.get('until', 0) != -1 else None,
                        profile_end=profile['until'] - now if profile and profile['until'] != -1 else None,
                        hyprsunset_profile=profile_wait(profiles, now),
                        # A lookup that rests (fixed times) is not due at all (external review of 2.1, F-001).
                        wifi=(locate_due - now if wants_wifi and not locator else
                              LOOK_AGAIN if locator and child_fd is None else None),
                        backlight=LOOK_AGAIN if matters else None,
                        preview=preview['until'] - now if preview else None,  # back to the schedule on time
                        helper=each.due(S.time.monotonic()))  # a screen helper that ended is started again
            except (ValueError, TypeError, OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                status = dict(error=str(error))
                failing, seconds, was_missing, missing = True, 1., missing, None
                if isinstance(error, BrokenSettings):
                    # The schedule cannot be worked out, but a pause needs none of it: neutral colour and full
                    # brightness, set at once, while the error stays in the status. Only a pause that was really set
                    # is reported as one (release audit 14.12., A05).
                    pause = read_pause()
                    if S.paused(pause, now):
                        if dark.step(False):
                            screens = backlight()
                        try:
                            # Set again as on a good day: every few minutes, and right after one of hyprsunset's
                            # own profile times, which would colour the screen behind the pause (Codex release
                            # review 15.12., F-008).
                            if (sent_value != 6500 or gamma_sent != 100 or not neutral
                                    or S.time.monotonic() - last_sent >= REASSERT_EVERY or after_profile_time(profiles, now)):
                                S.ipc('temperature', 6500)
                                S.ipc('identity')
                                S.ipc('gamma', 100)
                                last_sent, neutral, sent_value, gamma_sent = S.time.monotonic(), True, 6500, 100
                                gamma_seen = None
                            current, gamma, warm_sent = 6500., 100., False
                            status = dict(status, temperature=6500, sent=6500, target=6500, brightness=100, brightness_by='pause', paused=True,
                                          until=pause.get('until', 0), app=None, profile=None, preview=None)
                        except (RuntimeError, OSError, subprocess.TimeoutExpired) as failed:
                            status = dict(error=f'{error} {failed}')
                # The helper does not answer: after a few rounds it is ended, and hyprsunset takes over for now.
                if isinstance(error, RuntimeError) and each.unanswered(S.time.monotonic()):
                    S.ensure_hyprsunset()
                    last_sent, sent_value, gamma_sent = float('-inf'), None, None
                # hyprsunset gone (ended by hand, crashed): started again, every 10 seconds for a minute, then once
                # a minute. One that is not there says so in a sentence instead of hyprctl's own words, and one that
                # is not installed is not started at all (robustheit-4).
                elif isinstance(error, RuntimeError) and not each.active:
                    missing = was_missing
                    if S.time.monotonic() >= revive_due:
                        missing, again = None, 10
                        if S.hyprsunset_runs() is False:
                            revives += 1
                            again = 10 if revives < REVIVE_QUICKLY else 60
                            missing = HYPRSUNSET_SILENT if shutil.which('hyprsunset') else NO_HYPRSUNSET
                            if start_hyprsunset():
                                last_sent, sent_value = float('-inf'), None
                        revive_due = S.time.monotonic() + again
                    if missing:
                        status = dict(error=missing)
                # Wake again for the next change only: with the old stamps a broken settings file woke every round
                # at once and kept a core busy (all four reviews of 28.11.).
                with contextlib.suppress(OSError):
                    stamp = S.watched_files()
            # Only when it changed or the file is gone (Neon F-003, Fable R-015). A full disk must not end the daemon.
            if S.status_due(written, status, not (S.RUNTIME / 'status.json').exists()):
                with contextlib.suppress(OSError):
                    S.atomic_json(S.RUNTIME / 'status.json', status | dict(updated=S.time.time()))
                    written = status
            if not events and S.time.monotonic() >= events_due:
                events, events_due = S.hyprland_events(), S.time.monotonic() + 10
                # A new socket starts with a new event. What is followed stays: the next round may be minutes away.
                watch.rest = b''
            mono = S.time.monotonic()
            # Not every tenth of a second while something fails: the next round would only fail again (Fable R-008).
            # An overdue one waits for a round that works, too: with broken settings the loop span on it (F-413).
            others = [w for w in (restart_due - mono if restart_due and not failing else None, version_due - mono if version_due else None,
                                  None if events else LOOK_AGAIN * 5) if w is not None]
            seconds = max(.05, min([seconds, *others]))
            screen_files = backlight_files() if (matters or dark.held) and not failing else []
            sleeper.slept = slept
            try:
                # Without inotify the files are compared instead, as often as POLL_FILES says.
                events, added, why = sleeper.wait(
                    events, seconds, watch,
                    lambda: not running or (matters or dark.held) and backlight() != screens  # noqa: B023
                    or S.watched_files() != stamp or (S.RUNTIME / UNDIM_REQUEST).exists()  # noqa: B023
                    or (S.RUNTIME / TOGGLE_REQUEST).exists() or quit_marked() or orphaned(),
                    # What ended is collected in a round that works; until then it would wake this one at once (F-414).
                    () if failing else tuple(fd for fd in (child_fd, each.fd) if fd is not None), screen_files)
            finally:
                for file in screen_files:
                    file.close()
            if added:
                # A screen came (back): wait until it has settled, then bind all screens again.
                restart_due = S.time.monotonic() + 2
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
            laptop.restore(keep=not quitting)
            reset = S.restart_colors() if quitting else True
            for command in [] if handed and not quitting else [('identity',)] + ([('gamma', 100)] if gamma_sent != 100 or quitting else []):
                try:
                    S.ipc(*command)
                except (RuntimeError, OSError, subprocess.TimeoutExpired):
                    reset = False
            # `quit` gave up waiting while the screens were reset (a hyprsunset that hangs), took its mark away and
            # said "it stays on": no "stopped" then, and an exit code the bar starts Sunshift again for (leiste-2).
            withdrawn = quitting and not quit_marked()
            if not crashed and not withdrawn:
                with contextlib.suppress(OSError):
                    S.atomic_json(S.RUNTIME / 'status.json', dict(updated=S.time.time(), stopped=True, error=None if reset else NOT_NEUTRAL))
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
        found = os.lstat(S.LOCALTIME)
        stamp = (found.st_mtime_ns, found.st_ino, os.readlink(S.LOCALTIME) if S.LOCALTIME.is_symlink() else None)
    except OSError:
        stamp = None
    if known is not None and stamp != known:
        S.time.tzset()
    return stamp


def status_due(written, status, gone=False):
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
