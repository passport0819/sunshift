"""The laptop's own brightness while Sunshift dims (share/laptop.py): the daemon's real rounds, with a made-up backlight
and a stand-in brightnessctl that writes it."""
import json
import os
import shutil
import signal
import subprocess
import unittest
from unittest import mock

from common import sunshift
import laptop
from test_mutation_loop import LoopCase
import test_service

LATE = dict(laptop_low=True, bedtime=True, bedtime_start='22:00', bedtime_brightness=60)


class Follows(LoopCase):
    def setUp(self):
        super().setUp()
        self.device = self.tmp / 'backlight/intel_backlight'
        fake = self.tmp / 'laptop-bin'
        fake.mkdir()
        (fake / 'brightnessctl').write_text(f'#!/bin/bash\necho "$*" >> "{self.tmp}/set"\n[[ -e "{self.tmp}/refuse" ]] && exit 1\n'
                                            f'n=$5; low=$(cat "{self.tmp}/lowest" 2>/dev/null || echo 0); (( n < low )) && n=$low\n'
                                            f'echo "$n" > "{self.tmp}/backlight/$3/brightness"\ncp "{self.tmp}/backlight/$3/"{{,actual_}}brightness\n')
        (fake / 'brightnessctl').chmod(0o755)
        self.env(PATH=self.path(fake))
        self.patch(sunshift, 'panel_device', lambda: 'intel_backlight')
        self.patch(sunshift, 'BACKLIGHT', self.tmp / 'backlight')  # also without a round: not this computer's own
        self.backlight(70)

    def level(self):
        return int((self.device / 'brightness').read_text())

    def asked(self):
        try:
            return (self.tmp / 'set').read_text().splitlines()
        except FileNotFoundError:
            return []

    def seen(self, *steps, config=LATE, **options):
        """The laptop's brightness after each round, and after the end."""
        found = []

        def look(step):
            def then():
                found.append(self.level())
                step()
            return then
        self.drive([look(step) for step in (*steps, self.advance)], config=config, **options)
        return [*found, self.level()]

    def candlelight(self):
        sunshift.profile_action('candlelight')
        self.advance()

    def test_a_profile_that_dims_takes_it_down_and_gives_it_back(self):
        self.assertEqual(self.seen(self.candlelight, lambda: (sunshift.profile_action('off'), self.advance())), [70, 1, 70, 70])
        self.assertEqual(self.asked(), ['-q -d intel_backlight set 1', '-q -d intel_backlight set 70'])
        self.assertFalse((sunshift.STATE / laptop.LAPTOP).exists())

    def test_the_bedtime_takes_it_down_until_the_morning(self):
        self.at(21, 59)
        self.assertEqual(self.seen(lambda: self.at(22, 20), lambda: self.advance(3600), lambda: self.advance(12 * 3600)), [70, 1, 1, 70, 70])

    def test_a_pause_brings_it_back_and_the_end_of_the_pause_takes_it_down_again(self):
        self.at(23)
        self.assertEqual(self.seen(lambda: (sunshift.pause_action('pause', 5), self.advance()), lambda: self.advance(301)), [1, 70, 1, 70])

    def test_off_by_default_and_not_for_the_users_own_slider(self):
        self.at(23)
        self.assertFalse(sunshift.DEFAULT['laptop_low'])
        for config in (LATE | dict(laptop_low=False), dict(laptop_low=True, brightness=60), LATE | dict(bedtime_brightness=100)):
            with self.subTest(config=config):
                self.assertEqual(self.seen(self.advance, config=config), [70, 70, 70])
        # A profile that only colours.
        self.at(12)
        self.assertEqual(self.seen(lambda: (sunshift.profile_action('reading'), self.advance()), config=dict(laptop_low=True)), [70, 70, 70])
        self.assertEqual(self.asked(), [])

    def test_switched_on_and_off_while_it_dims(self):
        self.at(23)

        def switch(on):
            return lambda: (sunshift.set_config(dict(laptop_low=on)), self.advance())
        self.assertEqual(self.seen(switch(True), switch(False), config=LATE | dict(laptop_low=False)), [70, 1, 70, 70])

    def test_a_level_the_user_sets_meanwhile_stays_until_the_next_dimming(self):
        self.at(23)
        # Up a little: the dimming goes on, the level is theirs, also after it.
        self.assertEqual(self.seen(lambda: (self.backlight(30), self.advance()), self.advance, lambda: self.advance(12 * 3600),
                                   lambda: self.advance(12 * 3600)), [1, 30, 30, 30, 1, 30])
        self.assertEqual(sunshift.load_config()['brightness'], 100)

    def test_turned_up_past_half_the_dimming_ends_and_the_level_stays(self):
        rounds = []
        self.at(12)
        self.assertEqual(self.seen(self.candlelight, lambda: (self.backlight(80), self.advance()), lambda: rounds.append(self.rounds[-1].status)),
                         [70, 1, 80, 80, 80])
        self.assertEqual((rounds[0]['brightness_by'], rounds[0]['profile'], rounds[0]['brightness']), (None, 'Candlelight', 100))
        # Also to less than it was before: the way down was Sunshift's, so this is no way back from a dip.
        self.backlight(70)
        self.assertEqual(self.seen(self.candlelight, lambda: (self.backlight(60), self.advance()), lambda: rounds.append(self.rounds[-1].status)),
                         [70, 1, 60, 60, 60])
        self.assertEqual((rounds[1]['brightness_by'], rounds[1]['brightness']), (None, 100))

    def test_putting_it_back_is_not_taken_for_the_user_turning_the_screen_up(self):
        # 70 is past half: seen as the user's, it would have ended the slider's own dimming, also in the next profile.
        self.assertEqual(self.seen(self.candlelight, lambda: (sunshift.profile_action('off'), self.advance()), self.advance, self.candlelight,
                                   config=dict(laptop_low=True, brightness=80)), [70, 1, 70, 70, 1, 70])
        self.assertEqual(sunshift.load_config()['brightness'], 80)

    def test_a_screen_already_as_dark_stays_and_nothing_is_remembered(self):
        self.at(23)
        for count in (0, 1):
            with self.subTest(count=count):
                self.backlight(count)
                self.assertEqual(self.seen(self.advance), [count] * 3)
        self.assertEqual(self.asked(), [])

    def test_1_percent_is_counted_on_the_screens_own_scale_and_is_never_0(self):
        # The user's choice, 24.12.: at 0 the screen looked switched off, and the laptop as if it did not wake up.
        for most, before, low in ((120000, 84000, 1200), (255, 200, 3), (15, 10, 1)):
            with self.subTest(most=most):
                self.backlight(before)
                (self.device / 'max_brightness').write_text(str(most))
                self.at(23)
                self.assertEqual(self.seen(lambda: self.advance(12 * 3600)), [low, before, before])

    def test_a_0_the_user_sets_meanwhile_stays(self):
        self.at(23)
        self.assertEqual(self.seen(lambda: (self.backlight(0), self.advance()), lambda: self.advance(12 * 3600)), [1, 0, 0, 0])

    def test_a_driver_with_a_lowest_of_its_own(self):
        (self.tmp / 'lowest').write_text('3')
        self.at(23)
        self.assertEqual(self.seen(lambda: self.advance(12 * 3600)), [3, 70, 70])

    def test_a_driver_whose_lowest_is_more_than_a_few_percent(self):
        # CodeRabbit on 2.2: a lowest of 5 % or more was taken for the user's own level, and the screen stayed dark.
        for lowest in (5, 12, 40):
            with self.subTest(lowest=lowest):
                (self.tmp / 'lowest').write_text(str(lowest))
                self.backlight(70)
                self.at(23)
                self.assertEqual(self.seen(lambda: self.advance(12 * 3600)), [lowest, 70, 70])

    def test_a_level_set_in_the_moment_it_goes_down_is_the_users(self):
        # Device test: 20 % set as the screen reached 0 was taken for the driver's lowest, and gave way to the old level.
        real = laptop.put

        presses = [20]

        def meanwhile(device, count):
            done = real(device, count)
            if count == 1 and presses:
                self.backlight(presses.pop())
            return done
        self.patch(laptop, 'put', meanwhile)
        self.at(23)
        self.assertEqual(self.seen(self.advance, lambda: self.advance(12 * 3600)), [20, 20, 20, 20])

    def test_a_driver_that_rounds_1_percent_down_to_0(self):
        # External review of 2.4.2, F-005: 0 counted as "not known", and the screen stayed black.
        fake = self.tmp / 'laptop-bin/brightnessctl'
        fake.write_text(fake.read_text().replace('echo "$n" >', '(( n < 5 )) && n=0\necho "$n" >'))
        self.at(23)
        self.assertEqual(self.seen(lambda: self.advance(12 * 3600)), [0, 70, 70])

    def test_a_level_set_in_that_moment_comes_back_also_with_a_lowest_of_the_drivers(self):
        (self.tmp / 'lowest').write_text('12')
        real, presses = laptop.put, [30]

        def meanwhile(device, count):
            done = real(device, count)
            if presses:
                self.backlight(presses.pop())
            return done
        self.patch(laptop, 'put', meanwhile)
        self.at(23)
        self.assertEqual(self.seen(self.advance, lambda: self.advance(12 * 3600)), [30, 30, 30, 30])

    def test_a_level_set_between_the_two_looks_is_the_users(self):
        # External review of 2.4.2, F-006: the driver stops at 5, and the key is pressed before Sunshift asks once more.
        (self.tmp / 'lowest').write_text('5')
        real, looks = laptop.level, []

        def pressed(device):
            found = real(device)
            if found == 5:
                looks.append(found)
                if len(looks) == 1:
                    self.backlight(20)
            return found
        self.patch(laptop, 'level', pressed)
        self.at(23)
        self.assertEqual(self.seen(self.advance, lambda: self.advance(12 * 3600)), [20, 20, 20, 20])

    def test_a_run_cut_off_before_it_noted_the_level_finds_the_way_back(self):
        # External review of 2.4.2, F-007: the driver stopped at 12, the file still said 1, and 12 counted as the user's.
        noted = dict(device='intel_backlight', before=70, low=1, pending=True)
        (self.tmp / 'lowest').write_text('12')
        for steps, found in (([lambda: self.advance(12 * 3600)], [12, 70, 70]), ([lambda: (self.backlight(30), self.advance()), lambda: self.advance(12 * 3600)], [12, 30, 30, 30])):
            with self.subTest(found=found):
                self.backlight(12)
                self.at(23)
                self.assertEqual(self.seen(*steps, prepare=lambda: sunshift.atomic_json(sunshift.STATE / laptop.LAPTOP, noted)), found)
        # Set by the user before the next start: theirs (CodeRabbit on 2.4.2).
        self.backlight(40)
        self.at(23)
        self.assertEqual(self.seen(lambda: self.advance(12 * 3600), prepare=lambda: sunshift.atomic_json(sunshift.STATE / laptop.LAPTOP, noted)), [40, 40, 40])
        # Over before the next start.
        self.backlight(12)
        self.at(12)
        self.assertEqual(self.seen(prepare=lambda: sunshift.atomic_json(sunshift.STATE / laptop.LAPTOP, noted))[-1], 70)

    def test_a_screen_that_cannot_be_asked_once_more_is_asked_when_it_is_put_back(self):
        # Re-audit of 2.4.2, F-007: the second call failed, 12 counted as the user's, and the screen stayed dark.
        (self.tmp / 'lowest').write_text('12')
        real, calls = laptop.put, []

        def second_fails(device, count):
            calls.append(count)
            return False if len(calls) == 2 else real(device, count)
        self.patch(laptop, 'put', second_fails)
        self.at(23)
        self.assertEqual(self.seen(lambda: self.advance(12 * 3600)), [12, 70, 70])
        self.assertFalse((sunshift.STATE / laptop.LAPTOP).exists())

    def cut_off(self):
        """The driver stopped at 12, and the run ended before it noted that."""
        (self.tmp / 'lowest').write_text('12')
        self.backlight(12)
        sunshift.atomic_json(sunshift.STATE / laptop.LAPTOP, dict(device='intel_backlight', before=70, low=1, pending=True))

    def test_a_level_that_cannot_be_read_for_a_moment_stays_pending(self):
        # CodeRabbit on 2.4.2: the mark went, and 12 counted as the user's afterwards.
        self.cut_off()
        with mock.patch.object(laptop, 'level', lambda device: None):
            laptop.settle()
        self.assertTrue(laptop.remembered()['pending'])
        laptop.restore()
        self.assertEqual(self.level(), 70)

    def test_a_level_that_cannot_be_read_as_the_dimming_ends_keeps_the_way_back(self):
        # Review of 2.5, F-009: the file went, and the screen stayed at 1 %.
        with mock.patch.object(laptop, 'level', wraps=laptop.level) as level:
            laptop.lower()
            self.assertEqual(self.level(), 1)
            level.side_effect = lambda device: None
            self.assertIsNone(laptop.restore())
            self.assertEqual(laptop.remembered()['before'], 70)
            level.side_effect = None
            laptop.restore()
        self.assertEqual((self.level(), laptop.remembered()), (70, None))

    def test_a_screen_replaced_by_another_is_forgotten(self):
        # Kept for good, the file would keep the new screen from being dimmed.
        old = dict(device='old_backlight', before=70, low=1)
        for pending in ({}, dict(pending=True)):
            with self.subTest(pending=pending):
                sunshift.atomic_json(sunshift.STATE / laptop.LAPTOP, old | pending)
                with mock.patch.object(sunshift, 'panel_device', lambda: None):  # nobody says so: kept
                    laptop.restore()
                self.assertEqual(laptop.remembered(), old | pending)
                self.assertIsNone(laptop.restore())
                self.assertIsNone(laptop.remembered())

    def test_a_level_that_cannot_be_read_after_an_idle_dimmer_is_looked_at_again(self):
        follower = laptop.Laptop()
        follower.low, follower.held = False, dict(device='intel_backlight', before=70, low=1, held=10)
        with mock.patch.object(laptop, 'level', lambda device: None):
            self.assertFalse(follower.step(False))
        self.assertEqual(follower.held['held'], 10)
        self.backlight(1)
        self.assertTrue(follower.step(False))
        self.assertEqual(self.level(), 70)

    def test_a_level_that_cannot_be_read_right_after_it_was_set_stays_pending(self):
        (self.tmp / 'lowest').write_text('12')
        real, looks = laptop.level, []

        def second_fails(device):
            looks.append(device)
            return None if len(looks) == 2 else real(device)
        with mock.patch.object(laptop, 'level', second_fails):
            laptop.lower()
        self.assertEqual(self.level(), 12)
        laptop.restore()
        self.assertEqual(self.level(), 70)

    def test_a_change_that_arrives_after_a_failed_call_is_put_back_also_from_the_drivers_own_lowest(self):
        # CodeRabbit on 2.4.2: brightnessctl was given up on, the change came all the same, and the driver made 0 or 12 of it.
        real = laptop.put
        for lowest in (0, 12):
            with self.subTest(lowest=lowest):
                (self.tmp / 'lowest').write_text(str(lowest))
                self.backlight(70)
                with mock.patch.object(laptop, 'put', lambda device, count: False):
                    laptop.lower()
                self.backlight(lowest)
                # Asked once more, the driver of this screen makes the same of it.
                with mock.patch.object(laptop, 'put', lambda device, count, lowest=lowest: real(device, lowest if count == 1 else count)):
                    laptop.restore()
                self.assertEqual(self.level(), 70)

    def test_a_level_of_the_users_that_cannot_be_put_back_at_once_is_the_one_to_go_back_to(self):
        # CodeRabbit on 2.4.2: asked whether 30 was the driver's, the 30 did not come back, and at the end it was 70.
        self.cut_off()
        self.backlight(30)
        real, refuse = laptop.put, [True]

        def put(device, count):
            return False if count == 30 and refuse else real(device, count)
        with mock.patch.object(laptop, 'put', put):
            laptop.settle()
            self.assertEqual(self.level(), 12)
            refuse.clear()
            laptop.restore()
        self.assertEqual(self.level(), 30)

    def test_a_level_that_cannot_be_read_while_asking_stays_pending(self):
        # cubic on 2.4.2.
        real = laptop.level
        for blind in (2, 3):
            with self.subTest(blind=blind):
                self.cut_off()
                looks = []

                def level(device, looks=looks, blind=blind):
                    looks.append(device)
                    return None if len(looks) == blind else real(device)
                with mock.patch.object(laptop, 'level', level):
                    laptop.settle()
                self.assertTrue(laptop.remembered()['pending'])
                laptop.restore()
                self.assertEqual(self.level(), 70)

    def test_a_full_disk_does_not_keep_the_screen_dark_nor_the_end_from_going_on(self):
        # CodeRabbit on 2.4.2: the error went on through restore(), and the colours were not reset.
        self.cut_off()

        def full(*args, **more):
            raise OSError(28, 'No space left on device')
        with mock.patch.object(sunshift, 'atomic_json', full):
            laptop.restore()
        self.assertEqual(self.level(), 70)

    def test_a_level_that_cannot_be_taken_back_either_stays_remembered(self):
        # CodeRabbit on 2.4.2: neither noted nor put back, and the way back was deleted.
        real, writes = sunshift.atomic_json, []

        def full(path, data, *rest, **more):
            writes.append(data)
            if len(writes) == 2:
                (self.tmp / 'refuse').touch()
                raise OSError(28, 'No space left on device')
            return real(path, data, *rest, **more)
        with mock.patch.object(sunshift, 'atomic_json', full), self.assertRaises(OSError):
            laptop.lower()
        self.assertEqual(self.level(), 1)
        (self.tmp / 'refuse').unlink()
        laptop.restore()
        self.assertEqual(self.level(), 70)

    def test_a_level_that_cannot_be_noted_is_taken_back(self):
        real, writes = sunshift.atomic_json, []

        def full(path, data, *rest, **more):
            if path.name == laptop.LAPTOP:
                writes.append(data)
                if len(writes) == 2:
                    raise OSError(28, 'No space left on device')
            return real(path, data, *rest, **more)
        self.patch(sunshift, 'atomic_json', full)
        with self.assertRaises(OSError):
            laptop.lower()
        self.assertEqual(self.level(), 70)
        self.assertFalse((sunshift.STATE / laptop.LAPTOP).exists())  # else a level of the user's gave way to it later (re-audit, F-016)

    def test_a_screen_of_few_levels_with_a_lowest_of_its_own(self):
        (self.tmp / 'lowest').write_text('1')
        self.backlight(7)
        (self.device / 'max_brightness').write_text('10')
        self.at(23)
        self.assertEqual(self.seen(lambda: self.advance(12 * 3600)), [1, 7, 7])

    def test_what_cannot_be_set_changes_nothing(self):
        self.at(23)
        (self.tmp / 'refuse').touch()
        self.assertEqual(self.seen(self.advance), [70, 70, 70])
        self.assertEqual(len(self.asked()), 1, 'not again in every round')
        self.assertFalse((sunshift.STATE / laptop.LAPTOP).exists())
        self.patch(sunshift, 'panel_device', lambda: None)
        self.assertEqual(self.seen(self.advance), [70, 70, 70])
        self.assertEqual(len(self.asked()), 1)

    def test_what_cannot_be_put_back_is_tried_again_soon(self):
        # Review: one refused call (another session in front, a slow logind) left the screen dark for the session.
        self.at(23)
        waits = []

        def refused():
            (self.tmp / 'refuse').touch()
            self.advance(12 * 3600)

        def again():
            waits.append(self.rounds[-1].seconds)
            (self.tmp / 'refuse').unlink()
            self.advance(60)
        self.assertEqual(self.seen(refused, again, self.advance), [1, 1, 70, 70, 70])
        self.assertLessEqual(waits[0], sunshift.LOOK_AGAIN)

    def test_a_refusal_that_lasts_is_not_asked_every_two_seconds(self):
        self.at(23)

        def refused():
            (self.tmp / 'refuse').touch()
            self.advance(12 * 3600)
        self.seen(refused, *[lambda: self.advance(2)] * 60)
        self.assertLess(len(self.asked()), 14)

    def test_a_lowering_that_arrives_late_is_put_back_too(self):
        # Review: given up on after three seconds, but carried out all the same.
        real = laptop.put

        def late(device, count):
            real(device, count)
            return count != 1
        self.patch(laptop, 'put', late)
        self.at(23)
        self.assertEqual(self.seen(lambda: self.advance(12 * 3600)), [1, 70, 70])

    def test_an_idle_dimmer_that_comes_back_after_the_dimming_ended(self):
        # Review: hypridle saved the 1 %, set 10, and put the 1 back once the user was there again, by then in the day.
        self.at(23)
        self.assertEqual(self.seen(lambda: (self.backlight(10), self.advance()), lambda: self.advance(12 * 3600),
                                   lambda: (self.backlight(1), self.advance()), self.advance), [1, 10, 10, 70, 70, 70])
        # It waits for the kernel's word on the backlight, not by looking every two seconds all day.
        self.assertEqual([(r.screens, r.seconds > sunshift.LOOK_AGAIN) for r in self.rounds[2:4]], [(1, True), (0, True)])
        # Refused in that moment: tried again.
        self.at(23)

        def back():
            (self.tmp / 'refuse').touch()
            self.backlight(1)
            self.advance()

        def works():
            (self.tmp / 'refuse').unlink()
            self.advance(60)
        self.assertEqual(self.seen(lambda: (self.backlight(10), self.advance()), lambda: self.advance(12 * 3600), back, works), [1, 10, 10, 1, 70, 70])
        # A level of the user's own that goes elsewhere is theirs, all the way down.
        self.at(23)
        self.assertEqual(self.seen(lambda: (self.backlight(30), self.advance()), lambda: self.advance(12 * 3600),
                                   lambda: (self.backlight(20), self.advance()), lambda: (self.backlight(0), self.advance())), [1, 30, 30, 20, 0, 0])

    def test_darker_is_darker_and_brighter_is_brighter_while_it_is_down(self):
        # Review: Brightness taking over from the bedtime or a profile brought the laptop's 70 % back at one step darker.
        def step(direction):
            return lambda: (sunshift.step_brightness(direction), self.advance())
        self.at(23)
        self.assertEqual(self.seen(step('down'), step('down'), lambda: self.advance(12 * 3600)), [1, 1, 1, 70, 70])
        self.assertEqual(sunshift.load_config()['brightness'], 50)
        self.at(12)
        self.assertEqual(self.seen(self.candlelight, step('down'), step('up'), step('up'), config=dict(laptop_low=True)), [70, 1, 1, 70, 70, 70])

    def test_a_laptop_screen_that_stays_neutral_is_left_alone(self):
        self.at(23)
        self.assertEqual(self.seen(self.advance, config=LATE | dict(neutral_screens=['eDP-1'])), [70, 70, 70])
        self.assertEqual(self.seen(self.advance, config=LATE | dict(neutral_screens=['DP-1'])), [1, 1, 70])

    def test_a_pause_with_broken_settings_brings_it_back(self):
        self.at(23)

        def broken():
            (sunshift.CONFIG / 'config.json').write_text('{')
            sunshift.atomic_json(sunshift.STATE / 'pause.json', dict(until=-1))
            self.advance()
        self.assertEqual(self.seen(broken, self.advance), [1, 70, 70, 70])

    def test_a_level_of_the_users_stays_after_the_bar_crashed(self):
        self.at(23)
        self.assertEqual(self.seen(lambda: (self.backlight(30), self.advance())), [1, 30, 30])
        self.assertEqual(self.seen(self.advance), [30, 30, 30])

    def test_the_next_nights_dimming_is_set_though_the_computer_went_off_in_the_last_one(self):
        # Review of 2.5: turned up during the dimming, then switched off; started again in the next night's bedtime, the
        # note of the night before counted as this one's, and the screen stayed bright.
        self.at(23)
        self.assertEqual(self.seen(lambda: (self.backlight(40), self.advance())), [1, 40, 40])
        self.advance(1800)  # the same night: the user's level stays
        self.assertEqual(self.seen(), [40, 40])
        self.advance(23 * 3600)
        self.assertEqual(self.seen(lambda: self.advance(12 * 3600)), [1, 40, 40])
        # Still at Sunshift's own level: the way back is the one from before.
        self.at(23)
        self.backlight(70)
        (self.tmp / 'refuse').unlink(missing_ok=True)
        self.end_signal = signal.SIGUSR1
        self.assertEqual(self.seen(), [1, 1])
        self.advance(24 * 3600)
        self.end_signal = signal.SIGTERM
        self.assertEqual(self.seen(lambda: self.advance(12 * 3600)), [1, 70, 70])

    def test_a_dimming_another_profile_took_over_is_still_the_same_after_a_restart(self):
        self.at(12)
        self.assertEqual(self.seen(self.candlelight, lambda: (self.backlight(30), self.advance(600)), lambda: (sunshift.profile_action('late-night'), self.advance(5)),
                                   config=dict(laptop_low=True)), [70, 1, 30, 30, 30])
        self.assertEqual(self.seen(config=dict(laptop_low=True)), [30, 30])

    def test_a_dimming_with_no_known_start_never_makes_a_note_too_old(self):
        for profile, late in ((None, False), (dict(started=None), False), (dict(started=5), True)):
            with self.subTest(profile=profile):
                self.assertEqual(laptop.began(profile, late, 50, []), 0)
        self.assertEqual(laptop.began(dict(started=5), False, 50, []), 5)
        self.assertEqual(laptop.began(dict(started=5000), True, 90000, [(80000, 'sunset', None), (100000, 'sunrise', None)]), 5000)
        self.assertEqual(laptop.since(dict(device='x')), float('inf'))

    def test_what_cannot_be_put_back_is_tried_again_at_the_next_start(self):
        self.at(23)
        self.assertEqual(self.seen((self.tmp / 'refuse').touch), [1, 1, 1])
        (self.tmp / 'refuse').unlink()
        self.at(12)
        self.assertEqual(self.seen(), [70, 70])

    def test_across_a_reload_it_stays_down_and_the_next_process_finds_the_way_back(self):
        self.at(23)
        self.end_signal = signal.SIGUSR1
        self.assertEqual(self.seen(), [1, 1])
        self.end_signal = signal.SIGTERM
        self.assertEqual(self.seen(self.advance, lambda: self.advance(12 * 3600)), [1, 1, 70, 70])
        # Changed between the two: theirs.
        self.at(23)
        self.end_signal = signal.SIGUSR1
        self.assertEqual(self.seen(), [1, 1])
        self.backlight(20)
        self.end_signal = signal.SIGTERM
        self.assertEqual(self.seen(self.advance), [20, 20, 20])

    def test_a_dimming_that_ended_while_nothing_ran_is_put_right_at_the_start(self):
        self.at(23)
        self.end_signal = signal.SIGUSR1
        self.seen()
        self.at(12)
        self.end_signal = signal.SIGTERM
        self.assertEqual(self.seen(), [70, 70])

    def test_a_state_folder_that_cannot_be_written_does_not_keep_the_colours_from_the_reset(self):
        self.at(23)
        real = laptop.Path.unlink

        def refused(path, missing_ok=False):
            if path.name == laptop.LAPTOP:
                raise PermissionError(13, 'Permission denied')
            real(path, missing_ok=missing_ok)
        self.patch(laptop.Path, 'unlink', refused)
        self.assertEqual(self.seen(), [1, 70])
        self.assertIn(('identity',), self.sent[-3:])

    def test_a_damaged_file_is_dropped(self):
        for text in ('{', '[]', '{"device": "../x", "before": 5, "low": 0}', '{"device": "intel_backlight", "before": "70", "low": 0}',
                     '{"device": "intel_backlight", "before": -1, "low": 70}'):
            with self.subTest(text=text):
                sunshift.STATE.mkdir(parents=True, exist_ok=True)
                (sunshift.STATE / laptop.LAPTOP).write_text(text)
                laptop.restore()
                self.assertEqual((self.level(), self.asked()), (70, []))
                self.assertFalse((sunshift.STATE / laptop.LAPTOP).exists())

    def test_quit_with_a_process_that_died_puts_it_back(self):
        self.at(23)
        self.end_signal = signal.SIGUSR1
        self.seen()
        self.patch(sunshift, 'daemon_runs', lambda: False)
        sunshift.quit_sunshift()
        self.assertEqual(self.level(), 70)

    def test_the_panel_offers_it_only_with_a_screen_that_can_be_set(self):
        self.assertTrue(sunshift.panel_data()['laptop'])
        with mock.patch.object(sunshift, 'BACKLIGHT', self.tmp / 'none'):
            self.assertFalse(sunshift.panel_data()['laptop'])
        with mock.patch.object(shutil, 'which', lambda name: None):
            self.assertFalse(sunshift.panel_data()['laptop'])


@unittest.skipUnless(shutil.which('node') and shutil.which('flock'), 'node or flock is not installed')
class LeftBehind(test_service.Teardown):
    """The plugin switched off or removed, or the bar gone: the service's own command puts it back."""

    def setUp(self):
        super().setUp()
        self.quickly()
        self.device = self.tmp / 'class/intel_backlight'
        self.device.mkdir(parents=True)
        (self.fake / 'brightnessctl').write_text(f'#!/bin/sh\necho "$*" >> {self.tmp}/set\necho "$5" > {self.tmp}/class/"$3"/brightness\n')
        (self.fake / 'brightnessctl').chmod(0o755)
        self.command = self.command.replace('/sys/class/backlight', str(self.tmp / 'class'))
        self.saved = self.tmp / 'laptop.json'

    def left(self, now, **saved):
        (self.device / 'brightness').write_text(f'{now}\n')
        sunshift.atomic_json(self.saved, dict(dict(device='intel_backlight', before=700, low=0), **saved))
        (self.tmp / 'set').unlink(missing_ok=True)
        self.run_it()
        self.assertFalse(self.saved.exists())
        return int((self.device / 'brightness').read_text())

    def test_it_is_put_back_unless_the_user_changed_it(self):
        self.assertEqual(self.left(0), 700)
        self.assertEqual(self.left(3, low=3), 700)
        self.assertEqual(self.left(300), 300)
        self.assertEqual(self.left(0, device='../intel_backlight'), 0)
        self.assertFalse((self.tmp / 'set').exists())

    def test_what_was_refused_is_tried_again_and_kept_for_the_next_start(self):
        works = (self.fake / 'brightnessctl').read_text()
        (self.fake / 'brightnessctl').write_text(f'#!/bin/sh\necho x >> {self.tmp}/tries\nexit 1\n')
        (self.device / 'brightness').write_text('0\n')
        sunshift.atomic_json(self.saved, dict(device='intel_backlight', before=700, low=0))
        self.run_it()
        self.assertTrue(self.saved.exists())
        self.assertEqual((self.tmp / 'tries').read_text().split(), ['x'] * 3)
        (self.fake / 'brightnessctl').write_text(works.replace('#!/bin/sh\n', f'#!/bin/sh\n[ -e {self.tmp}/once ] || {{ : > {self.tmp}/once; exit 1; }}\n'))
        self.assertEqual(self.left(0), 700)

    def test_a_level_that_cannot_be_read_is_kept_for_the_next_start(self):
        # Review of 2.5, F-009.
        for pending in ({}, dict(pending=True)):
            with self.subTest(pending=pending):
                sunshift.atomic_json(self.saved, dict(device='intel_backlight', before=700, low=0, **pending))
                before = self.saved.read_text()
                (self.device / 'brightness').unlink(missing_ok=True)
                self.run_it()
                self.assertEqual(self.saved.read_text(), before)
                self.assertFalse((self.tmp / 'set').exists())
        self.assertEqual(self.left(0), 700)

    def test_a_level_that_cannot_be_read_once_never_costs_the_way_back(self):
        # Re-audit of 2.5, F-009: one look failed and the next worked, so the file went and the screen stayed dark. The
        # driver here goes no lower than 3; `cat` fails at one look (or two in a row), whichever that is.
        (self.fake / 'cat').write_text(f'#!/bin/sh\necho x >> {self.tmp}/looks\nn=$(wc -l < {self.tmp}/looks)\n'
                                       f'[ "$n" -ge "$FROM" ] && [ "$n" -le "$TO" ] && exit 1\nexec /usr/bin/cat "$@"\n')
        (self.fake / 'cat').chmod(0o755)
        # Only the part about the laptop, as it stands there: the whole command takes half a second each time.
        part = self.command[self.command.index('l="${3%/*}/laptop.json"'):self.command.index('s="${XDG_RUNTIME_DIR')]

        def put_back():
            subprocess.run(['sh', '-c', part, 'part', '', '', str(self.lock)], check=True, timeout=30,
                           env=dict(os.environ, PATH=f'{self.fake}:{os.environ["PATH"]}'))
        works = f'#!/bin/sh\n[ "$5" -lt 3 ] && set -- 1 2 3 4 3\necho "$5" > {self.device}/brightness\n'
        refuses = f'#!/bin/sh\n[ "$5" -lt 3 ] && {{ echo 3 > {self.device}/brightness; exit 0; }}\nexit 1\n'
        for driver in (works, refuses):
            (self.fake / 'brightnessctl').write_text(driver)
            for level, saved in ((3, dict(low=3)), (3, dict(low=0, pending=True)), (300, dict(low=0, pending=True))):
                for first in range(1, 9):
                    for last in (first, first + 1) if first < 4 else (first,):
                        if driver is refuses and level == 300 and first == 2:
                            continue  # brought to 3, not seen there and refused the way back: nobody can tell any more
                        with self.subTest(refuses=driver is refuses, level=level, saved=saved, first=first, last=last):
                            (self.tmp / 'looks').unlink(missing_ok=True)
                            (self.device / 'brightness').write_text(f'{level}\n')
                            sunshift.atomic_json(self.saved, dict(device='intel_backlight', before=700) | saved)
                            with mock.patch.dict(os.environ, FROM=str(first), TO=str(last)):
                                put_back()
                            if self.saved.exists():
                                kept = json.loads(self.saved.read_text())  # whole, and it still says the way back
                                self.assertIn(kept['before'], (700,) if level == 3 else (700, 300))
                                (self.fake / 'brightnessctl').write_text(works)  # the next time everything answers
                                with mock.patch.dict(os.environ, FROM='99', TO='99'):
                                    put_back()
                                (self.fake / 'brightnessctl').write_text(driver)
                            self.assertFalse(self.saved.exists())
                            self.assertEqual(int((self.device / 'brightness').read_text()), 700 if level == 3 else 300)

    def test_a_level_set_between_two_tries_stays(self):
        (self.fake / 'brightnessctl').write_text(f'#!/bin/sh\necho x >> {self.tmp}/tries\necho 40 > {self.device}/brightness\nexit 1\n')
        (self.device / 'brightness').write_text('0\n')
        sunshift.atomic_json(self.saved, dict(device='intel_backlight', before=700, low=0))
        self.run_it()
        self.assertEqual(((self.tmp / 'tries').read_text().split(), self.saved.exists()), (['x'], False))

    def test_nothing_saved_nothing_set(self):
        (self.device / 'brightness').write_text('0\n')
        self.run_it()
        self.assertFalse((self.tmp / 'set').exists())


# The tests of the command itself run in test_service.py, not a second time here.
for name in [name for name in dir(test_service.Teardown) if name.startswith('test_')]:
    setattr(LeftBehind, name, None)
