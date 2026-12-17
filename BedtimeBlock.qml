import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

Column {
  required property var root
  readonly property var curve: root.curveItem
  id: bedtimeBlock
  width: parent.width
  spacing: Style.space(10)
  readonly property bool on: !!root.cfg.bedtime

  SectionHead {
    root: bedtimeBlock.root
    title: root.tr("BEDTIME")
    value: bedtimeBlock.on ? root.tr("FROM %1", root.cfg.bedtime_start || "23:00") : root.tr("OFF")
  }

  Row {
    id: bedtimeRow
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing) / 2

    PanelButton {
      root: bedtimeBlock.root
      width: bedtimeRow.cellWidth
      text: root.tr("Off")
      choice: true
      active: root.loaded && !bedtimeBlock.on
      onClicked: if (bedtimeBlock.on) root.change({ bedtime: false }, root.tr("Bedtime off"))
    }
    PanelButton {
      root: bedtimeBlock.root
      width: bedtimeRow.cellWidth
      text: root.tr("On")
      choice: true
      active: bedtimeBlock.on
      tooltipText: root.tr("From your bedtime warmer still, and darker if you like, until the morning")
      onClicked: if (!bedtimeBlock.on) root.change({ bedtime: true }, root.tr("Bedtime on"))
    }
  }

  TimeRow {
    root: bedtimeBlock.root
    visible: bedtimeBlock.on
    label: root.tr("Bedtime")
    value: root.cfg.bedtime_start || "—"
    detail: root.tr("then %1 min to the late colour", 30)
    step: 15
    canDown: root.loaded
    canUp: root.loaded
    onMoved: function(delta) { root.change({ bedtime_start: root.shiftTime(root.cfg.bedtime_start, delta) }, root.tr("Bedtime saved")) }
  }

  // Never cooler than the evening colour: the slider ends there. With an evening colour of 1000 K there
  // is nothing to choose: it shows 1000 K and rests (ceiling).
  SliderBlock {
    root: bedtimeBlock.root
    visible: bedtimeBlock.on
    title: root.tr("LATE COLOUR")
    saved: root.tr("Late colour saved")
    unit: "K"
    key: "bedtime_night"
    preview: true
    minimum: 1000
    maximum: Math.max(1100, Number(root.cfg.night) || 4000)
    ceiling: Number(root.cfg.night) || 4000
    step: 100
    value: Math.min(Number(root.cfg.bedtime_night) || 2700, Number(root.cfg.night) || 4000)
  }

  SliderBlock {
    root: bedtimeBlock.root
    visible: bedtimeBlock.on
    title: root.tr("LATE BRIGHTNESS")
    saved: root.tr("Late brightness saved")
    unit: "%"
    key: "bedtime_brightness"
    minimum: 40
    maximum: 100
    step: 5
    value: Number(root.cfg.bedtime_brightness) || 100
  }

  Note {
    root: bedtimeBlock.root
    brief: root.tr("From the bedtime the screen fades over 30 minutes to the late colour and brightness, until the morning fade.")
    more: root.tr("A bedtime before the evening starts it with the evening. The late brightness dims the screen unless Brightness is darker; set Brightness during the late stage and it counts until the morning. A pause, a profile or a held colour still wins.")
  }
}
