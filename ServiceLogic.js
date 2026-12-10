.pragma library

// What Sunshift's service in the bar (Service.qml) decides, kept free of QML so the tests can run it with node:
// how the status file reads, what Omarchy's night-light commands mean for Sunshift, when the background process is
// started again, and how the commands sent through the bar map onto the program's own.

var PLUGIN_ID = "passport0819.sunshift"
var NOT_RUNNING = "Sunshift is not running."
var STALE_AFTER = 12        // seconds: Sunshift 1.9 writes its status every 5 at least; 2.0 only when it changes
var LOCKED = 3              // the program's exit code when another Sunshift already runs
var UPDATED = 75            // the program's exit code when a newer version of it is on disk: started again at once
var STEADY_AFTER = 60000    // ms: a run this long was no failed start
var USE = "Use: omarchy-shell " + PLUGIN_ID + " "

function parse(text) {
  try { return JSON.parse(String(text || "").trim() || "null") } catch (e) { return null }
}

// Whether the status counts as the word of a running program: the bar's own process runs (alive; the status is
// written only when it changes, so its age says nothing then), or it was written within the last STALE_AFTER seconds
// (by Sunshift 1.9's service, or just before the process ended).
function current(s, now, alive) {
  return !s.stopped && (alive === true || s.updated !== undefined && now - Number(s.updated) <= STALE_AFTER)
}

// The status file as the service needs it. now: seconds since 1970; alive: the bar's own process runs.
function view(text, now, alive) {
  var s = parse(text)
  if (!s || typeof s !== "object") s = {}
  var stopped = !!s.stopped
  var fresh = current(s, now, alive)
  return {
    stopped: stopped,                       // quit by the user
    running: fresh,                         // the background process is alive
    paused: fresh && !!s.paused,
    temperature: fresh && s.temperature !== undefined && s.temperature !== null ? Number(s.temperature) : null,
    brightness: fresh && s.brightness !== undefined && s.brightness !== null ? Number(s.brightness) : 100,
    error: stopped ? String(s.error || "") : !fresh ? NOT_RUNNING : String(s.error || "")
  }
}

// What `status` answers: the status file's content, as the program's own `status` command gives it.
function statusAnswer(text, now, alive) {
  var s = parse(text)
  if (!s || typeof s !== "object") s = {}
  if (s.stopped) return { stopped: true, error: typeof s.error === "string" && s.error ? s.error : null }
  if (!current(s, now, alive)) s.error = NOT_RUNNING
  return s
}

// What `omarchy-shell nightlight status` answers. Omarchy's own night light means "the screen is warm now"; for
// Sunshift "enabled" is: it runs and is not paused, also by day when the screen is neutral.
function nightlightStatus(v) {
  return { enabled: v.running && !v.paused, temperature: v.temperature }
}

// Omarchy's `nightlight toggle`, `enable` and `disable`: pause and resume, as the night-light key does. Returns what
// to answer at once, the program's command to run (or null), and whether to start Sunshift first (after Quit, or when
// its process died). legacy: the service of Sunshift 1.9 is still in charge, and this one stays out of its way.
function nightlightAction(action, v, legacy) {
  var on = v.running && !v.paused
  var word = function(enabled) { return enabled ? "enabled" : "disabled" }
  if (legacy) return { answer: word(on), run: null, start: false }
  if (action === "toggle") action = on ? "disable" : "enable"
  if (action === "enable") {
    if (!v.running) return { answer: "enabled", run: ["resume"], start: true }
    return { answer: "enabled", run: v.paused ? ["resume"] : null, start: false }
  }
  if (action === "disable") {
    // The key's own length: an hour. Off for longer is the panel's pause, or Quit.
    return { answer: "disabled", run: on ? ["pause", "--minutes", "60"] : null, start: false }
  }
  return { answer: word(on), run: null, start: false }
}

// How long to wait before the background process is started again: 1, 2, 4 ... seconds, a minute at most.
function backoffMs(failures) {
  var n = Math.max(0, Math.min(6, Number(failures) || 0))
  return Math.min(60000, 1000 * Math.pow(2, n))
}

// The background process ended. code: its exit code, -1 when a signal ended it. wanted: the service still wants it
// (the plugin is on, no Sunshift 1.9 is in charge). Asked to end (0: Quit, or the service stopped it) it stays off;
// after anything else it is started again, later each time it fails in a row. A newer version on disk (UPDATED) is
// started at once and is no failure.
function afterExit(o) {
  var failures = Number(o.failures) || 0
  if (Number(o.ranMs) >= STEADY_AFTER) failures = 0
  if (!o.wanted || o.code === 0) return { restart: false, delayMs: 0, failures: 0 }
  if (o.code === UPDATED) return { restart: true, delayMs: 0, failures: failures }
  return { restart: true, delayMs: backoffMs(failures), failures: failures + 1 }
}

// What migration/check.sh said: with the service of Sunshift 1.9 still set up, the bar's own process is not started
// beside it.
function mayStart(check) { return String(check || "").trim() !== "service" }

// What the panel shows at its top: "restart" (the panel is newer than the running bar: no service yet), "finishing",
// "failed", "legacy" (Sunshift 1.9 is still installed), "takeover" (Omarchy's own night light still answers the key),
// or "" when all is done.
function updateState(o) {
  if (!o.service) return "restart"
  if (o.finishing) return "finishing"
  if (o.error) return "failed"
  var check = String(o.check || "").trim()
  if (check === "service" || check === "leftovers") return "legacy"
  if (o.checked && !o.ownsNightlight) return "takeover"
  return ""
}

function whole(text) { return /^[0-9]{1,9}$/.test(String(text)) }

// A command sent through the bar (omarchy-shell passport0819.sunshift <name> <arguments>), as the program's own
// arguments: { args: [...] }, or { error: "Use: ..." } when the arguments do not fit. The bar's commands take a fixed
// number of arguments, so each of the program's optional ones has a command of its own.
function command(name, a) {
  a = (a || []).map(String)
  var use = function(text) { return { error: USE + text } }
  switch (name) {
  case "toggle": case "resume": case "evening": case "tomorrow": case "quit":
    return { args: [name] }
  case "pause":
    return whole(a[0]) ? { args: ["pause", "--minutes", a[0]] } : use("pause <minutes>   (0: until you resume)")
  case "extend":
    return whole(a[0]) ? { args: ["extend", "--minutes", a[0]] } : use("extend <minutes>")
  case "brightness":
    return ["up", "down", "key"].indexOf(a[0]) !== -1 ? { args: ["brightness", a[0]] } : use("brightness up|down|key")
  case "profile":
    return /^[a-z][a-z-]{0,30}$/.test(a[0]) ? { args: ["profile", a[0]] } : use("profile reading|movie|candlelight|late-night|off")
  case "hold":
    if (whole(a[0]) && whole(a[1])) return { args: ["hold", a[0], "--minutes", a[1]] }
    if (whole(a[0]) && (a[1] === "evening" || a[1] === "tomorrow")) return { args: ["hold", a[0], "--until", a[1]] }
    return use("hold <Kelvin> <minutes>|evening|tomorrow   (0 minutes: until you let go)")
  case "holdExtend":
    return whole(a[0]) ? { args: ["hold", "extend", "--minutes", a[0]] } : use("holdExtend <minutes>")
  case "holdColour":
    return whole(a[0]) ? { args: ["hold", "colour", a[0]] } : use("holdColour <Kelvin>")
  case "holdOff":
    return { args: ["hold", "off"] }
  case "set":
    return parse(a[0]) && typeof parse(a[0]) === "object" ? { args: ["set", a[0]] } : use("set '<JSON object of settings>'")
  case "appAdd":
    return { args: ["app", "add"] }
  case "appList":
    return { args: ["app", "list"] }
  case "appRemove":
    return a[0] && a[0].trim() ? { args: ["app", "remove", "--", a[0]] } : use("appRemove <window class>")
  case "locate":
    return a[0] && a[0].trim() ? { args: ["locate", "--offline", "--", a[0]] } : use("locate <town or postal code>")
  case "locateOnline":
    return a[0] && a[0].trim() ? { args: ["locate", "--online", "--", a[0]] } : use("locateOnline <town or postal code>")
  case "forgetSearches":
    return { args: ["locate", "--forget"] }
  case "keys":
    return ["add", "remove", "status"].indexOf(a[0]) !== -1 ? { args: ["keys", a[0]] } : use("keys add|remove|status")
  }
  return use("<command>   (see the README's command list)")
}

// What a finished command leaves for `result`: its output, the last line of its error text, and its exit code.
function result(name, out, err, code) {
  var lines = String(err || "").trim().split("\n")
  var answer = parse(out)
  var failed = code !== 0 || (answer && answer.ok === false)
  return {
    command: name,
    ok: !failed,
    code: code,
    output: answer !== null ? answer : String(out || "").trim(),
    error: failed ? (answer && answer.error ? String(answer.error) : lines[lines.length - 1].replace(/^sunshift: /, "")) : ""
  }
}

// The last line of what "Finish the update" printed when it failed, without its "Error: ".
function lastError(text) {
  var lines = String(text || "").trim().split("\n").filter(function(line) { return line.trim() })
  return lines.length ? lines[lines.length - 1].replace(/^Error: /, "") : "The update did not finish."
}

// For the tests, which load this file with node; QML ignores it.
if (typeof module !== "undefined") {
  module.exports = { PLUGIN_ID: PLUGIN_ID, NOT_RUNNING: NOT_RUNNING, LOCKED: LOCKED, UPDATED: UPDATED, parse: parse, view: view, statusAnswer: statusAnswer,
    nightlightStatus: nightlightStatus, nightlightAction: nightlightAction, backoffMs: backoffMs, afterExit: afterExit,
    mayStart: mayStart, updateState: updateState, command: command, result: result, lastError: lastError }
}
