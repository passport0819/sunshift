import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "PanelRules.js" as Rules

Column {
  id: panelBlock
  required property var root
  property alias scheduleHeadItem: scheduleHead
  width: parent.width
  spacing: Style.space(10)

  SectionHead {
    root: panelBlock.root
    title: root.tr("SCHEDULE")
    id: scheduleHead
    value: root.solar ? root.placeName().toUpperCase() : root.tr("SAME TIMES EVERY DAY")
  }

  Row {
    id: modeRow
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing) / 2

    PanelButton {
      root: panelBlock.root
      width: modeRow.cellWidth
      text: root.tr("Fixed times")
      choice: true
      active: root.loaded && !root.solar
      onClicked: root.chooseMode("manual")
    }
    PanelButton {
      root: panelBlock.root
      id: sunTimesButton
      width: modeRow.cellWidth
      text: root.tr("Sun times")
      choice: true
      active: root.solar
      onClicked: root.chooseMode("solar", sunTimesButton)
    }
  }

  TimeRow {
    root: panelBlock.root
    label: root.tr("Day starts")
    value: root.solar ? (root.sched.morning || "—") : (root.cfg.morning || "—")
    detail: root.solar ? root.sunDetail("morning", root.info.sun || {}, root.cfg.sunrise_offset) : ""
    step: root.solar ? 30 : 15
    canDown: Rules.offsetMayMove(root.loaded, root.solar, root.cfg.sunrise_offset, -30)
    canUp: Rules.offsetMayMove(root.loaded, root.solar, root.cfg.sunrise_offset, 30)
    onMoved: function(delta) {
      if (root.solar) root.change({ sunrise_offset: Number(root.cfg.sunrise_offset) + delta, mode: "solar" }, root.tr("Morning offset saved"))
      else root.change({ morning: root.shiftTime(root.cfg.morning, delta) }, root.tr("Day start saved"))
    }
  }

  TimeRow {
    root: panelBlock.root
    label: root.tr("Evening starts")
    value: root.solar ? (root.sched.evening || "—") : (root.cfg.evening || "—")
    detail: root.solar ? root.sunDetail("evening", root.info.sun || {}, root.cfg.sunset_offset) : ""
    step: root.solar ? 30 : 15
    canDown: Rules.offsetMayMove(root.loaded, root.solar, root.cfg.sunset_offset, -30)
    canUp: Rules.offsetMayMove(root.loaded, root.solar, root.cfg.sunset_offset, 30)
    onMoved: function(delta) {
      if (root.solar) root.change({ sunset_offset: Number(root.cfg.sunset_offset) + delta, mode: "solar" }, root.tr("Evening offset saved"))
      else root.change({ evening: root.shiftTime(root.cfg.evening, delta) }, root.tr("Evening start saved"))
    }
  }

  // With sun times: fade for the minutes of the slider, or through civil twilight, which is longer in summer
  // and in the north (the user's choice, 04.12.).
  Row {
    id: twilightRow
    visible: root.solar
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing) / 2

    PanelButton {
      root: panelBlock.root
      width: twilightRow.cellWidth
      text: root.tr("Fade for set minutes")
      choice: true
      active: root.loaded && !root.cfg.twilight
      tooltipText: root.tr("The evening fades from sunset for the minutes under Fade, the morning from sunrise")
      onClicked: if (root.cfg.twilight) root.change({ twilight: false }, root.tr("Fades last the minutes under Fade"))
    }
    PanelButton {
      root: panelBlock.root
      width: twilightRow.cellWidth
      text: root.tr("Fade through twilight")
      choice: true
      active: !!root.cfg.twilight
      tooltipText: root.tr("The evening fades from sunset until dusk ends, the morning from dawn until sunrise")
      onClicked: if (!root.cfg.twilight) root.change({ twilight: true }, root.tr("Fades follow the twilight"))
    }
  }
}
