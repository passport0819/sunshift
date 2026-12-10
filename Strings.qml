import QtQuick
import Quickshell.Io
import "I18n.js" as I18n

// Sunshift's words in the language picked under Setup > Language, for the panel and the service. The shell's own
// translations (Commons.Translations) read the catalogues in i18n/ and follow a change of language at once; a shell
// without them is left with English, the text the catalogues are keyed by. What the words are is decided in I18n.js.
QtObject {
  id: strings

  readonly property string folder: decodeURIComponent(Qt.resolvedUrl("i18n").toString().replace(/^file:\/\//, ""))
  // Commons.Translations, made when the shell has it (Omarchy 4.x); null on an older one.
  property var shell: null
  readonly property string language: strings.shell ? I18n.language(strings.shell.language) : "en"
  readonly property var english: I18n.parse(englishFile.text())
  // English keys to this language's words, English below them (the shell's merged catalogue).
  readonly property var catalogue: strings.shell && strings.language !== "en" && strings.shell.strings ? strings.shell.strings : strings.english

  // The text for key with %1 … filled in from the arguments after it; a plural entry is chosen by the first.
  function t(key) { return I18n.translate(strings.catalogue, key, Array.prototype.slice.call(arguments, 1)) }
  // An English message from the program or a script, in this language when the catalogue knows it.
  function localize(text) { return I18n.localize(strings.catalogue, strings.english, text) }

  property FileView englishFile: FileView {
    path: strings.folder + "/en.json"
    blockLoading: true
    printErrors: false
  }

  Component.onCompleted: {
    try {
      strings.shell = Qt.createQmlObject('import qs.Commons as Commons\nCommons.Translations {}', strings, "SunshiftTranslations")
      strings.shell.directory = strings.folder
    } catch (e) {
      strings.shell = null  // a shell without translations: English
    }
  }
}
