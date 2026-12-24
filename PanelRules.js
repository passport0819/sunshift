.pragma library

// What the panel decides, as functions of plain values: whether a button may start Sunshift, which of the controls wait
// for the first answer, what a number on the screen is when the status does not say, the command a search runs.
// They were conditions inside Panel.qml and its parts, and the tests could only read their text; now they are run with
// node (tests/test_rules.py). Where the program decides the same (the hold's range, the late colour, how far a sun
// time may be moved), tests/test_cross.py holds both to one answer.

// The range of a held colour and of the evening colour, as the program checks it (HOLD in sunshift.py).
var HOLD_RANGE = { minimum: 1000, maximum: 6500, step: 100 }
// A sun time is moved in steps of this many minutes, but never further than the limit (validate in sunshift.py).
var OFFSET_STEP = 30
var OFFSET_LIMIT = 360
// What the panel shows for a setting that is missing (the program's DEFAULT).
var NIGHT_DEFAULT = 4000
var BEDTIME_NIGHT_DEFAULT = 2700
var LATE_LOWEST = 1000   // the late colour's slider starts at hyprsunset's lowest
var LATE_LONGEST_FOR_SLIDER = 1100   // the slider has some length even where the evening colour is at 1000 K

// Whether the Start button shows: the program was quit or does not run, the bar has a service to start it with, and
// no service of Sunshift 1.9 stands in the way.
function canStart(stopped, barError, notRunningText, hasService, oldService) {
  return (!!stopped || barError === notRunningText) && !!hasService && !oldService
}

// Whether the settings file could not be used (the service reports the defaults then).
function configUnreadable(info) { return !!(info && info.config_unreadable) }

// Whether the first start is on: the answer is in, no place was ever chosen, the file is fine and the user did not
// ask to keep fixed times.
function settingsNeeded(loaded, cfg, unreadable) {
  return !!loaded && !cfg.location && !unreadable && cfg.place_later !== true
}

// Whether the status is the word of a running program: the bar's service runs, or it was written within staleAfter
// seconds (the program writes it only when it changes).
function isFresh(s, serviceRuns, nowSeconds, staleAfter) {
  return serviceRuns === true || (s.updated !== undefined && nowSeconds - Number(s.updated) <= staleAfter)
}

// What the bar icon takes from the status file: each value only while the status is fresh, else what says nothing.
function barFacts(s, fresh, notRunningText) {
  var quit = !!s.stopped
  return {
    stopped: quit,
    stoppedError: quit && s.error ? String(s.error) : "",
    // An old status is a dead program, whatever error it last wrote: then the Start button shows.
    error: quit ? "" : !fresh ? notRunningText : s.error ? String(s.error) : "",
    paused: fresh && !!s.paused,
    temperature: fresh && s.temperature !== undefined ? Number(s.temperature) : 0,
    phase: fresh && s.phase ? String(s.phase) : "",
    brightness: fresh && s.brightness !== undefined ? Number(s.brightness) : 100,
    brightnessBy: fresh && s.brightness_by ? String(s.brightness_by) : "",
    profile: fresh && s.profile ? String(s.profile) : "",
    app: fresh && s.app ? String(s.app) : "",
    night: fresh && Number(s.night) > 0 ? Number(s.night) : 0,
    day: fresh && Number(s.day) > 0 ? Number(s.day) : 0,
    wheel: fresh && s.wheel === "hold" ? "hold" : "evening",
    held: fresh && Number(s.held) > 0 ? Number(s.held) : 0,
    late: fresh && s.late === true,
    preview: fresh && s.preview && Number(s.preview.temperature) > 0 ? Number(s.preview.temperature) : 0
  }
}

// Whether the open panel reads its data again at once: what it shows changed since the last status.
function readsAgain(key, lastKey, opened) { return key !== lastKey && !!opened }

// The colour shown now in Kelvin: the bar's own, else what the data says, else none (0).
function shownTemperature(barTemperature, info) {
  return barTemperature > 0 ? barTemperature : info.temperature !== undefined && info.temperature !== null ? Number(info.temperature) : 0
}

// The minute of the day the curve's mark stands at: within the day, 0 when it is not known.
function nowMinute(info) { return Math.max(0, Math.min(1440, Number(info && info.now_minute) || 0)) }

// The range of the held colour's slider: the program's, as the data says it, else the one it has always had.
function holdRange(info) { return (info && info.hold) || HOLD_RANGE }

// Which side the switch over the shared lengths shows: the one clicked ("true" or "own"), else what rules the screen, a
// pause before a held colour, and true colours when neither runs.
function ownColour(side, paused, holding) { return side ? side === "own" : !!holding && !paused }

// What comes after a pause that runs over a held colour: "hold" when it lasts longer than the pause (for one until you
// resume nobody knows, and the line names the hold's end), "schedule" when it ends first, "" without both.
function afterPause(info) {
  var p = info && info.profile
  if (!info || !info.paused || !p || p.key !== "hold" || !p.until_text) return ""
  var hold = Number(p.until), pause = Number(info.until)
  return hold === -1 || pause === -1 || hold > pause ? "hold" : "schedule"
}

// Whether a sun time may be moved another step (delta: +30 later, -30 earlier): the answer is in, and in sun mode the
// offset stays within the limit. Fixed times are moved without a limit (they wrap round the day).
function offsetMayMove(loaded, solar, offset, delta) {
  if (!loaded) return false
  if (!solar) return true
  var next = Number(offset) + delta
  return delta < 0 ? next >= -OFFSET_LIMIT : next <= OFFSET_LIMIT
}

// Whether a slider can be moved: the answer is in, and there is something to choose (its ceiling is above its lowest).
function sliderEnabled(loaded, ceiling, minimum) { return !!loaded && ceiling > minimum }

// The late colour's slider: it is never cooler than the evening colour, which is its ceiling; it is as long as the
// evening colour allows, and at least some length.
function bedtimeColour(cfg) {
  var night = Number(cfg.night) || NIGHT_DEFAULT
  return {
    minimum: LATE_LOWEST,
    maximum: Math.max(LATE_LONGEST_FOR_SLIDER, night),
    ceiling: night,
    value: Math.min(Number(cfg.bedtime_night) || BEDTIME_NIGHT_DEFAULT, night)
  }
}

// How a search for a place may look: online (OpenStreetMap too only when the user allowed it) or on this computer.
function searchFlags(online, osm) { return online ? (osm ? ["--online"] : ["--online", "--no-osm"]) : ["--offline"] }

// What to run for it: the program's arguments with the text after "--", so a text that starts with a dash is a text and
// no option.
function searchArgs(text, online, osm) { return ["locate"].concat(searchFlags(online, osm), ["--", String(text || "")]) }

// What to run while typing: the offline search only, and never online.
function liveArgs(query) { return ["locate", "--live", "--offline", "--", query] }

// The switches that send something: the answer is in and what the file says about them is known. OpenStreetMap's two
// buttons and Wi-Fi's Off button wait for that; Wi-Fi's On is also locked while a lookup runs, Off stays to cancel it.
function osmSwitchEnabled(loaded, consentUnknown) { return !!loaded && !consentUnknown }
function wifiOffEnabled(loaded, consentUnknown, locating) { return !!loaded && (!consentUnknown || !!locating) }
function wifiOnEnabled(loaded, consentUnknown, locating) { return !!loaded && !locating && !consentUnknown }

// The state line under the big number: an error is shown in full (wrapped, not cut), anything else on one line.
function stateLineFull(error) { return !!error }
