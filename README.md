# Sunshift

A night light on a schedule for [Omarchy](https://omarchy.org). Sunshift warms your screen in the evening
and cools it again in the morning, following either fixed times or the real sunrise and sunset at your
location. It lives in the Omarchy bar as a small icon with a panel underneath, in the look of Omarchy's
own panels.

<p align="center"><img src="docs/panel.png" alt="The Sunshift panel under the Omarchy bar" width="380"></p>

## What it does

- Warms the screen in the evening and cools it in the morning, at **fixed times or by the sun** at your place,
  fading over minutes or through **twilight**.
- **Pauses** for a while, until the next sunset, while certain apps are in front, or in full screen.
- **Quick profiles** (Reading, Movie, Candlelight, Late night) and a **colour you hold** for as long as you choose.
- **Dims below the screen's minimum**, with a slider or, if you add them, `Super` + the brightness keys.
- **Takes over Omarchy's night light** (`Super + Alt + N`, the menu entries) and covers every screen, also ones plugged in later.
- **Keeps single screens neutral, if you like** (with `python-pywayland` installed): a monitor for photo work stays
  true while the laptop's screen warms.
- **Private and offline**: sun times and the place search run on your computer; nothing is sent unless you ask.
- **Speaks your language**: German or English, as picked in Omarchy (Setup > Language); English for any other.

Each of these is explained under [In detail](#in-detail).

## Requirements

- Omarchy with the Quattro shell (the bar Sunshift plugs into), in a version whose bar runs a plugin's service and
  hands its own night light over to a plugin
- `hyprsunset` and `python3` (both part of Omarchy)
- `hyprctl` and Omarchy's `omarchy`, `omarchy-shell` and `uwsm-app` commands (all part of Omarchy)
- NetworkManager, only for the optional Wi-Fi location (Omarchy's default)
- `python-pywayland` (`sudo pacman -S python-pywayland`), only to keep single screens neutral; without it every
  screen follows the schedule, as with Omarchy's own night light
- About 60 MB of disk space: 6.5 MB for the place list, and an index of it in `~/.cache/sunshift` (about 51 MB),
  built when you first open the location search (10 to 30 seconds, once for each version of the list: an update
  that ships the same list keeps it)

Tested with Omarchy 4.5.0, Hyprland 0.57.1, hyprsunset 0.4.0 and Python 3.14. hyprsunset older than 0.4.0 works too,
but the first fade after a start begins from neutral instead of the colour the screen had.
`omarchy plugin add` and `omarchy plugin update` follow the `main` branch.

## Install

```bash
omarchy plugin add https://github.com/passport0819/sunshift.git --enable
```

That is all. The icon and panel appear in the bar, right of the clock; click the icon to choose your location and
schedule. Sunshift is a plugin of the bar and nothing else: no installer, no background service of the system, no
command in your home folder, and no change to Hyprland's or hyprsunset's settings.

| What | How |
|---|---|
| The schedule | The bar runs Sunshift's program from the plugin's folder (`~/.config/omarchy/plugins/passport0819.sunshift/`) for as long as the plugin is on, and starts it again should it ever end by accident |
| Omarchy's night light | The bar hands it over to Sunshift while the plugin is on: `Super + Alt + N` and the menu's night-light entries pause and resume Sunshift, and `omarchy-shell nightlight status` reports Sunshift (`enabled` means it runs and is not paused, also by day when the screen is neutral). When the key is pressed, the screen may show Omarchy's own colour for a moment before Sunshift's |
| hyprsunset | Sunshift starts it if it does not run, and leaves `~/.config/hypr/hyprsunset.conf` alone. Should that file set a colour at a time of its own (Omarchy's sets neutral at 07:00), Sunshift sets its colour again within seconds |
| `Super` + brightness keys | Optional: **Add Super + brightness keys** in the panel's settings (see below) |
| Your settings | `~/.config/sunshift/config.json` |
| What Sunshift remembers | `~/.local/state/sunshift/` (a running pause or hold, online searches, calendars) and `~/.cache/sunshift/` (the index of the place list) |

`omarchy plugin update passport0819.sunshift` brings a new version. Sunshift's background process switches to it by
itself within seconds; restart the bar afterwards (`omarchy restart shell`), so that the panel is new as well.

Sunshift sleeps until something is due (the next step of a fade, the end of a pause, the next morning or evening) and
wakes at once for a click, a key, a screen plugged in or a resume from suspend. It sets its colour again every 5
minutes, so a colour set by another program without telling Sunshift is put right within 5 minutes.

### Super + brightness keys

Sunshift can dim the picture below the screen's own minimum. To do that from the keyboard, open the panel's settings
and click **Add Super + brightness keys**. This is the one thing Sunshift writes outside its own folders, and only on
that click: the file `~/.config/hypr/sunshift_keys.lua` and one line in `~/.config/hypr/hyprland.lua` that loads it.
Keys you already use for something else are left alone. **Remove Super + brightness keys** takes both out again.

If you removed Sunshift without removing the keys first, they do nothing and show no error. To take them out by hand:

```bash
sed -i '/hypr.sunshift_keys/d' ~/.config/hypr/hyprland.lua && rm ~/.config/hypr/sunshift_keys.lua
```

### Updating from Sunshift 1.9

Up to 1.9, `install.sh` set up a background service, a `sunshift` command and changes to the menu, the shortcuts
and hyprsunset's settings. Sunshift 2 needs none of them. After the update (`omarchy plugin update
passport0819.sunshift`, or `omarchy plugin add` as above if you installed with `install.sh`) restart the bar, open the
panel and click **Finish the update**. It stops and removes the old service and command, puts back your earlier
`hyprsunset.conf`, menu file and night-light indicator, takes Sunshift's line and shortcut file out of Hyprland's
settings and removes the old panel, as the `uninstall.sh` of 1.9.3 did. Your Sunshift settings, a running pause
and your saved searches stay. Until you click it, the old service keeps the schedule and Sunshift 2 does not start
beside it.

The button runs `migration/finish-update.sh` from the plugin's folder; you can run it from a terminal of your
desktop session too. The `Super` + brightness keys of 1.9 go with the old shortcut file: add them again with the
button in the panel's settings. The `sunshift` command is gone; see the commands below.

## Uninstall

```bash
omarchy plugin remove passport0819.sunshift
```

This ends Sunshift, sets every screen back to neutral, and gives the night-light key and menu entries back to
Omarchy. If you added the `Super` + brightness keys, remove them in the panel first (or by hand, as above).
Your settings and what Sunshift remembers stay for a later install; to remove them too:

```bash
rm -rf ~/.config/sunshift ~/.local/state/sunshift ~/.cache/sunshift
```

## Using it

Click the icon in the bar to open the panel. The icon shows the time of day: sun, sunset, moon or
sunrise, a pause sign while paused, a light bulb during a profile or a held colour and a power sign after you quit Sunshift. Right-click the icon to
pause or resume, or to start Sunshift again after quitting it. Turn the mouse wheel over the icon to make the evening
colour warmer (up) or cooler (down) by 100 K a notch, without opening the panel; the icon's tooltip names the value.
At night the screen follows at once; by day, or while a pause, profile or hold rules the screen, it shows the new
colour for 10 seconds (see [Preview](#in-detail)). A touchpad's small movements add up to whole notches.

The panel works with the keyboard alone, with the keys of Omarchy's own panels. The first key shows a cursor (the
same highlight as in the stock panels); then:

| Key | What it does |
|---|---|
| `Tab`, `Shift + Tab` | the next or previous control, one by one; past the last one, on to the next panel of the bar |
| Arrow keys or `h` `j` `k` `l` | up and down between rows, left and right along a row |
| `Left`, `Right` on a slider | move it one step, with `Shift` five steps; saved once you stop pressing (the Evening and Hold sliders show their colour as they move) |
| `Enter` or `Space` | press the button, or choose the place under the cursor |
| `Home`, `End` | the first or last control |
| `Delete` or `x` | on an app's **Remove**: take the app off the list |
| `Esc` | close the location search, then the panel |

In the location search, typing goes into the field; `Up` and `Down` pick a result, `Enter` takes it, `Tab` goes on to
the buttons. Scripts can press the keys too, for checks without a screenshot: `omarchy-shell sunshift key tab` (also
`shift+tab`, `down`, `up`, `left`, `right`, `shift+left`, `shift+right`, `home`, `end`, `enter`, `delete`, `esc`)
answers with the name of the control under the cursor.

From a terminal or a key binding, through the bar:

```bash
omarchy-shell passport0819.sunshift open            # open the panel
omarchy-shell passport0819.sunshift toggle          # pause for an hour, or resume
omarchy-shell passport0819.sunshift pause 30        # pause for 30 minutes; 0: until you resume
omarchy-shell passport0819.sunshift resume
omarchy-shell passport0819.sunshift evening         # pause until the next sunset
omarchy-shell passport0819.sunshift tomorrow        # pause until tomorrow's sunset
omarchy-shell passport0819.sunshift extend 5        # a pause lasts 5 minutes longer
omarchy-shell passport0819.sunshift brightness down # 5 % darker; up for brighter
omarchy-shell passport0819.sunshift profile reading # also movie, candlelight, late-night; until the morning
omarchy-shell passport0819.sunshift profile off     # back to your schedule
omarchy-shell passport0819.sunshift hold 3500 60        # hold 3500 K for an hour; 0: until you let go
omarchy-shell passport0819.sunshift hold 3500 evening   # or tomorrow: until that evening starts
omarchy-shell passport0819.sunshift holdExtend 5        # a held colour lasts longer
omarchy-shell passport0819.sunshift holdColour 3000     # another colour, same end
omarchy-shell passport0819.sunshift holdOff             # back to your schedule
omarchy-shell passport0819.sunshift preview 3000        # show 3000 K for 10 seconds, then the schedule again; off ends it
omarchy-shell passport0819.sunshift warmer              # the evening colour 100 K warmer, as the wheel up over the icon
omarchy-shell passport0819.sunshift cooler              # the evening colour 100 K cooler
omarchy-shell passport0819.sunshift status          # current temperature and pause state as JSON
omarchy-shell passport0819.sunshift quit            # turn Sunshift off until you start it or log in again
omarchy-shell passport0819.sunshift start           # turn it back on
omarchy-shell passport0819.sunshift keys add        # the Super + brightness keys; also remove, status
omarchy-shell passport0819.sunshift version
```

Each command has a fixed number of words after its name, which is how the bar finds it; so `sunshift pause
--minutes 30` of 1.9 is `pause 30` now, and `hold extend` is `holdExtend`. A command answers `ok` as soon as the bar
has passed it on, or says how it is used. What it did, or why it failed, is in the answer of

```bash
omarchy-shell passport0819.sunshift result          # the last command's answer as JSON
```

Omarchy's own night-light commands work too: `omarchy-shell nightlight toggle`, `enable`, `disable` and `status`.

Settings live in `~/.config/sunshift/config.json`; the panel is the easiest way to change them.

The apps that pause Sunshift and the full-screen pause can also be set from a terminal:

```bash
hyprctl activewindow -j | jq -r .class                                       # the class of the window in front
omarchy-shell passport0819.sunshift set '{"pause_apps": ["org.kde.krita", "mpv"]}'   # an empty list turns it off
omarchy-shell passport0819.sunshift appAdd                                   # adds the app in front, as the panel does
omarchy-shell passport0819.sunshift appRemove mpv                            # takes one app off the list
omarchy-shell passport0819.sunshift appList                                  # the apps that pause Sunshift (see result)
omarchy-shell passport0819.sunshift set '{"pause_fullscreen": true}'         # true colours while a window fills the screen
omarchy-shell passport0819.sunshift set '{"twilight": true}'                 # with sun times: fade through dawn and dusk
omarchy-shell passport0819.sunshift set '{"hints": false}'                   # as "Hide hints": no grey notes, except what is sent
                                                                             # while you search for a place or Wi-Fi location is on
omarchy-shell passport0819.sunshift locate 'Springfield, Illinois'           # search the place list on this computer only
omarchy-shell passport0819.sunshift locateOnline Bern                        # also ask the network, as "Search online" does
omarchy-shell passport0819.sunshift set '{"osm_search": true}'               # online searches also ask OpenStreetMap
omarchy-shell passport0819.sunshift forgetSearches                           # remove the saved online searches
omarchy-shell passport0819.sunshift finishUpdate                             # as the panel's button, after an update from 1.9
omarchy-shell passport0819.sunshift screens                                  # the screens and their choice (see result)
omarchy-shell passport0819.sunshift screen DP-1 neutral                      # DP-1 stays neutral; follow: it follows again
```

For a command's own output right in the terminal, run the program itself; it takes the words of Sunshift 1.9
(`--help` lists them):

```bash
sunshift() { python3 -P ~/.config/omarchy/plugins/passport0819.sunshift/share/run.py "$@"; }
sunshift app list
sunshift locate --online --no-osm Bern   # an online search that never asks OpenStreetMap, whatever its switch says
```

Sunshift then compares the class of the window in front with your list, on your computer. Window titles
are dropped as soon as Hyprland hands them over, never stored or sent.

## In detail

- **Language.** The panel and Sunshift's messages follow the language picked in Omarchy (Setup > Language, kept in
  `~/.config/omarchy/language`): German or English, English for any other language and for any text without a
  translation. The panel changes language together with the bar; the command line with its next message. Names of commands
  and settings, and machine-readable output such as `status --json`, stay English. Translations lie in `i18n/`, one
  file a language, keyed by the English text.
- **Fixed times or sun times.** Pick "Day starts" / "Evening starts" yourself, or let Sunshift follow
  sunrise and sunset, with optional offsets in 30-minute steps.
- **Smooth transitions.** The color temperature fades over a period you choose (5 to 180 minutes)
  instead of switching at once. With sun times you can instead **fade through twilight**: the evening fades from
  sunset until civil dusk ends (the sun 6° below the horizon), the morning from the start of civil dawn until
  sunrise, so the fade is longer in summer and further north. Offsets move both ends. On days without civil twilight
  (white nights in the far north) the minutes you chose apply. The Fade slider then says how long today's evening
  fade lasts.
- **Pause when you need true colors.** Pause for 15 minutes, an hour or three hours, until the next
  sunset, or until tomorrow's sunset. A running pause can be extended by 5 minutes or an hour.
  Pausing sets every connected screen back to neutral, external monitors and TVs included.
- **Pause for certain apps.** List apps that need true colors (photo editing, films), and the filter
  steps aside while one of them is in front. In the panel, "Add the app in front" adds the app you used last
  before opening it, and each app has its own Remove. See [Using it](#using-it).
- **Pause in full screen, if you like.** Turned on in the panel, the filter steps aside while a window fills the
  screen (`Super` + `F`), for films and games. Full width (`Super` + `Alt` + `F`) and Omarchy's screensaver do not
  count. Sunshift uses only the window's class and its full-screen state. Hyprland hands over the window title along
  with them; Sunshift drops it at once and never stores, shows or sends it.
- **Quick profiles.** One click in the panel for Reading (3400 K), Movie (4500 K), Candlelight (2300 K, 60 %
  brightness) or Late night (2700 K, 45 %), at any time of day, until the next morning. Reading and Movie keep
  your Brightness slider. Your schedule stays as it is; a pause still wins while it lasts, and a second click on
  the profile ends it. Changing the brightness during Candlelight or Late night (the Brightness slider, `Super` +
  the brightness keys, the laptop's own screen turned up past half, or the brightness key at full) ends only the
  profile's dimming: the colour stays until the morning, and your Brightness slider rules again. So during such a
  profile the first `Super` + brightness up starts from your slider's value when that is brighter and goes 5 % above
  it (for example from Candlelight's 60 % with the slider at 90 % to 95 %, at most 100 %). Otherwise `Super` + the brightness keys step 5 % from what the screen
  shows, so brighter is always brighter and darker always darker. The bar icon shows a light bulb and the tooltip names
  the profile while one is in use. Moving the morning time while a profile runs moves its end, too.
- **Hold a colour of your own.** Under **Hold** in the panel, pick a colour on the slider (1800 to 6500 K; it starts
  at the colour the screen shows) and how long to keep it, with the same choices as a pause: 15 minutes, an hour,
  three hours, until the next sunset, until tomorrow's sunset, or until you let go. It holds day and night. While it
  runs, +5 min and +1 hour make it last longer, moving the slider changes the colour but not the end, and **Let go**
  goes back to your schedule. A pause still wins while it lasts; choosing a profile ends the hold, and a hold ends
  the profile. Brightness stays with its slider. The bar icon shows a light bulb and its tooltip says "Hold" while a
  colour is held; a timed hold counts down in the panel like a pause.
- **See a colour before the evening.** Moving the Evening slider or the Hold slider shows its colour on the screen
  at once, also by day, until 10 seconds after the slider last moved; then the screen goes back to what the schedule
  says. The wheel over the bar icon does the same for the evening colour. A preview shows over a pause, a profile or
  a held colour. Pausing, resuming, choosing a profile, holding or letting go of a colour, the night-light key and
  Quit end it at once, as does a restart of the bar. Saving a setting or the brightness keys do not.
- **Darker than the screen allows, if you like.** "Brightness" darkens the screen below its own minimum,
  day and night. `Super` + the brightness keys change it in 5 % steps; turning a laptop's own screen up past half
  brightness, or pressing the brightness-up key when it is already at full, sets it back to 100 % at once
  (external monitors do not). `Super` + brightness down during a timed pause ends the pause and dims; during a
  pause for an app it only moves the slider. After "Quit Sunshift" the keys do nothing. While dimmed, the bar
  icon's tooltip says how bright the screen is. Off (100 %) by default.
- **Every screen, also ones you plug in later.** When a monitor or TV is connected, Sunshift binds all
  screens again, so a newly plugged-in screen follows the schedule instead of keeping an old color.
- **Single screens neutral, if you like.** hyprsunset gives every screen the same colour. With `python-pywayland`
  installed, **Screens** in the panel's settings lists the connected screens, each with **Follows schedule** or
  **Stays neutral**. A neutral screen gets neither colour nor dimming. The choice is kept by the screen's name
  (`DP-1`, `HDMI-A-1`), so a monitor plugged in again keeps it, and a neutral screen that is not connected is listed
  too. While at least one screen stays neutral, Sunshift's own helper (`share/ctm.py`) takes hyprsunset's place: it
  takes over hyprsunset's colour, ends your hyprsunset (only your own), sets each screen through Hyprland's protocol
  `hyprland-ctm-control-v1` with hyprsunset's colour formula, and answers hyprsunset's socket, so `hyprctl
  hyprsunset`, `Super + Alt + N` and the brightness keys work as before. When no screen stays neutral, the helper
  ends and hyprsunset is back. Should the helper end by accident, Sunshift starts it again; after three failures
  within ten minutes, or at once when another program holds the screens' colours, every screen follows the schedule
  through hyprsunset and the panel says why (choose again to retry). Without `python-pywayland` the panel says which
  package to install, and nothing changes.
- **Quit with one click.** "Quit Sunshift" in the panel turns the filter off on every screen until you
  start it again (panel, right-click or `Super + Alt + N`) or log in next time.
- **Today at a glance.** The panel draws today's temperature curve in 5-minute steps and marks the current time;
  during a pause, a profile or a held colour a ring shows where the screen really is. Schedule, colours and location, set once and
  rarely changed, are behind **Show settings** at the bottom of the panel, beside Quit, so pause, profiles, hold, apps and Quit fit on a small screen.
- **Location without tracking.** On first start Sunshift suggests the place you set for Omarchy's weather,
  or else the main city of your time zone, worked out on your computer. You can search for a town or postal code
  instead, in any country and in the local or your own language (München, Munich, Мюнхен), from a place list that comes
  with Sunshift: suggestions appear as you type, pick one with the arrow keys and Enter. Add a region or country after
  a comma when a name is common ("Springfield, Illinois"). Or turn on Wi-Fi location (off by default). See [Privacy](#privacy).
  Sun times follow the place's own clock: on a trip with the laptop still on home time, the panel says how far the
  two clocks are apart.
- **Takes over Omarchy's night light.** `Super + Alt + N` and the menu's night-light entries pause and
  resume Sunshift, Quattro's own night-light indicator is hidden, and `omarchy-toggle-nightlight` is
  handed to Sunshift (in programs started from your desktop), so the two don't fight. If something else still changes the temperature (for
  example `omarchy toggle nightlight`, which always runs Omarchy's own script), Sunshift sets it back
  within ten seconds.
- **Runs offline.** Sunrise and sunset are calculated on your computer for this year and the next, and places are
  found in the place list on your computer.

## Privacy

Out of the box Sunshift sends nothing anywhere. The suggested location comes from your time zone and the
time-zone table on your computer, or from the place Omarchy's weather already uses (read from Omarchy's
settings on disk; its time zone is looked up in the same table). Sunrise and sunset are calculated locally.

Network access happens only when you ask for it:

- **Location search** looks in the place list that comes with Sunshift, on your computer: suggestions while you
  type and the search on Enter send nothing, also when the list finds nothing. A town or postal code is enough; no
  street address is needed. Only when you press **Search online** (offered after a search) does the typed text go to
  [Open-Meteo](https://open-meteo.com)'s geocoding service. [OpenStreetMap Nominatim](https://nominatim.org) is asked too only if you switch it on in the
  search ("Online search also asks OpenStreetMap", or `omarchy-shell passport0819.sunshift set '{"osm_search": true}'`); it then also gets the
  two-letter country code of your computer's time zone for a postal code, so codes in your own country come first, and
  Sunshift keeps to one request a second. Answers from the network are kept for 30 days (as Nominatim's usage policy
  asks) in `~/.local/state/sunshift/search-cache.json`; **Forget searches** in the panel removes them. The time zone
  of an OpenStreetMap result is taken from the nearest town in the place list (or the time-zone table on your
  computer); no coordinates are sent for it.
- **Wi-Fi location** (off by default) sends the hardware addresses and signal strengths of nearby Wi-Fi
  access points to [BeaconDB](https://beacondb.net), at login and every 12 hours while it is on, and every 15 minutes
  after a try that failed (for example without network). Switching it off ends a lookup that is still running. Network
  names are not sent, networks whose name ends in `_nomap` (in any spelling) are skipped, and your IP address is not used
  to guess the location. The result is stored rounded to about 1 km and named after the nearest town of the place
list on your computer. Choosing a city in the search turns
  Wi-Fi location off.

Like any web request, these services see your IP address. Their own privacy policies apply.

## Tests

```bash
tests/run.sh               # needs python3; some tests also use jq, lua and node
tests/run.sh --parallel    # every test class in a process of its own
```

The tests work in temporary folders with stand-ins for Omarchy's commands. They don't touch your desktop,
your settings or the network.

The Wayland part of the helper for single screens (`Wayland` and `load_protocol` in `share/ctm.py`) needs
`python-pywayland` and a running Hyprland, so no test runs it. With the package installed, check by hand: choose
**Stays neutral** for one screen and see it turn neutral while the others stay warm; plug that screen out and in
again; press `Super + Alt + N` and the `Super` + brightness keys; run `hyprctl hyprsunset temperature`; end the helper
(`pkill -f share/ctm.py`) and see it come back; choose **Follows schedule** again and see hyprsunset back
(`pgrep -x hyprsunset`); Quit leaves every screen neutral.

## Credits and license

Sunshift is released under the [MIT License](LICENSE).

It includes [Astral](https://github.com/sffjunkie/astral) 3.2 by Simon Kennedy for the sun calculations,
licensed under the Apache License 2.0 (`share/vendor/astral-3.2.dist-info/LICENSE`).
The place list is made from [GeoNames](https://www.geonames.org) data, licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (`share/places/SOURCE.json`; `tools/build_places.py`
rebuilds it). Online place search data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.
Wi-Fi location by [BeaconDB](https://beacondb.net). Online geocoding by [Open-Meteo](https://open-meteo.com).
The Wayland protocol `hyprland-ctm-control-v1` (`share/protocols/`) is from
[hyprland-protocols](https://github.com/hyprwm/hyprland-protocols), BSD 3-Clause License; the colour formula is the
one [hyprsunset](https://github.com/hyprwm/hyprsunset) uses (see `NOTICE`).
