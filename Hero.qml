import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "PanelRules.js" as Rules

Item {
  id: panelBlock
  required property var root
  width: parent.width
  implicitHeight: Math.max(heroIcon.implicitHeight, heroLabels.implicitHeight, heroKelvinBox.implicitHeight)

  Text {
    id: heroIcon
    textFormat: Text.PlainText
    text: root.stopped ? "\uf011" : root.phaseIcon(root.info.phase || root.barPhase)
    color: root.fg
    font.family: root.fontFamily
    font.pixelSize: Style.font.display
    width: Style.space(28)
    horizontalAlignment: Text.AlignHCenter
    anchors.left: parent.left
    anchors.verticalCenter: parent.verticalCenter
  }

  Column {
    id: heroLabels
    anchors.left: heroIcon.right
    anchors.leftMargin: Style.space(12)
    anchors.right: heroKelvinBox.left
    anchors.rightMargin: Style.space(10)
    anchors.verticalCenter: parent.verticalCenter
    spacing: Style.space(2)

    Text {
      text: "Sunshift"
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: Style.font.title
      font.bold: true
      elide: Text.ElideRight
      width: parent.width
    }

    Text {
      textFormat: Text.PlainText
      text: root.stateLine()
      color: root.stateError() ? Commons.Color.urgent : root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
      font.letterSpacing: 1.2
      // Every error in full, with the part that says what to do (Neon on 1.9.2, F-008; UX K1).
      wrapMode: Rules.stateLineFull(root.stateError()) ? Text.WordWrap : Text.NoWrap
      elide: Rules.stateLineFull(root.stateError()) ? Text.ElideNone : Text.ElideRight
      width: parent.width
    }
  }

  Column {
    id: heroKelvinBox
    anchors.right: parent.right
    anchors.verticalCenter: parent.verticalCenter

    Text {
      id: heroKelvin
      textFormat: Text.PlainText
      text: root.temperature > 0 ? root.temperature + "K" : "—"
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: Style.font.displayLarge
      font.bold: true
      anchors.right: parent.right

      HoverHandler { id: kelvinHover }
      PanelToolTip { visible: kelvinHover.hovered; text: root.tr("Lower Kelvin is warmer light."); fontFamily: root.fontFamily }
    }
    // 2.1, first-use review: a word under the number says how warm it is, without hovering (before: only the
    // tooltip, UX A6).
    Text {
      visible: text !== ""
      textFormat: Text.PlainText
      text: root.kelvinWord(root.temperature)
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      anchors.right: parent.right
    }
  }
}
