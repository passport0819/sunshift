import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "PanelRules.js" as Rules

Column {
  required property var root
  property alias locationFieldItem: locationField
  property alias searchRowItem: searchRow
  property alias suggestionRowItem: suggestionRow
  property alias changeButtonItem: changeButton
  readonly property var panelColumn: root.columnItem
  readonly property var scrollArea: root.scrollItem
  id: locationColumn
  width: parent.width
  spacing: Style.space(8)

  Item {
    width: parent.width
    implicitHeight: Math.max(locationHeader.implicitHeight, changeButton.implicitHeight)

    PanelSectionHeader {
      id: locationHeader
      text: root.tr("LOCATION")
      foreground: root.fg
      fontFamily: root.fontFamily
      anchors.left: parent.left
      anchors.verticalCenter: parent.verticalCenter
    }

    PanelButton {
      root: locationColumn.root
      id: changeButton
      // Nothing to change yet without a place (UX C1).
      text: root.editingLocation ? root.tr("Cancel") : root.cfg.location ? root.tr("Change") : root.tr("Choose")
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      onClicked: root.editingLocation = !root.editingLocation
    }
  }

  Text {
    width: parent.width
    textFormat: Text.PlainText
    text: root.cfg.location ? root.loc(root.cfg.location.name) + " · " + root.cfg.location.timezone : root.configUnreadable ? root.tr("Your settings file could not be read. The screen keeps its current colour until the file is fixed; the settings shown here are only the defaults. Nothing has been overwritten.") : root.tr("No location chosen. Sun times need one.")
    color: root.fg
    font.family: root.fontFamily
    font.pixelSize: Style.font.body
    wrapMode: Text.WordWrap
  }

  Item {
    id: repairRow
    visible: root.configUnreadable
    width: parent.width
    implicitHeight: Math.max(repairText.implicitHeight, repairButton.implicitHeight)

    Text {
      id: repairText
      anchors.left: parent.left
      anchors.right: repairButton.left
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: root.tr("Repair keeps the damaged file beside the original as a copy and starts with the default settings. Wi-Fi location and OpenStreetMap stay off.")
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
    }

    PanelButton {
      root: locationColumn.root
      id: repairButton
      text: root.tr("Repair settings file")
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      onClicked: root.repairSettings()
    }
  }

  Text {
    visible: !root.configUnreadable && !!root.info.config_backup
    width: parent.width
    textFormat: Text.PlainText
    text: root.info.config_backup ? root.tr("The settings file that could not be used is kept as %1 in the settings folder.", root.info.config_backup) : ""
    color: root.dim
    font.family: root.fontFamily
    font.pixelSize: Style.font.bodySmall
    wrapMode: Text.WordWrap
  }

  Item {
    id: suggestionRow
    visible: !root.cfg.location && !!root.info.suggestion
    width: parent.width
    implicitHeight: Math.max(suggestionText.implicitHeight, useButton.implicitHeight)

    Text {
      id: suggestionText
      anchors.left: parent.left
      anchors.right: useButton.left
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: (root.info.suggestion ? (root.info.suggestion.source === "weather" ? root.tr("Suggested from Omarchy's weather: %1", root.info.suggestion.name) : root.tr("Suggested from your time zone: %1", root.info.suggestion.name)) : "") + (root.suggestionBlocked ? "\n" + root.blockedText : "")
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
    }

    PanelButton {
      root: locationColumn.root
      id: useButton
      text: root.useText(root.canUseSuggestion, root.prepareFailed, root.tr("Use"))
      enabled: root.canUseSuggestion  // until a read after the place list names the suggestion's time zone
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      onClicked: root.choose(root.info.suggestion)
    }
  }


  Item {
    id: searchRow
    visible: root.editingLocation
    width: parent.width
    implicitHeight: Math.max(locationField.implicitHeight, searchButton.implicitHeight)
    // Opening the search builds the place list's index if this version has none yet (a few seconds, once)
    // while the user types; suggestions stay empty until it is ready.
    onVisibleChanged: if (visible && !prepareProc.running) prepareProc.running = true

    TextField {
      id: locationField
      readonly property bool navStop: true
      readonly property string navName: root.tr("Location search")
      // Clicked or opened by Change: the cursor is here, so Tab goes on from the field.
      onActiveFocusChanged: if (activeFocus) { root.navOn = true; root.navItem = locationField }
      anchors.left: parent.left
      anchors.right: searchButton.left
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
      placeholderText: root.tr("Town or postal code")
      font.family: root.fontFamily
      font.pixelSize: Style.font.body
      foreground: root.fg
      horizontalPadding: Style.spacing.controlGap
      verticalPadding: Style.spacing.controlPaddingY
      onAccepted: root.accept(text)
      onTextEdited: root.typed()
      Keys.onDownPressed: if (root.results.length) root.picked = root.stepPick(root.picked, root.results.length, 1); else root.navDo("down", false)
      Keys.onUpPressed: if (root.picked >= 0) root.picked = root.stepPick(root.picked, root.results.length, -1); else root.navDo("up", false)
      Keys.onEscapePressed: root.editingLocation = false
      // Tab goes on from the field to the next control, whatever the text input would do with it.
      Keys.onTabPressed: root.navDo("next", false)
      Keys.onBacktabPressed: root.navDo("previous", false)
      // The text of the search before is selected: typing replaces it.
      onVisibleChanged: if (visible) Qt.callLater(function() { locationField.forceActiveFocus(); locationField.selectAll() })
    }

    PanelButton {
      root: locationColumn.root
      id: searchButton
      text: root.searching ? "…" : root.tr("Search")
      enabled: !root.searching
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      onClicked: root.search(locationField.text)
    }
  }

  Note {
    root: locationColumn.root
    visible: root.editingLocation
    brief: root.tr("A town or postal code is enough, no street address. Suggestions and Enter search a place list on this computer; nothing you type leaves it.")
    more: root.cfg.osm_search ? root.tr("Only when you press Search online does the typed text go to Open-Meteo and OpenStreetMap (for a postal code with the country code of your time zone). Place list: GeoNames (CC BY 4.0); online data © OpenStreetMap contributors.")
      : root.tr("Only when you press Search online does the typed text go to Open-Meteo. Place list: GeoNames (CC BY 4.0).")
  }

  Repeater {
    model: root.results  // only filled while the search is open

    CursorSurface {
      id: resultRow
      required property var modelData
      required property int index
      readonly property bool isPicked: index === root.picked
      // A result is a control too: the cursor picks it, Enter or Space chooses it (gate N8).
      readonly property bool navStop: true
      readonly property string navName: String(resultRow.modelData.name)
      readonly property int navResult: resultRow.index
      function navActivate() { root.choose(resultRow.modelData) }
      // For screen readers: a list item named by its place and time zone, pressed like a click (review F-010).
      Accessible.role: Accessible.ListItem
      Accessible.name: resultRow.navName + ", " + resultRow.modelData.timezone
      Accessible.onPressAction: resultRow.navActivate()
      Accessible.selectable: true
      Accessible.selected: resultRow.isPicked  // the one Enter takes (release re-audit 13.12., F-010)
      onIsPickedChanged: if (isPicked) { var f = scrollArea.contentItem; f.contentY = root.scrollFor(resultRow.mapToItem(panelColumn, 0, 0).y, height, f.contentY, f.height) }
      width: panelColumn.width
      implicitHeight: resultText.implicitHeight + Style.spacing.lg
      foreground: root.fg
      hasCursor: resultRow.index === root.picked

      Text {
        id: resultText
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: Style.space(6)
        anchors.rightMargin: Style.space(6)
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: resultRow.modelData.name + "\n" + resultRow.modelData.timezone
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }

      MouseArea {
        id: resultMouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onEntered: { var g = resultMouse.mapToGlobal(resultMouse.mouseX, resultMouse.mouseY); if (root.pointerMoved(g.x, g.y)) root.picked = resultRow.index }
        onPositionChanged: function(mouse) { var g = resultMouse.mapToGlobal(mouse.x, mouse.y); if (root.pointerMoved(g.x, g.y)) root.picked = resultRow.index }
        onClicked: root.choose(resultRow.modelData)
      }
    }
  }

  Row {
    id: searchExtras
    visible: root.editingLocation && (root.canSearchOnline || root.canForget)
    width: parent.width
    spacing: Style.space(6)
    readonly property real cellWidth: (width - spacing) / 2

    PanelButton {
      root: locationColumn.root
      id: onlineButton
      visible: root.canSearchOnline
      width: searchExtras.cellWidth
      text: root.tr("Search online")
      onClicked: root.search(locationField.text, true)
    }
    PanelButton {
      root: locationColumn.root
      id: forgetButton
      visible: root.canForget
      width: searchExtras.cellWidth
      text: root.tr("Forget searches")
      onClicked: root.forgetSearches()
    }
  }

  Column {
    id: osmRow
    visible: root.editingLocation && root.loaded
    width: parent.width
    spacing: Style.space(6)

    Text {
      width: parent.width
      textFormat: Text.PlainText
      text: root.tr("Online search also asks OpenStreetMap")
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: Style.font.body
    }

    Row {
      id: osmButtons
      width: parent.width
      spacing: Style.space(6)
      readonly property real cellWidth: (width - spacing) / 2

      PanelButton {
        root: locationColumn.root
        width: osmButtons.cellWidth
        text: root.tr("Off")
        choice: true
        active: !root.info.consent_unknown && !root.cfg.osm_search
        enabled: Rules.osmSwitchEnabled(root.loaded, root.info.consent_unknown)
        onClicked: if (root.cfg.osm_search) root.change({ osm_search: false }, root.tr("OpenStreetMap off · online search asks Open-Meteo only"))
      }
      PanelButton {
        root: locationColumn.root
        width: osmButtons.cellWidth
        text: root.tr("On")
        choice: true
        active: !root.info.consent_unknown && !!root.cfg.osm_search
        enabled: Rules.osmSwitchEnabled(root.loaded, root.info.consent_unknown)
        onClicked: if (!root.cfg.osm_search) root.change({ osm_search: true }, root.tr("OpenStreetMap on · it finds streets and districts"))
      }
    }

    Note {
      root: locationColumn.root
      visible: root.hints || !!root.info.consent_unknown
      brief: root.info.consent_unknown ? root.consentUnknown() : root.tr("OpenStreetMap knows districts and every postal code. On: online searches also go to its Nominatim service.")
      more: root.info.consent_unknown ? "" : root.tr("At most one request a second, answers kept for 30 days, as Nominatim asks; older ones go the next time Sunshift runs. Forget searches removes them, also before you remove Sunshift.")
    }
  }
}
