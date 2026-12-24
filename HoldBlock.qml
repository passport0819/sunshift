import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "PanelRules.js" as Rules

Column {
  required property var root
  id: holdBlock
  visible: !root.notRunning
  width: parent.width
  spacing: Style.space(10)
  readonly property var range: Rules.holdRange(root.info)
  readonly property bool timed: root.holding && Number(root.info.profile.until) !== -1
  property int chosen: 0  // the slider's choice before a hold, until the panel closes (F-005); 0: the screen's colour now
  Connections { target: root; function onOpenedChanged() { if (root.opened) holdBlock.chosen = 0 } }
  readonly property int kelvin: root.holding ? Number(root.info.profile.temperature)
                                             : (chosen || root.holdStart(root.barTemperature, range))

  // Folded to one button until it is wanted (the user's choice, 24.12.): open, its buttons repeat the pause's, and the
  // panel showed the same lengths twice at first sight. A running hold is always open.
  PanelButton {
    root: holdBlock.root
    visible: !root.holdShown
    width: parent.width
    text: root.tr("Hold a colour")
    tooltipText: root.tr("One colour of your own, for as long as you like")
    onClicked: root.holdOpen = true
  }

  readonly property var sliderItem: holdSlider.stopItem  // where the cursor goes on from the button
  SliderBlock {
    id: holdSlider
    root: holdBlock.root
    visible: root.holdShown
    title: root.tr("HOLD")
    unit: "K"
    preview: true
    minimum: holdBlock.range.minimum
    maximum: holdBlock.range.maximum
    step: holdBlock.range.step
    value: holdBlock.kelvin
    override: root.holding ? (holdBlock.timed ? root.clock(root.holdRemaining) + " · " : "") + String(root.info.profile.until_text) : ""
    pick: function(k) {
      if (root.holding) {
        // Shown at once, not only after the next read (reaudit 05.12., F-004).
        root.info = Object.assign({}, root.info, { profile: Object.assign({}, root.info.profile, { temperature: k }) })
        root.run(["hold", "colour", String(k)], root.tr("Holding %1 K", k))
      }
      else holdBlock.chosen = k
    }
  }

  Row {
    id: holdRow
    visible: root.holdShown && !root.holding
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing * 2) / 3

    PanelButton { root: holdBlock.root; width: holdRow.cellWidth; text: root.tr("15 min"); onClicked: root.hold(["--minutes", "15"]) }
    PanelButton { root: holdBlock.root; width: holdRow.cellWidth; text: root.tr("1 hour"); onClicked: root.hold(["--minutes", "60"]) }
    PanelButton { root: holdBlock.root; width: holdRow.cellWidth; text: root.tr("3 hours"); onClicked: root.hold(["--minutes", "180"]) }
  }

  // Like the pause's: after today's evening has begun both mean tomorrow, so only one shows.
  Row {
    id: holdEveningRow
    visible: root.holdShown && !root.holding && !!root.info.tomorrow_sunset
    width: parent.width
    spacing: Style.space(6)
    readonly property bool today: !!root.info.next_sunset_today
    readonly property real cellWidth: today ? (width - spacing) / 2 : width

    PanelButton {
      root: holdBlock.root
      visible: holdEveningRow.today
      width: holdEveningRow.cellWidth
      text: root.tr("Until this evening")
      tooltipText: root.info.next_sunset ? root.tr("Hold until the evening starts today (%1)", root.info.next_sunset) : root.tr("Hold until the evening starts today")
      onClicked: root.hold(["--until", "evening"])
    }
    PanelButton {
      root: holdBlock.root
      width: holdEveningRow.cellWidth
      text: root.tr("Until tomorrow evening")
      tooltipText: root.info.tomorrow_sunset ? root.tr("Hold until the evening starts tomorrow (%1)", root.info.tomorrow_sunset) : root.tr("Hold until the evening starts tomorrow")
      onClicked: root.hold(["--until", "tomorrow"])
    }
  }

  PanelButton {
    root: holdBlock.root
    visible: root.holdShown && !root.holding
    width: parent.width
    text: root.tr("Until you let go")
    tooltipText: root.tr("Hold this colour day and night until you press Let go")
    onClicked: root.hold(["--minutes", "0"])
  }

  Row {
    id: holdingRow
    visible: root.holding
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing * 2) / 3

    PanelButton {
      root: holdBlock.root
      width: holdingRow.cellWidth
      text: root.tr("+5 min")
      enabled: holdBlock.timed
      onClicked: root.run(["hold", "extend", "--minutes", "5"], root.tr("Hold extended"))
    }
    PanelButton {
      root: holdBlock.root
      width: holdingRow.cellWidth
      text: root.tr("+1 hour")
      enabled: holdBlock.timed
      onClicked: root.run(["hold", "extend", "--minutes", "60"], root.tr("Hold extended"))
    }
    PanelButton {
      root: holdBlock.root
      width: holdingRow.cellWidth
      text: root.tr("Let go")
      active: true
      onClicked: root.run(["hold", "off"], root.tr("Back to your schedule"))
    }
  }

  Note {
    root: holdBlock.root
    visible: root.hints && root.holdShown
    brief: root.tr("One colour of your own, day and night, until the time you pick. Moving the slider while it holds changes the colour, not the end.")
    more: root.tr("A pause still shows true colours. Picking a profile ends the held colour, and holding a colour ends the profile. Brightness stays with its slider.")
  }
}
