.pragma library

// Hands the running service to the panel, and the panel to the service. Omarchy looks a plugin's service up only for
// widgets on its built-in bar; under a replacement bar that lookup returns nothing, so both meet here as well.
var service = null
var panel = null
