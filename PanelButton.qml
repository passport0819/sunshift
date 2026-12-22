import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Every button of the panel: reached with the keyboard and pressed with Enter or Space (gate N8); the cursor
// paints the stock hover-cursor fill and border, the same mark as in Omarchy's own panels.
Button {
  id: panelButton
  required property var root
  // A choice is a button whose fill says how something is set (Off / On, a profile), not "press here". A light fill
  // alone did not say which half of a pair is set, and the stock Button paints the hover-cursor fill over it (UX A1,
  // A4). The chosen one is the stock Button's selected state, as in Omarchy's own panels (the network panel's band
  // pills): its fill, a bold label in the theme's selected colour that the cursor does not cover, and the selected
  // border where the theme sets one. It replaced a check mark beside the label (the user's choice, 16.12.).
  property bool choice: false
  readonly property bool showsChosen: panelButton.choice && panelButton.active
  selected: panelButton.showsChosen
  readonly property bool navStop: true
  readonly property string navName: panelButton.text
  function navActivate() { panelButton.clicked() }
  // For screen readers: Omarchy's Button is a plain rectangle to them, without a role, a name or a way to press it.
  // The press action is theirs alone, a pointer's click does not go through it (bedienung-2).
  Accessible.role: panelButton.choice ? Accessible.RadioButton : Accessible.Button
  Accessible.name: panelButton.text
  Accessible.description: panelButton.tooltipText
  Accessible.onPressAction: if (panelButton.enabled) panelButton.clicked()
  // A choice says whether it is the chosen half of its pair, as its bold label does (review F-010).
  Accessible.checkable: panelButton.choice
  Accessible.checked: panelButton.showsChosen
  hasCursor: root.navShows(panelButton)
  fontSize: Style.font.bodySmall
  foreground: root.fg
  fontFamily: root.fontFamily
  // The stock Button gives the label its width less half this padding, and shrinks or elides only what still does
  // not fit, the bold label of a chosen one included.
  horizontalPadding: Style.spacing.controlPaddingX
  verticalPadding: Style.spacing.controlPaddingY
  bordered: true
  opacity: enabled ? 1 : 0.4
}
