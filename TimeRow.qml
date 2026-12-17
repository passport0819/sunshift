import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// A start time with − / + buttons: 15-minute steps for fixed times, 30-minute
// offsets for sun times.
Item {
  id: timeRow
  required property var root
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

    // Wraps instead of being cut: the offset ("30 min later") is the last part of the line, and it is
    // the only place that says how far the time has moved from the sun. The row grows with this column.
    // The dot between the parts holds on to the word before it, so a wrapped line does not start with it.
    Text {
      visible: timeRow.detail !== ""
      textFormat: Text.PlainText
      text: root.holdDots(timeRow.detail)
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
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
    root: timeRow.root
    id: downButton
    width: Style.space(48)
    text: "−" + timeRow.step
    tooltipText: root.tr("%1 minutes earlier", timeRow.step)
    Accessible.name: timeRow.label + ", " + downButton.tooltipText
    Accessible.description: ""
    enabled: timeRow.canDown
    anchors.right: upButton.left
    anchors.rightMargin: Style.space(6)
    anchors.verticalCenter: parent.verticalCenter
    onClicked: timeRow.moved(-timeRow.step)
  }

  PanelButton {
    root: timeRow.root
    id: upButton
    width: Style.space(48)
    text: "+" + timeRow.step
    tooltipText: root.tr("%1 minutes later", timeRow.step)
    Accessible.name: timeRow.label + ", " + upButton.tooltipText
    Accessible.description: ""
    enabled: timeRow.canUp
    anchors.right: parent.right
    anchors.verticalCenter: parent.verticalCenter
    onClicked: timeRow.moved(timeRow.step)
  }
}
