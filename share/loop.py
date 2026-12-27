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
    leave_neutral, read_profile_times, schedule_wait, screen_gamma, screen_temperature, stands_neutral, start_hyprsunset, stop_process,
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
        # Also the service of Sunshift 1.9, until the user took it away: never two at the screens.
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


class Round:
    """What one round of the daemon works out on its way and the next one starts anew: the time, the settings, what rules
    the screen (a pause, a profile, an app) and the colour and brightness it leads to. Loop's steps fill it in, in order."""


class Loop:
    """The daemon's work once it holds the lock. What stays from one round to the next is kept here; each step of a round
    is a method, and work() calls them in the order they need."""

    def __init__(self, child):
        import subprocess
        self.running, self.quitting, self.handing, self.crashed, self.withdrawn = True, False, False, False, False
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        signal.signal(signal.SIGUSR1, self.hand_over)
        self.parent = os.getppid() if child else None
        S.ensure_hyprsunset()
        self.current, self.previous, self.last_sent, self.neutral = 6500., S.time.monotonic(), float('-inf'), False
        self.sent_value = None
        self.was_paused, self.quick_transition, self.warm_sent = transition_state(False, None), False, False
        self.glide = False  # True for the round a hold ended; then the speed of its glide, in K a second
        self.gamma, self.gamma_sent, self.gamma_seen = 100., 100, None  # gamma_seen: a brightness set elsewhere, left as it is (A10)
        self.speed = fade_speed()
        self.slept = S.asleep_so_far()
        self.screens, self.chosen, self.stamp = backlight(), None, None
        # Screens that got darker: where they stood before (turned_up). Those a run before saw and that still hold are kept.
        self.dips = load_dips(self.screens, S.time.monotonic(), S.time.time())
        stored = read_dimmer()
        self.dips_saved = dict(self.dips) if stored is None or set(stored) == set(self.dips) else None  # None: the file holds old ones
        (S.RUNTIME / UNDIM_REQUEST).unlink(missing_ok=True)  # left from a key press while Sunshift was off
        (S.RUNTIME / PREVIEW).unlink(missing_ok=True)  # left by the bar before it restarted: back to the schedule
        self.preview, self.previewed, self.returning = None, None, False
        self.ruled, self.seen_hold = None, None  # the hold that ruled the screen last round (its start and colour); the last one seen
        if S.RUNTIME != S.STATE:
            (S.STATE / 'status.json').unlink(missing_ok=True)  # where versions up to 1.8.3 wrote it
        self.locator, self.locate_due, self.resting = None, 0., False  # resting: Wi-Fi location on, fixed times chosen, last round
        self.events, self.events_due, self.restart_due, self.tidy_due = None, 0., 0., 0.
        self.foreign_at, self.revive_due, self.profiles, self.profiles_due = None, 0., [], 0.
        self.missing, self.revives = None, 0  # hyprsunset is not there: the sentence that says so, and the starts tried in a row
        self.days, self.days_for = None, None
        self.watch = Watch()
        self.each, self.dark = EachScreen(), laptop.Laptop()
        self.zone, self.written, self.failing, self.matters = S.notice_zone_change(None), None, False, True
        self.started_version, self.version_due, self.updating, self.why = code_version(), None, False, 'time'
        self.child_fd, self.seconds = None, 1.
        self.resends = []  # when the colour is set again after a wake (WAKE_SENDS)
        self.applied = None  # the colour and brightness the screens took last, whoever was in charge of them then
        self.owed = False  # a helper that was replaced while the settings are broken was not told the colour yet
        try:
            # hyprsunset started with --identity still reports its default 6000 K.
            response = S.ipc('temperature')
            if response.isdigit() and S.ipc('identity', 'get') != 'true':
                self.current = float(response)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            pass
        try:
            # Left dimmed by a Sunshift that could not clean up: brought back below.
            # hyprsunset 0.4 answers '60'; accept '60.000000' as well.
            found = float(S.ipc('gamma'))
            if math.isfinite(found) and 0 <= found <= 200 and round(found) != 100:
                self.gamma, self.gamma_sent, self.quick_transition = found, None, True
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
            pass
        with contextlib.suppress(OSError):
            S.RUNTIME.mkdir(parents=True, exist_ok=True)  # watched from the start, before the first status is written
        self.sleeper = S.Sleeper(watched_names(), self.parent, refresh=watched_names)

    def stop(self, *_):
        self.running = False

    def hand_over(self, *_):
        # SIGUSR1 from the bar's service when it goes: perhaps only for a reload of the bar's settings, after which the
        # next service starts a new process at once. The colours stay for it, so the screen does not go neutral and
        # fade back for half a minute; should none take over, the service's own command sets them neutral. Quickshell
        # usually kills this process before the signal comes, which leaves the colours as well (ctm.Keeper).
        self.running, self.handing = False, True

    def orphaned(self):
        return self.parent is not None and os.getppid() != self.parent

    def run(self):
        """Its rounds until it is asked to end, then the screens' reset."""
        import subprocess
        try:
            while self.running:
                r = self.begin()
                try:
                    if self.asked_to_end():
                        break
                    status = self.work(r)
                except (ValueError, TypeError, OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                    status = self.failed(r, error)
                self.write(status)
                self.wait()
        except Exception:
            self.crashed = True  # the screens are still set neutral below; daemon() writes the status
            raise
        finally:
            self.end()
        if self.withdrawn:
            raise SystemExit(QUIT_WITHDRAWN)
        if self.updating:
            # The colours stay as they are: the new version goes on from them (screens of their own are neutral until it
            # has started the helper again).
            raise SystemExit(UPDATED)

    def work(self, r):
        """One round, step by step. Returns the status to write; a step that fails leaves the rest to failed()."""
        self.follow_the_key()
        self.look(r)
        self.follow_settings(r)
        self.find_place(r)
        self.find_pause(r)
        self.aim(r)
        self.step(r)
        self.bind_screens(r)
        self.send(r)
        self.clean(r)
        if self.current == r.goal:
            self.returning = self.glide = False
        if self.current == r.goal and self.gamma == r.gamma_goal:
            self.quick_transition = False
        status = self.status(r)
        self.failing, self.missing, self.revives, self.revive_due = False, None, 0, 0.  # one that goes again is started at once
        self.each.answered()
        self.seconds = self.until_next(r)
        return status

    def begin(self):
        """A new round: its time, and whether the computer slept since the last one."""
        r = Round()
        # The sleep clock first, then the time: a suspend between the two counts in the next round, whose time
        # is then after it (review F-010).
        self.slept, before = S.asleep_so_far(), self.slept
        r.woke = self.slept - before > WOKE_AFTER
        r.now = S.time.time()
        if r.woke:
            # Nothing sent before counts any more, until a send succeeds: one that fails here (hyprsunset does not
            # answer yet) is tried again in the next round, not at the next reassertion minutes later (F-410).
            self.last_sent = float('-inf')
            self.resends = [S.time.monotonic() + wait for wait in WAKE_SENDS]
        return r

    def asked_to_end(self):
        """Whether this process is to end now: Quit, a bar that is gone, or a new version on disk."""
        if quit_marked():
            self.running, self.quitting = False, True
            return True
        if self.orphaned():
            return True
        # `omarchy plugin update` changed the program on disk: the bar's service starts the new one, which
        # goes on from the colour on the screen. Once the files have settled; an update that is rolled back
        # leaves the old version, and nothing happens.
        if self.why == 'version' or self.sleeper.fd is None and self.version_due is None and \
                code_version() not in (None, self.started_version):
            self.sleeper.version_changed, self.version_due = False, S.time.monotonic() + SETTLE
        if self.version_due is not None and S.time.monotonic() >= self.version_due:
            self.version_due = None
            if code_version() not in (None, self.started_version):
                self.running, self.updating = False, True
                return True
        return False

    def follow_the_key(self):
        """Omarchy's night-light key or menu entry, pressed since the last round."""
        if (S.RUNTIME / TOGGLE_REQUEST).exists():
            # Omarchy's night-light key or menu entry: pause for an hour or resume, as `toggle` does, and go
            # on from the colour their script left on the screen instead of jumping back first.
            (S.RUNTIME / TOGGLE_REQUEST).unlink(missing_ok=True)
            seen = screen_temperature()
            if key_pressed(seen, self.sent_value, None if self.foreign_at is None else S.time.monotonic() - self.foreign_at):
                S.pause_action('toggle')
                if seen is not None:
                    self.current = float(seen)
                self.last_sent, self.sent_value, self.foreign_at, self.quick_transition = float('-inf'), None, None, True
            # Either way the colour is set again now: a `refresh` says someone else may have set one.
            self.last_sent = float('-inf')

    def look(self, r):
        """What changed outside: hyprsunset's times, the time zone, the laptop's screen; then the settings and the profile."""
        if r.now >= self.profiles_due or self.why == 'files':
            self.profiles, self.profiles_due = read_profile_times(), r.now + 60
        known, self.zone = self.zone, S.notice_zone_change(self.zone)
        if known is not None and self.zone != known:
            follow_zone(r.now)  # before this round reads the profile: its end is that of the new clock
        if r.now >= self.tidy_due:
            # Before the settings are read: it needs none, and settings that cannot be used must not keep
            # old searches (external review of 2.1, F-011).
            forget_old_searches()
            self.tidy_due = r.now + 3600
        levels = backlight()
        requested = S.undim_on_request()
        rose = turned_up(self.screens, levels, self.dips, S.time.monotonic())  # every round: it also notes what fell
        if self.dips != self.dips_saved and save_dips(self.dips, S.time.monotonic(), S.time.time()):
            self.dips_saved = dict(self.dips)
        r.undimmed = requested or rose
        self.screens = levels
        if r.undimmed and not requested:
            undim()
        if r.undimmed:
            end_profile_brightness(r.now)  # a profile's own dimming ends too; its colour stays
        self.stamp, r.profile, r.c = S.read_round(r.now)
        if r.undimmed:
            # Turned up, the screen is set to full brightness: in the late stage that counts until the morning
            # as choosing Brightness, also when the slider already stood at 100 % and so did not change
            # (Antigravity on 2.0, F-001). Noted before the goal below, so it jumps to it at once.
            note_late_brightness(r.c, r.now)

    def follow_settings(self, r):
        """Settings changed since the last round: the helper for single screens, and a quick fade."""
        if self.each.step(r.c['neutral_screens'], S.time.monotonic()):
            if not self.between_helpers():
                self.handed_over()
            self.owed = True
        if self.owed and not self.between_helpers():
            self.owed, self.last_sent, self.sent_value, self.gamma_sent = False, float('-inf'), None, None
        if self.chosen is not None and chosen_values(r.c) != self.chosen:
            self.quick_transition = True  # the user moved a slider or pressed a key: follow at once
            if r.c['brightness'] != self.chosen[0] and r.c['bedtime'] == self.chosen[3]:
                note_late_brightness(r.c, r.now)  # set in the late stage: counts until the morning
        self.chosen = chosen_values(r.c)

    def handed_over(self):
        """The helper started or ended: the one now in charge has to answer, and gets the colour anew."""
        if self.each.active:
            hyprsunset_answers()
        else:
            S.ensure_hyprsunset()

    def keep_the_helper(self):
        """While the settings cannot be used: a helper that ended is started again for the screens last chosen."""
        if self.each.wish and self.each.step(self.each.wish, S.time.monotonic()):
            if not self.between_helpers():
                self.handed_over()
            self.owed = True

    def between_helpers(self):
        """A helper ended and the next one starts in a moment (ctm.Guard). Until then every screen is neutral, and hyprsunset is
        left alone: it would colour the screens that stay neutral, too."""
        return bool(self.each.wish) and not self.each.active and self.each.error is None

    def tell_the_last_colour(self):
        """The colour and brightness sent last, for the helper that was replaced while the settings are broken."""
        import subprocess
        if self.applied is None or self.between_helpers():
            return  # nothing was sent before the settings broke, or nobody is there to be told
        kelvin, percent = self.applied
        if self.each.active:
            percent = min(percent, 100)  # the helper takes no more; hyprsunset may have been set to more (F-412)
        try:
            S.ipc('temperature', kelvin)
            if kelvin == 6500:
                S.ipc('identity')
            S.ipc('gamma', percent)
            self.each.answered()
            self.owed, self.neutral, self.sent_value, self.gamma_sent = False, kelvin == 6500, kelvin, percent
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            self.not_answered()

    def not_answered(self):
        """The helper did not answer: after a few rounds it is ended, and hyprsunset takes over for now."""
        if not self.each.unanswered(S.time.monotonic()):
            return False
        self.owed = True
        if not self.between_helpers():
            S.ensure_hyprsunset()
        self.last_sent, self.sent_value, self.gamma_sent = float('-inf'), None, None
        return True

    def find_place(self, r):
        """The Wi-Fi lookup of the place: started when due, collected, or stopped."""
        import subprocess
        if self.locator and self.locator.poll() is not None:
            self.locate_due = r.now + (RELOCATE_EVERY if self.locator.returncode == 0 else RELOCATE_RETRY)
            self.locator, self.child_fd = None, close_fd(self.child_fd)
        r.wants_wifi = wifi_wanted(r.c)
        if r.wants_wifi and self.resting:
            # Sun times chosen again: the place is looked up now, as the panel says, not 12 hours after the
            # last lookup. A start of the daemon keeps the usual wait (final review of 2.1).
            self.locate_due = r.now
        self.resting = r.c.get('auto_locate') is True and r.c.get('mode') == 'manual'
        if self.locator and not r.wants_wifi:
            # Switched off, or fixed times chosen, while a lookup runs: it stops now instead of sending its
            # request (F-011, datenschutz-1 of the final review of 2.1).
            self.locator, self.child_fd = stop_process(self.locator), close_fd(self.child_fd)
        if r.wants_wifi and not self.locator and r.now >= self.locate_due:
            self.locate_due = wifi_due(self.locate_due, r.now, S.read_json(S.STATE / 'locate.json', {}))
        if r.wants_wifi and not self.locator and r.now >= self.locate_due:
            # Network lookups run in their own process so the colour ramp never waits.
            # Through run.py like every other start: it keeps compiled files out of the plugin's folder (F-008).
            # It is told whose it is: killed with the bar's service, this process cannot end it.
            self.locator = subprocess.Popen([sys.executable, '-P', str(Path(__file__).resolve().with_name('run.py')),
                                             'relocate', '--parent', str(os.getpid())],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.child_fd = pidfd(self.locator.pid)  # its end wakes the daemon
        elif not r.wants_wifi:
            self.locate_due = 0.

    def find_pause(self, r):
        """Whether a pause, an app or a full-screen window rules, and the fade that follows when that changed."""
        end_expired(r.now)
        r.pause = read_pause(r.c)
        r.timed = S.paused(r.pause, r.now)
        self.watch.follow = bool(r.c['pause_apps']) or r.c['pause_fullscreen']
        if self.watch.ask != r.c['pause_fullscreen']:
            # The full-screen state known so far may be old: ask again, or forget it.
            self.watch.window, self.watch.mode = None, 0
        self.watch.ask = r.c['pause_fullscreen']
        if not self.watch.follow:
            self.watch.window = None
        elif self.watch.window is None and self.events or not self.events:
            # Without the event socket nothing says when the window changes: ask once a round (DeepSeek R-002,
            # Carbon F-016). Else only once after a change, which the events announce.
            self.watch.window, self.watch.mode = S.front_info()
        r.app = pausing_app(r.c, self.watch.window) or fullscreen_app(r.c, self.watch.window, self.watch.mode)
        r.is_paused = r.timed or r.app is not None
        if transition_state(r.is_paused, r.profile) != self.was_paused:
            # A pause or profile began or ended: a quick fade. A hold that ended glides back to the schedule
            # over a minute instead (the user's choice, 10.12.): it ends unasked, at its time.
            if self.was_paused[1] == 'hold' and not r.profile and not r.is_paused:
                self.glide = True
            else:
                self.quick_transition = True
        self.was_paused = transition_state(r.is_paused, r.profile)

    def aim(self, r):
        """The colour and brightness to reach, with the laptop's own screen and a preview."""
        # The same seven days of mornings and evenings every second, three times over, were two thirds of an
        # idle round: worked out again only when the settings, the date or the time zone changed (Neon I-005,
        # Carbon I-003).
        key = (json.dumps(r.c, sort_keys=True), dt.datetime.fromtimestamp(r.now, schedule_zone(r.c)).date(), self.zone)
        if key != self.days_for:
            self.days = S.schedule_events(r.c, r.now)
            self.days_for = key
        # After the days, so the late stage's share is not worked out from fresh events every round. Without a
        # laptop's own screen nothing can be turned up: no look every two seconds through the late stage.
        self.matters = bool(self.screens) and dimming_to_end(r.c, r.profile, r.now, self.days)
        r.goal = target_temperature(r.c, r.is_paused, r.now, r.profile, self.days)
        r.gamma_goal, r.brightness_by = brightness_rule(r.c, r.is_paused, r.now, r.profile, self.days, None if r.timed else r.app)
        may = laptop.allowed(r.c)
        late = late_share(r.c, r.now, self.days) > 0
        if self.dark.step(may and laptop.wanted(r.gamma_goal, r.brightness_by), r.gamma_goal, may and not r.is_paused and (bool(r.profile) or late),
                          laptop.began(r.profile, late, r.now, self.days)):
            self.screens = backlight()  # set by Sunshift: not the user turning the screen up or down
        self.matters = self.matters or self.dark.low is None  # putting it back failed: again soon
        # A preview shows its colour at once, over everything else, and leaves quickly when it ends.
        self.preview = active_preview(r.now)
        if self.preview:
            r.goal = self.preview['temperature']
        elif self.previewed is not None:
            self.returning = self.quick_transition = True
        self.previewed = self.preview and self.preview['temperature']
        # A held colour that changed (the wheel turned, the slider was let go) or one the wheel just started
        # shows at once: a fade, even a quick one, would trail behind the wheel.
        hold_now = (r.profile['started'], r.profile['temperature']) if r.profile and r.profile['key'] == 'hold' else None
        rules = hold_now is not None and not r.is_paused and not self.preview
        r.jump = rules and (self.ruled is not None and self.ruled[0] == hold_now[0] and self.ruled[1] != hold_now[1]
                          or r.profile['wheel'] and self.seen_hold != hold_now[0])
        self.ruled, self.seen_hold = hold_now if rules else None, hold_now and hold_now[0]
        # Opened in the evening after a day closed: the quick fade, not 150 K a second for half a minute
        # (IMP-07).
        if r.woke and abs(r.goal - self.current) > 150:
            self.quick_transition = True

    def step(self, r):
        """How far this round gets on the way there."""
        if self.glide is True:
            self.glide = max(abs(r.goal - self.current) / HOLD_GLIDE, 1.)
        if self.quick_transition or self.preview:
            self.glide = False
        r.tick = S.time.monotonic()
        r.next_value = r.goal if self.preview or r.jump else ramp(self.current, r.goal, r.tick - self.previous,
                                                                    (2500 if self.returning else 350 if self.quick_transition else self.glide or 150) * self.speed)
        r.next_gamma = ramp(self.gamma, r.gamma_goal, r.tick - self.previous, (14 if self.quick_transition else 6) * self.speed)
        if r.undimmed:
            r.next_gamma = r.gamma_goal  # the user wants it bright now, not after a fade
        self.previous = r.tick
        r.value = round(r.next_value)

    def bind_screens(self, r):
        """A screen that came a moment ago: all screens are bound again."""
        if self.restart_due and r.tick >= self.restart_due and not self.between_helpers():
            self.restart_due = 0.
            if not self.each.active:  # the helper gives a new screen its colour itself
                S.restart_colors()
                self.gamma_sent, self.gamma_seen = 100, None
            self.last_sent, self.neutral, self.sent_value = float('-inf'), False, None

    def send(self, r):
        """Tells hyprsunset (or the helper) the colour and brightness, where it needs telling."""
        # Reassert every few minutes (REASSERT_EVERY), and at once after a screen came or a `refresh`. The
        # monotonic clock, so a wall clock stepped back does not pause it (Fable R-013).
        # hyprsunset's own profile times set its colour behind Sunshift's back (07:00 in Omarchy's file).
        # After a wake at once (last_sent, above) and a few times more: the display may have lost its filter.
        due = (r.tick - self.last_sent >= REASSERT_EVERY or bool(self.resends) and r.tick >= self.resends[0]
               or after_profile_time(self.profiles, r.now))
        r.percent = round(r.next_gamma)
        if self.between_helpers():
            self.current, self.gamma = r.next_value, r.next_gamma
            return
        told = due or self.neutral != (r.value == 6500) or send_temperature(self.sent_value, r.value, self.quick_transition)
        if told:
            seen = None
            if self.sent_value is not None and not self.quick_transition:
                # A colour someone else set is noted before it is overwritten: the night-light key may have
                # been pressed a moment ago, and its `refresh` is still on its way (key_pressed).
                seen = screen_temperature()
                if seen is not None and seen != self.sent_value:
                    self.foreign_at = r.tick
            # hyprsunset's 6500 K is a trace warmer than neutral: a neutral screen is not sent through it (F-420).
            # Nor one found neutral when nothing is known to have been sent, as after a restart of the bar by day.
            if r.value != 6500 or not (self.sent_value == seen == 6500 or self.sent_value is None and stands_neutral()):
                S.ipc('temperature', r.value)
            if r.value == 6500:
                S.ipc('identity')
            self.neutral, self.sent_value, self.applied = r.value == 6500, r.value, (r.value, r.percent)
        # Brightness is left alone until the user dims the night. A full one set elsewhere (hyprctl by hand,
        # another program) stays as it is, the user's choice of 14.12.; but the status says what the screen
        # shows, looked up at each reassertion, not every round (release audit 14.12., A10).
        if r.percent != self.gamma_sent or due and r.percent != 100 or r.undimmed and self.gamma_seen is not None:
            S.ipc('gamma', r.percent)
            self.gamma_sent, self.gamma_seen = r.percent, None
        elif due and r.percent == 100:
            self.gamma_seen = screen_gamma()
            if self.gamma_seen == 100:
                self.gamma_seen = None
        # A full brightness somebody else changed stays theirs, also when a new helper is told it.
        self.applied = self.sent_value, r.percent if self.gamma_seen is None else self.gamma_seen
        if told:  # only now: a brightness that fails after its colour is due again in the next round (F-419)
            self.last_sent = r.tick
        self.current, self.gamma = r.next_value, r.next_gamma
        self.resends = [at for at in self.resends if at > r.tick]

    def clean(self, r):
        """Back at neutral after a warm time: hyprsunset is started afresh, so that every screen is neutral."""
        self.warm_sent = self.warm_sent or r.value < 6500 or r.percent < 100
        if self.warm_sent and r.value == 6500 and r.percent == 100 and r.app is None and not self.preview and not self.between_helpers():
            # Fully neutral now, after a pause or in the morning: make sure every screen is,
            # not only the ones hyprsunset still knows. Not halfway (the screen would flash
            # bright), and not for a listed app, which comes and goes: the screens are the same.
            # Nor in a preview of neutral, which is over once the slider is let go: the start of a fresh
            # hyprsunset takes up to 3 seconds, and the way back would wait for it (27.12.).
            # The helper sets every screen at each change, also those it holds neutral.
            self.warm_sent = False  # first: a send that fails below must not restart it again next round
            if not self.each.active:
                if S.restart_colors():
                    # A fresh hyprsunset applies its own profile: neutral again right away, in this round
                    # (F-001). Not a round later: a night-light key pressed meanwhile would be overwritten
                    # without being seen.
                    S.ipc('temperature', 6500)
                    S.ipc('identity')
                    self.last_sent = r.tick
                else:
                    self.last_sent = float('-inf')  # still starting: neutral once it answers, without a restart

    def status(self, r):
        """What the panel and the bar read about this round."""
        # sent: the colour hyprsunset was told last. A slow fade sends only every 4 K (send_temperature), so
        # "temperature" may stand a few Kelvin beside what the screen shows; what tidies up after the bar's
        # service compares the screen with this one (bildschirme-1).
        return dict(temperature=r.value, sent=self.sent_value, target=round(r.goal), paused=r.is_paused, app=None if r.timed else r.app,
                    profile=r.profile['name'] if r.profile else None,
                    until=r.pause.get('until', 0), brightness=r.percent if self.gamma_seen is None else self.gamma_seen,
                    brightness_by=r.brightness_by,
                    phase=S.phase(r.c, r.now, self.days),
                    error=profile_problem() or (PAUSE_DAMAGED if r.pause.get('damaged') else None) or dimmer_problem(),
                    preview=self.preview, night=r.c['night'], day=r.c['day'], each_screen=self.each.active, screens_error=self.each.error,
                    wheel=wheel_mode(r.c, r.now, r.timed, r.app, r.profile, self.days),
                    late=not r.is_paused and not r.profile and late_share(r.c, r.now, self.days) >= .0005,
                    held=r.profile['temperature'] if r.profile and r.profile['key'] == 'hold' else None)

    def until_next(self, r):
        """Seconds until the next round."""
        # Asleep until the next thing is due (next_wait); a step of a fade is due soon.
        if self.quick_transition:
            return .1
        elif self.current != r.goal or self.gamma != r.gamma_goal:
            return 1.
        else:
            return next_wait(
                reassert=REASSERT_EVERY - (S.time.monotonic() - self.last_sent),
                wake=self.resends[0] - S.time.monotonic() if self.resends else None,
                schedule=None if r.is_paused or r.profile else schedule_wait(r.c, r.now, self.days),
                pause_end=r.pause['until'] - r.now if r.timed and r.pause.get('until', 0) != -1 else None,
                profile_end=r.profile['until'] - r.now if r.profile and r.profile['until'] != -1 else None,
                hyprsunset_profile=profile_wait(self.profiles, r.now),
                # A lookup that rests (fixed times) is not due at all (external review of 2.1, F-001).
                wifi=(self.locate_due - r.now if r.wants_wifi and not self.locator else
                      LOOK_AGAIN if self.locator and self.child_fd is None else None),
                backlight=LOOK_AGAIN if self.matters else None,
                preview=self.preview['until'] - r.now if self.preview else None,  # back to the schedule on time
                helper=self.each.due(S.time.monotonic()))  # a screen helper that ended is started again

    def failed(self, r, error):
        """A round that failed: what can still be done, and the status that says why."""
        import subprocess
        status = dict(error=str(error))
        self.failing, self.seconds, was_missing, self.missing = True, 1., self.missing, None
        if isinstance(error, BrokenSettings):
            # The schedule cannot be worked out, but a pause needs none of it: neutral colour and full
            # brightness, set at once, while the error stays in the status. Only a pause that was really set
            # is reported as one (release audit 14.12., A05).
            self.keep_the_helper()
            r.pause = read_pause()
            if S.paused(r.pause, r.now):
                if self.dark.step(False):
                    self.screens = backlight()
                try:
                    # Set again as on a good day: every few minutes, and right after one of hyprsunset's
                    # own profile times, which would colour the screen behind the pause (Codex release
                    # review 15.12., F-008).
                    if not self.between_helpers() and (self.owed or self.sent_value != 6500 or self.gamma_sent != 100 or not self.neutral
                            or S.time.monotonic() - self.last_sent >= REASSERT_EVERY or after_profile_time(self.profiles, r.now)):
                        S.ipc('temperature', 6500)
                        S.ipc('identity')
                        S.ipc('gamma', 100)
                        self.last_sent, self.neutral, self.sent_value, self.gamma_sent = S.time.monotonic(), True, 6500, 100
                        self.gamma_seen, self.owed, self.applied = None, False, (6500, 100)
                        self.each.answered()
                    self.current, self.gamma, self.warm_sent = 6500., 100., False
                    status = dict(status, temperature=6500, sent=6500, target=6500, brightness=100, brightness_by='pause', paused=True,
                                  until=r.pause.get('until', 0), app=None, profile=None, preview=None)
                except (RuntimeError, OSError, subprocess.TimeoutExpired) as failed:
                    status = dict(error=f'{error} {failed}')
                    self.not_answered()
            elif self.owed:
                self.tell_the_last_colour()
        # A helper that hangs lets the question run out of time instead of refusing it.
        if isinstance(error, (RuntimeError, subprocess.TimeoutExpired)) and self.not_answered():
            pass
        # hyprsunset gone (ended by hand, crashed): started again, every 10 seconds for a minute, then once
        # a minute. One that is not there says so in a sentence instead of hyprctl's own words, and one that
        # is not installed is not started at all (robustheit-4).
        elif isinstance(error, RuntimeError) and not self.each.active and not self.between_helpers():
            self.missing = was_missing
            if S.time.monotonic() >= self.revive_due:
                self.missing, again = None, 10
                if S.hyprsunset_runs() is False:
                    self.revives += 1
                    again = 10 if self.revives < REVIVE_QUICKLY else 60
                    self.missing = HYPRSUNSET_SILENT if shutil.which('hyprsunset') else NO_HYPRSUNSET
                    if start_hyprsunset():
                        self.last_sent, self.sent_value = float('-inf'), None
                self.revive_due = S.time.monotonic() + again
            if self.missing:
                status = dict(error=self.missing)
        # Wake again for the next change only: with the old stamps a broken settings file woke every round
        # at once and kept a core busy (all four reviews of 28.11.).
        with contextlib.suppress(OSError):
            self.stamp = S.watched_files()
        return status

    def write(self, status):
        """Writes the status for the panel and the bar."""
        # Only when it changed or the file is gone (Neon F-003, Fable R-015). A full disk must not end the daemon.
        if S.status_due(self.written, status, not (S.RUNTIME / 'status.json').exists()):
            with contextlib.suppress(OSError):
                S.atomic_json(S.RUNTIME / 'status.json', status | dict(updated=S.time.time()))
                self.written = status

    def wait(self):
        """Asleep until the next round is due or something wakes it."""
        if not self.events and S.time.monotonic() >= self.events_due:
            self.events, self.events_due = S.hyprland_events(), S.time.monotonic() + 10
            # A new socket starts with a new event. What is followed stays: the next round may be minutes away.
            self.watch.rest = b''
        mono = S.time.monotonic()
        # Not every tenth of a second while something fails: the next round would only fail again (Fable R-008).
        # An overdue one waits for a round that works, too: with broken settings the loop span on it (F-413).
        others = [w for w in (self.restart_due - mono if self.restart_due and not self.failing else None, self.version_due - mono if self.version_due else None,
                              None if self.events else LOOK_AGAIN * 5) if w is not None]
        self.seconds = max(.05, min([self.seconds, *others]))
        screen_files = backlight_files() if (self.matters or self.dark.held) and not self.failing else []
        self.sleeper.slept = self.slept
        try:
            # Without inotify the files are compared instead, as often as POLL_FILES says.
            self.events, added, self.why = self.sleeper.wait(
                self.events, self.seconds, self.watch,
                lambda: not self.running or (self.matters or self.dark.held) and backlight() != self.screens
                or S.watched_files() != self.stamp or (S.RUNTIME / UNDIM_REQUEST).exists()
                or (S.RUNTIME / TOGGLE_REQUEST).exists() or quit_marked() or self.orphaned(),
                # What ended is collected in a round that works; until then it would wake this one at once (F-414).
                () if self.failing else tuple(fd for fd in (self.child_fd, self.each.fd) if fd is not None), screen_files)
        finally:
            for file in screen_files:
                file.close()
        if added:
            # A screen came (back): wait until it has settled, then bind all screens again.
            self.restart_due = S.time.monotonic() + 2

    def end(self):
        """After the last round: what was started is ended, and the screens are reset or handed over."""
        import subprocess
        self.sleeper.close()
        close_fd(self.child_fd)
        if self.events:
            self.events.close()
        if self.locator:
            stop_process(self.locator)
        # Ending the helper set every screen neutral; a quit then hands them to a new hyprsunset, as without it.
        # Also before an update: the new version starts it again and sends the colour anew. For a reload of the bar
        # the helper stays and keeps the colours for the next process.
        handed = self.each.hand_over() if self.handing and not self.quitting and not self.updating else self.each.stop()
        if not self.updating and not (self.handing and not self.quitting):
            # A reset that failed is said, as Quit says it: the screen may stay warm (review of 1.9.2).
            # Quit also starts hyprsunset afresh, so screens it no longer reaches are neutral too; not when the bar
            # or the session ends, where a new hyprsunset would only get in the way.
            laptop.restore(keep=not self.quitting)
            reset = S.restart_colors() if self.quitting else True
            if self.quitting or not handed:
                reset = leave_neutral() and reset
                if self.gamma_sent != 100 or self.quitting:
                    try:
                        S.ipc('gamma', 100)
                    except (RuntimeError, OSError, subprocess.TimeoutExpired):
                        reset = False
            # `quit` gave up waiting while the screens were reset (a hyprsunset that hangs), took its mark away and
            # said "it stays on": no "stopped" then, and an exit code the bar starts Sunshift again for (leiste-2).
            self.withdrawn = self.quitting and not quit_marked()
            if not self.crashed and not self.withdrawn:
                with contextlib.suppress(OSError):
                    S.atomic_json(S.RUNTIME / 'status.json', dict(updated=S.time.time(), stopped=True, error=None if reset else NOT_NEUTRAL))


def keep_schedule(child):
    """The daemon's work once it holds the lock: its rounds until it is asked to end, then the screens' reset."""
    Loop(child).run()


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
