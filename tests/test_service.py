"""What Sunshift's service in the bar decides (ServiceLogic.js), run with node, and checks on Service.qml's text."""
import ast
import contextlib
import datetime as dt
import fcntl
import inspect
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from common import ROOT, TempCase, panel_text, program_text, sunshift

LOGIC = (ROOT / 'ServiceLogic.js').read_text()
SERVICE = (ROOT / 'Service.qml').read_text()
DETAILS = (ROOT / 'docs/DETAILS.md').read_text()  # the full list of commands
NOW = 1_800_000_000

COMMANDS = [
    ('toggle', [], ['toggle']), ('resume', [], ['resume']), ('evening', [], ['evening']), ('tomorrow', [], ['tomorrow']),
    ('quit', [], ['quit']),
    ('pause', ['30'], ['pause', '--minutes', '30']), ('pause', ['0'], ['pause', '--minutes', '0']),
    ('extend', ['15'], ['extend', '--minutes', '15']),
    ('brightness', ['up'], ['brightness', 'up']), ('brightness', ['down'], ['brightness', 'down']),
    ('brightness', ['key'], ['brightness', 'key']),
    ('profile', ['reading'], ['profile', 'reading']), ('profile', ['late-night'], ['profile', 'late-night']),
    ('profile', ['off'], ['profile', 'off']),
    ('hold', ['3400', '45'], ['hold', '3400', '--minutes', '45']), ('hold', ['3400', '0'], ['hold', '3400', '--minutes', '0']),
    ('hold', ['3400', 'evening'], ['hold', '3400', '--until', 'evening']),
    ('hold', ['3400', 'tomorrow'], ['hold', '3400', '--until', 'tomorrow']),
    ('holdExtend', ['30'], ['hold', 'extend', '--minutes', '30']), ('holdColour', ['3000'], ['hold', 'colour', '3000']),
    ('holdOff', [], ['hold', 'off']),
    ('set', ['{"night": 3000}'], ['set', '{"night": 3000}']),
    ('appAdd', [], ['app', 'add']), ('appList', [], ['app', 'list']), ('appRemove', ['mpv'], ['app', 'remove', '--', 'mpv']),
    ('appRemove', ['--help'], ['app', 'remove', '--', '--help']),
    ('locate', ['Zürich'], ['locate', '--offline', '--', 'Zürich']), ('locate', ['--online'], ['locate', '--offline', '--', '--online']),
    ('locateOnline', ['8001'], ['locate', '--online', '--', '8001']), ('forgetSearches', [], ['locate', '--forget']),
    ('keys', ['add'], ['keys', 'add']), ('keys', ['remove'], ['keys', 'remove']), ('keys', ['status'], ['keys', 'status']),
    ('indicator', ['hide'], ['indicator', 'hide']), ('indicator', ['show'], ['indicator', 'show']),
    ('indicator', ['status'], ['indicator', 'status']),
    ('preview', ['3400'], ['preview', '3400']), ('preview', ['off'], ['preview', 'off']),
    ('warmer', [], ['warmer']), ('cooler', [], ['cooler']),
    ('screen', ['DP-1', 'neutral'], ['screen', 'DP-1', 'neutral']), ('screen', ['HDMI-A-1', 'follow'], ['screen', 'HDMI-A-1', 'follow']),
    ('screens', [], ['screens']), ('repairSettings', [], ['repair']),
]
REFUSED = [('pause', ['']), ('pause', ['-5']), ('pause', ['1.5']), ('pause', ['x']), ('extend', ['--minutes']),
           ('brightness', ['left']), ('profile', ['--help']), ('profile', ['']), ('hold', ['warm', '30']), ('hold', ['3400', 'never']),
           ('hold', ['3400', '']), ('holdExtend', ['x']), ('holdColour', ['']), ('set', ['night=3000']), ('set', ['3000']),
           ('appRemove', [' ']), ('locate', ['']), ('locateOnline', [' ']), ('keys', ['press']), ('indicator', ['toggle']), ('indicator', ['']), ('daemon', []), ('panel', []),
           ('relocate', []), ('nightlight', ['refresh']), ('preview', ['']), ('preview', ['warm']), ('preview', ['-300']),
           ('preview', ['3400 K']),
           ('screen', ['DP-1', 'off']), ('screen', ['--help', 'neutral']), ('screen', ['', 'follow']), ('screen', ['DP 1', 'neutral'])]


def status(**values):
    return json.dumps(dict(dict(updated=NOW - 2, temperature=3400, brightness=100, paused=False, error=None), **values))


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Logic(unittest.TestCase):
    def test_open_after_one_of_several_bars_goes_away(self):
        # Exercise the fallback used when the shell cannot summon its own bar.
        from common import library, run_node
        body = re.search(r'  function openPanel\(\) \{.*?\n  \}', SERVICE, re.S)[0]
        self.assertIn('Component.onCompleted: Registry.addPanel(root)', panel_text())
        self.assertIn('Component.onDestruction: Registry.removePanel(root)', panel_text())
        script = library('Registry.js', 'Registry') + body + """
const calls = [], root = {shell:null}
const a = {open() { calls.push('a') }}, b = {open() { calls.push('b') }}
const c = {open() { calls.push('c') }}
Registry.addPanel(a); Registry.addPanel(b); Registry.addPanel(c)
Registry.removePanel(b); openPanel()
Registry.removePanel(c); openPanel()
Registry.addPanel(b); Registry.removePanel(a); openPanel()
root.shell = {summon() { calls.push('shell'); return true }}
openPanel()
root.shell = {summon() { return false }}
openPanel()
Registry.removePanel(b)
console.log(JSON.stringify([calls,openPanel()]))
"""
        self.assertEqual(run_node(script), [['c', 'a', 'b', 'shell', 'b'], False])

    def node(self, expression):
        """The value of a JavaScript expression in which L is the service's logic."""
        # QML's own first line (.pragma library) is taken out; the rest is the file as shipped.
        script = 'const Module = require("module"); const fs = require("fs");\n' \
                 'Module._extensions[".js"] = (m, name) => m._compile(fs.readFileSync(name, "utf8").replace(/^\\.pragma library/, ""), name);\n' \
                 f'const L = require({json.dumps(str(ROOT / "ServiceLogic.js"))});\nconsole.log(JSON.stringify({expression}))'
        return json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)

    def test_the_status_file_is_read_again_only_while_missing_or_as_a_fallback(self):
        # Astra on 2.0, A17 idle: the service read the status every 2 seconds besides its watcher. Now the tick reads
        # it while it is missing (a folder not there yet cannot be watched) and every 15th tick (30 s) otherwise.
        due = self.node('[1, 2, 14, 15, 16, 30].map(t => [L.readDue("", t), L.readDue("{}", t), L.readDue(null, t)])')
        self.assertEqual(due, [[True, False, True], [True, False, True], [True, False, True], [True, True, True],
                               [True, False, True], [True, True, True]])
        self.assertEqual(self.node('L.FALLBACK_TICKS'), 15)

    def test_invalid_status_is_ignored_in_the_bar_too(self):
        bad = [dict(temperature=4000, updated=NOW) | {k: value}
               for k, (lo, hi) in sunshift.STATUS_NUMBERS.items() for value in (lo - 1, hi + 1, True, '123')]
        bad += [dict(updated=NOW, temperature=4000, preview=preview) for preview in (
            dict(temperature=3100, until=1e40), dict(temperature=10**6, until=NOW + 10), dict(until=NOW + 10),
            dict(temperature=3100), dict(temperature='3100', until=NOW + 10), {}, [], 5, 'x', True)]
        for state in bad:  # the panel's data and the bar refuse the same
            self.assertFalse(sunshift.status_readable(state), state)
        texts = [json.dumps(s) for s in bad] + ['{"updated":1e999,"temperature":4000}']
        result = self.node(f'{json.dumps(texts)}.map(t => [L.view(t, {NOW}).running, L.statusAnswer(t, {NOW}, true)])')
        self.assertEqual(result, [[False, {}]] * len(texts))
        good = dict(updated=NOW, temperature=4000, preview=dict(temperature=3100, until=NOW+10))
        self.assertEqual(self.node(f'L.statusAnswer({json.dumps(json.dumps(good))}, {NOW}, true)'), good)

    def test_a_brightness_above_100_set_by_someone_else_is_read_and_a_pause_still_ends_by_the_key(self):
        # F-412: hyprsunset takes more than 100 % (max-gamma), and the daemon writes what the screen shows.
        state = dict(updated=NOW, paused=True, temperature=6500, brightness=150)
        self.assertTrue(sunshift.status_readable(state))
        self.assertEqual(self.node(f'L.statusAnswer({json.dumps(json.dumps(state))}, {NOW}, true)'), state)
        self.assertTrue(self.node(f'L.view({json.dumps(json.dumps(state))}, {NOW}, true).paused'))

    def test_wheel_waiting_behind_a_slow_job(self):
        sent, queue = self.service(('run', 'nextJob', 'dropPreview', 'stepWheel', 'stepNext'), """
root.run("set", ["set", "{}"])
stepWheel(1)
stepWheel(2)
root.run("warmer", ["warmer"])
dropPreview()
tick = 2000
stepWheel(-1)
while (replies.length) replies.shift()({ok:true})
return [sent, root.stepQueue]""", 'root.launch = (name, args, done) => { sent.push(args); replies.push(done) }')
        self.assertEqual(sent, [['set', '{}'], ['warmer'], ['cooler', '1', '--asked', '2']])
        self.assertEqual(queue, dict(busy=False, waiting=None))

    def test_the_status_file_is_read_as_the_program_writes_it(self):
        texts = [status(), status(paused=True, temperature=6500), status(updated=NOW - 60),
                 json.dumps(dict(stopped=True, updated=NOW, error=None)),
                 json.dumps(dict(stopped=True, updated=NOW, error=sunshift.NOT_NEUTRAL)), '', '{half', status(brightness=60)]
        views = self.node(f'{json.dumps(texts)}.map(text => L.view(text, {NOW}))')
        running, paused, stale, stopped, not_neutral, empty, broken, dimmed = views
        self.assertEqual(running, dict(stopped=False, running=True, paused=False, temperature=3400, brightness=100, error=''))
        self.assertEqual((paused['running'], paused['paused'], paused['temperature']), (True, True, 6500))
        # The program writes its status every 5 seconds at least: older than that, it died.
        self.assertEqual(stale, dict(stopped=False, running=False, paused=False, temperature=None, brightness=100, error=sunshift.NOT_RUNNING))
        self.assertEqual((stopped['stopped'], stopped['running'], stopped['error']), (True, False, ''))
        self.assertEqual(not_neutral['error'], sunshift.NOT_NEUTRAL)
        self.assertEqual(empty, stale)
        self.assertEqual(broken, stale)
        self.assertEqual(dimmed['brightness'], 60)
        self.assertEqual(self.node('[L.NOT_RUNNING, L.LOCKED, L.PLUGIN_ID, L.NOT_NEUTRAL]'),
                         [sunshift.NOT_RUNNING, sunshift.LOCKED, sunshift.PANEL_IDS[0], sunshift.NOT_NEUTRAL])

    def test_status_answers_like_the_programs_own_command(self):
        for state in (dict(updated=NOW - 2, temperature=3400, error=None), dict(updated=NOW - 600, temperature=3400, error=None),
                      dict(updated=NOW, stopped=True, error=None), dict(updated=NOW, stopped=True, error=sunshift.NOT_NEUTRAL)):
            with self.subTest(state=state):
                answer = self.node(f'L.statusAnswer({json.dumps(json.dumps(state))}, {NOW})')
                if state.get('stopped'):
                    self.assertEqual(answer, dict(stopped=True, error=state['error']))
                elif state['updated'] < NOW - 60:
                    self.assertEqual(answer, dict(state, error=sunshift.NOT_RUNNING))
                else:
                    self.assertEqual(answer, state)
        self.assertEqual(self.node(f'L.statusAnswer("", {NOW})'), dict(error=sunshift.NOT_RUNNING))

    def test_nightlight_status_means_running_and_not_paused(self):
        # Omarchy's own night light says "enabled" for a warm screen; Sunshift for following its schedule, by day too.
        cases = [(status(temperature=6500), True), (status(paused=True, temperature=6500), False),
                 (status(updated=NOW - 60), False), (json.dumps(dict(stopped=True, updated=NOW)), False)]
        for text, enabled in cases:
            with self.subTest(text=text):
                self.assertIs(self.node(f'L.nightlightStatus(L.view({json.dumps(text)}, {NOW}))')['enabled'], enabled)
        self.assertEqual(self.node(f'L.nightlightStatus(L.view({json.dumps(status())}, {NOW}))'), dict(enabled=True, temperature=3400))

    def action(self, action, text, legacy=False):
        return self.node(f'L.nightlightAction({json.dumps(action)}, L.view({json.dumps(text)}, {NOW}), {json.dumps(legacy)})')

    def test_omarchys_night_light_commands_pause_and_resume(self):
        on, paused = status(), status(paused=True)
        off, dead = json.dumps(dict(stopped=True, updated=NOW)), status(updated=NOW - 60)
        hour = ['pause', '--minutes', '60']
        self.assertEqual(self.action('toggle', on), dict(answer='disabled', run=hour, start=False))
        self.assertEqual(self.action('toggle', paused), dict(answer='enabled', run=['resume'], start=False))
        self.assertEqual(self.action('disable', on), dict(answer='disabled', run=hour, start=False))
        self.assertEqual(self.action('disable', paused), dict(answer='disabled', run=None, start=False))  # a pause is kept as it is
        self.assertEqual(self.action('enable', on), dict(answer='enabled', run=None, start=False))
        self.assertEqual(self.action('enable', paused), dict(answer='enabled', run=['resume'], start=False))
        # After Quit, or when the process died: the key and the menu start Sunshift again, and end a pause from before.
        for text in (off, dead):
            self.assertEqual(self.action('toggle', text), dict(answer='enabled', run=['resume'], start=True))
            self.assertEqual(self.action('enable', text), dict(answer='enabled', run=['resume'], start=True))
            self.assertEqual(self.action('disable', text), dict(answer='disabled', run=None, start=False))

    def test_the_service_of_1_9_is_left_in_charge(self):
        # Until "Finish the update": nothing is started or paused from here, only the state is said.
        for action in ('toggle', 'enable', 'disable'):
            self.assertEqual(self.action(action, status(), legacy=True), dict(answer='enabled', run=None, start=False))
            self.assertEqual(self.action(action, status(paused=True), legacy=True), dict(answer='disabled', run=None, start=False))
        self.assertEqual(self.node('["service", "service\\n", "leftovers", "", null].map(L.mayStart)'), [False, False, True, True, True])

    def test_a_daemon_that_dies_is_started_again_later_each_time(self):
        self.assertEqual(self.node('[0, 1, 2, 3, 4, 5, 6, 7, 50, -1, null].map(L.backoffMs)'),
                         [1000, 2000, 4000, 8000, 16000, 32000, 60000, 60000, 60000, 1000, 1000])
        exits = self.node('[{code: 1, wanted: true, failures: 0, ranMs: 500}, {code: 1, wanted: true, failures: 3, ranMs: 500}, '
                          '{code: -1, wanted: true, failures: 0, ranMs: 500}, {code: 3, wanted: true, failures: 2, ranMs: 100}, '
                          '{code: 1, wanted: true, failures: 5, ranMs: 3600000}, {code: 0, wanted: true, failures: 4, ranMs: 500}, '
                          '{code: 1, wanted: false, failures: 4, ranMs: 500}].map(L.afterExit)')
        self.assertEqual(exits[0], dict(restart=True, delayMs=1000, failures=1))
        self.assertEqual(exits[1], dict(restart=True, delayMs=8000, failures=4))
        self.assertEqual(exits[2], dict(restart=True, delayMs=1000, failures=1))   # ended by a signal
        self.assertEqual(exits[3], dict(restart=True, delayMs=4000, failures=3))   # another Sunshift holds the lock
        self.assertEqual(exits[4], dict(restart=True, delayMs=1000, failures=1))   # it ran for an hour: no failed start
        # Asked to end (Quit, or the plugin switched off): it stays off.
        self.assertEqual(exits[5], dict(restart=False, delayMs=0, failures=0))
        self.assertEqual(exits[6], dict(restart=False, delayMs=0, failures=0))

    def test_a_quit_given_up_on_is_started_again(self):
        # leiste-2: `quit` said "it stays on" and took its mark away; the process that ended all the same says so with
        # a code of its own, which is no 0 (off) and no UPDATED, so the bar starts Sunshift again.
        ended = self.node(f'L.afterExit({{code: {sunshift.QUIT_WITHDRAWN}, wanted: true, failures: 0, ranMs: 3600000}})')
        self.assertEqual(ended, dict(restart=True, delayMs=1000, failures=1))

    def test_a_new_version_on_disk_is_started_at_once(self):
        # Gate N3: after `omarchy plugin update` the daemon ends with its own code; the new one starts at once, and
        # that is no failed start.
        self.assertEqual(self.node('L.UPDATED'), sunshift.UPDATED)
        exits = self.node('[{code: L.UPDATED, wanted: true, failures: 3, ranMs: 500}, '
                          '{code: L.UPDATED, wanted: false, failures: 0, ranMs: 500}].map(L.afterExit)')
        self.assertEqual(exits[0], dict(restart=True, delayMs=0, failures=3))
        self.assertEqual(exits[1], dict(restart=False, delayMs=0, failures=0))

    def test_an_old_status_counts_while_the_process_runs(self):
        # Gate N3: the program writes its status only when it changes, so its age says nothing while the bar's own
        # process runs. Without that process (Sunshift 1.9's service, still in charge) the age counts, as before.
        old = status(updated=NOW - 7200)
        self.assertEqual(self.node(f'L.view({json.dumps(old)}, {NOW}, true)'),
                         dict(stopped=False, running=True, paused=False, temperature=3400, brightness=100, error=''))
        self.assertFalse(self.node(f'L.view({json.dumps(old)}, {NOW}, false)')['running'])
        self.assertFalse(self.node(f'L.view({json.dumps(old)}, {NOW})')['running'])
        self.assertTrue(self.node(f'L.view({json.dumps(status())}, {NOW}, false)')['running'])
        stopped = json.dumps(dict(stopped=True, updated=NOW, error=None))
        self.assertFalse(self.node(f'L.view({json.dumps(stopped)}, {NOW}, true)')['running'])
        self.assertEqual(self.node(f'L.statusAnswer({json.dumps(old)}, {NOW}, true)'), json.loads(old))
        self.assertEqual(self.node(f'L.statusAnswer({json.dumps(old)}, {NOW}, false)')['error'], sunshift.NOT_RUNNING)
        self.assertIn('Logic.view(root.statusText, root.now, daemon.running)', SERVICE)
        self.assertIn('Logic.view(statusFile.text(), root.now, daemon.running)', SERVICE)
        self.assertIn('Logic.statusAnswer(statusFile.text(), root.now, daemon.running)', SERVICE)
        self.assertIn('readonly property bool daemonRunning: daemon.running', SERVICE)
        self.assertIn('var fresh = Rules.isFresh(s, !!root.svc && root.svc.daemonRunning === true, ', panel_text())

    def test_what_the_panel_is_told_about_the_update(self):
        base = dict(service=True, finishing=False, error='', check='', checked=True, ownsNightlight=True)
        cases = [({}, ''), (dict(check='service'), 'legacy'), (dict(check='leftovers\n'), 'legacy'),
                 (dict(ownsNightlight=False), 'takeover'), (dict(ownsNightlight=False, checked=False), ''),
                 (dict(check='service', finishing=True), 'finishing'), (dict(check='service', error='The bar did not answer.'), 'failed'),
                 (dict(service=False), 'restart')]
        states = self.node(f'{json.dumps([dict(base, **change) for change, _ in cases])}.map(L.updateState)')
        self.assertEqual(states, [state for _, state in cases])
        # release audit 14.12., A01: the take-over runs its own script, which changes no file
        self.assertEqual(self.node('["service", "leftovers\\n", "", null].map(L.updateScript)'),
                         ['migration/finish-update.sh', 'migration/finish-update.sh', 'migration/take-over.sh', 'migration/take-over.sh'])
        # A02: the outcome waits for the exit code and the error text, in either order
        self.assertEqual(self.node('[L.updateOutcome(-1, "", false), L.updateOutcome(1, "", false), L.updateOutcome(-1, "Error: x", true), '
                                   'L.updateOutcome(1, "Note: y\\nError: The bar did not answer.\\n", true), L.updateOutcome(0, "", true)]'),
                         [None, None, None, 'The bar did not answer.', ''])
        self.assertEqual(self.node('[L.lastError("Stopping\\nError: The bar did not answer.\\n\\n"), L.lastError("")]'),
                         ['The bar did not answer.', 'The update did not finish.'])
        # Final review of 2.1, update-1: the notes of a run (where the earlier hyprsunset.conf went, what stays, a step
        # to do by hand) went to its output, which the bar threw away. They are kept for the panel, without "Note: ".
        self.assertEqual(self.node('L.updateNotes("Note: b\\nNote: c\\n", ["a", "b"])'), ['a', 'b', 'c'])
        self.assertEqual(self.node('[L.updateNotes("\\u001b[1mRemoving x\\u001b[0m\\nNote: a is in b.\\nNote: c stays.\\n"), L.updateNotes(""), '
                                   'L.updateNotes(null), L.updateNotes("A Note: d\\nNote:  \\n")]'),
                         [['a is in b.', 'c stays.'], [], [], []])

    def test_a_new_version_in_the_plugin_folder_asks_for_a_restart(self):
        # L07: after `omarchy plugin update` the files are new but this bar still runs the old panel. A version in
        # share/VERSION or manifest.json that is not the one the bar loaded is named; no difference, or nothing read
        # yet (an empty or missing file, an update still writing), says nothing.
        cases = [('2.1.0', '2.1.0', '2.1.0', ''), ('2.1.0', '2.1.0', '2.2.0', '2.2.0'), ('2.1.0', '2.2.0', '2.1.0', '2.2.0'),
                 ('2.1.0', '2.1.0', '', ''), ('2.1.0', None, None, ''), ('2.1.0', '2.1.0', ' 2.1.0\n', ''),
                 ('2.1.0', '2.3.0', '2.2.0', '2.2.0'), ('', '2.2.0', '2.2.0', ''), ('2.1.0', '2.1.0', '2.0.0', '2.0.0')]
        got = self.node(f'{json.dumps([c[:3] for c in cases])}.map(c => L.newerVersion(c[0], c[1], c[2]))')
        self.assertEqual(got, [c[3] for c in cases])
        base = dict(service=True, finishing=False, error='', check='', checked=True, ownsNightlight=True)
        states = self.node(f'{json.dumps([dict(base, newVersion="2.2.0"), dict(base, newVersion=""), dict(base, newVersion="2.2.0", finishing=True), dict(base, newVersion="2.2.0", check="service")])}.map(L.updateState)')
        self.assertEqual(states, ['restart', '', 'finishing', 'restart'])
        # The service reads the version file beside the manifest and tells the panel.
        self.assertIn('path: root.here + "share/VERSION"', SERVICE)
        self.assertIn('readonly property string newVersion: Logic.newerVersion(root.loadedVersion, root.manifest ? root.manifest.version : "", root.diskVersion)', SERVICE)
        self.assertIn('newVersion: root.newVersion })', SERVICE)

    def test_the_preview_of_the_update_is_read_from_the_scripts_output(self):
        # FEAT-001: finish-update.sh --preview says "Would: <step>" and the notes of the real run; a folder that goes
        # with everything in it is one step, and what is in it is not listed again.
        out = ('Would: Stop the background service of Sunshift 1.9\n'
               'Would: Remove /h/.local/share/sunshift/vendor/astral/sun.py\n'
               'Would: Remove /h/.local/share/sunshift/vendor/astral\n'
               'Would: Remove /h/.local/share/sunshift\n'
               'Would: Remove /h/.local/share/sunshift-other/x\n'
               'Would: Remove /h/.local/bin/sunshift\n'
               'Note: /h/.config/hypr/sunshift.lua is not the shortcut file Sunshift 1.9 wrote, or holds lines of your own, so it stays.\n'
               'No install backup found in /h; removing the files of Sunshift 1.9 only.\n')
        plan = self.node(f'L.updatePlan({json.dumps(out)})')
        self.assertEqual(plan['steps'], ['Stop the background service of Sunshift 1.9',
                                         'Remove /h/.local/share/sunshift and everything in it',
                                         'Remove /h/.local/share/sunshift-other/x', 'Remove /h/.local/bin/sunshift'])
        self.assertEqual(plan['notes'], ['/h/.config/hypr/sunshift.lua is not the shortcut file Sunshift 1.9 wrote, or holds lines of your own, so it stays.'])
        self.assertEqual(self.node('[L.updatePlan(""), L.updatePlan(null), L.updatePlan("Would: \\nNote: \\n")]'),
                         [dict(steps=[], notes=[])] * 2 + [dict(steps=[''], notes=[])])
        # only the update from 1.9 has a preview; the take-over changes no file
        self.assertEqual(self.node('["service", "leftovers\\n", "", null].map(L.canPreview)'), [True, True, False, False])

    def test_the_bars_commands_map_onto_the_programs(self):
        answers = self.node(f'{json.dumps([[name, given] for name, given, _ in COMMANDS])}.map(c => L.command(c[0], c[1]))')
        self.assertEqual(answers, [dict(args=args) for _, _, args in COMMANDS])
        refused = self.node(f'{json.dumps(REFUSED)}.map(c => L.command(c[0], c[1]))')
        for (name, given), answer in zip(REFUSED, refused, strict=True):
            with self.subTest(name=name, given=given):
                self.assertEqual(list(answer), ['error'])
                self.assertTrue(answer['error'].startswith('Use: omarchy-shell passport0819.sunshift '), answer)

    def test_the_wheel_counts_whole_notches(self):
        # As Omarchy's own bar widgets do (Util.wheelSteps): a notch is 120; a touchpad's small deltas add up instead of
        # racing through a step each, a turn the other way starts afresh, and a mouse that reports more than 120 for a
        # notch still makes one step.
        def turn(deltas):
            return self.node(f'(() => {{ let rest = 0, steps = []; for (const d of {json.dumps(deltas)}) '
                             '{ const w = L.wheelSteps(rest, d); rest = w.remainder; steps.push(w.steps) } return steps })()')
        self.assertEqual(turn([120, 120, -120]), [1, 1, -1])
        self.assertEqual(turn([15] * 16), [0] * 7 + [1] + [0] * 7 + [1])
        self.assertEqual(turn([100, -40, -100]), [0, 0, -1])
        self.assertEqual(turn([480, -960]), [1, -1])
        self.assertEqual(turn([0, 0]), [0, 0])

    def test_the_evening_colour_in_steps_within_its_range(self):
        # Up is warmer (fewer Kelvin), as on Omarchy's own panels up is more; never cooler than the day, never warmer than
        # hyprsunset's lowest, 1000 K.
        self.assertEqual(self.node('[[4000, 1, 6500], [4000, -2, 6500], [1900, 3, 6500], [1100, 3, 6500], [6400, -3, 6500], [4000, -30, 5000], '
                                   '[4050, 1, 6500], [4000, 1, 0]].map(a => L.stepNight(...a))'),
                         [3900, 4200, 1600, 1000, 6500, 5000, 3950, 3900])

    def test_by_day_the_wheel_holds_a_colour_as_the_program_does(self):
        # What the icon shows while the wheel turns, before the program has said it (sunshift.py, wheel_step): from the
        # colour held now or the day colour, in 100 K steps; at the day colour the hold lets go and the day shows.
        self.assertEqual(self.node('[["hold", 0, 2, 4000, 6000, 0], ["hold", 5800, 3, 4000, 6000, 0], ["hold", 0, 1, 4000, 6000, 3000], '
                                   '["hold", 5900, -1, 4000, 6000, 0], ["hold", 0, -2, 4000, 6000, 0], ["hold", 0, 1, 4000, 6450, 0], '
                                   '["hold", 6450, 1, 4000, 6450, 0], ["hold", 0, 99, 4000, 6500, 0], ["evening", 0, 1, 4000, 6500, 3000], '
                                   '["evening", 3800, 2, 4000, 6500, 0]].map(a => L.stepWheel(...a))'),
                         [5800, 5500, 2900, 6000, 6000, 6400, 6400, 1000, 3900, 3600])

    def test_after_quit_the_wheel_still_saves_the_evening_colour(self):
        # Codex on 2.0, F-005: after Quit the status names no evening colour, and the panel dropped the turn before it
        # reached the program, which saves the colour then (the details say so). Now it is passed on, and the value
        # beside the icon comes from the program's answer.
        base = dict(steps=1, service=True, stopped=False, night=4000, day=6500, held=0, wheel='evening', mode='', value=0)

        def turn(**changes):
            return self.node(f'L.wheelTurn({json.dumps(base | changes)})')
        self.assertEqual(turn(), dict(send=True, mode='evening', value=3900))
        self.assertEqual(turn(mode='evening', value=3900, steps=2), dict(send=True, mode='evening', value=3700))
        self.assertEqual(turn(wheel='hold', mode='evening', value=3900), dict(send=True, mode='hold', value=6400))  # by day now
        self.assertEqual(turn(stopped=True, night=0), dict(send=True, mode='', value=0))  # quit: sent, nothing to show yet
        self.assertEqual(turn(night=0), dict(send=False, mode='', value=0))  # not running, not quit: nothing known
        self.assertEqual(turn(steps=0)['send'], False)
        self.assertEqual(turn(service=False, stopped=True, night=0)['send'], False)
        # The program's answer to the last step waiting is what shows; one with more steps behind it is not.
        answer = dict(command='warmer', ok=True, code=0, output=dict(ok=True, step='evening', kelvin=3700, night=3700), error='')
        self.assertEqual(self.node(f'[L.wheelSettled({json.dumps(answer)}, L.dequeue(L.enqueue(L.idle(), 1, true).q)), '
                                   f'L.wheelSettled({json.dumps(answer)}, {{ q: L.idle(), send: 1 }}), '
                                   f'L.wheelSettled({json.dumps(answer | dict(ok=False))}, {{ q: L.idle(), send: null }}), '
                                   f'L.wheelSettled({json.dumps(answer | dict(output=""))}, {{ q: L.idle(), send: null }})]'),
                         [3700, 0, 0, 0])
        self.assertIn('root.run(args[0], args, function(result) { var next = Logic.dequeue(root.stepQueue); '
                      'var kelvin = Logic.wheelSettled(result, next); root.stepNext(next); '
                      'if (kelvin > 0) { root.wheelKelvin = kelvin; root.wheelAnswers++ } })', SERVICE)

    def test_a_command_that_ends_the_preview_drops_the_one_waiting(self):
        # Release audit 13.12., Codex F-005: a preview waiting behind the running one must not bring the warm colour
        # back after a pause. The running one stays busy until its answer comes; only the waiting value goes.
        sent = self.node('(() => { let q = L.idle(), sent = []; const go = r => { q = r.q; if (r.send !== null) sent.push(r.send) };'
                         'go(L.enqueue(q, 3000, false)); go(L.enqueue(q, 3200, false)); q = L.drop(q); go(L.dequeue(q));'
                         'return [sent, q] })()')
        self.assertEqual(sent, [[3000], dict(busy=False, waiting=None)])
        self.assertEqual(self.node('[L.drop(L.idle()), L.drop({busy: true, waiting: 3300})]'),
                         [dict(busy=False, waiting=None), dict(busy=True, waiting=None)])
        # Which commands those are is measured on the program (PreviewEnders); "extend" was missing here once.
        self.assertEqual(self.node('["pause", "resume", "extend", "evening", "tomorrow", "profile", "hold", "quit", "toggle", '
                                   '"brightness", "warmer", "cooler", "preview", "set"].map(L.endsPreview)'),
                         [True] * 10 + [False] * 4)

    def service(self, names, body, root=''):
        """Runs functions of Service.qml as they are shipped: Logic is the real ServiceLogic.js, the clock is `tick`
        (milliseconds), and what root.run or root.launch would start is noted in `sent`, with its done in `replies`."""
        functions = []
        for name in names:
            found = re.search(rf'\n  function {name}\(([^)]*)\) \{{\n(.*?)\n  \}}\n', SERVICE, re.S)
            functions.append(f'function {name}({found[1]}) {{\n{found[2]}\n}}')
        return self.node('(() => { const Logic = L, sent = [], replies = [], timers = {}; let tick = 1000\n'
                         'const Date = { now: () => tick }\n'
                         'const timer = name => ({ restart() { timers[name] = true }, stop() { timers[name] = false } })\n'
                         'const jobLimit = timer("job"), withdrawLimit = timer("withdraw")\n'
                         'const words = { localize: text => text }\n'
                         'const root = { previewQueue: L.idle(), stepQueue: L.idle(), wheelKelvin: 0, wheelAnswers: 0, wheelAsked: 0,\n'
                         '  jobs: [], jobRunning: 0, jobCount: 0, withdrawing: 0, withdrawRound: 0, freshView: () => ({ running: true }),\n'
                         '  run(name, args, done) { sent.push(args); replies.push(done) } }\n'
                         + '\n'.join(functions) + '\n'
                         + f'Object.assign(root, {{ {", ".join(names)} }}); {root}\n{body} }})()')

    def test_a_pause_drops_the_wheel_steps_waiting_but_not_later_ones(self):
        # F-303: steps turned before a pause and not yet started must not run after it (by day they would change the
        # evening colour instead of holding a colour, and show it over the pause). A step turned later runs, with the
        # time it was turned at; the step that was already running says when it was asked for too.
        sent = self.service(('dropPreview', 'stepWheel', 'stepNext'), """
stepWheel(1)
stepWheel(2)
dropPreview()
tick = 2000
stepWheel(-1)
tick = 3000
replies.shift()({ ok: false })
return sent""")
        self.assertEqual(sent, [['warmer', '1', '--asked', '1'], ['cooler', '1', '--asked', '2']])

    def test_steps_added_up_carry_the_time_of_the_oldest(self):
        # The safe side: a pause between the first and the last notch of a run of steps wins over all of them.
        sent = self.service(('dropPreview', 'stepWheel', 'stepNext'), """
stepWheel(1)
tick = 1500
stepWheel(1)
tick = 1800
stepWheel(1)
tick = 2500
replies.shift()({ ok: true, output: { kelvin: 3900 } })
tick = 3000
stepWheel(1)   // nothing waits any more: a new run of steps, with its own time
replies.shift()({ ok: true, output: { kelvin: 3700 } })
return sent""")
        self.assertEqual(sent, [['warmer', '1', '--asked', '1'], ['warmer', '2', '--asked', '1.5'], ['warmer', '1', '--asked', '3']])

    def test_after_steps_were_dropped_the_icon_shows_what_was_saved(self):
        # Six notches turned, one saved: the running step's answer is the colour beside the icon, and the queue is free.
        shown = self.service(('dropPreview', 'stepWheel', 'stepNext'), """
stepWheel(1)
stepWheel(5)
dropPreview()
replies.shift()({ ok: true, output: { kelvin: 3900 } })
return [sent, root.wheelKelvin, root.wheelAnswers, root.stepQueue]""")
        self.assertEqual(shown, [[['warmer', '1', '--asked', '1']], 3900, 1, dict(busy=False, waiting=None)])

    def test_commands_of_the_bar_say_when_a_set_was_asked_for_and_nothing_else(self):
        # F-302: `set` carries the time, so a consent switched on does not win over a later "off" that overtook it.
        # F-303, S1: preview, warmer and cooler carry none. Stamped here, a preview a script sends right after a pause
        # would wait behind that pause with a time from before it, and the program would leave it out.
        sent = self.service(('send',), """
const said = [send("pause", ["60"]), send("preview", ["3000"]), send("warmer", []), send("cooler", [])]
tick = 2500
said.push(send("set", ['{"night": 3000}']), send("set", ["3000"]))
return [sent, said]""")
        self.assertEqual(sent[0], [['pause', '--minutes', '60'], ['preview', '3000'], ['warmer'], ['cooler'],
                                   ['set', '{"night": 3000}', '--asked', '2.5']])
        self.assertEqual(sent[1][:5], ['ok'] * 5)
        self.assertIn('Use:', sent[1][5])

    def test_what_a_person_typed_or_chose_is_no_argument(self):
        # network-1: a process's arguments can be read by every account on the computer while it runs.
        private = ('set', 'appRemove', 'locate', 'locateOnline')
        split = self.node(f'{json.dumps([args for _, _, args in COMMANDS])}.map(L.overStdin)')
        for (name, given, args), over in zip(COMMANDS, split, strict=True):
            with self.subTest(name=name, given=given):
                if name in private:
                    self.assertEqual(over['input'], given[0])
                    self.assertEqual(over['args'], [word for word in args if word not in ('--', given[0])] + ['--stdin'])
                else:
                    self.assertEqual(over, dict(args=args, input=''))
        self.assertEqual(self.node('[L.overStdin(["set", "{}", "--asked", "2"]), L.overStdin(["set"])]'),
                         [dict(args=['set', '--stdin', '--asked', '2'], input='{}'), dict(args=['set'], input='')])

    def test_a_revoke_leaves_the_other_settings_of_a_waiting_command(self):
        jobs = [dict(name='set', args=['set', json.dumps(dict(auto_locate=True, night=3500)), '--asked', '5']),
                dict(name='set', args=['set', json.dumps(dict(auto_locate=True))]),
                dict(name='set', args=['set', json.dumps(dict(osm_search=True))]),
                dict(name='set', args=['set', json.dumps(dict(auto_locate=False, day=6000))]),
                dict(name='pause', args=['pause'])]
        left, same = self.node(f'(() => {{ const jobs = {json.dumps(jobs)}, before = JSON.stringify(jobs); '
                               'return [L.withoutGrants(jobs, ["auto_locate"]), JSON.stringify(jobs) === before] })()')
        self.assertIs(same, True, 'the jobs handed in are not changed')
        self.assertEqual(left['jobs'], [dict(name='set', args=['set', json.dumps(dict(night=3500), separators=(',', ':')), '--asked', '5']),
                                        *jobs[2:]])
        self.assertEqual(left['dropped'], [jobs[1]])

    def test_which_commands_take_a_consent_back(self):
        # Also beside other settings (S3), never a switching-on, never another command.
        cases = [['set', '{"auto_locate":false}'], ['set', '{"osm_search":false,"auto_locate":false}', '--asked', '7'],
                 ['set', '{"auto_locate":false,"night":3500}', '--asked', '7'], ['set', '{"auto_locate":true}'],
                 ['set', '{"night":3500}'], ['set', 'null'], ['set', '[false]'], ['pause'], ['set']]
        self.assertEqual(self.node(f'{json.dumps(cases)}.map(a => {{ const k = L.revokedKeys(a); return [k, k.length ? L.onlyRevokes(a, k) : null, '
                                   'k.length ? L.revokeArgs(a, k) : null] })'),
                         [[['auto_locate'], True, ['set', '{"auto_locate":false}']],
                          [['auto_locate', 'osm_search'], True, ['set', '{"auto_locate":false,"osm_search":false}', '--asked', '7']],
                          [['auto_locate'], False, ['set', '{"auto_locate":false}', '--asked', '7']],
                          [[], None, None], [[], None, None], [[], None, None], [[], None, None], [[], None, None], [[], None, None]])

    def test_the_consents_are_the_programs(self):
        # The bar's own copy of the list, held to the program's (wartbarkeit-2).
        self.assertEqual(sorted(self.node('L.CONSENTS')), sorted(sunshift.CONSENTS))
        self.assertIn(f"raise ValueError('{self.node('L.WITHDRAWN')}')", program_text())

    def test_commands_that_come_fast_run_one_at_a_time(self):
        # A dragged slider or a turned wheel: one process at a time. A preview waiting sends only the latest colour,
        # wheel steps waiting are added up while they go the same way.
        latest = self.node('(() => { let q = L.idle(), sent = []; const go = r => { q = r.q; if (r.send !== null) sent.push(r.send) };'
                           'go(L.enqueue(q, 3000, false)); go(L.enqueue(q, 3100, false)); go(L.enqueue(q, 3200, false));'
                           'go(L.dequeue(q)); go(L.dequeue(q)); go(L.enqueue(q, 3300, false)); return [sent, q] })()')
        self.assertEqual(latest, [[3000, 3200, 3300], dict(busy=True, waiting=None)])
        summed = self.node('(() => { let q = L.idle(), sent = []; const go = r => { q = r.q; if (r.send !== null) sent.push(r.send) };'
                           'go(L.enqueue(q, 1, true)); go(L.enqueue(q, 1, true)); go(L.enqueue(q, 2, true)); go(L.dequeue(q));'
                           'go(L.enqueue(q, 1, true)); go(L.enqueue(q, -1, true)); go(L.enqueue(q, -2, true)); go(L.enqueue(q, 1, true));'
                           'go(L.dequeue(q)); go(L.dequeue(q)); go(L.dequeue(q)); go(L.dequeue(q)); return [sent, q] })()')
        self.assertEqual(summed, [[1, 3, 1, -3, 1], dict(busy=False, waiting=None)])

    def test_a_quick_turn_back_at_the_warmest_colour_reaches_the_program(self):
        # Codex on 2.0, F-006: holding 1100 K, the wheel goes warmer, warmer, cooler while the first step still runs.
        # The icon counts each step within the range: 1000, 1000, 1100 K. The two steps waiting used to cancel out,
        # so the program only got the first and the screen stayed at 1000 K under an icon saying 1100 K.
        said = self.node('(() => { let q = L.idle(), sent = [], shown = 0; const go = r => { q = r.q; if (r.send !== null) sent.push(r.send) };'
                         'for (const step of [1, 1, -1]) { shown = L.stepWheel("hold", shown, step, 4000, 6500, 1100); go(L.enqueue(q, step, true)) }'
                         'go(L.dequeue(q)); go(L.dequeue(q)); go(L.dequeue(q));'
                         'const screen = sent.reduce((k, steps) => Math.max(1000, Math.min(6500, k - steps * 100)), 1100);'
                         'return [shown, sent, screen, q] })()')
        self.assertEqual(said, [1100, [1, 1, -1], 1100, dict(busy=False, waiting=None)])

    def test_wheel_steps_waiting_stay_within_the_programs_limit(self):
        # Review of 13.12., Antigravity F-004: a wheel spun hard while one step still runs added up more steps than the
        # program takes at once (it refuses them all), so the screen stayed while the icon showed the edge. 55 steps
        # cross the whole range, so a run of more ends at the same edge.
        runs = self.node('[[1, 60, 0], [-1, -60, 0], [1, 60, -60]].map(([first, up, down]) => {'
                         'let q = L.idle(), sent = []; const go = r => { q = r.q; if (r.send !== null) sent.push(r.send) };'
                         'go(L.enqueue(q, first, true));'
                         'for (let i = 0; i < Math.abs(up); i++) go(L.enqueue(q, Math.sign(up), true));'
                         'for (let i = 0; i < Math.abs(down); i++) go(L.enqueue(q, Math.sign(down), true));'
                         'while (q.busy) go(L.dequeue(q)); return sent })')
        self.assertEqual(runs, [[1, 55], [-1, -55], [1, 55, -55]])
        self.assertEqual(self.node('[L.enqueue(L.idle(), 80, true).send, L.enqueue({busy: true, waiting: null}, -80, true).q.waiting,'
                                   ' L.enqueue(L.idle(), 6500, false).send, L.enqueue({busy: true, waiting: null}, 6500, false).q.waiting]'),
                         [55, [-55], 6500, 6500])  # a preview carries a colour, not steps
        self.assertEqual(self.node('L.MAX_STEPS'), sunshift.MAX_NIGHT_STEPS)

    def test_what_a_command_leaves_for_result(self):
        results = self.node('[L.result("pause", "", "", 0), L.result("set", JSON.stringify({ok: true, night: 3000}), "", 0), '
                            'L.result("set", JSON.stringify({ok: false, error: "night must be a number"}), "", 1), '
                            'L.result("pause", "", "Traceback\\nsunshift: Pause is already off.\\n", 1), L.result("appList", "mpv\\ngimp\\n", "", 0)]')
        self.assertEqual(results[0], dict(command='pause', ok=True, code=0, output='', error=''))
        self.assertEqual(results[1], dict(command='set', ok=True, code=0, output=dict(ok=True, night=3000), error=''))
        self.assertEqual((results[2]['ok'], results[2]['error']), (False, 'night must be a number'))
        self.assertEqual((results[3]['ok'], results[3]['error']), (False, 'Pause is already off.'))
        self.assertEqual(results[4]['output'], 'mpv\ngimp')


class Program(TempCase):
    def test_the_program_takes_every_mapped_command(self):
        # The arguments the service hands over get past the program's own reading of its command line (which ends
        # with 2 when it refuses them). Commands that answer the panel are stopped there; the others run here, in
        # the test's own folders.
        class Reached(Exception):
            pass
        self.patch(sunshift, 'answer', mock.Mock(side_effect=Reached))
        over = [(name, given, [word for word in args if word not in ('--', given[0])] + ['--stdin'])
                for name, given, args in COMMANDS if name in ('set', 'appRemove', 'locate', 'locateOnline')]  # as overStdin splits them
        for name, _, args in COMMANDS + over:
            with self.subTest(name=name, args=args), mock.patch.object(sys, 'argv', ['sunshift', *args]), \
                    contextlib.redirect_stderr(io.StringIO()) as said, contextlib.redirect_stdout(io.StringIO()):
                try:
                    sunshift.main()
                except Reached:
                    pass
                except SystemExit as done:
                    self.assertNotEqual(done.code, 2, said.getvalue())


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class PreviewEnders(TempCase):
    """The bar keeps its own list of the commands that end a preview (ServiceLogic.endsPreview), to drop what waits in
    its queues. It had drifted from the program: "extend" ends a preview there and was missing here, and a test held
    the gap in place. Here the list is measured on the program: every command runs in several states with a preview
    showing, and whether the program noted the preview's end is what the bar's list has to say."""
    node = Logic.node

    # Every command of the program, in the ways it could end a preview.
    CALLS = dict(
        pause=[['pause'], ['pause', '--minutes', '0']], resume=[['resume']], toggle=[['toggle']],
        extend=[['extend', '--minutes', '5']], evening=[['evening']], tomorrow=[['tomorrow']],
        profile=[['profile', 'reading'], ['profile', 'off']],
        hold=[['hold', '3000'], ['hold', 'off'], ['hold', 'extend', '--minutes', '5'], ['hold', 'colour', '3200']],
        quit=[['quit']], brightness=[['brightness', 'up'], ['brightness', 'down']],
        warmer=[['warmer']], cooler=[['cooler']], preview=[['preview', '3200'], ['preview', 'off']],
        set=[['set', '{"night": 3500}'], ['set', '{"brightness": 80}'], ['set', '{"evening": "19:00"}'],
             ['set', '{"osm_search": false}']],
        nightlight=[['nightlight', 'refresh']], screen=[['screen', 'DP-1', 'neutral']], screens=[['screens']],
        app=[['app', 'list'], ['app', 'remove', 'mpv']], locate=[['locate', '--offline', 'Bern']],
        status=[['status']], panel=[['panel']], repair=[['repair']])
    # Not run here, and why none of them is a command that could end a preview behind the bar's queue.
    NOT_RUN = dict(open='only opens the panel', daemon='the background process itself, never a command of the bar',
                   relocate='the daemon\'s own Wi-Fi lookup', keys='writes the key file of Hyprland',
                   indicator='writes the bar\'s settings')
    # The queues' own commands: a preview shows a colour and a wheel step often does, so dropping what waits behind
    # them would drop the steps or the colour that came after. What they end by day or with "off" is left to the
    # program, which goes by the time each was asked for.
    OWN = {'preview', 'warmer', 'cooler'}
    DAY, EVENING = dt.datetime(2026, 6, 1, 12, 0).timestamp(), dt.datetime(2026, 6, 1, 23, 30).timestamp()
    STATES = dict(
        day=(DAY, lambda: None), evening=(EVENING, lambda: None),
        paused=(EVENING, lambda: sunshift.pause_action('pause', 30)),
        paused_by_day=(DAY, lambda: sunshift.pause_action('pause', 30)),
        held=(DAY, lambda: sunshift.hold_action(3400, 30)),
        profile=(EVENING, lambda: sunshift.profile_action('reading')))

    def commands(self):
        choices = re.search(r"add_argument\('command', .*?choices=(\[.*?\])", inspect.getsource(sunshift.main), re.S)[1]
        return set(ast.literal_eval(choices))

    def ended_by(self, state, words):
        """Whether the program noted the end of the preview showing when this command ran in this state."""
        for folder in (sunshift.CONFIG, sunshift.STATE):
            shutil.rmtree(folder, ignore_errors=True)
        now, prepare = self.STATES[state]
        with mock.patch.object(sunshift.time, 'time', return_value=now), mock.patch.object(sys, 'argv', ['sunshift', *words]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', sunshift.validate(dict(pause_apps=['mpv'])))
            sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=now, temperature=4000))
            prepare()
            sunshift.preview_action(3000, now)
            (sunshift.RUNTIME / sunshift.PREVIEW_ENDED).unlink(missing_ok=True)
            with contextlib.suppress(SystemExit):
                sunshift.main()
        return (sunshift.RUNTIME / sunshift.PREVIEW_ENDED).exists()

    def measured(self):
        self.patch(sunshift, 'daemon_runs', lambda: False)
        self.patch(sunshift, 'restart_colors', lambda: True)
        self.patch(sunshift, 'ipc', lambda *a: '')
        return {name: {state for state in self.STATES for words in calls if self.ended_by(state, words)}
                for name, calls in self.CALLS.items()}

    def test_the_bars_list_is_what_the_program_does(self):
        self.assertEqual(set(self.CALLS) | set(self.NOT_RUN), self.commands(), 'a new command: does it end a preview?')
        self.assertFalse(set(self.CALLS) & set(self.NOT_RUN))
        ends = self.measured()
        names = sorted(self.commands())
        listed = {name for name, said in zip(names, self.node(f'{json.dumps(names)}.map(L.endsPreview)'), strict=True) if said}
        self.assertEqual(listed, {name for name, states in ends.items() if states} - self.OWN)
        for name in self.OWN:
            self.assertTrue(ends[name], f'{name} ends no preview any more: it need not be left out')

    def test_what_the_bar_does_not_drop_the_program_leaves_out(self):
        # The list is only the bar's shortcut. A preview asked for before the end and started after it (the bar did
        # not drop it, or it was already on its way) is left out by the program, by the time it was asked for: after
        # "extend", after the wheel held a colour by day, after "preview off".
        now = self.DAY
        with mock.patch.object(sunshift.time, 'time', return_value=now):
            sunshift.atomic_json(sunshift.CONFIG / 'config.json', sunshift.validate({}))
            sunshift.atomic_json(sunshift.RUNTIME / 'status.json', dict(updated=now, temperature=6500))
            ends = (lambda: sunshift.pause_action('extend', 5), lambda: sunshift.night_step(1, now=now),
                    lambda: sunshift.preview_action('off'))
            for end in ends:
                with self.subTest(end=ends.index(end)):
                    sunshift.pause_action('pause', 30) if end is ends[0] else sunshift.pause_action('resume')
                    sunshift.preview_action(3000, now)
                    end()
                    self.assertIsNone(sunshift.active_preview(now))
                    self.assertEqual(sunshift.preview_action(3200, now, asked=now - .5), dict(late=True))
                    self.assertIsNone(sunshift.active_preview(now))
        with mock.patch.object(sunshift.time, 'time', return_value=now + 2):
            self.assertEqual(sunshift.preview_action(3200, now + 2, asked=now + 1)['temperature'], 3200)  # asked for after it


@unittest.skipUnless(shutil.which('node') and shutil.which('flock'), 'node or flock is not installed')
def teardown_command():
    """The shell command Service.qml leaves behind when it goes, word for word as the bar hands it to sh."""
    end = SERVICE[SERVICE.index('Component.onDestruction'):]
    expression = end[end.index('["sh", "-c",') + len('["sh", "-c",'):end.index(',\n      "sunshift-teardown"')]
    script = f'const Logic = require({json.dumps(str(ROOT / "ServiceLogic.js"))}); console.log({expression})'
    script = 'const Module = require("module"); const fs = require("fs");\n' \
             'Module._extensions[".js"] = (m, name) => m._compile(fs.readFileSync(name, "utf8").replace(/^\\.pragma library/, ""), name);\n' + script
    return subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout.rstrip('\n')


class Teardown(unittest.TestCase):
    """The command Service.qml leaves behind when it goes, run as the bar runs it."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix='sunshift-test-')
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name)
        self.command = teardown_command()
        self.fake = self.tmp / 'bin'
        self.fake.mkdir()
        self.log = self.tmp / 'log'
        self.hyprctl(0)
        self.pgrep(0)  # a hyprsunset runs: never the desktop's own answer
        (self.fake / 'omarchy-shell').write_text(f'#!/bin/sh\necho "omarchy-shell $*" >> {self.tmp / "told"}\n')  # never the real bar
        (self.fake / 'omarchy-shell').chmod(0o755)
        (self.fake / 'omarchy-restart-hyprsunset').write_text(f'#!/bin/sh\necho restart >> {self.log}\n')
        (self.fake / 'omarchy-restart-hyprsunset').chmod(0o755)
        self.status = self.tmp / 'status.json'
        self.status.write_text('{"updated": 1, "temperature": 3000}')
        self.lock = self.tmp / 'daemon.lock'

    def hyprctl(self, code):
        (self.fake / 'hyprctl').write_text(f'#!/bin/sh\necho "$*" >> {self.log}\nexit {code}\n')
        (self.fake / 'hyprctl').chmod(0o755)

    # What a hyprsunset is asked and told: one that takes everything (at 3000 K, Sunshift's own), one that says nothing
    # of its colour, and one that refuses everything, hangs, or is neutral already.
    RESET = ['hyprsunset temperature', 'hyprsunset temperature 6500', 'hyprsunset temperature', 'hyprsunset identity', 'hyprsunset gamma 100']
    SILENT = ['hyprsunset temperature', 'hyprsunset temperature 6500', 'hyprsunset identity', 'hyprsunset gamma 100']
    PLAIN = ['hyprsunset temperature', 'hyprsunset identity', 'hyprsunset gamma 100']

    def pgrep(self, code):
        (self.fake / 'pgrep').write_text(f'#!/bin/sh\nexit {code}\n')
        (self.fake / 'pgrep').chmod(0o755)

    def quickly(self):
        """A stand-in sleep: the 15 seconds of looks at the lock pass at once."""
        (self.fake / 'sleep').write_text('#!/bin/sh\nexit 0\n')
        (self.fake / 'sleep').chmod(0o755)

    PROGRAM = '/home/someone/.config/omarchy/plugins/passport0819.sunshift/share/run.py'

    def process(self, code='', arguments=None):
        """A process with these arguments (the background process's own if none are given) that runs code, then waits."""
        process = subprocess.Popen([sys.executable, '-c', f'import os, signal, sys, time\n{code}\nprint("ready", flush=True)\ntime.sleep(60)',
                                    *(arguments or [self.PROGRAM, 'daemon', '--child'])], stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.assertEqual(process.stdout.readline(), 'ready\n')
        return process

    def run_it(self, running=True, daemon=None):
        # The background process stands in as one with its arguments, which ends at SIGUSR1 as Sunshift's does. Not
        # running: the service passes no process (an update or a crash left the colours, and no next process came yet).
        ends = running and not daemon
        if ends:
            daemon = self.process()
        # hyprsunset's socket is looked for in the test's own folder, never the desktop's.
        env = dict(os.environ, PATH=f'{self.fake}:{os.environ["PATH"]}', XDG_RUNTIME_DIR=str(self.tmp),
                   HYPRLAND_INSTANCE_SIGNATURE='test')
        subprocess.run(['sh', '-c', self.command, 'sunshift-teardown', str(daemon.pid) if running else '', str(self.status), str(self.lock),
                        sunshift.NOT_NEUTRAL, self.PROGRAM],
                       env=env, check=True, timeout=30)
        if ends:
            self.assertIsNotNone(daemon.poll())
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_a_new_process_goes_on_from_the_colours(self):
        # A reload of the bar's settings: the next service's process holds the lock, nothing is reset.
        with open(self.lock, 'w') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.run_it(), [])
        self.assertEqual(json.loads(self.status.read_text())['temperature'], 3000)

    def test_with_no_new_process_the_screens_go_neutral(self):
        self.assertEqual(self.run_it(), self.SILENT)
        said = json.loads(self.status.read_text())
        self.assertEqual((said['stopped'], said['error']), (True, None))
        self.assertGreater(said['updated'], 1)

    def test_a_process_that_is_not_sunshifts_gets_no_signal(self):
        # files-4 = processes-1: Quickshell ends the background process before this command runs, so its number may
        # belong to another process by then. That one got SIGUSR1 and, three seconds later, SIGKILL.
        self.assertIn('Logic.NOT_NEUTRAL, root.program[2]])', SERVICE)
        self.quickly()
        for arguments in (['60'], [self.PROGRAM, 'status'], ['/home/someone/other/share/run.py', 'daemon']):
            with self.subTest(arguments=arguments):
                other = self.process(arguments=arguments)
                self.assertEqual(self.run_it(daemon=other)[-1], 'hyprsunset gamma 100')  # the reset is done all the same
                self.assertIsNone(other.poll())

    def test_a_background_process_that_does_not_end_is_ended_by_force(self):
        self.quickly()
        stuck = self.process('signal.signal(signal.SIGUSR1, signal.SIG_IGN)')
        self.run_it(daemon=stuck)
        self.assertEqual(stuck.wait(10), -signal.SIGKILL)

    def test_a_number_taken_by_another_process_meanwhile_is_not_ended_by_force(self):
        # The same number, another program: SIGUSR1 was right, SIGKILL would not be.
        became = self.process('signal.signal(signal.SIGUSR1, lambda *_: os.execvp("tail", ["tail", "-f", "/dev/null"]))')
        with open(self.lock, 'w') as held:
            fcntl.flock(held, fcntl.LOCK_EX)  # a next process is there: no reset to wait for
            self.run_it(daemon=became)
        self.assertIsNone(became.poll())
        self.assertIn(b'tail', Path(f'/proc/{became.pid}/cmdline').read_bytes())

    def test_colours_left_by_an_update_are_reset_when_no_process_runs(self):
        # Astra on 2.0, open risks (R1): an update ends the process and leaves the colours for the next one. Switched
        # off in that moment, the service had no process and reset nothing: a warm screen with nothing behind it.
        self.quickly()
        self.assertEqual(self.run_it(running=False), self.SILENT)
        self.assertTrue(json.loads(self.status.read_text())['stopped'])

    def test_a_colour_someone_else_set_meanwhile_stays(self):
        # R1, the other order: Omarchy's own night light (here 4000 K) switched on while the reset waited for a next
        # process. Sunshift's last colour was 3000 K: the reset leaves hyprsunset's colour and resets only the gamma.
        self.quickly()
        self.answers(4000)
        self.assertEqual(self.run_it(), ['hyprsunset temperature', 'hyprsunset gamma 100'])
        self.assertTrue(json.loads(self.status.read_text())['stopped'])
        # Sunshift's own colour still shown: reset as before.
        self.status.write_text('{\n  "temperature": 4000,\n  "night": 3000\n}')
        self.log.unlink()
        self.assertEqual(self.run_it(), self.RESET)

    def answers(self, kelvin, more=''):
        """A hyprsunset that stands at this colour and takes the next one; more: what else it does, before that."""
        (self.tmp / 'kelvin').write_text(f'{kelvin}\n')
        (self.fake / 'hyprctl').write_text(f'#!/bin/sh\necho "$*" >> {self.log}\n{more}\n[ "$*" = "hyprsunset temperature" ] && cat {self.tmp}/kelvin\n'
                                          f'[ "$2" = temperature ] && [ -n "$3" ] && echo "$3" > {self.tmp}/kelvin\nexit 0\n')

    def test_omarchys_night_light_reads_off_after_a_warm_colour_was_reset(self):
        # Measured on a full desktop on 27.12.: removed with 2300 K on the screen, the screen went neutral, but hyprsunset
        # still named 2300 K (`identity` keeps the number), so Omarchy's own night light counted as switched on and the
        # first click on its icon did nothing. So 6500 K first, as Omarchy's own script does it, and then the bar is told
        # to look again: it had looked when its night light came back, 15 seconds before the reset.
        self.quickly()
        kelvin, told = self.tmp / 'kelvin', self.tmp / 'told'
        kelvin.write_text('2300')
        self.status.write_text('{"temperature": 2300, "sent": 2300}')
        (self.fake / 'hyprctl').write_text(f'#!/bin/sh\necho "$*" >> {self.log}\n[ "$*" = "hyprsunset temperature" ] && cat {kelvin}\n'
                                          f'[ "$2" = temperature ] && [ -n "$3" ] && echo "$3" > {kelvin}\nexit 0\n')
        (self.fake / 'omarchy-shell').write_text(f'#!/bin/sh\necho "$* at $(cat {kelvin})" >> {told}\n')
        self.assertEqual(self.run_it(), self.RESET)
        self.assertEqual(told.read_text(), '-q nightlight refresh at 6500\n')

    def refuses(self, times, how='exit 1'):
        """hyprsunset names 2300 K and refuses the first so many times to be told another colour."""
        self.quickly()
        self.log.unlink(missing_ok=True)
        (self.tmp / 'refused').write_text('')
        self.status.write_text('{"temperature": 2300, "sent": 2300}')
        self.answers(2300, f'[ "$*" = "hyprsunset temperature 6500" ] && [ $(wc -c < {self.tmp}/refused) -lt {times} ] && '
                           f'{{ printf x >> {self.tmp}/refused; {how}; }}')

    def test_a_refused_6500_is_said_again_so_omarchys_night_light_reads_off(self):
        # CodeRabbit on 2.4.1: hyprsunset answered the question and refused the next command. The screen went neutral by
        # `identity`, but the number stayed at 2300 K, and with it Omarchy's icon at on. hyprctl may also end with 0 and
        # only say so (external review of 2.4.2, F-008): the number is looked at, not how the command ended.
        for how in ('exit 1', 'echo "error"; exit 0'):
            for times in (1, 2):
                with self.subTest(how=how, times=times):
                    self.refuses(times, how)
                    self.assertEqual(self.run_it()[-3:], ['hyprsunset temperature', 'hyprsunset identity', 'hyprsunset gamma 100'])
                    self.assertEqual((self.tmp / 'kelvin').read_text(), '6500\n')
                    self.assertNotIn('restart', self.log.read_text())
            with self.subTest(how=how, times='always'):  # refused for good: a new hyprsunset forgets the number
                # It may start with a warm time of its own profile (re-audit of 2.4.2, F-020): told as well. And when even
                # that fails, it is said.
                for profile, error in ((6000, None), (4000, None), (None, sunshift.NOT_NEUTRAL)):
                    self.refuses(99, how)
                    (self.fake / 'omarchy-restart-hyprsunset').write_text(
                        f'#!/bin/sh\necho restart >> {self.log}\n' + (f'echo {profile} > {self.tmp}/kelvin; printf %0100d 0 > {self.tmp}/refused\n' if profile else 'exit 1\n'))
                    calls = self.run_it()
                    self.assertEqual(calls[:calls.index('restart')].count('hyprsunset temperature 6500'), 4)
                    self.assertEqual(calls[-2:], ['hyprsunset identity', 'hyprsunset gamma 100'])
                    self.assertEqual((self.tmp / 'kelvin').read_text(), '6500\n' if profile else '2300\n')
                    self.assertEqual(json.loads(self.status.read_text())['error'], error)

    def test_a_colour_someone_sets_between_two_tries_stays(self):
        # External review of 2.4.2, F-009: Omarchy's night light, switched on while a refused reset waited, was undone.
        self.refuses(1, f'echo 4000 > {self.tmp}/kelvin; exit 1')
        self.assertEqual(self.run_it(), ['hyprsunset temperature', 'hyprsunset temperature 6500', 'hyprsunset temperature', 'hyprsunset gamma 100'])
        self.assertEqual((self.tmp / 'kelvin').read_text(), '4000\n')

    def test_a_hyprsunset_that_says_its_colour_only_later_is_told_6500_too(self):
        # External review of 2.4.2, F-008: without an answer to the first question 6500 K was never sent.
        self.quickly()
        self.status.write_text('{"temperature": 2300, "sent": 2300}')
        self.answers(2300, f'[ "$*" = "hyprsunset temperature" ] && [ ! -e {self.tmp}/asked ] && {{ touch {self.tmp}/asked; exit 0; }}')
        self.assertNotIn('restart', self.run_it())
        self.assertEqual((self.tmp / 'kelvin').read_text(), '6500\n')
        self.assertIsNone(json.loads(self.status.read_text())['error'])

    def test_no_answer_between_two_tries_does_not_end_them(self):
        # Re-audit of 2.4.2, F-019: refused, then no answer to the next question, and 2300 K stayed.
        self.refuses(1, f'touch {self.tmp}/mute; exit 1')
        self.answers(2300, f'[ "$*" = "hyprsunset temperature 6500" ] && [ ! -e {self.tmp}/once ] && {{ touch {self.tmp}/once {self.tmp}/mute; exit 1; }}\n'
                           f'[ "$*" = "hyprsunset temperature" ] && [ -e {self.tmp}/mute ] && {{ rm {self.tmp}/mute; exit 0; }}')
        self.run_it()
        self.assertEqual((self.tmp / 'kelvin').read_text(), '6500\n')

    def test_a_dimming_cut_off_before_its_level_was_noted_is_undone(self):
        # External review of 2.4.2, F-007: the driver stopped at 12, the file still said 1.
        self.quickly()
        light = self.tmp / 'backlight/intel_backlight'
        light.mkdir(parents=True)
        self.command = self.command.replace('/sys/class/backlight/', f'{self.tmp}/backlight/')
        (self.fake / 'brightnessctl').write_text(f'#!/bin/sh\nn=$5; [ "$n" -lt 12 ] && n=12; echo "$n" > {light}/brightness\n')
        (self.fake / 'brightnessctl').chmod(0o755)
        # A level the user set before the next start is theirs (CodeRabbit on 2.4.2).
        # One that refuses the question for now is left for the next start (re-audit of 2.4.2, F-022).
        light.joinpath('brightness').write_text('30\n')
        noted = dict(device='intel_backlight', before=70, low=1, pending=True)
        sunshift.atomic_json(self.tmp / 'laptop.json', noted)
        plain = (self.fake / 'brightnessctl').read_text()
        (self.fake / 'brightnessctl').write_text(plain.replace('n=$5;', f'[ -e {self.tmp}/second ] || {{ touch {self.tmp}/second; exit 1; }}; n=$5;'))
        self.run_it()
        self.assertEqual((light / 'brightness').read_text().strip(), '30')
        self.assertEqual(json.loads((self.tmp / 'laptop.json').read_text()), noted)
        # Asked, but the user's 30 could not be put back at once (cubic on 2.4.2): tried again, else noted for the next start.
        for failures, level in ((1, '30'), (9, '12')):
            with self.subTest(failures=failures):
                (light / 'brightness').write_text('30\n')
                (self.tmp / 'n').write_text('')
                sunshift.atomic_json(self.tmp / 'laptop.json', noted)
                (self.fake / 'brightnessctl').write_text(plain.replace('n=$5;', f'[ "$5" = 30 ] && [ $(wc -c < {self.tmp}/n) -lt {failures} ] && {{ printf x >> {self.tmp}/n; exit 1; }}; n=$5;'))
                self.run_it()
                self.assertEqual((light / 'brightness').read_text().strip(), level)
                left = self.tmp / 'laptop.json'
                self.assertEqual(json.loads(left.read_text()) if left.exists() else None,
                                 None if failures == 1 else dict(device='intel_backlight', before=30, low=12, pending=False))
        (self.fake / 'brightnessctl').write_text(plain)
        # A 0 of the user's that could not be put back is a level like any other (CodeRabbit on 2.4.2).
        (light / 'brightness').write_text('12\n')
        sunshift.atomic_json(self.tmp / 'laptop.json', dict(device='intel_backlight', before=0, low=12))
        (self.fake / 'brightnessctl').write_text(plain.replace('n=12', 'n=$5'))
        self.run_it()
        self.assertEqual((light / 'brightness').read_text().strip(), '0')
        (self.fake / 'brightnessctl').write_text(plain)
        for pending, stood, level in ((True, '12', '70'), (False, '12', '12'), (True, '40', '40'), (True, '70', '70')):
            with self.subTest(pending=pending, stood=stood):
                (light / 'brightness').write_text(f'{stood}\n')
                sunshift.atomic_json(self.tmp / 'laptop.json', dict(device='intel_backlight', before=70, low=1) | (dict(pending=True) if pending else {}))
                self.run_it()
                self.assertEqual((light / 'brightness').read_text().strip(), level)
                self.assertFalse((self.tmp / 'laptop.json').exists())

    def test_a_screen_already_neutral_is_not_sent_through_6500(self):
        # hyprsunset's 6500 K is a trace warmer than neutral (F-420).
        self.quickly()
        self.status.write_text('{"temperature": 6500, "sent": 6500}')
        self.answers(6500)
        self.assertEqual(self.run_it(), self.PLAIN)

    def test_the_bar_is_not_told_to_look_when_a_next_process_took_over(self):
        # To the next Sunshift a `nightlight refresh` would be a press of the night-light key.
        with open(self.lock, 'w') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.run_it()
        self.assertFalse((self.tmp / 'told').exists())

    def test_a_bar_that_is_gone_does_not_fail_the_reset(self):
        self.quickly()
        (self.fake / 'omarchy-shell').write_text('#!/bin/sh\nexit 1\n')
        self.run_it()  # check=True: it ends with 0
        self.assertEqual(json.loads(self.status.read_text())['error'], None)

    def test_the_colour_sent_last_counts_not_the_one_the_fade_stands_at(self):
        # bildschirme-1 = leiste-1: a slow fade sends a colour only every 4 K, while the status named the step between.
        # Switched off in such a moment, the reset took Sunshift's own colour for someone else's and left the screen
        # warm, with no error said. The status now names the colour sent, and the reset compares with that one.
        self.quickly()
        reset = self.RESET
        for status, shown, own in (('{"temperature": 6064, "sent": 6067}', 6067, True),
                                   ('{\n  "sent": 6067,\n  "temperature": 6064\n}', 6067, True),
                                   ('{"temperature": 6064, "sent": 6067}', 6064, False),  # the fade's step: never on the screen
                                   ('{"temperature": 6064, "sent": 6067}', 4000, False),
                                   ('{"preview": {"temperature": 3000}, "sent": 6067, "temperature": 6064}', 6067, True)):
            with self.subTest(status=status, shown=shown):
                self.status.write_text(status)
                self.log.unlink(missing_ok=True)
                self.answers(shown)
                self.assertEqual(self.run_it(), reset if own else [reset[0], reset[4]])
                said = json.loads(self.status.read_text())
                self.assertEqual((said['stopped'], said['error']), (True, None))

    def test_a_status_without_the_colour_sent_counts_within_a_fades_step(self):
        # A status that names no colour sent (written by a process of a version before, or by hand): the colour of
        # the fade counts, and one less than the 4 K of a fade's step away from it is still Sunshift's own.
        self.quickly()
        reset = self.RESET
        for status, shown, own in (('{"temperature": 3000}', 3002, True), ('{"temperature": 3000}', 2997, True),
                                   ('{"temperature": 3000}', 3004, False), ('{"temperature": 3000}', 2996, False),
                                   ('{"temperature": 3000, "sent": null}', 3003, True),
                                   ('{"temperature": 3000, "sent": null}', 4000, False)):
            with self.subTest(status=status, shown=shown):
                self.status.write_text(status)
                self.log.unlink(missing_ok=True)
                self.answers(shown)
                self.assertEqual(self.run_it(), reset if own else [reset[0], reset[4]])

    def test_the_service_tears_down_also_when_its_last_process_left_the_colours(self):
        self.assertIn('if (!daemon.running && !root.coloursLeft) return', SERVICE)
        self.assertIn('onStarted: { root.startedAt = Date.now(); root.coloursLeft = false }', SERVICE)
        self.assertIn('root.coloursLeft = !(exitStatus === 0 && exitCode === 0)', SERVICE)

    def test_a_reset_that_failed_is_said(self):
        self.hyprctl(1)
        self.run_it()
        self.assertEqual(json.loads(self.status.read_text())['error'], sunshift.NOT_NEUTRAL)

    def test_the_status_is_never_written_through_a_link(self):
        # files-1: the text went to status.json.tmp first, a name anyone can know. A link put there was followed: the
        # file it named was overwritten, and status.json became the link.
        self.quickly()
        notes = self.tmp / 'notes.txt'
        notes.write_text('keep')
        (self.tmp / 'status.json.tmp').symlink_to(notes)
        self.run_it()
        self.assertEqual(notes.read_text(), 'keep')
        self.assertFalse(self.status.is_symlink())
        self.assertTrue(json.loads(self.status.read_text())['stopped'])
        self.assertEqual(sorted(p.name for p in self.tmp.glob('status.json*')), ['status.json', 'status.json.tmp'])

    def test_a_status_that_cannot_be_put_in_place_leaves_no_file_behind(self):
        self.quickly()
        (self.fake / 'mv').write_text('#!/bin/sh\nexit 1\n')
        (self.fake / 'mv').chmod(0o755)
        self.run_it()
        self.assertEqual([p.name for p in self.tmp.glob('status.json*')], ['status.json'])

    def test_a_hyprsunset_that_hangs_ends_the_reset_and_is_said(self):
        # processes-5: the reset waited for hyprctl without a limit and held the lock meanwhile, so Sunshift could not
        # start again until someone ended that hyprctl by hand. Three seconds for each call, as in the program itself.
        self.quickly()
        (self.fake / 'timeout').write_text(f'#!/bin/sh\n[ "$1" = 3 ] || exit 99\nshift\nexec {shutil.which("timeout")} 0.3 "$@"\n')
        (self.fake / 'timeout').chmod(0o755)
        (self.fake / 'hyprctl').write_text(f'#!/bin/sh\necho "$*" >> {self.log}\nexec {shutil.which("timeout")} 40 tail -f /dev/null\n')
        self.assertEqual(self.run_it(), self.SILENT)
        said = json.loads(self.status.read_text())
        self.assertEqual((said['stopped'], said['error']), (True, sunshift.NOT_NEUTRAL))

    def test_nothing_the_reset_starts_keeps_the_lock(self):
        # processes-5: what hyprctl leaves running must not hold the lock the next process needs.
        self.quickly()
        left = self.tmp / 'left'
        (self.fake / 'hyprctl').write_text(f'#!/bin/sh\ntail -f /dev/null >/dev/null 2>&1 &\necho $! >> {left}\n')
        self.addCleanup(lambda: [os.kill(int(number), signal.SIGKILL) for number in (left.read_text().split() if left.exists() else [])])
        self.run_it()
        self.assertEqual(len(left.read_text().split()), len(self.SILENT))
        with open(self.lock, 'w') as free:
            fcntl.flock(free, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_a_failed_reset_with_nothing_holding_the_colours_is_no_error(self):
        # Review of 13.12., Antigravity F-005: with a screen kept neutral the helper answers hyprsunset's socket. When
        # the plugin goes, the helper waits for a next process that never comes, ends, and the screens go neutral;
        # the reset after it then found no socket and said the colours were not reset. With no hyprsunset running
        # and no socket left, nothing holds a colour: the screens are neutral.
        self.quickly()
        self.hyprctl(3)
        self.pgrep(1)
        self.assertEqual(self.run_it(), self.SILENT)
        said = json.loads(self.status.read_text())
        self.assertEqual((said['stopped'], said['error']), (True, None))

    def test_a_failed_reset_is_said_while_something_may_still_hold_the_colours(self):
        # A hyprsunset that runs (pgrep 0) is covered above; pgrep failing itself, or the helper's socket still there
        # (a helper that hangs), keep the error too.
        self.quickly()
        self.hyprctl(3)
        self.pgrep(2)
        self.run_it()
        self.assertEqual(json.loads(self.status.read_text())['error'], sunshift.NOT_NEUTRAL)
        self.pgrep(1)
        place = self.tmp / 'hypr/test/.hyprsunset.sock'
        place.parent.mkdir(parents=True)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as held:
            held.bind(str(place))
            self.run_it()
        self.assertEqual(json.loads(self.status.read_text())['error'], sunshift.NOT_NEUTRAL)

    def test_the_reset_holds_the_lock_so_a_new_process_cannot_start_under_it(self):
        # Codex on 2.0, F-001: the lock was only looked at. A process starting after the last look set its colour and
        # status, and the reset then wrote over both. Now the reset happens under the lock.
        flock = shutil.which('flock')
        (self.fake / 'hyprctl').write_text(f'#!/bin/sh\n{flock} -n {self.lock} true; echo "$* free=$?" >> {self.log}\n')
        self.assertEqual(self.run_it(), [f'{line} free=1' for line in self.SILENT])
        self.assertTrue(json.loads(self.status.read_text())['stopped'])
        with open(self.lock, 'w') as free:
            fcntl.flock(free, fcntl.LOCK_EX | fcntl.LOCK_NB)  # and it is let go of afterwards

    def test_without_the_locks_folder_the_screens_still_go_neutral(self):
        (self.fake / 'sleep').write_text('#!/bin/sh\nexit 0\n')
        (self.fake / 'sleep').chmod(0o755)
        self.lock = self.tmp / 'gone' / 'daemon.lock'
        self.assertEqual(self.run_it(), self.SILENT)
        self.assertTrue(json.loads(self.status.read_text())['stopped'])

    def test_a_process_that_starts_after_the_last_look_keeps_its_colours(self):
        # The next process takes the lock right after the last (150th) look found it free: nothing is reset, and the
        # status stays the new process's. A stand-in flock says when that look is over and waits until the lock is
        # taken; a stand-in sleep keeps the 15 seconds short.
        # On 12.12. a restart of the bar took about 10 seconds before the next process ran; 5 seconds were too short.
        flock, count = shutil.which('flock'), self.tmp / 'looks'
        asked, taken = self.tmp / 'asked', self.tmp / 'taken'
        os.mkfifo(asked)
        os.mkfifo(taken)
        (self.fake / 'sleep').write_text('#!/bin/sh\nexit 0\n')
        (self.fake / 'flock').write_text(
            f'#!/bin/sh\nn=$(($(cat {count} 2>/dev/null || echo 0) + 1)); echo "$n" > {count}\n{flock} "$@"; r=$?\n'
            f'if [ "$n" -eq 150 ]; then echo now > {asked}; read -r _ < {taken}; fi\nexit "$r"\n')
        for name in ('sleep', 'flock'):
            (self.fake / name).chmod(0o755)
        held = []

        def take():
            asked.read_text()  # waits for the last look
            held.append(open(self.lock, 'a'))  # noqa: SIM115 - held until the test ends
            fcntl.flock(held[0], fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.status.write_text('{"updated": 2, "temperature": 3100}')
            taken.write_text('ok\n')
        starter = threading.Thread(target=take, daemon=True)
        starter.start()
        self.addCleanup(lambda: [each.close() for each in held])
        self.assertEqual(self.run_it(), [])
        starter.join(30)
        self.assertGreaterEqual(int(count.read_text()), 150)
        self.assertEqual(json.loads(self.status.read_text()), dict(updated=2, temperature=3100))


class Text(unittest.TestCase):
    """Service.qml cannot run in a test: these hold what the rest relies on."""
    node = Logic.node

    def test_commands_of_the_bar_run_one_at_a_time_in_the_order_they_came(self):
        # Astra on 2.0, open risks (R3): each command was a process of its own, and a resume pressed right after a
        # pause could take the program's lock first, so the pause won. Here the first command's process answers late
        # and the others wait for it; a location search runs apart; a command hanging 30 s lets the next go.
        functions = []
        for name in ('run', 'withdraw', 'nextJob', 'launch'):
            found = re.search(rf'\n  function {name}\(([^)]*)\) \{{\n(.*?)\n  \}}\n', SERVICE, re.S)
            functions.append(f'function {name}({found[1]}) {{\n{found[2]}\n}}')
        # What the 30-second limit of a revoke does, as shipped (the Timer itself cannot run here).
        passed = re.search(r'\n  Timer \{ id: withdrawLimit; interval: 30000; onTriggered: \{ (.*?) \} \}\n', SERVICE)
        functions.append(f'function withdrawLimitPassed() {{ {passed[1]} }}')
        script = ('const Module = require("module"); const fs = require("fs");\n'
                  'Module._extensions[".js"] = (m, name) => m._compile(fs.readFileSync(name, "utf8").replace(/^\\.pragma library/, ""), name);\n'
                  f'const Logic = require({json.dumps(str(ROOT / "ServiceLogic.js"))});\n' + '''
const started = [], waiting = [], order = []
const jobLimit = { restart() {}, stop() {} }
const limit = []
const withdrawLimit = { restart() { limit.push("restart") }, stop() { limit.push("stop") } }
const runner = { createObject: (parent, o) => { const job = { name: o.name, done: o.done, set running(v) {
  started.push(job.command.slice(3).map(word => word === "--stdin" ? job.input : word).join(" ")); waiting.push(job) } }; return job } }
const root = { jobs: [], withdrawing: 0, withdrawRound: 0, jobRunning: 0, jobCount: 0, program: ["py", "-P", "run.py"], dropPreview() {} }
FUNCTIONS
Object.assign(root, { run, withdraw, nextJob, launch })
function answer(job) { waiting.splice(waiting.indexOf(job), 1); job.done && job.done({ ok: true }) }
root.run("pause", ["pause", "--minutes", "60"], () => order.push("pause"))
root.run("resume", ["resume"], () => order.push("resume"))
root.run("locate", ["locate", "Bern"], () => order.push("locate"))
const first = started.slice()
answer(waiting.find(j => j.command[3] === "locate"))
answer(waiting.find(j => j.command[3] === "pause"))
const second = started.slice()
answer(waiting[0])
root.run("quit", ["quit"]); root.run("toggle", ["toggle"])
const hung = started.slice()
root.jobRunning = 0; root.nextJob()  // jobLimit: 30 s passed
const queue = [first, second, order.slice(), hung, started.slice(), root.jobs.length]
// F-302: taking a consent back does not wait. `toggle` hangs; a switching-on waits behind it.
const on = ["set", JSON.stringify({ auto_locate: true }), "--asked", "5"], off = ["set", JSON.stringify({ auto_locate: false }), "--asked", "6"]
answer(waiting.find(j => j.command[3] === "quit"))  // the one that hung ends after all
const from = started.length, dropped = []
root.run("set", on, result => dropped.push(result))
root.run("set", off, () => order.push("off"))
const revoke = { started: started.slice(from), waiting: root.jobs.length, withdrawing: root.withdrawing, dropped: dropped.slice(), limit: limit.slice() }
root.run("set", ["set", JSON.stringify({ auto_locate: true }), "--asked", "7"])
answer(waiting.find(j => j.command[3] === "toggle"))
revoke.held = started.slice(from)  // the queue waits for the revoke
answer(waiting.find(j => j.command[3] === "set"))
revoke.after = started.slice(from)
revoke.ended = [root.withdrawing, limit.slice(), order.slice(-1)]
answer(waiting[0])
// S2: a revoke that never answers holds the queue for 30 seconds, not for good.
const stuck = started.length
root.run("set", off)
root.run("toggle", ["toggle"]); root.run("pause", ["pause"])
const hangs = { before: started.slice(stuck), withdrawing: root.withdrawing }
withdrawLimitPassed()  // 30 s passed
hangs.after = started.slice(stuck)
answer(waiting.find(j => j.command[3] === "set"))  // its answer comes after all: the count stays at 0
hangs.late = root.withdrawing
answer(waiting.find(j => j.command[3] === "toggle")); answer(waiting[0])
// The answer of a revoke given up on comes while a newer revoke runs: the queue goes on waiting for the newer one.
const late = started.length, asked = n => j => j.command[6] === String(n)
root.run("set", ["set", JSON.stringify({ osm_search: false }), "--asked", "1"])
withdrawLimitPassed()  // 30 s passed
root.run("set", ["set", JSON.stringify({ osm_search: false }), "--asked", "40"])
root.run("set", ["set", JSON.stringify({ osm_search: true }), "--asked", "41"])
const stops = limit.filter(word => word === "stop").length
answer(waiting.find(asked(1)))
const overtaken = { held: started.slice(late), withdrawing: root.withdrawing, stopped: limit.filter(word => word === "stop").length - stops }
answer(waiting.find(asked(40)))
overtaken.after = started.slice(late)
overtaken.end = [root.withdrawing, limit.filter(word => word === "stop").length - stops]
answer(waiting[0])
// S3: switched off along with another setting, the "off" goes ahead and the whole command waits its turn.
const mix = started.length
root.run("toggle", ["toggle"])
root.run("set", ["set", JSON.stringify({ night: 3500, auto_locate: false }), "--asked", "9"], () => order.push("mixed"))
const mixed = { at: started.slice(mix), waiting: root.jobs.map(j => j.args.join(" ")) }
answer(waiting.find(j => j.command[3] === "set"))
mixed.told = order.slice(-1)[0]  // the "off" alone is not the command's answer
answer(waiting.find(j => j.command[3] === "toggle"))
mixed.then = started.slice(mix)
answer(waiting[0])
mixed.end = [order.slice(-1)[0], root.jobs.length, root.withdrawing]
console.log(JSON.stringify([queue, revoke, hangs, mixed, overtaken]))
'''.replace('FUNCTIONS', '\n'.join(functions)))
        out = json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)
        (first, second, order, hung, started, left), revoke, hangs, mixed, overtaken = out
        self.assertEqual(first, ['pause --minutes 60', 'locate Bern'])  # resume waits; the search does not
        self.assertEqual(second, ['pause --minutes 60', 'locate Bern', 'resume'])
        self.assertEqual(order, ['locate', 'pause', 'resume'])
        self.assertEqual(hung, ['pause --minutes 60', 'locate Bern', 'resume', 'quit'])
        self.assertEqual(started[-1], 'toggle')
        self.assertEqual(left, 0)
        off = 'set {"auto_locate":false} --asked 6'
        self.assertEqual(revoke['started'], [off])  # at once, beside the hanging toggle
        self.assertEqual((revoke['waiting'], revoke['withdrawing'], revoke['limit']), (0, 1, ['restart']))
        self.assertEqual([(d['ok'], d['error']) for d in revoke['dropped']],
                         [(False, 'This permission was withdrawn. Turn it on again if needed.')])  # the older "on" is told so
        self.assertEqual(revoke['held'], [off])  # toggle answered, the later "on" still waits for the revoke
        self.assertEqual(revoke['after'], [off, 'set {"auto_locate":true} --asked 7'])
        self.assertEqual(revoke['ended'], [0, ['restart', 'stop'], ['off']])
        self.assertEqual((hangs['before'], hangs['withdrawing']), ([off], 1))
        self.assertEqual(hangs['after'], [off, 'toggle'])
        self.assertEqual(hangs['late'], 0)
        self.assertEqual(mixed['at'], ['toggle', 'set {"auto_locate":false} --asked 9'])
        self.assertEqual(mixed['waiting'], ['set {"night":3500,"auto_locate":false} --asked 9'])
        self.assertNotEqual(mixed['told'], 'mixed')
        self.assertEqual(mixed['then'], ['toggle', 'set {"auto_locate":false} --asked 9', 'set {"night":3500,"auto_locate":false} --asked 9'])
        self.assertEqual(mixed['end'], ['mixed', 0, 0])
        offs = ['set {"osm_search":false} --asked 1', 'set {"osm_search":false} --asked 40']
        self.assertEqual((overtaken['held'], overtaken['withdrawing'], overtaken['stopped']), (offs, 1, 0))
        self.assertEqual(overtaken['after'], offs + ['set {"osm_search":true} --asked 41'])
        self.assertEqual(overtaken['end'], [0, 1])

    def test_a_command_gets_its_input_once_and_then_the_end_of_it(self):
        # network-1. Each command here is a process of its own, so stdin never has to be opened again.
        runner = SERVICE[SERVICE.index('    id: runner\n'):SERVICE.index('  // Runs the program with these arguments')]
        self.assertIn('property string input: ""\n', runner)
        self.assertIn('stdinEnabled: true\n      onStarted: { job.write(job.input); job.stdinEnabled = false }\n', runner)
        self.assertEqual(len(re.findall(r'\bwrite\(', SERVICE)), 1)

    def test_the_status_is_watched_and_the_tick_reads_it_only_when_due(self):
        # A17 idle: watched (made, replaced, removed and made again are seen within milliseconds); the 2-second tick
        # keeps the time current and reads the file only when ServiceLogic.readDue says so.
        self.assertRegex(SERVICE, r'id: statusFile\n\s+path: root.runtimeDir \+ "/status.json"\n\s+watchChanges: true')
        self.assertIn('onFileChanged: reload()', SERVICE)
        self.assertIn('Timer { interval: 2000; running: true; repeat: true; onTriggered: root.tick() }', SERVICE)
        self.assertIn('function tick() { root.now = Date.now() / 1000; if (Logic.readDue(root.statusText, ++root.ticks)) statusFile.reload() }', SERVICE)
        self.assertEqual(len(re.findall(r'onTriggered: root\.readStatus\(\)', SERVICE)), 0)

    def handlers(self, target):
        block = SERVICE[SERVICE.index(f'target: {target}'):]
        block = block[:block.index('\n  }\n')]
        return {name: len([a for a in arguments.split(',') if a.strip()])
                for name, arguments in re.findall(r'^    function (\w+)\((.*?)\): \w+ \{', block, re.M)}

    def test_the_service_answers_omarchys_night_light(self):
        self.assertEqual(self.handlers('"nightlight"'), dict(status=0, refresh=0, enable=0, disable=0, toggle=0))
        # Omarchy's bar indicator for the night light reads `enabled` and calls setNightlight.
        self.assertIn('readonly property bool enabled: false', SERVICE)
        self.assertIn('function setNightlight(value) { root.nightlight("toggle") }', SERVICE)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_omarchys_indicator_pauses_and_resumes_in_turn(self):
        # Astra's probe I1 (release audit 14.12., A09): the click of Omarchy's own indicator as its file sends it
        # (setNightlight(!root.active), with `enabled` as active), through Service.qml's setNightlight, into the
        # program's command. One click pauses, the next resumes.
        indicator = 'setNightlight(!root.active)'
        path = Path('/usr/share/omarchy/shell/plugins/bar/indicators/NightLight.qml')
        if path.exists():
            self.assertIn(indicator, path.read_text())
        active = re.search(r'readonly property bool enabled: (true|false)', SERVICE)[1]
        body = re.search(r'function setNightlight\(value\) \{ (.*?) \}\n', SERVICE)[1]
        script = f"""
let paused = false, sent = []
const root = {{ nightlight: action => {{ const s = L.nightlightAction(action, {{running: true, paused}}, false);
  if (s.run) {{ sent.push(s.run[0]); paused = s.run[0] === "pause" }} }} }}
const setNightlight = function(value) {{ {body} }}
for (let click = 0; click < 4; click++) setNightlight(!{active})
sent"""
        self.assertEqual(self.node('(() => {' + script.replace('\nsent', '\nreturn sent') + '})()'),
                         ['pause', 'resume', 'pause', 'resume'])

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_quick_clicks_go_by_the_commands_on_their_way_not_by_the_old_status(self):
        # Codex release review 15.12., F-005: the click was turned into pause or resume by the status of that moment.
        # Two clicks before the background process wrote the next status both read "on", and both paused. Here the
        # status never changes while the clicks come, and the commands answer only afterwards.
        found = re.search(r'\n  function nightlight\(([^)]*)\) \{\n(.*?)\n  \}\n', SERVICE, re.S)
        script = ('const Module = require("module"); const fs = require("fs");\n'
                  'Module._extensions[".js"] = (m, name) => m._compile(fs.readFileSync(name, "utf8").replace(/^\\.pragma library/, ""), name);\n'
                  f'const Logic = require({json.dumps(str(ROOT / "ServiceLogic.js"))});\n'
                  f'function nightlight({found[1]}) {{\n{found[2]}\n}}\n' + '''
let view = { running: true, paused: false }, sent = [], waiting = []
const root = { nightWish: null, nightWaiting: 0, nightEnded: 0, check: "", freshView: () => view, start() {},
  run: (name, args, done) => { sent.push(args[0]); waiting.push(done) } }
const answers = []
for (let click = 0; click < 4; click++) answers.push(nightlight("toggle"))
const clicks = sent.slice()
answers.push(nightlight("disable"), nightlight("enable"), nightlight("enable"))
const all = sent.slice()
// The commands end; the status still shows the old state for a moment, then the new one.
waiting.forEach(done => done({ ok: true }))
const behind = { running: true, paused: true }
const stale = Logic.nightWish(root.nightWish, root.nightWaiting, root.nightEnded, behind, root.nightEnded + 100)
const late = Logic.nightWish(root.nightWish, root.nightWaiting, root.nightEnded, behind, root.nightEnded + Logic.WISH_SETTLES_MS)
const agreed = Logic.nightWish(root.nightWish, root.nightWaiting, root.nightEnded, view, root.nightEnded + 100)
view = behind; root.nightEnded -= 5000  // paused elsewhere, seconds later
nightlight("toggle")
console.log(JSON.stringify([clicks, answers, all, stale, late, agreed, sent.slice(all.length), root.nightWaiting]))
''')
        out = json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)
        clicks, answers, everything, stale, late, agreed, after, waiting = out
        self.assertEqual(clicks, ['pause', 'resume', 'pause', 'resume'])
        self.assertEqual(answers, ['disabled', 'enabled', 'disabled', 'enabled', 'disabled', 'enabled', 'enabled'])
        self.assertEqual(everything[4:], ['pause', 'resume'], 'disable then enable ends switched on; a second enable sends nothing')
        self.assertIs(stale, True, 'right after the last command the wish still counts')
        self.assertIsNone(late, 'and no longer once the status had time to follow')
        self.assertIsNone(agreed, 'nor once the status agrees')
        self.assertEqual((after, waiting), (['resume'], 1), 'paused elsewhere meanwhile: the status says so, the click resumes')

    def test_the_wish_of_commands_on_their_way_decides(self):
        on, paused = dict(running=True, paused=False), dict(running=True, paused=True)
        hour = ['pause', '--minutes', '60']
        for action, view, wish, run in (('toggle', on, False, ['resume']), ('toggle', paused, True, hour),
                                        ('enable', on, False, ['resume']), ('enable', paused, True, None),
                                        ('disable', paused, True, hour), ('disable', on, False, None),
                                        ('toggle', on, None, hour), ('toggle', paused, None, ['resume'])):
            with self.subTest(action=action, view=view, wish=wish):
                step = self.node(f'L.nightlightAction({json.dumps(action)}, {json.dumps(view)}, false, {json.dumps(wish)})')
                self.assertEqual(step['run'], run)
        # Not running: the wish of an earlier command does not keep Sunshift from being started.
        self.assertEqual(self.node('L.nightlightAction("enable", {running: false, paused: false}, false, true)'),
                         dict(answer='enabled', run=['resume'], start=True))
        self.assertEqual(self.node(f'[L.nightWish(null, 3, 0, {json.dumps(on)}, 5), L.nightWish(false, 1, 0, {json.dumps(on)}, 99999), '
                                   f'L.nightWish(false, 0, 0, {json.dumps(paused)}, 5)]'), [None, False, None])

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_switching_on_twice_never_pauses(self):
        # The separate commands keep their meaning: `nightlight enable` twice stays on, `disable` twice stays off.
        on, paused = dict(running=True, paused=False), dict(running=True, paused=True)
        for state in (on, paused):
            self.assertNotEqual(self.node(f'L.nightlightAction("enable", {json.dumps(state)}, false)')['run'],
                                ['pause', '--minutes', '60'])
            self.assertIsNone(self.node(f'L.nightlightAction("disable", {json.dumps(paused)}, false)')['run'])

    def test_every_way_in_drops_the_waiting_preview(self):
        # Astra's probe I2 (release audit 14.12., A08): the panel, the bar's commands, the keys and Omarchy's night
        # light all run their command through run(), which drops the preview waiting when the command ends it; the
        # program leaves out one still on its way, by the time it was asked for.
        run = SERVICE[SERVICE.index('  function run(name, args, done) {'):]
        run = run[:run.index('\n  }\n')]
        self.assertIn('if (Logic.endsPreview(args[0])) root.dropPreview()', run)
        self.assertIn('root.previewAsked = Date.now() / 1000', SERVICE)
        self.assertIn('["preview", String(step.send), "--asked", String(root.previewAsked)]', SERVICE)
        for name in ('pause', 'resume', 'extend', 'evening', 'tomorrow', 'profile', 'hold', 'quit', 'toggle', 'brightness'):
            self.assertTrue(self.node(f'L.endsPreview({json.dumps(name)})'), name)
        self.assertFalse(self.node('L.endsPreview("preview")'))
        # The end of a slider let go takes the same queue: after the colours before it, before those after it.
        self.assertIn('root.previewNext(Logic.enqueue(root.previewQueue, "off", false))', SERVICE)
        self.assertEqual(self.node('L.dequeue(L.enqueue(L.enqueue(L.idle(), 3500, false).q, "off", false).q).send'), 'off')
        # The queue itself: the waiting colour goes, the running one is still counted.
        self.assertEqual(self.node('L.dequeue(L.drop(L.enqueue(L.enqueue(L.idle(), 3500, false).q, 3000, false).q))'),
                         dict(q=dict(busy=False, waiting=None), send=None))

    def test_every_command_has_a_handler_with_a_fixed_number_of_arguments(self):
        handlers = self.handlers('root.pluginId')
        own = dict(open=0, status=0, result=0, version=0, start=0, finishUpdate=0)
        for name, given, _ in COMMANDS:
            self.assertEqual(handlers.get(name), len(given), name)  # the bar finds a command by its number of arguments
        self.assertEqual(set(handlers), {name for name, _, _ in COMMANDS} | set(own))
        self.assertEqual({name: handlers[name] for name in own}, own)
        for name in set(handlers) - set(own):
            self.assertRegex(SERVICE, rf'function {name}\([^)]*\): string \{{ return root\.send\("{name}", \[')

    def test_the_details_list_every_command(self):
        for name in self.handlers('root.pluginId'):
            self.assertRegex(DETAILS, rf'omarchy-shell passport0819\.sunshift {name}\b', name)

    def test_the_daemon_is_a_child_of_the_bar_and_ends_with_it(self):
        self.assertIn('command: root.program.concat(["daemon", "--child"], daemon.resume ? ["--resume"] : [])', SERVICE)
        self.assertIn('if (daemon.running || !root.wanted || !Logic.mayStart(root.check)) return', SERVICE)
        # Switched off or removed: asked to end, and the screens neutral, by a command that needs nothing from the
        # plugin's folder (it may be gone already).
        end = SERVICE[SERVICE.index('Component.onDestruction'):]
        self.assertIn('Quickshell.execDetached(["sh", "-c",', end)
        self.assertIn('kill -USR1 "$1"', end)
        self.assertIn('hyprctl hyprsunset identity', end)
        self.assertNotIn('root.here', end)
        # Named once, as the text the process's command line is compared with (ours): nothing of it is run.
        self.assertEqual(end.count('root.program'), 1)
        self.assertEqual((end.count('$5'), end.count('ours "$1" "$5"')), (3, 3))

    def test_nothing_of_systemd_or_the_home_folder_is_used(self):
        for text in (SERVICE, LOGIC):
            for word in ('systemctl', '.local/bin', '.local/share/sunshift', 'journalctl'):
                self.assertNotIn(word, text)

    def test_finish_the_update_runs_from_the_service(self):
        self.assertIn('command: ["bash", root.here + "migration/check.sh"]', SERVICE)
        # Which script, finish-update.sh or take-over.sh, is ServiceLogic.updateScript's (tested above).
        self.assertIn('command: ["bash", root.here + finishProc.script]', SERVICE)
        self.assertIn('finishProc.script = Logic.updateScript(root.check)', SERVICE)
        # Its notes are read from its output. Those of a run that failed stay when the button is clicked again: the next
        # run may not repeat where a file was kept (final review of 2.1, update-1; second look, update-5).
        self.assertIn('stdout: StdioCollector { waitForEnd: true; onStreamFinished: root.updateNotes = Logic.updateNotes(text, root.updateNotes) }', SERVICE)
        self.assertIn('property var updateNotes: []', SERVICE)
        start = SERVICE[SERVICE.index('  function finishUpdate() {'):SERVICE.index('finishProc.running = true')]
        self.assertNotIn('root.updateNotes = []', start)
        for name in ('finish-update.sh', 'take-over.sh'):
            self.assertTrue((ROOT / 'migration' / name).is_file(), name)
        # The preview runs the same script with --preview, never the real one, and is not started while that one runs.
        self.assertIn('command: ["bash", root.here + "migration/finish-update.sh", "--preview"]', SERVICE)
        self.assertIn('if (planProc.running || finishProc.running || !Logic.canPreview(root.check)) return false', SERVICE)
        self.assertIn('var plan = Logic.updatePlan(text)', SERVICE)
        start = SERVICE[SERVICE.index('  function finishUpdate() {'):SERVICE.index('finishProc.running = true')]
        self.assertIn('planProc.running = false', start)  # a look still running would see the run's own changes
        self.assertIn('root.planned = false', start)
        self.assertIn('root.ownsNightlight = IpcRegistry.handlerFor("nightlight") === nightlightIpc', SERVICE)


if __name__ == '__main__':
    unittest.main()
