import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

Column {
  required property var root
  id: screensBlock
  width: parent.width
  spacing: Style.space(6)

  SectionHead {
    root: screensBlock.root
    title: root.tr("SCREENS")
    value: root.screensValue(root.screensInfo)
  }

  Repeater {
    id: screensRepeater
    model: root.screensInfo.available ? root.screensInfo.list : []

    Item {
      id: screenRow
      required property var modelData
      width: screensBlock.width
      implicitHeight: Math.max(screenName.implicitHeight, screenButton.implicitHeight)

      Column {
        id: screenName
        anchors.left: parent.left
        anchors.right: screenButton.left
        anchors.rightMargin: Style.space(6)
        anchors.verticalCenter: parent.verticalCenter

        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: root.screenLabel(screenRow.modelData)
          color: screenRow.modelData.connected ? root.fg : root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          elide: Text.ElideRight
        }

        // What the screen really gets; a screen that does not follow its choice is said in the main colour.
        Text {
          width: parent.width
          visible: text !== ""
          textFormat: Text.PlainText
          text: root.screenColour(screenRow.modelData)
          color: screenRow.modelData.state === "failed" ? root.fg : root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          font.bold: screenRow.modelData.state === "failed"
          elide: Text.ElideRight
        }
      }

      PanelButton {
        root: screensBlock.root
        id: screenButton
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        enabled: root.loaded
        text: root.screenButton(screenRow.modelData, root.screensInfo.active)
        tooltipText: screenRow.modelData.neutral ? root.tr("Click: this screen follows the schedule again") : root.tr("Click: this screen stays neutral, without colour or dimming")
        onClicked: root.run(["screen", screenRow.modelData.name, screenRow.modelData.neutral ? "follow" : "neutral"], "")
      }
    }
  }

  // Said also with the hints hidden: it is the only thing this part shows then.
  Text {
    width: parent.width
    visible: !root.screensInfo.available || !!root.screensInfo.error
    textFormat: Text.PlainText
    text: root.screensInfo.error || root.screensInfo.hint || ""
    color: root.dim
    font.family: root.fontFamily
    font.pixelSize: Style.font.caption
    wrapMode: Text.WordWrap
  }

  Note {
    root: screensBlock.root
    visible: root.hints && root.screensInfo.available
    brief: root.tr("A neutral screen keeps true colours, for photo work or a TV.")
    more: root.tr("The choice stays with the screen's name, also while it is unplugged. While one stays neutral, Sunshift's own helper takes hyprsunset's place.")
  }
}
