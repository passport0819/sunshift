.pragma library

// Hands the running service to the panel, and the panel to the service. Omarchy looks a plugin's service up only for
// widgets on its built-in bar; under a replacement bar that lookup returns nothing, so both meet here as well.
var service = null
// Every bar has its own panel. Unloading the newest one must reveal the previous one.
var panels = []

function addPanel(item) {
  panels.push(item)
}

function removePanel(item) {
  var index = panels.indexOf(item)
  if (index >= 0) panels.splice(index, 1)
}

function openPanel() {
  for (var i = panels.length - 1; i >= 0; --i) {
    if (panels[i]) {
      panels[i].open()
      return true
    }
  }
  return false
}
