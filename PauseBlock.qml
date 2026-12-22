import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "ServiceLogic.js" as Logic

Column {
  id: panelBlock
  required property var root
  property alias eveningRowItem: eveningRow
  width: parent.width
  spacing: Style.space(10)

  // Without a pause the head says so: "FILTER ON" beside PAUSE read as "pause: filter on".
  SectionHead {
    root: panelBlock.root
    title: root.tr("PAUSE")
    value: root.stopped ? root.tr("SUNSHIFT IS OFF") : root.canStart || root.barError === Logic.NOT_RUNNING ? root.tr("NOT RUNNING") : root.info.paused
      ? (Number(root.info.until) === -1 ? root.tr("UNTIL YOU RESUME") : root.clock(root.remaining) + " · " + String(root.info.until_text).toUpperCase())
      : (root.info.app ? root.tr("WHILE %1 IS IN FRONT", String(root.info.app).toUpperCase()) : root.tr("NOT PAUSED"))
  }

  PanelButton {
    root: panelBlock.root
    visible: root.canStart
    width: parent.width
    text: root.tr("Start Sunshift")
    active: true
    tooltipText: root.tr("Follow your schedule again")
    onClicked: root.start()
  }

  Row {
    id: presetRow
    visible: !root.notRunning && !root.info.paused
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing * 2) / 3

    PanelButton { root: panelBlock.root; width: presetRow.cellWidth; text: root.tr("15 min"); onClicked: root.pause(15) }
    PanelButton { root: panelBlock.root; width: presetRow.cellWidth; text: root.tr("1 hour"); onClicked: root.pause(60) }
    PanelButton { root: panelBlock.root; width: presetRow.cellWidth; text: root.tr("3 hours"); onClicked: root.pause(180) }
  }

  // Until the evening starts today, and until it starts tomorrow. After
  // today's evening has begun both mean tomorrow, so only one shows. The labels say
  // "evening", not "sunset": with fixed times the evening starts at its clock time.
  Row {
    id: eveningRow
    visible: !root.notRunning && !root.info.paused && !!root.info.tomorrow_sunset
    width: parent.width
    spacing: Style.space(6)
    readonly property bool today: !!root.info.next_sunset_today
    readonly property real cellWidth: today ? (width - spacing) / 2 : width

    PanelButton {
      root: panelBlock.root
      visible: eveningRow.today
      width: eveningRow.cellWidth
      text: root.tr("Until this evening")
      tooltipText: root.info.next_sunset ? root.tr("Pause until the evening starts today (%1)", root.info.next_sunset) : root.tr("Pause until the evening starts today")
      onClicked: root.run(["evening"], root.tr("Paused until the evening starts"))
    }
    PanelButton {
      root: panelBlock.root
      width: eveningRow.cellWidth
      text: root.tr("Until tomorrow evening")
      tooltipText: root.info.tomorrow_sunset ? root.tr("Pause until the evening starts tomorrow (%1)", root.info.tomorrow_sunset) : root.tr("Pause until the evening starts tomorrow")
      onClicked: root.run(["tomorrow"], root.tr("Paused until tomorrow evening"))
    }
  }

  Row {
    id: pausedRow
    visible: !root.notRunning && !!root.info.paused
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing * 2) / 3
    readonly property bool timed: Number(root.info.until) !== -1

    PanelButton {
      root: panelBlock.root
      width: pausedRow.cellWidth
      text: root.tr("+5 min")
      enabled: pausedRow.timed
      onClicked: root.run(["extend", "--minutes", "5"], root.tr("Pause extended"))
    }
    PanelButton {
      root: panelBlock.root
      width: pausedRow.cellWidth
      text: root.tr("+1 hour")
      enabled: pausedRow.timed
      onClicked: root.run(["extend", "--minutes", "60"], root.tr("Pause extended"))
    }
    PanelButton {
      root: panelBlock.root
      width: pausedRow.cellWidth
      text: root.tr("Resume")
      active: true
      onClicked: root.run(["resume"], root.tr("Filter returns gradually"))
    }
  }

  // Pause and Hold show the same length buttons; this line says what a pause does (UX A2). Only beside
  // those buttons: off or not running, there is nothing to pause (UX review R5-1).
  Note {
    root: panelBlock.root
    visible: root.hints && !root.notRunning
    brief: root.tr("True colours for a while: the filter is off, then fades back.")
  }
}
