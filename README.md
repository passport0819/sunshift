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
- **Dims below the screen's minimum**, with `Super` + the brightness keys.
- **Takes over Omarchy's night light** (`Super + Alt + N`, the menu entries) and covers every screen, also ones plugged in later.
- **Private and offline**: sun times and the place search run on your computer; nothing is sent unless you ask.

Each of these is explained under [In detail](#in-detail).

## Requirements

- Omarchy with the Quattro shell (the bar Sunshift plugs into)
- `hyprsunset` and `python3` (both part of Omarchy)
- `jq`, `systemctl`, `hyprctl` and Omarchy's `omarchy` and `omarchy-shell` commands (all part of Omarchy; `install.sh` stops if one is missing)
- NetworkManager, only for the optional Wi-Fi location (Omarchy's default)
- About 60 MB of disk space: 6.5 MB for the place list, and an index of it in `~/.cache/sunshift` (about 51 MB),
  built when you first open the location search (10 to 30 seconds, once for each version of the list: an update
  that ships the same list keeps it) and removed with Sunshift

Tested with Omarchy 4.5.0, Hyprland 0.57.1, hyprsunset 0.4.0 and Python 3.14. hyprsunset older than 0.4.0 works too,
but the first fade after a start begins from neutral instead of the colour the screen had.
`omarchy plugin add` and `omarchy plugin update` follow the `main` branch; for a fixed version, clone a release tag
(`git clone --branch v1.9.4 …`) and run `install.sh`.

## Install

There are two ways; both end in the same setup, and Sunshift takes the place of Omarchy's own night light on both.

### With `omarchy plugin add`

```bash
omarchy plugin add https://github.com/passport0819/sunshift.git --enable
```

This puts the icon and panel in the bar, right of the clock. A plugin alone cannot replace Omarchy's night light, because Sunshift also
needs a background service that keeps the schedule while the panel is closed, a setting that stops hyprsunset from
following a schedule of its own, and the shortcut and menu entries. So the panel first shows **Set up Sunshift**: the
button runs `install.sh` from the plugin's folder (`~/.config/omarchy/plugins/passport0819.sunshift/`), and its output goes to
`~/.local/state/sunshift/setup.log`.

`omarchy plugin update passport0819.sunshift` brings a new panel; it then asks once more for **Set up Sunshift** to bring the
service to the same version. Your settings stay. If Sunshift was installed with `install.sh` before, the panel offers
the same button to remove the older icon, so it is in the bar only once.

### With `install.sh`

```bash
git clone https://github.com/passport0819/sunshift.git
cd sunshift
./install.sh
```

Run it from your Omarchy desktop session. Then click the new icon left of the clock to choose your
location and schedule. Running `./install.sh` again updates Sunshift and keeps your settings. Log out and
in once, so that programs already open find Omarchy's night-light command in its new place.

What the installer does (on both ways):

| Where | What |
|---|---|
| `~/.local/share/sunshift/`, `~/.local/bin/sunshift` | The program |
| `~/.config/systemd/user/sunshift.service` | The background service, started now and at every login |
| `~/.config/systemd/user/hyprsunset.service.d/sunshift.conf` | hyprsunset starts neutral; Sunshift sets the temperature |
| `~/.config/hypr/hyprsunset.conf` | Replaced by a note, so hyprsunset's own schedule doesn't fight Sunshift. If you change it while Sunshift is installed, the next `install.sh` or Set up saves your version in the backup and puts the note back, so `uninstall.sh` brings back your newest version. `uninstall.sh` replaces the file only while the note is still there; a file you changed since stays, and the saved one is put next to it as `hyprsunset.conf.before-sunshift` (or that name with a suffix, if it is taken) |
| `~/.config/omarchy/plugins/sunshift.panel/` | The bar icon and panel, placed where the night-light indicator was (next to the indicators, left of the clock). After `omarchy plugin add` the panel is `plugins/passport0819.sunshift/` instead, and this folder is not made |
| Bar settings | Quattro's night-light indicator is hidden (`omarchy bar set`) |
| `~/.config/hypr/sunshift.lua` + one line in `hyprland.lua` | `Super + Alt + N` pauses and resumes Sunshift, `Super` + brightness keys change the Brightness slider (each left alone if you already use it); the brightness-up key also ends the dimming at full brightness, next to Omarchy's own binding; the folder in the next line comes first in the desktop's `PATH` |
| `~/.local/share/sunshift/omarchy-bin/omarchy-toggle-nightlight` | Omarchy's night-light command pauses and resumes Sunshift; `--status` reports Sunshift: `enabled` means Sunshift runs and is not paused, also by day when the screen is neutral (Omarchy's own command means "the screen is warm now") |
| `~/.config/omarchy/extensions/omarchy-menu.jsonc` | The menu's night-light entries pause and resume Sunshift |

Before the first install, a copy of `hyprsunset.conf`, the menu file, `hyprland.lua` and the bar's indicator list is saved in
`~/.local/state/sunshift/install-backup/`. `uninstall.sh` puts back the hyprsunset settings (unless you changed `hyprsunset.conf` since, see above) and the night-light indicator at its old place in the list, and takes
Sunshift's own rows and line out of the menu file and `hyprland.lua`, and then deletes the copy.

## Uninstall

```bash
~/.local/share/sunshift/uninstall.sh
```

(or `./uninstall.sh` in the cloned folder), in your desktop session: it removes nothing while the panel's Set up is
running or when systemd cannot confirm that Sunshift stopped. It also takes away the plugin folder of `omarchy plugin add`, unless you changed something in it: then the folder stays, off the bar.
`omarchy plugin remove passport0819.sunshift` alone removes only the icon and panel; the service keeps running until you run the
line above.

This stops Sunshift, removes it from the bar, gives the menu entries and the
night-light command back to Omarchy, frees `Super + Alt + N` and the `Super` + brightness keys, stops listening to
the brightness-up key, brings back the night-light indicator and puts back the saved `hyprsunset.conf` (as described in the table above). Your Sunshift settings stay
in `~/.config/sunshift/` for a later install; `./uninstall.sh --purge` removes them too. Sunshift's state in
`~/.local/state/sunshift/` (a running pause or hold, online searches, calendars) is removed either way. While an online search is still
running after 30 seconds, `uninstall.sh` removes nothing and says so; run it again once the search has ended.

## Using it

Click the icon in the bar to open the panel. The icon shows the time of day: sun, sunset, moon or
sunrise, a pause sign while paused, a light bulb during a profile or a held colour and a power sign after you quit Sunshift. Right-click the icon to
pause or resume, or to start Sunshift again after quitting it.

From a terminal or a key binding:

```bash
sunshift                  # open the panel
sunshift toggle           # pause for an hour, or resume
sunshift pause --minutes 30
sunshift pause --minutes 0   # until you resume
sunshift resume
sunshift evening          # pause until the next sunset
sunshift tomorrow         # pause until tomorrow's sunset
sunshift extend --minutes 5
sunshift brightness down  # 5 % darker (Super + brightness down); up for brighter
sunshift profile reading  # also movie, candlelight, late-night; until the morning
sunshift profile off      # back to your schedule
sunshift hold 3500 --minutes 60    # hold 3500 K for an hour; --minutes 0 until you let go
sunshift hold 3500 --until evening # or tomorrow: until that evening starts
sunshift hold extend --minutes 5   # a held colour lasts longer
sunshift hold colour 3000          # another colour, same end
sunshift hold off                  # back to your schedule
sunshift status           # current temperature and pause state as JSON
sunshift quit             # turn Sunshift off until you start it or log in again
sunshift start            # turn it back on
```

Settings live in `~/.config/sunshift/config.json`; the panel is the easiest way to change them.

The apps that pause Sunshift and the full-screen pause can also be set from a terminal:

```bash
hyprctl activewindow -j | jq -r .class                    # the class of the window in front
sunshift set '{"pause_apps": ["org.kde.krita", "mpv"]}'   # an empty list turns it off
sunshift app add                                          # adds the app in front, as the panel does
sunshift app remove mpv                                   # takes one app off the list
sunshift app list                                         # prints the apps that pause Sunshift
sunshift set '{"pause_fullscreen": true}'                 # true colours while a window fills the screen
sunshift set '{"twilight": true}'                         # with sun times: fade through dawn and dusk
sunshift set '{"hints": false}'                           # as "Hide hints": no grey notes, except what is sent while you
                                                          # search for a place or Wi-Fi location is on
sunshift locate 'Springfield, Illinois'                   # search the place list on this computer only
sunshift locate --online Bern                             # also ask the network, as "Search online" does
sunshift locate --online --no-osm Bern                    # the same, but never OpenStreetMap, whatever its switch says
sunshift set '{"osm_search": true}'                       # online searches also ask OpenStreetMap
sunshift locate --forget                                  # remove the saved online searches
```

Sunshift then compares the class of the window in front with your list, on your computer. Window titles
are dropped as soon as Hyprland hands them over, never stored or sent.

## In detail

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
- **Darker than the screen allows, if you like.** "Brightness" darkens the screen below its own minimum,
  day and night. `Super` + the brightness keys change it in 5 % steps; turning a laptop's own screen up past half
  brightness, or pressing the brightness-up key when it is already at full, sets it back to 100 % at once
  (external monitors do not). `Super` + brightness down during a timed pause ends the pause and dims; during a
  pause for an app it only moves the slider. After "Quit Sunshift" the keys do nothing. While dimmed, the bar
  icon's tooltip says how bright the screen is. Off (100 %) by default.
- **Every screen, also ones you plug in later.** When a monitor or TV is connected, Sunshift binds all
  screens again, so a newly plugged-in screen follows the schedule instead of keeping an old color.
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
  search ("Online search also asks OpenStreetMap", or `sunshift set '{"osm_search": true}'`); it then also gets the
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

## Credits and license

Sunshift is released under the [MIT License](LICENSE).

It includes [Astral](https://github.com/sffjunkie/astral) 3.2 by Simon Kennedy for the sun calculations,
licensed under the Apache License 2.0 (`share/vendor/astral-3.2.dist-info/LICENSE`).
The place list is made from [GeoNames](https://www.geonames.org) data, licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (`share/places/SOURCE.json`; `tools/build_places.py`
rebuilds it). Online place search data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.
Wi-Fi location by [BeaconDB](https://beacondb.net). Online geocoding by [Open-Meteo](https://open-meteo.com).
