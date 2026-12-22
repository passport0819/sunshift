import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "PanelRules.js" as Rules

Column {
  required property var root
  id: wifiRow
  visible: root.loaded && (root.editingLocation || !!root.cfg.auto_locate)  // cfg is empty before: "Off" would show for any setting
  width: parent.width
  spacing: Style.space(6)

  Text {
    width: parent.width
    textFormat: Text.PlainText
    text: root.tr("Find location via Wi-Fi")
    color: root.fg
    font.family: root.fontFamily
    font.pixelSize: Style.font.body
  }

  Row {
    id: wifiButtons
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing) / 2

    PanelButton {
      root: wifiRow.root
      width: wifiButtons.cellWidth
      text: root.tr("Off")
      choice: true
      active: !root.info.consent_unknown && !root.cfg.auto_locate && !root.locating
      enabled: Rules.wifiOffEnabled(root.loaded, root.info.consent_unknown, root.locating)
      onClicked: root.setAutoLocate(false)
    }
    PanelButton {
      root: wifiRow.root
      width: wifiButtons.cellWidth
      text: root.locating ? root.tr("Finding …") : root.tr("On")
      choice: true
      active: !root.info.consent_unknown && (!!root.cfg.auto_locate || root.locating)
      enabled: Rules.wifiOnEnabled(root.loaded, root.info.consent_unknown, root.locating)
      onClicked: root.setAutoLocate(true)
    }
  }

  Note {
    root: wifiRow.root
    visible: root.hints || !!root.cfg.auto_locate || root.locating || !!root.info.consent_unknown
    brief: root.locatedBrief()
    more: root.locatedMore()
  }
}
