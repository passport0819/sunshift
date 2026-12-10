import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Sunshift in the bar: the night-light icon, and under it a panel in the look of
// Omarchy's own display and battery panels with everything
// Sunshift needs: today's curve, pause timer, schedule, colors and location.
//
// Data and changes go through the sunshift command: `panel` (one JSON object with
// status, schedule and today's curve), `set '<json>'` (the validated save),
// `locate <text>` (`--live` while typing), the pause commands, and `quit` / `start`. The bar icon only reads
// Sunshift's status file, so a closed panel starts no process.
Panel {
  id: root
  moduleName: "sunshift.panel"
  ipcTarget: "sunshift"
  manageIpc: false

  readonly property string bin: Quickshell.env("HOME") + "/.local/bin/sunshift"
  readonly property string stateDir: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/sunshift"
  // Where the service keeps its status: the session's runtime folder, as Sunshift itself decides (IMP-04).
  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") && Quickshell.env("XDG_RUNTIME_DIR").startsWith("/") ? Quickshell.env("XDG_RUNTIME_DIR") + "/sunshift" : root.stateDir

  property var info: ({})            // what `sunshift panel` said
  // A slider is being dragged with the pointer. The list does not scroll meanwhile: Omarchy's slider ends a drag only
  // on its release, so a list that took the pointer over (a drag that strays up or down) left the knob following the
  // pointer until the next click.
  property bool sliderHeld: false
  readonly property bool showProfiles: !root.stopped && (root.info.profiles || []).length > 0
  readonly property bool holding: !!root.info.profile && root.info.profile.key === "hold"
  property int remaining: 0          // seconds of pause left, counted down here between reads
  property int holdRemaining: 0      // seconds a held colour has left, the same way (FEAT-001)
  property string barError: ""
  property bool barPaused: false
  property bool stopped: false       // quit from the panel: off until started again or the next login
  property string stoppedError: ""   // off, but the colours were not reset (review of 1.9.2, F-009)
  property int barTemperature: 0
  property string barPhase: ""
  property int barBrightness: 100     // what the screen shows now, in percent
  property string barProfile: ""      // the quick profile in use, by name
  property string barApp: ""          // the app in front that pauses Sunshift
  property string note: ""
  property bool noteError: false
  property bool editingLocation: false
  property bool settingsOpen: false   // the folded settings, closed whenever the panel opens (IMP-08)
  // No place yet (a first start): the settings, with the suggested place, are open (review F-002; sun times without a
  // place are refused, so the mode alone never asked for it).
  readonly property bool settingsNeeded: root.loaded && !root.cfg.location
  readonly property bool settingsShown: root.settingsOpen || root.settingsNeeded || root.editingLocation
  // Unfolded at the bottom of the panel: scrolled up to the header, so the settings are in sight.
  onSettingsOpenChanged: if (settingsOpen) Qt.callLater(function() { var f = scrollArea.contentItem; f.contentY = Math.max(0, Math.min(panelColumn.implicitHeight - scrollArea.height, bottomButtons.mapToItem(panelColumn, 0, 0).y)) })
  property bool searching: false
  property bool locating: false      // Wi-Fi lookup running after the user switched it on
  property var results: []
  property bool live: false          // results are suggestions while typing, not a full search
  property bool searchedOnline: false // the shown results already include the network: no "Search online" then
  property bool missedOffline: false  // Enter found nothing in the place list: "Search online" is offered (marketplace review)
  // From the search's state, not from the buttons' visible: a hidden row makes its buttons report hidden too.
  readonly property bool canSearchOnline: (root.results.length > 0 || root.missedOffline) && !root.live && !root.searchedOnline && !root.searching
  readonly property bool canForget: !!root.info.search_history
  property string liveQuery: ""      // text the running suggestion lookup asked for
  property int picked: -1            // result chosen with the arrow keys, -1 while typing
  property var pointer: null         // where the pointer was last seen over a result, on the screen
  property var queue: []             // sunshift commands waiting for the one running
  property bool refreshAgain: false
  // Added with `omarchy plugin add`, this folder is the whole repository, and its check says whether ./install.sh
  // still has to run: running, failed, setup, update, twice or "" (installer/panel-check.sh). A panel that
  // ./install.sh put in place has no such check, so it stays "".
  readonly property string here: decodeURIComponent(Qt.resolvedUrl(".").toString().replace(/^file:\/\//, ""))
  property string setup: ""
  property bool setupChecked: false
  property bool setupStarting: false  // between the click and setup.sh's end no check starts
  property int setupSeq: 0  // counts clicks: a check started before the last click is stale (Antigravity F-003)
  readonly property bool unready: root.setup === "setup" || root.setup === "running" || root.setup === "failed"

  readonly property color fg: root.bar ? root.bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(fg, 1.4)
  // Qualified: from Qt 6.12 on, QtQuick has a Color type of its own (Omarchy's validator: qt612-unqualified-color).
  readonly property color accent: Commons.Color.accent
  readonly property string fontFamily: root.bar ? root.bar.fontFamily : Style.font.family
  readonly property var cfg: info.config || ({})
  readonly property var sched: info.schedule || ({})
  readonly property var located: info.located || ({})
  readonly property bool solar: cfg.mode === "solar"
  // The grey notes; on until the settings say otherwise, so nothing flickers before the first load.
  readonly property bool hints: root.cfg.hints !== false
  property int searchSeq: 0
  readonly property bool loaded: info.ok === true
  // A service that died leaves no "stopped" mark: the start button must show for it too.
  readonly property bool canStart: (root.stopped || root.barError === "Sunshift is not running.") && !root.unready
  // The status file is read every 2 s, the panel's data only every 30 s: the fresher one counts (IMP-03).
  readonly property int temperature: barTemperature > 0 ? barTemperature : info.temperature !== undefined && info.temperature !== null ? Number(info.temperature) : 0

  // ------------------------------------------------------------ helpers
  function parse(text) { try { return JSON.parse(String(text || "").trim() || "null") } catch (e) { return null } }
  // What to say once a command's output, error text and exit code are all in; null while one is missing.
  function outcome(o, okText) { if (!("out" in o && "err" in o && "code" in o)) return null; var d = root.parse(o.out); var lines = String(o.err || "").trim().split("\n"); var last = lines[lines.length - 1].replace(/^\w+Error: /, ""); if (d && d.ok === false) return { text: String(d.error), error: true }; if (last || o.code !== 0) return { text: last || "Sunshift could not do that.", error: true }; return { text: (d && typeof d.note === "string" && d.note) || okText || "", error: false } }
  function pad(n) { return (n < 10 ? "0" : "") + n }
  function clock(seconds) {
    var s = Math.max(0, Math.round(seconds))
    return pad(Math.floor(s / 3600)) + ":" + pad(Math.floor(s % 3600 / 60)) + ":" + pad(s % 60)
  }
  function shiftTime(hhmm, minutes) {
    var p = String(hhmm || "00:00").split(":")
    var t = ((parseInt(p[0], 10) * 60 + parseInt(p[1], 10) + minutes) % 1440 + 1440) % 1440
    return pad(Math.floor(t / 60)) + ":" + pad(t % 60)
  }
  function offsetText(value) {
    var v = Number(value) || 0
    if (!v) return "no offset"
    return Math.abs(v) + " min " + (v > 0 ? "later" : "earlier")
  }
  function placeName() {
    var l = cfg.location
    return l && l.name ? String(l.name).split(",")[0] : ""
  }
  // Day, sunset (getting warmer), night and sunrise, as Sunshift reports them.
  function phaseIcon(phase) {
    if (phase === "day") return "\udb81\udda8"
    if (phase === "sunset") return "\udb81\udd9b"
    if (phase === "sunrise") return "\udb81\udd9c"
    return "\udb81\udd94"
  }
  // Dimming is easy to forget by day: the tooltip says why the screen is darker than usual.
  // What the folded settings hold, in a few words: the schedule's kind and place, the night colour.
  function settingsSummary(): string { return ((root.solar ? (root.placeName() || "sun times") : (root.cfg.morning || "07:00") + "–" + (root.cfg.evening || "20:00")) + " · " + (Number(root.cfg.night) || 4000) + " K").toUpperCase() }
  function appTip(app: string): string { return app ? " (" + app + " in front)" : "" }
  // A dimming profile rules the screen over the slider: the slider's header says so (IMP-06).
  // During a pause the screen is at full for the pause, not for the profile (review F-005).
  function brightnessOverride(profile: string, now: int, chosen: int, paused: bool): string { return profile && !paused && now !== chosen ? "now " + now + " % · " + profile : "" }
  function brightnessTip(percent: int): string { return percent > 0 && percent < 100 ? " · " + percent + " % brightness" : "" }
  function profileTip(p) { return p.temperature + " K" + (p.brightness ? " · " + p.brightness + " % brightness" : "") + " until the morning" }
  function phaseName(phase) {
    return ({ day: "day", sunset: "evening fade", night: "night", sunrise: "morning fade" })[phase] || ""
  }
  function css(c, alpha) {
    return "rgba(" + Math.round(c.r * 255) + "," + Math.round(c.g * 255) + "," + Math.round(c.b * 255) + "," + alpha + ")"
  }
  function say(text, isError) {
    root.note = String(text || "")
    root.noteError = !!isError
    if (isError) noteTimer.stop()
    else noteTimer.restart()
  }

  // ------------------------------------------------------------ reading
  // Sunshift's service writes status.json when it changes, else every 5 s; older than 12 s means it
  // is not running (the same rule as `sunshift status`), unless it was quit on purpose.
  function readStatus(text) {
    var s = root.parse(text) || {}
    var fresh = s.updated !== undefined && Date.now() / 1000 - Number(s.updated) <= 12
    root.stopped = !!s.stopped
    root.stoppedError = s.stopped && s.error ? String(s.error) : ""
    // An old status is a dead daemon, whatever error it last wrote: then the Start button shows (CodeRabbit).
    root.barError = s.stopped ? "" : !fresh ? "Sunshift is not running." : s.error ? String(s.error) : ""
    root.barPaused = fresh && !!s.paused
    root.barTemperature = fresh && s.temperature !== undefined ? Number(s.temperature) : 0
    root.barPhase = fresh && s.phase ? String(s.phase) : ""
    root.barBrightness = fresh && s.brightness !== undefined ? Number(s.brightness) : 100
    root.barProfile = fresh && s.profile ? String(s.profile) : ""
    root.barApp = fresh && s.app ? String(s.app) : ""
    // A pause, an app in front, a profile, a new phase or an error: the open panel reads its data at once instead
    // of at the next 30-second read (IMP-03).
    var seen = root.statusKey(s, fresh)
    if (seen !== root.lastStatus) { root.lastStatus = seen; if (root.opened) root.refresh() }
  }
  property string lastStatus: ""
  function statusKey(s, fresh: bool): string { return JSON.stringify(fresh ? [!!s.stopped, !!s.paused, s.app || "", s.phase || "", s.profile || "", s.error || "", s.until || 0] : [!!s.stopped, "old"]) }

  function refresh() {
    if (infoProc.running) { root.refreshAgain = true; return }
    infoProc.command = [root.bin, "panel"]
    infoProc.running = true
  }

  FileView {
    id: statusFile
    path: root.runtimeDir + "/status.json"
    watchChanges: false
    printErrors: false
    onLoaded: { root.statusNew = text(); root.readStatus(root.fresher(root.statusNew, root.statusOld)) }
    onLoadFailed: { root.statusNew = ""; root.readStatus(root.statusOld) }
  }
  // Where a service up to 1.8.3 writes it: after `omarchy plugin update` this panel is new before the service is
  // (review F-009). Whichever was written last counts.
  FileView {
    id: oldStatusFile
    path: root.stateDir + "/status.json"
    watchChanges: false
    printErrors: false
    onLoaded: root.statusOld = text()
    onLoadFailed: root.statusOld = ""
  }
  property string statusNew: ""
  property string statusOld: ""
  function fresher(a: string, b: string): string { var x = root.parse(a) || {}, y = root.parse(b) || {}; return Number(y.updated) > (Number(x.updated) || 0) ? b : a }

  Timer { interval: 2000; running: true; repeat: true; triggeredOnStart: true; onTriggered: { if (root.runtimeDir !== root.stateDir) oldStatusFile.reload(); statusFile.reload() } }
  // What the status file does not hold: the "now" mark on the curve, a new day, the sun times.
  Timer { interval: 30000; running: root.opened; repeat: true; onTriggered: root.refresh() }
  Timer { interval: 1000; running: root.opened && root.remaining > 0; repeat: true; onTriggered: root.remaining = Math.max(0, root.remaining - 1) }
  Timer { interval: 1000; running: root.opened && root.holdRemaining > 0; repeat: true; onTriggered: root.holdRemaining = Math.max(0, root.holdRemaining - 1) }
  // Asked once when the bar loads the panel, and again every few seconds while something is left to do.
  Timer { interval: 3000; running: !root.setupChecked || root.setup !== ""; repeat: true; triggeredOnStart: true; onTriggered: root.checkSetup() }
  // `omarchy plugin update` does not reload the panel: opening it asks again (Antigravity F-002).
  function checkSetup() { if (!setupCheck.running && !root.setupStarting) { setupCheck.seq = root.setupSeq; setupCheck.running = true } }
  Timer { id: noteTimer; interval: 6000; onTriggered: root.note = "" }
  // Suggestions come from the place list on this computer, once typing pauses for a moment.
  Timer { id: liveTimer; interval: 150; onTriggered: root.suggest(locationField.text) }
  // A search gives up after 20 seconds in Sunshift itself; this is the panel's own limit on top (F-015).
  Timer { id: searchLimit; interval: 25000; onTriggered: root.searchOverdue() }
  // The first search after an install or a new place list waits for the list's index to be built (IMP-01): that is
  // no network problem, so the limit starts again once it is done.
  readonly property string preparing: "Preparing the place list on this computer, once per version …"
  function searchOverdue() { if (!searchProc.running) return; if (prepareProc.running) { root.say(root.preparing, false); searchLimit.restart(); return }; root.searchSeq++; searchProc.running = false; root.say("Location search took too long. Check your connection and try again. Your saved location is unchanged.", true) }

  Process {
    id: setupCheck
    property int seq: 0
    // A check that was stale when it ended makes way for a fresh one.
    onRunningChanged: if (!running && setupCheck.seq !== root.setupSeq) root.checkSetup()
    command: ["bash", root.here + "installer/panel-check.sh"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: { if (root.setupStarting || setupCheck.seq !== root.setupSeq) return; root.setup = text.trim(); root.setupChecked = true }
    }
  }

  Process {
    id: setupProc
    command: ["bash", root.here + "installer/setup.sh"]
    onExited: function(exitCode) { if (exitCode !== 0) root.say("Setup could not start (systemd-run failed).", true) }
    // Also when it could not be started at all.
    onRunningChanged: if (!running) { root.setupStarting = false; root.checkSetup() }
  }

  function setupText(state: string): string { return state === "setup" ? "Sunshift is not set up yet. Set up starts its background service and puts it in the place of Omarchy's night light: the menu entry, the night-light command and the bar indicator. Undo it with uninstall.sh in ~/.local/share/sunshift." : state === "update" ? "The panel was updated. Set up brings the background service to the same version; your settings stay." : state === "twice" ? "Sunshift is in the bar twice. Set up keeps this copy and removes the one from an earlier install.sh." : state === "failed" ? "Setup did not finish. What went wrong is in ~/.local/state/sunshift/setup.log." : state === "running" ? "Setting up … the bar may restart." : "" }

  Process {
    id: infoProc
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var d = root.parse(text)
        if (!d) return
        if (d.ok === false) { root.say(d.error, true); return }
        if (d.config) d.config = root.withPending(d.config, actionProc.parts.done ? null : actionProc.changes, root.queue)
        root.info = d
        root.remaining = Number(d.remaining) || 0
        root.holdRemaining = d.profile && Number(d.profile.remaining) > 0 ? Number(d.profile.remaining) : 0
      }
    }
    onRunningChanged: if (!running && root.refreshAgain) { root.refreshAgain = false; root.refresh() }
  }

  // ------------------------------------------------------------ changing
  // One sunshift command at a time; the panel reads everything again after each.
  function run(args, okText, locates, changes) {
    // Before the setup there is no sunshift command: say so instead of a failure (Antigravity F-006).
    if (root.unready) { root.say("Set up Sunshift first (the button at the top).", true); return }
    root.queue = root.queue.concat([{ args: args, okText: okText || "", locates: !!locates, changes: changes || null }])
    root.next()
  }

  function next() {
    if (actionProc.running || !actionProc.parts.done || root.queue.length === 0) return
    var job = root.queue[0]
    root.queue = root.queue.slice(1)
    actionProc.okText = job.okText
    actionProc.locates = job.locates
    actionProc.changes = job.changes
    actionProc.parts = ({})
    actionProc.command = [root.bin].concat(job.args)
    actionProc.running = true
  }

  // Shows the change at once; a rejected change comes back with the next read.
  function change(changes, okText, locates) {
    if (!root.loaded) return  // cfg is still empty: a click would save made-up values
    root.info = Object.assign({}, root.info, { config: Object.assign({}, root.cfg, changes) })
    root.run(["set", JSON.stringify(changes)], okText, locates, changes)
  }
  // Changes still waiting in the queue, or being saved, stay on top of what a read in between brings (review of
  // 1.9.2): it would show the old values, and a search would go to OpenStreetMap after the switch was turned off.
  function withPending(config, running, queue) { var c = Object.assign({}, config); [running].concat(queue.map(function (j) { return j.changes })).forEach(function (ch) { if (ch) Object.assign(c, ch) }); return c }

  function pause(minutes) { root.run(["pause", "--minutes", String(minutes)], "Paused · the filter fades out") }
  // The hold slider before a hold: the screen's colour now, on the slider's steps (4000 K before the first read).
  // With Fade through twilight the morning starts at dawn and the evening fades until dusk: the detail line names them
  // (review 04.12., F-002), so "Day starts 04:48" does not stand beside a sunrise at 05:29 alone.
  function twilightText(name: string, time: string, lead: string): string { return root.cfg.twilight && time ? (lead ? lead + "until " : "from ") + name + " " + time + (lead ? "" : " · ") : "" }
  // With Fade through twilight, the fade slider says how long tonight's fade lasts, or that its minutes count (FEAT-001).
  function fadeOverride(tw, on: bool): string { return !on ? "" : tw && tw.evening ? "twilight · " + tw.evening + " min today" : "no twilight today · these minutes" }
  // A held colour's name carries its Kelvin, which the tooltip names anyway (review 04.12., F-008).
  function profileLabel(p: string): string { return p.replace(/^Hold \d+ K$/, "Hold") }
  // The curve for screen readers: the day, the night, the colour planned now and, in a pause or a profile, the screen's (Codex on 1.9.2, F-005).
  // The day's times are where the curve holds the day colour itself, not where it comes close (Codex on 1.9.2, F-006).
  function curveText(pts, now, shown, stopped) { if (!pts || pts.length < 2) return "Today's colour curve is not read yet."; var n = pts.length, step = 1440 / (n - 1), hi = Math.max.apply(null, pts), lo = Math.min.apply(null, pts), from = -1, to = -1; for (var j = 0; j < n - 1; j++) { if (pts[j] < hi) continue; if (pts[j === 0 ? n - 2 : j - 1] < hi) from = j; if (pts[j + 1] < hi) to = j } function at(j) { var t = Math.round(j * step) % 1440; return root.pad(Math.floor(t / 60)) + ":" + root.pad(t % 60) } var m = Math.max(0, Math.min(1440, Number(now) || 0)), i = Math.min(n - 1, Math.floor(m / step)), k = Math.round(i + 1 < n ? pts[i] + (pts[i + 1] - pts[i]) * (m / step - i) : pts[i]); return "Day colour " + hi + " K" + (from >= 0 && to >= 0 ? " from " + at(from) + " to " + at(to) + ", night " + lo + " K" : hi > lo + 50 ? ", night " + lo + " K" : " all day") + ". Planned now " + k + " K" + (!stopped && shown > 0 && Math.abs(shown - k) > 50 ? ", the screen shows " + shown + " K" : "") + "." }
  function holdStart(t, r) { return t > 0 ? Math.min(r.maximum, Math.max(r.minimum, Math.round(t / r.step) * r.step)) : 4000 }
  // The choice before a hold is used up by it (F-005); the panel shows the hold at once, the next read fills in its end.
  function hold(length) { var k = holdBlock.kelvin; holdBlock.chosen = 0; root.info = Object.assign({}, root.info, { profile: { key: "hold", name: "Hold " + k + " K", temperature: k, until: length[1] === "0" ? -1 : 0, until_text: "", remaining: 0 } }); root.run(["hold", String(k)].concat(length), "Holding " + k + " K") }
  function chooseMode(mode) {
    if (!root.loaded) return
    if (mode === root.cfg.mode) return
    if (mode === "solar" && !root.cfg.location) {
      root.editingLocation = true
      root.say("Choose your location first, then sun times switch on.", false)
      return
    }
    root.change({ mode: mode }, mode === "solar" ? "Sun times on" : "Fixed times on · location and offsets kept")
  }

  function clean(text) { return String(text || "").split(/\s+/).filter(function(w) { return w }).join(" ") }

  // Every word has a digit (or the Dutch "1012 JS"): a postal code, suggested from 3 characters on.
  function postal(text) { var w = root.clean(text).split(/[ ,]+/).filter(function(x) { return x }); return (w.length === 2 && /^\d{4}$/.test(w[0]) && /^[A-Za-z]{2}$/.test(w[1])) || (w.length > 0 && w.every(function(x) { return /\d/.test(x) })) }

  function shortest(text: string): int { return root.postal(text) ? 3 : 2 }

  function typed() {
    root.picked = -1  // the pick belonged to the text before: Enter searches for the new one
    root.live = true
    root.searchedOnline = false
    root.missedOffline = false
    root.results = []  // results for the text before must not be chosen any more, by click or key (F-007)
    // A search for the text before stops: it would block suggestions and Enter for up to 20 seconds (review F-003).
    if (searchProc.running) { root.searchSeq++; searchProc.running = false; searchLimit.stop(); root.searching = false; if (/^(Searching|Preparing)/.test(root.note)) root.note = "" }
    if (root.clean(locationField.text).length < root.shortest(locationField.text)) { liveTimer.stop(); return }
    liveTimer.restart()
  }

  function suggest(text) {
    if (root.unready || root.setup === "update") return
    var query = root.clean(text)
    if (!root.live || root.searching || query.length < root.shortest(query) || liveProc.running) return
    root.liveQuery = query
    // Said out loud, as for Enter: a program up to 1.8.1 went online here too, and one older than 1.9.1 refuses it.
    liveProc.command = [root.bin, "locate", "--live", "--offline", "--", query]
    liveProc.running = true
  }

  // Arrow keys in the location field: down from the text picks the first result, up from the first goes back.
  function stepPick(picked: int, count: int, delta: int): int { return count ? Math.max(-1, Math.min(count - 1, picked + delta)) : -1 }

  // Enter takes the result picked with the arrow keys, else it searches for the text.
  // How far the panel scrolls so a row from top to top + height is in view; a row already in view leaves it.
  function scrollFor(top: real, height: real, view: real, size: real): real { return top < view ? top : (top + height > view + size ? top + height - size : view) }

  // The wheel over a slider scrolls the panel: where the view is then. One notch (120) is three lines of 24 px,
  // a touchpad's pixels count as they are.
  // The list's own scrolling beside a slider is animated; an animation still running is stopped, or it would
  // write over the place set here and the panel would jerk back and forth.
  function wheelScroll(view: real, pixels: real, angle: real, content: real, size: real): real { return Math.max(0, Math.min(Math.max(0, content - size), view - (pixels || angle * 0.6))) }
  function wheelOverSlider(wheel) { if (root.sliderHeld || (!wheel.pixelDelta.y && !wheel.angleDelta.y)) return; var f = scrollArea.contentItem; f.cancelFlick(); f.contentY = root.wheelScroll(f.contentY, wheel.pixelDelta.y, wheel.angleDelta.y, panelColumn.implicitHeight, scrollArea.height) }

  // A note's short sentence and the rest, all at once: "Show hints" is the one click (the user's choice, 03.12.).
  // Plain text, so an error message from a web service stays text.
  function noteWords(brief: string, more: string): string { return more ? brief + " " + more : brief }

  // Whether the pointer really moved: rows scrolled under a resting pointer do not pick a result.
  function pointerMoved(x: real, y: real): bool { var moved = !root.pointer || root.pointer.x !== x || root.pointer.y !== y; root.pointer = { x: x, y: y }; return moved }

  function accept(text: string) { if (root.picked >= 0 && root.picked < root.results.length) root.choose(root.results[root.picked]); else root.search(text) }

  // What the panel shows counts for the search: the OpenStreetMap switch is saved by a command in the queue, and a
  // search started meanwhile would still read "on" from the settings file (Neon on 1.9.2, F-001).
  function searchFlags(online: bool, osm: bool) { return online ? (osm ? ["--online"] : ["--online", "--no-osm"]) : ["--offline"] }

  function search(text, online) {
    if (root.unready) { root.say("Set up Sunshift first (the button at the top).", true); return }
    if (root.setup === "update") { root.say("Update Sunshift first (Set up, at the top).", true); return }
    if (searchProc.running) return
    liveTimer.stop()
    root.live = false
    root.searching = true
    root.searchedOnline = !!online
    root.missedOffline = false
    root.results = []
    root.say(prepareProc.running ? root.preparing : online ? "Searching online …" : "Searching …", false)
    searchProc.query = root.clean(text)
    // Said out loud: a program older than the panel (until Set up updates it) refuses --offline instead of going online.
    searchProc.command = [root.bin, "locate"].concat(root.searchFlags(!!online, !!root.cfg.osm_search), ["--", String(text || "")])
    searchProc.seq = ++root.searchSeq
    searchProc.running = true
    searchLimit.restart()
  }

  // A search still running would save its answer after the forgetting (review F-002): it stops first.
  function forgetSearches() { if (searchProc.running) { root.searchSeq++; searchProc.running = false; searchLimit.stop(); root.searching = false }; root.run(["locate", "--forget"], "Saved online searches removed") }

  function setAutoLocate(on) {
    // Before the first load, or while the setup is not done (run() refuses then), a click would stay "locating" (CodeRabbit).
    if (!root.loaded || root.unready || on === !!root.cfg.auto_locate || root.locating) return
    root.locating = on
    if (on) root.say("Finding this place via Wi-Fi …", false)
    // The lookup names the town from the place list but never builds its index (the queue waits for it): beside it.
    if (on && !prepareProc.running) prepareProc.running = true
    root.change({ auto_locate: on }, on ? "Wi-Fi location on · sun times follow this place" : "Wi-Fi location off · saved location kept", on)
  }

  // The Wi-Fi note. What is sent stands in the short sentence while it is on, and one click away while it is off.
  function locatedBrief() {
    if (root.locating) return "Finding this place via Wi-Fi …"
    if (!root.cfg.auto_locate) return "Off: nothing about your surroundings leaves this computer."
    var sent = "On: nearby Wi-Fi router addresses and signal strengths go to BeaconDB."
    if (!root.located.time) return sent
    var when = Qt.formatTime(new Date(root.located.time * 1000), "hh:mm")
    return sent + " " + (root.located.error ? "Last try " + when + ": " + root.located.error : "Last found " + when + ".")
  }

  function locatedMore() {
    if (root.locating) return ""
    return (root.cfg.auto_locate ? "They are sent" : "On sends nearby Wi-Fi router addresses and signal strengths to BeaconDB")
      + " when you log in and every 12 hours, after a failed try every 15 minutes. Network names are not sent."
  }

  function choose(location) {
    root.editingLocation = false  // closing the search clears its results
    root.change({ location: location, mode: "solar" }, "Location saved · sun times on")
  }

  Process {
    id: actionProc
    property string okText: ""  // shown on success, unless the command's answer brings its own "note"
    property bool locates: false  // this command is the Wi-Fi lookup the panel waits for
    property var changes: null  // the settings this command saves, until its answer is in
    // The command's output, error text and exit code come in any order: the message waits for all three, so a
    // failure is never covered by the success text, and the next command waits for the message.
    property var parts: ({ done: true })
    function arrived(part, value) {
      if (actionProc.parts.done) return
      var o = Object.assign({}, actionProc.parts)
      o[part] = value
      actionProc.parts = o
      var said = root.outcome(o, actionProc.okText)
      if (!said) return
      actionProc.parts = ({ done: true })
      settleTimer.stop()
      if (said.text) root.say(said.text, said.error)
      if (actionProc.locates) root.locating = false
      root.refresh()
      statusFile.reload()
      root.next()
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: actionProc.arrived("out", text)
    }
    stderr: StdioCollector {
      waitForEnd: true
      onStreamFinished: actionProc.arrived("err", text)
    }
    onExited: function(exitCode) { actionProc.arrived("code", exitCode) }
    // A command that could not start leaves parts out: fill them in after a while, so the queue goes on.
    // When everything came in before `running` turned false, next() found the process still running: go on now.
    onRunningChanged: if (!running) { if (actionProc.parts.done) root.next(); else settleTimer.restart() }
  }

  Timer {
    id: settleTimer
    interval: 2000
    onTriggered: {
      for (const [part, value] of [["out", ""], ["err", ""], ["code", -1]])
        if (!actionProc.parts.done && !(part in actionProc.parts)) actionProc.arrived(part, value)
    }
  }

  Process {
    id: searchProc
    property int seq: 0  // the search this run answers; closing the search counts on, so a late answer is dropped
    property string query: ""  // the text it searched for: an answer to other text is not shown (F-007)
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        root.searching = false
        searchLimit.stop()
        if (searchProc.seq !== root.searchSeq) return  // the search was closed meanwhile, also when it is open again
        if (root.live || searchProc.query !== root.clean(locationField.text)) { if (/^(Searching|Preparing)/.test(root.note)) root.note = ""; liveTimer.restart(); return }  // typed on meanwhile: the answer is stale, suggest for the new text
        var d = root.parse(text)
        if (!d) { root.say("Location search failed.", true); return }
        if (d.ok === false) { root.say(d.error, true); return }
        root.results = d.results || []
        if (d.online) root.searchedOnline = true  // the answer holds the network's: no second "Search online" (review F-002)
        // Enter searches only this computer (marketplace review of 1.8.7): a miss there offers the network instead.
        root.missedOffline = !root.results.length && !d.online
        root.say(root.results.length ? (root.searchedOnline ? "Choose a result. Sun times are then calculated on this computer." : "Choose a result. Not listed? Search online.") : root.missedOffline ? "Not in the place list on this computer. Search online?" : "No results. Try a town name or postal code.", false)
      }
    }
    // Also when the command could not be started at all.
    onRunningChanged: if (!running) { root.searching = false; searchLimit.stop() }
  }

  // Once the index is there: suggestions go on, a search that waited for it gets its whole time limit for the network
  // (review F-006), and the suggested place is worked out again with the place list's time zone (review F-003).
  Process { id: prepareProc; command: [root.bin, "locate", "--prepare"]; onRunningChanged: if (!running) { if (root.live) liveTimer.restart(); if (searchProc.running) searchLimit.restart(); if (root.opened && !root.cfg.location) root.refresh() } }

  Process {
    id: liveProc
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var d = root.parse(text)
        // Show only answers to what is in the field now; a newer text asks again.
        if (root.live && d && d.ok && root.liveQuery === root.clean(locationField.text)) root.results = d.results || []
      }
    }
    onRunningChanged: if (!running && root.live && root.liveQuery !== root.clean(locationField.text)) liveTimer.restart()
  }

  // ------------------------------------------------------------ ipc
  ShellIpc {
    target: "sunshift"

    function state(): string {
      return JSON.stringify({
        opened: root.opened,
        loaded: root.loaded,
        temperature: root.temperature,
        mode: root.cfg.mode,
        place: root.placeName(),
        curvePoints: (root.info.curve || []).length,
        paused: !!root.info.paused,
        remaining: root.remaining,
        barError: root.barError,
        barPaused: root.barPaused,
        stopped: root.stopped,
        note: root.note,
        panelHeight: panel.height,
        contentHeight: panel.wantedHeight,
        eveningButtons: eveningRow.visible ? (eveningRow.today ? 2 : 1) : 0,
        untilText: String(root.info.until_text || ""),
        barPhase: root.barPhase,
        barBrightness: root.barBrightness,
        barProfile: root.barProfile,
        profileButtons: root.showProfiles ? profileRepeater.count : 0,
        barIcon: button.text.codePointAt(0).toString(16),
        suggestion: root.info.suggestion ? String(root.info.suggestion.name) : "",
        suggestionShown: suggestionRow.visible,
        suggestionHeight: suggestionRow.height,
        wifiSwitch: wifiRow.visible,
        fullscreenSwitch: fullscreenRow.visible,
        fullscreenOn: !!root.cfg.pause_fullscreen,
        pauseApps: appsRepeater.count,
        wifiSwitchHeight: wifiRow.height,
        wifiOn: !!root.cfg.auto_locate,
        hints: root.hints,
        scroll: { y: scrollArea.contentItem.contentY, content: scrollArea.contentItem.contentHeight, view: scrollArea.height, column: panelColumn.implicitHeight, on: scrollArea.contentItem.interactive },
        locating: root.locating,
        editing: root.editingLocation,
        live: root.live,
        searchOnline: root.editingLocation && root.canSearchOnline,
        forgetSearches: root.editingLocation && root.canForget,
        osmOn: !!root.cfg.osm_search,
        results: root.results.map(function(r) { return r.name }),
        picked: root.picked
      })
    }
    function pause(minutes: string): string { var m = parseInt(minutes, 10); root.pause(isNaN(m) || m < 0 ? 60 : m); return "ok" }
    function resume(): string { root.run(["resume"], "Filter returns gradually"); return "ok" }
    function evening(which: string): string { root.run([which === "tomorrow" ? "tomorrow" : "evening"], ""); return "ok" }
    function quit(): string { root.run(["quit"], "Sunshift is off · all screens neutral"); return "ok" }
    function start(): string { root.run(["start"], "Sunshift is on again"); return "ok" }
    // Types into the location search as a user would, for scripts and checks without a screenshot.
    function typeLocation(text: string): string {
      root.open(); root.editingLocation = true; locationField.text = text; root.typed(); return "ok"
    }
    // Presses Down, Up or Enter in the location search, the way the field's own key handlers do.
    function locationKey(name: string): string {
      if (name === "down" || name === "up") { root.picked = root.stepPick(root.picked, root.results.length, name === "down" ? 1 : -1); return "ok" }
      if (name === "enter") { root.accept(locationField.text); return "ok" }
      if (name === "online") { root.search(locationField.text, true); return "ok" }
      return "Use: down, up, enter or online"
    }
    // Turns the wheel over a slider by so many pixels, for checks without a screenshot.
    function wheel(pixels: string): string { root.wheelOverSlider({ pixelDelta: { y: parseInt(pixels, 10) || 0 }, angleDelta: { y: 0 } }); return "ok" }
    // Starts the list's own animated scrolling, as the wheel beside a slider does, for the same checks.
    function flick(velocity: string): string { scrollArea.contentItem.flick(0, parseInt(velocity, 10) || 0); return "ok" }
    function open() { root.open() }
    function close() { root.close() }
    function toggle() { root.toggle() }
    function show() { root.open() }
    function hide() { root.close() }
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  onOpenedChanged: if (opened) { root.refresh(); root.checkSetup(); root.note = ""; root.settingsOpen = false; root.prepareFirstPlace() } else root.editingLocation = false
  onLoadedChanged: root.prepareFirstPlace()
  // No place yet: the suggestion's time zone comes from the place list, whose index is built now (review F-003).
  function prepareFirstPlace() { if (root.opened && root.loaded && !root.cfg.location && !root.unready && !prepareProc.running) prepareProc.running = true }
  onResultsChanged: root.picked = -1
  // A chosen result or Cancel hides the focused field: give the keys back, so Esc and Tab still work.
  onEditingLocationChanged: if (!editingLocation) { root.searchSeq++; searchProc.running = false; liveProc.running = false; searchLimit.stop(); liveTimer.stop(); root.live = false; root.searchedOnline = false; root.missedOffline = false; root.results = []; if (root.opened) keyCatcher.forceActiveFocus() }
  onInfoChanged: curve.requestPaint()
  onFgChanged: curve.requestPaint()
  onAccentChanged: curve.requestPaint()
  onTemperatureChanged: curve.requestPaint()

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.stopped ? "\uf011" : root.barError !== "" ? "\uf071" : (root.barPaused ? "\uf04c" : root.barProfile !== "" ? "\uf0eb" : root.phaseIcon(root.barPhase))
    active: root.barError !== "" || root.stoppedError !== ""
    tooltipText: root.opened ? "" : root.unready ? "Sunshift · " + (root.setup === "running" ? "setting up …" : root.setup === "failed" ? "setup did not finish" : "not set up yet") + "\nClick: open" : root.stopped ? "Sunshift · off" + (root.stoppedError ? " · " + root.stoppedError : "") + "\nRight-click: start" : root.canStart ? "Sunshift · not running\nRight-click: start" : "Sunshift · " + (root.barError !== "" ? root.barError : (root.barPaused ? "paused" + root.appTip(root.barApp) : (root.barProfile !== "" ? root.profileLabel(root.barProfile) + " · " : "") + root.barTemperature + " K" + (root.barPhase ? " · " + root.phaseName(root.barPhase) : "") + root.brightnessTip(root.barBrightness)))
      + "\nRight-click: pause 1 hour / resume"
    onPressed: function(b) {
      // `toggle` also starts Sunshift again after it was quit or died.
      // Before the setup there is no sunshift command yet: both buttons open the panel with its Set up button (F-006).
      if (b === Qt.RightButton && !root.unready) root.run(["toggle"], root.canStart ? "Sunshift is on again" : "")
      else root.toggle()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(380))
    // No cap of our own: the panel grows to its content and only the screen limits it.
    // One sum for the panel and for state(), the message below the list included (Antigravity WIP F-004).
    readonly property real wantedHeight: panelColumn.implicitHeight + (noteText.visible ? noteText.implicitHeight + Style.space(8) : 0)
    contentHeight: panel.fittedContentHeight(panel.wantedHeight)

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      // ---------- What just happened ----------
      // Below the scrolling part, so a message is seen however far down the panel reaches (seen 28.11.: at the
      // end of the list it sat under the screen's edge).
      Text {
        id: noteText
        visible: root.note !== ""
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        textFormat: Text.PlainText
        text: root.note
        color: root.noteError ? Commons.Color.urgent : root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: true
        wrapMode: Text.WrapAtWordBoundaryOrAnywhere  // a window class can be long and without spaces (Antigravity F-001)
      }

      ScrollView {
        id: scrollArea
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.bottom: noteText.visible ? noteText.top : parent.bottom
        anchors.bottomMargin: noteText.visible ? Style.space(8) : 0
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical.policy: panelColumn.implicitHeight > height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff
        Binding {
          target: scrollArea.contentItem
          property: "interactive"
          value: panelColumn.implicitHeight > scrollArea.height && !root.sliderHeld
        }
        // When the message goes and the list grows (or the list shrinks), a scrolled list could stay cut off at the
        // top with no scroll bar left to fix it: bring it back into bounds (Antigravity WIP F-002).
        function keepInBounds() {
          const flick = scrollArea.contentItem
          if (!flick || flick.contentY === undefined) return
          const y = Math.max(0, Math.min(flick.contentY, panelColumn.implicitHeight - scrollArea.height))
          if (y !== flick.contentY) flick.contentY = y
        }
        onHeightChanged: scrollArea.keepInBounds()
        Connections {
          target: panelColumn
          function onImplicitHeightChanged() { scrollArea.keepInBounds() }
        }

        Column {
          id: panelColumn
          width: scrollArea.availableWidth
          spacing: Style.space(12)

          // ---------- Set up (only after `omarchy plugin add`) ----------
          Column {
            visible: root.setup !== ""
            width: parent.width
            spacing: Style.space(8)

            Text {
              textFormat: Text.PlainText
              text: root.setupText(root.setup)
              color: root.setup === "failed" ? Commons.Color.urgent : root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.Wrap
              width: parent.width
            }

            PanelButton {
              visible: root.setup !== "running"
              width: parent.width
              text: root.setup === "failed" ? "Try again" : "Set up Sunshift"
              active: true
              tooltipText: "Runs install.sh from " + root.here
              onClicked: { root.setupSeq++; root.setupStarting = true; root.setup = "running"; setupProc.running = true }
            }
          }

          // ---------- Hero: moon or sun · title/status · Kelvin ----------
          Item {
            width: parent.width
            implicitHeight: Math.max(heroIcon.implicitHeight, heroLabels.implicitHeight, heroKelvin.implicitHeight)

            Text {
              id: heroIcon
              textFormat: Text.PlainText
              text: root.stopped ? "\uf011" : root.phaseIcon(root.info.phase || root.barPhase)
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.display
              width: Style.space(28)
              horizontalAlignment: Text.AlignHCenter
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
            }

            Column {
              id: heroLabels
              anchors.left: heroIcon.right
              anchors.leftMargin: Style.space(12)
              anchors.right: heroKelvin.left
              anchors.rightMargin: Style.space(10)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(2)

              Text {
                text: "Sunshift"
                color: root.fg
                font.family: root.fontFamily
                font.pixelSize: Style.font.title
                font.bold: true
                elide: Text.ElideRight
                width: parent.width
              }

              Text {
                textFormat: Text.PlainText
                text: String(root.stopped ? (root.stoppedError ? "Off · " + root.stoppedError : "Off · all screens neutral") : (root.info.error || root.barError || (root.loaded ? root.info.status : "Reading …"))).toUpperCase()
                color: (root.stopped ? root.stoppedError : root.info.error || root.barError) ? Commons.Color.urgent : root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                font.bold: true
                font.letterSpacing: 1.2
                // Colours that were not reset: in full, with the command that mends it (Neon on 1.9.2, F-008).
                wrapMode: root.stopped && root.stoppedError ? Text.WordWrap : Text.NoWrap
                elide: root.stopped && root.stoppedError ? Text.ElideNone : Text.ElideRight
                width: parent.width
              }
            }

            Text {
              id: heroKelvin
              textFormat: Text.PlainText
              text: root.temperature > 0 ? root.temperature + "K" : "—"
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.displayLarge
              font.bold: true
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
            }
          }

          // ---------- Today's curve ----------
          Canvas {
            id: curve
            width: parent.width
            height: Style.space(76)
            Accessible.role: Accessible.Graphic
            Accessible.name: "Today's colour curve"
            Accessible.description: root.curveText(root.info.curve, root.info.now_minute, root.temperature, root.stopped)
            onWidthChanged: requestPaint()
            onHeightChanged: requestPaint()

            onPaint: {
              var ctx = getContext("2d")
              ctx.reset()
              var pts = root.info.curve || []
              var labelHeight = Style.font.caption + Style.space(6)
              var left = Style.space(6), right = width - Style.space(6)
              var top = Style.space(6), bottom = height - labelHeight
              function x(minute) { return left + (right - left) * minute / 1440 }
              function y(kelvin) { return bottom - (kelvin - 1800) / 4700 * (bottom - top) }

              ctx.lineWidth = 1
              ctx.strokeStyle = root.css(root.fg, 0.12)
              ctx.beginPath()
              for (var m = 0; m <= 1440; m += 360) {
                ctx.moveTo(Math.round(x(m)) + 0.5, top)
                ctx.lineTo(Math.round(x(m)) + 0.5, bottom)
              }
              ctx.stroke()

              if (pts.length > 1) {
                var step = 1440 / (pts.length - 1)  // minutes between points: 5 since 1.8.4, 15 before
                ctx.beginPath()
                for (var i = 0; i < pts.length; i++) {
                  if (i === 0) ctx.moveTo(x(0), y(pts[0]))
                  else ctx.lineTo(x(i * step), y(pts[i]))
                }
                ctx.lineWidth = 2
                ctx.strokeStyle = root.css(root.accent, 1)
                ctx.stroke()
                ctx.lineTo(x(1440), bottom)
                ctx.lineTo(x(0), bottom)
                ctx.closePath()
                ctx.fillStyle = root.css(root.accent, 0.10)
                ctx.fill()

                var now = Math.max(0, Math.min(1440, Number(root.info.now_minute) || 0))
                var at = Math.min(pts.length - 1, Math.floor(now / step))
                var kelvin = at + 1 < pts.length ? pts[at] + (pts[at + 1] - pts[at]) * (now / step - at) : pts[at]
                ctx.fillStyle = root.css(root.fg, 1)
                ctx.beginPath()
                ctx.arc(x(now), y(kelvin), Style.space(4), 0, Math.PI * 2)
                ctx.fill()
                // A pause or a profile: a ring where the screen really is (IMP-06).
                var shown = root.temperature
                if (!root.stopped && shown > 0 && Math.abs(shown - kelvin) > 50) {
                  ctx.lineWidth = 2
                  ctx.strokeStyle = root.css(root.fg, 1)
                  ctx.beginPath()
                  ctx.arc(x(now), y(Math.max(1800, Math.min(6500, shown))), Style.space(4), 0, Math.PI * 2)
                  ctx.stroke()
                }
              }

              ctx.fillStyle = root.css(root.fg, 0.55)
              ctx.font = Style.font.caption + "px \"" + root.fontFamily + "\""
              ctx.textBaseline = "bottom"
              var labels = ["00", "06", "12", "18", "24"]
              for (var j = 0; j < labels.length; j++) {
                ctx.textAlign = j === 0 ? "left" : (j === labels.length - 1 ? "right" : "center")
                ctx.fillText(labels[j], j === 0 ? left : (j === labels.length - 1 ? right : x(j * 360)), height)
              }
            }
          }

          // The place's clock is not this computer's (a trip): the curve and every time in the panel follow the place
          // (IMP-05), so this stands under the curve, not in the folded settings (review F-004).
          Text {
            visible: !!root.info.zone_hint
            width: parent.width
            textFormat: Text.PlainText
            text: String(root.info.zone_hint || "")
            color: root.fg
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }

          // ---------- Pause ----------
          PanelSeparator { foreground: root.fg }

          Column {
            width: parent.width
            spacing: Style.space(10)

            SectionHead {
              title: "PAUSE"
              value: root.stopped ? "SUNSHIFT IS OFF" : root.info.paused
                ? (Number(root.info.until) === -1 ? "UNTIL YOU RESUME" : root.clock(root.remaining) + " · " + String(root.info.until_text).toUpperCase())
                : (root.info.app ? "WHILE " + String(root.info.app).toUpperCase() + " IS IN FRONT" : "FILTER ON")
            }

            PanelButton {
              visible: root.canStart
              width: parent.width
              text: "Start Sunshift"
              active: true
              tooltipText: "Follow your schedule again"
              onClicked: root.run(["start"], "Sunshift is on again")
            }

            Row {
              id: presetRow
              visible: !root.stopped && !root.info.paused
              width: parent.width
              spacing: Style.space(6)
              readonly property real cellWidth: (width - spacing * 2) / 3

              PanelButton { width: presetRow.cellWidth; text: "15 min"; onClicked: root.pause(15) }
              PanelButton { width: presetRow.cellWidth; text: "1 hour"; onClicked: root.pause(60) }
              PanelButton { width: presetRow.cellWidth; text: "3 hours"; onClicked: root.pause(180) }
            }

            // Until the evening starts today, and until it starts tomorrow. After
            // today's evening has begun both mean tomorrow, so only one shows.
            Row {
              id: eveningRow
              visible: !root.stopped && !root.info.paused && !!root.info.tomorrow_sunset
              width: parent.width
              spacing: Style.space(6)
              readonly property bool today: !!root.info.next_sunset_today
              readonly property real cellWidth: today ? (width - spacing) / 2 : width

              PanelButton {
                visible: eveningRow.today
                width: eveningRow.cellWidth
                text: "Until next sunset"
                tooltipText: "Pause until the evening starts today" + (root.info.next_sunset ? " (" + root.info.next_sunset + ")" : "")
                onClicked: root.run(["evening"], "Paused until the evening starts")
              }
              PanelButton {
                width: eveningRow.cellWidth
                text: eveningRow.today ? "Until tomorrow's sunset" : "Until next sunset"
                tooltipText: "Pause until the evening starts tomorrow" + (root.info.tomorrow_sunset ? " (" + root.info.tomorrow_sunset + ")" : "")
                onClicked: root.run(["tomorrow"], "Paused until tomorrow evening")
              }
            }

            Row {
              id: pausedRow
              visible: !root.stopped && !!root.info.paused
              width: parent.width
              spacing: Style.space(6)
              readonly property real cellWidth: (width - spacing * 2) / 3
              readonly property bool timed: Number(root.info.until) !== -1

              PanelButton {
                width: pausedRow.cellWidth
                text: "+5 min"
                enabled: pausedRow.timed
                onClicked: root.run(["extend", "--minutes", "5"], "Pause extended")
              }
              PanelButton {
                width: pausedRow.cellWidth
                text: "+1 hour"
                enabled: pausedRow.timed
                onClicked: root.run(["extend", "--minutes", "60"], "Pause extended")
              }
              PanelButton {
                width: pausedRow.cellWidth
                text: "Resume"
                active: true
                onClicked: root.run(["resume"], "Filter returns gradually")
              }
            }
          }

          // ---------- Profiles ----------
          // One click: a colour (and for some a brightness) until the morning; the schedule stays as it is.
          // Not bound to profileGrid.visible: the grid sits inside this column, so an empty list once (before the first
          // read) hid both for good, and no profile button was ever shown (seen 28.11.).
          PanelSeparator { foreground: root.fg; visible: root.showProfiles }

          Column {
            width: parent.width
            spacing: Style.space(10)
            visible: root.showProfiles

            SectionHead {
              title: "PROFILE"
              value: root.info.profile && !root.holding ? String(root.info.profile.until_text).toUpperCase() : "OFF"
            }

            Grid {
              id: profileGrid
              width: parent.width
              columns: 2
              spacing: Style.space(6)
              readonly property real cellWidth: (width - spacing) / 2

              Repeater {
                id: profileRepeater
                model: root.info.profiles || []

                PanelButton {
                  required property var modelData
                  readonly property bool chosen: !!root.info.profile && root.info.profile.key === modelData.key
                  width: profileGrid.cellWidth
                  text: modelData.name
                  active: chosen
                  tooltipText: chosen ? "Back to your schedule" : root.profileTip(modelData)
                  onClicked: chosen ? root.run(["profile", "off"], "Back to your schedule")
                                    : root.run(["profile", modelData.key], modelData.name + " until the morning")
                }
              }
            }
          }

          // ---------- Hold a colour ----------
          // A colour of your own, day and night, for the lengths a pause has or until you let go (the user's choice,
          // 04.12.). Before a hold the slider only chooses; while one runs, moving it changes the held colour.
          PanelSeparator { foreground: root.fg; visible: !root.stopped }

          Column {
            id: holdBlock
            visible: !root.stopped
            width: parent.width
            spacing: Style.space(10)
            readonly property var range: root.info.hold || ({ minimum: 1800, maximum: 6500, step: 100 })
            readonly property bool timed: root.holding && Number(root.info.profile.until) !== -1
            property int chosen: 0  // the slider's choice before a hold, until the panel closes (F-005); 0: the screen's colour now
            Connections { target: root; function onOpenedChanged() { if (root.opened) holdBlock.chosen = 0 } }
            readonly property int kelvin: root.holding ? Number(root.info.profile.temperature)
                                                       : (chosen || root.holdStart(root.barTemperature, range))

            SliderBlock {
              title: "HOLD"
              unit: "K"
              minimum: holdBlock.range.minimum
              maximum: holdBlock.range.maximum
              step: holdBlock.range.step
              value: holdBlock.kelvin
              override: root.holding ? (holdBlock.timed ? root.clock(root.holdRemaining) + " · " : "") + String(root.info.profile.until_text) : ""
              pick: function(k) {
                if (root.holding) {
                  // Shown at once, not only after the next read (reaudit 05.12., F-004).
                  root.info = Object.assign({}, root.info, { profile: Object.assign({}, root.info.profile, { temperature: k }) })
                  root.run(["hold", "colour", String(k)], "Holding " + k + " K")
                }
                else holdBlock.chosen = k
              }
            }

            Row {
              id: holdRow
              visible: !root.holding
              width: parent.width
              spacing: Style.space(6)
              readonly property real cellWidth: (width - spacing * 2) / 3

              PanelButton { width: holdRow.cellWidth; text: "15 min"; onClicked: root.hold(["--minutes", "15"]) }
              PanelButton { width: holdRow.cellWidth; text: "1 hour"; onClicked: root.hold(["--minutes", "60"]) }
              PanelButton { width: holdRow.cellWidth; text: "3 hours"; onClicked: root.hold(["--minutes", "180"]) }
            }

            // Like the pause's: after today's evening has begun both mean tomorrow, so only one shows.
            Row {
              id: holdEveningRow
              visible: !root.holding && !!root.info.tomorrow_sunset
              width: parent.width
              spacing: Style.space(6)
              readonly property bool today: !!root.info.next_sunset_today
              readonly property real cellWidth: today ? (width - spacing) / 2 : width

              PanelButton {
                visible: holdEveningRow.today
                width: holdEveningRow.cellWidth
                text: "Until next sunset"
                tooltipText: "Hold until the evening starts today" + (root.info.next_sunset ? " (" + root.info.next_sunset + ")" : "")
                onClicked: root.hold(["--until", "evening"])
              }
              PanelButton {
                width: holdEveningRow.cellWidth
                text: holdEveningRow.today ? "Until tomorrow's sunset" : "Until next sunset"
                tooltipText: "Hold until the evening starts tomorrow" + (root.info.tomorrow_sunset ? " (" + root.info.tomorrow_sunset + ")" : "")
                onClicked: root.hold(["--until", "tomorrow"])
              }
            }

            PanelButton {
              visible: !root.holding
              width: parent.width
              text: "Until you let go"
              tooltipText: "Hold this colour day and night until you press Let go"
              onClicked: root.hold(["--minutes", "0"])
            }

            Row {
              id: holdingRow
              visible: root.holding
              width: parent.width
              spacing: Style.space(6)
              readonly property real cellWidth: (width - spacing * 2) / 3

              PanelButton {
                width: holdingRow.cellWidth
                text: "+5 min"
                enabled: holdBlock.timed
                onClicked: root.run(["hold", "extend", "--minutes", "5"], "Hold extended")
              }
              PanelButton {
                width: holdingRow.cellWidth
                text: "+1 hour"
                enabled: holdBlock.timed
                onClicked: root.run(["hold", "extend", "--minutes", "60"], "Hold extended")
              }
              PanelButton {
                width: holdingRow.cellWidth
                text: "Let go"
                active: true
                onClicked: root.run(["hold", "off"], "Back to your schedule")
              }
            }

            Note {
              brief: "One colour of your own, day and night, until the time you pick. Moving the slider while it holds changes the colour, not the end."
              more: "A pause still shows true colours. A profile takes the hold's place, and a hold the profile's. Brightness stays with its slider."
            }
          }

          // ---------- True colours: apps and full screen ----------
          PanelSeparator { visible: !root.stopped; foreground: root.fg }

          Column {
            id: appsBlock
            visible: !root.stopped
            width: parent.width
            spacing: Style.space(6)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: "Pause for apps"
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
            }

            Repeater {
              id: appsRepeater
              model: root.cfg.pause_apps || []

              Item {
                id: appRow
                required property var modelData
                width: appsBlock.width
                implicitHeight: Math.max(appName.implicitHeight, removeButton.implicitHeight)

                Text {
                  id: appName
                  anchors.left: parent.left
                  anchors.right: removeButton.left
                  anchors.rightMargin: Style.space(6)
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  text: appRow.modelData
                  color: root.fg
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  elide: Text.ElideRight
                }

                PanelButton {
                  id: removeButton
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  text: "Remove"
                  onClicked: root.run(["app", "remove", "--", appRow.modelData], appRow.modelData + " removed")
                }
              }
            }

            PanelButton {
              width: parent.width
              text: "Add the app in front"
              onClicked: root.run(["app", "add"], "App added · true colours while it is in front")
            }

            Note {
              brief: "True colours while one of these apps is in front."
              more: "For photo editing or films. Add adds the app you used last before opening this panel; only its window class is read, never its title."
            }
          }

          Column {
            id: fullscreenRow
            visible: !root.stopped
            width: parent.width
            spacing: Style.space(6)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: "Pause in full screen"
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
            }

            Row {
              id: fullscreenButtons
              width: parent.width
              spacing: Style.space(6)
              readonly property real cellWidth: (width - spacing) / 2

              PanelButton {
                width: fullscreenButtons.cellWidth
                text: "Off"
                active: !root.cfg.pause_fullscreen
                onClicked: root.change({ pause_fullscreen: false }, "Full-screen pause off")
              }
              PanelButton {
                width: fullscreenButtons.cellWidth
                text: "On"
                active: !!root.cfg.pause_fullscreen
                onClicked: root.change({ pause_fullscreen: true }, "Full-screen pause on · true colours in full screen")
              }
            }

            Note {
              brief: "On: true colours while a window fills the screen (Super + F)."
              more: "For films and games. Full width and the screensaver do not count."
            }
          }

          // ---------- Quit and hints ----------
          PanelSeparator { foreground: root.fg }

          // From the right: Quit, the settings and the button for the notes (the last two also when Sunshift is off).
          // A Flow, so a narrow panel wraps the buttons instead of cutting them off.
          Flow {
            id: bottomButtons
            width: parent.width
            layoutDirection: Qt.RightToLeft
            spacing: Style.space(6)

            PanelButton {
              visible: !root.stopped
              text: "Quit Sunshift"
              onClicked: root.run(["quit"], "Sunshift is off · all screens neutral")
            }

            // Schedule, colours and location unfold right under these buttons (the user's choice, 02.12.). Shown also
            // for the running location search: one click folds it all, search included.
            PanelButton {
              id: settingsButton
              text: root.settingsShown ? "Hide settings" : "Show settings"
              tooltipText: root.settingsShown ? "" : root.settingsSummary()
              enabled: !root.settingsNeeded
              onClicked: if (root.settingsShown) { root.settingsOpen = false; root.editingLocation = false } else root.settingsOpen = true
            }

            PanelButton {
              text: root.hints ? "Hide hints" : "Show hints"
              tooltipText: "The grey notes under the settings"
              enabled: root.loaded
              onClicked: root.change({ hints: !root.hints }, "")  // no message: the notes appearing or going say it
            }
          }

          // ---------- Settings: schedule, colours, location ----------
          // Set once and rarely changed, so folded away behind "Show settings"; the panel then fits small screens
          // (IMP-08, the user's choice 02.12.: always folded when the panel opens, unfolding under the bottom buttons).
          // Open by itself while there is no place yet, and while the location search runs.
          Column {
            id: settingsBlock
            visible: root.settingsShown
            width: parent.width
            spacing: panelColumn.spacing

            // ---------- Schedule ----------
            PanelSeparator { foreground: root.fg }

            Column {
              width: parent.width
              spacing: Style.space(10)

              SectionHead {
                title: "SCHEDULE"
                value: root.solar ? root.placeName().toUpperCase() : "SAME TIMES EVERY DAY"
              }

              Row {
                id: modeRow
                width: parent.width
                spacing: Style.space(6)
                readonly property real cellWidth: (width - spacing) / 2

                PanelButton {
                  width: modeRow.cellWidth
                  text: "Fixed times"
                  active: root.loaded && !root.solar
                  onClicked: root.chooseMode("manual")
                }
                PanelButton {
                  width: modeRow.cellWidth
                  text: "Sun times"
                  active: root.solar
                  onClicked: root.chooseMode("solar")
                }
              }

              TimeRow {
                label: "Day starts"
                value: root.solar ? (root.sched.morning || "—") : (root.cfg.morning || "—")
                detail: root.solar
                  ? (root.info.sun && root.info.sun.sunrise ? root.twilightText("dawn", root.info.sun.dawn, "") + "sunrise " + root.info.sun.sunrise + " · " + root.offsetText(root.cfg.sunrise_offset) : "no sunrise today · fixed time used")
                  : ""
                step: root.solar ? 30 : 15
                canDown: root.loaded && (!root.solar || Number(root.cfg.sunrise_offset) - 30 >= -360)
                canUp: root.loaded && (!root.solar || Number(root.cfg.sunrise_offset) + 30 <= 360)
                onMoved: function(delta) {
                  if (root.solar) root.change({ sunrise_offset: Number(root.cfg.sunrise_offset) + delta, mode: "solar" }, "Morning offset saved")
                  else root.change({ morning: root.shiftTime(root.cfg.morning, delta) }, "Day start saved")
                }
              }

              TimeRow {
                label: "Evening starts"
                value: root.solar ? (root.sched.evening || "—") : (root.cfg.evening || "—")
                detail: root.solar
                  ? (root.info.sun && root.info.sun.sunset ? "sunset " + root.info.sun.sunset + root.twilightText("dusk", root.info.sun.dusk, " ") + " · " + root.offsetText(root.cfg.sunset_offset) : "no sunset today · fixed time used")
                  : ""
                step: root.solar ? 30 : 15
                canDown: root.loaded && (!root.solar || Number(root.cfg.sunset_offset) - 30 >= -360)
                canUp: root.loaded && (!root.solar || Number(root.cfg.sunset_offset) + 30 <= 360)
                onMoved: function(delta) {
                  if (root.solar) root.change({ sunset_offset: Number(root.cfg.sunset_offset) + delta, mode: "solar" }, "Evening offset saved")
                  else root.change({ evening: root.shiftTime(root.cfg.evening, delta) }, "Evening start saved")
                }
              }

              // With sun times: fade for the minutes of the slider, or through civil twilight, which is longer in summer
              // and in the north (the user's choice, 04.12.).
              Row {
                id: twilightRow
                visible: root.solar
                width: parent.width
                spacing: Style.space(6)
                readonly property real cellWidth: (width - spacing) / 2

                PanelButton {
                  width: twilightRow.cellWidth
                  text: "Fade for set minutes"
                  active: root.loaded && !root.cfg.twilight
                  tooltipText: "The evening fades from sunset for the minutes under Fade, the morning from sunrise"
                  onClicked: if (root.cfg.twilight) root.change({ twilight: false }, "Fades last the minutes under Fade")
                }
                PanelButton {
                  width: twilightRow.cellWidth
                  text: "Fade through twilight"
                  active: !!root.cfg.twilight
                  tooltipText: "The evening fades from sunset until dusk ends, the morning from dawn until sunrise"
                  onClicked: if (!root.cfg.twilight) root.change({ twilight: true }, "Fades follow the twilight")
                }
              }
            }

            // ---------- Colors and fade ----------
            PanelSeparator { foreground: root.fg }

            SliderBlock {
              title: "DAYTIME"
              unit: "K"
              key: "day"
              minimum: 2500
              maximum: 6500
              step: 100
              value: Number(root.cfg.day) || 6500
            }

            SliderBlock {
              title: "EVENING"
              unit: "K"
              key: "night"
              minimum: 1800
              maximum: 6500
              step: 100
              value: Number(root.cfg.night) || 4000
            }

            SliderBlock {
              title: "FADE"
              unit: "min"
              override: root.fadeOverride(root.info.twilight, root.solar && !!root.cfg.twilight)
              key: "transition"
              minimum: 5
              maximum: 180
              step: 5
              value: Number(root.cfg.transition) || 60
            }

            SliderBlock {
              title: "BRIGHTNESS"
              unit: "%"
              key: "brightness"
              override: root.brightnessOverride(root.barProfile, root.barBrightness, Number(root.cfg.brightness) || 100, root.barPaused)
              minimum: 40
              maximum: 100
              step: 5
              value: Number(root.cfg.brightness) || 100
            }

            Note {
              brief: "Lower Kelvin is warmer light. Fade is how long the change takes; with Fade through twilight, dawn and dusk set it, and Fade counts only on days without them."
              more: "Brightness dims below the screen's own minimum, day and night (also Super + brightness keys). Turning a laptop screen above half brightness, or pressing brightness up when it is already at full, sets it back to 100 %."
            }

            // ---------- Location ----------
            PanelSeparator { foreground: root.fg }

            Column {
              width: parent.width
              spacing: Style.space(8)

              Item {
                width: parent.width
                implicitHeight: Math.max(locationHeader.implicitHeight, changeButton.implicitHeight)

                PanelSectionHeader {
                  id: locationHeader
                  text: "LOCATION"
                  foreground: root.fg
                  fontFamily: root.fontFamily
                  anchors.left: parent.left
                  anchors.verticalCenter: parent.verticalCenter
                }

                PanelButton {
                  id: changeButton
                  text: root.editingLocation ? "Cancel" : "Change"
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  onClicked: root.editingLocation = !root.editingLocation
                }
              }

              Text {
                width: parent.width
                textFormat: Text.PlainText
                text: root.cfg.location ? root.cfg.location.name + " · " + root.cfg.location.timezone : "No location chosen. Sun times need one."
                color: root.fg
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
                wrapMode: Text.WordWrap
              }

              Item {
                id: suggestionRow
                visible: !root.cfg.location && !!root.info.suggestion
                width: parent.width
                implicitHeight: Math.max(suggestionText.implicitHeight, useButton.implicitHeight)

                Text {
                  id: suggestionText
                  anchors.left: parent.left
                  anchors.right: useButton.left
                  anchors.rightMargin: Style.space(6)
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  text: root.info.suggestion ? (root.info.suggestion.source === "weather" ? "Suggested from Omarchy's weather: " : "Suggested from your time zone: ") + root.info.suggestion.name : ""
                  color: root.dim
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.bodySmall
                  wrapMode: Text.WordWrap
                }

                PanelButton {
                  id: useButton
                  text: prepareProc.running ? "…" : "Use"
                  enabled: !prepareProc.running  // until the place list can name the suggestion's time zone
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  onClicked: root.choose(root.info.suggestion)
                }
              }

              Item {
                visible: root.editingLocation
                width: parent.width
                implicitHeight: Math.max(locationField.implicitHeight, searchButton.implicitHeight)
                // Opening the search builds the place list's index if this version has none yet (a few seconds, once)
                // while the user types; suggestions stay empty until it is ready.
                onVisibleChanged: if (visible && !prepareProc.running && !root.unready) prepareProc.running = true

                TextField {
                  id: locationField
                  anchors.left: parent.left
                  anchors.right: searchButton.left
                  anchors.rightMargin: Style.space(6)
                  anchors.verticalCenter: parent.verticalCenter
                  placeholderText: "Town or postal code"
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.body
                  foreground: root.fg
                  horizontalPadding: Style.spacing.controlGap
                  verticalPadding: Style.spacing.controlPaddingY
                  onAccepted: root.accept(text)
                  onTextEdited: root.typed()
                  Keys.onDownPressed: root.picked = root.stepPick(root.picked, root.results.length, 1)
                  Keys.onUpPressed: root.picked = root.stepPick(root.picked, root.results.length, -1)
                  Keys.onEscapePressed: root.editingLocation = false
                  // The text of the search before is selected: typing replaces it.
                  onVisibleChanged: if (visible) Qt.callLater(function() { locationField.forceActiveFocus(); locationField.selectAll() })
                }

                PanelButton {
                  id: searchButton
                  text: root.searching ? "…" : "Search"
                  enabled: !root.searching
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  onClicked: root.search(locationField.text)
                }
              }

              Note {
                visible: root.editingLocation
                brief: "A town or postal code is enough, no street address. Suggestions and Enter search a place list on this computer; nothing you type leaves it."
                more: "Only when you press Search online does the typed text go to Open-Meteo" + (root.cfg.osm_search ? " and OpenStreetMap (for a postal code with the country code of your time zone)" : "") + ". Place list: GeoNames (CC BY 4.0)" + (root.cfg.osm_search ? "; online data © OpenStreetMap contributors." : ".")
              }

              Repeater {
                model: root.results  // only filled while the search is open

                CursorSurface {
                  id: resultRow
                  required property var modelData
                  required property int index
                  readonly property bool isPicked: index === root.picked
                  onIsPickedChanged: if (isPicked) { var f = scrollArea.contentItem; f.contentY = root.scrollFor(resultRow.mapToItem(panelColumn, 0, 0).y, height, f.contentY, f.height) }
                  width: panelColumn.width
                  implicitHeight: resultText.implicitHeight + Style.spacing.lg
                  foreground: root.fg
                  hasCursor: resultRow.index === root.picked

                  Text {
                    id: resultText
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.leftMargin: Style.space(6)
                    anchors.rightMargin: Style.space(6)
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: resultRow.modelData.name + "\n" + resultRow.modelData.timezone
                    color: root.fg
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.bodySmall
                    wrapMode: Text.WordWrap
                  }

                  MouseArea {
                    id: resultMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onEntered: { var g = resultMouse.mapToGlobal(resultMouse.mouseX, resultMouse.mouseY); if (root.pointerMoved(g.x, g.y)) root.picked = resultRow.index }
                    onPositionChanged: function(mouse) { var g = resultMouse.mapToGlobal(mouse.x, mouse.y); if (root.pointerMoved(g.x, g.y)) root.picked = resultRow.index }
                    onClicked: root.choose(resultRow.modelData)
                  }
                }
              }

              Row {
                id: searchExtras
                visible: root.editingLocation && (root.canSearchOnline || root.canForget)
                width: parent.width
                spacing: Style.space(6)
                readonly property real cellWidth: (width - spacing) / 2

                PanelButton {
                  id: onlineButton
                  visible: root.canSearchOnline
                  width: searchExtras.cellWidth
                  text: "Search online"
                  onClicked: root.search(locationField.text, true)
                }
                PanelButton {
                  id: forgetButton
                  visible: root.canForget
                  width: searchExtras.cellWidth
                  text: "Forget searches"
                  onClicked: root.forgetSearches()
                }
              }

              Column {
                id: osmRow
                visible: root.editingLocation && root.loaded
                width: parent.width
                spacing: Style.space(6)

                Text {
                  width: parent.width
                  textFormat: Text.PlainText
                  text: "Online search also asks OpenStreetMap"
                  color: root.fg
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.body
                }

                Row {
                  id: osmButtons
                  width: parent.width
                  spacing: Style.space(6)
                  readonly property real cellWidth: (width - spacing) / 2

                  PanelButton {
                    width: osmButtons.cellWidth
                    text: "Off"
                    active: !root.cfg.osm_search
                    enabled: root.loaded
                    onClicked: if (root.cfg.osm_search) root.change({ osm_search: false }, "OpenStreetMap off · online search asks Open-Meteo only")
                  }
                  PanelButton {
                    width: osmButtons.cellWidth
                    text: "On"
                    active: !!root.cfg.osm_search
                    enabled: root.loaded
                    onClicked: if (!root.cfg.osm_search) root.change({ osm_search: true }, "OpenStreetMap on · it finds streets and districts")
                  }
                }

                Note {
                  brief: "OpenStreetMap knows districts and every postal code. On: online searches also go to its Nominatim service."
                  more: "At most one request a second, answers kept for 30 days, as Nominatim asks. Forget searches removes them."
                }
              }
            }

            Column {
              id: wifiRow
              visible: root.loaded && (root.editingLocation || !!root.cfg.auto_locate)  // cfg is empty before: "Off" would show for any setting
              width: parent.width
              spacing: Style.space(6)

              Text {
                width: parent.width
                textFormat: Text.PlainText
                text: "Find location via Wi-Fi"
                color: root.fg
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
              }

              Row {
                id: wifiButtons
                width: parent.width
                spacing: Style.space(6)
                readonly property real cellWidth: (width - spacing) / 2

                PanelButton {
                  width: wifiButtons.cellWidth
                  text: "Off"
                  active: !root.cfg.auto_locate && !root.locating
                  enabled: root.loaded && !root.locating
                  onClicked: root.setAutoLocate(false)
                }
                PanelButton {
                  width: wifiButtons.cellWidth
                  text: root.locating ? "Finding …" : "On"
                  active: !!root.cfg.auto_locate || root.locating
                  enabled: root.loaded && !root.locating
                  onClicked: root.setAutoLocate(true)
                }
              }

              Note {
                visible: root.hints || !!root.cfg.auto_locate || root.locating
                brief: root.locatedBrief()
                more: root.locatedMore()
              }
            }

          }
          // ---------- End of the settings ----------

          Note {
            visible: root.hints && !root.stopped
            brief: "Quit turns the filter off on every screen until you start Sunshift again or log in next time."
          }

          Item {
            width: parent.width
            height: Style.space(4)
          }
        }
      }
    }
  }

  // A section's title on the left and its state on the right; a long state (an app or place name) is cut short
  // before it runs into the title.
  component SectionHead: Item {
    id: head
    property string title: ""
    property string value: ""

    width: parent ? parent.width : 0
    implicitHeight: Math.max(headTitle.implicitHeight, headValue.implicitHeight)

    PanelSectionHeader {
      id: headTitle
      text: head.title
      foreground: root.fg
      fontFamily: root.fontFamily
      anchors.left: parent.left
      anchors.verticalCenter: parent.verticalCenter
    }

    Text {
      id: headValue
      textFormat: Text.PlainText
      text: head.value
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
      horizontalAlignment: Text.AlignRight
      elide: Text.ElideRight
      anchors.left: headTitle.right
      anchors.leftMargin: Style.space(10)
      anchors.right: parent.right
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
    }
  }

  // A grey note under a setting, whole: one short sentence and the rest.
  // Gone with the hints switched off, folded again when the panel closes.
  component Note: Text {
    id: note
    property string brief: ""
    property string more: ""

    visible: root.hints
    width: parent ? parent.width : 0
    textFormat: Text.PlainText
    text: root.noteWords(note.brief, note.more)
    color: root.dim
    font.family: root.fontFamily
    font.pixelSize: Style.font.caption
    wrapMode: Text.WordWrap
  }

  component PanelButton: Button {
    fontSize: Style.font.bodySmall
    foreground: root.fg
    fontFamily: root.fontFamily
    horizontalPadding: Style.spacing.controlPaddingX
    verticalPadding: Style.spacing.controlPaddingY
    bordered: true
    opacity: enabled ? 1 : 0.4
  }

  // A start time with − / + buttons: 15-minute steps for fixed times, 30-minute
  // offsets for sun times.
  component TimeRow: Item {
    id: timeRow
    property string label: ""
    property string value: ""
    property string detail: ""
    property int step: 15
    property bool canDown: true
    property bool canUp: true
    signal moved(int delta)

    width: parent ? parent.width : 0
    implicitHeight: Math.max(timeLabels.implicitHeight, upButton.implicitHeight)

    Column {
      id: timeLabels
      anchors.left: parent.left
      anchors.right: timeValue.left
      anchors.rightMargin: Style.space(8)
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.space(2)

      Text {
        textFormat: Text.PlainText
        text: timeRow.label
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        elide: Text.ElideRight
        width: parent.width
      }

      Text {
        visible: timeRow.detail !== ""
        textFormat: Text.PlainText
        text: timeRow.detail
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
        width: parent.width
      }
    }

    Text {
      id: timeValue
      textFormat: Text.PlainText
      text: timeRow.value
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: Style.font.title
      font.bold: true
      anchors.right: downButton.left
      anchors.rightMargin: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
    }

    PanelButton {
      id: downButton
      width: Style.space(48)
      text: "−" + timeRow.step
      tooltipText: timeRow.step + " minutes earlier"
      enabled: timeRow.canDown
      anchors.right: upButton.left
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
      onClicked: timeRow.moved(-timeRow.step)
    }

    PanelButton {
      id: upButton
      width: Style.space(48)
      text: "+" + timeRow.step
      tooltipText: timeRow.step + " minutes later"
      enabled: timeRow.canUp
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      onClicked: timeRow.moved(timeRow.step)
    }
  }

  // A Kelvin or minutes slider like the display panel's brightness; saved on release.
  component SliderBlock: Column {
    id: block
    property string title: ""
    property string unit: ""
    property string key: ""
    property string override: ""  // what rules the screen instead of the slider for now
    property var pick: null  // instead of saving a setting: what the chosen value does
    property real minimum: 0
    property real maximum: 1
    property real step: 1
    property real value: 0

    width: parent ? parent.width : 0
    spacing: Style.space(6)
    enabled: root.loaded  // until the first answer the sliders would save made-up values

    Item {
      width: parent.width
      implicitHeight: Math.max(blockHeader.implicitHeight, blockValue.implicitHeight)

      PanelSectionHeader {
        id: blockHeader
        text: block.title
        foreground: root.fg
        fontFamily: root.fontFamily
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
      }

      Text {
        id: blockValue
        textFormat: Text.PlainText
        text: Math.round((slider.dragging ? slider.liveValue : block.value) / block.step) * block.step + " " + block.unit + (block.override ? " · " + block.override : "")
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        font.bold: true
        // A long value (a countdown, a twilight note) is cut short instead of running over the title (F-013).
        anchors.left: blockHeader.right
        anchors.leftMargin: Style.space(8)
        anchors.right: parent.right
        horizontalAlignment: Text.AlignRight
        elide: Text.ElideRight
        anchors.rightMargin: Style.space(6)
        anchors.verticalCenter: parent.verticalCenter
      }
    }

    Item {
      id: sliderStop
      width: parent.width
      height: slider.implicitHeight + Style.spacing.controlGap

      // Should the pointer be lost another way while a drag runs, the drag ends without saving, so the knob stops
      // following the pointer: when the list moves (it cannot be moved by the pointer while a slider holds it) and
      // when the panel closes. Omarchy's slider has no handler for a lost pointer of its own.
      // The button may still be down then: its release, when it comes, saves nothing either.
      property bool lost: false
      function letGo() { if (!slider.dragging) return; sliderStop.lost = true; slider.dragging = false; slider.liveValue = slider.value }
      Connections { target: scrollArea.contentItem; function onMovingChanged() { if (scrollArea.contentItem.moving) sliderStop.letGo() } }
      Connections { target: root; function onOpenedChanged() { if (!root.opened) sliderStop.letGo() } }

      PanelSlider {
        id: slider
        bar: root.bar
        anchors.fill: parent
        anchors.leftMargin: Style.space(6)
        anchors.rightMargin: Style.space(6)
        minimum: block.minimum
        maximum: block.maximum
        step: block.step
        integer: true
        value: block.value
        onDraggingChanged: { root.sliderHeld = slider.dragging; if (slider.dragging) sliderStop.lost = false }
        Component.onDestruction: if (slider.dragging) root.sliderHeld = false
        onReleased: function(v) {
          if (sliderStop.lost) { sliderStop.lost = false; return }
          if (block.pick) { block.pick(Math.round(v / block.step) * block.step); return }
          var changes = {}
          changes[block.key] = Math.round(v / block.step) * block.step
          root.change(changes, block.title.charAt(0) + block.title.slice(1).toLowerCase() + " saved")
        }
      }
      // Omarchy's slider changes and saves on every wheel step, also in the middle of scrolling this panel:
      // the wheel never reaches it. Sliders move by dragging or clicking.
      MouseArea {
        anchors.fill: slider
        acceptedButtons: Qt.NoButton
        onWheel: function(wheel) { root.wheelOverSlider(wheel) }
      }
    }
  }
}
