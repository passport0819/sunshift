"""What the panel decides (PanelRules.js), run with node on plain values: each rule on the cases that tell it apart."""
import shutil
import unittest

from common import library, run_node

RULES = library('PanelRules.js', 'Rules')
NOT_RUNNING = 'Sunshift is not running.'


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Rules(unittest.TestCase):
    def js(self, expression):
        return run_node(RULES + f'console.log(JSON.stringify({expression}))')

    def test_start_is_offered_for_a_quit_or_dead_sunshift_when_the_bar_can_start_it(self):
        # canStart(stopped, barError, notRunningText, hasService, oldService)
        cases = [(True, '', True, False), (False, NOT_RUNNING, True, False), (False, '', True, False),
                 (False, 'no colours', True, False), (True, '', False, False), (True, '', True, True), (False, NOT_RUNNING, False, False)]
        said = self.js('[' + ', '.join(f'Rules.canStart({str(a).lower()}, "{b}", "{NOT_RUNNING}", {str(c).lower()}, {str(d).lower()})'
                                       for a, b, c, d in cases) + ']')
        self.assertEqual(said, [True, True, False, False, False, False, False])

    def test_the_first_start_needs_a_loaded_file_that_reads_with_no_place_and_no_wish_to_wait(self):
        said = self.js('[Rules.settingsNeeded(true, {}, false), Rules.settingsNeeded(false, {}, false), '
                       'Rules.settingsNeeded(true, { location: { name: "Bern" } }, false), Rules.settingsNeeded(true, {}, true), '
                       'Rules.settingsNeeded(true, { place_later: true }, false), Rules.settingsNeeded(true, { place_later: false }, false)]')
        self.assertEqual(said, [True, False, False, False, False, True])
        self.assertEqual(self.js('[{}, { config_unreadable: true }, { config_unreadable: false }, null].map(Rules.configUnreadable)'),
                         [False, True, False, False])

    def test_a_status_is_fresh_while_the_service_runs_or_when_it_is_young(self):
        # isFresh(s, serviceRuns, nowSeconds, staleAfter): the program writes its status only when it changes.
        said = self.js('[Rules.isFresh({ updated: 100 }, true, 1000, 12), Rules.isFresh({ updated: 100 }, false, 112, 12), '
                       'Rules.isFresh({ updated: 100 }, false, 113, 12), Rules.isFresh({}, false, 100, 12), '
                       'Rules.isFresh({ updated: "100" }, false, 105, 12), Rules.isFresh({ updated: 100 }, undefined, 1000, 12)]')
        self.assertEqual(said, [True, True, False, False, True, False])

    def test_the_bar_takes_nothing_from_a_status_that_is_not_fresh(self):
        status = '{ paused: true, temperature: 3400, phase: "evening", brightness: 60, brightness_by: "late", profile: "Reading", ' \
                 'app: "mpv", night: 3800, day: 6500, wheel: "hold", held: 3000, late: true, preview: { temperature: 2700 } }'
        fresh, stale = self.js(f'[Rules.barFacts({status}, true, "{NOT_RUNNING}"), Rules.barFacts({status}, false, "{NOT_RUNNING}")]')
        self.assertEqual(fresh, dict(stopped=False, stoppedError='', error='', paused=True, temperature=3400, phase='evening',
                                     brightness=60, brightnessBy='late', profile='Reading', app='mpv', night=3800, day=6500,
                                     wheel='hold', held=3000, late=True, preview=2700))
        self.assertEqual(stale, dict(stopped=False, stoppedError='', error=NOT_RUNNING, paused=False, temperature=0, phase='',
                                     brightness=100, brightnessBy='', profile='', app='', night=0, day=0, wheel='evening',
                                     held=0, late=False, preview=0))

    def test_quit_is_quit_whatever_the_age_and_its_error_is_kept_apart(self):
        said = self.js(f'[true, false].map(f => Rules.barFacts({{ stopped: true, error: "colours not reset", temperature: 3000 }}, f, "{NOT_RUNNING}"))')
        for facts in said:
            self.assertEqual((facts['stopped'], facts['stoppedError'], facts['error']), (True, 'colours not reset', ''))
        # A program that died with an error of its own is not running, and the error is not the news.
        self.assertEqual(self.js(f'Rules.barFacts({{ error: "boom" }}, false, "{NOT_RUNNING}").error'), NOT_RUNNING)
        self.assertEqual(self.js(f'Rules.barFacts({{ error: "boom" }}, true, "{NOT_RUNNING}").error'), 'boom')

    def test_the_open_panel_reads_again_for_a_change_it_shows_only_while_it_is_open(self):
        self.assertEqual(self.js('[Rules.readsAgain("a", "b", true), Rules.readsAgain("a", "a", true), Rules.readsAgain("a", "b", false)]'),
                         [True, False, False])

    def test_the_temperature_shown_is_the_bars_then_the_datas_then_none(self):
        said = self.js('[Rules.shownTemperature(3400, { temperature: 5000 }), Rules.shownTemperature(0, { temperature: 5000 }), '
                       'Rules.shownTemperature(0, { temperature: null }), Rules.shownTemperature(0, {}), Rules.shownTemperature(0, { temperature: "4500" })]')
        self.assertEqual(said, [3400, 5000, 0, 0, 4500])

    def test_the_mark_on_the_curve_stays_within_the_day(self):
        said = self.js('[{ now_minute: 725 }, { now_minute: -5 }, { now_minute: 1500 }, { now_minute: "x" }, {}, null].map(Rules.nowMinute)')
        self.assertEqual(said, [725, 0, 1440, 0, 0, 0])

    def test_the_hold_slider_takes_the_programs_range_else_its_old_one(self):
        self.assertEqual(self.js('[Rules.holdRange({}), Rules.holdRange({ hold: { minimum: 1200, maximum: 6000, step: 50 } }), Rules.holdRange(null)]'),
                         [dict(minimum=1000, maximum=6500, step=100), dict(minimum=1200, maximum=6000, step=50), dict(minimum=1000, maximum=6500, step=100)])

    def test_the_switch_shows_the_side_clicked_else_what_rules_the_screen(self):
        # side, paused, holding: true colours with nothing running, a pause before a held colour, a click before both.
        said = self.js('[["", false, false], ["", false, true], ["", true, true], ["", true, false], ["own", false, false], ["own", true, true], '
                       '["true", false, true]].map(a => Rules.ownColour(...a))')
        self.assertEqual(said, [False, True, False, False, True, True, False])

    def test_what_comes_after_a_pause_over_a_held_colour(self):
        # The held colour only when it lasts longer than the pause; one that ends first, or with it, gives way to the schedule.
        said = self.js('[[900, 2000], [2000, 900], [900, 900], [900, -1], [-1, 900]].map(([pause, hold]) => Rules.afterPause('
                       '{ paused: true, until: pause, profile: { key: "hold", until: hold, until_text: "until 20:00" } }))')
        self.assertEqual(said, ['hold', 'schedule', 'schedule', 'hold', 'hold'])
        said = self.js('[{}, null, { paused: true, until: 900 }, { paused: false, profile: { key: "hold", until: -1, until_text: "x" } }, '
                       '{ paused: true, until: 900, profile: { key: "reading", until: 2000, until_text: "x" } }, '
                       '{ paused: true, until: 900, profile: { key: "hold", until: 0, until_text: "" } }].map(Rules.afterPause)')
        self.assertEqual(said, [''] * 6)

    def test_a_sun_time_moves_in_steps_up_to_six_hours_and_fixed_times_without_a_limit(self):
        said = self.js('[Rules.offsetMayMove(true, true, 330, 30), Rules.offsetMayMove(true, true, 360, 30), Rules.offsetMayMove(true, true, -330, -30), '
                       'Rules.offsetMayMove(true, true, -360, -30), Rules.offsetMayMove(true, true, 360, -30), Rules.offsetMayMove(true, false, 360, 30), '
                       'Rules.offsetMayMove(false, false, 0, 30), Rules.offsetMayMove(false, true, 0, -30), Rules.offsetMayMove(true, true, "300", 30)]')
        self.assertEqual(said, [True, False, True, False, True, True, False, False, True])

    def test_a_slider_rests_before_the_answer_and_with_nothing_to_choose(self):
        self.assertEqual(self.js('[Rules.sliderEnabled(true, 4000, 1000), Rules.sliderEnabled(false, 4000, 1000), Rules.sliderEnabled(true, 1000, 1000), '
                                 'Rules.sliderEnabled(true, 900, 1000)]'), [True, False, False, False])

    def test_the_late_colour_slider_is_never_cooler_than_the_evening_colour(self):
        said = self.js('[{ night: 4000, bedtime_night: 2700 }, { night: 1000, bedtime_night: 1000 }, { night: 3000, bedtime_night: 3500 }, '
                       '{}, { night: 4000 }].map(Rules.bedtimeColour)')
        self.assertEqual(said[0], dict(minimum=1000, maximum=4000, ceiling=4000, value=2700))
        self.assertEqual(said[1], dict(minimum=1000, maximum=1100, ceiling=1000, value=1000))  # long enough to be a slider; nothing to choose
        self.assertEqual(said[2], dict(minimum=1000, maximum=3000, ceiling=3000, value=3000))
        self.assertEqual(said[3], dict(minimum=1000, maximum=4000, ceiling=4000, value=2700))
        self.assertEqual(said[4], dict(minimum=1000, maximum=4000, ceiling=4000, value=2700))

    def test_a_search_text_that_starts_with_a_dash_is_text_and_no_option(self):
        said = self.js('[Rules.searchArgs("-x", false, false), Rules.searchArgs("Bern", true, false), '
                       'Rules.searchArgs("Bern", true, true), Rules.searchArgs(undefined, false, true)]')
        self.assertEqual(said, [['locate', '--offline', '--', '-x'], ['locate', '--online', '--no-osm', '--', 'Bern'],
                                ['locate', '--online', '--', 'Bern'], ['locate', '--offline', '--', '']])

    def test_the_search_while_typing_never_goes_online(self):
        self.assertEqual(self.js('Rules.liveArgs("-b")'), ['locate', '--live', '--offline', '--', '-b'])

    def test_the_switches_that_send_something_wait_for_what_the_file_says(self):
        # (loaded, consentUnknown, locating) for OpenStreetMap (both buttons), Wi-Fi Off and Wi-Fi On.
        grid = [(True, False, False), (False, False, False), (True, True, False), (True, True, True), (True, False, True)]
        said = [self.js(f'[Rules.osmSwitchEnabled({a}, {b}), Rules.wifiOffEnabled({a}, {b}, {c}), Rules.wifiOnEnabled({a}, {b}, {c})]'.replace('True', 'true').replace('False', 'false'))
                for a, b, c in grid]
        self.assertEqual(said, [[True, True, True], [False, False, False], [False, False, False],
                                [False, True, False],   # a lookup that runs can still be ended with Off
                                [True, True, False]])   # and On waits for it

    def test_only_an_error_is_shown_in_full_on_the_state_line(self):
        self.assertEqual(self.js('["", "colours not reset", null, undefined].map(Rules.stateLineFull)'), [False, True, False, False])
