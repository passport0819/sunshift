"""The panel's JavaScript, taken out of Panel.qml and run with node, and checks on its text."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from common import ROOT, library, panel_text, program_text, run_node
import test_solar

QML = panel_text()  # the panel as one text; its parts are files of their own (common.panel_text)
# What the documents say: the short README and the details it links to.
README = (ROOT / 'README.md').read_text() + (ROOT / 'docs/DETAILS.md').read_text()


def function(name):
    """The source of a one-line function in Panel.qml, without its QML types."""
    line = re.search(rf'^\s*function {name}\((.*?)\)(?:: \w+)? (\{{.*\}})$', QML, re.M)
    return f'function {name}({re.sub(r": *[a-z]+", "", line[1])}) {line[2]}'


def binding(name):
    """The expression of a one-line readonly property of the panel."""
    return re.search(rf'^\s*readonly property \w+ {name}: (.*)$', QML, re.M)[1]


def head_value(title):
    """The value expression of the section head with this title, its lines joined."""
    head = re.search(rf'SectionHead \{{\s*(?:visible: [^\n]*\s*)?title: [^\n]*root\.tr\("{title}"\)[^\n]*\s*value: (.*?)\n\s*\}}', QML, re.S)[1]
    return ' '.join(line.strip() for line in head.split('\n'))


# The head of the shared slider names what runs, else what it is for.
HEAD_TITLE = 'title: timesBlock.pausing ? root.tr("PAUSE") : timesBlock.holds ? root.tr("HOLD") : root.info.app ? root.tr("PAUSE") : root.tr("FOR A WHILE")'
RULES = library('PanelRules.js', 'Rules')
LOGIC = library('ServiceLogic.js', 'Logic')

# A stand-in panel whose state words are worked out by the panel's own expressions: canStart, notRunning and
# holding as bindings, the heads of PAUSE and PROFILE as values; state() sets the rest and reads them all.
STATES = 'const Logic = (() => { ' + (ROOT / 'ServiceLogic.js').read_text().replace('.pragma library', '') + \
    '\nreturn { NOT_RUNNING } })()\n' \
    'const root = { stopped: false, barError: "", svc: null, info: {}, remaining: 0 }\n' + \
    ''.join(f'Object.defineProperty(root, "{name}", {{ get: () => {binding(name)} }})\n'
            for name in ('oldService', 'canStart', 'notRunning', 'holding')) + \
    function('pad') + '\n' + re.search(r'^  function clock\(seconds\) \{\n.*?\n  \}$', QML, re.M | re.S)[0] + \
    '\nroot.clock = clock\n' + \
    function('whileWords') + '\nroot.holdRemaining = 0\n' \
    f'const pauseHead = () => root.notRunning ? {head_value("PAUSE")} : whileWords(root.holding ? 3000 : 6500, !root.holding)\n' \
    f'const profileHead = () => {head_value("PROFILE")}\n' \
    'function state(s) { Object.assign(root, { stopped: false, barError: "", svc: null, info: {}, remaining: 0 }, s); ' \
    'return { canStart: root.canStart, notRunning: root.notRunning, pause: pauseHead(), profile: profileHead() } }\n'


# The panel's words, as they read without a catalogue: English, with %1 … filled in (I18n.js).
WORDS = RULES + (ROOT / 'I18n.js').read_text().replace('.pragma library', '') + \
    '\nconst WORDS = { tr: (k, ...a) => translate({}, k, a), loc: t => String(t === undefined || t === null ? "" : t) }\n'


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Functions(unittest.TestCase):
    def node(self, script):
        # Every stand-in for the panel (root) gets its tr() and loc().
        script = WORDS + (re.sub(r'\bconst root = \{', 'const root = { ...WORDS, ', script, count=1) if 'const root = {' in script
                          else 'const root = { ...WORDS }\n' + script)
        return json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)

    def test_ipc_pause_minutes(self):
        # The panel's own pause(minutes) comes first in the file; take the one from ShellIpc.
        ipc = re.search(r'function pause\(minutes: string\): string (\{.*\})', QML)[1]
        script = f'const seen = []; const root = {{ pause: m => seen.push(m) }}; function ipc(minutes) {ipc}\n' \
                 'for (const m of ["0", "15", "", "x", "-5", "90"]) ipc(m); console.log(JSON.stringify(seen))'
        self.assertEqual(self.node(script), [0, 15, 60, 60, 60, 90])

    def test_a_place_list_that_cannot_be_read_is_said_while_typing(self):
        # Astra on 2.0, A17: a broken index looked like "no places" while typing. Now its error is said.
        script = '''
const said = []
const root = { results: ["old"], say: (t, e) => said.push([t, e]), loc: t => "de:" + t }
LIVE
root.liveSaid = liveSaid
root.liveSaid({ ok: true, results: [{ name: "Bern" }] }); const found = root.results.length
root.liveSaid({ ok: true, results: [] }); const none = root.results.length
root.liveSaid({ ok: false, error: "The place list on this computer could not be read." })
console.log(JSON.stringify([found, none, root.results.length, said]))
'''.replace('LIVE', function('liveSaid'))
        self.assertEqual(self.node(script), [1, 0, 0, [['de:The place list on this computer could not be read.', True]]])


    def test_the_closed_panel_reads_no_status_file_of_its_own_with_a_service(self):
        # Astra on 2.0, A17 idle: the panel read status.json every 2 seconds, also while closed, besides the service.
        # With a service it takes the service's statusText; the place of up to 1.8.3 only while Sunshift 1.9's
        # service is installed beside it, or while no service answers yet.
        script = '''
const reads = []
const statusFile = { reload: () => reads.push("new") }, oldStatusFile = { reload: () => reads.push("old") }
const root = { runtimeDir: "/run/user/1/sunshift", stateDir: "/home/u/.local/state/sunshift", statusOld: "x",
  oldService: false, svc: { statusText: "{\\"updated\\": 5}", readStatus: () => reads.push("svc") }, read: [],
  readStatus(t) { this.read.push(t) }, fresher: (a, b) => a }
Object.defineProperty(root, "sharedStatus", { get() { return !!root.svc && typeof root.svc.statusText === "string" } })
DUE
STATUSTICK
SHARED
RELOAD
Object.assign(root, { oldStatusDue, statusTick, sharedRead, reloadStatus })
const out = []
function round() { reads.length = 0; root.read = []; root.statusTick(); out.push([reads.slice(), root.read.slice(), root.statusOld]) }
round()                                       // a service: no file read, its text judged
root.oldService = true; round()               // 1.9 beside it: the old place too
root.oldService = false; root.svc = null; round()  // no service yet: both files
root.stateDir = root.runtimeDir; round()      // no runtime folder: one place only
root.svc = { statusText: "{}", readStatus: () => reads.push("svc") }; reads.length = 0; root.reloadStatus(); out.push(reads.slice())
console.log(JSON.stringify(out))
'''.replace('DUE', function('oldStatusDue')).replace('STATUSTICK', function('statusTick')) \
            .replace('SHARED', function('sharedRead')).replace('RELOAD', function('reloadStatus'))
        self.assertEqual(self.node(script), [
            [[], ['{"updated": 5}'], ''],
            [['old'], ['{"updated": 5}'], ''],
            [['old', 'new'], [], ''],
            [['new'], [], ''],
            ['svc']])

    def test_a_first_start_names_the_fixed_times(self):
        # UX C1: with no place yet the fixed times rule; the row under the curve names them, warm from evening to morning.
        script = function('firstPlaceText') + '\nconsole.log(JSON.stringify([' \
            'firstPlaceText.call(null), (root.cfg = {morning: "06:45", evening: "21:30"}, firstPlaceText())]))'
        script = 'const root = { cfg: {} }\n' + script
        self.assertEqual(self.node(script), [
            'No place yet: the screen is warm from 20:00 to 07:00. Choose your place for sun times.',
            'No place yet: the screen is warm from 21:30 to 06:45. Choose your place for sun times.'])

    def test_a_first_start_claims_no_warm_screen_while_sunshift_is_off(self):
        # Review of U17 (R3-1): off, or not running, the row under the curve still said the screen is warm from 20:00
        # to 07:00, which was false then. It offers the place without that claim.
        script = 'const root = { cfg: {}, stopped: false, barError: "" }\n' + function('firstPlaceText') + \
            '\nconst seen = [firstPlaceText()]; root.stopped = true; seen.push(firstPlaceText()); root.stopped = false; ' \
            'root.barError = "Sunshift is not running."; seen.push(firstPlaceText()); console.log(JSON.stringify(seen))'
        self.assertEqual(self.node(script), [
            'No place yet: the screen is warm from 20:00 to 07:00. Choose your place for sun times.',
            'No place yet. Choose your place for sun times.', 'No place yet. Choose your place for sun times.'])
        de = json.loads((ROOT / 'i18n/de.json').read_text())
        self.assertEqual(de.get('No place yet. Choose your place for sun times.'),
                         'Noch kein Ort. Wähle deinen Ort für Sonnenzeiten.')

    def test_closing_the_search_returns_the_cursor_to_its_opener(self):
        # Review of U17 (R3-3): Search under the curve, then Esc, put the cursor on Choose at the very bottom. It goes
        # back to the control the search was opened from while that is still shown, else to Choose/Change.
        script = 'const root = {}\n' + function('searchBack') + \
            '\nconst change = {name: "change", visible: true}, first = {name: "first", visible: true}, ' \
            'gone = {name: "gone", visible: false}\n' \
            'console.log(JSON.stringify([searchBack(first, change), searchBack(gone, change), searchBack(null, change)]' \
            '.map(x => x.name)))'
        self.assertEqual(self.node(script), ['first', 'change', 'change'])
        # Text checks (handlers are not functions): the opener is kept on opening and used on closing. The whole way
        # runs in node in test_esc_returns_the_cursor_only_to_the_button_the_keyboard_opened_the_search_from.
        show = QML.split('function showSearch(from) {')[1].split('\n  }')[0]
        self.assertIn('if (!root.editingLocation) root.searchFrom = root.navOn && !!from && root.navItem === from ? from : null', show)
        self.assertLess(show.index('root.searchFrom = '), show.index('root.editingLocation = true'))
        self.assertIn('var back = root.searchBack(root.searchFrom, changeButton); root.searchFrom = null; root.navLater(back) }', QML)

    def test_esc_returns_the_cursor_only_to_the_button_the_keyboard_opened_the_search_from(self):
        # UX review fix 2 (G): Search clicked with the pointer while the keyboard cursor sat on another button took
        # that other button as the opener, and Esc sent the cursor there. Only the button that opened the search
        # counts, and only when the cursor was on it; otherwise Esc goes to Choose/Change as before.
        parts = []
        for name in ('showSearch', 'navCheck', 'navGo'):
            found = re.search(rf'\n  function {name}\(([^)\n]*)\) \{{\n(.*?)\n  \}}\n', QML, re.S)
            parts.append(f'function {name}({re.sub(r": *[a-z]+", "", found[1])}) {{\n{found[2]}\n}}')
        parts += [function('searchBack'), function('scrollFor')]
        closed = re.search(r'^  onEditingLocationChanged: (.*)$', QML, re.M)[1]
        field = QML[QML.index('id: locationField'):QML.index('onAccepted: root.accept(text)')]
        focused = re.search(r'onActiveFocusChanged: (.*)$', field, re.M)[1]
        script = '''
const later = [], Qt = { callLater: (f, ...a) => later.push(() => f(...a)) }
function flush() { while (later.length) later.shift()() }
const button = name => ({ name, visible: true, mapToItem: () => ({ y: 0 }) })
const firstSearchButton = button("Search"), otherButton = button("Use"), changeButton = button("Choose")
const sunTimesButton = button("Sun times")
const keyCatcher = { activeFocus: true, forceActiveFocus() { this.activeFocus = true; locationField.activeFocus = false } }
const locationField = { name: "field", visible: true, activeFocus: false,
  forceActiveFocus() { keyCatcher.activeFocus = false; this.activeFocus = true; with (locationField) { FOCUSED } } }
const layout = { forceLayout() {} }, locationColumn = layout, settingsBlock = layout, panelColumn = layout
const searchRow = { height: 30, mapToItem: () => ({ y: 900 }) }, scrollArea = { contentItem: { contentY: 0, height: 400 } }
const off = { running: false, stop() {} }, searchProc = off, liveProc = off, searchLimit = off, liveTimer = off
const Nav = { relocate: () => 0 }
const curveStop = {}  // the day curve's stop (2.1)
const root = { opened: true, navOn: false, navItem: null, navIndex: -1, picked: -1, searchFrom: null, searchSeq: 0, dayClear() {},
  results: [], _editing: false,
  get editingLocation() { return this._editing },
  set editingLocation(v) { const was = this._editing; this._editing = v; if (was !== v) with (root) { CLOSED } },
  navStops() { const items = [firstSearchButton, otherButton, sunTimesButton, changeButton].concat(root._editing ? [locationField] : []);
    return { items, geo: items.map(() => ({ y: 0, h: 30 })) } },
  navLater: prefer => Qt.callLater(root.navCheck, prefer || null) }
PARTS
for (const f of ["showSearch", "navCheck", "navGo", "searchBack", "scrollFor"]) root[f] = eval(f)
const out = []
function round(cursor, opener) {
  root.navOn = !!cursor; root.navItem = cursor; root.searchFrom = null
  root.showSearch(opener); flush()                    // the search opens, its field takes the keys
  const inField = root.navItem === locationField
  root.editingLocation = false; flush()               // Esc in the field
  out.push([inField, root.navItem ? root.navItem.name : null])
}
round(firstSearchButton, firstSearchButton)           // Enter on Search
round(otherButton, firstSearchButton)                 // Search clicked while the cursor was on Use
round(sunTimesButton, sunTimesButton)                 // Enter on Sun times without a place
round(null, firstSearchButton)                        // no keyboard at all
console.log(JSON.stringify(out))
'''.replace('FOCUSED', focused).replace('CLOSED', closed).replace('PARTS', '\n'.join(parts))
        self.assertEqual(self.node(script), [[True, 'Search'], [True, 'Choose'], [True, 'Sun times'], [True, 'Choose']])
        # Both openers say which button they are.
        self.assertIn('onClicked: root.showSearch(firstSearchButton)', QML)
        self.assertIn('onClicked: root.chooseMode("solar", sunTimesButton)', QML)
        self.assertIn('root.showSearch(from)', QML[QML.index('function chooseMode(mode, from) {'):QML.index('function firstPlaceText')])

    def test_the_suggestion_waits_for_a_read_after_the_place_list(self):
        # Codex on 2.0 (F-001): "Use" was enabled once the place list was prepared, while the panel still held the
        # suggestion read before it, with this computer's time zone. It is usable only once a read that started after
        # the last preparation has come in: (preparing, preparations done, the preparation the last read came after).
        script = function('suggestionReady') + '\nconsole.log(JSON.stringify([' \
            '[true, 0, 0], [false, 0, 0], [false, 1, 0], [false, 1, 1], [true, 1, 1], [false, 2, 1], [false, 2, 2]' \
            '].map(a => [suggestionReady(a[0], false, a[1], a[2]), suggestionReady(a[0], true, a[1], a[2])])))'
        # With a preparation that failed last (re-audit of the 13.12. review, Codex F-005) it is never usable.
        self.assertEqual(self.node(script), [[ready, False] for ready in (False, False, False, True, False, False, True)])

    def test_postal_agrees_with_the_search(self):
        script = 'const root = { clean: clean }\n' + function('clean') + '\n' + function('postal') + \
                 f'\nconsole.log(JSON.stringify({json.dumps(list(test_solar.Postal.YES + test_solar.Postal.NO))}.map(postal)))'
        self.assertEqual(self.node(script), [True] * len(test_solar.Postal.YES) + [False] * len(test_solar.Postal.NO))

    def test_the_curve_has_a_text_for_screen_readers(self):
        # Codex on 1.9.2 (F-005): the curve was only drawn; a screen reader heard neither the plan nor a pause's colour.
        day = [4000] * 84 + [5250] + [6500] * 155 + [5250] + [4000] * 48  # every 5 minutes: day 07:05 to 19:55
        # Codex, tenth look (F-006): day and evening close together, fades 07:00-08:00 and 20:00-21:00. The day colour
        # holds from 08:00 to 20:00, not from the first point within 50 K of it.
        fade = [max(0., min(1., (m - 420) / 60, (1260 - m) / 60)) for m in range(0, 1441, 5)]
        close = [round(6400 + 100 * f) for f in fade]
        late = [6500] * 13 + [5250] + [4000] * 82 + [5250] + [6500] * 192  # a day from 08:00 to 01:00
        bed = [2500] * 84 + [4500] + [6500] * 155 + [5250] + [4000] * 35 + [3250] + [2500] * 12  # bedtime 23:00
        script = 'const root = {pad: n => (n < 10 ? "0" : "") + n}\n' + function('curveText') + \
                 f'\nconsole.log(JSON.stringify([curveText({day}, 720, 6500, false), curveText({day}, 720, 3400, false), ' \
                 f'curveText({day}, 720, 3400, true), curveText({late}, 60, 6500, false), curveText([], 0, 0, false), ' \
                 f'curveText({close}, 720, 6500, false), ' \
                 'curveText(Array(289).fill(6500), 0, 6500, false), ' \
                 f'curveText({bed}, 1410, 2500, false, {{start: "23:00", kelvin: 2500, evening: 4000}})]))'
        self.assertEqual(self.node(script), [
            'Day colour 6500 K from 07:05 to 19:55, night 4000 K. Planned now 6500 K.',
            'Day colour 6500 K from 07:05 to 19:55, night 4000 K. Planned now 6500 K, the screen shows 3400 K.',
            'Day colour 6500 K from 07:05 to 19:55, night 4000 K. Planned now 6500 K.',
            'Day colour 6500 K from 08:05 to 01:00, night 4000 K. Planned now 6500 K.',
            "Today's colour curve is not read yet.",
            'Day colour 6500 K from 08:00 to 20:00, night 6400 K. Planned now 6500 K.',
            'Day colour 6500 K all day. Planned now 6500 K.',
            'Day colour 6500 K from 07:05 to 19:55, night 4000 K. Bedtime 2500 K from 23:00. Planned now 2500 K.'])
        self.assertIn('Accessible.description: root.curveText(root.info.curve, root.info.now_minute, root.temperature, '
                      'root.stopped, root.info.bedtime || null)', QML)

    def test_now_is_written_at_the_dot_only_where_there_is_room(self):
        # UX A6: the curve said nothing about its dot. "now" goes above the dot, else below it, and is left out when
        # it would cross the curve, a caption or the ring, or would run into the hour labels under the curve.
        flat = '[[0, 40], [300, 40]]'
        caption = '[[10, 50, 30, 10]]'  # the "warm" caption at the bottom left
        cases = [
            f'nowLabelSpot(150, 40, 4, 20, 10, 6, 294, 0, 60, {caption}, {flat})',   # room above
            f'nowLabelSpot(150, 8, 4, 20, 10, 6, 294, 0, 60, {caption}, [[0, 8], [300, 8]])',  # day at the top: below
            f'nowLabelSpot(20, 54, 4, 20, 10, 6, 294, 0, 60, {caption}, [[0, 54], [300, 54]])',  # dot in the caption
            # A step right at the dot crosses both places.
            f'nowLabelSpot(150, 30, 4, 20, 10, 6, 294, 0, 60, [], [[0, 5], [150, 5], [151, 55], [300, 55]])',
            f'nowLabelSpot(292, 40, 4, 20, 10, 6, 294, 0, 60, [], {flat})',  # kept inside the right edge
            f'nowLabelSpot(150, 40, 4, 20, 10, 6, 294, 0, 60, [], {flat}, [146, 20, 8, 8])',  # a ring above: below
            f'nowLabelSpot(150, 30, 4, 20, 10, 6, 294, 0, 44, [], [[0, 30], [300, 30]], [146, 10, 8, 8])',  # no room
            f'nowLabelSpot(150, 40, 4, 20, 10, 6, 294, 0, 60, [], {flat}, [146, 37, 8, 8])',  # a ring on the dot
        ]
        script = function('nowLabelSpot') + f'\nconsole.log(JSON.stringify([{", ".join(cases)}]))'
        self.assertEqual(self.node(script), [[140, 24], [140, 14], None, None, [274, 24], [140, 46], None, [140, 24]])

    def test_the_curve_names_its_top_its_bottom_and_now(self):
        # UX A6: the curve had only its hours; nothing said that high is daylight and low is warm.
        paint = QML[QML.index('id: curve'):QML.index('// The place\'s clock is not this computer\'s')]
        for word in ('daylight', 'warm', 'now'):
            self.assertIn(f'root.tr("{word}")', paint, word)
        self.assertIn('root.nowLabelSpot(', paint)
        # The big number keeps its look; the sentence that explains it is its tooltip, not a word under it.
        hero = QML[QML.index('id: heroKelvin'):QML.index('// ---------- Today\'s curve')]
        self.assertIn('HoverHandler { id: kelvinHover }', hero)
        self.assertIn('PanelToolTip { visible: kelvinHover.hovered; text: root.tr("Lower Kelvin is warmer light.");'
                      ' fontFamily: root.fontFamily }', hero)

    def test_the_curve_words_follow_a_change_of_language(self):
        # UX review fix 2 (H): "daylight", "warm" and "now" are translated in onPaint only, so after a change of
        # language they kept the old words until the curve was painted again for another reason. A text check (a
        # QML signal cannot run in node): the panel's words object and its catalogue, and a repaint on its change.
        self.assertIn('Strings { id: words }', QML)
        self.assertRegex((ROOT / 'Strings.qml').read_text(), r'readonly property var catalogue: ')
        watch = re.search(r'Connections \{\s*target: words\s*function onCatalogueChanged\(\) \{ (.*?) \}\s*\}', QML)
        self.assertIsNotNone(watch)
        script = f'const painted = []\nconst curve = {{ requestPaint() {{ painted.push(1) }} }}\n{watch[1]}\n' \
            'console.log(JSON.stringify(painted.length))'
        self.assertEqual(self.node(script), 1)

    def test_every_tooltip_of_its_own_uses_the_panels_font(self):
        # Review of U16: the big number's tooltip took the shell's font, while the buttons' tooltips take the panel's.
        tips = re.findall(r'PanelToolTip \{(.*?)\}', QML, re.S)
        self.assertTrue(tips)
        for tip in tips:
            self.assertIn('fontFamily: root.fontFamily', tip)

    def test_a_read_in_between_keeps_the_changes_still_to_be_saved(self):
        # Review of 1.9.2: OpenStreetMap turned off while another command ran; a read in between brought back the
        # saved "on", and "Search online" asked OpenStreetMap after all.
        script = function('withPending') + '\nconst read = {osm_search: true, night: 3000}\nconsole.log(JSON.stringify([' \
            'withPending(read, null, [{changes: {osm_search: false}}]), ' \
            'withPending(read, {osm_search: false}, []), ' \
            'withPending(read, {night: 2800}, [{changes: null}, {changes: {night: 2500}}]), ' \
            'withPending(read, null, []), read]))'
        self.assertEqual(self.node(script), [{'osm_search': False, 'night': 3000}, {'osm_search': False, 'night': 3000},
                                             {'osm_search': True, 'night': 2500}, {'osm_search': True, 'night': 3000},
                                             {'osm_search': True, 'night': 3000}])
        for line in ('if (d.config) d.config = root.withPending(d.config, actionProc.parts.done ? null : actionProc.changes, root.queue)',
                     'root.run(["set", JSON.stringify(changes)].concat(stamp), okText, locates, changes)', 'actionProc.changes = job.changes'):
            self.assertIn(line, QML)

    def test_a_consent_taken_back_is_saved_at_once_beside_the_queue(self):
        # Codex re-audit 15.12., F-010: the switch showed "off" at once, but its command waited in the panel's queue
        # behind another, while a search or the background lookup still read "on" from the settings and could send.
        script = function('takenBack') + '\n' + function('grants') + '\nconsole.log(JSON.stringify([' \
            'takenBack({osm_search: false}), takenBack({auto_locate: false, night: 3000}), takenBack({osm_search: true}), ' \
            'takenBack({night: 3000}), grants({osm_search: true}, {osm_search: false}), ' \
            'grants({auto_locate: true}, {osm_search: false}), grants(null, {osm_search: false}), ' \
            'grants({osm_search: false}, {osm_search: false})]))'
        self.assertEqual(self.node(script), [{'osm_search': False}, {'auto_locate': False}, None, None, True, False, False, False])
        # Re-audit 15.12., second round (F-010 rest, F-011): the process beside the queue is the panel's own, and the
        # queue waits for it, so "on" clicked right after "off" is saved after it. Another command is under way when
        # the clicks come; it ends, then the revoke ends.
        functions = []
        for name in ('run', 'next', 'change'):
            found = re.search(rf'\n  function {name}\(([^)]*)\) \{{\n(.*?)\n  \}}\n', QML, re.S)
            functions.append(f'function {name}({found[1]}) {{\n{found[2]}\n}}')
        script = '\n'.join(functions) + '\n' + '\n'.join(function(name) for name in ('takenBack', 'grants', 'revoked', 'launch')) + '\n' + LOGIC + '''
let tick = 1000
const Date = { now: () => tick++ }
const started = [], beside = []
function proc(label) { let on = false; return { parts: { done: true }, command: [], get running() { return on },
  set running(v) { on = v; if (v) started.push(label + " " + this.command.slice(1).map(word => word === "--stdin" ? this.input : word).join(" ")) } } }
const actionProc = proc("queue")
const revokeLimit = { restart() {}, stop() {} }
const revoker = { createObject: (parent, o) => { const p = proc("beside"); p.round = o.round; beside.push(p); return p } }
const root = { queue: [], revoking: 0, revokeRound: 0, loaded: true, cfg: {}, info: {}, svc: null, cmd: ["py"], run, next, change, takenBack, grants, revoked, launch, previewSettle() {} }
function ended(p) { p.parts = { done: true }; p.running = false; if (p === actionProc) root.next(); else root.revoked(p.round) }
root.run(["pause"], "")                       // under way, holding up the queue
root.change({ osm_search: true }, "")         // waits; the "off" below takes it out
root.change({ auto_locate: false }, "")
root.change({ osm_search: false }, "")        // the second switch right after the first: not behind it
const atClick = started.slice()
root.change({ osm_search: true }, "")         // on again right after
ended(actionProc)
ended(beside[0])
const whileRevoking = started.slice()
ended(beside[1]); ended(actionProc); ended(actionProc); ended(actionProc)
console.log(JSON.stringify([atClick, whileRevoking, started, root.queue.length, root.revoking]))
'''
        at_click, while_revoking, started, queued, revoking = self.node(script)
        off, on, wifi = ('set {"osm_search":false} --asked 1.002', 'set {"osm_search":true} --asked 1.003',
                         'set {"auto_locate":false} --asked 1.001')
        self.assertEqual(at_click, ['queue pause', f'beside {wifi}', f'beside {off}'], 'each handed over at its click')
        self.assertEqual(while_revoking, at_click, 'the queue waits for all of them')
        self.assertEqual(started, at_click + [f'queue {wifi}', f'queue {off}', f'queue {on}'])
        self.assertEqual((queued, revoking), (0, 0))
        self.assertIn('Component { id: revoker; InputProcess { property var panel: null; property int round: 0; onRunningChanged: if (!running && panel) { panel.revoked(round); destroy() } } }', QML)
        self.assertIn('root.launch(revoker.createObject(root, { panel: root, round: root.revokeRound }), ["set", JSON.stringify(back)].concat(stamp))', QML)
        self.assertIn('Timer { id: revokeLimit; interval: 30000; onTriggered: { root.revokeRound++; root.revoking = 0; root.next() } }', QML)
        self.assertIn("CONSENTS = ('auto_locate', 'osm_search')", program_text())

    def test_a_revoke_given_up_on_does_not_release_a_newer_one(self):
        # Final review of 2.1, leiste-1: the queue gave up waiting for a revoke after 30 s; when that process ended
        # late after all, it counted a newer revoke down, and "on" clicked after the newer "off" ran while that "off"
        # was still being saved, so the switch could end off. The bar had this fixed (withdrawRound), the panel not.
        functions = []
        for name in ('run', 'next', 'change'):
            found = re.search(rf'\n  function {name}\(([^)]*)\) \{{\n(.*?)\n  \}}\n', QML, re.S)
            functions.append(f'function {name}({found[1]}) {{\n{found[2]}\n}}')
        limit = re.search(r'Timer \{ id: revokeLimit; interval: 30000; onTriggered: \{ (.*?) \} \}', QML)[1]
        script = '\n'.join(functions) + '\n' + '\n'.join(function(name) for name in ('takenBack', 'grants', 'revoked', 'launch')) + '\n' + LOGIC + '''
let tick = 1000
const Date = { now: () => tick++ }
const started = [], beside = []
function proc(label) { let on = false; return { parts: { done: true }, command: [], get running() { return on },
  set running(v) { on = v; if (v) started.push(label + " " + this.command.slice(1).map(word => word === "--stdin" ? this.input : word).join(" ")) } } }
const actionProc = proc("queue")
const revokeLimit = { restart() {}, stop() {} }
const revoker = { createObject: (parent, o) => { const p = proc("beside"); p.round = o.round; beside.push(p); return p } }
const root = { queue: [], revoking: 0, revokeRound: 0, loaded: true, cfg: {}, info: {}, svc: null, cmd: ["py"], run, next, change, takenBack, grants, revoked, launch, previewSettle() {} }
function limitPassed() { LIMIT }
function ended(p) { p.parts = { done: true }; p.running = false; if (p === actionProc) root.next(); else root.revoked(p.round) }
root.change({ osm_search: false }, "")   // revoke A hangs
limitPassed()                             // 30 s: the queue stops waiting for it and saves the "off"
ended(actionProc)
root.change({ osm_search: false }, "")   // revoke B
root.change({ osm_search: true }, "")    // must wait for B
const before = started.slice()
ended(beside[0])                          // A ends late after all
const late = { started: started.slice(), revoking: root.revoking, queue: root.queue.length }
ended(beside[1])                          // B ends: now the queue goes on
ended(actionProc); ended(actionProc)
console.log(JSON.stringify([before, late, started, root.revoking, root.queue.length]))
'''.replace('LIMIT', limit)
        before, late, started, revoking, queued = self.node(script)
        off, on = 'set {"osm_search":false} --asked 1', 'set {"osm_search":true} --asked 1.002'
        self.assertEqual(before, [f'beside {off}', f'queue {off}', f'beside {off}.001'])
        self.assertEqual(late, {'started': before, 'revoking': 1, 'queue': 2}, 'the late end of A counts for nothing')
        self.assertEqual(started, before + [f'queue {off}.001', f'queue {on}'])
        self.assertEqual((revoking, queued), (0, 0))

    def test_the_update_button_names_the_script_it_runs(self):
        # Final review of 2.1, doku-1: one tooltip named finish-update.sh for all three labels of the button, also for
        # "Let Sunshift take over", which runs take-over.sh. "Try again" runs what updateScript says at the click.
        button = re.search(r'PanelButton \{\n(.*?)onClicked: if \(root\.svc\) root\.svc\.finishUpdate\(\)', QML, re.S)[1]
        tip = re.search(r'tooltipText: (.*)\n', button)[1]
        script = 'const Logic = (() => { ' + (ROOT / 'ServiceLogic.js').read_text().replace('.pragma library', '') + \
            '\nreturn { updateScript } })()\n' \
            'const root = { here: "/plugin/", svc: null }\n' \
            f'const tip = () => {tip}\n' \
            'console.log(JSON.stringify(["service", "leftovers", "", "ok"].map(c => { root.svc = { check: c }; return tip() })))'
        self.assertEqual(self.node(script), ['Runs migration/finish-update.sh from /plugin/'] * 2 +
                         ['Runs migration/take-over.sh from /plugin/'] * 2)

    def test_the_notes_of_the_update_are_shown_after_it(self):
        # Final review of 2.1, update-1: where the earlier hyprsunset.conf went, what stays and a step to do by hand
        # were told only in a terminal; the panel threw them away. They are shown under the update's place, in the
        # panel's language, until hidden or the next run.
        box = QML.split('// ---------- What the update noted')[1].split('// ----------')[0]
        visible = re.search(r'visible: (.*)', box)[1]
        text = re.search(r'id: updateNotesText\n\s+textFormat: Text.PlainText\n\s+text: (.*)', box)[1]
        script = f'const root = {{ svc: null, setup: "" }}\nObject.defineProperty(root, "updateNotes", {{ get: () => {binding("updateNotes")} }})\n' \
            'const seen = []\nfor (const [svc, setup] of [[null, ""], [{}, ""], [{ updateNotes: [] }, ""], ' \
            '[{ updateNotes: ["a is in b.", "c stays."] }, ""], [{ updateNotes: ["a is in b."] }, "failed"], [{ updateNotes: ["a"] }, "finishing"]]) ' \
            f'{{ root.svc = svc; root.setup = setup; seen.push([!!({visible}), {text}]) }}\n' \
            'console.log(JSON.stringify(seen))'
        seen = self.node(script)
        self.assertEqual([shown for shown, _ in seen], [False, False, False, True, True, False])
        self.assertEqual(seen[3][1], 'The update is finished. On the way it noted:\n· a is in b.\n· c stays.')
        self.assertEqual(seen[4][1], 'Before it stopped, the update noted:\n· a is in b.')
        self.assertIn('text: root.tr("Hide these notes")', box)
        self.assertIn('onClicked: if (root.svc) root.svc.updateNotes = []', box)

    def test_the_panel_shows_what_the_update_will_change_before_the_click(self):
        # FEAT-001: a button opens the list the service got from finish-update.sh --preview, in the panel's language,
        # above the "Finish the update" button; it shows only where the update from 1.9 can be previewed.
        shown = binding('canPreview')
        script = 'const Logic = (() => { ' + (ROOT / 'ServiceLogic.js').read_text().replace('.pragma library', '') + \
            '\nreturn { canPreview, updateScript } })()\n' \
            'const root = { svc: null, setup: "" }\nObject.defineProperty(root, "canPreview", { get: () => ' + shown + ' })\n' \
            'console.log(JSON.stringify([[null, "legacy"], [{ check: "service" }, "legacy"], [{ check: "leftovers" }, "failed"], ' \
            '[{ check: "" }, "takeover"], [{ check: "service" }, "finishing"], [{ check: "service" }, ""]].map(([svc, setup]) => ' \
            '{ root.svc = svc; root.setup = setup; return root.canPreview })))'
        self.assertEqual(self.node(script), [False, True, True, False, False, False])
        text = re.search(r'  function planText\(\): string \{.*?\n  \}', QML, re.S)[0].replace(': string', '')
        script = text + '\nconst root = { svc: null, planSteps: [], planNotes: [] }\nroot.planText = planText\n' \
            'const said = []\n' \
            'for (const svc of [null, { planning: true }, { planning: false, planned: false }, ' \
            '{ planning: false, planned: true, planError: "the menu file cannot be read" }, ' \
            '{ planning: false, planned: true, planError: "" }]) { root.svc = svc; root.planSteps = ["Remove /a", "Reload Hyprland\'s settings"]; ' \
            'root.planNotes = svc && svc.planned && svc.planError === "" ? ["/b stays."] : []; said.push(root.planText()) }\n' \
            'console.log(JSON.stringify(said))'
        said = self.node(script)
        self.assertEqual(said[:3], ['', 'Looking at what the update would change …', ''])
        self.assertEqual(said[3], 'No changes were made by this preview. Fix this before updating: the menu file cannot be read\n\n'
                                  'Steps planned before the problem:\n· Remove /a\n· Reload Hyprland\'s settings')
        self.assertEqual(said[4], 'Nothing has been changed yet. The update will do this, one step after the other:\n· Remove /a\n'
                                  '· Reload Hyprland\'s settings\n\nThese stay as they are:\n· /b stays.')
        box = QML.split('// ---------- Finish the update (only after an update')[1].split('// ----------')[0]
        self.assertIn('text: root.planOpen ? root.tr("Hide what will change") : root.tr("Show what will change")', box)
        self.assertIn('onClicked: { root.planOpen = !root.planOpen; if (root.planOpen && root.svc) root.svc.previewUpdate() }', box)
        self.assertLess(box.index('root.svc.previewUpdate()'), box.index('root.svc.finishUpdate()'))  # before the click
        self.assertIn('text: root.planText()', box)
        self.assertIn('onSetupChanged: if (root.setup === "finishing") root.planOpen = false', QML)

    def test_fixed_times_say_that_wifi_location_rests(self):
        # Final review of 2.1, datenschutz-1: with fixed times the background lookup sends nothing; the toast of the
        # change and the note under the switch say so, while the switch stays on as saved.
        choose = re.search(r'^  function chooseMode\(mode, from\) \{\n.*?\n  \}$', QML, re.M | re.S)[0]
        script = 'const said = []\nconst root = { loaded: true, cfg: {}, change: (c, text) => said.push(text) }\n' + choose + \
            '\nroot.cfg = { mode: "solar", auto_locate: true, location: {} }; chooseMode("manual")\n' \
            'root.cfg = { mode: "solar", auto_locate: false, location: {} }; chooseMode("manual")\n' \
            'console.log(JSON.stringify(said))'
        self.assertEqual(self.node(script), ['Fixed times on · location kept · Wi-Fi location rests until sun times are back',
                                             'Fixed times on · location and offsets kept'])
        brief = re.search(r'^  function locatedBrief\(\) \{\n.*?\n  \}$', QML, re.M | re.S)[0]
        script = 'const root = { locating: false, located: {}, info: {}, configUnreadable: false, cfg: {} }\n' + brief + \
            '\nconst seen = []\nfor (const mode of ["manual", "solar"]) { root.cfg = { auto_locate: true, mode: mode }; seen.push(locatedBrief()) }\n' \
            'console.log(JSON.stringify(seen))'
        self.assertEqual(self.node(script), [
            'On, but with fixed times nothing is sent: the place is looked up again once you choose sun times.',
            'On: nearby Wi-Fi router addresses and signal strengths go to BeaconDB.'])

    def test_the_wifi_note_names_what_is_sent_and_why_nothing_is(self):
        # External review of 2.1, F-004: with fixed times the longer note began "They are sent ...", after a short
        # one that skipped what "they" are, and named no BeaconDB; with a value in the settings file that does not
        # pass, the short note blamed fixed times (the defaults on show) and advised sun times, which would be refused.
        notes = '\n'.join(re.search(rf'^  function {name}\(\) \{{\n.*?\n  \}}$', QML, re.M | re.S)[0]
                          for name in ('locatedBrief', 'locatedMore'))
        script = 'const root = { locating: false, located: {}, info: {}, configUnreadable: false, cfg: {} }\n' + notes + \
            '\nconst seen = []\nfor (const [unreadable, mode] of [[true, "manual"], [false, "manual"], [false, "solar"]]) {' \
            ' root.configUnreadable = unreadable; root.cfg = { auto_locate: true, mode: mode }; seen.push([locatedBrief(), locatedMore()]) }\n' \
            'console.log(JSON.stringify(seen))'
        (broken, broken_more), (fixed, fixed_more), (sun, sun_more) = self.node(script)
        self.assertNotIn('fixed times', broken)
        self.assertNotIn('sun times', broken)
        self.assertIn('BeaconDB', broken)
        self.assertIn('settings file', broken)
        self.assertIn('fixed', broken)  # nothing goes out until the file is fixed
        for more in (broken_more, fixed_more):
            self.assertFalse(more.startswith('They'), more)
            self.assertIn('Wi-Fi router addresses', more)
            self.assertIn('BeaconDB', more)
        self.assertIn('fixed times', fixed)
        self.assertTrue(sun.startswith('On: nearby Wi-Fi router addresses'))
        self.assertTrue(sun_more.startswith('They are sent'))  # after the short note that names them

    def test_the_slider_stands_at_the_colour_on_the_screen_until_it_is_moved(self):
        # The user's choice, 27.12.: it shows the colour now, and a click on a length keeps what it shows. Before (24.12.)
        # it started at its right end. A pause, a hold and a choice go before the screen's colour.
        hold = '{ profile: { key: "hold", temperature: 3800 } }'
        said = self.node(f'const hold = {hold}, range = Rules.holdRange({{}})\nconsole.log(JSON.stringify([[{{}}, 0, 2980], [{{}}, 3000, 4200], '
                         '[{}, 6500, 3000], [hold, 0, 5000], [hold, 3000, 5000], [{ ...hold, paused: true }, 3000, 4000], '
                         '[{ profile: { key: "reading", temperature: 4500 } }, 0, 4500], [{}, 0, 6500], [{}, 0, 6460], [{}, 0, 900], [{}, 0, 0], '
                         '[null, 0, 0]].map(([info, chosen, shown]) => Rules.sliderColour(info, chosen, shown, range))))')
        self.assertEqual(said, [3000, 3000, 6500, 3800, 3800, 6500, 4500, 6500, 6500, 1000, 6500, 6500])
        self.assertIn('readonly property int kelvin: Rules.sliderColour(root.info, chosen, root.screenColour || root.temperature, range)', QML)
        # Not the colour of a preview, which is over in a moment; and once something ran, the screen counts again.
        self.assertIn('if (bar.preview === 0) root.screenColour = bar.temperature', QML)
        self.assertIn('onRunsChanged: if (runs) chosen = 0', QML)
        self.assertIn('value: keyed.running ? sliderStop.keyValue : block.value', QML)  # the keys' choice stays meanwhile
        self.assertIn('readonly property bool ownColour: holds || kelvin < range.maximum', QML)

    def test_moving_the_slider_changes_what_runs_and_keeps_its_end(self):
        script = 'const ran = [], pauseBox = { chosen: 1 }; const root = { info: {}, run: a => ran.push(a.join(" ")), Rules: 0 }\n' + \
                 'Object.defineProperty(root, "holding", { get: () => !!root.info.profile && root.info.profile.key === "hold" })\n' + \
                 function('pickColour') + '''
const end = { until: 900, until_text: "until 20:00", remaining: 60 }, out = []
function go(info, k) { root.info = info; pauseBox.chosen = 1; ran.length = 0; pickColour(k, 6500)
  const p = root.info.profile; out.push([pauseBox.chosen, ran.join("|"), !!root.info.paused, p ? [p.key, p.temperature, p.until, p.until_text] : null, root.info.until || 0]) }
go({}, 3000); go({}, 6500)
go({ paused: true, ...end }, 3000); go({ paused: true, ...end }, 6500)
go({ profile: { key: "hold", temperature: 3000, ...end } }, 3800); go({ profile: { key: "hold", temperature: 3000, ...end } }, 6500)
go({ profile: { key: "reading", temperature: 4500, ...end } }, 3000)
console.log(JSON.stringify(out))'''
        self.assertEqual(self.node(script), [
            [3000, '', False, None, 0], [6500, '', False, None, 0],
            [1, 'hold colour 3000', False, ['hold', 3000, 900, 'until 20:00'], 0], [1, '', True, None, 900],
            [1, 'hold colour 3800', False, ['hold', 3800, 900, 'until 20:00'], 0], [1, 'hold pause', True, None, 900],
            [3000, '', False, ['reading', 4500, 900, 'until 20:00'], 0]])

    def test_what_the_keys_chose_counts_before_the_next_button(self):
        # External review of 2.4, F-003: the keys' value was taken 0.6 s later, so Left, Down and Enter paused instead
        # of holding the colour shown.
        slider = (ROOT / 'SliderBlock.qml').read_text()
        self.assertIn('onHasCursorChanged: if (!hasCursor) sliderStop.keysDone()', slider)
        self.assertIn('function settle() { sliderStop.keysDone() }', slider)
        self.assertIn('function settle() { holdSlider.settle() }', QML)
        for name in ('takeFor', 'takeUntil', 'extend', 'endIt'):
            self.assertRegex(function(name), r'\{ pauseBox\.settle\(\); if \(pauseBox\.')

    def test_an_answer_older_than_the_slider_does_not_bring_back_what_ran(self):
        # External review of 2.4, F-003 (Codex): "Resume" came back for a moment, and a click on it ended nothing.
        shown = '{ ok: true, config: {}, paused: false, until: 0, until_text: "", remaining: 0, profile: { key: "hold", temperature: 3000 } }'
        steps = f"""
const old = '{{"ok": true, "status": "Old", "paused": true, "until": 900, "until_text": "until 20:00", "remaining": 60, "profile": null}}'
const seen = () => [root.info.status, root.info.paused, root.info.profile && root.info.profile.key, root.remaining, root.holdRemaining]
function go(queue, running, again) {{ root.info = {shown}; root.queue = queue; actionProc.args = running || []; actionProc.parts = {{ done: !running }}; root.remaining = 0; root.holdRemaining = 110  // counted down since the read
  root.refresh(); root.refreshAgain = again; infoProc.end(old); out.push(seen()); root.queue = []; actionProc.parts = {{ done: true }}
  if (infoProc.running) {{ infoProc.end(old); out.push(seen()) }} }}
go([{{ args: ["hold", "colour", "3000"] }}], null, false)   // waits
go([], ["hold", "colour", "3000"], false)                  // runs
go([], null, true)                                         // done, and the read after it is due: that one counts
go([{{ args: ["set", "{{}}"] }}], ["locate"], false)         // commands that change neither
root.info = {{}}; root.queue = [{{ args: ["pause"] }}]; root.refresh(); infoProc.end(old); out.push(seen())  // the first read
"""
        self.assertEqual(self.reading(steps), [['Old', False, 'hold', 0, 110], ['Old', False, 'hold', 0, 110],
                                               ['Old', False, 'hold', 0, 110], ['Old', True, None, 60, 0],
                                               ['Old', True, None, 60, 0], ['Old', True, None, 60, 0]])

    def test_at_the_right_end_a_dragged_colour_is_the_true_colours(self):
        # External review of 2.4, F-004. A colour held at 6500 K from a terminal still says its number.
        self.assertIn('k >= timesBlock.range.maximum && !(timesBlock.holds && k === timesBlock.kelvin)', QML)

    def test_the_schedule_names_dawn_and_dusk_when_the_fades_follow_them(self):
        # Review 04.12. (F-002): "Day starts 04:48" stood beside "sunrise 05:29" alone.
        script = 'const root = {cfg: {twilight: true}}\n' + function('offsetText') + '\nroot.offsetText = offsetText\n' + \
                 function('sunDetail') + '\nconst sun = {dawn: "04:48", sunrise: "05:29", sunset: "21:30", dusk: "22:08"}' \
                 '\nconst out = [sunDetail("morning", sun, 0), sunDetail("evening", sun, 30), sunDetail("evening", {...sun, dusk: null}, -60),' \
                 ' sunDetail("morning", {}, 0), sunDetail("evening", {}, 0)]' \
                 '\nroot.cfg.twilight = false; out.push(sunDetail("morning", sun, 0)); console.log(JSON.stringify(out))'
        self.assertEqual(self.node(script), ['from dawn 04:48 · sunrise 05:29 · no offset', 'sunset 21:30 until dusk 22:08 · 30 min later',
                                             'sunset 21:30 · 60 min earlier', 'no sunrise today · fixed time used',
                                             'no sunset today · fixed time used', 'sunrise 05:29 · no offset'])
        self.assertIn('detail: root.solar ? root.sunDetail("morning", root.info.sun || {}, root.cfg.sunrise_offset) : ""', QML)
        self.assertIn('detail: root.solar ? root.sunDetail("evening", root.info.sun || {}, root.cfg.sunset_offset) : ""', QML)

    def test_the_hold_slider_starts_afresh_when_the_panel_opens(self):
        # Review 04.12. (F-005): a choice made once stayed for good, though the slider starts at the screen's colour.
        self.assertIn('Connections { target: root; function onOpenedChanged() { holdSlider.settle(); if (root.opened) timesBlock.chosen = 0 } }', QML)

    def test_the_bar_says_hold_without_the_kelvin_twice(self):
        # Review 04.12. (F-008): "Hold 3500 K · 3500 K · day".
        script = function('profileLabel') + '\nconsole.log(JSON.stringify(["Hold 3500 K", "Reading", "Late night", ""].map(profileLabel)))'
        self.assertEqual(self.node(script), ['Hold', 'Reading', 'Late night', ''])
        self.assertIn('(root.barProfile !== "" ? root.profileLabel(root.barProfile) + " · " : "")', QML)
        hold = README[README.index('**Hold a colour of your own.**'):]
        self.assertIn('light bulb', hold[:hold.index('\n- **')])

    def test_the_fade_slider_says_how_long_twilight_lasts_today(self):
        # FEAT-001: "twilight · 41 min today", or that the minutes count when there is none.
        script = function('fadeOverride') + '\nconsole.log(JSON.stringify([[{morning: 38, evening: 41}, true], ' \
                 '[{morning: null, evening: null}, true], [null, true], [{morning: 38, evening: 41}, false]].map(a => fadeOverride(...a))))'
        self.assertEqual(self.node(script), ['twilight · 41 min today', 'no twilight today · these minutes',
                                             'no twilight today · these minutes', ''])
        self.assertIn('override: root.fadeOverride(root.info.twilight, root.solar && !!root.cfg.twilight)', QML)

    def test_a_timed_hold_counts_down_like_a_pause(self):
        # FEAT-001: the time left runs down between reads, as the pause's does.
        self.assertIn('root.holdRemaining = d.profile && Number(d.profile.remaining) > 0 ? Number(d.profile.remaining) : 0', QML)
        self.assertIn('Timer { interval: 1000; running: root.opened && root.holdRemaining > 0; repeat: true; '
                      'onTriggered: root.holdRemaining = Math.max(0, root.holdRemaining - 1) }', QML)
        self.assertIn('parts.push(root.clock(pausing ? root.remaining : root.holdRemaining))', function('whileWords'))

    def test_a_new_hold_forgets_the_choice_before_it(self):
        # Reaudit 05.12. (F-005 rest): after Let go in the same open panel the slider jumped to the choice before.
        self.assertIn('function hold(length) { var k = pauseBox.kelvin; pauseBox.chosen = 0;', QML)

    def test_long_slider_values_are_cut_short(self):
        # Reaudit 05.12. (F-013): "3500 K · 25:23:45 · until tomorrow 20:00" could run over the slider's title.
        block = QML[QML.index('component SliderBlock: Column {'):]
        value = block[block.index('id: blockValue'):block.index('CursorSurface {', block.index('id: blockValue'))]
        for line in ('anchors.left: blockHeader.right', 'horizontalAlignment: Text.AlignRight', 'elide: Text.ElideRight'):
            self.assertIn(line, value)

    def test_pause_and_hold_share_one_row_of_lengths(self):
        # The user's choice, 04.12.: the same lengths for both, and a colour until you let go. Since 24.12. they are the
        # same buttons: each had its own, and the panel showed the lengths twice.
        block = QML[QML.index('// ---------- Pause ----------'):QML.index('// ---------- Profiles ----------')]
        for text in ('15 min', '1 hour', '3 hours', 'Until this evening', 'Until tomorrow evening', 'Until you let go', '+5 min',
                     '+1 hour', 'Let go', 'Resume', 'Until you resume'):
            self.assertEqual(QML.count(f'root.tr("{text}")'), 1, text)
            self.assertIn(f'root.tr("{text}")', block)
        for minutes in ('15', '60', '180'):
            self.assertIn(f'root.takeFor({minutes})', block)
        for until in ('evening', 'tomorrow'):
            self.assertIn(f'root.takeUntil("{until}")', block)
        self.assertIn('root.takeFor(0)', block)  # until you let go, or resume

    def test_the_lengths_act_on_what_the_slider_shows(self):
        script = 'const ran = []; const pauseBox = { ownColour: false, holds: false, chosen: 0, settle() {} }; const root = { run: a => ran.push(a.join(" ")), ' \
                 'hold: a => ran.push(["hold", "K"].concat(a).join(" ")), pause: m => ran.push("pause " + m) }\n' + \
                 '\n'.join(function(name) for name in ('takeFor', 'takeUntil', 'extend', 'endIt')) + \
                 '\nfunction all() { takeFor(15); takeFor(0); takeUntil("evening"); takeUntil("tomorrow"); extend("5"); endIt() }' \
                 '\nall(); pauseBox.ownColour = pauseBox.holds = true; all(); console.log(JSON.stringify(ran))'
        self.assertEqual(self.node(script), [
            'pause 15', 'pause 0', 'evening', 'tomorrow', 'extend --minutes 5', 'resume',
            'hold K --minutes 15', 'hold K --minutes 0', 'hold K --until evening', 'hold K --until tomorrow', 'hold extend --minutes 5', 'hold off'])

    def test_the_cursor_is_looked_after_when_rows_change_or_buttons_rest(self):
        self.assertIn('function onInfoChanged() { Qt.callLater(root.rowsShown) }', QML)
        self.assertEqual(function('rowsShown'), 'function rowsShown() { pauseBox.forceLayout(); panelColumn.forceLayout(); root.navCheck(pauseBox.after(root.navItem)) }')
        # A length that started something hands the cursor to the first button of what runs: from "Until you resume" it went
        # on to a profile, which a second Enter would have started.
        self.assertIn('? (timed ? moreButton : endButton) : null }', QML)
        # External review of 2.3, F-002: the cursor stayed on "+5 min", which pause and hold share and which rests while
        # one without an end runs. navCheck first notes where the button is now, and once it is let go finds the next one.
        self.assertIn('readonly property bool endless: pauseBox.runs && !pauseBox.timed', QML)
        self.assertIn('function onEndlessChanged() { Qt.callLater(root.endlessShown) }', QML)
        script = 'const seen = []; const root = { rowsShown: () => seen.push("rows"), navCheck: () => seen.push(root.navItem) }\n' + function('endlessShown') + \
                 '\nfor (const i of [{ n: 1, enabled: true }, { n: 2, enabled: false }, null]) { root.navItem = i; endlessShown() }' \
                 '\nconsole.log(JSON.stringify(seen))'
        self.assertEqual(self.node(script), ['rows', 'rows', None, 'rows'])

    def test_until_buttons_say_evening_not_sunset(self):
        # The evening start follows the schedule, at fixed times as well (20:00 by default), so the
        # pause and hold buttons name the evening, as the German labels and the tooltips already do.
        for block in (QML[QML.index('id: eveningRow'):QML.index('id: runningRow')],):
            # When the evening has begun only the tomorrow button is left, and it says tomorrow.
            self.assertEqual(block.count('root.tr("Until this evening")'), 1)
            self.assertEqual(block.count('text: root.tr("Until tomorrow evening")'), 1)
        self.assertNotIn('root.tr("Until next sunset")', QML)
        self.assertNotIn('root.tr("Until tomorrow\'s sunset")', QML)

    def test_sun_times_can_fade_through_twilight(self):
        self.assertIn('root.change({ twilight: true }, root.tr("Fades follow the twilight"))', QML)
        self.assertIn('root.change({ twilight: false }, root.tr("Fades last the minutes under Fade"))', QML)

    def test_the_profile_head_does_not_claim_a_held_colour(self):
        self.assertIn('readonly property bool holding: !!root.info.profile && root.info.profile.key === "hold"', QML)
        self.assertIn('value: root.barError === Logic.NOT_RUNNING ? root.tr("NOT RUNNING") : root.info.profile && !root.holding '
                      '? String(root.info.profile.until_text).toUpperCase() : root.tr("NONE")', QML)

    def test_heads_without_a_pause_or_profile_do_not_read_as_off(self):
        # UX A5: "PROFILE · OFF" read as "Sunshift is off" and "PAUSE · FILTER ON" as "pause: filter on"; the heads say
        # what is missing instead. Bedtime keeps OFF, as it is a real switch.
        self.assertNotIn('root.tr("FILTER ON")', QML)
        self.assertIn('value: bedtimeBlock.on ? root.tr("FROM %1", root.cfg.bedtime_start || "23:00") : root.tr("OFF")', QML)

    def test_the_heads_name_each_state_in_words_of_their_own(self):
        # Review of U3 (R7-1): the check above only finds the words in the file. Here the heads' own expressions run
        # for each state: no word that reads as "off" while Sunshift runs, and OFF only after Quit.
        service = '{ check: "" }'
        script = STATES + 'console.log(JSON.stringify([' \
            f'state({{ svc: {service} }}), ' \
            f'state({{ svc: {service}, info: {{ app: "mpv" }} }}), ' \
            f'state({{ svc: {service}, info: {{ paused: true, until: -1 }} }}), ' \
            f'state({{ svc: {service}, info: {{ paused: true, until: 900, until_text: "until 20:00" }}, remaining: 905 }}), ' \
            f'state({{ svc: {service}, info: {{ profile: {{ key: "hold", until: -1, until_text: "until you let go" }} }} }}), ' \
            f'state({{ svc: {service}, info: {{ profile: {{ key: "reading", until_text: "until 22:00" }} }} }}), ' \
            f'state({{ svc: {service}, stopped: true }}), ' \
            f'state({{ svc: {service}, barError: Logic.NOT_RUNNING }}), ' \
            'state({ svc: null, barError: Logic.NOT_RUNNING })' \
            '].map(s => [s.pause, s.profile])))'
        self.assertEqual(self.node(script), [
            ['TRUE COLOURS', 'NONE'],
            ['WHILE MPV IS IN FRONT', 'NONE'],
            ['UNTIL YOU RESUME', 'NONE'],
            ['00:15:05 · UNTIL 20:00', 'NONE'],
            ['3000 K · UNTIL YOU LET GO', 'NONE'],  # a held colour is no profile
            ['TRUE COLOURS', 'UNTIL 22:00'],
            ['SUNSHIFT IS OFF', 'NONE'],
            ['NOT RUNNING', 'NOT RUNNING'],  # the profile column is hidden then (notRunning)
            # Not running, and this bar cannot start it (UX review fix 2, I): the profile column shows then, and its
            # head says what the state line says in red.
            ['NOT RUNNING', 'NOT RUNNING']])

    def test_the_slider_has_a_hint_of_its_own(self):
        # UX A2: what the lengths do depends on the slider; the note under them says so, before the profiles, and goes
        # with "Hide hints" like every note.
        pause = QML[QML.index('// ---------- Pause ----------'):QML.index('// ---------- Profiles ----------')]
        note = re.search(r'\n +Note \{(.*?)\n +\}', pause, re.S)
        self.assertIn('brief: root.tr("All the way right: true colours, a pause.', note[1])
        self.assertIn('visible: root.hints && !root.notRunning', note[1])  # review R5-1: only beside the slider

    def test_tooltip_names_the_brightness_when_dimmed(self):
        script = function('brightnessTip') + '\nconsole.log(JSON.stringify([100, 75, 40, 0].map(brightnessTip)))'
        self.assertEqual(self.node(script), ['', ' · 75 % brightness', ' · 40 % brightness', ''])
        self.assertIn('+ root.brightnessTip(root.barBrightness)', QML)

    def test_the_wheel_over_the_icon_steps_the_colour(self):
        # N6: without opening the panel; the steps are counted as Omarchy's own bar widgets count them, and the
        # value they lead to shows at once: by day a held colour, from the evening on the evening colour.
        self.assertIn('onWheelMoved: function(delta) { root.iconWheel(delta) }', QML)
        wheel = QML[QML.index('  function iconWheel('):]
        wheel = wheel[:wheel.index('\n  }\n')]
        # What a turn does is decided in ServiceLogic.js (wheelTurn, tests/test_service.py): also after Quit, where
        # the status names no colour and the value comes with the program's answer (Codex on 2.0, F-005).
        for line in ('var w = Logic.wheelSteps(root.wheelRest, delta)', 'root.wheelRest = w.remainder',
                     'var turn = Logic.wheelTurn({ steps: w.steps, service: !!root.svc, stopped: root.stopped, night: root.barNight, '
                     'day: root.barDay, held: root.barHeld, wheel: root.barWheel, mode: root.wheelMode, value: root.wheelNight })',
                     'if (!turn.send) return',
                     'root.wheelMode = turn.mode', 'root.wheelNight = turn.value', 'if (turn.value > 0) wheelShown.restart()',
                     'root.svc.stepWheel(w.steps)'):
            self.assertIn(line, wheel)
        self.assertIn('Connections { target: root.svc; ignoreUnknownSignals: true; function onWheelAnswersChanged() '
                      '{ root.wheelNight = root.svc.wheelKelvin; wheelShown.restart() } }', QML)
        script = function('wheelTip') + '\nconsole.log(JSON.stringify([["evening", 3800, 6500, false], ["evening", 3800, 6500, true], ' \
                 '["evening", 0, 6500, false], ["hold", 5800, 6500, false], ["hold", 0, 6500, false], ["hold", 6500, 6500, false]]' \
                 '.map(a => wheelTip(...a))))'
        self.assertEqual(self.node(script), ['\nWheel: evening colour 3800 K', '\nWheel: evening colour 3800 K · preview on screen', '',
                                             '\nWheel: holds 5800 K', '\nWheel: warmer until the evening',
                                             '\nWheel: warmer until the evening'])
        self.assertIn('+ root.wheelTip(root.barWheel, root.wheelNight || (root.barWheel === "hold" ? root.barHeld : root.barNight), '
                      'root.barDay, root.wheelPreviews(root.barPreview, root.wheelNight || root.barNight, root.barLate)) + "\\n" + '
                      '(root.rightAction === "toggle" ? root.tr("Right-click', QML)
        self.assertIn('root.barNight = bar.night', QML)
        self.assertEqual(self.node('console.log(JSON.stringify([[{ night: 3800 }, true], [{ night: 3800 }, false], [{ night: 0 }, true], [{}, true]].map(a => Rules.barFacts(a[0], a[1], "").night)))'), [3800, 0, 0, 0])
        self.assertIn('root.barWheel = bar.wheel', QML)
        self.assertEqual(self.node('console.log(JSON.stringify([[{ wheel: "hold" }, true], [{ wheel: "hold" }, false], [{}, true], [{ wheel: "x" }, true]].map(a => Rules.barFacts(a[0], a[1], "").wheel)))'),
                         ['hold', 'evening', 'evening', 'evening'])
        self.assertIn('root.barHeld = bar.held', QML)
        self.assertEqual(self.node('console.log(JSON.stringify([[{ held: 3400 }, true], [{ held: 3400 }, false], [{ held: -1 }, true], [{}, true]].map(a => Rules.barFacts(a[0], a[1], "").held)))'),
                         [3400, 0, 0, 0])
        # While the wheel turns, the value stands beside the icon, in a slot wide enough for it.
        self.assertIn('labelText: root.wheelNight > 0 && !vertical ? root.wheelNight + " K" : ""', QML)
        self.assertIn('slotSize: Style.bar.iconSlot * (labelText !== "" ? 3 : 1)', QML)

    def test_the_tooltip_calls_only_the_evening_colour_on_screen_a_preview_of_it(self):
        tip = re.search(r'tooltipText: (.*?)\n    onPressed', QML, re.S)[1]
        script = 'const root = { phaseName: p => p, brightnessTip: b => "" }\n' \
                 f'{function("wheelTip")}\nroot.wheelTip = wheelTip\n' \
                 f'{function("wheelPreviews")}\nroot.wheelPreviews = wheelPreviews\n' \
                 f'function tip(o) {{ Object.assign(root, o); return ({tip}).split("\\n")[1] }}\n' \
                 'const base = { opened: false, stopped: false, canStart: false, rightAction: "toggle", barError: "", barPaused: false, ' \
                 'barProfile: "", barTemperature: 2700, barPhase: "night", barNight: 4000, wheelNight: 3900, barPreview: 2700, ' \
                 'barWheel: "evening", barHeld: 0, barDay: 6500, barLate: true }\n' \
                 'console.log(JSON.stringify([{}, { barPreview: 3900 }, { barLate: false, barPreview: 3900, barTemperature: 4000 }, ' \
                 '{ barPreview: 0 }].map(o => tip(Object.assign({}, base, o)))))'
        self.assertEqual(self.node(script), ['Wheel: evening colour 3900 K',  # 2700 K is on the screen, not this colour
                                             'Wheel: evening colour 3900 K · preview on screen',  # under a pause or a profile
                                             'Wheel: evening colour 3900 K · preview on screen',
                                             'Wheel: evening colour 3900 K'])
        # Review of zustand-2: in the late stage a notch of the wheel previews the late colour, as the schedule shows
        # it. The tooltip went on to say "evening colour 3900 K · preview on screen" with 2700 K on the screen.
        script = function('wheelPreviews') + '\nconsole.log(JSON.stringify([[0, 3900, false], [3900, 3900, false], ' \
                 '[4000, 3900, false], [2700, 3900, true], [3900, 3900, true], [0, 3900, true]].map(a => wheelPreviews(...a))))'
        # Outside the late stage every preview counts: the status follows the wheel a moment later.
        self.assertEqual(self.node(script), [False, True, True, False, True, False])

    def test_the_colour_sliders_preview_their_colour(self):
        # N5: the Evening and Hold sliders show their colour while they move; the other sliders do not.
        def block(title):
            start = QML.index(HEAD_TITLE if title == 'HOLD' else f'title: root.tr("{title}")')
            return QML[start:QML.index('\n            }\n', start)]
        for title in ('EVENING', 'HOLD'):
            self.assertIn('preview: true', block(title), title)
        for title in ('DAYTIME', 'FADE', 'BRIGHTNESS'):
            self.assertNotIn('preview:', block(title), title)
        self.assertIn('onMoved: function(v) { if (block.preview) root.previewColour(Nav.kept(v, block.step, block.ceiling)) }', QML)
        self.assertIn('if (root.svc && !root.stopped && !root.canStart && !root.oldService) { root.previewTurn++; root.svc.showPreview(kelvin) }', function('previewColour'))
        # The keyboard moves the slider as well (gate N8): each key press previews the colour as a drag does.
        adjust = re.search(r'function navAdjust\(delta: int, big: bool\) \{(.*)\}\n', QML[QML.index('component SliderBlock: Column {'):]).group(1)
        self.assertIn('if (block.preview) root.previewColour(Nav.kept(slider.liveValue, block.step, block.ceiling))', adjust)

    def test_a_slider_let_go_ends_its_preview_once_its_change_is_saved(self):
        # The user's choice, 27.12.: ten seconds after the last move were too long. Not before the change is saved: the
        # screen would go back to the colour before on its way to the new one. A colour shown meanwhile stays.
        script = 'const said = [], actionProc = { running: false, parts: { done: true } }\n' \
                 'const root = { svc: { showPreview: k => said.push(k), endPreview: () => said.push("end") }, queue: [], revoking: 0, previewTurn: 0, previewEnds: 0 }\n' + \
                 ''.join(f'{function(name)}\nroot.{name} = {name}\n' for name in ('previewColour', 'previewLetGo', 'previewSettle')) + \
                 'const out = []; const step = f => { said.length = 0; f(); out.push(said.slice()) }\n' \
                 'const go = () => root.previewLetGo(root.previewTurn)\n' \
                 'step(() => { go() })\n' \
                 'step(() => { root.previewColour(3000); go(); root.previewSettle() })\n' \
                 'step(() => { root.previewColour(3100); actionProc.running = true; go() })\n' \
                 'step(() => { actionProc.running = false; actionProc.parts = {}; root.previewSettle(); actionProc.parts = { done: true }; root.previewSettle() })\n' \
                 'step(() => { root.previewColour(3200); root.queue = [1]; go(); root.previewColour(3300); root.queue = []; root.previewSettle() })\n' \
                 'step(() => { go() })\n' \
                 'step(() => { root.previewColour(3400); root.revoking = 1; go(); root.revoking = 0; delete root.svc.endPreview; root.previewSettle() })\n' \
                 'console.log(JSON.stringify(out))'
        self.assertEqual(self.node(script), [[], [3000, 'end'], [3100], ['end'], [3200, 3300], ['end'], [3400]])
        nexts = QML[QML.index('\n  function next() {'):]
        self.assertLess(nexts.index('root.previewSettle()'), nexts.index('var job'))

    def test_every_way_to_let_a_colour_slider_or_the_curve_go_ends_the_preview(self):
        slider = (ROOT / 'SliderBlock.qml').read_text()
        save = slider[slider.index('    function save(v) {'):]
        self.assertIn('if (block.preview) root.previewLetGo(root.previewTurn)', save[:save.index('\n    }\n')])  # the pointer and the keys
        lost = re.search(r'function letGo\(\) \{.*', slider)[0]
        self.assertIn('if (block.preview) root.previewLetGo(root.previewTurn)', lost)
        for way in ('onReleased', 'onCanceled'):
            self.assertIn(way + ': { root.sliderHeld = false; root.previewLetGo(root.previewTurn) }', QML)
        self.assertIn('onTriggered: if (dayKeys.turn === root.previewTurn) root.previewLetGo(dayKeys.turn)', QML)

    def test_no_preview_while_the_service_of_1_9_is_in_charge(self):
        # opencode review 15.12., F-202: until "Finish the update" the old service rules the screen and knows no
        # preview; the panel sent one all the same, and the curve's tooltip promised a colour on the screen.
        script = STATES + f'Object.defineProperty(root, "dayPreviews", {{ get: () => {binding("dayPreviews")} }})\n' + \
            function('previewColour') + '\nconst sent = []\n' \
            'const svc = check => ({ check: check, showPreview: k => sent.push([check, k]) })\n' \
            'const offered = ["service", "", "ready"].map(check => { state({ svc: svc(check) }); previewColour(3000); ' \
            'return root.dayPreviews })\nconsole.log(JSON.stringify([offered, sent]))'
        self.assertEqual(self.node(script), [[False, True, True], [['', 3000], ['ready', 3000]]])

    def test_only_a_change_the_panel_shows_reads_it_again(self):
        script = function('statusKey') + """
const a = {paused: false, phase: "day", temperature: 6500, target: 6500, updated: 1}
const keys = [a, {...a, temperature: 6400, target: 6000, updated: 2}, {...a, paused: true, app: "mpv"}, {...a, phase: "sunset"},
              {...a, profile: "Candlelight"}, {...a, error: "x"}, {...a, stopped: true}, {...a, late: true}].map(s => statusKey(s, true))
console.log(JSON.stringify([keys[0] === keys[1], new Set(keys.slice(1)).size, statusKey(a, false) === statusKey({}, false)]))"""
        self.assertEqual(self.node(script), [True, 7, True])

    def test_the_brightness_header_names_what_rules_the_screen(self):
        # The service says why (brightness_by, its own rule); the panel only words it, and only when the screen
        # differs from the slider. Each row: why, profile name, app, what the screen shows, the slider.
        script = 'const root = {}\n' + function('profileLabel') + '\nroot.profileLabel = profileLabel\n' + \
                 function('appTip') + '\nroot.appTip = appTip\n' + function('brightnessOverride') + \
                 '\nconsole.log(JSON.stringify([["late", "", "", 60, 100], ["pause", "", "", 100, 70], ["app", "", "mpv", 100, 70], ' \
                 '["profile", "Candlelight", "", 60, 100], ["hold", "Hold 3400 K", "", 80, 100], [null, "", "", 80, 80], ' \
                 '["", "Reading", "", 80, 80], ["late", "", "", 100, 100], ["pause", "", "", 100, 100], ["profile", "Late night", "", 45, 45]]' \
                 '.map(a => brightnessOverride(a[0], a[1], a[2], a[3], a[4]))))'
        self.assertEqual(self.node(script), ['now 60 % · bedtime', 'now 100 % · paused', 'now 100 % · paused (mpv in front)',
                                             'now 60 % · Candlelight', 'now 80 % · Hold', '', '', '', '', ''])
        self.assertIn('override: root.brightnessOverride(root.barBrightnessBy, root.barProfile, root.barApp, root.barBrightness, Number(root.cfg.brightness) || 100)', QML)
        self.assertIn('root.barBrightnessBy = bar.brightnessBy', QML)
        self.assertEqual(self.node('console.log(JSON.stringify([true, false].map(f => Rules.barFacts({ brightness_by: "late" }, f, "").brightnessBy)))'), ['late', ''])

    def test_the_tooltip_names_the_app_that_pauses(self):
        script = function('appTip') + '\nconsole.log(JSON.stringify(["mpv", ""].map(appTip)))'
        self.assertEqual(self.node(script), ['paused (mpv in front)', 'paused'])
        self.assertIn('root.barPaused ? root.appTip(root.barApp)', QML)
        self.assertIn('root.barApp = bar.app', QML)
        self.assertEqual(self.node('console.log(JSON.stringify([true, false].map(f => Rules.barFacts({ app: "mpv" }, f, "").app)))'), ['mpv', ''])

    def test_a_ring_marks_the_screen_when_it_is_off_the_schedule(self):
        self.assertIn('if (!root.stopped && shown > 0 && Math.abs(shown - kelvin) > 50)', QML)
        self.assertIn('onTemperatureChanged: curve.requestPaint()', QML)

    def test_the_settings_are_folded_until_asked_for(self):
        # IMP-08 (the user's choice, 02.12.: always folded when the panel opens).
        self.assertIn('root.note = ""; root.settingsOpen = false; root.landing = ""; root.prepareFirstPlace() }', function('panelOpened'))
        self.assertIn('onOpenedChanged: if (opened) root.panelOpened(); else root.editingLocation = false', QML)
        self.assertIn('readonly property bool settingsShown: root.settingsOpen || root.settingsNeeded || root.editingLocation', QML)
        self.assertIn('readonly property bool settingsNeeded: Rules.settingsNeeded(root.loaded, root.cfg, root.configUnreadable)', QML)  # review F-002
        self.assertIn('onClicked: if (root.settingsShown) { root.settingsOpen = false; root.editingLocation = false } else root.settingsOpen = true', QML)
        fold = QML[QML.index('id: settingsBlock'):QML.index('// ---------- End of the settings')]
        for part in ('title: root.tr("SCHEDULE")', 'key: "day"', 'key: "brightness"', 'id: locationField'):
            self.assertIn(part, fold)
        for part in (HEAD_TITLE, 'title: root.tr("PROFILE")', 'Quit Sunshift'):
            self.assertNotIn(part, fold)

    def test_the_first_place_keeps_the_settings_open_at_the_schedule(self):
        # UX C2: choosing the first place took away the reason the settings were open, and they folded at once.
        # Now they stay open at SCHEDULE; a later change of place behaves as before.
        choose = re.search(r'\n  function choose\(location\) \{\n(.*?)\n  \}\n', QML, re.S)[1]
        self.assertIn('var first = root.loaded && !root.cfg.location', choose)
        self.assertIn('if (first) { root.landing = "saving"; root.settingsOpen = true }', choose)
        self.assertIn('return first ? root.placeSavedText(d) : root.tr("Location saved · sun times on")', choose)
        # Opening the settings for the first place does not jump to the buttons: the view goes to SCHEDULE once saved.
        self.assertIn('onSettingsOpenChanged: if (settingsOpen && !root.landing) Qt.callLater(root.scrollToTop, bottomButtons)', QML)
        self.assertRegex(QML, r'title: root\.tr\("SCHEDULE"\)\s*id: scheduleHead')

    # A first place, from choose() to the read after the save, with stand-ins for the panel (UX review of U18, U19).
    # Qt.callLater runs its calls once the turn is over; flush() is that moment, in the order given (or reversed).
    FIRST_PLACE = r'''
const log = [], later = []
const Qt = { callLater: (f, ...a) => later.push(() => f(...a)) }
function flush(reverse) { const now = later.splice(0); (reverse ? now.reverse() : now).forEach(f => f()) }
const panelColumn = {}, keyCatcher = { activeFocus: true, forceActiveFocus() {} }, locationField = { activeFocus: false }
const scrollArea = { contentItem: { contentY: 1400, height: 400 } }
const scheduleHead = { name: "SCHEDULE", mapToItem: () => ({ y: 480 }) }
const stops = [{ name: "Show settings", y: 300, h: 30 }, { name: "Fixed times", y: 520, h: 30 },
               { name: "Sun times", y: 520, h: 30 }, { name: "Change", y: 1300, h: 30 }]
const result = { name: "a result", y: 1500, h: 30 }
const Nav = { relocate: () => 0 }
const curveStop = {}  // the day curve's stop (2.1)
let ok = null
const sets = []
const root = {
  cfg: {}, landing: "", settingsOpen: false, navOn: false, navItem: null, navIndex: -1, picked: -1, _open: true, dayClear() {},
  loaded: true, searchSeq: 0, placeSaving: false,
  get editingLocation() { return this._open },
  // onEditingLocationChanged: the search closes and the cursor is sent to the Change button.
  set editingLocation(v) { if (this._open && !v) { log.push("search closed"); root.navLater(stops[3]) } this._open = v },
  placeSavedText: d => "evening from " + d.evening,
  // The answer to the save: the message function runs, and the answer's arrival ends the save (actionProc.arrived).
  change(c, okText) { sets.push(c.location.name); ok = d => { const t = okText(d); root.placeSaving = false; return t }; root.cfg = Object.assign({}, root.cfg, c) },
  scrollToTop(item) { log.push("scroll to " + item.name); scrollArea.contentItem.contentY = item.mapToItem().y },
  navStops: () => { const items = root._open ? stops.concat([result]) : stops; return { items: items, geo: items } },
  navLater: prefer => Qt.callLater(root.navCheck, prefer || null),
}
Object.defineProperty(root, "settingsShown", { get: new Function("root", "with (root) return (" + SHOWN + ")").bind(null, root) })
'''

    def first_place(self, script, more=()):
        parts = [function('scrollFor'), function('landAtSchedule'), function('placeSettled')]
        for name in ('choose', 'navCheck', 'navGo') + more:
            found = re.search(rf'\n  function {name}\(([^)\n]*)\) \{{\n(.*?)\n  \}}\n', QML, re.S)
            parts.append(f'function {name}({re.sub(r": *[a-z]+", "", found[1])}) {{\n{found[2]}\n}}' if found else function(name))
        names = ('scrollFor', 'landAtSchedule', 'placeSettled', 'choose', 'navCheck', 'navGo') + more
        return self.node(f'const SHOWN = {json.dumps(binding("settingsShown"))}\n' + self.FIRST_PLACE + '\n'.join(parts) + '\n' + ''.join(f'root.{n} = {n}; ' for n in names) + '\n' + script)

    def test_the_first_place_scrolls_to_the_schedule_only_once_it_is_saved(self):
        # Review of U18 (high): choose() scrolled to SCHEDULE at once, before the place was saved; the search then
        # closed and the content moved, while the scroll position stayed. Now nothing scrolls until the save
        # succeeded, and the jump comes after the search closed and again after the read that brings the place.
        script = '''
choose({ name: "A town" }); flush()
const before = log.splice(0).concat([root.landing, root.settingsOpen])
const text = ok({ evening: "17:12" }); flush()
const saved = log.splice(0).concat([root.landing])
root.cfg = {}; placeSettled(); flush()           // a read that started before the save: no place in it yet
const stale = log.splice(0).concat([root.landing])
root.cfg = { location: { name: "A town" } }; placeSettled(); flush()
const read = log.splice(0).concat([root.landing, scrollArea.contentItem.contentY])
placeSettled(); flush()                          // later reads leave the view alone
console.log(JSON.stringify([before, text, saved, stale, read, log]))
'''
        self.assertEqual(self.first_place(script), [
            ['saving', True], 'evening from 17:12', ['search closed', 'scroll to SCHEDULE', 'saved'], ['saved'],
            ['scroll to SCHEDULE', '', 480], []])

    def test_the_keyboard_ends_at_the_schedule_after_the_first_place(self):
        # Review of U19 (medium): with the keyboard, closing the search sent the cursor to the Change button and the
        # view scrolled down to it, away from SCHEDULE. The cursor now rests on the first control under SCHEDULE,
        # whichever of the two later calls runs first.
        script = '''
const out = []
for (const reverse of [false, true]) {
  root.cfg = {}; root._open = true; root.landing = ""; scrollArea.contentItem.contentY = 1400
  root.navOn = true; root.navItem = result; root.navIndex = 4
  choose({ name: "A town" }); flush(reverse); ok({ evening: "17:12" }); flush(reverse); flush(reverse)
  out.push([root.navItem.name, scrollArea.contentItem.contentY])
}
root.navOn = false; root.navItem = null; root.cfg = {}; root._open = true; root.landing = ""
choose({ name: "A town" }); ok({}); flush()
out.push([root.navItem, scrollArea.contentItem.contentY])    // without the keyboard no cursor appears
console.log(JSON.stringify(out))
'''
        self.assertEqual(self.first_place(script), [['Fixed times', 480], ['Fixed times', 480], [None, 480]])

    def test_folding_the_settings_while_the_first_place_is_saved_stays(self):
        # UX review fix 2 (C): folding the settings while the first place was saved still scrolled to SCHEDULE,
        # which was hidden then. The view stays, and the settings stay folded.
        script = '''
choose({ name: "A town" }); flush()
root.settingsOpen = false; root._open = false; flush(); log.length = 0       // Hide settings, which ends the search
ok({ evening: "17:12" }); flush()
root.cfg = { location: { name: "A town" } }; placeSettled(); flush()       // the read that brings the place
console.log(JSON.stringify([log, root.settingsOpen, root.landing, scrollArea.contentItem.contentY]))
'''
        self.assertEqual(self.first_place(script), [[], False, '', 1400])

    def test_a_pick_before_the_first_read_leaves_the_settings_as_they_are(self):
        # UX review fix 2 (B): before the first read change() saves nothing, yet choose() marked a first place as
        # being saved, and "Show settings" then no longer scrolled until the panel was opened again.
        script = '''
root.loaded = false; choose({ name: "A town" }); flush()
console.log(JSON.stringify([root.landing, root.settingsOpen, log]))
'''
        self.assertEqual(self.first_place(script), ['', False, []])

    def test_what_the_search_does_while_a_place_is_saved_stays(self):
        # Review of U19 (R4-1): while a place was being saved the search stayed usable, but the save's answer still
        # closed it, throwing away text typed or an online search started meanwhile; a second click on a result
        # queued a second save. The search now closes only if nothing happened in it since the pick, and further
        # picks wait for the save's answer.
        script = '''
const searchProc = { running: false }, prepareProc = { running: false }
const liveTimer = { stop() {}, restart() {} }, searchLimit = { stop() {}, restart() {} }
Object.assign(root, { clean: t => String(t || "").trim(), shortest: () => 2, searchSaid: () => false, say() {}, launch(p) { p.running = true },
                      searchFlags: () => [], live: false, searching: false, results: [], note: "" })
locationField.text = ""
const out = []
function round(cfg, meanwhile) {
  root.cfg = cfg; root._open = true; root.landing = ""; root.placeSaving = false; searchProc.running = false
  sets.length = 0; log.length = 0
  choose({ name: "A town" }); flush()
  choose({ name: "B town" })                               // a second click on a result while the first is saved
  root.results = [{ name: "B town" }]; root.picked = 0; accept("B")    // and Enter on one
  meanwhile(); ok({ evening: "17:12" }); flush(); flush()
  out.push([sets.slice(), root._open, root.landing, log.slice()])
}
const place = { location: { name: "Old town" } }
round(place, () => {})                                                       // nothing happened: the search closes
round(place, () => { locationField.text = "Ber"; typed() })                  // typed on: the search stays
round(place, () => { locationField.text = "Ber"; search("Ber", true) })      // searched online: it stays
round({}, () => { locationField.text = "Ber"; typed() })                     // a first place: no jump either
root.results = [{ name: "C town" }]; root.picked = 0; accept("C")            // once saved, a pick works again
out.push(sets.slice())
console.log(JSON.stringify(out))
'''
        self.assertEqual(self.first_place(script, ('typed', 'search', 'accept')), [
            [['A town'], False, '', ['search closed']],
            [['A town'], True, '', []],
            [['A town'], True, '', []],
            [['A town'], True, '', []],
            ['A town', 'C town']])

    def test_a_search_opened_while_the_first_place_is_saved_stays(self):
        # Review 13.12. (Codex F-004): "Use <place>" saves the first place with the search closed. Opening the search
        # with Change while that save was on its way did not count as something done in the search, so the answer and
        # the read after it still moved the view to SCHEDULE, away from the field; with the keyboard the field also
        # lost the keys. A search opened meanwhile now counts like text typed in it: the view stays at the search.
        script = '''
const searchProc = { running: false }, liveTimer = { stop() {}, restart() {} }, searchLimit = { stop() {}, restart() {} }
Object.assign(root, { clean: t => String(t || "").trim(), shortest: () => 2, searchSaid: () => false, live: false,
                      searching: false, results: [], note: "" })
locationField.name = "the field"; locationField.forceActiveFocus = () => {}
const out = []
// opened: when the search is opened (before the answer, or after it and before the read); typing: text typed in it;
// closed: the search is closed again before the read, without a pick.
function round(navOn, opened, typing, closed) {
  root.cfg = {}; root._open = false; root.landing = ""; root.placeSaving = false; root.navOn = navOn
  root.navItem = null; scrollArea.contentItem.contentY = 1400; log.length = 0
  choose({ name: "A town" }); flush()                                        // "Use <place>": the search is closed
  // Change is clicked down at the search: what came before (the answer's own jump) is not what is checked.
  const open = () => { log.length = 0; scrollArea.contentItem.contentY = 1400; root._open = true
                       if (navOn) root.navItem = locationField; if (typing) { locationField.text = "Ber"; typed() } }
  if (opened === "before the answer") open()
  ok({ evening: "17:12" }); flush(); flush()
  const landed = root.landing                                                // what the answer left for the read
  if (opened === "before the read") open()
  if (closed) { root._open = false; flush(); log.length = 0; scrollArea.contentItem.contentY = 1400 }
  root.cfg = { location: { name: "A town" } }; placeSettled(); flush(); flush()
  out.push([landed, root._open, root.landing, log.slice(), scrollArea.contentItem.contentY,
            closed ? null : root.navItem && root.navItem.name])
}
for (const navOn of [false, true])
  for (const [opened, typing, closed] of [["before the answer", false, false], ["before the answer", true, false],
                                          ["before the read", false, false], ["before the answer", false, true]])
    round(navOn, opened, typing, closed)
console.log(JSON.stringify(out))
'''
        # The answer to a search opened before it leaves no jump for the read: closing the search before the read,
        # without a pick, then does not move the view to SCHEDULE either.
        opened = [['', True, '', [], 1400, None]] * 2 + [['saved', True, '', [], 1400, None], ['', False, '', [], 1400, None]]
        self.assertEqual(self.first_place(script, ('typed',)),
                         opened + [row[:5] + (['the field'] if row[1] else [None]) for row in opened])
        # Without the search the first place still lands at SCHEDULE, as before.
        self.assertEqual(self.first_place('''
root._open = false; choose({ name: "A town" }); flush(); ok({}); flush()
root.cfg = { location: { name: "A town" } }; placeSettled(); flush()
console.log(JSON.stringify([log, root.landing, scrollArea.contentItem.contentY]))
'''), [['scroll to SCHEDULE', 'scroll to SCHEDULE'], '', 480])

    def test_the_answer_to_a_place_ends_its_save(self):
        # Review of U19 (R4-1): further picks wait while a place is saved; its answer, success or error, ends the wait.
        arrived = re.search(r'function arrived\(part, value\) \{\n(.*?)\n    \}', QML, re.S)[1]
        script = f'''
const settleTimer = {{ stop() {{}} }}, statusFile = {{ reload() {{}} }}
const actionProc = {{ parts: {{}}, okText: "", locates: false, changes: null }}
const root = {{ placeSaving: true, landing: "saving", say() {{}}, refresh() {{}}, next() {{}}, reloadStatus() {{}},
  outcome: (o, okText) => "code" in o ? (o.code ? {{ text: "no", error: true }} : {{ text: "ok", error: false }}) : null }}
function arrived(part, value) {{\n{arrived}\n}}
const out = []
for (const [changes, code] of [[{{ location: {{}} }}, 1], [{{ location: {{}} }}, 0], [{{ mode: "solar" }}, 0]]) {{
  root.placeSaving = true; actionProc.parts = {{}}; actionProc.changes = changes
  arrived("out", ""); arrived("err", ""); arrived("code", code)
  out.push(root.placeSaving)
}}
console.log(JSON.stringify(out))
'''
        self.assertEqual(self.node(script), [False, False, True])

    def test_search_results_and_chosen_buttons_speak_to_screen_readers(self):
        # Release audit 13.12., Codex F-010: a place result is a list item with a name and a press action that does what
        # a click does; a choice button (Off / On, a profile) says whether it is the chosen one.
        result = QML.split('id: resultRow')[1].split('id: resultText')[0]
        self.assertIn('Accessible.role: Accessible.ListItem', result)
        self.assertIn('Accessible.name: resultRow.navName + ", " + resultRow.modelData.timezone', result)
        self.assertIn('Accessible.onPressAction: resultRow.navActivate()', result)
        button = QML.split('component PanelButton: Button {')[1].split('component TimeRow')[0]
        self.assertIn('Accessible.checkable: panelButton.choice', button)
        self.assertIn('Accessible.checked: panelButton.showsChosen', button)

    def test_buttons_and_sliders_say_what_they_are_to_screen_readers(self):
        # bedienung-2: Omarchy's Button is a plain rectangle without any word for screen readers, so "checked" alone
        # belonged to a nameless thing that could not be pressed. Every button of the panel has a role, its label as
        # name, its tooltip as description, and a press action; a pointer's click does not go through that action,
        # so nothing is clicked twice.
        button = QML.split('component PanelButton: Button {')[1].split('component TimeRow')[0]
        for line in ('Accessible.role: panelButton.choice ? Accessible.RadioButton : Accessible.Button',
                     'Accessible.name: panelButton.text',
                     'Accessible.description: panelButton.tooltipText',
                     'Accessible.onPressAction: if (panelButton.enabled) panelButton.clicked()'):
            self.assertIn(f'    {line}\n', button)
        # The − and + beside a time are named by their row: "−15" alone says nothing.
        row = QML.split('component TimeRow: Item {')[1].split('component SliderBlock')[0]
        for name in ('downButton', 'upButton'):
            part = row.split(f'id: {name}')[1].split('onClicked')[0]
            self.assertIn(f'Accessible.name: timeRow.label + ", " + {name}.tooltipText\n', part)
            self.assertIn('Accessible.description: ""\n', part)  # the tooltip is in the name already
        rows = re.findall(r'\n( +)TimeRow \{(.*?)\n\1\}', QML, re.S)
        self.assertEqual(len(rows), 3)
        for _, body in rows:  # every row has a label to be named by
            self.assertRegex(body, r'\n +label: root\.tr\("[A-Z][a-z ]+"\)\n')
        # A slider: its title, its value as shown, and one step up or down, saved like the arrow keys' steps.
        stop = QML.split('id: sliderStop')[1].split('PanelSlider {')[0]
        for line in ('Accessible.role: Accessible.Slider', 'Accessible.name: block.title',
                     'Accessible.description: blockValue.text',
                     'Accessible.onIncreaseAction: if (sliderStop.enabled) sliderStop.navAdjust(1, false)',
                     'Accessible.onDecreaseAction: if (sliderStop.enabled) sliderStop.navAdjust(-1, false)'):
            self.assertIn(f'      {line}\n', stop)
        changelog = ' '.join((ROOT / 'CHANGELOG.md').read_text().split())
        self.assertIn('Every button and slider of the panel tells screen readers what it is', changelog)

    def test_a_command_that_ends_the_preview_drops_the_one_waiting(self):
        # Release audit 13.12., Codex F-005: the panel drops the preview waiting in the service as it queues the command.
        run = re.search(r'function run\(args, okText, locates, changes\) \{\n(.*?)\n  \}', QML, re.S)[1]
        self.assertIn('Logic.endsPreview(args[0])) root.svc.dropPreview()', run)
        self.assertLess(run.index('dropPreview'), run.index('root.queue ='))

    def test_an_older_service_without_drop_preview_still_runs_the_command(self):
        # CodeRabbit 13.12.: after an update the bar may still hold an older service without dropPreview until it restarts;
        # calling it anyway would throw and stop every command of the panel.
        run = re.search(r'function run\(args, okText, locates, changes\) \{\n(.*?)\n  \}', QML, re.S)[1]
        self.assertIn('typeof root.svc.dropPreview === "function"', run)

    def test_off_ends_a_wifi_lookup_that_is_still_running(self):
        # Release audit 13.12., Codex F-004: while the first lookup runs, Off stops it before the settings are saved.
        cancel = re.search(r'function cancelLocate\(\) \{\n(.*?)\n  \}', QML, re.S)[1]
        script = f'''
const settleTimer = {{ stopped: 0, stop() {{ this.stopped++ }} }}
const actionProc = {{ running: true, locates: true, changes: {{ auto_locate: true }}, parts: {{}} }}
const root = {{ locating: true, queue: [{{ args: ["set"], locates: true }}, {{ args: ["pause"], locates: false }}], changed: [],
  tr: t => t, change(ch, ok, loc) {{ this.changed.push([ch, ok, loc]) }} }}
function cancelLocate() {{\n{cancel}\n}}
cancelLocate()
console.log(JSON.stringify([actionProc.running, actionProc.parts, actionProc.changes, root.locating, root.queue.map(j => j.args[0]),
  settleTimer.stopped, root.changed]))
'''
        # Off is saved as well (re-audit 13.12., F-004): the lookup may have saved "on" just before it was ended.
        self.assertEqual(self.node(script), [False, {'done': True}, None, False, ['pause'], 1,
                                             [[{'auto_locate': False}, 'Wi-Fi location off · saved location kept', False]]])
        # Off stays clickable while the lookup runs; setAutoLocate hands that click to cancelLocate.
        auto = re.search(r'function setAutoLocate\(on\) \{\n(.*?)\n  \}', QML, re.S)[1]
        self.assertIn('if (!on && root.locating) { root.cancelLocate(); return }', auto)
        buttons = QML.split('onClicked: root.setAutoLocate(false)')[0].rsplit('PanelButton {', 1)[1]
        self.assertNotIn('!root.locating', buttons.split('active:')[1].split('\n', 1)[1])
        self.assertIn('enabled: Rules.wifiOffEnabled(root.loaded, root.info.consent_unknown, root.locating)\n', buttons)

    def test_a_rejected_first_place_lets_the_settings_jump_again(self):
        # A first place Sunshift rejects ends the wait for it: the next unfolding of the settings scrolls as before.
        arrived = re.search(r'function arrived\(part, value\) \{\n(.*?)\n    \}', QML, re.S)[1]
        self.assertIn('if (said.error && actionProc.changes && "location" in actionProc.changes) root.landing = ""', arrived)
        self.assertIn('root.settingsOpen = false; root.landing = ""; root.prepareFirstPlace()', QML)
        self.assertIn('onStreamFinished: root.infoRead(text)', QML.split('id: infoProc')[1].split('onRunningChanged')[0])
        self.assertIn('root.info = d; root.placeSettled();', function('infoRead'))

    def test_the_settings_are_the_last_part_of_the_panel(self):
        # The user's choice, 02.12.: at the very bottom, folded or not; pause, profiles, apps and Quit above them.
        # Since 02.12. late: a "Show settings" button between Quit and the hints button; the settings unfold
        # right under these buttons.
        order = [QML.index(mark) for mark in (HEAD_TITLE, 'title: root.tr("PROFILE")', '// ---------- True colours',
                                              'text: root.tr("Quit Sunshift")', 'id: settingsButton',
                                              'text: root.hints ? root.tr("Hide hints") : root.tr("Show hints")', 'id: settingsBlock',
                                              '// ---------- End of the settings')]
        self.assertIn('text: root.settingsShown ? root.tr("Hide settings") : root.tr("Show settings")', QML)
        self.assertNotIn('id: settingsHead', QML)
        between = QML[QML.index('id: bottomButtons'):QML.index('id: settingsBlock')]
        self.assertEqual(between.count('PanelButton {'), 3)
        # Only Quit's note between the buttons and the settings (review C4): it explains the button right under it,
        # not at the far end of the unfolded settings.
        self.assertEqual(between.count('Note {'), 1)
        self.assertRegex(between, r'Note \{\s*visible: root\.hints && !root\.stopped && !root\.oldService  // [^\n]*\s*brief: root\.tr\("Quit turns')
        self.assertEqual(order, sorted(order))
        rest = QML[QML.index('// ---------- End of the settings'):QML.index('component SectionHead')]
        self.assertNotIn('PanelButton', rest)  # only the bottom margin after them
        self.assertNotIn('Note {', rest)
        self.assertIn('onSettingsOpenChanged: if (settingsOpen && !root.landing) Qt.callLater(', QML)

    def test_quit_says_what_it_does_on_hover(self):
        # Review C4: "Quit Sunshift" sat beside two buttons with tooltips and had none; it turns the filter off on
        # every screen, not just the panel.
        quit = QML[QML.index('text: root.tr("Quit Sunshift")'):QML.index('id: settingsButton')]
        self.assertIn('tooltipText: root.tr("Off on every screen until you start it again or log in next time")', quit)

    def test_the_panel_shows_the_off_sign_after_quit(self):
        self.assertIn('text: root.stopped ? "\\uf011" : root.phaseIcon(root.info.phase || root.barPhase)', QML)

    def test_the_folded_settings_say_what_they_hold(self):
        script = function('settingsSummary') + """
const cases = [{solar: true, place: "Zurich", cfg: {night: 3400}}, {solar: false, place: "", cfg: {morning: "06:30", evening: "21:00", night: 4000}}]
console.log(JSON.stringify(cases.map(c => { const root = {solar: c.solar, cfg: c.cfg, placeName: () => c.place}; return eval("(" + settingsSummary.toString() + ")")() })))"""
        self.assertEqual(self.node(script), ['ZURICH · 3400 K', '06:30–21:00 · 4000 K'])

    def test_the_place_is_shown_by_name_not_by_postal_code(self):
        # UX C7: names found by postal code start with the code; a part with a digit counts as a code
        # (also "SW1A 1AA" or "VLT 1117"); the first part stays when every part has digits.
        names = ["Zurich, Switzerland", "80331, Munich, Bavaria, Germany", "SW1A 1AA, London, England, United Kingdom",
                 "VLT 1117, Valletta, Malta", "12345, 67890", "  1010 ,  Vienna , Austria", "Springfield"]
        script = function('placeName') + f"""
console.log(JSON.stringify({json.dumps(names)}.map(n => {{ root.cfg = {{location: {{name: n}}}}; return placeName() }})
  .concat([null, {{}}].map(l => {{ root.cfg = {{location: l}}; return placeName() }}))))"""
        self.assertEqual(self.node(script), ['Zurich', 'Munich', 'London', 'Valletta', '12345', 'Vienna', 'Springfield', '', ''])

    def test_the_status_written_last_counts_during_an_update(self):
        # Review F-009: after `omarchy plugin update` the new panel runs beside the old service for a while.
        script = library('ServiceLogic.js', 'Logic') + function('fresher') + \
                 '\nconsole.log(JSON.stringify([fresher(\'{"updated": 5}\', \'{"updated": 9}\'), fresher(\'{"updated": 9}\', \'{"updated": 5}\'), ' \
                 'fresher("", \'{"updated": 1}\'), fresher(\'{"updated": 1}\', "")]))'
        self.assertEqual(self.node(script), ['{"updated": 9}', '{"updated": 9}', '{"updated": 1}', '{"updated": 1}'])

    def test_profile_buttons_say_what_they_do(self):
        script = function('profileTip') + '\nconsole.log(JSON.stringify([{temperature: 3400, brightness: null}, ' \
                 '{temperature: 2300, brightness: 60}].map(profileTip)))'
        self.assertEqual(self.node(script), ['3400 K until the morning', '2300 K · 60 % brightness until the morning'])

    def test_a_failure_is_never_covered_by_the_success_text(self):
        # Output, error text and exit code are judged together, in whatever order they come (F-002, 27.11.).
        cases = [dict(out='', err='sunshift: No pause is running.\n', code=1),
                 dict(out='', err='', code=1),
                 dict(out='{"ok": false, "error": "Unknown setting."}', err='', code=0),
                 dict(out='{"ok": true}', err='', code=0),
                 dict(out='', err='', code=0),
                 dict(out='', code=0),
                 dict(out='{"ok": true, "note": "mpv is already on the list"}', err='', code=0),  # Antigravity F-003, 28.11.
                 dict(out='{"ok": false, "error": "No app is in front.", "note": "x"}', err='', code=0)]
        script = function('parse') + '\nconst root = { parse: parse }\n' + function('outcome') + \
                 f'\nconsole.log(JSON.stringify({json.dumps(cases)}.map(o => outcome(o, root.tr("Pause extended")))))'
        self.assertEqual(self.node(script), [
            dict(text='sunshift: No pause is running.', error=True),
            dict(text='Sunshift could not do that.', error=True),
            dict(text='Unknown setting.', error=True),
            dict(text='Pause extended', error=False),
            dict(text='Pause extended', error=False),
            None,  # not all three in yet
            dict(text='mpv is already on the list', error=False),  # Sunshift's own words win over the panel's
            dict(text='No app is in front.', error=True)])
        block = re.search(r'id: actionProc(.*?)\n  \}\n', QML, re.S)[1]
        self.assertNotIn('root.say(actionProc.okText', block)
        self.assertIn('onExited', block)

    def test_the_first_place_names_the_evening(self):
        # UX C2: the message after the first place names the new evening time when Sunshift's answer carries it.
        script = function('placeSavedText') + '\nconsole.log(JSON.stringify([{evening: "17:12"}, {}, {evening: ""}, ' \
                 '{evening: 5}].map(placeSavedText)))'
        self.assertEqual(self.node(script), ['Location saved · sun times on · evening from 17:12'] +
                         ['Location saved · sun times on'] * 3)
        # A message can be made from the answer; Sunshift's own note still wins.
        script = function('parse') + '\nconst root = { parse: parse }\n' + function('outcome') + \
                 '\nconsole.log(JSON.stringify([\'{"ok": true, "evening": "17:12"}\', \'{"ok": true, "note": "x"}\']' \
                 '.map(out => outcome({out: out, err: "", code: 0}, d => "evening " + d.evening))))'
        self.assertEqual(self.node(script), [dict(text='evening 17:12', error=False), dict(text='x', error=False)])

    def test_arrow_keys_pick_a_result(self):
        # FEAT-001 (G2): down from the text field picks the first result, up from the first goes back to the text.
        script = function('stepPick') + '\nconsole.log(JSON.stringify([[-1, 3, 1], [0, 3, 1], [2, 3, 1], [0, 3, -1], ' \
                 '[-1, 3, -1], [1, 0, 1], [5, 2, -1]].map(a => stepPick(...a))))'
        self.assertEqual(self.node(script), [0, 1, 2, -1, -1, -1, 1])

    def test_enter_takes_the_picked_result(self):
        script = 'const seen = []; const root = { results: [{name: "A"}, {name: "B"}], ' \
                 'choose: r => seen.push(r.name), search: t => seen.push("search " + t) }\n' + function('accept') + \
                 '\nroot.picked = 1; accept("x"); root.picked = -1; accept("y"); root.picked = 7; accept("z")' \
                 '\nconsole.log(JSON.stringify(seen))'
        self.assertEqual(self.node(script), ['B', 'search y', 'search z'])
        self.assertIn('onAccepted: root.accept(text)', QML)
        # Without results Down, and Up from the text, leave the field like any other control (gate N8).
        self.assertIn('Keys.onDownPressed: if (root.results.length) root.picked = root.stepPick(root.picked, root.results.length, 1); else root.navDo("down", false)', QML)
        self.assertIn('Keys.onUpPressed: if (root.picked >= 0) root.picked = root.stepPick(root.picked, root.results.length, -1); else root.navDo("up", false)', QML)
        self.assertIn('onResultsChanged: root.picked = -1', QML)
        # Typing on makes the pick stale: Enter then searches for the new text (CodeRabbit, 27.11.).
        typed = re.search(r'function typed\(\) \{(.*?)\n  \}', QML, re.S)[1]
        self.assertTrue(typed.strip().startswith('root.picked = -1'))
        # One row lit at a time: the mouse picks the row it enters, like the arrow keys (Antigravity F-004, 27.11.).
        self.assertIn('hasCursor: resultRow.index === root.picked', QML)
        self.assertIn('onPositionChanged: function(mouse) { var g = resultMouse.mapToGlobal(mouse.x, mouse.y); if (root.pointerMoved(g.x, g.y)) root.picked = resultRow.index }', QML)
        self.assertNotIn('onEntered: root.picked', QML)
        # Entering a row and resting there counts as a move too (CodeRabbit, 27.11.).
        self.assertIn('onEntered: { var g = resultMouse.mapToGlobal(resultMouse.mouseX, resultMouse.mouseY); if (root.pointerMoved(g.x, g.y)) root.picked = resultRow.index }', QML)

    def test_only_a_moving_pointer_picks(self):
        # A list scrolled by the arrow keys moves rows under a resting pointer: that must not pick (CodeRabbit, 27.11.).
        script = 'const root = { pointer: null }\n' + function('pointerMoved') + \
                 '\nconsole.log(JSON.stringify([[5, 5], [5, 5], [6, 5], [6, 5], [6, 9]].map(a => pointerMoved(...a))))'
        self.assertEqual(self.node(script), [True, False, True, False, True])
        # Esc closes the search; closing it gives the keys back to the panel, so a second Esc closes it (F-004).
        self.assertIn('Keys.onEscapePressed: root.editingLocation = false\n', QML)
        # A new lookup waits for the typing pause too, also after a running one (F-006).
        self.assertIn('root.liveQuery !== root.clean(locationField.text)) liveTimer.restart()', QML)

    def test_the_picked_result_scrolls_into_view(self):
        # F-004: rows below or above the visible part scroll in; a visible row leaves the view where it is.
        script = function('scrollFor') + '\nconsole.log(JSON.stringify([[500, 40, 0, 400], [10, 40, 100, 400], ' \
                 '[150, 40, 100, 400], [0, 40, 0, 400]].map(a => scrollFor(...a))))'
        self.assertEqual(self.node(script), [140, 10, 100, 0])
        self.assertIn('onIsPickedChanged: if (isPicked)', QML)

    def test_full_screen_switch(self):
        # FEAT-002 (H1): Off and On in the panel, saved like the other settings.
        self.assertIn('root.change({ pause_fullscreen: false }, root.tr("Full-screen pause off"))', QML)
        self.assertIn('root.change({ pause_fullscreen: true }, root.tr("Full-screen pause on · true colours in full screen"))', QML)
        self.assertIn('active: root.loaded && !!root.cfg.pause_fullscreen', QML)

    def test_pause_apps_in_the_panel(self):
        # FEAT-001 (H2): the list, one Remove per app, and Add for the app in front.
        self.assertIn('model: root.cfg.pause_apps || []', QML)
        # One app at a time, in Sunshift under its lock: an app added meanwhile stays (Antigravity F-002, 27.11.).
        self.assertIn('root.run(["app", "remove", "--", appRow.modelData], root.tr("%1 removed", appRow.modelData))', QML)
        self.assertNotIn('pause_apps: root.', QML)
        # 1.7.1: the message names the app that was added, or says it was there already.
        # Sunshift words the message ("note"); the panel shows it instead of its own text.
        self.assertIn('root.run(["app", "add"], root.tr("App added · true colours while it is in front"))', QML)
        self.assertIn('(d && typeof d.note === "string" && d.note) || (typeof okText === "function" ? okText(d || {}) : okText)', QML)
        # Adding an app makes no message of its own (choosing a place does, see test_a_rejected_place_keeps_the_results).
        self.assertNotIn('function(d)', QML.split('root.run(["app", "add"]')[1].split('\n')[0])

    def test_a_service_that_died_hides_what_needs_it_running(self):
        # UX K2: a Sunshift that died (no Quit) still offered pause, profiles and hold, and each click reported
        # success while nothing changed. Whatever only a running Sunshift carries out hides as after Quit; "Start
        # Sunshift" stays. Saved settings (apps, full screen) stay, as they are kept for the next start.
        self.assertIn('readonly property bool notRunning: root.stopped || root.barError === Logic.NOT_RUNNING', QML)
        self.assertIn('readonly property bool showProfiles: !root.notRunning && (root.info.profiles || []).length > 0', QML)
        pause = QML[QML.index('// ---------- Pause ----------'):QML.index('// ---------- Profiles ----------')]
        # Every row of the block, the switch and the own colour's slider with it, waits for a running Sunshift; the
        # head stays, and Start has its own rule.
        self.assertIn('readonly property bool choosing: !root.notRunning && !runs\n', pause)
        self.assertEqual(re.findall(r'^ {14}visible: (.*)$', pause, re.M),
                         ['root.notRunning', 'root.canStart', '!root.notRunning', 'timesBlock.choosing',
                          'timesBlock.choosing && !!root.info.tomorrow_sunset', 'timesBlock.choosing',
                          '!root.notRunning && timesBlock.runs', 'root.hints && !root.notRunning'])
        self.assertNotIn('!root.stopped', pause)
        self.assertIn('id: appsBlock\n            visible: !root.stopped\n', QML)
        self.assertIn('id: fullscreenRow\n            visible: !root.stopped\n', QML)
        # The head names the state: off after Quit, not running after a crash.
        self.assertIn('value: root.stopped ? root.tr("SUNSHIFT IS OFF") : root.tr("NOT RUNNING")', QML)

    def test_what_counts_as_not_running(self):
        # Review of U12 (R7-2): the check above only finds the words in the file. Here canStart, notRunning and the
        # PAUSE head run for each state. Without the bar's service, or while the service of Sunshift 1.9 is in charge,
        # nothing here can start Sunshift: no Start is offered then, but what needs it running hides all the same.
        died = 'barError: Logic.NOT_RUNNING'
        script = STATES + 'console.log(JSON.stringify([' \
            'state({ svc: { check: "" }, stopped: true }), ' \
            f'state({{ svc: {{ check: "" }}, {died} }}), ' \
            f'state({{ svc: null, {died} }}), ' \
            f'state({{ svc: {{ check: "service" }}, {died} }}), ' \
            'state({ svc: { check: "" } }), ' \
            'state({ svc: { check: "" }, barError: "no colours: hyprsunset is missing" }), ' \
            'state({ svc: null, stopped: true }), ' \
            'state({ svc: { check: "service" }, stopped: true })' \
            '].map(s => [s.canStart, s.notRunning, s.pause])))'
        # The PAUSE head never contradicts the state line: whenever that says in red that Sunshift is not running,
        # the head says NOT RUNNING too (UX review fix 2, I), also where this bar cannot start it.
        self.assertEqual(self.node(script), [
            [True, True, 'SUNSHIFT IS OFF'],     # after Quit
            [True, True, 'NOT RUNNING'],         # died, the service can start it again
            # Died where this bar cannot start it: the head says so, and the buttons under it hide as well, or they
            # would report success with nothing to carry them out (second review of fix I).
            [False, True, 'NOT RUNNING'],        # died, no service in this bar yet
            [False, True, 'NOT RUNNING'],        # died while the old service is in charge
            [False, False, 'TRUE COLOURS'],        # running
            [False, False, 'TRUE COLOURS'],        # running with an error of its own: not a dead Sunshift
            # Off after Quit, with nothing in this bar that could start it: the buttons that need a running Sunshift
            # hide, and no Start button is offered that could do nothing (start() needs the service).
            [False, True, 'SUNSHIFT IS OFF'],    # no service in this bar yet ("Restart the bar" is offered)
            [False, True, 'SUNSHIFT IS OFF']])   # the old service is in charge ("Finish the update" is offered)

    def test_profiles_are_not_hidden_by_their_own_grid(self):
        # 28.11.: the profile column showed only when its own grid was visible, and the grid only inside a visible
        # column; one empty read hid both for good. Nothing may take its visibility from an item it contains.
        self.assertIn('readonly property bool showProfiles: !root.notRunning && (root.info.profiles || []).length > 0', QML)
        self.assertNotRegex(QML, r'visible: \w+\.visible')
        self.assertEqual(QML.count('visible: root.showProfiles'), 2)

    def test_message_stays_in_sight(self):
        # 28.11.: the message sat at the end of the scrolling list, under the screen's edge, so no click seemed to answer.
        pinned = QML.index('id: noteText')
        self.assertLess(pinned, QML.index('id: scrollArea'))
        self.assertIn('anchors.bottom: noteText.visible ? noteText.top : parent.bottom', QML)
        self.assertIn('wrapMode: Text.WrapAtWordBoundaryOrAnywhere', QML)  # a long class without spaces (Antigravity F-001)
        self.assertNotIn('anchors.fill: parent\n        clip: true', QML)
        self.assertIn('panelColumn.implicitHeight + (noteText.visible ? noteText.implicitHeight + Style.space(8) : 0)', QML)

    def test_wifi_switch_waits_for_the_first_load(self):
        # CodeRabbit 28.11.: a click before the first load set "locating" and the rejected change never cleared it.
        self.assertIn('if (!root.loaded) return\n    if (!on && root.locating)', QML)
        self.assertIn('if (on === !!root.cfg.auto_locate || root.locating) return', QML)

    def test_an_old_error_counts_as_not_running(self):
        # CodeRabbit 28.11.: an error the daemon wrote before it died hid the Start button for good.
        self.assertIn('root.barError = bar.error', QML)
        # An old status with an error of its own is a dead program: the error is not what the panel shows.
        facts = 'Rules.barFacts({ error: "no colours", updated: 1 }, false, "Sunshift is not running.")'
        self.assertEqual(self.node(f'console.log(JSON.stringify({facts}.error))'), 'Sunshift is not running.')

    def test_message_height_is_counted_once(self):
        # Antigravity WIP 28.11. F-004: the panel and the state() report must count the message the same way.
        self.assertEqual(QML.count('noteText.implicitHeight + Style.space(8)'), 1)
        self.assertIn('contentHeight: panel.fittedContentHeight(panel.wantedHeight)', QML)
        self.assertIn('contentHeight: panel.wantedHeight,', QML)

    def test_scroll_position_returns_into_bounds(self):
        # Antigravity WIP 28.11. F-002: when the message goes and the list grows, a scrolled list must not stay cut off.
        self.assertIn('onHeightChanged: scrollArea.keepInBounds()', QML)
        self.assertIn('function onImplicitHeightChanged() { scrollArea.keepInBounds() }', QML)
        self.assertIn('Math.max(0, Math.min(flick.contentY, panelColumn.implicitHeight - scrollArea.height))', QML)

    def test_the_wheel_over_a_slider_scrolls_the_panel(self):
        # 29.11.: Omarchy's slider changes and saves on every wheel step, so scrolling the panel moved the sliders
        # the pointer passed. One notch (120) is three lines of 24 px; a touchpad's pixels count as they are.
        script = function('wheelScroll') + '\nconsole.log(JSON.stringify([[100, 0, 120, 1000, 400], ' \
                 '[100, 0, -120, 1000, 400], [20, 0, 120, 1000, 400], [590, 0, -120, 1000, 400], ' \
                 '[100, -30, -120, 1000, 400], [0, 0, -120, 300, 400]].map(a => wheelScroll(...a))))'
        self.assertEqual(self.node(script), [28, 172, 0, 600, 130, 0])
        # Beside a slider the list scrolls with its own animation. One still running would write over the place
        # set here and the panel would jerk back and forth (seen 29.11.): it is stopped first.
        # A wheel event that moves nothing (a touchpad's begin and end) must not stop it (Antigravity F-003).
        self.assertIn('function wheelOverSlider(wheel) { if (root.sliderHeld || (!wheel.pixelDelta.y && !wheel.angleDelta.y)) return; var f = scrollArea.contentItem; f.cancelFlick(); f.contentY = ', QML)
        # The wheel never reaches the slider under it; buttons and dragging do.
        block = QML[QML.index('component SliderBlock'):]
        self.assertRegex(block, r'(?s)PanelSlider \{.*?\n      \}\n\s*(//[^\n]*\n\s*)*MouseArea \{\s*anchors\.fill: slider\s*'
                                r'acceptedButtons: Qt\.NoButton\s*onWheel: function\(wheel\) \{ root\.wheelOverSlider\(wheel\) \}')

    def test_a_dead_service_is_started_by_the_right_click(self):
        # 1.7.3: `toggle` starts a crashed service too; the tooltip must say so and the start must be reported.
        tip = re.search(r'tooltipText: (.*?)\n    onPressed', QML, re.S)[1]
        script = 'const root = { phaseName: p => p, brightnessTip: b => "" }\n' \
                 f'{function("wheelTip")}\nroot.wheelTip = wheelTip\n' \
                 f'{function("wheelPreviews")}\nroot.wheelPreviews = wheelPreviews\n' \
                 f'function tip(o) {{ Object.assign(root, o); return {tip} }}\n' \
                 'const base = { opened: false, stopped: false, canStart: false, rightAction: "toggle", barError: "", barPaused: false, ' \
                 'barProfile: "", barTemperature: 4000, barPhase: "", barNight: 0, wheelNight: 0, barPreview: 0, barWheel: "evening", ' \
                 'barHeld: 0, barDay: 6500, barLate: false }\n' \
                 'console.log(JSON.stringify([{}, { stopped: true, canStart: true, rightAction: "start" }, ' \
                 '{ stopped: true, canStart: true, rightAction: "start", wheelNight: 3900 }, ' \
                 '{ canStart: true, rightAction: "start", barError: "Sunshift is not running." }, { opened: true }, ' \
                 '{ barNight: 4000, wheelNight: 3800 }, { barWheel: "hold", barNight: 4000, barHeld: 5500, barTemperature: 5500 }, ' \
                 '{ rightAction: "open", barError: "Sunshift is not running." }]' \
                 '.map(o => tip(Object.assign({}, base, o)))))'
        self.assertEqual(self.node(script), ['Sunshift · 4000 K\nRight-click: pause 1 hour / resume',
                                             'Sunshift · off\nRight-click: start',
                                             'Sunshift · off\nWheel: evening colour 3900 K\nRight-click: start',  # saved after Quit
                                             'Sunshift · not running\nRight-click: start', '',
                                             'Sunshift · 4000 K\nWheel: evening colour 3800 K\nRight-click: pause 1 hour / resume',
                                             'Sunshift · 5500 K\nWheel: holds 5500 K\nRight-click: pause 1 hour / resume',
                                             # Died where this bar cannot start it: no pause offered (review 13.12., Codex F-006).
                                             'Sunshift · Sunshift is not running.\nClick: open'])
        # Off where this bar cannot start it (no service yet, or the old one in charge): the right click opens the
        # panel then, so the tooltip does not promise a start.
        off = script.replace('console.log(JSON.stringify([{}, { stopped: true, canStart: true, rightAction: "start" }, ',
                             'console.log(JSON.stringify([{ stopped: true, rightAction: "open" }, ')
        self.assertNotEqual(off, script)
        self.assertEqual(self.node(off)[0], 'Sunshift · off')
        # The bar's service starts it; the program's own `toggle` only pauses and resumes, and only while Sunshift
        # runs: otherwise the right click opens the panel, which says what is wrong (review 13.12., Codex F-006).
        self.assertIn('if (b === Qt.RightButton && root.rightAction === "start") root.start()\n'
                      '      else if (b === Qt.RightButton && root.rightAction === "toggle") root.run(["toggle"], "")\n'
                      '      else root.toggle()', QML)
        self.assertIn('readonly property string rightAction: root.rightClick(root.canStart, root.notRunning, root.setup)', QML)

    def test_right_click_never_stores_a_pause_while_sunshift_is_not_running(self):
        # Review 13.12. (Codex F-006): where this bar could not start a Sunshift that had died or was quit (the old
        # service still in charge, or no service found yet), the right click ran `toggle`. With no Sunshift running
        # that only stored a pause, without a word, and the next start then stayed off for up to an hour.
        script = function('rightClick') + '\nconsole.log(JSON.stringify([[true, true, ""], [false, true, ""], ' \
                 '[false, true, "legacy"], [false, true, "takeover"], [false, false, "restart"], [false, false, ""], ' \
                 '[false, false, "legacy"]].map(a => rightClick(...a))))'
        # Start where it can; open the panel where it is not running and cannot be started here, or the bar must
        # restart; pause and resume while it runs, also under the old service during an update.
        self.assertEqual(self.node(script), ['start', 'open', 'open', 'open', 'open', 'toggle', 'toggle'])
        self.assertIn('function start() { if (!root.svc) return; root.svc.start(); root.say(root.tr("Sunshift is on again"), false);', QML)

    def test_notes_show_whole(self):
        # 03.12. (the user's choice): no "More" any more; "Show hints" is the one click and shows each note whole.
        # Its words are text, never markup, also when they come from an error message.
        script = function('noteWords') + '\nconsole.log(JSON.stringify([["A & B.", ""], ["Short.", "Long <b>x</b>."]]' \
                 '.map(a => noteWords(...a))))'
        self.assertEqual(self.node(script), ['A & B.', 'Short. Long <b>x</b>.'])
        note = re.search(r'component Note: Text \{(.*?)\n  \}\n', QML, re.S)[1]
        for line in ('visible: root.hints', 'textFormat: Text.PlainText', 'text: root.noteWords(note.brief, note.more)'):
            self.assertIn(line, note)
        for gone in ('MouseArea', 'note.open', 'More'):
            self.assertNotIn(gone, note)
        self.assertNotIn('noteMarkup', QML)
        # The message line at the panel's foot is the item noteText: no function of that name (Antigravity F-005).
        self.assertNotIn('function noteText', QML)
        # Every note has its short sentence; none is one long block any more.
        uses = re.findall(r'\n +Note \{(.*?)\n +\}', QML, re.S)
        self.assertEqual(len(uses), 13)  # 2.4: one note for pause and hold; 2.2: under the laptop's switch; 1.9.0: one under the hold slider; 2.0: under the shortcuts and indicator buttons, Screens, Bedtime and Pause
        for use in uses:
            self.assertIn('brief: ', use)
            self.assertNotIn('text: ', use)

    def test_hints_can_be_hidden(self):
        # 1.7.3: one button hides every note and brings them back; the choice is saved with the settings.
        self.assertIn('readonly property bool hints: root.cfg.hints !== false', QML)
        self.assertIn('text: root.hints ? root.tr("Hide hints") : root.tr("Show hints")', QML)
        self.assertIn('root.change({ hints: !root.hints }, "")', QML)  # no "Hints hidden" message (03.12.)
        self.assertNotIn('Hints hidden', QML)
        # What leaves the computer stays in sight where it happens: while searching, and while Wi-Fi location is on.
        self.assertRegex(QML, r'Note \{\s*visible: root\.editingLocation\s*brief: ')
        self.assertRegex(QML, r'Note \{\s*visible: root\.hints \|\| !!root\.cfg\.auto_locate \|\| root\.locating \|\| !!root\.info\.consent_unknown\s*brief: ')
        self.assertIn('hints: root.hints,', QML)
        # The button sits left of Quit and stays when Sunshift is off; Quit's own note goes with the hints.
        self.assertRegex(QML, r'(?s)layoutDirection: Qt\.RightToLeft.*?text: root\.tr\("Quit Sunshift"\).*?text: root\.hints \? root\.tr\("Hide hints"\)')
        self.assertRegex(QML, r'Note \{\s*visible: root\.hints && !root\.stopped && !root\.oldService  // [^\n]*\s*brief: root\.tr\("Quit turns')

    def test_bar_names_the_profile(self):
        self.assertIn('root.barProfile !== "" ? root.profileLabel(root.barProfile) + " · " : ""', QML)
        self.assertIn('root.barProfile = bar.profile', QML)
        self.assertEqual(self.node('console.log(JSON.stringify([true, false].map(f => Rules.barFacts({ profile: "Candlelight" }, f, "").profile)))'), ['Candlelight', ''])
        self.assertIn('root.run(["profile", "off"]', QML)

    # The panel's reading and the place list's preparation, run in node against a stand-in for Quickshell's Process.
    # `sync` says whether ending a process ends it at once (its output and `running` arrive before the setter returns)
    # or only later, when the stand-in's end() is called: the panel must work either way.
    READING = ('parse', 'refresh', 'infoEnded', 'infoRead', 'readAgain', 'retryLoad', 'loadFailed', 'loadOverdue',
               'readTick', 'panelOpened', 'suggestionReady', 'prepareEnded', 'useText')

    def reading(self, steps, sync=False):
        script = '\n'.join(function(name) for name in self.READING) + f'\nconst SYNC = {json.dumps(sync)}\n' + '''
const log = [], later = []
// Qt.callLater runs its calls once the turn is over: here once a process's signals are through (end()).
const Qt = { callLater: (f, ...a) => later.push(() => f(...a)) }
function flush() { while (later.length) later.shift()() }
// Date.now() is this clock, moved on by the steps.
let clock = 1000000; Date.now = () => clock
const loadLimit = { interval: 15000 }
const infoProc = { _r: false, starts: 0, kills: 0, prepared: 0, reads: 0, endedRead: -1, since: 0, command: [],
  get running() { return this._r },
  set running(v) {
    if (v && !this._r) { this._r = true; this.starts++; log.push("start " + this.prepared) }
    else if (!v && this._r) { this.kills++; log.push("kill"); if (SYNC) this.signals("", "answer first") } },
  // A process's last signals: its answer (none for null) and its end, in either order.
  signals(text, order) {
    const answer = () => { if (text !== null) root.infoRead(text) }, ended = () => { this._r = false; root.infoEnded() }
    if (order === "end first") { ended(); answer() } else { answer(); ended() } },
  end(text, order) { this.signals(text, order); flush() } }
const prepareProc = { running: false }
const actionProc = { parts: { done: true }, changes: null }
const root = { info: {}, get loaded() { return this.info.ok === true }, loadError: "", refreshAgain: false,
  cmd: ["sunshift"], opened: true, cfg: {}, prepared: 0, prepareFailed: false, suggestionSeen: 0, queue: [],
  remaining: 0, holdRemaining: 0, note: "", said: [], landing: "", settingsOpen: false,
  say(t, e) { this.said.push([t, e]) }, withPending: c => c, placeSettled() {}, checkSetup() {}, navReset() {}, dayClear() {},
  prepareFirstPlace() {},
  get canUse() { return suggestionReady(prepareProc.running, this.prepareFailed, this.prepared, this.suggestionSeen) } }
for (const f of ''' + json.dumps(self.READING) + ''') root[f] = eval(f)
const state = () => ({ starts: infoProc.starts, kills: infoProc.kills, running: infoProc.running,
  error: root.loadError, loaded: root.loaded, canUse: root.canUse, prepared: root.prepared,
  failed: root.prepareFailed })
const out = []
''' + steps + '\nconsole.log(JSON.stringify(out))'
        return self.node(script)

    def test_try_again_and_the_time_limit_replace_a_read_that_hangs(self):
        # UX review R2-1: a first read that hangs kept infoProc running, so refresh() only noted "read again" and
        # neither Try again, the 30-second read nor the time limit started a new read; the red text promised one.
        steps = '''
root.refresh(); out.push(state())
root.readTick(); out.push(state())                       // within the 15 s: the read is left to finish
root.loadOverdue(); if (!SYNC) infoProc.end(""); out.push(state())
root.retryLoad(); out.push(state()); if (!SYNC) infoProc.end(""); out.push(state())
clock += 30000; root.loadFailed("x"); root.readTick(); if (!SYNC) infoProc.end(""); out.push(state())
infoProc.end('{"ok": true, "status": "Day"}'); out.push(state())
'''
        for sync in (False, True):
            with self.subTest(sync=sync):
                got = self.reading(steps, sync)
                self.assertEqual([[s['starts'], s['kills'], s['running']] for s in got],
                                 [[1, 0, True], [1, 0, True], [2, 1, True], [2 if not sync else 3, 2, True], [3, 2, True],
                                  [4, 3, True], [4, 3, False]])
                # The hung read's empty end does not bring back an error: the limit's own reason stays, Try again
                # clears it, and the answer of the fresh read loads the panel.
                self.assertEqual([s['error'] for s in got],
                                 ['', '', 'No answer after 15 seconds.', '', '', 'x', ''])
                self.assertTrue(got[-1]['loaded'])

    def test_the_30_second_read_replaces_only_a_read_that_is_overdue(self):
        # UX review fix 2 (D): the 30-second tick ended any read while the panel showed a load error, also one the
        # 15-second limit or Try again had started a moment before. It ends a read only once that read is overdue.
        got = self.reading('''
root.refresh(); clock += 15000; root.loadOverdue(); infoProc.end(""); out.push(state())   // limit: a fresh read
clock += 1000; root.readTick(); out.push(state())          // the tick a moment later leaves it running
root.retryLoad(); infoProc.end(""); root.loadFailed("x"); clock += 2000; root.readTick(); out.push(state())   // Try again
clock += 15000; root.readTick(); infoProc.end(""); out.push(state())                    // overdue: replaced
''')
        self.assertEqual([[s['starts'], s['kills'], s['running']] for s in got],
                         [[2, 1, True], [2, 1, True], [3, 2, True], [4, 3, True]])

    def test_a_later_read_that_hangs_is_replaced_once_overdue(self):
        # Review 13.12. (Codex F-003): once the panel had loaded, nothing ended a later read that hung. The 30-second
        # read only queued another one behind it, and the old values stayed on screen until the bar restarted. The
        # tick now ends an overdue read also when the panel is loaded, and the empty end of that read shows no error.
        steps = '''
root.refresh(); infoProc.end('{"ok": true, "status": "Day"}'); out.push(state())
root.refresh(); clock += 10000; root.readTick(); out.push(state())     // not overdue yet: left to finish
clock += 20000; root.readTick(); if (!SYNC) infoProc.end(""); out.push(state())
infoProc.end('{"ok": true, "status": "Night"}'); out.push(state()); out.push(root.info.status)
'''
        for sync in (False, True):
            with self.subTest(sync=sync):
                got = self.reading(steps, sync)
                self.assertEqual([[s['starts'], s['kills'], s['running'], s['error'], s['loaded']] for s in got[:-1]],
                                 [[1, 0, False, '', True], [2, 0, True, '', True], [3, 1, True, '', True],
                                  [3, 1, False, '', True]])
                self.assertEqual(got[-1], 'Night')

    def test_reopening_replaces_a_read_that_hangs(self):
        # Review 13.12. (Codex F-003): closing and opening the panel again only queued another read behind one that
        # hung. Opening now ends a read that is overdue, and leaves one alone that started a moment ago.
        steps = '''
root.refresh(); infoProc.end('{"ok": true, "status": "Day"}')
root.refresh(); clock += 1000; root.panelOpened(); out.push(state())
clock += 20000; root.panelOpened(); if (!SYNC) infoProc.end(""); out.push(state())
'''
        for sync in (False, True):
            with self.subTest(sync=sync):
                got = self.reading(steps, sync)
                self.assertEqual([[s['starts'], s['kills'], s['running'], s['error']] for s in got],
                                 [[2, 0, True, ''], [3, 1, True, '']])

    def test_a_read_ended_for_hanging_never_swallows_a_later_answer(self):
        # UX review fix 2 (E): a flag said "drop the next answer" once a hanging read was ended; an ended process that
        # delivered nothing left it set, and the next good answer was dropped in silence. Each read has a number now,
        # and only an answer that comes before the next read starts belongs to the ended one. Its end and its answer
        # may come in either order, or the answer not at all.
        for order in ('answer first', 'end first', 'no answer'):
            with self.subTest(order=order):
                text = 'null' if order == 'no answer' else '""'
                got = self.reading(f'''
root.refresh(); out.push(state())
root.loadOverdue(); infoProc.end({text}, "{order}"); out.push(state())   // ended; its empty answer is no error
infoProc.end('{{"ok": true, "status": "Day"}}'); out.push(state())        // the fresh read's answer loads
''')
                self.assertEqual([[s['starts'], s['kills'], s['running'], s['error'], s['loaded']] for s in got],
                                 [[1, 0, True, '', False], [2, 1, True, 'No answer after 15 seconds.', False],
                                  [2, 1, False, '', True]])

    def test_a_failed_read_ends_the_wait_for_the_first_place(self):
        # UX review fix 2 (B): "saved" waited for a read that brings the place; a read that failed left it, and
        # "Show settings" no longer scrolled until the panel was opened again.
        got = self.reading('''
root.landing = "saved"; root.loadFailed("x"); out.push(root.landing)
root.refresh(); root.landing = "saving"; infoProc.end("not json"); out.push(root.landing)
''')
        self.assertEqual(got, ['', ''])

    def test_reopening_the_panel_clears_an_old_load_error(self):
        # UX review R2-2: the red error of the last opening showed at once while a new read ran, and the 15-second
        # limit (running only without an error) did not run again.
        got = self.reading('root.loadError = "old"; root.panelOpened(); out.push(state())')
        self.assertEqual((got[0]['error'], got[0]['starts']), ('', 1))
        self.assertIn('onOpenedChanged: if (opened) root.panelOpened(); else root.editingLocation = false', QML)

    def test_a_failed_preparation_does_not_unlock_use(self):
        # UX review R2-3: a failed preparation was counted as done, so "Use" saved the suggestion with this computer's
        # time zone. It stays disabled, its label says what it would do, and the panel says why and points to Search.
        got = self.reading('''
root.prepareEnded(1); out.push(state())
root.prepareEnded(0); out.push(state()); infoProc.end('{"ok": true}'); out.push(state())
root.prepareEnded(1); out.push(state())
out.push([useText(false, false, "Use"), useText(false, true, "Use"), useText(true, false, "Use")])
''')
        self.assertEqual([[s['prepared'], s['failed'], s['canUse'], s['starts']] for s in got[:4]],
                         [[0, True, False, 0], [1, False, False, 1], [1, False, True, 1], [1, True, False, 1]])  # a later failure locks it again
        self.assertEqual(got[4], ['…', 'Use', 'Use'])
        prepare = QML[QML.index('Process { id: prepareProc'):QML.index('Timer { id: prepareSettle')]
        self.assertNotIn('root.prepared++', prepare)
        self.assertIn('onExited: function(exitCode, exitStatus) { prepareProc.exitSeen = true; '
                      'root.prepareEnded(exitStatus === 0 ? exitCode : -1) }', prepare)
        # A preparation that could not even start ends as failed too, after a moment.
        self.assertIn('onTriggered: if (!prepareProc.exitSeen) root.prepareEnded(-1)', QML)
        hint = "The suggested place needs the place list on this computer, which could not be prepared. Search for your place instead."
        self.assertIn(f'readonly property string blockedText: root.tr("{hint}")', QML)
        self.assertEqual(QML.count('(root.suggestionBlocked ? "\\n" + root.blockedText : "")'), 2)
        self.assertIn('text: root.firstPlaceText() + (root.suggestionBlocked', QML)
        self.assertIn('root.tr("Suggested from your time zone: %1", root.info.suggestion.name)) : "") + (root.suggestionBlocked', QML)
        self.assertIn('readonly property bool suggestionBlocked: root.prepareFailed && !root.canUseSuggestion && '
                      '!!root.info.suggestion && !root.cfg.location', QML)
        self.assertIn(hint, json.loads((ROOT / 'i18n/de.json').read_text()))

    def test_a_failed_preparation_is_seen_however_the_process_ends(self):
        # UX review fix 2 (F): the wiring of the preparation's end (its exit code, a crash, the 2-second wait for an
        # exit that never comes) was only found as text. Here the panel's own handlers run with a stand-in process.
        prepare = QML[QML.index('Process { id: prepareProc'):QML.index('Timer { id: prepareSettle')]
        on_running = re.search(r'^    onRunningChanged: (.*)$', prepare, re.M)[1]
        on_exited = re.search(r'^    onExited: function\(exitCode, exitStatus\) \{ (.*) \}$', prepare, re.M)[1]
        settle = re.search(r'Timer \{ id: prepareSettle; interval: (\d+); onTriggered: (.*) \}$', QML, re.M)
        self.assertEqual(settle[1], '2000')
        script = 'const root = { live: false, opened: true, cfg: {}, configUnreadable: false, prepareFailed: false, ' \
            'prepared: 0, reads: 0, refresh() { this.reads++ } }\n' \
            'const liveTimer = { restart() {} }, searchProc = { running: false }, searchLimit = { restart() {} }\n' \
            'const prepareSettle = { armed: false, restart() { this.armed = true }, ' \
            f'fire() {{ if (!this.armed) return; this.armed = false; {settle[2]} }} }}\n' \
            'const prepareProc = { _r: false, exitSeen: false, get running() { return this._r }, ' \
            f'set running(v) {{ if (v === this._r) return; this._r = v; with (prepareProc) {{ {on_running} }} }}, ' \
            f'exited(exitCode, exitStatus) {{ {on_exited} }} }}\n' + function('prepareEnded') + \
            '\nroot.prepareEnded = prepareEnded\nconst out = []\n' \
            'function run(exit, order) { prepareProc.running = true; const ended = () => { prepareProc.running = false }\n' \
            '  if (order === "exit first") { if (exit) prepareProc.exited(...exit); ended() } ' \
            'else { ended(); if (exit) prepareProc.exited(...exit) }\n' \
            '  prepareSettle.fire(); out.push([order, exit, root.prepareFailed, root.prepared, root.reads]) }\n' \
            'for (const order of ["exit first", "end first"]) {\n' \
            '  root.prepared = 0; root.reads = 0\n' \
            '  run([1, 0], order)    // exit code 1\n' \
            '  run([0, 1], order)    // a crash (exitStatus 1), whatever its code\n' \
            '  run(null, order)      // an end without an exit signal: it could not start\n' \
            '  run([0, 0], order)    // it worked: counted once, and the suggestion is read again\n' \
            '}\nconsole.log(JSON.stringify(out))'
        got = self.node(script)
        for order in ('exit first', 'end first'):
            self.assertEqual([g[2:] for g in got if g[0] == order],
                             [[True, 0, 0], [True, 0, 0], [True, 0, 0], [False, 1, 1]], order)

    def test_use_waits_through_a_delayed_sequence(self):
        # UX review R2-4: the preparation ends while a read that started before it is still running; a click before
        # the next answer cannot use the suggestion read with this computer's time zone; the answers then arrive.
        got = self.reading('''
root.refresh(); out.push(state())                         // a read starts before the place list is ready
root.prepareEnded(0); out.push(state())                    // ready now: the read under way is too old
infoProc.end('{"ok": true}'); out.push(state())            // its answer comes, and the next read starts at once
infoProc.end('{"ok": true}'); out.push(state())            // that answer knows the place's own zone
''')
        self.assertEqual([[s['canUse'], s['starts'], s['running']] for s in got],
                         [[False, 1, True], [False, 1, True], [False, 2, True], [True, 2, False]])

    def bindings(self, block, prop, states):
        """Each `prop:` binding in a QML block, worked out with node for every stand-in state of root."""
        exprs = re.findall(rf'^\s*{prop}: (.+?)(?:\s+//.*)?$', block, re.M)
        values = ', '.join(f'!!({e})' for e in exprs)
        return self.node(f'console.log(JSON.stringify({json.dumps(states)}.map(root => [{values}])))')

    def test_the_pause_hint_goes_with_the_pause_buttons(self):
        # Review of U8 (R5-1): the pause note showed under PAUSE while Sunshift was off or not running, where there
        # are no pause buttons. It follows the hints and Sunshift running.
        pause = QML[QML.index('// ---------- Pause ----------'):QML.index('// ---------- Profiles ----------')]
        note = re.search(r'\n +Note \{(.*?)\n +\}', pause, re.S)[1]
        states = [{'hints': True, 'notRunning': False}, {'hints': True, 'notRunning': True}, {'hints': False, 'notRunning': False}]
        self.assertEqual(self.bindings(note, 'visible', states), [[True], [False], [False]])

    def test_the_quit_note_goes_with_the_quit_button(self):
        # Review of U10 (R5-2): the note explained Quit also when the button was hidden for the old service.
        between = QML[QML.index('id: bottomButtons'):QML.index('id: settingsBlock')]
        quit = between[between.index('PanelButton {'):between.index('text: root.tr("Quit Sunshift")')]
        note = between[between.rindex('Note {'):]
        states = [{'hints': h, 'stopped': s, 'oldService': o} for h in (True, False) for s in (True, False)
                  for o in (True, False)]
        button = [v[0] for v in self.bindings(quit, 'visible', states)]
        self.assertEqual([v[0] for v in self.bindings(note, 'visible', states)],
                         [b and st['hints'] for b, st in zip(button, states, strict=True)])
        self.assertIn(True, button)

    def test_full_screen_pause_marks_no_half_before_the_settings_are_read(self):
        # Review of U15 (R5-3): "Off" showed as chosen before the settings were read, though the saved
        # setting may be On; the other pairs wait for root.loaded.
        row = QML[QML.index('id: fullscreenButtons'):QML.index('On: true colours while a window fills the screen')]
        states = [{'loaded': False, 'cfg': {}}, {'loaded': True, 'cfg': {}},
                  {'loaded': True, 'cfg': {'pause_fullscreen': True}}, {'loaded': False, 'cfg': {'pause_fullscreen': True}}]
        self.assertEqual(self.bindings(row, 'active', states), [[False, False], [True, False], [False, True], [False, False]])

    def test_an_unreadable_settings_file_prepares_no_place_list(self):
        # Review of U11 (R5-4): with a broken settings file there is no place to choose either (the settings
        # stay closed), yet every opening ran locate --prepare and, after it, one more read.
        script = 'const prepareProc = { running: false }\nlet reads = 0\n' \
            'const root = { opened: true, loaded: true, cfg: {}, configUnreadable: false, prepareFailed: false, prepared: 0,\n' \
            '  refresh() { reads++ },\n' \
            '  get settingsNeeded() { return this.loaded && !this.cfg.location && !this.configUnreadable && this.cfg.place_later !== true } }\n' + \
            function('prepareFirstPlace') + '\n' + function('prepareEnded') + '\nconst out = []\n' \
            'for (const broken of [false, true]) { root.configUnreadable = broken; prepareProc.running = false; reads = 0\n' \
            '  prepareFirstPlace(); prepareEnded(0); out.push([prepareProc.running, reads]) }\n' \
            'root.configUnreadable = false; root.cfg = { location: { name: "x" } }; prepareProc.running = false; reads = 0\n' \
            'prepareFirstPlace(); prepareEnded(0); out.push([prepareProc.running, reads])\n' \
            'console.log(JSON.stringify(out))'
        self.assertEqual(self.node(script), [[True, 1], [False, 0], [False, 0]])

    def test_a_settings_file_repaired_while_loaded_prepares_the_place_list(self):
        # Review of R5-4 (A): the preparation waited for a change of `loaded` only. A broken settings file repaired or
        # removed while the panel was loaded turned settingsNeeded on with `loaded` staying true: the first-start line
        # showed, but "Use" kept waiting with "…". The stand-in works out loaded, cfg, configUnreadable and
        # settingsNeeded with the panel's own expressions and runs the panel's own on…Changed handlers of the root
        # when one of them changes, as QML does.
        watched = ('loaded', 'cfg', 'configUnreadable', 'settingsNeeded')
        handlers = {name: re.search(rf'^  on{name[0].upper() + name[1:]}Changed: (.*)$', QML, re.M) for name in watched}
        script = 'const prepareProc = { running: false }\nconst root = { opened: true, info: {} }\n' + \
            ''.join(f'Object.defineProperty(root, "{name}", {{ get: new Function("root", '
                    f'{json.dumps("with (root) return (" + binding(name) + ")")}).bind(null, root) }})\n'
                    for name in watched) + \
            'const handlers = {' + ', '.join(f'{name}: new Function("root", {json.dumps("with (root) { " + h[1] + " }")})'
                                            for name, h in handlers.items() if h) + '}\n' + \
            function('prepareFirstPlace') + '\nroot.prepareFirstPlace = prepareFirstPlace\n' \
            f'const WATCHED = {json.dumps(watched)}\n' \
            'function read(d) { const before = WATCHED.map(n => JSON.stringify(root[n])); root.info = d\n' \
            '  WATCHED.forEach((n, i) => { if (JSON.stringify(root[n]) !== before[i] && handlers[n]) handlers[n](root) }) }\n' \
            'const out = []\n' \
            'read({ ok: true, config: {}, config_unreadable: true }); out.push(prepareProc.running)  // broken: nothing\n' \
            'read({ ok: true, config: {} }); out.push(prepareProc.running)   // repaired or removed: a first start now\n' \
            'prepareProc.running = false; root.info = {}\n' \
            'read({ ok: true, config: {} }); out.push(prepareProc.running)   // the first read of a first start\n' \
            'prepareProc.running = false; root.info = {}\n' \
            'read({ ok: true, config: { location: { name: "x" } } }); out.push(prepareProc.running)  // a place: none\n' \
            'console.log(JSON.stringify(out))'
        self.assertEqual(self.node(script), [False, True, True, False])


KEYS = {'escape': 0x01000000, 'tab': 0x01000001, 'backtab': 0x01000002, 'return': 0x01000004, 'enter': 0x01000005,
        'delete': 0x01000007, 'home': 0x01000010, 'end': 0x01000011, 'left': 0x01000012, 'up': 0x01000013,
        'right': 0x01000014, 'down': 0x01000015, 'space': 0x20}
SHIFT, CTRL, ALT = 0x02000000, 0x04000000, 0x08000000


def stop(x, y, w=100, h=30, on=True):
    return dict(x=x, y=y, w=w, h=h, on=on)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class Keyboard(unittest.TestCase):
    """Gate N8: the panel is used with the keyboard alone. The decisions are in PanelNav.js, run here with node."""

    def node(self, expression):
        """The value of a JavaScript expression in which N is the panel's keyboard logic, as shipped."""
        script = 'const Module = require("module"); const fs = require("fs");\n' \
                 'Module._extensions[".js"] = (m, name) => m._compile(fs.readFileSync(name, "utf8").replace(/^\\.pragma library/, ""), name);\n' \
                 f'const N = require({json.dumps(str(ROOT / "PanelNav.js"))});\nconsole.log(JSON.stringify({expression}))'
        return json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)

    def test_the_key_codes_are_qts(self):
        header = Path('/usr/include/qt6/QtCore/qnamespace.h')
        if header.exists():
            text = header.read_text()
            for name, code in KEYS.items():
                self.assertRegex(text, rf'Key_{name.capitalize()} *= *{code:#0{10 if code > 0xff else 4}x},')
            for name, code in (('Shift', SHIFT), ('Control', CTRL), ('Alt', ALT)):
                self.assertRegex(text, rf'{name}Modifier *= *{code:#010x},')
        self.assertEqual(self.node('N.KEY'), KEYS)

    def test_keys_mean_what_they_mean_in_the_stock_panels(self):
        # Omarchy's PanelKeyCatcher: Esc, Tab, arrows and hjkl, Enter and Space, Delete and x. Shift makes a slider's
        # step bigger. Tab walks the controls one by one (gate N8); at either end it goes on to the next panel.
        presses = [('escape', '', 0), ('tab', '', 0), ('backtab', '', SHIFT), ('tab', '', SHIFT), ('down', '', 0),
                   (0x4a, 'j', 0), ('up', '', 0), (0x4b, 'k', 0), ('right', '', 0), (0x4c, 'l', 0), ('left', '', 0),
                   (0x48, 'h', 0), ('left', '', SHIFT), ('right', '', SHIFT), (0x48, 'H', SHIFT), (0x4c, 'L', SHIFT),
                   ('return', '', 0), ('enter', '', 0), ('space', ' ', 0), ('delete', '', 0), (0x58, 'x', 0),
                   ('home', '', 0), ('end', '', 0), (0x41, 'a', 0), ('down', '', CTRL), (0x4a, 'j', ALT)]
        calls = ', '.join(f'N.action({KEYS.get(k, k)}, {json.dumps(t)}, {m}, false)' for k, t, m in presses)
        self.assertEqual(self.node(f'[{calls}]'), [
            dict(act='close', big=False), dict(act='next', big=False), dict(act='previous', big=False),
            dict(act='previous', big=False), dict(act='down', big=False), dict(act='down', big=False),
            dict(act='up', big=False), dict(act='up', big=False), dict(act='right', big=False),
            dict(act='right', big=False), dict(act='left', big=False), dict(act='left', big=False),
            dict(act='left', big=True), dict(act='right', big=True), dict(act='left', big=True),
            dict(act='right', big=True), dict(act='activate', big=False), dict(act='activate', big=False),
            dict(act='activate', big=False), dict(act='delete', big=False), dict(act='delete', big=False),
            dict(act='first', big=False), dict(act='last', big=False), dict(act='', big=False),
            dict(act='', big=False), dict(act='', big=False)])
        # In a right-to-left panel Left goes forward along a row, as in PanelKeyCatcher.
        self.assertEqual(self.node(f'[N.action({KEYS["left"]}, "", 0, true).act, N.action(0x4c, "l", 0, true).act]'),
                         ['right', 'left'])

    # A panel in rows: three pause buttons, the hold slider, two buttons with the middle one switched off, and the
    # bottom buttons of a right-to-left Flow, listed right to left as the tree holds them.
    PANEL = [stop(0, 0), stop(110, 0), stop(220, 0), stop(0, 40, 320, 40), stop(0, 90, 150), stop(160, 90, 150, on=False),
             stop(220, 130), stop(110, 130), stop(0, 130), stop(0, 170, 320, h=20)]

    def test_stops_are_read_in_rows_left_to_right(self):
        self.assertEqual(self.node(f'N.order({json.dumps(self.PANEL)})'), [0, 1, 2, 3, 4, 5, 8, 7, 6, 9])
        # A taller control beside a short one is one row: their middles are within half the shorter one.
        self.assertEqual(self.node(f'N.rows({json.dumps([stop(0, 0, h=40), stop(110, 8, h=24), stop(0, 41)])})'),
                         [[0, 1], [2]])

    def test_tab_walks_every_control_and_leaves_at_the_ends(self):
        panel = json.dumps([self.PANEL[i] for i in self.node(f'N.order({json.dumps(self.PANEL)})')])
        self.assertEqual(self.node(f'[[-1, 1], [-1, -1], [0, 1], [4, 1], [6, -1], [9, 1], [0, -1], [5, 1]]'
                                   f'.map(([at, d]) => N.tab({panel}, at, d))'),
                         [dict(to=0, leave=False), dict(to=9, leave=False), dict(to=1, leave=False),
                          dict(to=6, leave=False), dict(to=4, leave=False), dict(to=9, leave=True),
                          dict(to=0, leave=True), dict(to=6, leave=False)])

    def test_arrows_move_between_rows_and_along_them(self):
        panel = json.dumps([self.PANEL[i] for i in self.node(f'N.order({json.dumps(self.PANEL)})')])
        # Down from the third pause button: the slider; down again: the nearest button below, never the one that is off.
        self.assertEqual(self.node(f'[[2, 1], [3, 1], [4, 1], [6, -1], [9, 1], [0, -1], [-1, 1], [-1, -1]]'
                                   f'.map(([at, d]) => N.vertical({panel}, at, d))'), [3, 4, 6, 4, 9, 0, 0, 9])
        self.assertEqual(self.node(f'[[0, 1], [2, 1], [2, -1], [4, 1], [6, 1], [8, -1], [3, 1]]'
                                   f'.map(([at, d]) => N.horizontal({panel}, at, d))'), [1, 2, 1, 4, 7, 7, 3])

    def test_a_hidden_control_hands_the_cursor_to_its_neighbour(self):
        on = json.dumps([stop(0, 0), stop(0, 40, on=False), stop(0, 80)])
        self.assertEqual(self.node(f'[N.relocate({on}, 1), N.relocate({on}, 0), N.relocate({on}, 7), N.relocate([], 0), '
                                   f'N.relocate({json.dumps([stop(0, 0, on=False)])}, 0)]'), [2, 0, 2, -1, -1])

    def test_sliders_move_by_their_step_and_by_five_with_shift(self):
        self.assertEqual(self.node('[N.nudge(4000, 1800, 6500, 100, 1, false), N.nudge(4000, 1800, 6500, 100, -1, true), '
                                   'N.nudge(6450, 1800, 6500, 100, 1, true), N.nudge(1830, 1800, 6500, 100, -1, false), '
                                   'N.nudge(62, 5, 180, 5, 1, false), N.nudge(100, 40, 100, 5, 1, false)]'),
                         [4100, 3500, 6500, 1800, 65, 100])


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class DayPreview(unittest.TestCase):
    """2.1: the day's curve as a preview. The pointer or the keys stand at a time of day; the panel names it and its
    colour, and while the button is held (or a key moves it) the screen shows that colour for a moment."""

    node = Keyboard.node

    CURVE = [6500] * 200 + [6500 - 25 * i for i in range(1, 61)] + [5000] * 29  # 289 points, every 5 minutes

    def test_the_colour_at_a_time_is_the_curves(self):
        pts = json.dumps(self.CURVE)
        # 1000 min is point 200, the first step down (6475 K); 1150 min is point 230 (5725 K); in between it is read in
        # between (5712.5 rounds to 5713).
        self.assertEqual(self.node(f'[N.curveAt({pts}, 0), N.curveAt({pts}, 1000), N.curveAt({pts}, 1150), '
                                   f'N.curveAt({pts}, 1152.5), N.curveAt({pts}, 1440), N.curveAt({pts}, -30), N.curveAt({pts}, 2000)]'),
                         [6500, 6475, 5725, 5713, 5000, 6500, 5000])

    def test_no_curve_yet_is_no_colour(self):
        self.assertEqual(self.node('[N.curveAt([], 600), N.curveAt(null, 600), N.curveAt([4000], 600)]'), [0, 0, 0])

    def test_the_pointer_stands_at_a_time_on_five_minutes(self):
        # Left edge 6, right edge 294: 288 pixels for 1440 minutes, so one pixel is five minutes.
        self.assertEqual(self.node('[N.minuteAt(6, 6, 294), N.minuteAt(150, 6, 294), N.minuteAt(151.4, 6, 294), '
                                   'N.minuteAt(294, 6, 294), N.minuteAt(-40, 6, 294), N.minuteAt(400, 6, 294), N.minuteAt(50, 6, 6)]'),
                         [0, 720, 725, 1440, 0, 1440, 0])

    def test_the_keys_walk_the_day_by_a_quarter_hour_and_an_hour_with_shift(self):
        # The first key starts from now (on five minutes); then each moves on, never past midnight at either end.
        self.assertEqual(self.node('[N.dayStep(-1, 1, false, 812.4), N.dayStep(-1, -1, true, 812.4), N.dayStep(600, 1, false, 0), '
                                   'N.dayStep(600, -1, true, 0), N.dayStep(1430, 1, false, 0), N.dayStep(10, -1, true, 0)]'),
                         [825, 750, 615, 540, 1440, 0])

    def test_a_time_reads_as_a_clock(self):
        self.assertEqual(self.node('[N.clockOf(0), N.clockOf(725), N.clockOf(1440), N.clockOf(65.4)]'),
                         ['00:00', '12:05', '24:00', '01:05'])


class DayPreviewInPanel(unittest.TestCase):
    """The curve in Panel.qml uses the logic above: the pointer, the keys and the screen's preview."""

    def curve(self):
        start = QML.index("// ---------- Today's curve ----------")
        return QML[start:QML.index('// No place yet (UX C1)', start)]

    def test_holding_and_dragging_shows_the_colour_on_the_screen_and_hovering_only_names_it(self):
        curve = self.curve()
        self.assertIn('onPositionChanged: function(mouse) { root.dayShow(dayArea.minute(mouse.x), dayArea.pressed) }', curve)
        self.assertIn('onPressed: function(mouse) { root.sliderHeld = true; root.dayShow(dayArea.minute(mouse.x), true) }', curve)
        self.assertIn('preventStealing: true', curve)
        self.assertIn('readonly property bool dayPreviews: !root.notRunning && !root.oldService && !!root.svc && typeof root.svc.showPreview === "function"', QML)
        # The panel's scrolling is held while the button is down, and let go with it.
        self.assertIn('onReleased: { root.sliderHeld = false;', curve)
        self.assertIn('onCanceled: { root.sliderHeld = false;', curve)

    def day_show(self, setup):
        # dayShow as the panel has it, with the panel, the curve and PanelNav.js stood in for.
        script = 'const Module = require("module"); const fs = require("fs");\n' \
                 'Module._extensions[".js"] = (m, name) => m._compile(fs.readFileSync(name, "utf8").replace(/^\\.pragma library/, ""), name);\n' \
                 f'const Nav = require({json.dumps(str(ROOT / "PanelNav.js"))});\n' \
                 'const shown = [], curve = { requestPaint() {} };\n' \
                 'const root = { dayMinute: -1, dayPreviews: true, previewTried: true, info: {}, previewColour: k => shown.push(k) };\n' \
                 + function('dayShow') + '\n' + setup + '\nconsole.log(JSON.stringify([root.dayMinute, shown]))'
        return json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_no_curve_yet_previews_nothing_and_marks_no_time(self):
        # Codex re-audit (GPT-6.3 Astra) 15.12., F-014: before the panel had read today's curve, the preview asked for
        # 0 K (which the program refuses), a screen reader said "0 K", and the mark stayed at 00:00 once it came.
        self.assertEqual(self.day_show('dayShow(720, true)'), [-1, []])
        self.assertEqual(self.day_show('root.info = { curve: [5000] }; dayShow(720, true)'), [-1, []])
        self.assertEqual(self.day_show('root.info = { curve: [6500, 3000, 6500] }; dayShow(720, true)'), [720, [3000]])
        # A screen reader hears the time and colour only for a time on a curve.
        self.assertIn('(root.dayMinute >= 0 && Nav.curveAt(root.info.curve, root.dayMinute) > 0 ? " " + root.tr("Preview at %1', self.curve())

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_without_a_running_sunshift_the_curve_only_names_the_time(self):
        # F-015: Sunshift not running (also stopped by a crash, or an old service until the bar restarts): the mark
        # and its words stay, nothing goes to the screen, and the hint says why instead of "drag".
        self.assertEqual(self.day_show('root.dayPreviews = false; root.info = { curve: [6500, 3000, 6500] }; dayShow(720, true)'), [720, []])
        curve = self.curve()
        self.assertIn('text: (root.info.curve || []).length < 2 ? root.tr("Today\'s colour curve is not read yet.")\n'
                      '                  : root.dayPreviews ? root.tr("Hold and drag along the curve: the screen shows the colour of each time for a moment.")\n'
                      '                  : root.oldService ? root.tr("Finish the update first: until then the screen shows no preview.")\n'
                      '                  : root.tr("Sunshift is not running, so there is no screen colour to preview.")', curve)

    def test_the_keys_reach_the_curve(self):
        curve = self.curve()
        self.assertIn('readonly property bool navStop: true', curve)
        self.assertIn('function navAdjust(delta: int, big: bool) { root.dayShow(Nav.dayStep(root.dayMinute, delta, big, root.info.now_minute), true); dayKeys.turn = root.previewTurn; dayKeys.restart() }', curve)
        # Enter shows the colour of the time under the cursor, at first of now.
        self.assertIn('function navActivate() { root.dayShow(root.dayMinute >= 0 ? root.dayMinute : Nav.dayStep(-1, 0, false, root.info.now_minute), true) }', curve)
        self.assertIn('hasCursor: root.navShows(curveStop)', curve)
        # The mark goes when the cursor moves on, and when the panel closes.
        self.assertIn('if (item !== curveStop) root.dayClear()', QML[QML.index('function navGo('):QML.index('function navCheck(')])
        self.assertIn('root.dayClear()', function('panelOpened'))

    def test_the_mark_and_its_words_are_painted_and_said(self):
        curve = self.curve()
        self.assertIn('if (root.dayMinute >= 0)', curve)
        self.assertIn('Nav.clockOf(root.dayMinute) + " · " + Nav.curveAt(pts, root.dayMinute) + " K"', curve)
        self.assertIn('root.tr("Preview at %1: %2 K.", Nav.clockOf(root.dayMinute), Nav.curveAt(root.info.curve, root.dayMinute))', curve)
        self.assertIn('root.tr("Hold and drag along the curve: the screen shows the colour of each time for a moment.")', curve)


def qml_objects(text):
    """The QML objects in text: (type, start, end, parent) for each `Type {` ... `}`, with strings and comments skipped.
    A `component Name: Type {` counts as an object of type Type; other braces (JavaScript) are not objects."""
    objects, stack, i = [], [], 0
    while i < len(text):
        c = text[i]
        if c in '"\'':
            i += 1
            while text[i] != c:
                i += 2 if text[i] == '\\' else 1
        elif text.startswith('//', i):
            i = text.index('\n', i)
            continue
        elif c == '{':
            kind = re.search(r'([A-Z][\w.]*)\s*$', text[text.rfind('\n', 0, i) + 1:i])
            stack.append((kind[1] if kind else None, i, next((k for k in reversed(stack) if k[0]), None)))
        elif c == '}':
            kind, start, parent = stack.pop()
            if kind:
                objects.append(dict(type=kind, start=start, end=i, parent=parent and parent[1]))
        i += 1
    if stack:
        raise ValueError(f"unclosed braces in Panel.qml at {[s[1] for s in stack]}")
    return sorted(objects, key=lambda o: o['start'])


class KeyboardInPanel(unittest.TestCase):
    """Gate N8, read from Panel.qml: every control that takes a click is a stop of the keyboard cursor."""

    OBJECTS = qml_objects(QML)
    BY_START = {o['start']: o for o in OBJECTS}

    def own(self, o):
        """The text of an object without the objects inside it."""
        text, cut = QML[o['start']:o['end']], []
        for inner in self.OBJECTS:
            if inner['parent'] == o['start']:
                cut.append((inner['start'] - o['start'], inner['end'] - o['start']))
        for a, b in reversed(cut):
            text = text[:a] + text[b:]
        return text

    def ancestors(self, o):
        while o:
            yield o
            o = self.BY_START.get(o['parent'])

    def stop_of(self, o):
        return next((a for a in self.ancestors(o) if 'readonly property bool navStop: true' in self.own(a)), None)

    def in_panel(self, o):
        # The bar icon is the bar's, not the panel's: the bar handles its clicks.
        return not any(a['type'] == 'BarIconButton' for a in self.ancestors(o))

    def test_the_parser_sees_the_panel(self):
        types = [o['type'] for o in self.OBJECTS]
        self.assertGreater(types.count('PanelButton'), 40)
        self.assertEqual(types.count('KeyboardPanel'), 1)
        self.assertEqual(types.count('TextField'), 1)

    def test_every_clickable_control_is_a_stop(self):
        clickable = {'MouseArea', 'TapHandler', 'Button', 'PanelButton', 'TextField', 'TextInput', 'TextEdit',
                     'PanelSlider', 'Slider', 'Switch', 'Toggle', 'CheckBox', 'ComboBox', 'Dropdown'}
        seen = 0
        for o in self.OBJECTS:
            if o['type'] not in clickable or not self.in_panel(o):
                continue
            own = self.own(o)
            if o['type'] == 'MouseArea' and not re.search(r'\bon(Clicked|Pressed|Released|DoubleClicked)\s*:', own):
                self.assertIn('acceptedButtons: Qt.NoButton', own)  # only the wheel, which scrolls the panel
                continue
            if o['type'] == 'Button':
                # The one Button is the base of PanelButton, which every button of the panel is.
                self.assertTrue(QML[:o['start']].rstrip().endswith('component PanelButton: Button'), own[:80])
            stop = o if o['type'] == 'Button' else self.stop_of(o)
            if o['type'] == 'PanelButton':
                stop = self.stop_of(o) or next(c for c in self.OBJECTS if c['type'] == 'Button')
            self.assertIsNotNone(stop, f'{o["type"]} at {QML[:o["start"]].count(chr(10)) + 1} has no keyboard stop')
            body = self.own(stop)
            self.assertIn('readonly property string navName:', body)
            if o['type'] == 'PanelSlider':
                self.assertIn('function navAdjust(delta: int, big: bool)', body)
            elif o['type'] != 'TextField':
                self.assertIn('function navActivate()', body)
            # The cursor is seen on it: the stock hover-cursor mark, or the picked row, or the field's own focus mark.
            self.assertTrue(re.search(r'hasCursor: (root\.navShows\(\w+\)|resultRow\.index === root\.picked)', body)
                            or o['type'] == 'TextField', body[:200])
            self.assertNotIn('navStop: false', own)
            seen += 1
        self.assertGreater(seen, 45)

    def test_a_chosen_button_is_selected_as_in_omarchys_panels(self):
        # UX A1: the stock Button paints the hover-cursor fill before the active fill, so a chosen button lost its mark
        # while the keyboard cursor or the mouse was on it. UX A4: a light fill alone did not say which half of an
        # Off / On pair is set. The chosen half is the stock Button's selected state, as the band pills of Omarchy's
        # network panel: its fill, a bold label in the theme's selected colour that the cursor does not cover, and the
        # theme's selected border. It replaced a check mark beside the label (the user's choice of 16.12.).
        base = next(o for o in self.OBJECTS if o['type'] == 'Button')
        body = self.own(base)
        self.assertIn('property bool choice: false', body)
        self.assertIn('readonly property bool showsChosen: panelButton.choice && panelButton.active\n', body)
        self.assertIn('    selected: panelButton.showsChosen\n', body)
        self.assertIn('hasCursor: root.navShows(panelButton)', body)
        self.assertIn('readonly property string navName: panelButton.text', body)
        # Every button keeps the same padding: nothing beside the label needs room.
        self.assertIn('    horizontalPadding: Style.spacing.controlPaddingX\n', body)
        self.assertEqual([o for o in self.OBJECTS if o['parent'] == base['start']], [])
        self.assertNotIn('u2713', QML)
        self.assertNotIn('chosenMark', QML)
        # The stock Button still draws the selected state this way: a bold label in the selected colour.
        stock = Path('/usr/share/omarchy/shell/Ui/Button.qml')
        if stock.exists():
            text = stock.read_text()
            self.assertIn('font.bold: root.selected', text)
            self.assertIn('color: root.selected ? root._selectedColor : root.foreground', text)
        # Every button whose fill says "this is how it is set" is a choice; a fill that says "press here" is not.
        buttons = [self.own(o) for o in self.OBJECTS if o['type'] == 'PanelButton']
        choices = [b for b in buttons if re.search(r'^\s*active: (?!true\n)', b, re.M)]
        self.assertGreaterEqual(len(choices), 13)
        for b in buttons:
            self.assertEqual('choice: true' in b, b in choices, b[:200])

    def test_keys_reach_the_cursor(self):
        self.assertIn('import "PanelNav.js" as Nav', QML)
        self.assertIn('focusTarget: keyCatcher', QML)
        catcher = next(o for o in self.OBJECTS if 'id: keyCatcher' in self.own(o))
        self.assertIn('focus: true', self.own(catcher))
        self.assertIn('Keys.onPressed: function(event) { root.navKey(event) }', self.own(catcher))
        self.assertIn('var a = Nav.action(event.key, event.text, event.modifiers,', QML)

    def test_esc_leaves_the_search_before_it_closes_the_panel(self):
        self.assertIn('if (act === "close") { if (root.editingLocation) root.editingLocation = false; else root.close(); return }', QML)
        self.assertIn('Keys.onEscapePressed: root.editingLocation = false\n', QML)

    def test_tab_goes_on_to_the_next_panel_only_at_the_ends(self):
        self.assertIn('if (t.leave && root.switchPanel(back ? -1 : 1)) return', QML)
        # No other panel: round again.
        self.assertIn('root.navGo(list, t.leave ? Nav.tab(list.geo, -1, back ? -1 : 1).to : t.to)', QML)

    def test_the_cursor_never_rests_on_a_hidden_control(self):
        # Hidden controls (and those in hidden rows) are no stops; one that hides under the cursor hands it on.
        self.assertIn('function walk(item) { if (!item || !item.visible) return;', QML)
        self.assertIn('function navShows(item): bool { return root.navOn && root.navItem === item && !!item && item.visible }', QML)
        watch = QML[QML.index('function onInfoChanged() { Qt.callLater(root.rowsShown) }') - 200:QML.index('// ------------------------------------------------------------ ipc')]
        for name in ('Results', 'SettingsShown', 'Stopped', 'Setup', 'CanStart', 'CanSearchOnline', 'CanForget',
                     'OldService'):
            self.assertIn(f'function on{name}Changed() {{ root.navLater() }}', watch)
        # Closing the search puts the cursor back where it was opened from, else on Change.
        self.assertIn('if (root.opened) keyCatcher.forceActiveFocus(); var back = root.searchBack(root.searchFrom, changeButton)', QML)

    def test_the_cursor_starts_afresh_when_the_panel_opens(self):
        self.assertIn('root.checkSetup(); root.navReset();', function('panelOpened'))
        # With no place yet it starts at the suggested place, else at the first control.
        self.assertIn('if (delta > 0 && root.settingsNeeded) { var first = list.items.indexOf(firstUseButton.visible && firstUseButton.enabled ? firstUseButton : firstSearchButton)', QML)

    def test_sliders_save_once_the_keys_rest(self):
        block = QML[QML.index('component SliderBlock: Column {'):]
        self.assertIn('Timer { id: keyed; interval: 600; onTriggered: sliderStop.save(sliderStop.keyValue) }', block)
        self.assertIn('slider.dragging || keyed.running ? slider.liveValue : block.value', block)
        self.assertIn('slider.liveValue = Nav.nudge(slider.liveValue, block.minimum, Math.min(block.maximum, block.ceiling), block.step, delta, big); '
                      'sliderStop.keyValue = slider.liveValue; keyed.restart()', block)

    def test_keys_still_waiting_never_save_a_drag(self):
        # Codex on 2.0, F-007: the keys' save, 600 ms after the last press, took whatever the slider showed and went
        # through the pointer's release. A drag begun in that time was saved in its middle, before the button was
        # let go, and stayed saved when Escape then ended the drag. The keys now keep their own value and save it
        # themselves; a drag that begins while they wait saves it at once, and the drag is the pointer's alone.
        block = QML[QML.index('component SliderBlock: Column {'):]
        self.assertIn('property real keyValue: 0', block)
        self.assertIn('function save(v) {\n        if (block.pick) block.pick(Nav.kept(v, block.step, block.ceiling))\n', block)
        self.assertIn('function keysDone() { if (!keyed.running) return; keyed.stop(); sliderStop.save(sliderStop.keyValue) }', block)
        self.assertIn('onDraggingChanged: { root.sliderHeld = slider.dragging; if (slider.dragging) { sliderStop.lost = false; sliderStop.keysDone() } }', block)
        self.assertIn('onReleased: function(v) { if (sliderStop.lost) { sliderStop.lost = false; return } sliderStop.save(v) }', block)
        self.assertNotIn('slider.released(', block)  # nothing but the pointer lets the slider go

    def test_the_field_hands_the_keys_on(self):
        field = next(o for o in self.OBJECTS if o['type'] == 'TextField')
        self.assertIn('onActiveFocusChanged: if (activeFocus) { root.navOn = true; root.navItem = locationField }', self.own(field))
        self.assertIn('Keys.onTabPressed: root.navDo("next", false)', self.own(field))
        self.assertIn('Keys.onBacktabPressed: root.navDo("previous", false)', self.own(field))
        self.assertIn('if (item === locationField) { if (!locationField.activeFocus) locationField.forceActiveFocus() }\n'
                      '    else if (!keyCatcher.activeFocus) keyCatcher.forceActiveFocus()', QML)

    def test_a_script_can_press_keys_and_read_the_cursor(self):
        # For checks on the desktop without a screenshot: `omarchy-shell sunshift key tab`, and state() says where.
        self.assertIn('function key(name: string): string {', QML)
        self.assertIn('cursor: root.navOn && root.navItem ? String(root.navItem.navName) : ""', QML)
        self.assertIn('omarchy-shell sunshift key', README)


class Text(unittest.TestCase):
    node = Functions.node

    def block(self, key):
        # Each block up to the closing brace at its own indentation (the settings fold moved them in, IMP-08).
        return next(b for _, b in re.findall(r'\n( +)SliderBlock \{(.*?)\n\1\}', QML, re.S) if f'key: "{key}"' in b)

    def number(self, key, name):
        return int(re.search(rf'{name}: (\d+)', self.block(key))[1])

    def test_fade_slider_matches_readme_and_program(self):
        self.assertIn('(5 to 180 minutes)', README)
        self.assertEqual((self.number('transition', 'minimum'), self.number('transition', 'maximum'), self.number('transition', 'step')), (5, 180, 5))

    def test_every_slider_ends_where_the_program_does(self):
        # wartbarkeit-3: the sliders' limits are written into the panel by hand. A limit that drifts offers a value
        # the program refuses, or locks one it takes; the daytime slider had no test at all. Each limit is tried on
        # the program itself: it takes the slider's lowest and highest value and refuses the next number beyond.
        import sunshift
        # What else must hold for a limit to be reached: the evening colour is never above the day's.
        room = dict(day=dict(night=1000), night=dict(day=6500))

        def taken(key, value):
            try:
                return sunshift.validate(room.get(key, {}) | {key: value})[key] == value
            except ValueError:
                return False
        for key in ('day', 'night', 'transition', 'brightness', 'bedtime_brightness'):
            with self.subTest(key=key):
                low, high = self.number(key, 'minimum'), self.number(key, 'maximum')
                self.assertEqual([taken(key, value) for value in (low - 1, low, high, high + 1)], [False, True, True, False])
        # The late colour's highest value is the evening colour, so only its lowest is a number in the panel.
        low = self.number('bedtime_night', 'minimum')
        self.assertEqual([taken('bedtime_night', low - 1), taken('bedtime_night', low)], [False, True])

    def test_the_late_fade_is_named_as_long_as_it_is(self):
        # wartbarkeit-3: the half hour of the late fade is a constant of the program; the panel names it in two
        # places, and so do the German words and the details.
        import sunshift
        fade = sunshift.BEDTIME_FADE // 60
        self.assertEqual(sunshift.BEDTIME_FADE, fade * 60)
        self.assertEqual(re.findall(r'root\.tr\("then %1 min to the late colour", (\d+)\)', QML), [str(fade)])
        note = re.findall(r'"From the bedtime the screen fades over (\d+) minutes to the late colour and brightness, until the morning fade\."', QML)
        self.assertEqual(note, [str(fade)])
        german = json.loads((ROOT / 'i18n/de.json').read_text())
        key = f'From the bedtime the screen fades over {fade} minutes to the late colour and brightness, until the morning fade.'
        self.assertIn(f'in {fade} Minuten', german[key])
        self.assertIn(f'from that time the screen fades over {fade} minutes', ' '.join((ROOT / 'docs/DETAILS.md').read_text().split()))

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_a_damaged_status_shows_nothing_in_the_panel(self):
        # The bar and the panel read one file by one rule: a value out of bounds is no status, in both.
        body = QML[QML.index('  function readStatus(text) {'):QML.index('  property string lastStatus: ""')]
        script = library('PanelRules.js', 'Rules') + library('ServiceLogic.js', 'Logic') + \
            'const root = { svc: null, statusKey: () => "", refresh() {} }\n' + body + '''
const good = { temperature: 2300, brightness: 90, paused: true, updated: Date.now() / 1000 }
console.log(JSON.stringify([{}, { temperature: 1e40 }, { brightness: -5 }, { preview: { until: 5 } }].map(bad => {
  readStatus(JSON.stringify({ ...good, ...bad })); return [root.barTemperature, root.barPaused, root.barError !== ""] })))
'''
        nothing = [0, False, True]
        self.assertEqual(run_node(script), [[2300, True, False], nothing, nothing, nothing])

    def test_the_panel_calls_a_status_old_when_the_bar_does(self):
        # wartbarkeit-3: the 12 seconds after which a status is too old stood in the panel a second time, where no
        # test saw a change. The panel takes the bar's number (ServiceLogic.js, bound by test_service); what else
        # it asks stays its own, since it reads "stopped" apart from "fresh".
        read = QML[QML.index('  function readStatus(text) {'):QML.index('root.stopped = bar.stopped')]
        self.assertIn('Rules.isFresh(s, !!root.svc && root.svc.daemonRunning === true, Date.now() / 1000, Logic.STALE_AFTER)', read)
        self.assertIsNone(re.search(r'<= \d', read))
        logic = (ROOT / 'ServiceLogic.js').read_text()
        self.assertIn('<= STALE_AFTER)', logic)
        # And the program's `status` goes by the same number of seconds.
        import sunshift
        from unittest import mock
        stale = int(re.search(r'^var STALE_AFTER = (\d+)\b', logic, re.M)[1])
        said = []
        for age in (stale, stale + 1):
            with mock.patch.object(sunshift, 'read_json', return_value=dict(updated=1000.)), \
                 mock.patch.object(sunshift, 'daemon_runs', return_value=False), \
                 mock.patch.object(sunshift.time, 'time', return_value=1000. + age):
                said.append(sunshift.snapshot().get('error'))
        self.assertEqual(said, [None, sunshift.NOT_RUNNING])

    def test_the_colour_sliders_reach_hyprsunsets_lowest(self):
        # hyprsunset 0.4.0 takes 1000 to 20000 K; the evening and hold sliders and the curve go down to 1000 K.
        import sunshift
        self.assertEqual((self.number('night', 'minimum'), self.number('night', 'maximum')), (sunshift.HOLD['minimum'], 6500))
        self.assertIn('Rules.holdRange(root.info)', QML)
        self.assertEqual(self.node('console.log(JSON.stringify(Rules.holdRange({})))'), dict(sunshift.HOLD))
        self.assertIn('function y(kelvin) { return bottom - (kelvin - 1000) / 5500 * (bottom - top) }', QML)

    def test_a_slider_never_offers_more_than_counts(self):
        # Codex on 2.0, F-008: with an evening colour of 1000 K the late colour's slider still went to 1100 K (it needs
        # some length), previewed that, and fell back to 1000 K. What counts ends at the slider's ceiling: shown,
        # previewed and saved; with nothing to choose the slider rests.
        block = QML[QML.index('component SliderBlock: Column {'):]
        for line in ('property real ceiling: maximum',
                     'enabled: Rules.sliderEnabled(root.loaded, block.ceiling, block.minimum)',
                     'readonly property real now: Nav.kept(slider.dragging || keyed.running ? slider.liveValue : block.value, block.step, block.ceiling)',
                     'if (block.preview) root.previewColour(Nav.kept(slider.liveValue, block.step, block.ceiling))',
                     'onMoved: function(v) { if (block.preview) root.previewColour(Nav.kept(v, block.step, block.ceiling)) }',
                     'if (block.pick) block.pick(Nav.kept(v, block.step, block.ceiling))',
                     'onReleased: function(v) { if (sliderStop.lost) { sliderStop.lost = false; return } sliderStop.save(v) }',
                     'changes[block.key] = Nav.kept(v, block.step, block.ceiling)'):
            self.assertIn(line, block)
        self.assertNotIn('Math.round(v / block.step) * block.step', block)
        self.assertEqual(Keyboard.node(Keyboard, '[N.kept(1100, 100, 1000), N.kept(1000, 100, 1000), N.kept(1040, 100, 1000), '
                                                 'N.kept(2740, 100, 4000), N.kept(4000, 100, 4000), N.kept(62, 5, 180)]'),
                         [1000, 1000, 1000, 2700, 4000, 60])

    def test_bedtime_has_a_block_of_its_own_in_the_settings(self):
        # The late stage: on and off, its start in 15-minute steps, its colour (never cooler than the evening's, with a
        # preview) and its brightness; every control a stop of the keyboard (KeyboardInPanel checks them all).
        settings = QML[QML.index('id: settingsBlock'):]
        block = settings[settings.index('id: bedtimeBlock'):settings.index('// ---------- Screens ----------')]
        for line in ('root.change({ bedtime: false }, root.tr("Bedtime off"))', 'root.change({ bedtime: true }, root.tr("Bedtime on"))',
                     'root.change({ bedtime_start: root.shiftTime(root.cfg.bedtime_start, delta) }, root.tr("Bedtime saved"))',
                     'key: "bedtime_night"', 'preview: true', 'maximum: Rules.bedtimeColour(root.cfg).maximum',
                     'ceiling: Rules.bedtimeColour(root.cfg).ceiling',
                     'value: Rules.bedtimeColour(root.cfg).value',
                     'key: "bedtime_brightness"', 'visible: bedtimeBlock.on'):
            self.assertIn(line, block)
        self.assertEqual((self.number('bedtime_brightness', 'minimum'), self.number('bedtime_brightness', 'maximum'),
                          self.number('bedtime_brightness', 'step')), (40, 100, 5))
        self.assertEqual(self.number('bedtime_night', 'minimum'), 1000)
        # The bar's tooltip names the stage while it is on.
        self.assertIn('root.barLate = bar.late', QML)
        self.assertEqual(self.node('console.log(JSON.stringify([[{ late: true }, true], [{ late: true }, false], [{ late: "yes" }, true], [{}, true]].map(a => Rules.barFacts(a[0], a[1], "").late)))'),
                         [True, False, False, False])
        self.assertIn('root.phaseName(root.barLate ? "late" : root.barPhase)', QML)
        self.assertIn('late: root.tr("bedtime")', QML)

    def test_brightness_slider(self):
        self.assertEqual((self.number('brightness', 'minimum'), self.number('brightness', 'maximum')), (40, 100))

    def test_search_state_is_reset_when_the_command_cannot_start(self):
        search = re.search(r'id: searchProc(.*?)\n  \}\n', QML, re.S)[1]
        self.assertRegex(search, r'onRunningChanged:.*root\.searching = false')

    def test_wifi_lookup_ends_with_its_own_command(self):
        self.assertNotRegex(QML, r'onRunningChanged: if \(!running\) \{ root\.locating = false')
        self.assertIn('actionProc.locates', QML)

    def test_now_marker_stays_on_the_curve(self):
        self.assertIn('var now = Rules.nowMinute(root.info)', QML)

    def test_the_open_panel_reads_its_data_seldom_but_follows_the_status(self):
        # IMP-03: `sunshift panel` every 3 s cost most of a second of processor time each; the status file
        # (every 2 s) now says when something the panel shows has changed.
        self.assertIn('Timer { interval: 30000; running: root.opened; repeat: true; onTriggered: root.readTick() }', QML)
        self.assertNotIn('Timer { interval: 3000; running: root.opened', QML)
        self.assertIn('var again = Rules.readsAgain(seen, root.lastStatus, root.opened)\n    root.lastStatus = seen\n    if (again) root.refresh()', QML)

    def test_the_shown_temperature_is_the_freshest(self):
        self.assertIn('readonly property int temperature: Rules.shownTemperature(barTemperature, info)', QML)

    def test_the_curve_takes_any_number_of_points(self):
        self.assertIn('var step = 1440 / (pts.length - 1)', QML)
        self.assertNotIn('/ 15', QML)

    def test_the_repository_is_an_omarchy_plugin(self):
        # `omarchy plugin add` takes the whole repository, under a name of its own (account.name, as the marketplace
        # asks): the panel and the service that runs Sunshift's program, in place of Omarchy's own night light.
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        self.assertEqual(manifest['id'], 'passport0819.sunshift')
        self.assertEqual(manifest['version'], (ROOT / 'share/VERSION').read_text().strip())
        self.assertEqual(manifest['kinds'], ['service', 'bar-widget'])
        self.assertEqual(manifest['entryPoints'], dict(service='Service.qml', barWidget='Panel.qml'))
        self.assertEqual(manifest['omarchy'], dict(clonedFrom='omarchy.nightlight'))
        # What the marketplace asks for (gate N9).
        self.assertEqual([manifest['license'], manifest['repository'], manifest['barWidget']['category']],
                         ['MIT', 'https://github.com/passport0819/sunshift', 'Appearance'])
        self.assertEqual(sorted(p.name for p in ROOT.rglob('*.qml') if '.git' not in p.parts and 'tests' not in p.parts),
                         ['BedtimeBlock.qml', 'Hero.qml', 'LocationBlock.qml', 'Note.qml', 'Panel.qml', 'PanelButton.qml', 'PauseBlock.qml',
                          'ScheduleBlock.qml', 'ScreensBlock.qml', 'SectionHead.qml', 'Service.qml', 'SliderBlock.qml', 'Strings.qml', 'TimeRow.qml',
                          'WifiBlock.qml'])
        if shutil.which('omarchy-plugin-validate'):
            done = subprocess.run(['omarchy-plugin-validate', str(ROOT)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_nothing_is_installed_outside_the_plugin(self):
        # 2.0: no installer, no systemd service, no command in ~/.local/bin; the panel runs the program in its folder.
        for gone in ('install.sh', 'uninstall.sh', 'installer', 'systemd', 'bin'):
            self.assertFalse((ROOT / gone).exists(), gone)
        self.assertNotIn('.local/bin', QML)
        self.assertNotIn('root.bin', QML)
        self.assertIn('readonly property var cmd: ["/usr/bin/python3", "-P", root.here + "share/run.py"]', QML)
        service = (ROOT / 'Service.qml').read_text()
        self.assertIn('readonly property var program: ["/usr/bin/python3", "-P", root.here + "share/run.py"]', service)
        for text in (QML, service, program_text(), (ROOT / 'share/keys.py').read_text()):
            self.assertNotIn('systemctl', text)

    def test_finish_the_update_is_offered_by_the_service(self):
        # After an update from 1.9.x the service says what is left; the panel only shows it and passes the click on,
        # so the update goes on when the bar reloads the panel.
        self.assertIn('readonly property string setup: !root.svc ? (root.svcWaited ? "restart" : "") : String(root.svc.update || "")', QML)
        self.assertIn('visible: root.setup !== ""', QML)
        self.assertIn('text: root.setup === "failed" ? root.tr("Try again") : root.setup === "takeover" ? '
                      'root.tr("Let Sunshift take over") : root.tr("Finish the update")', QML)
        self.assertIn('onClicked: if (root.svc) root.svc.finishUpdate()', QML)
        self.assertIn('root.readTick(); root.checkSetup();', function('panelOpened'))
        self.assertIn('function checkSetup() { if (root.svc) root.svc.recheck() }', QML)
        script = function('setupText') + '\nconst root = { svc: { updateError: "The bar did not answer." } }\n' \
                 'console.log(JSON.stringify(["legacy", "takeover", "failed", "finishing", "restart", ""].map(setupText)))'
        texts = Functions.node(self, script)
        self.assertIn('Finish the update takes them away', texts[0])
        self.assertIn('your Sunshift settings stay', texts[0])
        # A first install without 1.9 lands in "takeover" too: no word of an update, but the key it is about.
        self.assertEqual(texts[1], "Omarchy's own night light still answers the night-light key (Super + Alt + N). "
                                   'Sunshift can take it over.')
        self.assertNotIn('update', texts[1])
        self.assertEqual(texts[2], 'The update did not finish: The bar did not answer.')
        # The button restarts the bar; the command stays named for when the button does nothing.
        self.assertEqual(texts[4:], ['Sunshift was updated. Restart the bar to finish loading it. If the button does '
                                     'nothing, run: omarchy restart shell', ''])

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_a_new_version_in_the_plugin_folder_is_named_in_the_panel(self):
        # L07: the service names the version that lies in the plugin folder but is not the one this bar loaded; the
        # panel says so, with both versions, and offers the same restart button as for a missing service.
        script = function('setupText') + '\nconst root = { svc: { newVersion: "2.2.0", loadedVersion: "2.1.0" } }\n' \
                 'console.log(JSON.stringify(setupText("restart")))'
        text = Functions.node(self, script)
        self.assertEqual(text, 'Sunshift 2.2.0 is installed, but this bar still runs 2.1.0. Restart the bar to load it. '
                               'If the button does nothing, run: omarchy restart shell')

    def test_restart_the_bar_is_a_button(self):
        # Without it, a newer panel than the running bar asked for a terminal. The bar ends on the click, and with it
        # this panel, so the command runs detached and outlives it.
        block = re.search(r'id: restartButton(.*?)\n {12}\}', QML, re.S)[1]
        self.assertIn('visible: root.setup === "restart"', block)
        self.assertIn('text: root.tr("Restart the bar")', block)
        self.assertIn('onClicked: Quickshell.execDetached(["omarchy", "restart", "shell"])', block)
        self.assertIn('tooltipText: root.tr("Runs omarchy restart shell")', block)
        # Inside the setup block, beside the update's own button.
        self.assertLess(QML.index('id: restartButton') - QML.index('onClicked: if (root.svc) root.svc.finishUpdate()'), 1200)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_the_setup_block_shows_one_button_per_state(self):
        # Review of U13: the check above that the restart button stands apart was always true. The buttons' own
        # visible: and text: expressions, run for each state: which buttons show and what they say.
        setup = QML[QML.index('// ---------- Finish the update'):QML.index('// ---------- What the update noted')]
        buttons = [b for b in re.findall(r'PanelButton \{(.*?)\n {12}\}', setup, re.S)]
        # The list of what the update will change has its own button, shown by canPreview and tested on its own
        # (test_the_panel_shows_what_the_update_will_change_before_the_click).
        self.assertEqual(len([b for b in buttons if 'visible: root.canPreview' in b]), 1)
        buttons = [b for b in buttons if 'visible: root.canPreview' not in b]
        self.assertEqual(len(buttons), 2)
        exprs = [(re.search(r'\n\s*visible: (.*)', b)[1], re.search(r'\n\s*text: (.*)', b)[1]) for b in buttons]
        script = 'const root = {}\nconst seen = {}\n' \
                 'for (const state of ["legacy", "takeover", "failed", "finishing", "restart"]) { root.setup = state; ' \
                 'seen[state] = [' + ', '.join(f'({v}) ? ({t}) : null' for v, t in exprs) + '].filter(x => x !== null) }\n' \
                 'console.log(JSON.stringify(seen))'
        self.assertEqual(Functions.node(self, script), {
            'legacy': ['Finish the update'], 'takeover': ['Let Sunshift take over'], 'failed': ['Try again'],
            'finishing': [], 'restart': ['Restart the bar']})
        # The errors of finish-update.sh are shown in "failed", under "Try again": they ask to try again, and name
        # no button the panel does not show then.
        script = (ROOT / 'migration/finish-update.sh').read_text()
        errors = re.findall(r'(?:echo "Error: |stop_here ")(.*)', script)
        self.assertNotIn('Finish the update again', ' '.join(errors))
        self.assertEqual([e for e in errors if 'again' in e and 'try again' not in e.lower() and 'did not start again' not in e], [])

    def test_the_service_of_1_9_is_left_alone_until_the_update_is_finished(self):
        # It would not hear Quit, and Start would put a second Sunshift beside it.
        self.assertIn('readonly property bool oldService: !!root.svc && String(root.svc.check || "") === "service"', QML)
        self.assertIn('visible: !root.stopped && !root.oldService', QML)

    def test_the_shortcuts_have_a_button_in_the_settings(self):
        block = re.search(r'id: keysButton(.*?)\n {12}\}', QML, re.S)[1]
        self.assertIn('text: root.info.shortcuts ? root.tr("Remove Super + brightness keys") : root.tr("Add Super + brightness keys")', block)
        self.assertIn('onClicked: root.run(["keys", root.info.shortcuts ? "remove" : "add"], "")', block)
        # Inside the folded settings, after the brightness slider.
        settings = QML[QML.index('// ---------- Colors and fade ----------'):QML.index('// ---------- Location ----------')]
        self.assertIn('id: keysButton', settings)

    def test_omarchys_night_light_icon_has_a_button_in_the_settings(self):
        # Sunshift changes the bar only on this click, and offers it only when the bar has indicators.
        block = re.search(r'id: indicatorButton(.*?)\n {12}\}', QML, re.S)[1]
        self.assertIn('visible: root.indicatorState === "shown" || root.indicatorState === "hidden"', block)
        self.assertIn('text: root.indicatorState === "hidden" ? root.tr("Show Omarchy\'s night-light icon") : root.tr("Hide Omarchy\'s night-light icon")', block)
        self.assertIn('onClicked: root.run(["indicator", root.indicatorState === "hidden" ? "show" : "hide"], "")', block)
        self.assertIn('tooltipText: ', block)
        self.assertIn('readonly property string indicatorState: String(root.info.indicator || "absent")', QML)
        # Below the keys button, with its own note, inside the folded settings.
        settings = QML[QML.index('// ---------- Colors and fade ----------'):QML.index('// ---------- Location ----------')]
        self.assertLess(settings.index('id: keysButton'), settings.index('id: indicatorButton'))
        self.assertRegex(settings, r'(?s)id: indicatorButton.*?\n {12}\}\s*Note \{\s*visible: root\.hints && indicatorButton\.visible\s*brief: ')
        # A keyboard stop like every button: a PanelButton, which is one.
        button = next(o for o in KeyboardInPanel.OBJECTS if 'id: indicatorButton' in KeyboardInPanel.own(KeyboardInPanel, o))
        self.assertEqual(button['type'], 'PanelButton')

    def test_a_slider_drag_keeps_the_list_still(self):
        # Seen on the desktop: a drag that strayed up or down let the list take the pointer, Omarchy's slider never
        # heard its release, and the knob followed the pointer until the next click. Every slider says when it is
        # dragged, and the list does not scroll meanwhile.
        sliders = [o for o in KeyboardInPanel.OBJECTS if o['type'] == 'PanelSlider']
        self.assertGreater(len(sliders), 0)
        for o in sliders:
            body = KeyboardInPanel.own(KeyboardInPanel, o)
            self.assertIn('onDraggingChanged: { root.sliderHeld = slider.dragging; if (slider.dragging) { sliderStop.lost = false; sliderStop.keysDone() } }', body)
            self.assertIn('Component.onDestruction: if (slider.dragging) root.sliderHeld = false', body)
        self.assertIn('property bool sliderHeld: false', QML)
        binding = re.search(r'Binding \{\s*target: scrollArea\.contentItem\s*property: "interactive"\s*value: ([^\n]*)', QML)
        self.assertEqual(binding[1], 'panelColumn.implicitHeight > scrollArea.height && !root.sliderHeld')
        # A pointer lost another way ends the drag without saving: when the list moves, and when the panel closes.
        block = QML[QML.index('component SliderBlock: Column {'):]
        self.assertIn('function letGo() { if (!slider.dragging) return; sliderStop.lost = true; slider.dragging = false; slider.liveValue = slider.value;', block)
        # The button's release after a lost drag saves nothing; the keys' save still saves (it does not pass the mark).
        self.assertIn('onReleased: function(v) { if (sliderStop.lost) { sliderStop.lost = false; return } sliderStop.save(v) }', block)
        self.assertIn('Timer { id: keyed; interval: 600; onTriggered: sliderStop.save(sliderStop.keyValue) }', block)
        self.assertIn('function onMovingChanged() { if (scrollArea.contentItem.moving) sliderStop.letGo() }', block)
        self.assertIn('function onOpenedChanged() { if (!root.opened) sliderStop.letGo() }', block)
        self.assertNotIn('released', block[block.index('function letGo()'):block.index('function letGo()') + 120])

    def test_screens_have_a_part_in_the_settings(self):
        # N4: each screen follows the schedule or stays neutral; offered only with python-pywayland, else one line
        # names the package, also with the hints hidden.
        settings = QML[QML.index('id: settingsBlock'):]
        block = settings[settings.index('// ---------- Screens ----------'):settings.index('// ---------- Location ----------')]
        self.assertIn('model: root.screensInfo.available ? root.screensInfo.list : []', block)
        self.assertIn('text: root.screenButton(screenRow.modelData, root.screensInfo.active)', block)
        self.assertIn('onClicked: root.run(["screen", screenRow.modelData.name, screenRow.modelData.neutral ? "follow" : "neutral"], "")', block)
        self.assertIn('visible: !root.screensInfo.available || !!root.screensInfo.error', block)
        self.assertIn('text: root.screensInfo.error || root.screensInfo.hint || ""', block)
        self.assertIn('readonly property var screensInfo: info.screens || ({ available: false, hint: "", list: [], active: false, error: null })', QML)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_screens_are_named_and_summed_up(self):
        script = function('screenLabel') + '\n' + function('screensValue') + '\nconsole.log(JSON.stringify([' \
            'screenLabel({name: "DP-1", description: "Dell U2720Q", connected: true}), ' \
            'screenLabel({name: "HDMI-A-1", description: "", connected: false}), ' \
            'screensValue({available: false, list: []}), ' \
            'screensValue({available: true, list: [{neutral: false, connected: true}]}), ' \
            'screensValue({available: true, list: [{neutral: true, connected: false}]}), ' \
            'screensValue({available: true, active: true, list: [{neutral: true, connected: true}]}), ' \
            'screensValue({available: true, error: "broke", list: [{neutral: true, connected: true}]})]))'
        script = WORDS + 'const root = { ...WORDS }\n' + script
        out = json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out, ['DP-1 · Dell U2720Q', 'HDMI-A-1 · not connected', 'ALL ALIKE', 'ALL ALIKE', 'ALL ALIKE',
                               'EACH ON ITS OWN', 'ALL ALIKE · SEE BELOW'])

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_each_screen_shows_the_colour_the_service_says_it_gets(self):
        # FEAT-002: the panel words state and kelvin that panel_data delivers; it works nothing out itself.
        script = WORDS + 'const root = { ...WORDS }\n' + function('screenColour') + """
const states = [{state: "follows", kelvin: 3800}, {state: "neutral", kelvin: null}, {state: "waiting", kelvin: 3800},
                {state: "failed", kelvin: 3800}, {state: "away", kelvin: null}, {state: "follows", kelvin: null},
                {state: "waiting", kelvin: null}, {state: "failed", kelvin: null}]
console.log(JSON.stringify(states.map(screenColour)))"""
        out = json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out, ['3800 K now', 'Neutral · left out', '3800 K · not neutral yet', 'Not neutral, gets 3800 K', '', '',
                               'Not neutral yet', 'Not neutral, no colour sent yet'])

    def test_the_screens_list_shows_the_colour_of_each_screen(self):
        settings = QML[QML.index('id: settingsBlock'):]
        block = settings[settings.index('// ---------- Screens ----------'):settings.index('// ---------- Location ----------')]
        self.assertIn('text: root.screenColour(screenRow.modelData)', block)
        self.assertIn('font.bold: screenRow.modelData.state === "failed"', block)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_the_screens_part_tells_the_choice_from_what_is_in_effect(self):
        # Astra's probe I3 (release audit 14.12., A07): one screen chosen to stay neutral, through the helper's start,
        # its running, its failure, its next start and the fall back to shared colours.
        script = WORDS + 'const root = { ...WORDS }\n' + function('screensValue') + '\n' + function('screenButton') + \
            '\nroot.screensValue = screensValue\n' + """
const list = [{name: "DP-1", neutral: true, connected: true}, {name: "HDMI-A-1", neutral: false, connected: true},
              {name: "DP-2", neutral: true, connected: false}]
const states = [{active: false, error: null}, {active: true, error: null}, {active: false, error: null},
                {active: true, error: null}, {active: false, error: "the helper ended"}]
console.log(JSON.stringify(states.map(s => [screensValue({available: true, list: list, ...s}),
                                            list.map(x => screenButton(x, s.active))])))"""
        out = json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)
        waiting = ['Neutral · not yet', 'Follows schedule', 'Stays neutral']
        running = ['Stays neutral', 'Follows schedule', 'Stays neutral']
        self.assertEqual(out, [['ALL ALIKE FOR NOW', waiting], ['EACH ON ITS OWN', running], ['ALL ALIKE FOR NOW', waiting],
                               ['EACH ON ITS OWN', running], ['ALL ALIKE · SEE BELOW', waiting]])

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_a_change_of_the_helper_reads_the_open_panel_again(self):
        script = function('statusKey') + """
const a = {paused: false, phase: "day", updated: 1, each_screen: false}
const keys = [a, {...a, each_screen: true}, {...a, screens_error: "the helper ended"}].map(s => statusKey(s, true))
console.log(JSON.stringify(new Set(keys).size))"""
        self.assertEqual(self.node(script), 3)

    def test_default_place_in_the_bar(self):
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        # Beside the clock. Omarchy 4.5 puts "center" there too, and the marketplace's check asks to name it
        # (bar-widget-center-section-note); it accepts centerEnd since its 4.5 rules. The setup leaves an icon
        # that is already in the bar.
        self.assertEqual(manifest['barWidget']['defaultSection'], 'centerEnd')

    def head_value(self):
        # The state text of SectionHead, the head of PAUSE, PROFILE and SCHEDULE.
        return re.search(r'component SectionHead:.*?id: headValue(.*?)\n    \}', QML, re.S)[1]

    def test_long_app_names_are_cut(self):
        self.assertIn(HEAD_TITLE, QML)
        block = self.head_value()
        self.assertIn('elide: Text.ElideRight', block)
        self.assertIn('anchors.left: headTitle.right', block)

    def test_long_place_names_are_cut(self):
        # A long place name must not run into the SCHEDULE header (F-005).
        self.assertRegex(QML, r'SectionHead \{\s*title: root\.tr\("SCHEDULE"\)')
        block = self.head_value()
        for line in ('elide: Text.ElideRight', 'anchors.left: headTitle.right', 'horizontalAlignment: Text.AlignRight'):
            self.assertIn(line, block)

    def test_a_wrapped_detail_line_does_not_start_with_the_dot(self):
        # The parts are joined by " · ". Wrapped at that space, the second line began with the dot ("· no offset").
        # The dot holds on to the word before it, so the break comes after it.
        self.assertIn('text: root.holdDots(timeRow.detail)', QML)
        script = f'{function("holdDots")}\nconsole.log(JSON.stringify(holdDots("from dawn 07:26 · sunrise 08:08 · no offset")))'
        self.assertEqual(Functions.node(self, script), 'from dawn 07:26\u00a0· sunrise 08:08\u00a0· no offset')

    def test_sun_time_detail_wraps(self):
        # The dim line under "Day starts" / "Evening starts" ends with the offset ("30 min later"): it wraps
        # instead of being cut, so the offset stays readable (UX C5), and the row grows with the label column.
        row = re.search(r'component TimeRow:.*?\n  \}', QML, re.S)[0]
        detail = re.search(r'Text \{\s*visible: timeRow\.detail !== ""(.*?)\n      \}', row, re.S)[1]
        self.assertIn('wrapMode: Text.WordWrap', detail)
        self.assertNotIn('elide:', detail)
        self.assertIn('width: parent.width', detail)
        self.assertIn('implicitHeight: Math.max(timeLabels.implicitHeight, upButton.implicitHeight)', row)

    def test_privacy_note_names_the_country_code(self):
        # Postal codes are searched within the time zone's country, and the note must say so (F-003).
        self.assertNotIn('Only the typed text is sent', QML)
        self.assertIn('country code', QML)
        self.assertIn('country code', README)

    def test_queue_goes_on_when_the_process_ends_after_its_message(self):
        # Output, error and exit code can all be in before `running` turns false: next() then found the process
        # still running and nothing called it again (Antigravity F-002).
        block = re.search(r'id: actionProc(.*?)\n  \}\n', QML, re.S)[1]
        self.assertRegex(block, r'onRunningChanged: if \(!running\) \{ if \(actionProc\.parts\.done\) root\.next\(\); else settleTimer\.restart\(\) \}')

    def test_search_text_cannot_be_read_as_an_option(self):
        # A text starting with "-" must reach `locate` as text (Antigravity F-005).
        self.assertIn('root.launch(liveProc, Rules.liveArgs(query))', QML)
        self.assertEqual(self.node('console.log(JSON.stringify(Rules.liveArgs("--help")))'), ['locate', '--live', '--offline', '--', '--help'])
        self.assertEqual(self.node('console.log(JSON.stringify([Rules.searchArgs("-x", false, false), Rules.searchArgs(undefined, true, true)]))'),
                         [['locate', '--offline', '--', '-x'], ['locate', '--online', '--', '']])

    def test_what_a_person_typed_or_chose_goes_in_over_stdin(self):
        # network-1: the place looked for and the home coordinates stood in the arguments, which every account on the
        # computer can read while the process runs.
        script = LOGIC + function('launch') + """
const started = []
function proc() { return { stdinEnabled: false, input: "old", set running(v) { started.push([this.command, this.input, this.stdinEnabled, v]) } } }
const root = { cmd: ["py", "run.py"] }, used = proc()
launch(used, Rules.liveArgs("Bern"))
used.stdinEnabled = false  // closed once the text was written
launch(used, Rules.searchArgs("Example Street 12", true, false))
used.stdinEnabled = false
launch(used, ["pause"])
console.log(JSON.stringify(started))
"""
        self.assertEqual(self.node(script), [[['py', 'run.py', 'locate', '--live', '--offline', '--stdin'], 'Bern', True, True],
                                             [['py', 'run.py', 'locate', '--online', '--no-osm', '--stdin'], 'Example Street 12', True, True],
                                             [['py', 'run.py', 'pause'], '', True, True]])
        # The text goes in once for each start, and the end of the input right after it.
        self.assertIn('property string input: ""\n    stdinEnabled: true\n    onStarted: { write(input); stdinEnabled = false }\n', QML)
        self.assertEqual(len(re.findall(r'\bwrite\(', QML)), 1)
        for name in ('actionProc', 'searchProc', 'liveProc'):
            self.assertRegex(QML, rf'\n  InputProcess \{{\n    id: {name}\n')
            self.assertNotIn(f'{name}.command', QML)
            self.assertNotIn(f'{name}.running = true', QML)

    def test_start_button_also_for_a_service_that_is_not_running(self):
        # A dead service leaves status.json without "stopped": the panel still offers the start (Antigravity F-013).
        self.assertIn('readonly property bool canStart: Rules.canStart(root.stopped, root.barError, Logic.NOT_RUNNING, !!root.svc, root.oldService)', QML)
        block = re.search(r'PanelButton \{\s*visible: root\.canStart(.*?)\n {12}\}', QML, re.S)[1]
        self.assertIn('onClicked: root.start()', block)

    def test_buttons_wait_for_the_first_load(self):
        # Before the first answer cfg is empty: a click would save 00:15 or a default as the user's setting (F-006, F-020).
        self.assertEqual(QML.count('Rules.offsetMayMove(root.loaded, root.solar'), 4)
        self.assertRegex(QML, re.compile(r'component SliderBlock: Column \{.*?enabled: Rules\.sliderEnabled\(root\.loaded', re.S))
        self.assertRegex(QML, r'function change\(changes, okText, locates\) \{\s*if \(!root\.loaded\) return')

    def test_a_closed_location_search_says_nothing_later(self):
        # Closing the search aborts the command, and an answer that still comes in is dropped (Antigravity F-020).
        self.assertIn('searchProc.running = false', QML.split('onEditingLocationChanged:')[1].split('\n')[0])
        search = re.search(r'id: searchProc(.*?)\n  \}\n', QML, re.S)[1]
        self.assertRegex(search, r'onStreamFinished: \{\s*root\.searching = false\s*searchLimit\.stop\(\)\s*if \(searchProc\.seq !== root\.searchSeq\) return')
        # Closed and opened again at once: the aborted command's empty answer belongs to the search before, and is
        # not "Location search failed." (Antigravity F-004, 29.11.). Each search and each closing counts on.
        self.assertIn('root.searchSeq++', QML.split('onEditingLocationChanged:')[1].split('\n')[0])
        self.assertRegex(QML, r'(?s)function search\(text, online\) \{.*?searchProc\.seq = \+\+root\.searchSeq\s*root\.launch\(searchProc, ')

    def test_a_slow_search_does_not_cover_newer_typing(self):
        # 1.7.3: typing while an Enter search runs makes its answer stale: drop it, suggest for the new text instead.
        search = re.search(r'id: searchProc(.*?)\n  \}\n', QML, re.S)[1]
        self.assertRegex(search, r'(?s)if \(root\.live \|\| searchProc\.query !== root\.clean\(locationField\.text\)\) \{ if \(root\.searchSaid\(\)\) root\.note = ""; liveTimer\.restart\(\); return \}.*root\.results = ')

    def test_results_for_older_text_cannot_be_chosen(self):
        # F-007: typing on left the results of the text before clickable until the new answer came.
        typed = re.search(r'function typed\(\) \{(.*?)\n  \}', QML, re.S)[1]
        self.assertIn('root.results = []', typed)
        self.assertLess(typed.index('root.results = []'), typed.index('liveTimer.restart()'))
        self.assertIn('if (root.live && d && root.liveQuery === root.clean(locationField.text)) root.liveSaid(d)', QML)

    def test_opening_the_search_prepares_the_place_list(self):
        self.assertIn('Process { id: prepareProc; command: root.cmd.concat(["locate", "--prepare"])', QML)
        self.assertIn('onVisibleChanged: if (visible && !prepareProc.running) prepareProc.running = true', QML)

    def test_the_whole_search_has_a_time_limit(self):
        # F-015: the panel gives up too, a little after Sunshift's own 20 seconds.
        self.assertIn('Timer { id: searchLimit; interval: 25000; onTriggered: root.searchOverdue() }', QML)
        self.assertRegex(QML, r'function searchOverdue\(\) \{ if \(!searchProc\.running\) return; .*root\.searchSeq\+\+; searchProc\.running = false')
        self.assertIn('searchLimit.restart()', re.search(r'function search\(text, online\) \{(.*?)\n  \}', QML, re.S)[1])
        self.assertIn('liveProc.running = false', QML.split('onEditingLocationChanged:')[1].split('\n')[0])

    def test_the_first_build_of_the_place_list_is_no_network_timeout(self):
        # IMP-01: the first search after an install waits for the index (about half a minute on a slow laptop);
        # that must not end as "check your connection".
        body = re.search(r'function searchOverdue\(\) \{(.*)\}$', QML, re.M)[1]
        self.assertLess(body.index('if (prepareProc.running)'), body.index('searchProc.running = false'))
        self.assertIn('searchLimit.restart()', body.split('if (prepareProc.running)')[1].split('return')[0])
        self.assertIn('root.preparing', re.search(r'function search\(text, online\) \{(.*?)\n  \}', QML, re.S)[1])

    def test_a_search_that_waited_for_the_index_gets_its_whole_time(self):
        # Review F-006: the index was ready after 22 s and the network had 3 s left.
        self.assertIn('if (searchProc.running) searchLimit.restart()', QML.split('Process { id: prepareProc')[1].split('\n')[1])

    def test_a_first_place_is_suggested_with_its_own_time_zone(self):
        # Review F-003: without an index the weather suggestion took this computer's zone; the panel builds it on
        # opening while no place is set, and "Use" waits for it.
        self.assertIn('root.settingsOpen = false; root.landing = ""; root.prepareFirstPlace() }', QML)
        self.assertIn('enabled: root.canUseSuggestion  // until a read after the place list names the suggestion\'s time zone', QML)
        self.assertIn('if (root.opened && !root.cfg.location && !root.configUnreadable) root.refresh()', function('prepareEnded'))

    def test_use_waits_for_the_suggestion_read_after_the_place_list(self):
        # Codex on 2.0 (F-001): between the end of the preparation and the answer of the read it starts, "Use" saved
        # the suggestion read before, with this computer's time zone. Each preparation is counted; a read remembers the
        # count it started after, and "Use" waits until the last read started after the last preparation.
        # Run in node: test_use_waits_through_a_delayed_sequence, test_a_failed_preparation_does_not_unlock_use.
        first = function('prepareEnded')
        self.assertLess(first.index('root.prepared++'), first.index('root.refresh()'))
        refresh = function('refresh')
        self.assertLess(refresh.index('infoProc.prepared = root.prepared'), refresh.index('infoProc.running = true'))
        info = function('infoRead')
        self.assertLess(info.index('root.info = d'), info.index('root.suggestionSeen = infoProc.prepared'))
        self.assertIn('readonly property bool canUseSuggestion: root.suggestionReady(prepareProc.running, root.prepareFailed, root.prepared, root.suggestionSeen)', QML)
        for block in (QML[QML.index('id: firstPlaceRow'):QML.index('// ---------- Pause ----------')], QML[QML.index('id: suggestionRow'):]):
            self.assertIn('enabled: root.canUseSuggestion', block)
        self.assertEqual(QML.count('enabled: !prepareProc.running'), 0)
        # A preparation that failed says so: the suggestion then keeps this computer's time zone.
        self.assertIn('onStreamFinished: root.prepareSaid(root.parse(text))', QML)
        said = QML.split('function prepareSaid(d) {')[1].split('}\n')[0]
        self.assertIn('root.tr("The place list on this computer could not be prepared: %1", root.loc(d.error))', said)

    def test_a_first_load_that_fails_says_so(self):
        # Codex on 2.0 (F-003): a first read without a readable answer was dropped in silence; the panel said
        # "Loading …" for good and the first-start rows stayed hidden. A failed or overdue first read says what went
        # wrong, that the panel tries again, and offers Try again.
        # Run in node: test_try_again_and_the_time_limit_replace_a_read_that_hangs.
        info = function('infoRead')
        self.assertIn('if (!d) { root.loadFailed(root.tr("The answer could not be read.")); return }', info)
        self.assertIn('if (d.ok === false) { root.say(d.error, true); root.loadFailed(d.error); return }', info)
        self.assertLess(info.index('root.info = d'), info.index('root.loadError = ""'))
        self.assertIn('function loadFailed(why) { root.landing = ""; if (!root.loaded) root.loadError = String(why || "") }', QML)
        self.assertIn('Timer { id: loadLimit; interval: 15000; running: root.opened && !root.loaded && !root.loadError; '
                      'onTriggered: root.loadOverdue() }', QML)
        self.assertIn('root.loadFailed(root.tr("No answer after %1 seconds.", 15)); root.readAgain()', function('loadOverdue'))
        self.assertIn('function retryLoad() { root.loadError = ""; root.readAgain() }', QML)
        self.assertIn('root.loaded ? root.info.status : root.loadError ? root.tr("Not loaded") : root.tr("Loading …")', function('stateLine'))
        block = QML[QML.index('id: loadFailedRow'):QML.index('// ---------- Hero')]
        self.assertIn('visible: !root.loaded && root.loadError !== ""', block)
        self.assertIn('root.tr("Sunshift\'s settings and times could not be loaded. The panel tries again every 30 seconds.")', block)
        self.assertIn('text: root.loadError', block)
        self.assertIn('text: root.tr("Try again")', block)
        self.assertIn('onClicked: root.retryLoad()', block)
        # The 30-second read runs while the panel is open, loaded or not: the sentence holds.
        self.assertIn('Timer { interval: 30000; running: root.opened; repeat: true; onTriggered: root.readTick() }', QML)
        de = json.loads((ROOT / 'i18n/de.json').read_text())
        for key in ("Sunshift's settings and times could not be loaded. The panel tries again every 30 seconds.",
                    'The answer could not be read.', 'No answer after %1 seconds.', 'Not loaded',
                    'The place list on this computer could not be prepared: %1'):
            self.assertIn(key, de)

    def test_a_miss_in_the_place_list_offers_search_online(self):
        # Marketplace review of 1.8.7: Enter stays on this computer, so a miss there is not "No results" but an offer
        # to search online, and the hint says that nothing typed leaves the computer without that button.
        self.assertIn('property bool missedOffline: false', QML)
        self.assertIn('root.missedOffline = !root.results.length && !d.online', QML)
        self.assertIn('root.tr("Not in the place list on this computer. Search online?")', QML)
        self.assertNotIn('nothing here: Sunshift asked the network already', QML)
        for place in ('function typed() {', 'function search(text, online) {', 'onEditingLocationChanged:'):
            self.assertIn('root.missedOffline = false', QML.split(place)[1].split('\n  }')[0].split('\n')[0 if place.startswith('on') else None] if place.startswith('on') else QML.split(place)[1].split('\n  }')[0])
        self.assertIn('Only when you press Search online', QML)
        self.assertNotIn('Only when the list finds nothing', QML)

    def test_a_failed_online_search_keeps_the_results_and_search_online(self):
        # Codex on 2.0 (F-002): a network error emptied the list and hid "Search online"; neither the place found on
        # this computer nor a second try was left. The list's answer comes back, and so does the button.
        search = QML.split('function search(text, online) {')[1].split('\n  }')[0]
        self.assertIn('searchProc.before = online ? { results: root.results, missed: root.missedOffline } : null', search)
        self.assertLess(search.index('searchProc.before ='), search.index('root.results = []'))
        script = function('searchFailed') + '\nconst said = []\nroot.say = (t, e) => said.push([t, e])\n' \
            'const searchProc = { before: { results: [{ name: "A" }], missed: false } }\n' \
            'Object.assign(root, { results: [], missedOffline: false, searchedOnline: true })\n' \
            'searchFailed("Location search is unavailable.")\nconst one = [root.results, root.missedOffline, root.searchedOnline]\n' \
            'searchProc.before = { results: [], missed: true }; root.searchedOnline = true; searchFailed("x")\n' \
            'const two = [root.results, root.missedOffline, root.searchedOnline]\n' \
            'searchProc.before = null; Object.assign(root, { results: [], missedOffline: false, searchedOnline: false }); searchFailed("y")\n' \
            'console.log(JSON.stringify([one, two, [root.results, root.missedOffline, root.searchedOnline], said]))'
        self.assertEqual(Functions.node(self, 'const root = { }\n' + script), [
            [[{'name': 'A'}], False, False], [[], True, False], [[], False, False],
            [['Location search is unavailable.', True], ['x', True], ['y', True]]])
        # Every way a search fails goes through it: no answer, an error answer, and the time limit.
        handler = QML.split('id: searchProc')[1].split('onRunningChanged')[0]
        self.assertIn('if (!d) { root.searchFailed(root.tr("Location search failed.")); return }', handler)
        self.assertIn('if (d.ok === false) { root.searchFailed(d.error);', handler)
        self.assertIn('root.searchFailed(root.tr("Location search took too long. Check your connection and try again. '
                      'Your saved location is unchanged."))', function('searchOverdue'))

    def test_a_place_list_that_cannot_be_read_offers_search_online(self):
        # External review of 2.1, F-010: its message advises "Search online", but an error answer left no results and
        # no miss, so the button and its key stayed hidden. The answer says unreadable: after Enter the button is
        # offered, and the network is still asked only when it is pressed. While typing no suggestion offers it (live),
        # also not this message: Enter does, as for every suggestion.
        handler = QML.split('id: searchProc')[1].split('onStreamFinished: {')[1].split('\n      }')[0]
        script = '''
const said = []
const searchProc = { seq: 1, query: "berlin", before: null }
const locationField = { text: "Berlin" }
const root = { searchSeq: 1, live: false, results: [], missedOffline: false, searchedOnline: false, searching: true,
  clean: t => t.toLowerCase(), parse: t => JSON.parse(t), say: (t, e) => said.push(t), loc: t => t,
  get canSearchOnline() { return CAN } }
const searchLimit = { stop() {} }, liveTimer = { restart() {} }
SEARCHFAILED
LIVESAID
root.searchFailed = searchFailed; root.liveSaid = liveSaid
function answer(text) { HANDLER }
const seen = []
const unreadable = '{"ok": false, "error": "The place list on this computer could not be read.", "unreadable": true}'
answer(unreadable); seen.push(root.canSearchOnline)
root.missedOffline = false; answer('{"ok": false, "error": "Location search failed."}'); seen.push(root.canSearchOnline)
root.missedOffline = false; root.live = true; root.liveSaid(JSON.parse(unreadable)); seen.push(root.canSearchOnline)
root.live = false
// After "Search online" with such a list the earlier state comes back, as for any failed online search.
searchProc.before = { results: [], missed: false }; root.missedOffline = false; answer(unreadable); seen.push(root.canSearchOnline)
console.log(JSON.stringify(seen))
'''.replace('SEARCHFAILED', function('searchFailed')).replace('LIVESAID', function('liveSaid')) \
            .replace('HANDLER', handler).replace('CAN', binding('canSearchOnline'))
        self.assertEqual(Functions.node(self, script), [True, False, False, False])

    def test_a_rejected_place_keeps_the_results(self):
        # Codex on 2.0 (F-004): choosing a result closed the search before the place was saved; when Sunshift
        # rejected it, the other results were gone. The search now closes only once the place is saved.
        choose = re.search(r'\n  function choose\(location\) \{\n(.*?)\n  \}\n', QML, re.S)[1]
        self.assertNotIn('root.editingLocation = false  // closing the search', choose)
        self.assertIn('var first = root.loaded && !root.cfg.location, open = root.editingLocation', choose)
        self.assertIn('function(d) { var went = root.editingLocation && (!open || root.searchSeq !== seq); '
                      'if (open && !went) root.editingLocation = false; ', choose)
        self.assertIn('return first ? root.placeSavedText(d) : root.tr("Location saved · sun times on") }', choose)
        # The message function runs only on success: an error answer or an error text never closes the search.
        script = function('parse') + '\nconst root = { parse: parse }\n' + function('outcome') + \
            '\nlet closed = 0; const ok = d => (closed++, "saved")\n' \
            'const said = [\'{"ok": true}\', \'{"ok": false, "error": "no"}\'].map(out => outcome({out: out, err: "", code: 0}, ok))' \
            '.concat([outcome({out: "", err: "ValueError: bad", code: 1}, ok)])\nconsole.log(JSON.stringify([said, closed]))'
        self.assertEqual(Functions.node(self, script), [[dict(text='saved', error=False), dict(text='no', error=True),
                                              dict(text='bad', error=True)], 1])

    def test_enter_says_whether_the_search_may_go_online(self):
        # Marketplace review of 1.9.0 (#16856): Enter asks the place list only; the flag is always said out loud.
        self.assertIn('root.launch(searchProc, Rules.searchArgs(text, !!online, !!root.cfg.osm_search))', QML)

    def test_a_search_right_after_switching_openstreetmap_off_says_so(self):
        # Neon on 1.9.2 (F-001): the switch shows "Off" at once, but is saved by a command in the queue; a search
        # started meanwhile read "on" from the settings file. The panel now says what it shows.
        script = 'console.log(JSON.stringify([Rules.searchFlags(true, false), Rules.searchFlags(true, true), ' \
                                           'Rules.searchFlags(false, true), Rules.searchFlags(false, false)]))'
        self.assertEqual(Functions.node(self, script), [['--online', '--no-osm'], ['--online'], ['--offline'], ['--offline']])

    def test_colours_that_were_not_reset_are_said_in_red_and_in_full(self):
        # Neon on 1.9.2 (F-008): grey, cut off before the command that mends it, and the bar said plain "off".
        self.assertIn('color: root.stateError() ? Commons.Color.urgent : root.dim', QML)
        self.assertIn('wrapMode: Rules.stateLineFull(root.stateError()) ? Text.WordWrap : Text.NoWrap', QML)
        self.assertIn('active: root.barError !== "" || root.stoppedError !== ""', QML)
        self.assertIn('root.stopped ? "Sunshift · " + root.tr("off") + (root.stoppedError ? " · " + root.loc(root.stoppedError) : "") + (root.wheelNight > 0 ? root.wheelTip("evening", root.wheelNight, 0, false) : "") + (root.canStart ? "\\n" + root.tr("Right-click: start") : "")', QML)

    def test_every_error_in_the_state_line_is_shown_in_full(self):
        # UX K1: only colours that were not reset wrapped; any other error lost the part that says what to do.
        self.assertIn('wrapMode: Rules.stateLineFull(root.stateError()) ? Text.WordWrap : Text.NoWrap', QML)
        self.assertIn('elide: Rules.stateLineFull(root.stateError()) ? Text.ElideNone : Text.ElideRight', QML)
        self.assertNotIn('wrapMode: root.stopped && root.stoppedError ?', QML)

    def test_an_unreadable_settings_file_is_not_a_first_start(self):
        # UX K1: with config.json broken the service reports the defaults, without a place; the panel opened its
        # settings with "No location chosen" and a suggestion, as if nothing had ever been set.
        self.assertIn('readonly property bool configUnreadable: Rules.configUnreadable(root.info)', QML)
        self.assertIn('readonly property bool settingsNeeded: Rules.settingsNeeded(root.loaded, root.cfg, root.configUnreadable)', QML)
        self.assertIn('root.configUnreadable ? root.tr("Your settings file could not be read. The screen keeps its current colour until the file is fixed; the settings shown here are only the defaults. Nothing has been overwritten.") : root.tr("No location chosen. Sun times need one.")', QML)

    def test_switching_wifi_on_prepares_the_place_list_beside_the_queue(self):
        # Neon on 1.9.2 (F-005): the lookup no longer builds the index, so the panel starts it in the background.
        body = QML.split('function setAutoLocate(on) {')[1].split('\n  }')[0]
        self.assertIn('if (on && !prepareProc.running) prepareProc.running = true', body)

    AUTO = 'const prepareProc = { running: true }\nconst calls = []\n' \
        'const root = { loaded: true, locating: false, info: {}, say() {}, cancelLocate() { calls.push("cancel") },\n' \
        '  get cfg() { return this.info.config || {} }, change(changes, text, locates) { calls.push(changes) } }\n'

    def set_auto_locate(self):
        return re.search(r'^  function setAutoLocate\(on\) \{\n.*?\n  \}$', QML, re.M | re.S)[0]

    def test_a_broken_value_leaves_off_working_for_a_switch_saved_as_on(self):
        # A guard for the click path, which F-304 did not change: once the program says what is saved (proved by
        # test_sunshift's test_broken_schedule_keeps_real_switches), the panel's own function takes the consent back.
        # With the defaults the panel showed before, "off" for a switch saved as on returned at once.
        script = self.AUTO + self.set_auto_locate() + \
            '\nroot.info = { config: { auto_locate: true }, config_unreadable: true, consent_unknown: false }\n' \
            'setAutoLocate(false)\n' \
            'root.info = { config: { auto_locate: false }, config_unreadable: true, consent_unknown: false }\n' \
            'setAutoLocate(false)\nconsole.log(JSON.stringify(calls))'
        self.assertEqual(self.node(script), [{'auto_locate': False}])

    def consent_buttons(self):
        """The four buttons of the two switches that send something: OpenStreetMap off and on, Wi-Fi off and on."""
        osm = QML.split('id: osmButtons')[1].split('Note {')[0]
        wifi = QML.split('id: wifiButtons')[1].split('Note {')[0]
        return [b.split('\n                }')[0] for part in (osm, wifi) for b in part.split('PanelButton {')[1:]]

    def test_a_settings_file_that_cannot_be_read_locks_both_switches_and_says_why(self):
        # F-304: what the file says about the two switches is not known then. "On" would be refused and "off" cannot
        # be saved without writing over the file, so no button stays that does nothing, and none is marked.
        buttons = self.consent_buttons()
        self.assertEqual(len(buttons), 4)
        for button in buttons:
            enabled = re.search(r'enabled: (.*)', button)[1]
            active = re.search(r'active: (.*)', button)[1]
            self.assertIn('!root.info.consent_unknown', active, button)
            for locating in ('false', 'true'):
                marked = self.node(f'const root = {{ loaded: true, locating: {locating}, cfg: {{}}, info: {{ consent_unknown: true }} }}\n'
                                   f'console.log(JSON.stringify(!!({active})))')
                self.assertIs(marked, False, button)
        usable = [self.node('const root = { loaded: true, locating: false, cfg: {}, info: { consent_unknown: true } }\n'
                            f'console.log(JSON.stringify(!!({re.search(r"enabled: (.*)", b)[1]})))') for b in buttons]
        self.assertEqual(usable, [False] * 4)
        # A lookup that still runs can be ended all the same.
        self.assertIs(self.node('const root = { loaded: true, locating: true, cfg: {}, info: { consent_unknown: true } }\n'
                                f'console.log(JSON.stringify(!!({re.search(r"enabled: (.*)", buttons[2])[1]})))'), True)
        # With a file that reads, they are as before.
        usable = [self.node('const root = { loaded: true, locating: false, cfg: {}, info: { consent_unknown: false } }\n'
                            f'console.log(JSON.stringify(!!({re.search(r"enabled: (.*)", b)[1]})))') for b in buttons]
        self.assertEqual(usable, [True] * 4)

    def test_both_switches_say_that_nothing_is_sent_while_the_file_cannot_be_read(self):
        text = 'The settings file cannot be read, so nothing goes to BeaconDB or OpenStreetMap. Once it is fixed, what it says counts again: check these switches then.'
        script = 'const root = { locating: false, cfg: {}, located: {}, info: { consent_unknown: true } }\n' + \
            function('consentUnknown') + '\nroot.consentUnknown = consentUnknown\n' + \
            re.search(r'^  function locatedBrief\(\) \{\n.*?\n  \}$', QML, re.M | re.S)[0] + '\n' + \
            re.search(r'^  function locatedMore\(\) \{\n.*?\n  \}$', QML, re.M | re.S)[0] + '\n' + \
            'const seen = [locatedBrief(), locatedMore()]\n' \
            'root.info = {}; seen.push(locatedBrief())\nconsole.log(JSON.stringify(seen))'
        self.assertEqual(self.node(script), [text, '', 'Off: nothing about your surroundings leaves this computer.'])
        osm = QML.split('id: osmButtons')[1].split('Note {')[1].split('\n                }')[0]
        self.assertIn('brief: root.info.consent_unknown ? root.consentUnknown() : root.tr("OpenStreetMap knows', osm)
        self.assertIn('more: root.info.consent_unknown ? "" : root.tr(', osm)
        # Shown also with the grey notes switched off: it is the reason the buttons are locked.
        self.assertIn('visible: root.hints || !!root.info.consent_unknown\n', osm)
        wifi = QML.split('id: wifiButtons')[1].split('Note {')[1].split('\n              }')[0]
        self.assertIn('visible: root.hints || !!root.cfg.auto_locate || root.locating || !!root.info.consent_unknown\n', wifi)
        de = json.loads((ROOT / 'i18n/de.json').read_text())
        self.assertEqual(de.get(text), 'Die Einstellungsdatei lässt sich nicht lesen, deshalb geht nichts an BeaconDB und OpenStreetMap. Ist sie repariert, '
                         'gilt wieder, was darin steht: Schau dann noch mal auf diese Schalter.')

    def test_the_wifi_note_says_when_the_next_lookup_comes_at_the_earliest(self):
        # Codex FEAT-003: on a journey it was not said when the place is looked up again. The time comes from the last
        # lookup alone, with the service's own waits; nothing more is looked up or kept for it.
        import sunshift
        panel = panel_text()
        self.assertIn('  readonly property int relocateEvery: 12 * 3600\n  readonly property int relocateRetry: 15 * 60\n', panel)
        every, retry = 12 * 3600, 15 * 60
        self.assertEqual((every, retry), (sunshift.RELOCATE_EVERY, sunshift.RELOCATE_RETRY))
        script = 'const Qt = { formatTime: (d, f) => String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0") }\n' \
            f'const root = {{ relocateEvery: {every}, relocateRetry: {retry} }}\n' + \
            re.search(r'^  function nextLookup\(located, now\) \{\n.*?\n  \}$', panel, re.M | re.S)[0] + '\n' \
            'const at = (d, h, m) => new Date(2030, 0, d, h, m).getTime()\n' \
            'console.log(JSON.stringify([\n' \
            '  nextLookup({ time: at(10, 7, 0) / 1000, error: null }, at(10, 8, 0)),\n' \
            '  nextLookup({ time: at(10, 21, 0) / 1000, error: null }, at(10, 22, 0)),\n' \
            '  nextLookup({ time: at(10, 21, 50) / 1000, error: "x" }, at(10, 22, 0)),\n' \
            '  nextLookup({ time: at(9, 20, 0) / 1000, error: null }, at(10, 8, 0)),\n' \
            '  nextLookup({ time: at(10, 7, 0) / 1000, error: "x" }, at(10, 8, 0)),\n' \
            ']))'
        self.assertEqual(self.node(script), [' Next at the earliest 19:00.', ' Next tomorrow at the earliest 09:00.',
                                             ' Next at the earliest 22:05.', '', ''])
        # Only after a lookup the note names, while the switch is on and sun times are chosen.
        brief = re.search(r'^  function locatedBrief\(\) \{\n.*?\n  \}$', panel, re.M | re.S)[0]
        self.assertIn('      + root.nextLookup(root.located, Date.now())\n', brief)
        self.assertLess(brief.index('if (!root.located.time) return sent'), brief.index('root.nextLookup('))
        for key in ('Next at the earliest %1.', 'Next tomorrow at the earliest %1.'):
            self.assertIn('Nächste Abfrage frühestens', json.loads((ROOT / 'i18n/de.json').read_text())[key])

    def test_the_note_of_an_unreadable_file_promises_no_more_than_the_two_switches(self):
        # Review of P3: "so nothing is sent" stood in the place editor, where "Search online" still asks Open-Meteo
        # (which has no switch). The note speaks of the two services its switches stand for.
        said = self.node(function('consentUnknown') + '\nconsole.log(JSON.stringify(consentUnknown()))')
        self.assertNotIn('nothing is sent', said)
        self.assertIn('nothing goes to BeaconDB or OpenStreetMap', said)
        details = ' '.join((ROOT / 'docs/DETAILS.md').read_text().split())
        self.assertIn('A file that cannot be read at all (no JSON) lets nothing go to BeaconDB or OpenStreetMap either', details)
        self.assertIn('An online search you start yourself still asks Open-Meteo', details)

    def test_off_says_neutral_only_without_an_error(self):
        # Review of 1.9.2 (F-009): after a failed reset the title said "all screens neutral" once the note was gone.
        self.assertIn('root.stoppedError = bar.stoppedError', QML)
        self.assertEqual(self.node('console.log(JSON.stringify([{ stopped: true, error: "colours not reset" }, { stopped: true }, { error: "x" }].map(s => Rules.barFacts(s, false, "").stoppedError)))'), ['colours not reset', '', ''])
        said = self.state_line(dict(stopped=True, stoppedError='colours not reset; run: omarchy-restart-hyprsunset'))
        self.assertEqual(said, 'Off · colours not reset; run: omarchy-restart-hyprsunset')
        self.assertEqual(self.state_line(dict(stopped=True)), 'OFF · ALL SCREENS NEUTRAL')

    def state_line(self, state):
        script = 'const root = { stopped: false, stoppedError: "", barError: "", loaded: true, loadError: false, info: {} }\n' \
                 f'Object.assign(root, {json.dumps(state)})\n' + function('stateError') + '\n' + function('stateLine') + \
                 '\nroot.stateError = stateError\nconsole.log(JSON.stringify(stateLine()))'
        return self.node(script)

    def test_an_error_in_the_state_line_keeps_its_own_spelling(self):
        # bedienung-1: the whole line was set in capitals, also an error that names a file or a command. Neither
        # exists in capitals on Linux, and the open panel shows the path nowhere else.
        path = '/home/someone/.config/sunshift/config.json'
        error = f'config.json is not valid JSON (line 1). Fix or remove {path} first.'
        self.assertEqual(self.state_line(dict(info=dict(error=error, status='Day'))), error)
        self.assertEqual(self.state_line(dict(barError='Sunshift is not running.')), 'Sunshift is not running.')
        # What is no error stays in capitals, the style of this line.
        self.assertEqual(self.state_line(dict(info=dict(status='Evening · 4000 K'))), 'EVENING · 4000 K')
        self.assertEqual(self.state_line(dict(loaded=False)), 'LOADING …')
        self.assertEqual(self.state_line(dict(loaded=False, loadError=True)), 'NOT LOADED')
        self.assertIn('text: root.stateLine()', QML)
        # Colour, wrapping and text agree on what an error is.
        for line in ('color: root.stateError() ? Commons.Color.urgent : root.dim',
                     'wrapMode: Rules.stateLineFull(root.stateError()) ? Text.WordWrap : Text.NoWrap',
                     'elide: Rules.stateLineFull(root.stateError()) ? Text.ElideNone : Text.ElideRight'):
            self.assertIn(line, QML)

    def test_the_first_load_says_loading_not_reading(self):
        # Review of 2.0 (UX B3): "Reading …" in the state line looked like the profile Reading (German "Lese …" beside
        # "Lesen"). The panel says it is loading; the profile name stays.
        self.assertIn('root.loadError ? root.tr("Not loaded") : root.tr("Loading …"))', QML)
        self.assertNotIn('root.tr("Reading …")', QML)
        de = json.loads((ROOT / 'i18n/de.json').read_text())
        self.assertEqual(de.get('Loading …'), 'Wird geladen …')
        self.assertNotIn('Reading …', de)
        self.assertEqual(de['Reading'], 'Lesen')

    def test_a_first_start_says_under_the_curve_what_to_do(self):
        # Review of 2.0 (UX C1): with no place yet the place was offered only at the very bottom, past every other
        # block, and nothing at the top said that the fixed times rule meanwhile. A row right under the curve says
        # it, with the suggested place and a search.
        block = QML[QML.index('id: firstPlaceRow'):QML.index('// ---------- Pause ----------')]
        self.assertLess(QML.index('id: curve'), QML.index('id: firstPlaceRow'))
        self.assertIn('visible: root.settingsNeeded', block)  # loaded, no place, the settings file read
        self.assertIn('text: root.firstPlaceText()', block)
        self.assertIn('text: root.useText(root.canUseSuggestion, root.prepareFailed, root.tr("Use %1", root.info.suggestion ? root.info.suggestion.name : ""))', block)
        self.assertIn('visible: !!root.info.suggestion', block)
        self.assertIn('onClicked: root.choose(root.info.suggestion)', block)
        self.assertIn('text: root.tr("Search")', block)
        self.assertIn('onClicked: root.showSearch(firstSearchButton)', block)
        # The place section at the bottom stays as it was.
        self.assertIn('onClicked: root.choose(root.info.suggestion)', QML[QML.index('id: suggestionRow'):])
        # Sun times without a place open the search and bring it into sight, as Search does.
        self.assertIn('root.showSearch(from)', QML.split('function chooseMode(mode, from) {')[1].split('\n  }')[0])
        show = QML.split('function showSearch(from) {')[1].split('\n  }')[0]
        self.assertIn('root.editingLocation = true', show)
        self.assertIn('root.scrollFor(r.y, searchRow.height, f.contentY, f.height)', show)
        # Nothing to change yet: the button beside "No location chosen" says Choose.
        self.assertIn('text: root.editingLocation ? root.tr("Cancel") : root.cfg.location ? root.tr("Change") : root.tr("Choose")', QML)
        # The keyboard starts on the new row: its Use, else its Search.
        self.assertIn('if (delta > 0 && root.settingsNeeded) { var first = list.items.indexOf(firstUseButton.visible && firstUseButton.enabled ? firstUseButton : firstSearchButton)', QML)
        de = json.loads((ROOT / 'i18n/de.json').read_text())
        self.assertEqual(de.get('No place yet: the screen is warm from %1 to %2. Choose your place for sun times.'),
                         'Noch kein Ort: Der Bildschirm ist von %1 bis %2 warm. Wähle deinen Ort für Sonnenzeiten.')
        self.assertEqual([de.get('Use %1'), de.get('Search'), de.get('Choose')], ['%1 übernehmen', 'Suchen', 'Wählen'])
        self.assertIn('a line right under the curve', README)

    def test_suggestions_never_go_online(self):
        # Review of 1.9.2 (F-001): suggestions while typing say --offline, like Enter.
        self.assertIn('root.launch(liveProc, Rules.liveArgs(query))', QML)

    def test_online_search_openstreetmap_and_forgetting_are_offered(self):
        # 1.8.2: the place list answers first; the network only on "Search online", OpenStreetMap only when on.
        self.assertIn('text: root.tr("Search online")', QML)
        self.assertIn('onClicked: root.search(locationField.text, true)', QML)
        self.assertIn('readonly property bool canSearchOnline: (root.results.length > 0 || root.missedOffline) && !root.live && !root.searchedOnline && !root.searching', QML)
        # Review 01.12. (F-002): Enter that already asked the network offers no second online search.
        self.assertIn('if (d.online) root.searchedOnline = true', QML)
        # Review 01.12. (F-002, second part): forgetting stops a search that would save its answer afterwards.
        self.assertIn('function forgetSearches() { if (searchProc.running) { root.searchSeq++; searchProc.running = false', QML)
        # Review 01.12. (F-003): typing on stops the search for the text before.
        self.assertIn('if (searchProc.running) { root.searchSeq++; searchProc.running = false; searchLimit.stop(); root.searching = false', QML)
        # CodeRabbit 01.12.: the row asked its own buttons, which report hidden while the row is hidden: never shown.
        self.assertIn('visible: root.editingLocation && (root.canSearchOnline || root.canForget)', QML)
        self.assertNotIn('onlineButton.visible', QML)
        self.assertIn('root.change({ osm_search: true }', QML)
        self.assertIn('root.change({ osm_search: false }', QML)
        self.assertIn('readonly property bool canForget: !!root.info.search_history', QML)
        self.assertIn('root.searching = false }; root.run(["locate", "--forget"]', QML)
        self.assertIn('A town or postal code is enough, no street address.', QML)
        self.assertIn('GeoNames (CC BY 4.0)', QML)
        # F-309: the lookups start with the switch, not with a login, and a failing one is repeated.
        self.assertIn('at most once every 12 hours while Sunshift runs. While a lookup fails, it is repeated every 15 minutes.', QML)
        self.assertNotIn('when you log in and every 12 hours', QML)

    def test_the_wifi_note_names_all_that_is_sent(self):
        # PR review 29.11.: while Wi-Fi location is on, the sentence in sight names the signal strengths too.
        self.assertIn('var sent = root.tr("On: nearby Wi-Fi router addresses and signal strengths go to BeaconDB.")', QML)
        self.assertIn('root.tr("On sends nearby Wi-Fi router addresses and signal strengths to BeaconDB', QML)

    def test_change_marks_the_old_search_text(self):
        # 1.7.3 (Antigravity FEAT-001): the text of the search before is selected, so typing replaces it.
        self.assertIn('onVisibleChanged: if (visible) Qt.callLater(function() { locationField.forceActiveFocus(); locationField.selectAll() })', QML)

    def test_the_keys_come_back_when_the_search_closes(self):
        # 1.7.3: a chosen result or Cancel hid the focused field; Esc and Tab then reached nothing. Not while closing.
        handler = QML.split('onEditingLocationChanged:')[1].split('\n')[0]
        self.assertIn('if (root.opened) keyCatcher.forceActiveFocus()', handler)
        self.assertTrue(handler.strip().startswith('if (!editingLocation)'))

    def test_wifi_switch_shows_nothing_before_the_first_load(self):
        # 1.7.3: before the first load "Off" was lit and the note said so, whatever the setting was.
        self.assertRegex(QML, r'id: wifiRow\s*visible: root\.loaded && \(root\.editingLocation \|\| !!root\.cfg\.auto_locate\)')
        block = re.search(r'id: wifiButtons(.*?)\n {12}\}', QML, re.S)[1]
        # On waits for the lookup it started; Off stays clickable, it ends the lookup (Codex F-004).
        # Both are locked while the settings file cannot be read (F-304); a lookup that runs can still be ended.
        self.assertEqual(block.count('enabled: Rules.wifiOnEnabled(root.loaded, root.info.consent_unknown, root.locating)\n'), 1)
        self.assertEqual(block.count('enabled: Rules.wifiOffEnabled(root.loaded, root.info.consent_unknown, root.locating)\n'), 1)

    def test_readme_names_the_shortcut(self):
        self.assertNotIn('Ctrl + N', README)
        self.assertIn('Super + Alt + N', README)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class FirstUse(unittest.TestCase):
    """2.1, the first-use review (ERSTBENUTZUNG-2.1.md): what a newcomer could not see without hovering."""

    node = Functions.node

    def test_the_big_number_says_in_a_word_how_warm_it_is(self):
        # Kelvin was explained only in a tooltip; now a word stands under the number all the time.
        script = 'const r = ' + function('kelvinWord').replace('function kelvinWord', 'function') + \
                 '\nconsole.log(JSON.stringify([0, -1, 6500, 6499, 6000, 5999, 4500, 4499, 3000, 2999, 1000].map(k => r.call(null, k))))'
        # Only 6500 K sets no filter at all (the daemon sends identity then); 6000 K already takes blue away (I-003).
        self.assertEqual(self.node(script.replace('root.tr', 'root.tr')),
                         ['', '', 'neutral', 'almost neutral', 'almost neutral', 'slightly warm', 'slightly warm', 'warm', 'warm',
                          'very warm', 'very warm'])
        hero = QML[QML.index('// ---------- Hero:'):QML.index("// ---------- Today's curve ----------")]
        self.assertIn('text: root.kelvinWord(root.temperature)', hero)
        self.assertIn('anchors.right: heroKelvinBox.left', hero)

    def test_a_line_under_the_curve_says_how_to_try_the_preview_until_it_was_tried(self):
        curve = DayPreviewInPanel.curve(None)
        self.assertIn('root.tr("Hold and drag along the curve to try a time of day.")', curve)
        self.assertIn('visible: root.hints && !root.previewTried && root.dayPreviews && (root.info.curve || []).length >= 2', curve)
        self.assertIn('readonly property bool previewTried: root.cfg.preview_tried === true || root.previewTriedNow', QML)

    def test_the_first_preview_on_the_screen_is_saved_once(self):
        script = 'const changes = [], shown = [], curve = { requestPaint() {} }, Nav = { curveAt: () => 4000 };\n' \
                 'const root = { dayMinute: -1, dayPreviews: true, previewTried: false, previewTriedNow: false, info: {}, ' \
                 'previewColour: k => shown.push(k), change: (c, t) => { changes.push([c, t]); root.previewTried = true } };\n' \
                 + function('dayShow') + '\ndayShow(600, false); dayShow(600, true); dayShow(700, true);\n' \
                 'console.log(JSON.stringify([changes, shown, root.previewTriedNow]))'
        self.assertEqual(self.node(script), [[[{'preview_tried': True}, '']], [4000, 4000], True])


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class PlaceLater(unittest.TestCase):
    """FEAT-201: fixed times need no place; the first-start box can be folded for good, sun times still ask for one."""

    node = Functions.node

    def needed(self, states):
        script = 'const root = {}\n' + ''.join(
            f'Object.defineProperty(root, "{n}", {{ get: () => {binding(n)} }})\n' for n in ('configUnreadable', 'settingsNeeded')) + \
            'const out = []\nfor (const s of ' + json.dumps(states) + ') { Object.assign(root, s); out.push(root.settingsNeeded) }\n' \
            'console.log(JSON.stringify(out))'
        return self.node(script.replace('const root = {}', 'const root = { loaded: true, info: {}, cfg: {} }'))

    def test_the_box_stays_open_until_a_place_or_the_later_button(self):
        loc = {'name': 'x'}
        self.assertEqual(self.needed([
            {'cfg': {}}, {'cfg': {'place_later': False}}, {'cfg': {'place_later': True}},
            {'cfg': {'location': loc}}, {'cfg': {}, 'info': {'config_unreadable': True}}, {'cfg': {}, 'info': {}, 'loaded': False}]),
            [True, True, False, False, False, False])

    def test_the_button_says_what_it_does_and_saves_the_choice(self):
        block = QML[QML.index('id: firstPlaceRow'):QML.index('// ---------- Pause ----------')]
        self.assertIn('text: root.tr("Keep fixed times")', block)
        self.assertIn('onClicked: root.change({ place_later: true }, root.tr("Fixed times kept · choose a place under Show settings when you want sun times"))', block)
        self.assertIn('readonly property bool settingsNeeded: Rules.settingsNeeded(root.loaded, root.cfg, root.configUnreadable)', QML)

    def test_sun_times_without_a_place_still_ask_for_one(self):
        choose = re.search(r'^  function chooseMode\(mode, from\) \{\n.*?\n  \}$', QML, re.M | re.S)[0]
        script = 'const seen = []\nconst root = { loaded: true, cfg: { mode: "manual", place_later: true }, ' \
            'showSearch: f => seen.push(["search", f]), say: (t, e) => seen.push(["say", t]), change: c => seen.push(["change", c]) }\n' + choose + \
            '\nchooseMode("solar", "button")\nconsole.log(JSON.stringify(seen))'
        self.assertEqual(self.node(script), [['search', 'button'], ['say', 'Choose your location first, then sun times switch on.']])


class RepairInPanel(unittest.TestCase):
    """FEAT-202: a settings file that cannot be used gets a Repair button; nothing is set aside without the click."""

    node = Functions.node

    def block(self):
        panel = (ROOT / 'Panel.qml').read_text()
        return panel[panel.index('id: repairRow'):].split('\n          }\n', 1)[0]

    def test_the_button_sits_right_under_the_hero_and_not_in_the_folded_settings(self):
        # A file that cannot be used was only said in red in the hero while the button hid in the folded settings.
        panel = (ROOT / 'Panel.qml').read_text()
        self.assertNotIn('Repair settings file', (ROOT / 'LocationBlock.qml').read_text())
        self.assertLess(panel.index('Hero { root: rootItem }'), panel.index('id: repairRow'))
        self.assertLess(panel.index('id: repairRow'), panel.index("// ---------- Today's curve"))
        self.assertLess(panel.index('id: repairRow'), panel.index('id: settingsBlock'))
        self.assertNotIn('visible: root.settingsShown', self.block())

    def test_the_button_shows_only_for_a_file_that_cannot_be_used_and_says_what_it_does(self):
        block = self.block()
        self.assertIn('visible: root.configUnreadable', block)
        self.assertIn('text: root.tr("Repair settings file")', block)
        self.assertIn('onClicked: root.repairSettings()', block)
        self.assertIn('root.tr("Repair keeps the damaged file beside the original as a copy. Every setting that is fine stays; '
                      'a setting that does not pass goes back to the default, and a file that is no JSON starts over with '
                      'the default settings. Wi-Fi location and OpenStreetMap stay off.")', block)

    def test_the_click_runs_the_repair_command_and_nothing_runs_without_it(self):
        script = 'const calls = []\nconst root = { tr: t => t, run: (args, text) => calls.push([args, text]) }\n' + \
            re.search(r'^  function repairSettings\(\) \{.*\}$', QML, re.M)[0] + \
            '\nrepairSettings()\nconsole.log(JSON.stringify(calls))'
        self.assertEqual(self.node(script), [[['repair'], 'Settings repaired']])

    def test_the_panel_names_the_kept_copy_until_it_is_taken_away(self):
        self.assertIn('visible: !root.configUnreadable && !!root.info.config_backup', QML)
        self.assertIn('root.tr("The settings file that could not be used is kept as %1 in the settings folder.", root.info.config_backup)', QML)

    def test_the_panel_keeps_naming_what_was_reset_after_the_note_is_gone(self):
        # The toast goes after 6 seconds; the line under the location stays, with the names the service gives.
        block = (ROOT / 'LocationBlock.qml').read_text()
        self.assertIn('visible: !root.configUnreadable && !!root.info.config_backup && !!root.info.config_reset && root.info.config_reset.length > 0', block)
        self.assertIn('root.tr("These settings were reset to the default: %1.", root.info.config_reset.join(", "))', block)

    def test_the_service_hands_the_command_on(self):
        self.assertIn('function repairSettings(): string { return root.send("repairSettings", []) }', (ROOT / 'Service.qml').read_text())
        self.assertIn('case "repairSettings":\n    return { args: ["repair"] }', (ROOT / 'ServiceLogic.js').read_text())


QT_TEST = shutil.which('qmltestrunner6') or shutil.which('/usr/lib/qt6/bin/qmltestrunner')


@unittest.skipUnless(QT_TEST, 'Qt 6 Quick Test is not installed')
class WifiControls(unittest.TestCase):
    def test_real_wifi_controls_in_both_languages(self):
        """Use Qt's bindings, button clicks and accessibility state. Only the shell theme and base button are doubles."""
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            here = Path(folder)
            for name in ('WifiBlock.qml', 'PanelButton.qml', 'Note.qml', 'PanelRules.js', 'I18n.js'):
                shutil.copyfile(ROOT / name, here / name)
            commons = here / 'qs/Commons'
            ui = here / 'qs/Ui'
            commons.mkdir(parents=True)
            ui.mkdir()
            (commons / 'qmldir').write_text('module qs.Commons\nsingleton Style 1.0 Style.qml\n')
            (commons / 'Style.qml').write_text('''pragma Singleton
import QtQuick
QtObject {
    property var font: ({body: 14, bodySmall: 13, caption: 12})
    property var spacing: ({controlPaddingX: 4, controlPaddingY: 4})
    function space(n) { return n }
}''')
            (ui / 'qmldir').write_text('module qs.Ui\nButton 1.0 Button.qml\n')
            (ui / 'Button.qml').write_text('''import QtQuick
import QtQuick.Controls as Controls
Controls.Button {
    property bool active
    property bool selected
    property bool bordered
    property bool hasCursor
    property int fontSize
    property color foreground
    property string fontFamily
    property string tooltipText
}''')
            test = '''import QtQuick
import QtTest
import "I18n.js" as Words
Item {
    id: model
    width: 400
    height: 300
    property bool loaded: true
    property bool editingLocation: true
    property bool locating: false
    property bool hints: false
    property var cfg: ({auto_locate: false})
    property var info: ({consent_unknown: true})
    property var dictionary: ({})
    property string fontFamily: "sans-serif"
    property color fg: "white"
    property color dim: "gray"
    property var clicks: []
    function tr(key) { return Words.translate(dictionary, key, []) }
    function navShows(button) { return false }
    function setAutoLocate(on) { clicks.push(on) }
    function locatedBrief() { return info.consent_unknown ? consentUnknown() : "" }
    function locatedMore() { return "" }
    property var root: model
    CONSENT
    NOTES
    WifiBlock { id: wifi; root: model }
    TestCase {
        name: "Wifi"
        when: windowShown
        function test_clicks_data() {
            return [{tag: "English", dictionary: {}, on: "On", off: "Off", note: "BeaconDB"},
                    {tag: "German", dictionary: CATALOGUE, on: "An", off: "Aus", note: "nichts an BeaconDB"}]
        }
        function test_clicks(data) {
            model.clicks = []
            model.locating = false
            model.info = {consent_unknown: true}
            model.dictionary = data.dictionary
            var buttons = wifi.children[1].children, off = buttons[0], on = buttons[1]
            compare(on.text, data.on)
            compare(off.text, data.off)
            verify(!on.enabled && !off.enabled)
            verify(wifi.children[2].visible)
            verify(wifi.children[2].text.indexOf(data.note) >= 0)
            mouseClick(on)
            mouseClick(off)
            compare(model.clicks.length, 0)
            model.info = {consent_unknown: false}
            verify(on.enabled && off.enabled && off.Accessible.checked)
            mouseClick(on)
            model.locating = true
            verify(!on.enabled && off.enabled)
            mouseClick(off)
            compare(model.clicks, [true, false])
        }
    }
}'''
            test = test.replace('CONSENT', function('consentUnknown')).replace('NOTES', function('noteWords'))
            (here / 'tst_wifi.qml').write_text(test.replace('CATALOGUE', (ROOT / 'i18n/de.json').read_text()))
            env = dict(os.environ, HOME=folder, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software',
                       XDG_RUNTIME_DIR=folder, XDG_CACHE_HOME=folder)
            done = subprocess.run([QT_TEST, '-input', folder, '-import', folder], env=env, cwd=folder,
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, (done.stdout + done.stderr)[:2000])
            for language in ('English', 'German'):
                self.assertRegex(done.stdout + done.stderr, rf'PASS\s+: (?:qmltestrunner::)?Wifi::test_clicks\({language}\)')


if __name__ == '__main__':
    unittest.main()
