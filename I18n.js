.pragma library

// Sunshift's words in the language of the desktop, kept free of QML so the tests can run it with node; share/i18n.py
// does the same for the program, and the tests hold both to the same answers.
//
// The catalogues are the shell's own kind (Commons.Translations, `i18n/<code>.json` beside the QML): flat JSON, keyed
// by the English text itself, with %1, %2 … where a value goes in. A value is a string, or for words that count an
// object of plural forms ({"one": …, "other": …}) chosen by the number in %1. en.json holds only those plural forms:
// any other English text is its own key, so a missing entry, a missing file or a shell without translations still
// shows English.
//
// Messages the program wrote down in English (its status file, the update's error) are put into the desktop's
// language when they are shown: localize() finds the catalogue entry whose English text they match, %1 and all.

// The languages Sunshift has words for; any other falls back to English.
var LANGUAGES = ["en", "de"]

function parse(text) {
  try {
    var d = JSON.parse(String(text || "").trim() || "{}")
    return d && typeof d === "object" && !Array.isArray(d) ? d : ({})
  } catch (e) {
    return ({})
  }
}

// The language Sunshift speaks for a shell's language code (Omarchy's own, "de", "pt-BR" …).
function language(code) {
  var base = String(code || "").split("-")[0].toLowerCase()
  return LANGUAGES.indexOf(base) >= 0 ? base : "en"
}

// The plural form for count: English and German both say "one" for exactly 1.
function pick(entry, count) {
  if (typeof entry === "string") return entry
  if (!entry || typeof entry !== "object") return null
  var form = Math.abs(Number(count)) === 1 && typeof entry.one === "string" ? entry.one : entry.other
  return typeof form === "string" ? form : null
}

// %1, %2 … filled in, all in one pass, so a value that holds "%2" itself stays as it is.
function format(text, args) {
  var a = args || []
  return String(text).replace(/%(\d)/g, function(whole, n) { var i = Number(n) - 1; return i >= 0 && i < a.length ? String(a[i]) : whole })
}

// The text for key, in the catalogue's language: catalogue maps English keys to the words of the language in use
// (with English below them); count picks a plural form.
function translate(catalogue, key, args, count) {
  var value = pick((catalogue || {})[key], count === undefined ? (args && args.length ? args[0] : 0) : count)
  return format(typeof value === "string" && value.length > 0 ? value : key, args)
}

function escape(text) { return String(text).replace(/[.*+?^${}()|[\]\\]/g, "\\$&") }

// The English forms a catalogue key stands for: the key itself, and for a plural entry its English forms too.
function forms(key, english) {
  var out = [key], entry = (english || {})[key]
  if (entry && typeof entry === "object") for (var f in entry) if (typeof entry[f] === "string" && out.indexOf(entry[f]) < 0) out.push(entry[f])
  return out
}

// A message in English, put into the catalogue's language: the entry it is, or the entry with %1 … it matches
// (the one with the most fixed text, when several do). Text no entry matches (a program's own output) stays as it is.
function localize(catalogue, english, text) {
  var s = String(text === undefined || text === null ? "" : text)
  var c = catalogue || {}
  if (s === "") return s
  if (Object.prototype.hasOwnProperty.call(c, s)) return translate(c, s, [])
  var best = null, bestFixed = -1
  for (var key in c) {
    if (key.indexOf("%") < 0) continue
    var all = forms(key, english)
    for (var i = 0; i < all.length; i++) {
      var pattern = escape(all[i]).replace(/%(\d)/g, "([\\s\\S]+?)")
      var m = new RegExp("^" + pattern + "$").exec(s)
      if (!m) continue
      var fixed = all[i].replace(/%\d/g, "").length
      if (fixed > bestFixed) {
        var order = (all[i].match(/%\d/g) || []).map(function(p) { return Number(p.slice(1)) })
        var args = []
        for (var j = 0; j < order.length; j++) args[order[j] - 1] = m[j + 1]
        best = { key: key, args: args }
        bestFixed = fixed
      }
    }
  }
  return best ? translate(c, best.key, best.args) : s
}
