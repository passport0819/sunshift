import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "ServiceLogic.js" as Logic
import "PanelRules.js" as Rules

// One slider and one row of lengths (the user's choice, 24.12.): its right end is the true colours, a pause; further
// left it is a colour of your own, a hold. Only one of the two runs at a time, and moving the slider changes what runs
// and not its end. While nothing runs it stands at the colour on the screen, until it is moved.
Column {
  required property var root
  id: timesBlock
  property alias eveningRowItem: eveningRow
  width: parent.width
  spacing: Style.space(10)

  readonly property var range: Rules.holdRange(root.info)
  property int chosen: 0  // the slider's choice before anything runs, until something runs or the panel closes; 0: none
  Connections { target: root; function onOpenedChanged() { holdSlider.settle(); if (root.opened) timesBlock.chosen = 0 } }
  function settle() { holdSlider.settle() }
  readonly property bool pausing: !!root.info.paused
  readonly property bool holds: root.holding && !pausing
  readonly property int kelvin: Rules.sliderColour(root.info, chosen, root.screenColour || root.temperature, range)
  readonly property bool ownColour: holds || kelvin < range.maximum
  readonly property bool runs: pausing || holds
  onRunsChanged: if (runs) chosen = 0  // once it ends, the slider follows the screen again
  readonly property bool timed: runs && Number(pausing ? root.info.until : root.info.profile.until) !== -1
  readonly property bool choosing: !root.notRunning && !runs
  // Where the keyboard cursor goes when the length under it started something: the first button of what runs now.
  function after(item) { return runs && item && (item === endlessButton || item.parent === presetRow || item.parent === eveningRow) ? (timed ? moreButton : endButton) : null }

  // Off or not running there is nothing to choose: the head says so in the slider's place.
  SectionHead {
    root: timesBlock.root
    visible: root.notRunning
    title: root.tr("PAUSE")
    value: root.stopped ? root.tr("SUNSHIFT IS OFF") : root.tr("NOT RUNNING")
  }

  PanelButton {
    root: timesBlock.root
    visible: root.canStart
    width: parent.width
    text: root.tr("Start Sunshift")
    active: true
    tooltipText: root.tr("Follow your schedule again")
    onClicked: root.start()
  }

  SliderBlock {
    id: holdSlider
    root: timesBlock.root
    visible: !root.notRunning
    title: timesBlock.pausing ? root.tr("PAUSE") : timesBlock.holds ? root.tr("HOLD") : root.info.app ? root.tr("PAUSE") : root.tr("FOR A WHILE")
    unit: "K"
    preview: true
    minimum: timesBlock.range.minimum
    maximum: timesBlock.range.maximum
    step: timesBlock.range.step
    value: timesBlock.kelvin
    words: function(k) { return root.whileWords(k, k >= timesBlock.range.maximum && !(timesBlock.holds && k === timesBlock.kelvin)) }  // a colour held at 6500 K from a terminal is still a colour
    pick: function(k) { root.pickColour(k, timesBlock.range.maximum) }
  }

  Row {
    id: presetRow
    visible: timesBlock.choosing
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing * 2) / 3

    PanelButton { root: timesBlock.root; width: presetRow.cellWidth; text: root.tr("15 min"); onClicked: root.takeFor(15) }
    PanelButton { root: timesBlock.root; width: presetRow.cellWidth; text: root.tr("1 hour"); onClicked: root.takeFor(60) }
    PanelButton { root: timesBlock.root; width: presetRow.cellWidth; text: root.tr("3 hours"); onClicked: root.takeFor(180) }
  }

  // Until the evening starts today, and until it starts tomorrow. After
  // today's evening has begun both mean tomorrow, so only one shows. The labels say
  // "evening", not "sunset": with fixed times the evening starts at its clock time.
  Row {
    id: eveningRow
    visible: timesBlock.choosing && !!root.info.tomorrow_sunset
    width: parent.width
    spacing: Style.space(6)
    readonly property bool today: !!root.info.next_sunset_today
    readonly property real cellWidth: today ? (width - spacing) / 2 : width

    PanelButton {
      root: timesBlock.root
      visible: eveningRow.today
      width: eveningRow.cellWidth
      text: root.tr("Until this evening")
      tooltipText: timesBlock.ownColour
        ? (root.info.next_sunset ? root.tr("Hold until the evening starts today (%1)", root.info.next_sunset) : root.tr("Hold until the evening starts today"))
        : (root.info.next_sunset ? root.tr("Pause until the evening starts today (%1)", root.info.next_sunset) : root.tr("Pause until the evening starts today"))
      onClicked: root.takeUntil("evening")
    }
    PanelButton {
      root: timesBlock.root
      width: eveningRow.cellWidth
      text: root.tr("Until tomorrow evening")
      tooltipText: timesBlock.ownColour
        ? (root.info.tomorrow_sunset ? root.tr("Hold until the evening starts tomorrow (%1)", root.info.tomorrow_sunset) : root.tr("Hold until the evening starts tomorrow"))
        : (root.info.tomorrow_sunset ? root.tr("Pause until the evening starts tomorrow (%1)", root.info.tomorrow_sunset) : root.tr("Pause until the evening starts tomorrow"))
      onClicked: root.takeUntil("tomorrow")
    }
  }

  PanelButton {
    id: endlessButton
    root: timesBlock.root
    visible: timesBlock.choosing
    width: parent.width
    text: timesBlock.ownColour ? root.tr("Until you let go") : root.tr("Until you resume")
    tooltipText: timesBlock.ownColour ? root.tr("Hold this colour day and night until you press Let go") : root.tr("Pause until you press Resume")
    onClicked: root.takeFor(0)
  }

  Row {
    id: runningRow
    visible: !root.notRunning && timesBlock.runs
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing * 2) / 3

    PanelButton { id: moreButton; root: timesBlock.root; width: runningRow.cellWidth; text: root.tr("+5 min"); enabled: timesBlock.timed; onClicked: root.extend("5") }
    PanelButton { root: timesBlock.root; width: runningRow.cellWidth; text: root.tr("+1 hour"); enabled: timesBlock.timed; onClicked: root.extend("60") }
    PanelButton {
      id: endButton
      root: timesBlock.root
      width: runningRow.cellWidth
      text: timesBlock.ownColour ? root.tr("Let go") : root.tr("Resume")
      active: true
      onClicked: root.endIt()
    }
  }

  // Only beside the slider: off or not running, there is nothing to pause or to hold (UX review R5-1).
  Note {
    root: timesBlock.root
    visible: root.hints && !root.notRunning
    brief: root.tr("All the way right: true colours, a pause. The filter is off, then fades back. Further left: a colour of your own, day and night.")
    more: root.tr("Moving the slider while it runs changes the colour, not the end. A pause also shows full brightness, a held colour keeps the Brightness slider's. Picking a profile ends a held colour, and holding a colour ends the profile.")
  }
}
