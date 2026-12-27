import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "PanelNav.js" as Nav
import "PanelRules.js" as Rules

// A Kelvin or minutes slider like the display panel's brightness; saved on release.
Column {
  id: block
  required property var root
  readonly property var scrollArea: root.scrollItem
  property string title: ""
  property string unit: ""
  property string key: ""
  property string saved: ""  // said once a moved slider is saved
  property string override: ""  // what rules the screen instead of the slider for now
  property var words: null  // instead of the number and the unit: what the header says for a value
  function settle() { sliderStop.keysDone() }  // what the keys chose counts now, not once they rest
  property var pick: null  // instead of saving a setting: what the chosen value does
  property bool preview: false  // a colour: the screen shows it while the slider moves (N5)
  property real minimum: 0
  property real maximum: 1
  property real step: 1
  property real value: 0
  property real ceiling: maximum  // the highest value that counts, where the slider is longer than its choice (Nav.kept)

  width: parent ? parent.width : 0
  spacing: Style.space(6)
  // Until the first answer the sliders would save made-up values; one with nothing to choose rests.
  enabled: Rules.sliderEnabled(root.loaded, block.ceiling, block.minimum)

  Item {
    width: parent.width
    implicitHeight: Math.max(blockHeader.implicitHeight, blockValue.implicitHeight)

    PanelSectionHeader {
      id: blockHeader
      text: block.title
      foreground: root.fg
      fontFamily: root.fontFamily
      anchors.left: parent.left
      anchors.verticalCenter: parent.verticalCenter
    }

    Text {
      id: blockValue
      textFormat: Text.PlainText
      readonly property real now: Nav.kept(slider.dragging || keyed.running ? slider.liveValue : block.value, block.step, block.ceiling)
      text: block.words ? block.words(now) : now + " " + block.unit + (block.override ? " · " + block.override : "")
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      font.bold: true
      // A long value (a countdown, a twilight note) is cut short instead of running over the title (F-013).
      anchors.left: blockHeader.right
      anchors.leftMargin: Style.space(8)
      anchors.right: parent.right
      horizontalAlignment: Text.AlignRight
      elide: Text.ElideRight
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
    }
  }

  // The slider is a control of its own: Left and Right move it (Shift: five steps), saved once the keys rest; a
  // colour slider shows its colour at each press, as a drag does.
  CursorSurface {
    id: sliderStop
    readonly property bool navStop: true
    readonly property string navName: block.title
    function navAdjust(delta: int, big: bool) { slider.liveValue = Nav.nudge(slider.liveValue, block.minimum, Math.min(block.maximum, block.ceiling), block.step, delta, big); sliderStop.keyValue = slider.liveValue; keyed.restart(); if (block.preview) root.previewColour(Nav.kept(slider.liveValue, block.step, block.ceiling)); sliderStop.keyTurn = root.previewTurn }
    // For screen readers: the title, the value as shown, and one step as with the arrow keys (bedienung-2).
    Accessible.role: Accessible.Slider
    Accessible.name: block.title
    Accessible.description: blockValue.text
    Accessible.onIncreaseAction: if (sliderStop.enabled) sliderStop.navAdjust(1, false)
    Accessible.onDecreaseAction: if (sliderStop.enabled) sliderStop.navAdjust(-1, false)
    width: parent.width
    height: slider.implicitHeight + Style.spacing.controlGap
    hasCursor: root.navShows(sliderStop)
    onHasCursorChanged: if (!hasCursor) sliderStop.keysDone()  // the next button goes by the value shown
    foreground: root.fg
    outline: true

    // One save for a run of key presses, not a command for each. The keys keep their own value and save it
    // themselves, not through the pointer's release: a drag begun while they wait is not saved in its middle
    // (Codex on 2.0, F-007) but saves the keys' value at once (keysDone), and the mark of a lost drag is not theirs.
    property real keyValue: 0
    property int keyTurn: 0  // the colour the keys showed last: one shown since (the curve held meanwhile) is not theirs to end
    Timer { id: keyed; interval: 600; onTriggered: sliderStop.save(sliderStop.keyValue, sliderStop.keyTurn) }
    function keysDone() { if (!keyed.running) return; keyed.stop(); sliderStop.save(sliderStop.keyValue, sliderStop.keyTurn) }
    function save(v, turn) {
      var made = root.jobs
      if (block.pick) block.pick(Nav.kept(v, block.step, block.ceiling))
      else {
        var changes = {}
        changes[block.key] = Nav.kept(v, block.step, block.ceiling)
        root.change(changes, block.saved)
      }
      if (block.preview && turn === root.previewTurn) root.previewLetGo(turn, made)
    }

    // Should the pointer be lost another way while a drag runs, the drag ends without saving, so the knob stops
    // following the pointer: when the list moves (it cannot be moved by the pointer while a slider holds it) and
    // when the panel closes. Omarchy's slider has no handler for a lost pointer of its own.
    // The button may still be down then: its release, when it comes, saves nothing either.
    property bool lost: false
    function letGo() { if (!slider.dragging) return; sliderStop.lost = true; slider.dragging = false; slider.liveValue = slider.value; if (block.preview) root.previewLetGo(root.previewTurn, root.jobs) }
    Connections { target: scrollArea.contentItem; function onMovingChanged() { if (scrollArea.contentItem.moving) sliderStop.letGo() } }
    Connections { target: root; function onOpenedChanged() { if (!root.opened) sliderStop.letGo() } }

    PanelSlider {
      id: slider
      bar: root.bar
      anchors.fill: parent
      anchors.leftMargin: Style.space(6)
      anchors.rightMargin: Style.space(6)
      minimum: block.minimum
      maximum: block.maximum
      step: block.step
      integer: true
      // The value under it can move meanwhile (the colour of the screen does): not while the keys choose.
      value: keyed.running ? sliderStop.keyValue : block.value
      onDraggingChanged: { root.sliderHeld = slider.dragging; if (slider.dragging) { sliderStop.lost = false; sliderStop.keysDone() } }
      Component.onDestruction: if (slider.dragging) root.sliderHeld = false
      onMoved: function(v) { if (block.preview) root.previewColour(Nav.kept(v, block.step, block.ceiling)) }
      onReleased: function(v) { if (sliderStop.lost) { sliderStop.lost = false; return } sliderStop.save(v, root.previewTurn) }
    }
    // Omarchy's slider changes and saves on every wheel step, also in the middle of scrolling this panel:
    // the wheel never reaches it. Sliders move by dragging or clicking.
    MouseArea {
      anchors.fill: slider
      acceptedButtons: Qt.NoButton
      onWheel: function(wheel) { root.wheelOverSlider(wheel) }
    }
  }
}
