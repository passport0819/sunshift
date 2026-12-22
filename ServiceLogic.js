.pragma library

// What Sunshift's service in the bar (Service.qml) decides, kept free of QML so the tests can run it with node:
// how the status file reads, what Omarchy's night-light commands mean for Sunshift, when the background process is
// started again, and how the commands sent through the bar map onto the program's own.

var PLUGIN_ID = "passport0819.sunshift"
var NOT_RUNNING = "Sunshift is not running."
var NOT_NEUTRAL = "colours not reset; run: omarchy-restart-hyprsunset"  // as the program says it (NOT_NEUTRAL)
var STALE_AFTER = 12        // seconds: Sunshift 1.9 writes its status every 5 at least; 2.0 only when it changes
var LOCKED = 3              // the program's exit code when another Sunshift already runs
var UPDATED = 75            // the program's exit code when a newer version of it is on disk: started again at once
var STEADY_AFTER = 60000    // ms: a run this long was no failed start
var USE = "Use: omarchy-shell " + PLUGIN_ID + " "
var NIGHT = { minimum: 1000, maximum: 6500, step: 100 }  // the evening colour's slider, as the program checks it (hyprsunset's lowest)
var MAX_STEPS = (NIGHT.maximum - NIGHT.minimum) / NIGHT.step  // the most wheel steps the program takes at once (MAX_NIGHT_STEPS)

function parse(text) {
  try { return JSON.parse(String(text || "").trim() || "null") } catch (e) { return null }
}

// Read status.json with the same bounds as sunshift.status_readable, including the active preview.
var LAST_CLOCK_TIME = 8.64e12
var STATUS_BOUNDS = { temperature: [1, 20000], sent: [1, 20000], target: [1, 20000], held: [1, 20000],
  night: [1, 20000], day: [1, 20000], brightness: [0, 200], until: [-1, LAST_CLOCK_TIME], updated: [0, LAST_CLOCK_TIME] }
function inRange(value, bounds) {
  return typeof value === "number" && bounds[0] <= value && value <= bounds[1]
}
function readStatus(text) {
  var s = parse(text)
  if (!s || typeof s !== "object" || Array.isArray(s)) return {}
  for (var key in STATUS_BOUNDS) {
    if (s[key] != null && !inRange(s[key], STATUS_BOUNDS[key])) return {}
  }
  var p = s.preview
  if (p != null && (!inRange(p.temperature, STATUS_BOUNDS.temperature) || !inRange(p.until, STATUS_BOUNDS.updated))) return {}
  return s
}

// Whether the status counts as the word of a running program: the bar's own process runs (alive; the status is
// written only when it changes, so its age says nothing then), or it was written within the last STALE_AFTER seconds
// (by Sunshift 1.9's service, or just before the process ended).
function current(s, now, alive) {
  return !s.stopped && (alive === true || s.updated !== undefined && now - Number(s.updated) <= STALE_AFTER)
}

// The status file as the service needs it. now: seconds since 1970; alive: the bar's own process runs.
function view(text, now, alive) {
  var s = readStatus(text)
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
  var s = readStatus(text)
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
// wish: what the night-light commands still on their way lead to (nightWish below); the status was written before
// them, so two quick clicks would both read "on" and both pause (Codex release review 15.12., F-005).
function nightlightAction(action, v, legacy, wish) {
  var on = v.running && !v.paused
  if (v.running && (wish === true || wish === false)) on = wish
  var word = function(enabled) { return enabled ? "enabled" : "disabled" }
  if (legacy) return { answer: word(on), run: null, start: false }
  if (action === "toggle") action = on ? "disable" : "enable"
  if (action === "enable") {
    if (!v.running) return { answer: "enabled", run: ["resume"], start: true }
    return { answer: "enabled", run: on ? null : ["resume"], start: false }
  }
  if (action === "disable") {
    // The key's own length: an hour. Off for longer is the panel's pause, or Quit.
    return { answer: "disabled", run: on ? ["pause", "--minutes", "60"] : null, start: false }
  }
  return { answer: word(on), run: null, start: false }
}

// What Omarchy's night-light commands that were sent lead to: on (true) or paused (false), or null when the status
// says it. While one of them waits or runs (waiting), and after the last ended (endedAt) until the status the
// background process writes agrees, 2 seconds at most.
var WISH_SETTLES_MS = 2000
function nightWish(wish, waiting, endedAt, v, nowMs) {
  if (wish !== true && wish !== false) return null
  if (waiting > 0) return wish
  if ((v.running && !v.paused) === wish || nowMs - endedAt >= WISH_SETTLES_MS) return null
  return wish
}

// How long to wait before the background process is started again: 1, 2, 4 ... seconds, a minute at most.
function backoffMs(failures) {
  var n = Math.max(0, Math.min(6, Number(failures) || 0))
  return Math.min(60000, 1000 * Math.pow(2, n))
}

// The background process ended. code: its exit code, -1 when a signal ended it. wanted: the service still wants it
// (the plugin is on, no Sunshift 1.9 is in charge). Asked to end (0: Quit, or the service stopped it) it stays off;
// after anything else it is started again, later each time it fails in a row: an accident, another Sunshift holding
// the lock (LOCKED), or a Quit the command gave up on and said "it stays on" (the program's QUIT_WITHDRAWN). A newer
// version on disk (UPDATED) is started at once and is no failure.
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

// The version that lies in the plugin folder (share/VERSION, else manifest.json) when it is not the one this bar
// loaded: after `omarchy plugin update` the files are new, the panel and the service still the old ones until the bar
// restarts. "" when they agree, when nothing is loaded yet, or while a file reads empty (an update still writing).
function newerVersion(loaded, manifest, disk) {
  loaded = String(loaded || "").trim()
  if (loaded === "") return ""
  var seen = [disk, manifest]
  for (var i = 0; i < seen.length; i++) {
    var v = String(seen[i] || "").trim()
    if (v !== "" && v !== loaded) return v
  }
  return ""
}

// What the panel shows at its top: "restart" (the panel is newer than the running bar: no service yet, or a new
// version in the plugin folder), "finishing",
// "failed", "legacy" (Sunshift 1.9 is still installed), "takeover" (Omarchy's own night light still answers the key),
// or "" when all is done.
function updateState(o) {
  if (!o.service) return "restart"
  if (o.finishing) return "finishing"
  if (o.newVersion) return "restart"  // the plugin folder holds a version this bar did not load (newerVersion)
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
  case "repairSettings":
    return { args: ["repair"] }
  case "keys":
    return ["add", "remove", "status"].indexOf(a[0]) !== -1 ? { args: ["keys", a[0]] } : use("keys add|remove|status")
  case "indicator":
    return ["hide", "show", "status"].indexOf(a[0]) !== -1 ? { args: ["indicator", a[0]] } : use("indicator hide|show|status")
  case "preview":
    return whole(a[0]) || a[0] === "off" ? { args: ["preview", a[0]] } : use("preview <Kelvin>|off   (shows the colour for 10 seconds)")
  case "warmer": case "cooler":
    return { args: [name] }
  case "screen":
    // A screen's name as Hyprland gives it (DP-1, HDMI-A-1), never an option of the program's.
    return /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/.test(a[0]) && (a[1] === "follow" || a[1] === "neutral")
      ? { args: ["screen", a[0], a[1]] } : use("screen <name> follow|neutral   (the names: screens)")
  case "screens":
    return { args: ["screens"] }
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
// Which script the panel's update button runs: the tidying up after Sunshift 1.9 only when check.sh found something
// of it, else only the take-over of Omarchy's night light, which changes no file (release audit 14.12., A01).
function updateScript(check) {
  var c = String(check || "").trim()
  return c === "service" || c === "leftovers" ? "migration/finish-update.sh" : "migration/take-over.sh"
}

// The outcome of the update's script once both its exit code and its error text are in, whichever came first
// (release audit 14.12., A02): null while one of them is missing, "" when it succeeded, else the error to show.
function updateOutcome(code, said, heard) {
  if (code === null || code === undefined || code < 0 || !heard) return null
  return code === 0 ? "" : lastError(said)
}

// Whether the panel can show what the update would change before it runs: only finish-update.sh has a preview
// (migration/finish-update.sh --preview); take-over.sh changes no file.
function canPreview(check) { return updateScript(check) === "migration/finish-update.sh" }

// What the preview of the update said, for the panel: its "Would: " lines as steps, its "Note: " lines as what stays
// and why. A file or folder inside a folder that is removed too is not listed on its own: the folder's step says
// "and everything in it" (a folder goes only when all in it goes), which keeps the list short enough to read.
function updatePlan(out) {
  var steps = [], notes = []
  String(out || "").split("\n").forEach(function(line) {
    if (line.indexOf("Would: ") === 0) steps.push(line.slice(7).trim())
    else if (line.indexOf("Note: ") === 0) notes.push(line.slice(6).trim())
  })
  var gone = steps.filter(function(step) { return step.indexOf("Remove ") === 0 }).map(function(step) { return step.slice(7) })
  function inside(path, folder) { return path.length > folder.length + 1 && path.indexOf(folder + "/") === 0 }
  steps = steps.filter(function(step) {
    return step.indexOf("Remove ") !== 0 || !gone.some(function(folder) { return inside(step.slice(7), folder) })
  }).map(function(step) {
    if (step.indexOf("Remove ") !== 0) return step
    var path = step.slice(7)
    return gone.some(function(other) { return inside(other, path) }) ? "Remove " + path + " and everything in it" : step
  })
  return { steps: steps, notes: notes.filter(function(note) { return note !== "" }) }
}

// What the update's script noted on its way, from its output: its "Note:" lines without that word (final review of
// 2.1, update-1). They say where an earlier hyprsunset.conf went, what stays and why, and a step left to do by hand;
// before, only a run from a terminal showed them. before: the notes shown already, which stay: a run that finishes one
// that failed may not repeat where a file was kept.
function updateNotes(out, before) {
  var kept = before || []
  return kept.concat(String(out || "").split("\n").filter(function(line) { return line.indexOf("Note: ") === 0 }).map(function(line) { return line.slice(6).trim() }).filter(function(note) { return note !== "" && kept.indexOf(note) < 0 }))
}

function lastError(text) {
  var lines = String(text || "").trim().split("\n").filter(function(line) { return line.trim() })
  return lines.length ? lines[lines.length - 1].replace(/^Error: /, "") : "The update did not finish."
}

// The wheel over the bar icon, as Omarchy's own bar widgets count it (Util.wheelSteps): whole notches of 120. A
// touchpad's small deltas add up instead of each making a step; a turn the other way starts afresh; a mouse that
// reports more than 120 for one notch still makes one step. Returns the steps (up: positive) and what is left over.
function wheelSteps(rest, delta) {
  delta = Math.max(-120, Math.min(120, Number(delta) || 0))
  rest = Number(rest) || 0
  if (rest * delta < 0) rest = 0
  var total = rest + delta
  var steps = total < 0 ? Math.ceil(total / 120) : Math.floor(total / 120)
  return { steps: steps, remainder: total - steps * 120 }
}

// The evening colour so many steps warmer (negative: cooler), within its slider's range and never cooler than the
// day (0: not known). The program decides the same; this is what the bar's tooltip shows until it has.
function stepNight(night, steps, day) {
  var top = Math.min(NIGHT.maximum, Number(day) > 0 ? Number(day) : NIGHT.maximum)
  return Math.max(NIGHT.minimum, Math.min(top, Number(night) - steps * NIGHT.step))
}

// What the wheel over the bar icon makes of so many steps, as the program decides it (sunshift.py, night_step), for the
// value beside the icon until the program has: mode is what the status says the wheel changes ("hold" by day, else
// "evening"); value what this turn of the wheel chose so far (0: nothing yet). By day it is a held colour, from the one
// held now (held, 0: none) or the day colour, on the hold's 100 K steps; at the day colour or cooler the hold lets go,
// and the day colour is what shows.
function stepWheel(mode, value, steps, night, day, held) {
  if (mode !== "hold") return stepNight(Number(value) || night, steps, day)
  var top = Number(day) > 0 ? Number(day) : NIGHT.maximum
  var start = Math.ceil((Number(value) || Number(held) || top) / NIGHT.step) * NIGHT.step
  var next = Math.max(NIGHT.minimum, Math.min(NIGHT.maximum, start - steps * NIGHT.step))
  return next >= top ? top : next
}

// One turn of the wheel over the bar icon: whether it goes to the program (send), and what the panel then shows
// beside the icon (mode and value, as stepWheel works them out). o: steps, service (there is one), stopped (quit on
// purpose), night, day, held and wheel from the status, mode and value from the turns before.
// After Quit the status names no evening colour: the turn still goes to the program, which saves the evening colour
// then, and the value to show comes with its answer (wheelSettled; Codex on 2.0, F-005).
function wheelTurn(o) {
  var same = { send: false, mode: String(o.mode || ""), value: Number(o.value) || 0 }
  if (!o.steps || !o.service) return same
  if (!(Number(o.night) > 0)) { same.send = !!o.stopped; return same }
  var value = o.mode !== o.wheel ? 0 : same.value
  return { send: true, mode: String(o.wheel), value: stepWheel(o.wheel, value, o.steps, o.night, o.day, o.held) }
}

// The colour a wheel step led to, as the program answered it, once no more steps wait behind it (next: what dequeue
// said after it); 0 for a step that failed or has others behind it.
function wheelSettled(result, next) {
  if (!next || next.send !== null || !result || !result.ok || !result.output) return 0
  var kelvin = Number(result.output.kelvin)
  return kelvin > 0 ? kelvin : 0
}

// Commands that may come many times a second (a dragged slider's preview, the wheel's steps) run one at a time.
// What arrives while one runs waits: only the latest value (sum false), or the steps added up (sum true) while they
// go the same way. A turn back is a command of its own: at the end of the range the program stops where the icon's
// value stopped, and steps that cancelled out before they reached it left the two apart (Codex on 2.0, F-006).
// A run of steps stops at MAX_STEPS: the program refuses more at once, and that many cross the whole range, so more
// would end at the same edge (review of 13.12., Antigravity F-004).
// waiting: null, the latest value, or the runs of steps in their order. send: what to run now, null for nothing.
function idle() { return { busy: false, waiting: null } }
function withinSteps(steps) { return Math.max(-MAX_STEPS, Math.min(MAX_STEPS, steps)) }
function enqueue(q, value, sum) {
  if (sum) value = withinSteps(value)
  if (!q.busy) return { q: { busy: true, waiting: null }, send: value }
  if (!sum) return { q: { busy: true, waiting: value }, send: null }
  var runs = Array.isArray(q.waiting) ? q.waiting.slice() : []
  if (runs.length && runs[runs.length - 1] * value > 0) runs[runs.length - 1] = withinSteps(runs[runs.length - 1] + value)
  else runs.push(value)
  return { q: { busy: true, waiting: runs }, send: null }
}
// The value waiting goes, the one running stays: its end still has to be counted.
function drop(q) { return { busy: q.busy, waiting: null } }
// The commands that can end a preview in the program, by their first word (the panel's run() names them so): what
// waits in the bar's queues behind one of them is dropped. "brightness" is among them for its darker key, which ends
// a pause. Not among them are the queues' own commands (preview, warmer, cooler), though "preview off" and the wheel
// by day end one too: dropping would take the colours or steps that came after them. The program is what decides in
// every case: it leaves out a preview asked for before the last end (--asked). A test measures this list on the
// program (test_service.py, PreviewEnders).
function endsPreview(name) { return ["pause", "resume", "extend", "evening", "tomorrow", "profile", "hold", "quit", "toggle", "brightness"].indexOf(name) >= 0 }
// The one running has ended: the next to run, if any.
function dequeue(q) {
  if (q.waiting === null) return { q: idle(), send: null }
  if (!Array.isArray(q.waiting)) return { q: { busy: true, waiting: null }, send: q.waiting }
  return { q: { busy: true, waiting: q.waiting.length > 1 ? q.waiting.slice(1) : null }, send: q.waiting[0] }
}

// A command of the program that runs beside the queue of Service.run: a location search may wait for the network.
function apart(args) { return !!args && args[0] === "locate" }

// What a person typed or chose (a place and its coordinates, settings, an app) goes to the program over stdin: every
// account on the computer can read the arguments of a process while it runs. The queues of the panel and the bar hold
// the arguments whole; only the start of the process takes them apart. args: what is left of them; input: the text.
function overStdin(args) {
  if (args[0] === "set" && args.length > 1) return { args: ["set", "--stdin"].concat(args.slice(2)), input: args[1] }
  var end = args.indexOf("--")
  if (end < 0) return { args: args, input: "" }
  return { args: args.slice(0, end).concat(["--stdin"]), input: args[end + 1] }
}

// The switches whose "off" takes back a consent to send something (sunshift.py, CONSENTS; a test holds the two
// together), and what the program answers to a switching-on that came before the last "off".
var CONSENTS = ["auto_locate", "osm_search"]
var WITHDRAWN = "This permission was withdrawn. Turn it on again if needed."
function settings(args) {
  var changes = args && args[0] === "set" ? parse(args[1]) : null
  return changes && typeof changes === "object" && !Array.isArray(changes) ? changes : null
}
// The consents a `set` takes back, also beside other settings: Service.run starts their "off" at once (F-302).
function revokedKeys(args) {
  var changes = settings(args)
  return changes ? CONSENTS.filter(function(key) { return changes[key] === false }) : []
}
// Whether the command does nothing but take these back: then the "off" started at once is the whole command.
function onlyRevokes(args, keys) { return Object.keys(settings(args) || {}).length === keys.length }
// The command that takes back only these, with the rest of the arguments (when it was asked for) as they came.
function revokeArgs(args, keys) {
  var off = {}
  keys.forEach(function(key) { off[key] = false })
  return ["set", JSON.stringify(off)].concat(args.slice(2))
}
// The queue without what switches one of these consents on: jobs is what still runs (a `set` that changes more
// keeps the rest), dropped what is left of nothing and will not run. Neither the list nor a job handed in is changed.
function withoutGrants(jobs, keys) {
  var left = { jobs: [], dropped: [] }
  jobs.forEach(function(job) {
    var changes = settings(job.args)
    if (!changes || !keys.some(function(key) { return changes[key] === true })) { left.jobs.push(job); return }
    var rest = {}
    Object.keys(changes).forEach(function(key) { if (keys.indexOf(key) < 0 || changes[key] !== true) rest[key] = changes[key] })
    if (!Object.keys(rest).length) { left.dropped.push(job); return }
    left.jobs.push(Object.assign({}, job, { args: ["set", JSON.stringify(rest)].concat(job.args.slice(2)) }))
  })
  return left
}

// Whether the 2-second tick reads the status file itself (Service.qml): while it is missing (its folder may not be
// there yet, and a missing folder cannot be watched), and otherwise every 15th tick in case the watcher stopped.
var FALLBACK_TICKS = 15
function readDue(statusText, tick) { return String(statusText || "") === "" || tick % FALLBACK_TICKS === 0 }

// What tidies up once the plugin is gone (share/removal.py). The first --keep may still be putting its copy in place, so
// this waits up to a second for it. It starts the copy the link names now: a later service has a copy of its own, and
// removal.py then leaves everything to that one. A `?` also stands for a slash, so a link out of the folder is
// told apart first (F-418).
function removalCommand(stateDir) {
  return ["/bin/sh", "-c",
    'n=0; while [ ! -L "$1/removal" ] && [ "$n" -lt 20 ]; do sleep 0.05; n=$((n + 1)); done; ' +
    'copy=$(readlink -- "$1/removal") || exit 0; ' +
    'case "$copy" in */*) ;; .removal-????????) exec /usr/bin/python3 -P "$1/$copy/share/removal.py" --after ;; esac',
    "sunshift-removal", stateDir]
}

// For the tests, which load this file with node; QML ignores it.
if (typeof module !== "undefined") {
  module.exports = { removalCommand: removalCommand, apart: apart, overStdin: overStdin, CONSENTS: CONSENTS, WITHDRAWN: WITHDRAWN, revokedKeys: revokedKeys, onlyRevokes: onlyRevokes, revokeArgs: revokeArgs, withoutGrants: withoutGrants, readDue: readDue, FALLBACK_TICKS: FALLBACK_TICKS, PLUGIN_ID: PLUGIN_ID, NOT_RUNNING: NOT_RUNNING, NOT_NEUTRAL: NOT_NEUTRAL, LOCKED: LOCKED, UPDATED: UPDATED, MAX_STEPS: MAX_STEPS, parse: parse, view: view, statusAnswer: statusAnswer,
    nightlightStatus: nightlightStatus, nightlightAction: nightlightAction, nightWish: nightWish, WISH_SETTLES_MS: WISH_SETTLES_MS, backoffMs: backoffMs, afterExit: afterExit,
    mayStart: mayStart, updateState: updateState, newerVersion: newerVersion, updateScript: updateScript, updateOutcome: updateOutcome, updateNotes: updateNotes, updatePlan: updatePlan, canPreview: canPreview, command: command, result: result, lastError: lastError,
    wheelSteps: wheelSteps, stepNight: stepNight, stepWheel: stepWheel, wheelTurn: wheelTurn, wheelSettled: wheelSettled, idle: idle, enqueue: enqueue, dequeue: dequeue, drop: drop, endsPreview: endsPreview }
}
