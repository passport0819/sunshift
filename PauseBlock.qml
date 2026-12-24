import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "ServiceLogic.js" as Logic
import "PanelRules.js" as Rules

// True colours (a pause) or a colour of your own (a hold), for a while: a switch says which, and both share the one row
// of lengths under it (the user's choice, 24.12.; each had a row of its own before, the same buttons twice).
Column {
  required property var root
  id: timesBlock
  property alias eveningRowItem: eveningRow
  width: parent.width
  spacing: Style.space(10)

  readonly property var range: Rules.holdRange(root.info)
  property int chosen: 0  // the slider's choice before a hold, until the panel closes (F-005); 0: the screen's colour now
  Connections { target: root; function onOpenedChanged() { if (root.opened) timesBlock.chosen = 0 } }
  readonly property int kelvin: root.holding ? Number(root.info.profile.temperature)
                                             : (chosen || root.holdStart(root.barTemperature, range))
  // What the side shown has running: its lengths then give way to longer, longer still and end.
  readonly property bool runs: root.ownColour ? root.holding : !!root.info.paused
  readonly property bool timed: runs && Number(root.ownColour ? root.info.profile.until : root.info.until) !== -1
  readonly property bool choosing: !root.notRunning && !runs

  // Without a pause the head says so: "FILTER ON" beside PAUSE read as "pause: filter on". On the side of the own
  // colour the slider's head says how long it holds; a pause is named there too, as it wins.
  SectionHead {
    root: timesBlock.root
    title: root.notRunning || root.info.paused || root.info.app ? root.tr("PAUSE") : root.tr("FOR A WHILE")
    value: root.stopped ? root.tr("SUNSHIFT IS OFF") : root.canStart || root.barError === Logic.NOT_RUNNING ? root.tr("NOT RUNNING") : root.info.paused
      ? (Number(root.info.until) === -1 ? root.tr("UNTIL YOU RESUME") : root.clock(root.remaining) + " · " + String(root.info.until_text).toUpperCase())
      : (root.info.app ? root.tr("WHILE %1 IS IN FRONT", String(root.info.app).toUpperCase()) : root.ownColour ? "" : root.tr("NOT PAUSED"))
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

  Row {
    id: sideRow
    visible: !root.notRunning
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing) / 2

    PanelButton {
      root: timesBlock.root
      width: sideRow.cellWidth
      text: root.tr("True colours")
      choice: true
      active: !root.ownColour
      tooltipText: root.tr("Pause the filter for a while")
      onClicked: root.side = "true"
    }
    PanelButton {
      root: timesBlock.root
      width: sideRow.cellWidth
      text: root.tr("Own colour")
      choice: true
      active: root.ownColour
      tooltipText: root.tr("Hold a colour of your own for a while")
      onClicked: root.side = "own"
    }
  }

  SliderBlock {
    id: holdSlider
    root: timesBlock.root
    visible: !root.notRunning && root.ownColour
    title: root.tr("HOLD")
    unit: "K"
    preview: true
    minimum: timesBlock.range.minimum
    maximum: timesBlock.range.maximum
    step: timesBlock.range.step
    value: timesBlock.kelvin
    override: root.holding ? (timesBlock.timed ? root.clock(root.holdRemaining) + " · " : "") + String(root.info.profile.until_text) : ""
    pick: function(k) {
      if (root.holding) {
        // Shown at once, not only after the next read (reaudit 05.12., F-004).
        root.info = Object.assign({}, root.info, { profile: Object.assign({}, root.info.profile, { temperature: k }) })
        root.run(["hold", "colour", String(k)], root.tr("Holding %1 K", k))
      }
      else timesBlock.chosen = k
    }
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
      tooltipText: root.ownColour
        ? (root.info.next_sunset ? root.tr("Hold until the evening starts today (%1)", root.info.next_sunset) : root.tr("Hold until the evening starts today"))
        : (root.info.next_sunset ? root.tr("Pause until the evening starts today (%1)", root.info.next_sunset) : root.tr("Pause until the evening starts today"))
      onClicked: root.takeUntil("evening")
    }
    PanelButton {
      root: timesBlock.root
      width: eveningRow.cellWidth
      text: root.tr("Until tomorrow evening")
      tooltipText: root.ownColour
        ? (root.info.tomorrow_sunset ? root.tr("Hold until the evening starts tomorrow (%1)", root.info.tomorrow_sunset) : root.tr("Hold until the evening starts tomorrow"))
        : (root.info.tomorrow_sunset ? root.tr("Pause until the evening starts tomorrow (%1)", root.info.tomorrow_sunset) : root.tr("Pause until the evening starts tomorrow"))
      onClicked: root.takeUntil("tomorrow")
    }
  }

  PanelButton {
    root: timesBlock.root
    visible: timesBlock.choosing && root.ownColour
    width: parent.width
    text: root.tr("Until you let go")
    tooltipText: root.tr("Hold this colour day and night until you press Let go")
    onClicked: root.hold(["--minutes", "0"])
  }

  Row {
    id: runningRow
    visible: !root.notRunning && timesBlock.runs
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing * 2) / 3

    PanelButton { root: timesBlock.root; width: runningRow.cellWidth; text: root.tr("+5 min"); enabled: timesBlock.timed; onClicked: root.extend("5") }
    PanelButton { root: timesBlock.root; width: runningRow.cellWidth; text: root.tr("+1 hour"); enabled: timesBlock.timed; onClicked: root.extend("60") }
    PanelButton {
      root: timesBlock.root
      width: runningRow.cellWidth
      text: root.ownColour ? root.tr("Let go") : root.tr("Resume")
      active: true
      onClicked: root.endIt()
    }
  }

  // A pause over a held colour wins, and the hold runs on under it: what comes after the pause, in a line. Not a hint,
  // so it stays with the hints switched off.
  Note {
    id: afterNote
    root: timesBlock.root
    readonly property string after: root.ownColour || root.notRunning ? "" : Rules.afterPause(root.info)
    visible: after !== ""
    brief: after === "hold" ? root.tr("Then %1 K again, %2", root.info.profile.temperature, root.info.profile.until_text)
                            : after === "schedule" ? root.tr("After the pause your schedule goes on: the held colour is over by then.") : ""
  }

  // Both sides show the same length buttons; these lines say what they do (UX A2). Only beside those buttons: off or
  // not running, there is nothing to pause or to hold (UX review R5-1).
  Note {
    root: timesBlock.root
    visible: root.hints && !root.notRunning && !root.ownColour
    brief: root.tr("True colours for a while: the filter is off, then fades back.")
  }
  Note {
    root: timesBlock.root
    visible: root.hints && !root.notRunning && root.ownColour
    brief: root.tr("One colour of your own, day and night, until the time you pick. Moving the slider while it holds changes the colour, not the end.")
    more: root.tr("A pause still shows true colours. Picking a profile ends the held colour, and holding a colour ends the profile. Brightness stays with its slider.")
  }
}
