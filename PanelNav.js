.pragma library

// How the panel is used with the keyboard (gate N8), kept free of QML so the tests can run it with node.
// The keys are those of Omarchy's own panels (PanelKeyCatcher): arrows and h j k l move, Enter and Space press,
// Esc closes. Tab and Shift+Tab walk the controls one by one and go on to the next panel at either end.
// A "stop" is a control the cursor can rest on: {x, y, w, h} in the panel's coordinates and on (it can be pressed).

// Qt's key codes and modifiers (Qt::Key, Qt::KeyboardModifier), so the decisions need no Qt.
var KEY = { escape: 0x01000000, tab: 0x01000001, backtab: 0x01000002, "return": 0x01000004, enter: 0x01000005,
  "delete": 0x01000007, home: 0x01000010, end: 0x01000011, left: 0x01000012, up: 0x01000013, right: 0x01000014,
  down: 0x01000015, space: 0x20 }
var SHIFT = 0x02000000
var CTRL_ALT = 0x04000000 | 0x08000000

// What a key press asks for: close, next, previous, up, down, left, right, first, last, activate, delete, or ""
// for a key the panel leaves alone. big: Shift is held, a slider moves five steps.
function action(key, text, modifiers, mirrored) {
  var big = !!(modifiers & SHIFT)
  function say(act) { return { act: act, big: act === "left" || act === "right" ? big : false } }
  if (key === KEY.escape) return say("close")
  if (key === KEY.tab || key === KEY.backtab) return say(key === KEY.backtab || big ? "previous" : "next")
  if (modifiers & CTRL_ALT) return say("")
  if (key === KEY.down || text === "j") return say("down")
  if (key === KEY.up || text === "k") return say("up")
  var right = key === KEY.right || text === "l" || text === "L"
  var left = key === KEY.left || text === "h" || text === "H"
  if (right || left) return say(right !== !!mirrored ? "right" : "left")
  if (key === KEY.home) return say("first")
  if (key === KEY.end) return say("last")
  if (key === KEY["return"] || key === KEY.enter || key === KEY.space) return say("activate")
  if (key === KEY["delete"] || text === "x" || text === "X") return say("delete")
  return say("")
}

function middle(s) { return s.y + s.h / 2 }

// The stops in rows, top to bottom, each row left to right: two stops share a row when their middles are less than
// half the shorter one apart. Gives the stops' indices.
function rows(stops) {
  var at = stops.map(function(s, i) { return i })
  at.sort(function(a, b) { return middle(stops[a]) - middle(stops[b]) || stops[a].x - stops[b].x || a - b })
  var out = []
  at.forEach(function(i) {
    var row = out.length ? out[out.length - 1] : null
    var first = row ? stops[row[0]] : null
    if (first && Math.abs(middle(stops[i]) - middle(first)) < Math.min(stops[i].h, first.h) / 2) row.push(i)
    else out.push([i])
  })
  out.forEach(function(row) { row.sort(function(a, b) { return stops[a].x - stops[b].x || a - b }) })
  return out
}

// The order Tab walks: the rows one after the other.
function order(stops) { return [].concat.apply([], rows(stops)) }

// The stops below are in that order already (as order() gives them). at: where the cursor is, -1 for nowhere yet.
function firstOn(stops, from, delta) {
  for (var i = from; i >= 0 && i < stops.length; i += delta) if (stops[i].on) return i
  return -1
}

// Tab (delta 1) and Shift+Tab (-1). leave: past the last or before the first control, the next panel's turn.
function tab(stops, at, delta) {
  if (at < 0) { var start = firstOn(stops, delta > 0 ? 0 : stops.length - 1, delta > 0 ? 1 : -1); return { to: start, leave: false } }
  var to = firstOn(stops, at + delta, delta)
  return to < 0 ? { to: at, leave: true } : { to: to, leave: false }
}

function rowOf(rowList, i) {
  for (var r = 0; r < rowList.length; r++) if (rowList[r].indexOf(i) >= 0) return r
  return -1
}

// Up and down: the stop in the row above or below whose middle is nearest, rows with nothing to press skipped.
function vertical(stops, at, delta) {
  if (at < 0) return firstOn(stops, delta > 0 ? 0 : stops.length - 1, delta > 0 ? 1 : -1)
  var list = rows(stops), from = rowOf(list, at), x = stops[at].x + stops[at].w / 2
  for (var r = from + delta; r >= 0 && r < list.length; r += delta) {
    var best = -1
    list[r].forEach(function(i) {
      if (stops[i].on && (best < 0 || Math.abs(stops[i].x + stops[i].w / 2 - x) < Math.abs(stops[best].x + stops[best].w / 2 - x))) best = i
    })
    if (best >= 0) return best
  }
  return at
}

// Left and right: along the row; at its end the cursor stays.
function horizontal(stops, at, delta) {
  if (at < 0) return firstOn(stops, 0, 1)
  var list = rows(stops), row = list[rowOf(list, at)], p = row.indexOf(at)
  for (var k = p + delta; k >= 0 && k < row.length; k += delta) if (stops[row[k]].on) return row[k]
  return at
}

// The control under the cursor went away (hidden, or a row of a list removed): the one now at its place, else the
// nearest before it. -1 when nothing can be pressed.
function relocate(stops, at) {
  var from = Math.max(0, Math.min(stops.length - 1, at))
  var after = firstOn(stops, from, 1)
  return after >= 0 ? after : firstOn(stops, from - 1, -1)
}

// A slider moved with Left or Right: one step, five with Shift, on the slider's steps and within its range.
function nudge(value, minimum, maximum, step, delta, big) {
  var v = Math.round(value / step) * step + delta * step * (big ? 5 : 1)
  return Math.max(minimum, Math.min(maximum, v))
}

// The value a slider at this place stands for: on its steps, and never above its ceiling. A slider needs some length,
// so one whose only value is its lowest still has room above it, which counts as that value (the late colour with
// an evening colour of 1000 K; Codex on 2.0, F-008).
function kept(value, step, ceiling) {
  return Math.min(Math.round(value / step) * step, ceiling)
}

// The day preview on today's curve (2.1): the pointer or the keys stand at a time of day, in minutes 0..1440, and the
// curve says its colour. The curve has a point every few minutes (5 since 1.8.4); between two it is read in between.
var DAY = 1440, SNAP = 5

// The colour in Kelvin at this minute, 0 while there is no curve.
function curveAt(pts, minute) {
  if (!pts || pts.length < 2) return 0
  var n = pts.length, step = DAY / (n - 1), m = Math.max(0, Math.min(DAY, Number(minute) || 0)), i = Math.min(n - 1, Math.floor(m / step))
  return Math.round(i + 1 < n ? pts[i] + (pts[i + 1] - pts[i]) * (m / step - i) : pts[i])
}

// The minute under the pointer, on five minutes and within the day; left and right are where 00 and 24 are drawn.
function minuteAt(px, left, right) {
  if (!(right > left)) return 0
  return Math.max(0, Math.min(DAY, Math.round((px - left) / (right - left) * DAY / SNAP) * SNAP))
}

// Left or Right on the curve: a quarter of an hour, an hour with Shift. The first key starts from now.
function dayStep(minute, delta, big, now) {
  var from = minute >= 0 ? minute : Math.round((Number(now) || 0) / SNAP) * SNAP
  return Math.max(0, Math.min(DAY, from + delta * (big ? 60 : 15)))
}

// A minute of the day as a clock, 24:00 for the day's end.
function clockOf(minute) {
  var m = Math.max(0, Math.min(DAY, Math.round(Number(minute) || 0)))
  function two(n) { return (n < 10 ? "0" : "") + n }
  return two(Math.floor(m / 60)) + ":" + two(m % 60)
}

// For the tests, which load this file with node; QML ignores it.
if (typeof module !== "undefined") {
  module.exports = { KEY: KEY, action: action, rows: rows, order: order, tab: tab, vertical: vertical,
    horizontal: horizontal, relocate: relocate, nudge: nudge, kept: kept,
    curveAt: curveAt, minuteAt: minuteAt, dayStep: dayStep, clockOf: clockOf }
}
