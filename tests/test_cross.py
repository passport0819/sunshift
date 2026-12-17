"""What the panel's JavaScript and the program decide twice, held to one answer: the evening colour's and the hold's range,
the steps of the wheel over the bar icon, how far a sun time may be moved, the late colour, when a status is too old."""
import shutil
import unittest
from unittest import mock

from common import TempCase, library, run_node, sunshift

LOGIC = library('ServiceLogic.js', 'L')
RULES = library('PanelRules.js', 'Rules')


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Cross(TempCase):
    def js(self, expression):
        return run_node(LOGIC + RULES + f'console.log(JSON.stringify({expression}))')

    def test_the_ranges_are_the_programs(self):
        hold = dict(sunshift.HOLD)
        self.assertEqual(self.js('L.NIGHT'), hold)
        self.assertEqual(self.js('Rules.HOLD_RANGE'), hold)
        self.assertEqual(self.js('Rules.holdRange({})'), hold)
        self.assertEqual(sunshift.panel_data()['hold'], hold)  # what the panel is sent when it asks
        self.assertEqual(self.js('L.MAX_STEPS'), sunshift.MAX_NIGHT_STEPS)

    def test_the_words_the_panel_compares_are_the_programs(self):
        self.assertEqual(self.js('[L.NOT_RUNNING, L.NOT_NEUTRAL]'), [sunshift.NOT_RUNNING, sunshift.NOT_NEUTRAL])

    def test_the_settings_a_missing_value_falls_back_to_are_the_programs_defaults(self):
        self.assertEqual(self.js('[Rules.NIGHT_DEFAULT, Rules.BEDTIME_NIGHT_DEFAULT, Rules.LATE_LOWEST]'),
                         [sunshift.DEFAULT['night'], sunshift.DEFAULT['bedtime_night'], sunshift.HOLD['minimum']])

    def settings(self, **changes):
        return sunshift.validate(changes)

    def test_the_evening_colour_the_wheel_makes_is_what_the_program_saves(self):
        # stepNight is what the bar shows until the program has answered; night_step is the answer.
        days = (4000, 5500, 6500)
        nights = (1000, 1100, 2700, 3800, 4000, 5500, 6500)
        steps = (-55, -3, -1, 1, 2, 7, 40, 55)
        cases = [(day, night, step) for day in days for night in nights if night <= day for step in steps]
        expected = []
        for day, night, step in cases:
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', self.settings(day=day, night=night))
            with mock.patch.object(sunshift, 'sunshift_runs', return_value=False):  # not running: only saved
                expected.append(sunshift.night_step(step)['kelvin'])
        said = self.js('[' + ', '.join(f'L.stepNight({n}, {s}, {d})' for d, n, s in cases) + ']')
        self.assertEqual(said, expected)
        self.assertGreater(len(set(expected)), 10)

    def test_the_colour_the_wheel_holds_by_day_is_what_the_program_holds(self):
        # stepWheel("hold", ...) against wheel_step and the rule that a colour at the day colour or cooler lets go.
        cases = [(day, held, step) for day in (4000, 6500) for held in (0, 1000, 2950, 3000, 3900, 4000) for step in (-9, -1, 1, 3, 40)
                 if held <= day]
        expected = []
        for day, held, step in cases:
            kelvin = sunshift.wheel_step(day if not held else held, step)
            expected.append(day if kelvin >= day else kelvin)
        said = self.js('[' + ', '.join(f'L.stepWheel("hold", 0, {s}, 4000, {d}, {h})' for d, h, s in cases) + ']')
        self.assertEqual(said, expected)

    def test_a_sun_time_may_be_moved_as_far_as_the_program_takes_it(self):
        def taken(offset):
            try:
                return sunshift.validate(dict(sunrise_offset=offset))['sunrise_offset'] == offset
            except ValueError:
                return False
        offsets = range(-390, 391, 30)
        self.assertEqual(self.js('Rules.OFFSET_LIMIT'), max(o for o in offsets if taken(o)))
        self.assertEqual(self.js('Rules.OFFSET_STEP'), 30)
        for offset in offsets:
            if not taken(offset):
                continue
            with self.subTest(offset=offset):
                said = self.js(f'[Rules.offsetMayMove(true, true, {offset}, -30), Rules.offsetMayMove(true, true, {offset}, 30)]')
                self.assertEqual(said, [taken(offset - 30), taken(offset + 30)])

    def test_the_late_colour_the_slider_starts_at_is_the_one_the_program_uses(self):
        for night in (1000, 1100, 2700, 4000, 6500):
            for late in (1000, 2700, 4000, 6500):
                if night > 6500:
                    continue
                config = self.settings(night=night, bedtime_night=late)
                with self.subTest(night=night, late=late):
                    self.assertEqual(self.js(f'Rules.bedtimeColour({{ night: {night}, bedtime_night: {late} }}).value'),
                                     sunshift.late_kelvin(config))

    def test_a_status_is_too_old_after_the_same_seconds_in_the_panel_and_in_the_program(self):
        said = []
        for age in range(0, 16):
            with mock.patch.object(sunshift, 'read_json', return_value=dict(updated=1000.)), \
                 mock.patch.object(sunshift, 'daemon_runs', return_value=False), \
                 mock.patch.object(sunshift.time, 'time', return_value=1000. + age):
                said.append(sunshift.snapshot().get('error') is None)
        fresh = self.js('[' + ', '.join(f'Rules.isFresh({{ updated: 1000 }}, false, {1000 + age}, L.STALE_AFTER)' for age in range(16)) + ']')
        self.assertEqual(fresh, said)
        self.assertEqual(said.count(True), 13)  # 0 to 12 seconds
