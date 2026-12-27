import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Registry.js" as Registry
import "ServiceLogic.js" as Logic
import "PanelNav.js" as Nav
import "PanelRules.js" as Rules

// The parts of the panel in files of their own (PauseBlock.qml and the like) are handed the panel as their `root`. The
// bodies of those used in this file say `root` as well: the panel's id and the part's property are the same object.
// qmllint disable id-shadows-member

// Sunshift in the bar: the night-light icon, and under it a panel in the look of
// Omarchy's own display and battery panels with everything
// Sunshift needs: today's curve, pause timer, schedule, colors and location.
//
// Data and changes go through Sunshift's program in this plugin's folder (share/): `panel` (one JSON object with
// status, schedule and today's curve), `set '<json>'` (the validated save),
// `locate <text>` (`--live` while typing), the pause commands and `quit`. The background process belongs to
// Sunshift's service in the bar (Service.qml), which also starts it again and finishes an update from 1.9.x. The bar
// icon only reads Sunshift's status file, so a closed panel starts no process.
Panel {
  id: root
  moduleName: "sunshift.panel"
  ipcTarget: "sunshift"
  manageIpc: false

  // Parts of the panel that are files of their own, with their old names (ids of those files are not seen here).
  readonly property var rootItem: root
  readonly property var eveningRow: pauseBox.eveningRowItem
  readonly property var scheduleHead: scheduleBox.scheduleHeadItem
  readonly property var locationColumn: locationBox
  readonly property var locationField: locationBox.locationFieldItem
  readonly property var searchRow: locationBox.searchRowItem
  readonly property var suggestionRow: locationBox.suggestionRowItem
  readonly property var changeButton: locationBox.changeButtonItem
  readonly property var wifiRow: wifiBox
  readonly property var curveItem: curve
  readonly property var columnItem: panelColumn
  readonly property var scrollItem: scrollArea
  // end of the parts

  // Sunshift's words in the language picked under Setup > Language (Strings.qml, I18n.js): tr() for the panel's own
  // text, keyed by its English, with %1 … for values; loc() for an English message from the program or a script.
  Strings { id: words }
  function tr(key) { return words.t.apply(words, arguments) }
  function loc(text) { return words.localize(String(text === undefined || text === null ? "" : text)) }

  // Sunshift's program, started from this plugin's own folder (-P: the current folder is not searched for modules).
  readonly property var cmd: ["/usr/bin/python3", "-P", root.here + "share/run.py"]
  // Sunshift's service in the bar. Omarchy looks it up for widgets on its own bar; under another bar the two meet
  // in Registry.js.
  // Asked again for a while after the bar loaded the panel: the service may be loaded a moment later.
  readonly property var svc: root.findService(root.svcAsked)
  property int svcAsked: 0
  function findService(asked: int): var { return (root.bar && root.bar.shell && typeof root.bar.shell.serviceFor === "function" ? root.bar.shell.serviceFor("passport0819.sunshift") : null) || Registry.service }
  Timer { interval: 1000; running: !root.svc; repeat: true; onTriggered: { root.svcAsked++; if (root.svcAsked >= 4) root.svcWaited = true } }
  readonly property string stateDir: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/sunshift"
  // Where the service keeps its status: the session's runtime folder, as Sunshift itself decides (IMP-04).
  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") && Quickshell.env("XDG_RUNTIME_DIR").startsWith("/") ? Quickshell.env("XDG_RUNTIME_DIR") + "/sunshift" : root.stateDir

  property var info: ({})            // what `sunshift panel` said
  // Omarchy's night-light icon in the bar: "shown", "hidden", or "absent" (no indicators; also before the first read).
  readonly property string indicatorState: String(root.info.indicator || "absent")
  // A slider is being dragged with the pointer. The list does not scroll meanwhile: Omarchy's slider ends a drag only
  // on its release, so a list that took the pointer over (a drag that strays up or down) left the knob following the
  // pointer until the next click.
  property bool sliderHeld: false
  readonly property bool showProfiles: !root.notRunning && (root.info.profiles || []).length > 0
  readonly property bool holding: !!root.info.profile && root.info.profile.key === "hold"
  property int remaining: 0          // seconds of pause left, counted down here between reads
  property int holdRemaining: 0      // seconds a held colour has left, the same way (FEAT-001)
  property string barError: ""
  property bool barPaused: false
  property bool stopped: false       // quit from the panel: off until started again or the next login
  property string stoppedError: ""   // off, but the colours were not reset (review of 1.9.2, F-009)
  property var searchFrom: null      // the control the location search was opened from (showSearch)
  property int barTemperature: 0
  property string barPhase: ""
  property int barBrightness: 100     // what the screen shows now, in percent
  property string barBrightnessBy: "" // what rules it instead of the slider: late, pause, app, profile, hold or none
  property string barProfile: ""      // the quick profile in use, by name
  property string barApp: ""          // the app in front that pauses Sunshift
  property int barNight: 0            // the evening colour, as the running program says (0: not known)
  property int barDay: 0              // the day colour, the evening colour's upper limit
  property string barWheel: "evening" // what the wheel over the icon changes now: "hold" by day, else "evening"
  property int barHeld: 0             // the colour held now (0: none)
  property bool barLate: false        // the late stage of the evening (bedtime) rules the screen now
  property int screenColour: 0        // the screen's colour when it last showed no preview, 0: not known
  property int barPreview: 0          // a colour shown for a moment (a slider moved, the wheel turned), 0: none
  property int dayMinute: -1          // the time the curve's preview stands at, in minutes of the day; -1: none
  property real wheelRest: 0          // the wheel over the icon: what is left short of a whole notch
  property int wheelNight: 0          // the colour the wheel chose (evening or held), shown beside the icon (0: none)
  property string wheelMode: ""       // what the wheel changed in this turn
  property string note: ""
  property bool noteError: false
  property bool editingLocation: false
  property bool settingsOpen: false   // the folded settings, closed whenever the panel opens (IMP-08)
  // No place yet (a first start): the settings, with the suggested place, are open (review F-002; sun times without a
  // place are refused, so the mode alone never asked for it).
  // A settings file that cannot be read gives the defaults, without a place: that is not a first start (UX K1).
  // "Keep fixed times" (place_later) folds the box for good: fixed times need no place, and sun times still ask for one.
  readonly property bool configUnreadable: Rules.configUnreadable(root.info)
  readonly property bool settingsNeeded: Rules.settingsNeeded(root.loaded, root.cfg, root.configUnreadable)
  readonly property bool settingsShown: root.settingsOpen || root.settingsNeeded || root.editingLocation
  // Unfolded at the bottom of the panel: scrolled up to the header, so the settings are in sight. Not while a first
  // place is being saved: the view goes to SCHEDULE once it is (UX C2).
  onSettingsOpenChanged: if (settingsOpen && !root.landing) Qt.callLater(root.scrollToTop, bottomButtons)
  // Scrolls the list so the item is at its top, as far as the list goes.
  function scrollToTop(item) { settingsBlock.forceLayout(); panelColumn.forceLayout(); var f = scrollArea.contentItem; f.contentY = Math.max(0, Math.min(panelColumn.implicitHeight - scrollArea.height, item.mapToItem(panelColumn, 0, 0).y)) }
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
  readonly property string here: decodeURIComponent(Qt.resolvedUrl(".").toString().replace(/^file:\/\//, ""))
  // What is left to do after an update, as the service says it (ServiceLogic.updateState): "legacy" (Sunshift 1.9.x
  // is still installed), "takeover" (Omarchy's own night light still answers the night-light key), "finishing",
  // "failed", or "" when all is done. "restart": this panel is newer than the running bar, which has no Sunshift
  // service yet.
  // The notes of the update's last run (an older service, until the bar restarts after an update, has none).
  readonly property var updateNotes: root.svc && Array.isArray(root.svc.updateNotes) ? root.svc.updateNotes : []
  // "Show what will change": what finish-update.sh --preview said (the service asks it; it changes nothing).
  property bool planOpen: false
  readonly property var planSteps: root.svc && Array.isArray(root.svc.planSteps) ? root.svc.planSteps : []
  readonly property var planNotes: root.svc && Array.isArray(root.svc.planNotes) ? root.svc.planNotes : []
  readonly property bool canPreview: !!root.svc && (root.setup === "legacy" || root.setup === "failed") && Logic.canPreview(root.svc.check)
  onSetupChanged: if (root.setup === "finishing") root.planOpen = false
  readonly property string setup: !root.svc ? (root.svcWaited ? "restart" : "") : String(root.svc.update || "")
  property bool svcWaited: false  // the service is loaded beside the panel: "restart" is said only once it had its time
  // The service of Sunshift 1.9 is still in charge of the screen, until "Finish the update".
  readonly property bool oldService: !!root.svc && String(root.svc.check || "") === "service"

  readonly property color fg: root.bar ? root.bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(fg, 1.4)
  // Qualified: from Qt 6.12 on, QtQuick has a Color type of its own (Omarchy's validator: qt612-unqualified-color).
  readonly property color accent: Commons.Color.accent
  readonly property string fontFamily: root.bar ? root.bar.fontFamily : Style.font.family
  readonly property var cfg: info.config || ({})
  readonly property var sched: info.schedule || ({})
  readonly property var located: info.located || ({})
  // Screens of their own: offered with python-pywayland only (`sunshift panel` says, under screens).
  readonly property var screensInfo: info.screens || ({ available: false, hint: "", list: [], active: false, error: null })
  readonly property bool solar: cfg.mode === "solar"
  // The grey notes; on until the settings say otherwise, so nothing flickers before the first load.
  readonly property bool hints: root.cfg.hints !== false
  property int searchSeq: 0
  readonly property bool loaded: info.ok === true
  // The first read failed or did not answer: why, said at the top until a read works (Codex on 2.0, F-003).
  property string loadError: ""
  // A failed read brings no first place either: the view no longer waits for one (UX review fix 2, B).
  function loadFailed(why) { root.landing = ""; if (!root.loaded) root.loadError = String(why || "") }
  // A read that hangs keeps infoProc running, and refresh() would only wait for it (UX review R2-1): Try again, the
  // time limit and the 30-second read end it and start a fresh one. The 30-second read and opening the panel end
  // only a read that is overdue itself, not one the limit or Try again started a moment ago (UX review fix 2, D), and
  // also once the panel is loaded: a later read that hangs would keep the old values until the bar restarts (review
  // 13.12., Codex F-003). The first read with no error yet is left to the time limit, which says why.
  function retryLoad() { root.loadError = ""; root.readAgain() }
  function readAgain() { root.refreshAgain = false; if (infoProc.running) { infoProc.endedRead = infoProc.reads; infoProc.running = false }; root.refresh() }
  function loadOverdue() { root.loadFailed(root.tr("No answer after %1 seconds.", 15)); root.readAgain() }
  function readTick() { if ((root.loaded || root.loadError) && infoProc.running && Date.now() - infoProc.since >= loadLimit.interval) root.readAgain(); else root.refresh() }
  // A first read answers in well under a second; one that takes this long is stuck, and the panel says so.
  Timer { id: loadLimit; interval: 15000; running: root.opened && !root.loaded && !root.loadError; onTriggered: root.loadOverdue() }
  // The suggested place's time zone comes from the place list's index (review F-003). The suggestion read before the
  // index was ready has this computer's zone, so "Use" waits for a read that started after the last preparation
  // (Codex on 2.0, F-001): each preparation is counted, and each read remembers the count it started after.
  // A preparation that failed is not counted (UX review R2-3): "Use" stays disabled, and the panel points to Search.
  property int prepared: 0
  property bool prepareFailed: false
  property int suggestionSeen: 0
  // A preparation that fails after one that worked locks "Use" again: a file of the place list has gone since.
  function suggestionReady(preparing: bool, failed: bool, prepared: int, seen: int): bool { return !preparing && !failed && prepared > 0 && seen === prepared }
  readonly property bool canUseSuggestion: root.suggestionReady(prepareProc.running, root.prepareFailed, root.prepared, root.suggestionSeen)
  readonly property string blockedText: root.tr("The suggested place needs the place list on this computer, which could not be prepared. Search for your place instead.")
  readonly property bool suggestionBlocked: root.prepareFailed && !root.canUseSuggestion && !!root.info.suggestion && !root.cfg.location
  // A service that died leaves no "stopped" mark: the start button must show for it too.
  readonly property bool canStart: Rules.canStart(root.stopped, root.barError, Logic.NOT_RUNNING, !!root.svc, root.oldService)
  // Off after Quit, or died: pause, profiles and hold would report success with nothing to carry them out (UX K2),
  // so they hide; "Start Sunshift" stays where this bar can start it. Died counts also where it cannot (no service
  // in this bar yet, or the old one in charge): the heads say NOT RUNNING there, and no button may claim otherwise.
  // Saved settings (apps, full screen) stay for the next start.
  readonly property bool notRunning: root.stopped || root.barError === Logic.NOT_RUNNING
  // What the right click on the icon does; its tooltip says the same. Start where this bar can; where it cannot, or
  // the bar must restart, open the panel, which says why. `toggle` only while Sunshift runs: with nothing running it
  // only stored a pause, which then held the next start off for up to an hour (review 13.12., Codex F-006).
  function rightClick(canStart: bool, notRunning: bool, setup: string): string { return canStart ? "start" : notRunning || setup === "restart" ? "open" : "toggle" }
  readonly property string rightAction: root.rightClick(root.canStart, root.notRunning, root.setup)
  // Start after Quit, or after the background process died: the service starts it, and the status file says the rest.
  function start() { if (!root.svc) return; root.svc.start(); root.say(root.tr("Sunshift is on again"), false); startedTimer.restart() }
  Timer { id: startedTimer; interval: 700; repeat: true; property int rounds: 0; onRunningChanged: if (running) rounds = 0; onTriggered: { root.reloadStatus(); root.refresh(); if (++rounds >= 8 || !root.canStart) stop() } }
  // The status file is read every 2 s, the panel's data only every 30 s: the fresher one counts (IMP-03).
  readonly property int temperature: Rules.shownTemperature(barTemperature, info)

  // ------------------------------------------------------------ helpers
  function parse(text) { try { return JSON.parse(String(text || "").trim() || "null") } catch (e) { return null } }
  // What to say once a command's output, error text and exit code are all in; null while one is missing.
  // Sunshift's answer to saving the first place carries the evening's start today (UX C2).
  function placeSavedText(d) { return d && typeof d.evening === "string" && d.evening ? root.tr("Location saved · sun times on · evening from %1", d.evening) : root.tr("Location saved · sun times on") }
  // okText: the success message, or a function making it from the command's answer.
  function outcome(o, okText) { if (!("out" in o && "err" in o && "code" in o)) return null; var d = root.parse(o.out); var lines = String(o.err || "").trim().split("\n"); var last = lines[lines.length - 1].replace(/^\w+Error: /, ""); if (d && d.ok === false) return { text: String(d.error), error: true }; if (last || o.code !== 0) return { text: last || root.tr("Sunshift could not do that."), error: true }; return { text: (d && typeof d.note === "string" && d.note) || (typeof okText === "function" ? okText(d || {}) : okText) || "", error: false } }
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
  // The dot between the parts of a line holds on to the word before it (160 is the no-break space, 183 the dot).
  function holdDots(text: string): string { return text.split(" · ").join(String.fromCharCode(160, 183, 32)) }
  function offsetText(value): string { var v = Number(value) || 0; return !v ? root.tr("no offset") : v > 0 ? root.tr("%1 min later", v) : root.tr("%1 min earlier", -v) }
  // A name found by postal code starts with the code ("80331, Munich, …"): show the first part without a digit, so
  // codes with letters ("SW1A 1AA", "VLT 1117") are skipped too; the first part stays when every part has digits (UX C7).
  function placeName() { var l = root.cfg.location; if (!l || !l.name) return ""; var parts = root.loc(l.name).split(",").map(function(p) { return p.trim() }); return parts.find(function(p) { return p && !/[0-9]/.test(p) }) || parts[0] }
  // Day, sunset (getting warmer), night and sunrise, as Sunshift reports them.
  function phaseIcon(phase) {
    if (phase === "day") return "\udb81\udda8"
    if (phase === "sunset") return "\udb81\udd9b"
    if (phase === "sunrise") return "\udb81\udd9c"
    return "\udb81\udd94"
  }
  // Dimming is easy to forget by day: the tooltip says why the screen is darker than usual.
  // What the folded settings hold, in a few words: the schedule's kind and place, the night colour.
  // The line under the title. What Sunshift is doing reads in capitals, the style of that line. An error keeps its
  // own spelling: it may name a file or a command, and neither exists in capitals (bedienung-1).
  function stateError(): string { return String(root.stopped ? (root.stoppedError ? root.tr("Off · %1", root.loc(root.stoppedError)) : "") : (root.info.error || root.loc(root.barError) || "")) }
  function stateLine(): string { return root.stateError() || String(root.stopped ? root.tr("Off · all screens neutral") : root.loaded ? root.info.status : root.loadError ? root.tr("Not loaded") : root.tr("Loading …")).toUpperCase() }
  function settingsSummary(): string { return ((root.solar ? (root.placeName() || root.tr("sun times")) : (root.cfg.morning || "07:00") + "–" + (root.cfg.evening || "20:00")) + " · " + (Number(root.cfg.night) || 4000) + " K").toUpperCase() }
  function appTip(app: string): string { return app ? root.tr("paused (%1 in front)", app) : root.tr("paused") }
  function screenLabel(s): string { return s.name + (s.description ? " · " + s.description : "") + (s.connected ? "" : " · " + root.tr("not connected")) }
  // What is chosen and what is in effect are told apart: a screen chosen to stay neutral is so only while Sunshift's
  // helper holds the colours (active). Until then, and after the helper ended, all screens show the same colour
  // (release audit 14.12., A07).
  function screensValue(i): string { return !i.available ? root.tr("ALL ALIKE") : i.error ? root.tr("ALL ALIKE · SEE BELOW") : !i.list.some(function(s) { return s.neutral && s.connected }) ? root.tr("ALL ALIKE") : i.active ? root.tr("EACH ON ITS OWN") : root.tr("ALL ALIKE FOR NOW") }
  // The colour a screen gets, as the service sent it (state and kelvin come with the screen, panel_data): the schedule's
  // colour in Kelvin, "neutral" for a screen left out, and for one chosen to stay neutral that is not yet (waiting) or
  // no longer (failed) held, the colour it gets all the same. Nothing for a screen that is not connected.
  function screenColour(s): string { return s.state === "neutral" ? root.tr("Neutral · left out") : s.state === "failed" ? (s.kelvin ? root.tr("Not neutral, gets %1 K", s.kelvin) : root.tr("Not neutral, no colour sent yet")) : s.state === "waiting" ? (s.kelvin ? root.tr("%1 K · not neutral yet", s.kelvin) : root.tr("Not neutral yet")) : s.state === "follows" && s.kelvin ? root.tr("%1 K now", s.kelvin) : "" }
  function screenButton(s, active: bool): string { return !s.neutral ? root.tr("Follows schedule") : active || !s.connected ? root.tr("Stays neutral") : root.tr("Neutral · not yet") }
  // What rules the screen's brightness instead of the slider is named in the slider's header, with what the screen
  // shows: the late stage, a pause (also for an app), a profile or a held colour. The service says which one (`by`,
  // from its own rule, status.json); the panel only words it, and only when the screen differs from the slider.
  function brightnessOverride(by: string, profile: string, app: string, now: int, chosen: int): string { return !by || now === chosen ? "" : root.tr("now %1 % · %2", now, by === "late" ? root.tr("bedtime") : by === "pause" ? root.tr("paused") : by === "app" ? root.appTip(app) : root.profileLabel(profile)) }
  function brightnessTip(percent: int): string { return percent > 0 && percent < 100 ? " · " + root.tr("%1 % brightness", percent) : "" }
  function profileTip(p) { return p.brightness ? root.tr("%1 K · %2 % brightness until the morning", p.temperature, p.brightness) : root.tr("%1 K until the morning", p.temperature) }
  function phaseName(phase) {
    return ({ day: root.tr("day"), sunset: root.tr("evening fade"), night: root.tr("night"), sunrise: root.tr("morning fade"), late: root.tr("bedtime") })[phase] || ""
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
  // Sunshift's program writes status.json only when it changes: while the service's process runs, the status is
  // current however old it is. Otherwise older than the bar's STALE_AFTER (12 s) means it is not running (the same
  // rule as `sunshift status`; Sunshift 1.9 wrote it every 5 s), unless it was quit on purpose. The number is the
  // bar's, not a copy (wartbarkeit-3).
  function readStatus(text) {
    var s = Logic.readStatus(text)
    var fresh = Rules.isFresh(s, !!root.svc && root.svc.daemonRunning === true, Date.now() / 1000, Logic.STALE_AFTER)
    var bar = Rules.barFacts(s, fresh, Logic.NOT_RUNNING)
    root.stopped = bar.stopped
    root.stoppedError = bar.stoppedError
    root.barError = bar.error
    root.barPaused = bar.paused
    root.barTemperature = bar.temperature
    root.barPhase = bar.phase
    root.barBrightness = bar.brightness
    root.barBrightnessBy = bar.brightnessBy
    root.barProfile = bar.profile
    root.barApp = bar.app
    root.barNight = bar.night
    root.barDay = bar.day
    root.barWheel = bar.wheel
    root.barHeld = bar.held
    root.barLate = bar.late
    root.barPreview = bar.preview
    if (bar.preview === 0) root.screenColour = bar.temperature
    // A pause, an app in front, a profile, a new phase or an error: the open panel reads its data at once instead
    // of at the next 30-second read (IMP-03).
    var seen = root.statusKey(s, fresh)
    var again = Rules.readsAgain(seen, root.lastStatus, root.opened)
    root.lastStatus = seen
    if (again) root.refresh()
  }
  property string lastStatus: ""
  function statusKey(s, fresh: bool): string { return JSON.stringify(fresh ? [!!s.stopped, !!s.paused, s.app || "", s.phase || "", s.profile || "", s.error || "", s.until || 0, !!s.late, !!s.each_screen, s.screens_error || ""] : [!!s.stopped, "old"]) }

  function refresh() { if (infoProc.running) { root.refreshAgain = true; return }; infoProc.command = root.cmd.concat(["panel"]); infoProc.prepared = root.prepared; infoProc.reads++; infoProc.since = Date.now(); infoProc.running = true }
  // The next read starts once the turn is over: an answer that comes after its process's end still finds the read
  // number of its own read.
  function infoEnded() { if (root.refreshAgain) { root.refreshAgain = false; Qt.callLater(root.refresh) } }
  // The answer of a read. The empty end of one that was ended for hanging is dropped, so it brings back no error: it
  // comes before the next read starts, while the read number is still the ended one's. An ended read that answers
  // nothing at all leaves nothing behind that could drop a later answer (UX review fix 2, E).
  // While a command for the pause or the hold waits or runs, or another read is due, the answer is older than what the
  // panel shows: what runs stays as shown until the read after it (external review of 2.4, F-003).
  function infoRead(text) { if (infoProc.endedRead === infoProc.reads) return; var d = root.parse(text); if (!d) { root.loadFailed(root.tr("The answer could not be read.")); return }; if (d.ok === false) { root.say(d.error, true); root.loadFailed(d.error); return }; if (d.config) d.config = root.withPending(d.config, actionProc.parts.done ? null : actionProc.changes, root.queue); var kept = root.loaded && (root.refreshAgain || Rules.runsWait(actionProc.parts.done ? null : actionProc.args, root.queue)); if (kept) d = Rules.keptRun(d, root.info); root.info = d; root.placeSettled(); root.loadError = ""; root.suggestionSeen = infoProc.prepared; if (kept) return; root.remaining = Number(d.remaining) || 0; root.holdRemaining = d.profile && Number(d.profile.remaining) > 0 ? Number(d.profile.remaining) : 0 }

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
  function fresher(a: string, b: string): string { var x = Logic.readStatus(a), y = Logic.readStatus(b); return Number(y.updated) > (Number(x.updated) || 0) ? b : a }

  // The service reads the status and shares it (its statusText): the panel then reads no file of its own, also not
  // while it is closed (Astra on 2.0: both read it every 2 seconds). The tick still judges the age of the status.
  // Without a service yet the panel reads the file itself. The place of up to 1.8.3 only while it can hold a newer
  // status: before a service answers, or while Sunshift 1.9's service is still installed beside this one.
  readonly property bool sharedStatus: !!root.svc && typeof root.svc.statusText === "string"
  function oldStatusDue(runtimeDir: string, stateDir: string, shared: bool, oldService: bool): bool { return runtimeDir !== stateDir && (!shared || oldService) }
  Timer { interval: 2000; running: true; repeat: true; triggeredOnStart: true; onTriggered: root.statusTick() }
  function statusTick() { if (root.oldStatusDue(root.runtimeDir, root.stateDir, root.sharedStatus, root.oldService)) oldStatusFile.reload(); else root.statusOld = ""; if (root.sharedStatus) root.sharedRead(); else statusFile.reload() }
  function sharedRead() { root.statusNew = String(root.svc.statusText); root.readStatus(root.fresher(root.statusNew, root.statusOld)) }
  // At once, not at the next tick: a change of the status, or the service's process ending or starting.
  Connections { target: root.sharedStatus ? root.svc : null; ignoreUnknownSignals: true; function onStatusTextChanged() { root.sharedRead() } function onDaemonRunningChanged() { root.sharedRead() } }
  // After a command of the panel: read now.
  function reloadStatus() { if (root.sharedStatus) { root.svc.readStatus(); root.sharedRead() } else statusFile.reload() }
  // What the status file does not hold: the "now" mark on the curve, a new day, the sun times.
  Timer { interval: 30000; running: root.opened; repeat: true; onTriggered: root.readTick() }
  Timer { interval: 1000; running: root.opened && root.remaining > 0; repeat: true; onTriggered: root.remaining = Math.max(0, root.remaining - 1) }
  Timer { interval: 1000; running: root.opened && root.holdRemaining > 0; repeat: true; onTriggered: root.holdRemaining = Math.max(0, root.holdRemaining - 1) }
  // Whether Sunshift 1.9.x is still installed is asked by the service when the bar starts; opening the panel asks
  // again, and so does every few seconds of an open panel while something is left to do.
  Timer { interval: 4000; running: root.opened && root.setup !== "" && root.setup !== "finishing"; repeat: true; onTriggered: root.checkSetup() }
  function checkSetup() { if (root.svc) root.svc.recheck() }
  Timer { id: noteTimer; interval: 6000; onTriggered: root.note = "" }
  // Suggestions come from the place list on this computer, once typing pauses for a moment.
  Timer { id: liveTimer; interval: 150; onTriggered: root.suggest(locationField.text) }
  // A search gives up after 20 seconds in Sunshift itself; this is the panel's own limit on top (F-015).
  Timer { id: searchLimit; interval: 25000; onTriggered: root.searchOverdue() }
  // The first search after an install or a new place list waits for the list's index to be built (IMP-01): that is
  // no network problem, so the limit starts again once it is done.
  readonly property string preparing: root.tr("Preparing the place list on this computer, once per version …")
  function searchOverdue() { if (!searchProc.running) return; if (prepareProc.running) { root.say(root.preparing, false); searchLimit.restart(); return }; root.searchSeq++; searchProc.running = false; root.searchFailed(root.tr("Location search took too long. Check your connection and try again. Your saved location is unchanged.")) }

  function planText(): string {
    if (!root.svc) return ""
    if (root.svc.planning) return root.tr("Looking at what the update would change …")
    if (!root.svc.planned) return ""
    var failed = root.svc.planError !== ""
    var message = failed
      ? root.tr("No changes were made by this preview. Fix this before updating: %1", root.loc(root.svc.planError))
      : root.tr("Nothing has been changed yet. The update will do this, one step after the other:")
    if (failed && root.planSteps.length) message += "\n\n" + root.tr("Steps planned before the problem:")
    root.planSteps.forEach(function (step) { message += "\n" + "· " + root.loc(step) })
    if (root.planNotes.length) message += "\n\n" + root.tr("These stay as they are:")
    root.planNotes.forEach(function (note) { message += "\n" + "· " + root.loc(note) })
    return message
  }
  function setupText(state: string): string { return state === "legacy" ? root.tr("Sunshift 2 runs from the bar alone. Sunshift 1.9 is still installed beside it: its background service, its command and its changes to the menu, the shortcuts and hyprsunset's settings. Finish the update takes them away and puts your own files back; your Sunshift settings stay.") : state === "takeover" ? root.tr("Omarchy's own night light still answers the night-light key (Super + Alt + N). Sunshift can take it over.") : state === "failed" ? root.tr("The update did not finish: %1", root.loc(root.svc ? root.svc.updateError : "")) : state === "finishing" ? root.tr("Finishing the update …") : state === "restart" ? (root.svc && root.svc.newVersion ? root.tr("Sunshift %1 is installed, but this bar still runs %2. Restart the bar to load it. If the button does nothing, run: omarchy restart shell", root.svc.newVersion, root.svc.loadedVersion) : root.tr("Sunshift was updated. Restart the bar to finish loading it. If the button does nothing, run: omarchy restart shell")) : "" }

  Process {
    id: infoProc
    property int prepared: 0  // the preparations of the place list done when this read started
    property int reads: 0  // the number of the read under way, or of the last one
    property int endedRead: -1  // the read that was ended for hanging: its answer is not read
    property real since: 0  // when the read under way started (Date.now())
    stdout: StdioCollector { waitForEnd: true; onStreamFinished: root.infoRead(text) }
    onRunningChanged: if (!running) root.infoEnded()
  }

  // ------------------------------------------------------------ changing
  // A process that is given a text over stdin (Logic.overStdin), then the end of it. stdinEnabled goes back to true
  // before each start; what a process that ends early did not read is lost with it.
  component InputProcess: Process {
    property string input: ""
    stdinEnabled: true
    onStarted: { write(input); stdinEnabled = false }
  }
  function launch(proc, args) { var over = Logic.overStdin(args); proc.command = root.cmd.concat(over.args); proc.input = over.input; proc.stdinEnabled = true; proc.running = true }

  // One sunshift command at a time; the panel reads everything again after each.
  function run(args, okText, locates, changes) {
    // A preview still waiting in the service would bring the colour back after the command ended it (F-005). An older
    // service, still running until the bar restarts after an update, has no dropPreview: the command runs all the same.
    if (root.svc && typeof root.svc.dropPreview === "function" && Logic.endsPreview(args[0])) root.svc.dropPreview()
    root.queue = root.queue.concat([{ args: args, okText: okText || "", locates: !!locates, changes: changes || null }])
    root.next()
  }

  function next() {
    root.previewSettle()
    if (root.revoking > 0 || actionProc.running || !actionProc.parts.done || root.queue.length === 0) return
    var job = root.queue[0]
    root.queue = root.queue.slice(1)
    actionProc.okText = job.okText
    actionProc.locates = job.locates
    actionProc.changes = job.changes
    actionProc.args = job.args
    actionProc.parts = ({})
    root.launch(actionProc, job.args)
  }

  // Shows the change at once; a rejected change comes back with the next read.
  function change(changes, okText, locates) {
    if (!root.loaded) return  // cfg is still empty: a click would save made-up values
    root.info = Object.assign({}, root.info, { config: Object.assign({}, root.cfg, changes) })
    // A consent taken back (Wi-Fi location, OpenStreetMap) counts from the click: handed to the program at once by
    // a process of its own (revoker), beside the command under way, behind which the command below may wait while
    // a lookup or search still reads "on" (Codex re-audit 15.12., F-010); each such click has its own process, so
    // the second switch does not wait for the first. A switching-on still waiting goes. The queue goes on only once
    // these processes have ended, so a switch turned on again afterwards is saved after them and stays on (F-011).
    // The command below runs as before, for its message and the read after it.
    // A revoke from the bar can overtake a grant waiting here, or the other way round (F-401).
    // Both copies of an off carry the same click time.
    var stamp = ("osm_search" in changes || "auto_locate" in changes) ? ["--asked", String(Date.now() / 1000)] : []
    var back = root.takenBack(changes)
    if (back) {
      root.queue = root.queue.filter(function (job) { return !root.grants(job.changes, back) })
      root.revoking++
      revokeLimit.restart()
      root.launch(revoker.createObject(root, { panel: root, round: root.revokeRound }), ["set", JSON.stringify(back)].concat(stamp))
    }
    root.run(["set", JSON.stringify(changes)].concat(stamp), okText, locates, changes)
  }
  property int revoking: 0  // the revokes under way
  property int revokeRound: 0  // goes up when the queue gives up waiting: a revoke of an earlier round that ends late counts for nothing
  function revoked(round) { if (round !== root.revokeRound) return; if (root.revoking > 0) root.revoking--; if (root.revoking === 0) { revokeLimit.stop(); root.next() } }
  // One that never reports back (its process could not start) must not hold the queue up for good, nor, should it end
  // after all, count down a newer revoke the queue waits for (as withdrawRound in Service.qml).
  Timer { id: revokeLimit; interval: 30000; onTriggered: { root.revokeRound++; root.revoking = 0; root.next() } }
  Component { id: revoker; InputProcess { property var panel: null; property int round: 0; onRunningChanged: if (!running && panel) { panel.revoked(round); destroy() } } }
  function takenBack(changes) { var back = {}; ["auto_locate", "osm_search"].forEach(function (key) { if (changes[key] === false) back[key] = false }); return Object.keys(back).length ? back : null }
  function grants(changes, back) { return !!changes && Object.keys(back).some(function (key) { return changes[key] === true }) }
  // Changes still waiting in the queue, or being saved, stay on top of what a read in between brings (review of
  // 1.9.2): it would show the old values, and a search would go to OpenStreetMap after the switch was turned off.
  function withPending(config, running, queue) { var c = Object.assign({}, config); [running].concat(queue.map(function (j) { return j.changes })).forEach(function (ch) { if (ch) Object.assign(c, ch) }); return c }

  function pause(minutes) { root.run(["pause", "--minutes", String(minutes)], root.tr("Paused · the filter fades out")) }
  // The one slider's lengths and what follows them: a pause at its right end, else a held colour.
  function takeFor(minutes: int) { pauseBox.settle(); if (pauseBox.ownColour) root.hold(["--minutes", String(minutes)]); else root.pause(minutes) }
  function takeUntil(which: string) { pauseBox.settle(); if (pauseBox.ownColour) root.hold(["--until", which]); else root.run([which], which === "evening" ? root.tr("Paused until the evening starts") : root.tr("Paused until tomorrow evening")) }
  function extend(minutes: string) { pauseBox.settle(); if (pauseBox.holds) root.run(["hold", "extend", "--minutes", minutes], root.tr("Hold extended")); else root.run(["extend", "--minutes", minutes], root.tr("Pause extended")) }
  function endIt() { pauseBox.settle(); if (pauseBox.holds) root.run(["hold", "off"], root.tr("Back to your schedule")); else root.run(["resume"], root.tr("Filter returns gradually")) }
  // The slider let go: with nothing running a choice for the lengths; else what runs becomes the other colour, or the
  // pause, with the end it has. Shown at once, not only after the next read (reaudit 05.12., F-004).
  function pickColour(k: int, right: int) { if (root.info.paused && k >= right) return; if (!root.info.paused && !root.holding) { pauseBox.chosen = k; return }; var left = root.info.paused ? root.remaining : root.holdRemaining; root.info = Rules.recoloured(root.info, k, right); root.remaining = root.info.paused ? left : 0; root.holdRemaining = root.info.paused ? 0 : left; if (k >= right) root.run(["hold", "pause"], root.tr("Paused · the filter fades out")); else root.run(["hold", "colour", String(k)], root.tr("Holding %1 K", k)) }
  // What the slider's header says: the colour or, at the right end, the true colours, and how long what runs still lasts.
  function whileWords(k: int, trueColours: bool): string { var pausing = !!root.info.paused, p = pausing ? root.info : root.holding ? root.info.profile : null; if (!p && root.info.app && trueColours) return root.tr("WHILE %1 IS IN FRONT", String(root.info.app).toUpperCase()); var parts = pausing && trueColours ? [] : [trueColours ? root.tr("TRUE COLOURS") : k + " K"]; if (p && Number(p.until) !== -1) parts.push(root.clock(pausing ? root.remaining : root.holdRemaining)); if (p) parts.push(pausing && Number(p.until) === -1 ? root.tr("UNTIL YOU RESUME") : String(p.until_text).toUpperCase()); return parts.filter(function(s) { return s }).join(" · ") }
  // With Fade through twilight the morning starts at dawn and the evening fades until dusk: the detail line names them
  // (review 04.12., F-002), so "Day starts 04:48" does not stand beside a sunrise at 05:29 alone.
  function sunDetail(which: string, sun, offset): string { var off = root.offsetText(offset); if (which === "morning") return !sun.sunrise ? root.tr("no sunrise today · fixed time used") : root.cfg.twilight && sun.dawn ? root.tr("from dawn %1 · sunrise %2 · %3", sun.dawn, sun.sunrise, off) : root.tr("sunrise %1 · %2", sun.sunrise, off); return !sun.sunset ? root.tr("no sunset today · fixed time used") : root.cfg.twilight && sun.dusk ? root.tr("sunset %1 until dusk %2 · %3", sun.sunset, sun.dusk, off) : root.tr("sunset %1 · %2", sun.sunset, off) }
  // With Fade through twilight, the fade slider says how long tonight's fade lasts, or that its minutes count (FEAT-001).
  function fadeOverride(tw, on: bool): string { return !on ? "" : tw && tw.evening ? root.tr("twilight · %1 min today", tw.evening) : root.tr("no twilight today · these minutes") }
  // A held colour's name carries its Kelvin, which the tooltip names anyway (review 04.12., F-008).
  // The status file names the profile in English.
  function profileLabel(p: string): string { return /^Hold \d+ K$/.test(p) ? root.tr("Hold") : root.loc(p) }
  // The curve for screen readers: the day, the night, the colour planned now and, in a pause or a profile, the screen's (Codex on 1.9.2, F-005).
  // The day's times are where the curve holds the day colour itself, not where it comes close (Codex on 1.9.2, F-006).
  // With the late stage (bedtime): the night is the evening colour, and a sentence names the late colour and its start.
  function curveText(pts, now, shown, stopped, late) { if (!pts || pts.length < 2) return root.tr("Today's colour curve is not read yet."); var n = pts.length, step = 1440 / (n - 1), hi = Math.max.apply(null, pts), lo = late ? Math.max(Math.min.apply(null, pts), Number(late.evening) || 0) : Math.min.apply(null, pts), from = -1, to = -1; for (var j = 0; j < n - 1; j++) { if (pts[j] < hi) continue; if (pts[j === 0 ? n - 2 : j - 1] < hi) from = j; if (pts[j + 1] < hi) to = j } function at(j) { var t = Math.round(j * step) % 1440; return root.pad(Math.floor(t / 60)) + ":" + root.pad(t % 60) } var m = Math.max(0, Math.min(1440, Number(now) || 0)), i = Math.min(n - 1, Math.floor(m / step)), k = Math.round(i + 1 < n ? pts[i] + (pts[i + 1] - pts[i]) * (m / step - i) : pts[i]); return (from >= 0 && to >= 0 ? root.tr("Day colour %1 K from %2 to %3, night %4 K.", hi, at(from), at(to), lo) : hi > lo + 50 ? root.tr("Day colour %1 K, night %2 K.", hi, lo) : root.tr("Day colour %1 K all day.", hi)) + (late ? " " + root.tr("Bedtime %1 K from %2.", late.kelvin, late.start) : "") + " " + (!stopped && shown > 0 && Math.abs(shown - k) > 50 ? root.tr("Planned now %1 K, the screen shows %2 K.", k, shown) : root.tr("Planned now %1 K.", k)) }
  // Where "now" goes at the curve's dot (UX A6): above it, else below it, as [x, y] of its top left, or null when it
  // would cross the curve (line: its points), a caption or the ring ([x, y, w, h] each) or leave top..bottom. A dot
  // within a caption gets no word at all; the ring sits on or near the dot, so only the word keeps clear of it.
  function nowLabelSpot(cx, cy, r, tw, th, left, right, top, bottom, captions, line, ring) { var avoid = ring ? captions.concat([ring]) : captions; function hits(a, b) { return a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3] } function crosses(b) { for (var i = 0; i + 1 < line.length; i++) { var p = line[i], q = line[i + 1]; if (Math.max(p[0], q[0]) >= b[0] && Math.min(p[0], q[0]) <= b[0] + b[2] && Math.min(p[1], q[1]) <= b[1] + b[3] && Math.max(p[1], q[1]) >= b[1]) return true } return false } var dot = [cx - r, cy - r, 2 * r, 2 * r]; for (var a = 0; a < captions.length; a++) if (hits(dot, captions[a])) return null; var x = Math.max(left, Math.min(right - tw, cx - tw / 2)), tries = [cy - r - 2 - th, cy + r + 2]; for (var t = 0; t < tries.length; t++) { var box = [x, tries[t], tw, th]; if (box[1] < top || box[1] + th > bottom || crosses(box)) continue; var free = true; for (var k = 0; k < avoid.length; k++) if (hits(box, avoid[k])) free = false; if (free) return [x, box[1]] } return null }
  // The choice before a hold is used up by it (F-005); the panel shows the hold at once, the next read fills in its end.
  function hold(length) { var k = pauseBox.kelvin; pauseBox.chosen = 0; root.info = Object.assign({}, root.info, { profile: { key: "hold", name: "Hold " + k + " K", temperature: k, until: length[1] === "0" ? -1 : 0, until_text: "", remaining: 0 } }); root.run(["hold", String(k)].concat(length), root.tr("Holding %1 K", k)) }
  function chooseMode(mode, from) {
    if (!root.loaded) return
    if (mode === root.cfg.mode) return
    if (mode === "solar" && !root.cfg.location) {
      root.showSearch(from)
      root.say(root.tr("Choose your location first, then sun times switch on."), false)
      return
    }
    // With fixed times the background Wi-Fi lookup rests, its switch stays on (final review of 2.1, datenschutz-1).
    root.change({ mode: mode }, mode === "solar" ? root.tr("Sun times on") : root.cfg.auto_locate ? root.tr("Fixed times on · location kept · Wi-Fi location rests until sun times are back") : root.tr("Fixed times on · location and offsets kept"))
  }

  // No place yet (UX C1): what rules meanwhile, the fixed times, warm from the evening to the morning.
  // Off or not running (review of U17, R3-1), the fixed times warm nothing: the row offers the place without that claim.
  function firstPlaceText(): string { return root.stopped || !!root.barError ? root.tr("No place yet. Choose your place for sun times.") : root.tr("No place yet: the screen is warm from %1 to %2. Choose your place for sun times.", root.cfg.evening || "20:00", root.cfg.morning || "07:00") }
  // Search under the curve and Sun times without a place (UX C1): the search opens in the last section, far below,
  // so it is scrolled into sight. The columns are laid out first, or the search would still sit at its old place.
  // The keyboard cursor goes back to the control the search was opened from (review of U17, R3-3): `from`, the button
  // that opened it, when the cursor was on that button. Opened with the pointer while the cursor sat elsewhere, Esc
  // goes to Choose/Change (UX review fix 2, G).
  function showSearch(from) {
    if (!root.editingLocation) root.searchFrom = root.navOn && !!from && root.navItem === from ? from : null
    root.editingLocation = true
    Qt.callLater(function() { locationColumn.forceLayout(); settingsBlock.forceLayout(); panelColumn.forceLayout(); var f = scrollArea.contentItem, r = searchRow.mapToItem(panelColumn, 0, 0); f.contentY = root.scrollFor(r.y, searchRow.height, f.contentY, f.height); locationField.forceActiveFocus() })
  }

  // Where the cursor goes when the search closes: its opener while shown, else Choose/Change.
  function searchBack(from, fallback) { return from && from.visible ? from : fallback }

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
    // Typing counts as a new search, also with none running: a place saved meanwhile leaves the search open (R4-1).
    root.searchSeq++
    // A search for the text before stops: it would block suggestions and Enter for up to 20 seconds (review F-003).
    if (searchProc.running) { searchProc.running = false; searchLimit.stop(); root.searching = false; if (root.searchSaid()) root.note = "" }
    if (root.clean(locationField.text).length < root.shortest(locationField.text)) { liveTimer.stop(); return }
    liveTimer.restart()
  }

  function suggest(text) {
    var query = root.clean(text)
    if (!root.live || root.searching || query.length < root.shortest(query) || liveProc.running) return
    root.liveQuery = query
    root.launch(liveProc, Rules.liveArgs(query))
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

  // The wheel over the bar icon, 100 K warmer (up) or cooler (down) a notch: by day a colour held until the evening,
  // from the evening on the evening colour (the program decides; the status says which), and after Quit the evening
  // colour, saved only. The service runs the steps one at a time; the value they lead to shows beside the icon at
  // once, and in the tooltip. After Quit the status names no colour, so the value comes with the program's answer.
  function iconWheel(delta: real) {
    var w = Logic.wheelSteps(root.wheelRest, delta)
    root.wheelRest = w.remainder
    var turn = Logic.wheelTurn({ steps: w.steps, service: !!root.svc, stopped: root.stopped, night: root.barNight, day: root.barDay, held: root.barHeld, wheel: root.barWheel, mode: root.wheelMode, value: root.wheelNight })
    if (!turn.send) return
    root.wheelMode = turn.mode
    root.wheelNight = turn.value
    if (turn.value > 0) wheelShown.restart()
    root.svc.stepWheel(w.steps)
  }
  Timer { id: wheelShown; interval: 3000; onTriggered: root.wheelNight = 0 }
  // The colour the program said the last step led to: what shows from then on, for another 3 seconds.
  Connections { target: root.svc; ignoreUnknownSignals: true; function onWheelAnswersChanged() { root.wheelNight = root.svc.wheelKelvin; wheelShown.restart() } }
  function wheelTip(mode: string, value: int, day: int, previewing: bool): string { return mode === "hold" ? "\n" + (value > 0 && (day <= 0 || value < day) ? root.tr("Wheel: holds %1 K", value) : root.tr("Wheel: warmer until the evening")) : value > 0 ? "\n" + (previewing ? root.tr("Wheel: evening colour %1 K · preview on screen", value) : root.tr("Wheel: evening colour %1 K", value)) : "" }
  // Whether the colour on the screen for a moment is the evening colour the tooltip names. In the late stage a notch
  // of the wheel shows the late colour, as the schedule does, so only a preview of that very colour is one of it.
  function wheelPreviews(preview: int, value: int, late: bool): bool { return preview > 0 && (!late || preview === value) }
  // A colour slider moved: the screen shows its colour until the slider is let go (the user's choice, 27.12.), and at
  // most for 10 seconds after the last move: the program ends it by itself, should nobody say so.
  property int previewTurn: 0   // counts what was shown
  property int previewEnds: 0   // the last one shown when the slider was let go, until its end was said; 0: none
  function previewColour(kelvin: int) { if (root.svc && !root.stopped && !root.canStart && !root.oldService) { root.previewTurn++; root.svc.showPreview(kelvin) } }
  // Let go: over once what the slider changed is saved, so the screen does not go back to the colour before on its way
  // to the new one. One shown meanwhile (the slider taken again) stays until it is let go itself.
  function previewLetGo(turn: int) { root.previewEnds = turn; root.previewSettle() }
  function previewSettle() { if (root.previewEnds === 0 || root.revoking > 0 || root.queue.length > 0 || actionProc.running || !actionProc.parts.done) return; var over = root.previewEnds === root.previewTurn; root.previewEnds = 0; if (over && root.svc && typeof root.svc.endPreview === "function") root.svc.endPreview() }
  // The day preview on the curve (2.1): the time under the pointer or the keys is marked with its colour, and with
  // show the screen shows that colour while the curve is held, as a colour slider does.
  // Only a time on a curve that is read counts (before, the preview asked for 0 K; Codex re-audit 15.12., F-014), and
  // only a running Sunshift with a service that previews shows it on the screen (F-015); not the service of 1.9,
  // which knows no preview (opencode review 15.12., F-202).
  readonly property bool dayPreviews: !root.notRunning && !root.oldService && !!root.svc && typeof root.svc.showPreview === "function"
  // The first colour shown on the screen this way ends the one-time line under the curve, for good (preview_tried).
  property bool previewTriedNow: false
  readonly property bool previewTried: root.cfg.preview_tried === true || root.previewTriedNow
  function dayShow(minute: int, show: bool) { var k = Nav.curveAt(root.info.curve, minute); if (k <= 0) return; root.dayMinute = minute; curve.requestPaint(); if (show && root.dayPreviews) { root.previewColour(k); if (!root.previewTried) { root.previewTriedNow = true; root.change({ preview_tried: true }, "") } } }
  // How warm a colour is, in a word under the big number (2.1, first-use review).
  function kelvinWord(k: int): string { return k <= 0 ? "" : k >= 6500 ? root.tr("neutral") : k >= 6000 ? root.tr("almost neutral") : k >= 4500 ? root.tr("slightly warm") : k >= 3000 ? root.tr("warm") : root.tr("very warm") }
  function dayClear() { if (root.dayMinute < 0) return; root.dayMinute = -1; curve.requestPaint() }

  // A note's short sentence and the rest, all at once: "Show hints" is the one click (the user's choice, 03.12.).
  // Plain text, so an error message from a web service stays text.
  function noteWords(brief: string, more: string): string { return more ? brief + " " + more : brief }

  // Whether the pointer really moved: rows scrolled under a resting pointer do not pick a result.
  function pointerMoved(x: real, y: real): bool { var moved = !root.pointer || root.pointer.x !== x || root.pointer.y !== y; root.pointer = { x: x, y: y }; return moved }

  function accept(text: string) { if (root.picked >= 0 && root.picked < root.results.length) root.choose(root.results[root.picked]); else root.search(text) }

  // What the panel shows counts for the search: the OpenStreetMap switch is saved by a command in the queue, and a
  // search started meanwhile would still read "on" from the settings file (Neon on 1.9.2, F-001).

  function search(text, online) {
    if (searchProc.running) return
    liveTimer.stop()
    root.live = false
    root.searching = true
    // What the place list found stays at hand: a network error brings it back (Codex on 2.0, F-002).
    searchProc.before = online ? { results: root.results, missed: root.missedOffline } : null
    root.searchedOnline = !!online
    root.missedOffline = false
    root.results = []
    root.say(prepareProc.running ? root.preparing : online ? root.tr("Searching online …") : root.tr("Searching …"), false)
    searchProc.query = root.clean(text)
    searchProc.seq = ++root.searchSeq
    root.launch(searchProc, Rules.searchArgs(text, !!online, !!root.cfg.osm_search))
    searchLimit.restart()
  }

  // A failed online search gave back neither the place list's results nor "Search online" (Codex on 2.0, F-002):
  // both come back, so a result can be picked or the network asked again. A failed offline search had nothing before.
  function searchFailed(text: string) { if (searchProc.before) { root.results = searchProc.before.results; root.missedOffline = searchProc.before.missed; root.searchedOnline = false }; root.say(text, true) }

  // Whether the message is the search's own "Searching …" or "Preparing …", which go once the search does.
  function searchSaid(): bool { return [root.tr("Searching …"), root.tr("Searching online …"), root.preparing].indexOf(root.note) >= 0 }

  // A search still running would save its answer after the forgetting (review F-002): it stops first.
  // FEAT-202: the click sets the damaged settings file aside as a copy and starts with the defaults; nothing runs before it.
  function repairSettings() { root.run(["repair"], root.tr("Settings repaired")) }
  function forgetSearches() { if (searchProc.running) { root.searchSeq++; searchProc.running = false; searchLimit.stop(); root.searching = false }; root.run(["locate", "--forget"], root.tr("Saved online searches removed")) }

  function setAutoLocate(on) {
    // Before the first load a click would stay "locating" (CodeRabbit).
    if (!root.loaded) return
    if (!on && root.locating) { root.cancelLocate(); return }
    if (on === !!root.cfg.auto_locate || root.locating) return
    root.locating = on
    if (on) root.say(root.tr("Finding this place via Wi-Fi …"), false)
    // The lookup names the town from the place list but never builds its index (the queue waits for it): beside it.
    if (on && !prepareProc.running) prepareProc.running = true
    root.change({ auto_locate: on }, on ? root.tr("Wi-Fi location on · sun times follow this place") : root.tr("Wi-Fi location off · saved location kept"), on)
  }

  // Off while the first lookup runs (review 13.12., Codex F-004): the lookup scans and sends before it saves, so ending
  // its process ends it before anything is sent on or saved. Its message is dropped (the process may answer with a
  // failure), and so is a lookup still waiting in the queue.
  function cancelLocate() {
    root.queue = root.queue.filter(function(job) { return !job.locates })
    if (actionProc.locates && !actionProc.parts.done) {
      actionProc.parts = ({ done: true })
      settleTimer.stop()
      actionProc.changes = null
      actionProc.running = false
    }
    root.locating = false
    // Saved off as well: the lookup may have saved "on" just before it was ended (release re-audit 13.12., F-004).
    root.change({ auto_locate: false }, root.tr("Wi-Fi location off · saved location kept"), false)
  }

  // A settings file that cannot be read at all (consent_unknown): what it says about the two switches that send
  // something is not known. Neither service is asked then, "on" would be refused and "off" cannot be saved without writing
  // over the file, so both switches are locked and both notes say why (F-304).
  function consentUnknown() { return root.tr("The settings file cannot be read, so nothing goes to BeaconDB or OpenStreetMap. Once it is fixed, what it says counts again: check these switches then.") }

  // The Wi-Fi note. What is sent stands in the short sentence while it is on, and one click away while it is off.
  function locatedBrief() {
    if (root.locating) return root.tr("Finding this place via Wi-Fi …")
    if (root.info.consent_unknown) return root.consentUnknown()
    if (!root.cfg.auto_locate) return root.tr("Off: nothing about your surroundings leaves this computer.")
    // A value in the file that does not pass puts the defaults on show, fixed times among them, but not the saved
    // choice: the file is the reason nothing is sent (external review of 2.1, F-004).
    if (root.configUnreadable) return root.tr("On, but a value in the settings file does not pass, so nothing goes to BeaconDB until it is fixed.")
    if (root.cfg.mode !== "solar") return root.tr("On, but with fixed times nothing is sent: the place is looked up again once you choose sun times.")
    var sent = root.tr("On: nearby Wi-Fi router addresses and signal strengths go to BeaconDB.")
    if (!root.located.time) return sent
    var when = Qt.formatTime(new Date(root.located.time * 1000), "hh:mm")
    return sent + " " + (root.located.error ? root.tr("Last try %1: %2", when, root.loc(root.located.error)) : root.tr("Last found %1.", when))
      + root.nextLookup(root.located, Date.now())
  }

  // When the service asks BeaconDB again at the earliest, from the last lookup alone: 12 hours after one that found
  // the place, 15 minutes after one that failed (share/sunshift.py, RELOCATE_EVERY and RELOCATE_RETRY; codex FEAT-003).
  // Nothing more is looked up or kept for it. Once that time has passed the service asks in its next round, so
  // nothing is said then.
  readonly property int relocateEvery: 12 * 3600
  readonly property int relocateRetry: 15 * 60
  function nextLookup(located, now) {
    var next = (located.time + (located.error ? root.relocateRetry : root.relocateEvery)) * 1000
    if (!(next > now)) return ""
    var at = Qt.formatTime(new Date(next), "hh:mm")
    return " " + (new Date(next).toDateString() === new Date(now).toDateString() ? root.tr("Next at the earliest %1.", at)
      : root.tr("Next tomorrow at the earliest %1.", at))
  }

  // "They" stands only after the short note that names them, which a lookup that rests leaves out (F-004).
  function locatedMore() {
    if (root.locating || root.info.consent_unknown) return ""
    if (root.cfg.auto_locate && (root.configUnreadable || root.cfg.mode !== "solar"))
      return root.tr("When the place is looked up, nearby Wi-Fi router addresses and signal strengths go to BeaconDB, at most once every 12 hours while Sunshift runs. While a lookup fails, it is repeated every 15 minutes. Network names are not sent.")
    return root.cfg.auto_locate ? root.tr("They are sent right when you switch this on, and after that at most once every 12 hours while Sunshift runs. While a lookup fails, it is repeated every 15 minutes. Network names are not sent.")
      : root.tr("On sends nearby Wi-Fi router addresses and signal strengths to BeaconDB right when you switch it on, and after that at most once every 12 hours while Sunshift runs. While a lookup fails, it is repeated every 15 minutes. Network names are not sent.")
  }

  // The first place took away the reason the settings were open, and they folded before its sun times could be
  // seen (UX C2): they stay open at SCHEDULE then, and the message names the new evening. A later change of place
  // folds them as before.
  // The search closes only once the place is saved: Sunshift may reject it (offsets that swap morning and evening
  // there), and the other results must still be there to pick from (Codex on 2.0, F-004). The message function runs
  // only on success; closing the search clears its results.
  // The view goes to SCHEDULE only once the place is saved (review of U18): before, the search was still open and
  // the row under the curve still shown, and both going away moved the content under a scroll position that stayed.
  // It goes there after the search closed, and again after the first read that brings the place.
  // While the place is saved the search stays usable (review of U19, R4-1): text typed or a search started meanwhile
  // counts on searchSeq, and then the answer neither closes the search nor moves the view away from it. So does a
  // search opened meanwhile after "Use <place>", which picks with the search closed (review 13.12., Codex F-004);
  // one opened after the answer keeps the read's jump away (landAtSchedule). Further picks wait for the answer, so a
  // second click does not queue a second save.
  function choose(location) {
    if (root.placeSaving) return
    // Before the first read change() saves nothing: no first place on its way then (UX review fix 2, B).
    var first = root.loaded && !root.cfg.location, open = root.editingLocation, seq = root.searchSeq
    if (first) { root.landing = "saving"; root.settingsOpen = true }
    root.change({ location: location, mode: "solar" }, function(d) { var went = root.editingLocation && (!open || root.searchSeq !== seq); if (open && !went) root.editingLocation = false; if (first) { root.landing = went ? "" : "saved"; if (!went) Qt.callLater(root.landAtSchedule) } return first ? root.placeSavedText(d) : root.tr("Location saved · sun times on") })
    root.placeSaving = root.loaded  // change() saves nothing before the first read
  }
  // A place on its way to Sunshift: further picks wait until its answer is in (actionProc.arrived).
  property bool placeSaving: false
  // A first place on its way: "saving" until Sunshift took it, "saved" until a read brings it, then "".
  property string landing: ""
  // SCHEDULE at the top of the view. With the keyboard in use the cursor goes to the first control under it, so
  // closing the search does not send it (and the view) down to the Change button (review of U19).
  // Settings folded meanwhile: SCHEDULE is hidden, and the view stays (UX review fix 2, C). A search open then keeps
  // the view and the cursor at its field (review 13.12., Codex F-004).
  function landAtSchedule() { if (!root.settingsShown || root.editingLocation) return; if (root.navOn) { var list = root.navStops(), head = scheduleHead.mapToItem(panelColumn, 0, 0).y, i = list.geo.findIndex(function(g) { return g.y >= head }); if (i >= 0) root.navGo(list, i) } root.scrollToTop(scheduleHead) }
  // After each read: the one that brings the saved first place moves the view a last time, once the panel settled.
  function placeSettled() { if (root.landing === "saved" && root.cfg.location) { root.landing = ""; Qt.callLater(root.landAtSchedule) } }

  InputProcess {
    id: actionProc
    property var okText: ""  // shown on success, unless the command's answer brings its own "note"; or a function making it
    property bool locates: false  // this command is the Wi-Fi lookup the panel waits for
    property var changes: null  // the settings this command saves, until its answer is in
    property var args: []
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
      if (said.error && actionProc.changes && "location" in actionProc.changes) root.landing = ""
      if (actionProc.changes && "location" in actionProc.changes) root.placeSaving = false
      root.refresh()
      root.reloadStatus()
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

  InputProcess {
    id: searchProc
    property int seq: 0  // the search this run answers; closing the search counts on, so a late answer is dropped
    property string query: ""  // the text it searched for: an answer to other text is not shown (F-007)
    property var before: null  // an online search's results and miss before it, given back if it fails (F-002)
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        root.searching = false
        searchLimit.stop()
        if (searchProc.seq !== root.searchSeq) return  // the search was closed meanwhile, also when it is open again
        if (root.live || searchProc.query !== root.clean(locationField.text)) { if (root.searchSaid()) root.note = ""; liveTimer.restart(); return }  // typed on meanwhile: the answer is stale, suggest for the new text
        var d = root.parse(text)
        if (!d) { root.searchFailed(root.tr("Location search failed.")); return }
        // A place list that cannot be read advises Search online: offered here as after a miss (external review of
        // 2.1, F-010). An online search that failed gets back what it had instead.
        if (d.ok === false) { root.searchFailed(d.error); if (!searchProc.before && d.unreadable === true) root.missedOffline = true; return }
        root.results = d.results || []
        if (d.online) root.searchedOnline = true  // the answer holds the network's: no second "Search online" (review F-002)
        // Enter searches only this computer (marketplace review of 1.8.7): a miss there offers the network instead.
        root.missedOffline = !root.results.length && !d.online
        root.say(root.results.length ? (root.searchedOnline ? root.tr("Choose a result. Sun times are then calculated on this computer.") : root.tr("Choose a result. Not listed? Search online.")) : root.missedOffline ? root.tr("Not in the place list on this computer. Search online?") : root.tr("No results. Try a town name or postal code."), false)
      }
    }
    // Also when the command could not be started at all.
    onRunningChanged: if (!running) { root.searching = false; searchLimit.stop() }
  }

  // Once the index is there: suggestions go on, a search that waited for it gets its whole time limit for the network
  // (review F-006), and the suggested place is worked out again with the place list's time zone (review F-003).
  // A failed preparation is said and not counted: the suggested place would keep this computer's time zone, so "Use"
  // stays disabled and a line under it points to Search (UX review R2-3). Its exit code says whether it worked.
  Process { id: prepareProc; command: root.cmd.concat(["locate", "--prepare"]); property bool exitSeen: false
    onRunningChanged: if (running) { prepareProc.exitSeen = false; root.prepareFailed = false } else { if (root.live) liveTimer.restart(); if (searchProc.running) searchLimit.restart(); prepareSettle.restart() }
    onExited: function(exitCode, exitStatus) { prepareProc.exitSeen = true; root.prepareEnded(exitStatus === 0 ? exitCode : -1) }
    stdout: StdioCollector { waitForEnd: true; onStreamFinished: root.prepareSaid(root.parse(text)) }
  }
  // A preparation that could not start leaves no exit code: after a moment it counts as failed.
  Timer { id: prepareSettle; interval: 2000; onTriggered: if (!prepareProc.exitSeen) root.prepareEnded(-1) }
  function prepareEnded(code: int) { root.prepareFailed = code !== 0; if (code !== 0) return; root.prepared++; if (root.opened && !root.cfg.location && !root.configUnreadable) root.refresh() }
  // The label of "Use": "…" while it waits for the place list, its own words (disabled) when the list failed.
  function useText(ready: bool, failed: bool, label: string): string { return ready || failed ? label : "…" }
  // A place list that cannot be read is said, not shown as "no places" (Astra on 2.0, A17).
  function liveSaid(d) { if (d.ok) root.results = d.results || []; else if (d.ok === false) { root.results = []; root.say(root.loc(d.error), true) } }
  function prepareSaid(d) { if (d && d.ok === false && root.opened) root.say(root.tr("The place list on this computer could not be prepared: %1", root.loc(d.error)), true) }

  InputProcess {
    id: liveProc
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var d = root.parse(text)
        // Show only answers to what is in the field now; a newer text asks again.
        if (root.live && d && root.liveQuery === root.clean(locationField.text)) root.liveSaid(d)
      }
    }
    onRunningChanged: if (!running && root.live && root.liveQuery !== root.clean(locationField.text)) liveTimer.restart()
  }

  // ------------------------------------------------------------ keyboard (gate N8)
  // A cursor as in Omarchy's own panels: the arrows and h j k l move it, Tab and Shift+Tab walk every control that is
  // shown (and go on to the next panel at either end), Enter or Space presses, Left and Right move a slider (with
  // Shift five steps), Delete removes an app, Esc closes the location search and then the panel. Like the display
  // panel, the cursor shows from the first key after opening. What each key means and where the cursor goes is
  // decided in PanelNav.js; a control the cursor can rest on says so with `navStop` and gives its `navName`.
  property bool navOn: false
  property var navItem: null       // the control under the cursor
  property int navIndex: -1        // its place among the controls, for when it goes away
  function navShows(item): bool { return root.navOn && root.navItem === item && !!item && item.visible }
  function navReset() { root.navOn = false; root.navItem = null; root.navIndex = -1 }
  // The controls shown now, in the order Tab walks them, with where they are.
  function navStops() {
    var found = []
    function walk(item) { if (!item || !item.visible) return; if (item.navStop === true) { found.push(item); return } for (var i = 0; i < item.children.length; i++) walk(item.children[i]) }
    walk(panelColumn)
    var geo = found.map(function(s) { var p = s.mapToItem(panelColumn, 0, 0); return { x: p.x, y: p.y, w: s.width, h: s.height, on: s.enabled } })
    var at = Nav.order(geo)
    return { items: at.map(function(i) { return found[i] }), geo: at.map(function(i) { return geo[i] }) }
  }
  // Where the cursor starts: the first control, or with no place yet the suggested place (or the search for one) in
  // the row under the curve.
  function navStart(list, delta: int): int {
    if (delta > 0 && root.settingsNeeded) { var first = list.items.indexOf(firstUseButton.visible && firstUseButton.enabled ? firstUseButton : firstSearchButton); if (first >= 0) return first }
    return Nav.tab(list.geo, -1, delta).to
  }
  function navGo(list, i: int) {
    if (i < 0 || i >= list.items.length) return
    var item = list.items[i]
    root.navOn = true; root.navItem = item; root.navIndex = i
    if (item !== curveStop) root.dayClear()
    // The text field takes the keys while the cursor is on it; every other control leaves them with the panel.
    if (item === locationField) { if (!locationField.activeFocus) locationField.forceActiveFocus() }
    else if (!keyCatcher.activeFocus) keyCatcher.forceActiveFocus()
    // A result under the cursor is the picked one: one row lit, and Enter in the field takes the same.
    if (typeof item.navResult === "number") root.picked = item.navResult
    else if (item !== locationField) root.picked = -1
    var f = scrollArea.contentItem, g = list.geo[i]
    f.contentY = root.scrollFor(g.y, g.h, f.contentY, f.height)
  }
  // The control under the cursor was hidden or removed: the one at its place (or prefer, when shown) takes over.
  function navCheck(prefer) {
    if (!root.navOn) return
    var list = root.navStops(), at = list.items.indexOf(root.navItem)
    if (at >= 0) { root.navIndex = at; return }
    var other = prefer ? list.items.indexOf(prefer) : -1
    var to = other >= 0 ? other : Nav.relocate(list.geo, root.navIndex)
    if (to < 0) { root.navItem = null; return }
    root.navGo(list, to)
  }
  // Rows of the shared lengths came or went: laid out first, as the cursor goes by where the controls are.
  function rowsShown() { pauseBox.forceLayout(); panelColumn.forceLayout(); root.navCheck(pauseBox.after(root.navItem)) }
  // Pause and hold share their buttons, and the one under the cursor may rest now (+5 min of a colour held until you let
  // go). The cursor goes on from there (external review of 2.3, F-002).
  readonly property bool endless: pauseBox.runs && !pauseBox.timed
  function endlessShown() { root.rowsShown(); if (root.navItem && !root.navItem.enabled) { root.navItem = null; root.navCheck() } }
  function navLater(prefer) { Qt.callLater(root.navCheck, prefer || null) }
  function navKey(event) {
    var a = Nav.action(event.key, event.text, event.modifiers, Qt.application.layoutDirection === Qt.RightToLeft)
    if (!a.act) return
    event.accepted = true
    root.navDo(a.act, a.big)
  }
  function navDo(act: string, big: bool) {
    if (act === "close") { if (root.editingLocation) root.editingLocation = false; else root.close(); return }
    var list = root.navStops(), at = list.items.indexOf(root.navItem)
    var back = act === "previous" || act === "up" || act === "last"
    // The first key shows the cursor where it starts; a control that went away hands it to its neighbour.
    if (!root.navOn || (at < 0 && root.navIndex < 0)) { root.navGo(list, root.navStart(list, back ? -1 : 1)); return }
    if (at < 0) { root.navGo(list, Nav.relocate(list.geo, root.navIndex)); return }
    var item = list.items[at]
    if (act === "next" || act === "previous") {
      var t = Nav.tab(list.geo, at, back ? -1 : 1)
      if (t.leave && root.switchPanel(back ? -1 : 1)) return
      root.navGo(list, t.leave ? Nav.tab(list.geo, -1, back ? -1 : 1).to : t.to)
    }
    else if (act === "down" || act === "up") root.navGo(list, Nav.vertical(list.geo, at, back ? -1 : 1))
    else if (act === "left" || act === "right") { if (typeof item.navAdjust === "function") { if (item.enabled) item.navAdjust(act === "right" ? 1 : -1, big) } else root.navGo(list, Nav.horizontal(list.geo, at, act === "right" ? 1 : -1)) }
    else if (act === "first" || act === "last") root.navGo(list, Nav.tab(list.geo, -1, back ? -1 : 1).to)
    else if ((act === "activate" || (act === "delete" && item.navDeletes === true)) && item.enabled && typeof item.navActivate === "function") item.navActivate()
  }
  // What shows or hides controls: the cursor is checked once the panel has settled.
  Connections {
    target: root
    function onInfoChanged() { Qt.callLater(root.rowsShown) }
    function onResultsChanged() { root.navLater() }
    function onSettingsShownChanged() { root.navLater() }
    function onEndlessChanged() { Qt.callLater(root.endlessShown) }
    function onStoppedChanged() { root.navLater() }
    function onSetupChanged() { root.navLater() }
    function onCanStartChanged() { root.navLater() }
    function onCanSearchOnlineChanged() { root.navLater() }
    function onCanForgetChanged() { root.navLater() }
    function onOldServiceChanged() { root.navLater() }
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
        barNight: root.barNight,
        barPreview: root.barPreview,
        wheelNight: root.wheelNight,
        barWheel: root.barWheel,
        barHeld: root.barHeld,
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
        picked: root.picked,
        cursor: root.navOn && root.navItem ? String(root.navItem.navName) : ""
      })
    }
    function pause(minutes: string): string { var m = parseInt(minutes, 10); root.pause(isNaN(m) || m < 0 ? 60 : m); return "ok" }
    function resume(): string { root.run(["resume"], root.tr("Filter returns gradually")); return "ok" }
    function evening(which: string): string { root.run([which === "tomorrow" ? "tomorrow" : "evening"], ""); return "ok" }
    function quit(): string { root.run(["quit"], root.tr("Sunshift is off · all screens neutral")); return "ok" }
    function start(): string { root.start(); return "ok" }
    // Types into the location search as a user would, for scripts and checks without a screenshot.
    function typeLocation(text: string): string {
      root.open(); root.editingLocation = true; locationField.text = text; root.typed(); return "ok"
    }
    // Presses Down, Up or Enter in the location search, the way the field's own key handlers do.
    function locationKey(name: string): string {
      if (name === "down" || name === "up") { root.picked = root.stepPick(root.picked, root.results.length, name === "down" ? 1 : -1); return "ok" }
      if (name === "enter") { root.accept(locationField.text); return "ok" }
      if (name === "online") { root.search(locationField.text, true); return "ok" }
      return root.tr("Use: %1", "down, up, enter, online")
    }
    // Presses a key in the panel, for checks without a screenshot: tab, shift+tab, down, up, left, right, shift+left,
    // shift+right, home, end, enter, delete or esc. Says which control the cursor is on then.
    function key(name: string): string {
      var acts = { "tab": "next", "shift+tab": "previous", down: "down", up: "up", left: "left", right: "right", "shift+left": "left", "shift+right": "right", home: "first", end: "last", enter: "activate", "delete": "delete", esc: "close" }
      if (!(name in acts)) return root.tr("Use: %1", Object.keys(acts).join(", "))
      root.navDo(acts[name], name.indexOf("shift+") === 0)
      return root.navOn && root.navItem ? String(root.navItem.navName) : ""
    }
    // Turns the wheel over a slider by so many pixels, for checks without a screenshot.
    function wheel(pixels: string): string { root.wheelOverSlider({ pixelDelta: { y: parseInt(pixels, 10) || 0 }, angleDelta: { y: 0 } }); return "ok" }
    // Turns the wheel over the bar icon by so much (120 a notch, up positive), for the same checks.
    function iconWheel(delta: string): string { root.iconWheel(parseInt(delta, 10) || 0); return "ok" }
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

  onOpenedChanged: if (opened) root.panelOpened(); else root.editingLocation = false
  // An error from the last opening is not shown again at once: "Loading …" and the 15-second limit start afresh (UX review R2-2).
  // A read that hangs since the panel was last open is replaced at once (review 13.12., Codex F-003).
  function panelOpened() { root.loadError = ""; root.readTick(); root.checkSetup(); root.navReset(); root.dayClear(); root.note = ""; root.settingsOpen = false; root.landing = ""; root.prepareFirstPlace() }
  Component.onCompleted: Registry.addPanel(root)
  Component.onDestruction: Registry.removePanel(root)
  // On settingsNeeded, not on loaded alone: a settings file repaired or removed while the panel is loaded makes a first
  // start without a change of loaded (UX review fix 2, A).
  onSettingsNeededChanged: root.prepareFirstPlace()
  // No place yet: the suggestion's time zone comes from the place list, whose index is built now (review F-003).
  // Not with an unreadable settings file: no place is chosen then, so the list is not needed (UX review R5-4).
  function prepareFirstPlace() { if (root.opened && root.settingsNeeded && !prepareProc.running) prepareProc.running = true }
  onResultsChanged: root.picked = -1
  // A chosen result or Cancel hides the focused field: give the keys back, so Esc and Tab still work.
  onEditingLocationChanged: if (!editingLocation) { root.searchSeq++; searchProc.running = false; liveProc.running = false; searchLimit.stop(); liveTimer.stop(); root.live = false; root.searchedOnline = false; root.missedOffline = false; root.results = []; if (root.opened) keyCatcher.forceActiveFocus(); var back = root.searchBack(root.searchFrom, changeButton); root.searchFrom = null; root.navLater(back) }
  onInfoChanged: curve.requestPaint()
  onFgChanged: curve.requestPaint()
  onAccentChanged: curve.requestPaint()
  onTemperatureChanged: curve.requestPaint()
  // The curve's words ("daylight", "warm", "now") are put into the language when it is painted: a new language
  // paints it again (UX review fix 2, H).
  Connections {
    target: words
    function onCatalogueChanged() { curve.requestPaint() }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.stopped ? "\uf011" : root.barError !== "" ? "\uf071" : (root.barPaused ? "\uf04c" : root.barProfile !== "" ? "\uf0eb" : root.phaseIcon(root.barPhase))
    active: root.barError !== "" || root.stoppedError !== ""
    tooltipText: root.opened ? "" : root.setup === "restart" ? "Sunshift · " + root.tr("updated, restart the bar") + "\n" + root.tr("Click: open") : root.stopped ? "Sunshift · " + root.tr("off") + (root.stoppedError ? " · " + root.loc(root.stoppedError) : "") + (root.wheelNight > 0 ? root.wheelTip("evening", root.wheelNight, 0, false) : "") + (root.canStart ? "\n" + root.tr("Right-click: start") : "") : root.canStart ? "Sunshift · " + root.tr("not running") + "\n" + root.tr("Right-click: start") : "Sunshift · " + (root.barError !== "" ? root.loc(root.barError) : (root.barPaused ? root.appTip(root.barApp) : (root.barProfile !== "" ? root.profileLabel(root.barProfile) + " · " : "") + root.barTemperature + " K" + (root.barPhase ? " · " + root.phaseName(root.barLate ? "late" : root.barPhase) : "") + root.brightnessTip(root.barBrightness)))
      + root.wheelTip(root.barWheel, root.wheelNight || (root.barWheel === "hold" ? root.barHeld : root.barNight), root.barDay, root.wheelPreviews(root.barPreview, root.wheelNight || root.barNight, root.barLate)) + "\n" + (root.rightAction === "toggle" ? root.tr("Right-click: pause 1 hour / resume") : root.tr("Click: open"))
    onPressed: function(b) {
      // The right-click also starts Sunshift again after it was quit or died (rightClick says when).
      if (b === Qt.RightButton && root.rightAction === "start") root.start()
      else if (b === Qt.RightButton && root.rightAction === "toggle") root.run(["toggle"], "")
      else root.toggle()
    }
    // While the wheel turns, the colour it chose stands beside the icon (as the battery's percentage does).
    labelText: root.wheelNight > 0 && !vertical ? root.wheelNight + " K" : ""
    slotSize: Style.bar.iconSlot * (labelText !== "" ? 3 : 1)
    onWheelMoved: function(delta) { root.iconWheel(delta) }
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

    // The keys of Omarchy's PanelKeyCatcher, read in PanelNav.js: its signals carry neither Shift (bigger slider
    // steps) nor a Tab that walks the controls before it goes on to the next panel.
    Item {
      id: keyCatcher
      anchors.fill: parent
      focus: true
      Keys.onPressed: function(event) { root.navKey(event) }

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

          // ---------- Finish the update (only after an update from Sunshift 1.9.x) ----------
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

            // What the update would change, before the click: the same rules as the update, nothing is written.
            PanelButton {
              root: rootItem
              visible: root.canPreview
              width: parent.width
              text: root.planOpen ? root.tr("Hide what will change") : root.tr("Show what will change")
              onClicked: { root.planOpen = !root.planOpen; if (root.planOpen && root.svc) root.svc.previewUpdate() }
            }

            Text {
              id: planListText
              visible: root.canPreview && root.planOpen && text !== ""
              textFormat: Text.PlainText
              text: root.planText()
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.Wrap
              width: parent.width
            }

            PanelButton {
              root: rootItem
              visible: root.setup !== "finishing" && root.setup !== "restart"
              width: parent.width
              // "takeover" also comes on a first install without 1.9, when nothing was updated: the button says what it does.
              text: root.setup === "failed" ? root.tr("Try again") : root.setup === "takeover" ? root.tr("Let Sunshift take over") : root.tr("Finish the update")
              active: true
              // The script that runs at the click: finish-update.sh after 1.9, else take-over.sh, also for "Try again".
              tooltipText: root.tr("Runs %1 from %2", Logic.updateScript(root.svc ? root.svc.check : ""), root.here)
              onClicked: if (root.svc) root.svc.finishUpdate()
            }

            // The panel is newer than the running bar, which has no Sunshift service yet. The restart ends the bar and
            // this panel with it, so the command runs detached (as Omarchy's own panels start theirs) and outlives it.
            PanelButton {
              root: rootItem
              id: restartButton
              visible: root.setup === "restart"
              width: parent.width
              text: root.tr("Restart the bar")
              active: true
              tooltipText: root.tr("Runs omarchy restart shell")
              onClicked: Quickshell.execDetached(["omarchy", "restart", "shell"])
            }
          }

          // ---------- What the update noted (final review of 2.1, update-1) ----------
          // Where an earlier hyprsunset.conf was put, what stays and why, a step left to do by hand: before, only a run
          // from a terminal showed it. Kept by the service until the next run, the bar's restart or Hide.
          Column {
            visible: root.updateNotes.length > 0 && root.setup !== "finishing"
            width: parent.width
            spacing: Style.space(8)

            Text {
              id: updateNotesText
              textFormat: Text.PlainText
              text: (root.setup === "failed" ? root.tr("Before it stopped, the update noted:") : root.tr("The update is finished. On the way it noted:")) + root.updateNotes.map(function (note) { return "\n" + "· " + root.loc(note) }).join("")
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.Wrap
              width: parent.width
            }

            PanelButton {
              root: rootItem
              width: parent.width
              text: root.tr("Hide these notes")
              onClicked: if (root.svc) root.svc.updateNotes = []
            }
          }

          // ---------- The first read failed (Codex on 2.0, F-003) ----------
          // Without it the panel said "Loading …" for good, and a first start never showed the place to choose.
          Column {
            id: loadFailedRow
            visible: !root.loaded && root.loadError !== ""
            width: parent.width
            spacing: Style.space(8)

            Text {
              textFormat: Text.PlainText
              text: root.tr("Sunshift's settings and times could not be loaded. The panel tries again every 30 seconds.")
              color: Commons.Color.urgent
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.Wrap
              width: parent.width
            }

            Text {
              textFormat: Text.PlainText
              text: root.loadError
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              wrapMode: Text.Wrap
              width: parent.width
            }

            PanelButton {
              root: rootItem
              width: parent.width
              text: root.tr("Try again")
              active: true
              onClicked: root.retryLoad()
            }
          }

          // ---------- Hero: moon or sun · title/status · Kelvin ----------
          Hero { root: rootItem }

          // ---------- A settings file that cannot be used ----------
          // Right under the hero line that says it in red, not in the folded settings: the button is the way out, so it is
          // in sight without opening anything. The location part still says what happened to the settings shown.
          Column {
            id: repairRow
            visible: root.configUnreadable
            width: parent.width
            spacing: Style.space(8)

            Text {
              textFormat: Text.PlainText
              text: root.tr("Repair keeps the damaged file beside the original as a copy. Every setting that is fine stays; a setting that does not pass goes back to the default, and a file that is no JSON starts over with the default settings. Wi-Fi location and OpenStreetMap stay off.")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.WordWrap
              width: parent.width
            }

            PanelButton {
              root: rootItem
              width: parent.width
              text: root.tr("Repair settings file")
              active: true
              onClicked: root.repairSettings()
            }
          }

          // ---------- Today's curve ----------
          // A control of its own since 2.1: the day preview. The keys walk the day on it, Left and Right a quarter of an
          // hour (Shift: an hour), Enter shows the colour of the time under the cursor (at first: now), and the screen
          // shows each time's colour until the keys rest (after Enter for 10 seconds: it has nothing to let go).
          CursorSurface {
            id: curveStop
            readonly property bool navStop: true
            readonly property string navName: root.tr("Today's colour curve")
            function navAdjust(delta: int, big: bool) { root.dayShow(Nav.dayStep(root.dayMinute, delta, big, root.info.now_minute), true); dayKeys.turn = root.previewTurn; dayKeys.restart() }
            Timer { id: dayKeys; property int turn: 0; interval: 600; onTriggered: if (dayKeys.turn === root.previewTurn) root.previewLetGo(dayKeys.turn) }
            function navActivate() { root.dayShow(root.dayMinute >= 0 ? root.dayMinute : Nav.dayStep(-1, 0, false, root.info.now_minute), true) }
            width: parent.width
            height: Style.space(76)
            hasCursor: root.navShows(curveStop)
            foreground: root.fg
            outline: true
            Canvas {
              id: curve
              anchors.fill: parent
              Accessible.role: Accessible.Graphic
              Accessible.name: root.tr("Today's colour curve")
              Accessible.description: root.curveText(root.info.curve, root.info.now_minute, root.temperature, root.stopped, root.info.bedtime || null)
                + (root.dayMinute >= 0 && Nav.curveAt(root.info.curve, root.dayMinute) > 0 ? " " + root.tr("Preview at %1: %2 K.", Nav.clockOf(root.dayMinute), Nav.curveAt(root.info.curve, root.dayMinute)) : "")
              onWidthChanged: requestPaint()
              // The pointer over the curve names the time and its colour; held and dragged, the screen shows the colour.
              MouseArea {
                id: dayArea
                anchors.fill: parent
                hoverEnabled: true
                preventStealing: true
                acceptedButtons: Qt.LeftButton
                cursorShape: Qt.SizeHorCursor
                function minute(mx) { return Nav.minuteAt(mx, Style.space(6), curve.width - Style.space(6)) }
                onPositionChanged: function(mouse) { root.dayShow(dayArea.minute(mouse.x), dayArea.pressed) }
                onPressed: function(mouse) { root.sliderHeld = true; root.dayShow(dayArea.minute(mouse.x), true) }
                onReleased: { root.sliderHeld = false; root.previewLetGo(root.previewTurn) }
                onCanceled: { root.sliderHeld = false; root.previewLetGo(root.previewTurn) }
                onExited: if (!dayArea.pressed && !root.navShows(curveStop)) root.dayClear()
                Component.onDestruction: if (dayArea.pressed) root.sliderHeld = false
              }
              PanelToolTip {
                visible: dayArea.containsMouse && !dayArea.pressed
                text: (root.info.curve || []).length < 2 ? root.tr("Today's colour curve is not read yet.")
                  : root.dayPreviews ? root.tr("Hold and drag along the curve: the screen shows the colour of each time for a moment.")
                  : root.oldService ? root.tr("Finish the update first: until then the screen shows no preview.")
                  : root.tr("Sunshift is not running, so there is no screen colour to preview.")
                fontFamily: root.fontFamily
              }
              onHeightChanged: requestPaint()

              onPaint: {
                var ctx = getContext("2d")
                ctx.reset()
                var pts = root.info.curve || []
                var labelHeight = Style.font.caption + Style.space(6)
                var left = Style.space(6), right = width - Style.space(6)
                var top = Style.space(6), bottom = height - labelHeight
                function x(minute) { return left + (right - left) * minute / 1440 }
                function y(kelvin) { return bottom - (kelvin - 1000) / 5500 * (bottom - top) }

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
                  // What high and low mean (UX A6): two small, dim words at the left edge, drawn before the curve so its
                  // line stays on top where the two meet.
                  var th = Style.font.caption, inset = left + Style.space(4), high = root.tr("daylight"), low = root.tr("warm")
                  ctx.font = th + "px \"" + root.fontFamily + "\""
                  ctx.fillStyle = root.css(root.fg, 0.55)
                  ctx.textAlign = "left"
                  ctx.textBaseline = "top"
                  ctx.fillText(high, inset, top)
                  ctx.textBaseline = "bottom"
                  ctx.fillText(low, inset, bottom)
                  var captions = [[inset, top, ctx.measureText(high).width, th], [inset, bottom - th, ctx.measureText(low).width, th]]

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

                  var now = Rules.nowMinute(root.info)
                  var at = Math.min(pts.length - 1, Math.floor(now / step))
                  var kelvin = at + 1 < pts.length ? pts[at] + (pts[at + 1] - pts[at]) * (now / step - at) : pts[at]
                  var dotR = Style.space(4)
                  ctx.fillStyle = root.css(root.fg, 1)
                  ctx.beginPath()
                  ctx.arc(x(now), y(kelvin), dotR, 0, Math.PI * 2)
                  ctx.fill()
                  // A pause or a profile: a ring where the screen really is (IMP-06).
                  var shown = root.temperature, ringBox = null
                  if (!root.stopped && shown > 0 && Math.abs(shown - kelvin) > 50) {
                    var ringY = y(Math.max(1000, Math.min(6500, shown)))
                    ctx.lineWidth = 2
                    ctx.strokeStyle = root.css(root.fg, 1)
                    ctx.beginPath()
                    ctx.arc(x(now), ringY, dotR, 0, Math.PI * 2)
                    ctx.stroke()
                    ringBox = [x(now) - dotR - 1, ringY - dotR - 1, 2 * dotR + 2, 2 * dotR + 2]  // with half its line
                  }
                  // "now" at the dot, only where it crosses neither the curve, a caption, the ring nor the hours (UX A6).
                  var word = root.tr("now"), line = []
                  for (var p = 0; p < pts.length; p++) line.push([x(p * step), y(pts[p])])
                  var spot = root.nowLabelSpot(x(now), y(kelvin), dotR, ctx.measureText(word).width, th, left, right, 0, bottom, captions, line, ringBox)
                  if (spot) {
                    ctx.fillStyle = root.css(root.fg, 0.55)
                    ctx.textAlign = "left"
                    ctx.textBaseline = "top"
                    ctx.fillText(word, spot[0], spot[1])
                  }
                  // The day preview (2.1): a line at the chosen time, a dot on the curve, and its clock and colour at the
                  // top, beside the line on the side with room, below the caption "daylight" where they would meet.
                  if (root.dayMinute >= 0) {
                    var dx = x(root.dayMinute), dy = y(Nav.curveAt(pts, root.dayMinute))
                    ctx.lineWidth = 1
                    ctx.strokeStyle = root.css(root.fg, 0.55)
                    ctx.beginPath()
                    ctx.moveTo(Math.round(dx) + 0.5, top)
                    ctx.lineTo(Math.round(dx) + 0.5, bottom)
                    ctx.stroke()
                    ctx.fillStyle = root.css(root.accent, 1)
                    ctx.beginPath()
                    ctx.arc(dx, dy, dotR, 0, Math.PI * 2)
                    ctx.fill()
                    var tag = Nav.clockOf(root.dayMinute) + " · " + Nav.curveAt(pts, root.dayMinute) + " K"
                    var tw = ctx.measureText(tag).width, onLeft = dx + Style.space(4) + tw > right
                    var tx = onLeft ? dx - Style.space(4) - tw : dx + Style.space(4), ty = top
                    if (tx < captions[0][0] + captions[0][2] + Style.space(4)) ty = top + th + Style.space(2)
                    ctx.fillStyle = root.css(root.fg, 1)
                    ctx.textAlign = "left"
                    ctx.textBaseline = "top"
                    ctx.fillText(tag, tx, ty)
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
          }

          // Until the preview was tried once: how to try it (2.1, first-use review; before only a tooltip said so).
          Text {
            visible: root.hints && !root.previewTried && root.dayPreviews && (root.info.curve || []).length >= 2
            width: parent.width
            textFormat: Text.PlainText
            text: root.tr("Hold and drag along the curve to try a time of day.")
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }

          // No place yet (UX C1): the place section is the last one, far below every other block, and nothing up here said
          // that the fixed times rule meanwhile. This row says so right under the curve and offers the suggested place
          // and the search. Only for a real first start: loaded, no place, the settings file read.
          Column {
            id: firstPlaceRow
            visible: root.settingsNeeded
            width: parent.width
            spacing: Style.space(8)

            Text {
              width: parent.width
              textFormat: Text.PlainText
              text: root.firstPlaceText() + (root.suggestionBlocked ? "\n" + root.blockedText : "")
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              wrapMode: Text.WordWrap
            }

            Flow {
              width: parent.width
              spacing: Style.space(6)

              PanelButton {
                root: rootItem
                id: firstUseButton
                visible: !!root.info.suggestion
                text: root.useText(root.canUseSuggestion, root.prepareFailed, root.tr("Use %1", root.info.suggestion ? root.info.suggestion.name : ""))
                enabled: root.canUseSuggestion  // until a read after the place list names the suggestion's time zone
                onClicked: root.choose(root.info.suggestion)
              }
              PanelButton {
                root: rootItem
                id: firstSearchButton
                text: root.tr("Search")
                onClicked: root.showSearch(firstSearchButton)
              }
              PanelButton {
                root: rootItem
                id: firstLaterButton
                text: root.tr("Keep fixed times")
                onClicked: root.change({ place_later: true }, root.tr("Fixed times kept · choose a place under Show settings when you want sun times"))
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
          // True colours or a colour of your own, day and night, for the same lengths (the user's choice, 04.12. and 24.12.).
          // With nothing running the slider only chooses; while a pause or a hold runs it changes the colour.
          PanelSeparator { foreground: root.fg }

          PauseBlock { id: pauseBox; root: rootItem }

          // ---------- Profiles ----------
          // One click: a colour (and for some a brightness) until the morning; the schedule stays as it is.
          // Not bound to profileGrid.visible: the grid sits inside this column, so an empty list once (before the first
          // read) hid both for good, and no profile button was ever shown (seen 28.11.).
          PanelSeparator { foreground: root.fg; visible: root.showProfiles }

          Column {
            width: parent.width
            spacing: Style.space(10)
            visible: root.showProfiles

            // NONE, not OFF: OFF beside PROFILE read as "Sunshift is off" while the screen was warm.
            SectionHead {
              root: rootItem
              title: root.tr("PROFILE")
              value: root.barError === Logic.NOT_RUNNING ? root.tr("NOT RUNNING") : root.info.profile && !root.holding ? String(root.info.profile.until_text).toUpperCase() : root.tr("NONE")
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
                  root: rootItem
                  required property var modelData
                  readonly property bool chosen: !!root.info.profile && root.info.profile.key === modelData.key
                  width: profileGrid.cellWidth
                  text: modelData.name
                  choice: true
                  active: chosen
                  tooltipText: chosen ? root.tr("Back to your schedule") : root.profileTip(modelData)
                  onClicked: chosen ? root.run(["profile", "off"], root.tr("Back to your schedule"))
                                    : root.run(["profile", modelData.key], root.tr("%1 until the morning", modelData.name))
                }
              }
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
              text: root.tr("Pause for apps")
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
                  root: rootItem
                  id: removeButton
                  readonly property bool navDeletes: true  // Delete or x on it removes the app, as in Omarchy's lists
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  text: root.tr("Remove")
                  onClicked: root.run(["app", "remove", "--", appRow.modelData], root.tr("%1 removed", appRow.modelData))
                }
              }
            }

            PanelButton {
              root: rootItem
              width: parent.width
              text: root.tr("Add the app in front")
              onClicked: root.run(["app", "add"], root.tr("App added · true colours while it is in front"))
            }

            Note {
              root: rootItem
              brief: root.tr("True colours while one of these apps is in front.")
              more: root.tr("For photo editing or films. Add adds the app you used last before opening this panel; Sunshift reads only the app's name, never what is in its window.")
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
              text: root.tr("Pause in full screen")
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
                root: rootItem
                width: fullscreenButtons.cellWidth
                text: root.tr("Off")
                choice: true
                active: root.loaded && !root.cfg.pause_fullscreen  // no mark before the settings are read (UX review R5-3)
                onClicked: root.change({ pause_fullscreen: false }, root.tr("Full-screen pause off"))
              }
              PanelButton {
                root: rootItem
                width: fullscreenButtons.cellWidth
                text: root.tr("On")
                choice: true
                active: root.loaded && !!root.cfg.pause_fullscreen
                onClicked: root.change({ pause_fullscreen: true }, root.tr("Full-screen pause on · true colours in full screen"))
              }
            }

            Note {
              root: rootItem
              brief: root.tr("On: true colours while a window fills the screen (Super + F).")
              more: root.tr("For films and games. Full width and the screensaver do not count.")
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
              root: rootItem
              visible: !root.stopped && !root.oldService  // the service of Sunshift 1.9 would not hear it
              text: root.tr("Quit Sunshift")
              // The label stays short so the three buttons fit in one row; the tooltip says it is more than closing.
              tooltipText: root.tr("Off on every screen until you start it again or log in next time")
              onClicked: root.run(["quit"], root.tr("Sunshift is off · all screens neutral"))
            }

            // Schedule, colours and location unfold right under these buttons (the user's choice, 02.12.). Shown also
            // for the running location search: one click folds it all, search included.
            PanelButton {
              root: rootItem
              id: settingsButton
              text: root.settingsShown ? root.tr("Hide settings") : root.tr("Show settings")
              tooltipText: root.settingsShown ? "" : root.settingsSummary()
              enabled: !root.settingsNeeded
              onClicked: if (root.settingsShown) { root.settingsOpen = false; root.editingLocation = false } else root.settingsOpen = true
            }

            PanelButton {
              root: rootItem
              text: root.hints ? root.tr("Hide hints") : root.tr("Show hints")
              tooltipText: root.tr("The grey notes under the settings")
              enabled: root.loaded
              onClicked: root.change({ hints: !root.hints }, "")  // no message: the notes appearing or going say it
            }
          }

          // Quit's note right under its button (review C4), not past the unfolded settings far below it.
          Note {
            root: rootItem
            visible: root.hints && !root.stopped && !root.oldService  // only with its button (UX review R5-2)
            brief: root.tr("Quit turns the filter off on every screen until you start Sunshift again or log in next time.")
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

            ScheduleBlock { id: scheduleBox; root: rootItem }

            // ---------- Colors and fade ----------
            PanelSeparator { foreground: root.fg }

            SliderBlock {
              root: rootItem
              title: root.tr("DAYTIME")
              saved: root.tr("Daytime saved")
              unit: "K"
              key: "day"
              minimum: 2500
              maximum: 6500
              step: 100
              value: Number(root.cfg.day) || 6500
            }

            SliderBlock {
              root: rootItem
              title: root.tr("EVENING")
              saved: root.tr("Evening saved")
              unit: "K"
              key: "night"
              preview: true
              minimum: 1000
              maximum: 6500
              step: 100
              value: Number(root.cfg.night) || 4000
            }

            SliderBlock {
              root: rootItem
              title: root.tr("FADE")
              saved: root.tr("Fade saved")
              unit: root.tr("min")
              override: root.fadeOverride(root.info.twilight, root.solar && !!root.cfg.twilight)
              key: "transition"
              minimum: 5
              maximum: 180
              step: 5
              value: Number(root.cfg.transition) || 60
            }

            SliderBlock {
              root: rootItem
              title: root.tr("BRIGHTNESS")
              saved: root.tr("Brightness saved")
              unit: "%"
              key: "brightness"
              override: root.brightnessOverride(root.barBrightnessBy, root.barProfile, root.barApp, root.barBrightness, Number(root.cfg.brightness) || 100)
              minimum: 40
              maximum: 100
              step: 5
              value: Number(root.cfg.brightness) || 100
            }

            Note {
              root: rootItem
              brief: root.tr("Lower Kelvin is warmer light. Fade is how long the change takes; with Fade through twilight, dawn and dusk set it, and Fade counts only on days without them.")
              more: root.tr("Brightness dims below the screen's own minimum, day and night. Turning a laptop screen above half brightness sets the Brightness slider back to 100 % and ends the dimming.")
            }

            // Only with a screen of the laptop's own whose brightness can be set. Off at first: at 1 % some screens are hardly readable.
            PanelButton {
              root: rootItem
              id: laptopButton
              visible: !!root.info.laptop
              width: parent.width
              enabled: root.loaded
              text: root.tr("Laptop screen at 1 % while dimmed")
              choice: true
              active: !!root.cfg.laptop_low
              tooltipText: root.tr("While a profile or the bedtime dims, the laptop's own brightness goes to 1 %, and back afterwards")
              onClicked: root.change({ laptop_low: !root.cfg.laptop_low }, root.cfg.laptop_low ? root.tr("Laptop brightness stays as you set it") : root.tr("Laptop brightness goes to 1 % while a profile or the bedtime dims"))
            }

            Note {
              root: rootItem
              visible: !!root.info.laptop && root.hints
              brief: root.tr("Leave this off if your screen is too dark at 1 %.")
              more: root.tr("Change the laptop's brightness while it is down and yours stays, until the next dimming begins. Above half, it ends the dimming too.")
            }

            // The optional shortcuts: the one thing Sunshift writes into Hyprland's settings, and only on this click.
            PanelButton {
              root: rootItem
              id: keysButton
              width: parent.width
              enabled: root.loaded
              text: root.info.shortcuts ? root.tr("Remove Super + brightness keys") : root.tr("Add Super + brightness keys")
              tooltipText: root.info.shortcuts ? root.tr("Takes Sunshift's line out of hyprland.lua and removes hypr/sunshift_keys.lua") : root.tr("Adds hypr/sunshift_keys.lua and one line in hyprland.lua that loads it")
              onClicked: root.run(["keys", root.info.shortcuts ? "remove" : "add"], "")
            }

            Note {
              root: rootItem
              brief: root.info.shortcuts ? root.tr("Super + brightness keys change Brightness in 5 % steps; brightness up at full ends the dimming.") : root.tr("Super + brightness keys can change Brightness in 5 % steps.")
              more: root.info.shortcuts ? root.tr("Removing Sunshift takes them out too, as long as Sunshift is switched on then. Switched off before, they stay in Hyprland's settings and do nothing: remove them here first, or by hand as docs/DETAILS.md says.") : root.tr("The button adds them to Hyprland's settings (one file and one line), and takes them out again.")
            }

            // Omarchy's own night-light icon says what Sunshift's icon says. Sunshift changes the bar only on this
            // click; without indicators in the bar there is nothing to offer.
            PanelButton {
              root: rootItem
              id: indicatorButton
              width: parent.width
              visible: root.indicatorState === "shown" || root.indicatorState === "hidden"
              enabled: root.loaded
              text: root.indicatorState === "hidden" ? root.tr("Show Omarchy's night-light icon") : root.tr("Hide Omarchy's night-light icon")
              tooltipText: root.indicatorState === "hidden" ? root.tr("Puts NightLight back into the bar's indicators, where it was") : root.tr("Takes NightLight out of the bar's indicators; Sunshift remembers its place")
              onClicked: root.run(["indicator", root.indicatorState === "hidden" ? "show" : "hide"], "")
            }

            Note {
              root: rootItem
              visible: root.hints && indicatorButton.visible
              brief: root.tr("Sunshift's icon shows the night light, so Omarchy's own icon can go; this changes the bar's list of indicators.")
            }

            // ---------- Bedtime: the late stage of the evening ----------
            // Off by default. From a bedtime of the user's own the screen gets warmer still and, if wanted, darker, until
            // the morning fade; the panel's curve shows it.
            PanelSeparator { foreground: root.fg }

            BedtimeBlock { id: bedtimeBox; root: rootItem }

            // ---------- Screens ----------
            // Single screens neutral: only with python-pywayland, which Sunshift's helper (share/ctm.py) needs; else
            // one line says which package to install.
            PanelSeparator { foreground: root.fg }

            ScreensBlock { id: screensBox; root: rootItem }

            // ---------- Location ----------
            PanelSeparator { foreground: root.fg }

            LocationBlock { id: locationBox; root: rootItem }

            WifiBlock { id: wifiBox; root: rootItem }

          }
          // ---------- End of the settings ----------

          Item {
            width: parent.width
            height: Style.space(4)
          }
        }
      }
    }
  }

  // SectionHead, Note, PanelButton, TimeRow and SliderBlock are files of their own, beside this one.
}
