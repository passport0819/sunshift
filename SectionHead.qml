import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// A section's title on the left and its state on the right; a long state (an app or place name) is cut short
// before it runs into the title.
Item {
  id: head
  required property var root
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
