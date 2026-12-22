import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// A grey note under a setting, whole: one short sentence and the rest.
// Gone with the hints switched off, folded again when the panel closes.
Text {
  id: note
  required property var root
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
