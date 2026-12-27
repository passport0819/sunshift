# Sunshift in detail

Everything the [README](../README.md) leaves out: what Sunshift needs, how it runs inside the bar, each feature, the
full list of commands, the optional extras, privacy in full and the known limits.

## Requirements

- Omarchy with the Quattro shell (the bar Sunshift plugs into), in a version whose bar runs a plugin's service and
  hands its own night light over to a plugin; tested with Omarchy 4.5 (no older version was tried, so none is
  ruled out or promised)
- `hyprsunset` and `python3` (both part of Omarchy)
- `hyprctl` and Omarchy's `omarchy`, `omarchy-shell` and `uwsm-app` commands (all part of Omarchy)
- NetworkManager, only for the optional Wi-Fi location (Omarchy's default)
- `python-pywayland`, only to keep single screens neutral (see [Single screens](#single-screens)); without it every
  screen follows the schedule, as with Omarchy's own night light
- About 60 MB of disk space: 7 MB for the place list, and an index of it in `~/.cache/sunshift` (about 51 MB). It is
  built in a few seconds (7 on the test laptop) the first time the panel needs it: when you open the panel before a
  place is chosen, or when you open the location search. Once for each version of the list: an update that ships the
  same list keeps it

`omarchy plugin add` and `omarchy plugin update` follow the `main` branch.

## Tested with

Sunshift 2.0 was tested on 12 December 2026 on one laptop with one screen, with:

- Omarchy 4.5.0
- Hyprland 0.57.1
- hyprsunset 0.4.0
- Python 3.14

Sunshift 2.4 differs from 2.3 in the panel's one slider for pause and hold and in that only one of the two runs at a
time. The panel and the daemon ran in a private Wayland session without a screen on 24 December 2026, by keyboard in
English and German and by mouse in English.

Sunshift 2.3 differs from 2.2 in the panel, where Pause and Hold share their lengths, and in how the daemon's code is
divided. The panel and the daemon ran in a private Wayland session without a screen on 24 December 2026, in English and
German: the switch by click and by keyboard, a colour held, a pause over it, and both ended. The colours and the
laptop's brightness were checked on a laptop the same day. What follows was run with 2.0 and 2.2.

Single screens were tested then only in their logic, with a stand-in for the screens. On 22 December 2026 the Wayland
part that needs `python-pywayland` (0.4.19) ran against a real Hyprland 0.57.2 in a window of its own, with virtual
screens: one warm and one neutral, changed over, a third plugged in and out, a second program refused, and the end of
Hyprland. What was checked is the colour sent for each screen. No second physical screen was used.

A Sunshift 2.2 development build ran on one physical display. The panel and colour changes were checked by eye.
In a separate test, the installed Omarchy removal command ran against a temporary installation in a private Wayland
session with a small Quickshell bar. The service started its helper, which removed the optional keys and restored
the icon. The test used stand-ins for desktop services.

On 27 December 2026 Sunshift 2.4.0 was removed from a full everyday desktop with `omarchy plugin remove` while it held
2300 K. The keys and their line were gone and Omarchy's night-light icon was back within 3 seconds, the screen was neutral
after 16 (it waits 15 seconds for a bar that only restarts), and Hyprland reported no error. Installed again, the settings
were as before. Omarchy's own night light still counted as switched on afterwards. 2.4.1 corrects that: removed the
same way on the same day, Omarchy's script and its icon in the bar both said off.

Two development builds of 2.2 ran on the same laptop on 22 December 2026 with Hyprland 0.57.2, and the colour was read
from the graphics driver. After three suspends to memory (44, 18 and 8 seconds) the first reading of the lit screen,
0.7 seconds after the wake, was right: neutral by day, 2300 K at 60 % in Candlelight, neutral in a pause. A pause of a minute
ended within 0.1 seconds of its time, a restart of the bar kept the colour, and one that found no filter brought it
back in 10 seconds. A pause that ends during a suspend and hibernation were not tested on a real computer.

See also `tests/test_removal.py` for the individual steps and [Tests](#tests) for the automated checks.

## How it runs

Sunshift is a plugin of the bar and nothing else: no installer, no background service of the system, no command in
your home folder, and no change to hyprsunset's settings. Hyprland's settings change only if you add the optional
`Super` + brightness keys: a file of their own and one line in `hyprland.lua`.

| What | How |
|---|---|
| The schedule | The bar runs Sunshift's program from the plugin's folder (`~/.config/omarchy/plugins/passport0819.sunshift/`) for as long as the plugin is on, and starts it again should it ever end by accident (after 1, 2, 4 … seconds, a minute at most). After such an end the panel names the error for some seconds and then says NOT RUNNING; it does not say "Off", which only Quit does |
| Omarchy's night light | The bar hands it over to Sunshift while the plugin is on; see [Omarchy's night light](#omarchys-night-light) |
| hyprsunset | Sunshift starts it if it does not run (every 10 seconds for a minute, then once a minute, and the panel says that it is not running; one that is not installed is not started, and the panel says how to install it), and leaves `~/.config/hypr/hyprsunset.conf` alone. Should that file set a colour at a time of its own (Omarchy's sets neutral at 07:00), Sunshift sets its colour again within seconds |
| `Super` + brightness keys | Optional, see [Super + brightness keys](#super--brightness-keys) |
| Omarchy's night-light icon in the bar | Stays unless you hide it, see [Omarchy's night-light icon](#omarchys-night-light-icon) |
| Your settings | `~/.config/sunshift/config.json` |
| What Sunshift remembers | `~/.local/state/sunshift/` (a running pause or hold, online searches, calendars, the place of Omarchy's night-light icon while it is out of the bar) and `~/.cache/sunshift/` (the index of the place list) |

Sunshift sleeps until something is due (the next step of a fade, the end of a pause, the next morning or evening) and
wakes at once for a click, a key, a screen plugged in or a resume from suspend. After a resume it sets the colour at
once and again 2, 5, 15 and 30 seconds later, also when the schedule has not changed: a screen may come back later than
the computer and without its filter. It also sets its colour every 5
minutes, so a colour set by another program without telling Sunshift is put right within 5 minutes.

After `omarchy plugin update passport0819.sunshift` the background process notices the new version on disk and the
bar starts it again from there within seconds, keeping the colour on the screen. With screens of their own (see
[Single screens](#single-screens)) the update ends the helper that sets them apart, and every screen shows neutral
for those seconds, until the new version has started it again and sent the colours anew. The panel is new only after a
restart of the bar (`omarchy restart shell`); until then `omarchy-shell passport0819.sunshift version` names both
versions. The new version is noticed by its number in `share/VERSION`: an update that keeps the number (between
releases, from the main branch) reaches the schedule only after a restart of the bar.

## Omarchy's night light

Sunshift's manifest says that it takes the place of Omarchy's own night light (`"clonedFrom": "omarchy.nightlight"`),
so while the plugin is on, the bar switches Omarchy's night light off and hands its commands to Sunshift:

- `Super + Alt + N` and the menu's night-light entries pause Sunshift for an hour, or resume it; after Quit they start
  it again. While a listed app or a full-screen window pauses Sunshift, they start no pause of their own. They run
  Omarchy's own `omarchy-toggle-nightlight`, which sets Omarchy's colour and then tells the bar; so the screen may
  show Omarchy's colour for a moment before Sunshift's.
- `omarchy-shell nightlight status`, `toggle`, `enable` and `disable` are answered by Sunshift. `enabled` means
  Sunshift runs and is not paused, also by day when the screen is neutral.
- The bar's night-light indicator stays in its quiet form, because Sunshift's own icon already shows the state;
  clicking it still pauses and resumes. A button in the panel's settings takes it out of the bar, see
  [Omarchy's night-light icon](#omarchys-night-light-icon).
- Omarchy's toggle script, its menu file and `hyprland.lua` are not changed. When you remove the plugin, the bar gives
  the night light back to Omarchy.

If the panel says that Omarchy's own night light still answers the key, **Let Sunshift take over** gives the key to
Sunshift. This can also come on a first install, without Sunshift 1.9. It runs `migration/take-over.sh`, which only
enables the plugin once more and changes no file; from a terminal the same is
`omarchy plugin enable passport0819.sunshift`.

## In detail

- **Fixed times or sun times.** Pick "Day starts" / "Evening starts" yourself, or let Sunshift follow
  sunrise and sunset, with optional offsets in 30-minute steps.
- **Smooth transitions.** The color temperature fades over a period you choose (5 to 180 minutes)
  instead of switching at once. With sun times you can instead **fade through twilight**: the evening fades from
  sunset until civil dusk ends (the sun 6° below the horizon), the morning from the start of civil dawn until
  sunrise, so the fade is longer in summer and further north. Offsets move both ends. On days without civil twilight
  (white nights in the far north) the minutes you chose apply. The Fade slider then says how long today's evening
  fade lasts.
- **A bedtime, if you like.** Off by default. Under **Bedtime** in the panel's settings, switch it on and set a time
  (15-minute steps), a late colour and a late brightness: from that time the screen fades over 30 minutes (a fixed
  half hour, whatever Fade says) to the late colour, warmer still than the evening's, and to the late brightness, and
  keeps them until the morning fade, which fades from them back to the day. The bedtime is a time on the clock also
  with sun times (the place's clock, as the other times in the panel). One after midnight belongs to the night
  before; one that comes before the evening has fully begun leads the evening's fade to the late colour, and one
  between the morning and the evening starts the late stage with the evening. The late colour is never cooler than
  the evening colour: set cooler, or with the evening colour moved below it, the evening colour counts. Of Brightness
  and the late brightness the darker one counts (100 % leaves Brightness alone), and the late brightness fades in with
  the late colour. Set Brightness during the late stage (the slider or the `Super` + brightness keys; turning a
  laptop's own screen up past half, or the brightness-up key at full, sets it to 100 %) and it counts alone through
  the rest of the night and its morning fade, brighter too, also
  when you choose the value the slider already shows, until you switch the late stage, move the bedtime or choose a
  new late brightness. A pause, a pause for an app, a profile, a
  held colour and a preview win over the late stage as over the rest of the schedule (the Brightness slider's header
  then says what the screen shows and why, for example "now 60 % · bedtime" or "now 100 % · paused"), and "until the evening" means
  the evening's start as before. Today's curve in the panel shows the late stage, the bar icon's tooltip says
  "bedtime" and the panel's state line "Bedtime · until the morning" while it rules the screen. The first `Super` +
  brightness key of the late stage starts from your Brightness slider when that lies on the key's side, as during a
  profile: brightness up from the brighter of slider and screen, brightness down from the darker. For example, with a
  late brightness of 60 % and the slider at 100 %, brightness up gives 100 % at once and brightness down 55 %.
  Under a held colour or a profile without its own brightness the screen shows the slider's brightness, so the keys
  step from that.
- **Pause when you need true colors.** With the slider in the panel at its right end, where it stands when the panel
  opens, pause for 15 minutes, an hour or three hours, until this evening, until tomorrow evening (the evening starts
  as your schedule says, at fixed times as well), or until you resume. A running pause can be extended by 5 minutes or an hour.
  Pausing sets every connected screen back to neutral, external monitors and TVs included.
  A pause file (`~/.local/state/sunshift/pause.json`) changed by hand to an end no clock can show is ignored and
  named in the panel, like a damaged profile file: the schedule goes on, and a new pause or
  `omarchy-shell passport0819.sunshift resume` replaces the file.
  A damaged `profile.json` is treated the same way: choosing a profile or a held colour replaces it, and the damaged
  file is kept beside it as `profile.json.broken-<date>-<time>` in `~/.local/state/sunshift/` (a counter is added if
  that name is taken; an older copy is never replaced; on a file system without hard links the copy is made by writing a new file under a free name, which
  never replaces a file that is already there).
- **Pause for certain apps.** List apps that need true colors (photo editing, films), and the filter
  steps aside while one of them is in front. In the panel, "Add the app in front" adds the app you used last
  before opening it, and each app has its own Remove. Sunshift compares the class of the window in front with your
  list, on your computer.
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
  it (for example from Candlelight's 60 % with the slider at 90 % to 95 %, at most 100 %). Otherwise `Super` + the
  brightness keys step 5 % from what the screen shows, so brighter is always brighter and darker always darker. The
  bar icon shows a light bulb and the tooltip names the profile while one is in use. Moving the morning time while a
  profile runs moves its end, too. With fixed times the morning is the one on your computer's clock: when its time
  zone changes while Sunshift runs (a trip), the profile ends at the morning of the new clock, on the day it was
  chosen for, or at once if that has passed there. A colour held until the evening follows the new clock the same way.
- **Hold a colour of your own.** Move the same slider to the left (1000 to 6400 K; its right end is the pause)
  and choose how long to keep it, with the same choices as a pause: 15 minutes, an hour,
  three hours, until this evening, until tomorrow evening, or until you let go. It holds day and night. While it
  runs, +5 min and +1 hour make it last longer, moving the slider changes the colour but not the end, and **Let go**
  goes back to your schedule, gliding there over about a minute. Moved to the right end, the
  hold becomes a pause with the same end, and a pause becomes a hold when you move the slider to the left. Only one of
  the two runs at a time: a new pause ends the hold, a new hold ends a pause. Choosing a profile ends the hold, and a hold ends
  the profile. Brightness stays with its slider. A new colour for a running hold (the slider let go, the wheel over
  the bar icon by day, `holdColour`) shows at once; a new hold fades in within seconds. The bar icon shows a light bulb and its tooltip says "Hold" while a
  colour is held; a timed hold counts down in the panel like a pause.
- **See a colour before the evening.** Moving the Evening slider, the Hold slider or the late colour slider under
  Bedtime shows its colour on the screen at once, also by day, until 10 seconds after the slider last moved; then the screen goes back to what the schedule
  says. The wheel over the bar icon does the same for the evening colour from the evening on. A preview shows over a pause, a profile or
  a held colour. Pausing, resuming, making a pause longer (+5 min, +1 hour), choosing a profile, holding or letting
  go of a colour, the night-light key and Quit end it at once, as does a restart of the bar; so does `Super` +
  brightness down during a timed pause, which ends the pause. Saving a setting does not, nor do the brightness keys
  at other times. Notches of the wheel that had not run yet when any of these comes (except the night-light key, which only
  leaves out their preview), or a `Super` + brightness key, are dropped, and the number beside the icon shows the evening colour that was saved; a notch already on its way is
  still saved, without its preview.
- **Darker than the screen allows, if you like.** "Brightness" darkens the screen below its own minimum,
  day and night. `Super` + the brightness keys (if you add them) change it in 5 % steps; turning a laptop's own
  screen up past half brightness, or pressing the brightness-up key when it is already at full, sets it back to
  100 % at once (external monitors do not). A screen that got darker and comes back to where it stood within half an
  hour, or later in one go, was not turned up: an idle dimmer or a light sensor did that, and the slider stays. `Super` + brightness down during a timed pause ends the pause and dims;
  during a pause for an app it only moves the slider. After "Quit Sunshift" the keys do nothing. While dimmed, the
  bar icon's tooltip says how bright the screen is. Off (100 %) by default.
- **The laptop's own brightness at 1 % while dimmed, if you like.** On a laptop, **Laptop screen at 1 % while dimmed** in
  the settings takes the screen's own brightness to 1 % once a quick profile or the bedtime dims, and puts it back where
  it stood when that dimming ends: with the profile, in the morning, for a pause, or when Sunshift is quit or switched
  off (then after about 15 seconds). It does not follow the Brightness slider, which is yours. Change the laptop's
  brightness meanwhile and yours stays, also afterwards, until the next dimming begins; above half it ends the dimming,
  as always. Make the screen darker still with `Super` + brightness or the slider, and it stays at 1 % until that profile
  or the night ends; brighter brings the laptop's own brightness back. It stays as it is while the laptop's screen is
  set to stay neutral. It is off until you switch it on, as some screens are very dark at 1 %: the brightness-up key
  helps then. Sunshift does not go to 0 %, where many screens are black. It uses `brightnessctl`, which Omarchy brings
  along, and leaves external monitors alone.
- **Every screen, also ones you plug in later.** When a monitor or TV is connected, Sunshift sets the colour of all
  screens again, so a newly plugged-in screen follows the schedule instead of keeping an old color.
- **Quit with one click.** "Quit Sunshift" in the panel turns the filter off on every screen until you
  start it again (panel, right-click on the icon, `Super + Alt + N` or `omarchy-shell passport0819.sunshift start`)
  or log in next time, also across a restart of the bar. Its tooltip and the note right under the button say so.
  The `quit` command waits up to 24 seconds for the screens to be reset; should that take longer (a hyprsunset that
  hangs), it says that Sunshift stays on, and the bar starts Sunshift again.
  After Quit, and when Sunshift has stopped unexpectedly (the PAUSE header then says NOT RUNNING), the panel hides
  pause, profiles and hold, which only a running Sunshift carries out, and offers **Start Sunshift** instead.
- **Today at a glance.** The panel draws today's temperature curve in 5-minute steps and marks the current time;
  during a pause, a profile or a held colour a ring shows where the screen really is. High on the curve is daylight,
  low is warm, as its two captions at the left say; "now" stands at the dot where there is room. Hovering over the
  big Kelvin number says that lower Kelvin is warmer light.
  **The curve is also a preview of the day** (since 2.2): the pointer over it marks a time with its clock and
  colour; held and dragged along it, the screen shows the colour of each time for a moment, 10 seconds after the
  last move, as the colour sliders do. With the keyboard the cursor stops on the curve: Left and Right walk the day
  by a quarter of an hour, Shift + Left or Right by an hour, Enter shows the time under the cursor (at first now).
  Only the colour is previewed, not the brightness; while Sunshift is not running, the curve says so instead. Schedule, colours and location,
  set once and rarely changed, are behind **Show settings** at the bottom of the panel, beside Quit, so pause,
  profiles, hold, apps and Quit fit on a small screen.
- **Location without tracking.** On first start Sunshift suggests the place you set for Omarchy's weather,
  or else the main city of your time zone, worked out on your computer. Until a place is chosen, a line right under
  the curve says "No place yet: the screen is warm from 20:00 to 07:00. Choose your place for sun times." (with your
  fixed times), with **Use** and the suggested place's name and **Search**, which opens the search at the bottom of
  the panel and scrolls to it. **Keep fixed times** folds the box for good (the setting `place_later`): fixed times need no place, the
  settings stay folded, and a place can still be chosen under **Show settings**. **Sun times** without a place still asks for one and
  switches nothing on. **Use** shows "…" until the place list on this computer is prepared and the
  suggestion read again with the place's own time zone. If the place list cannot be prepared, **Use** stays off and
  the panel says to search for your place instead; the button beside "No location chosen" says **Choose**. You can search for a town or postal code
  instead, in any country and in the local or your own language (München, Munich, Мюнхен), from a place list that
  comes with Sunshift: suggestions appear as you type, pick one with the arrow keys and Enter. Add a region or
  country after a comma when a name is common ("Springfield, Illinois"). Or turn on Wi-Fi location (off by default).
  Once the first place is chosen, the settings stay open at SCHEDULE, so its sun times can be checked, and the
  message says "Location saved · sun times on · evening from 17:12" (today's evening start). A later change of place
  leaves the settings as they were.
  See [Privacy](#privacy). Sun times follow the place's own clock: on a trip with the laptop still on home time, the
  panel says how far the two clocks are apart.
- **Runs offline.** Sunrise and sunset are calculated on your computer for this year and the next, and places are
  found in the place list on your computer.

## Using the panel

Click the icon in the bar to open the panel. The icon shows the time of day: sun, sunset, moon or sunrise, a pause
sign while paused, a light bulb during a profile or a held colour, a warning sign when something went wrong, and a
power sign after you quit Sunshift. Right-click the icon to pause for an hour or resume, or to start Sunshift again
after quitting it. While a listed app or a full-screen window pauses Sunshift, the right click starts no pause of
its own: that pause ends when the app leaves the front. While Sunshift is not running and this bar cannot start it (an update from 1.9 that is not
finished), the right click opens the panel instead.

Turn the mouse wheel over the icon to make the screen warmer (up) or cooler (down) by 100 K a notch, without opening
the panel; while the wheel turns, the new value stands beside the icon, and the tooltip names it too. A touchpad's
small movements add up to whole notches. What the wheel changes depends on the time of day:

- **By day** (the morning fade is over, the evening has not begun, and no pause, pause for an app or profile rules the
  screen), it holds a colour, as **Hold** does with **Until this evening**: the first notch up holds the colour 100 K
  below the day colour, at once and until the evening starts; then the schedule goes on as after any hold. While a
  colour is held (by the wheel or in the panel), the wheel changes that colour and leaves its end as it is. Turned
  back to the day colour, or cooler, the hold ends at once.
- **From the evening fade on** (the evening, the night and the morning fade), and during a pause, a pause for an app or
  a profile, it changes the evening colour, within the slider's range and never cooler than the day, and the screen
  shows the new colour at once for 10 seconds (see the preview above). Once the late stage has begun and the schedule
  rules the screen, those 10 seconds show what the schedule gives with the new evening colour (the late colour, or
  the colour on the way to it), so a notch up never shows a cooler screen; the number beside the icon is still the
  evening colour.
- **After Quit** it only saves the evening colour.

The panel works with the keyboard alone, with the keys of Omarchy's own panels. The first key shows a cursor (the
same highlight as in the stock panels; a chosen button, such as **On** or a profile, is shaded with a bold label,
as in Omarchy's own panels, so it stays recognisable under the cursor); then:

| Key | What it does |
|---|---|
| `Tab`, `Shift + Tab` | the next or previous control, one by one; past the last one, on to the next panel of the bar |
| Arrow keys or `h` `j` `k` `l` | up and down between rows, left and right along a row |
| `Left`, `Right` on a slider | move it one step, with `Shift` five steps; saved once you stop pressing (the Evening, Hold and late colour sliders show their colour as they move) |
| `Enter` or `Space` | press the button, or choose the place under the cursor |
| `Home`, `End` | the first or last control |
| `Delete` or `x` | on an app's **Remove**: take the app off the list |
| `Esc` | close the location search, then the panel |

In the location search, typing goes into the field; `Up` and `Down` pick a result, `Enter` takes it, `Tab` goes on to
the buttons. Scripts can press the keys too, for checks without a screenshot: `omarchy-shell sunshift key tab` (also
`shift+tab`, `down`, `up`, `left`, `right`, `shift+left`, `shift+right`, `home`, `end`, `enter`, `delete`, `esc`)
answers with the name of the control under the cursor.

## Commands

From a terminal or a key binding, through the bar:

```bash
omarchy-shell passport0819.sunshift open            # open the panel
omarchy-shell passport0819.sunshift toggle          # pause for an hour, or resume
omarchy-shell passport0819.sunshift pause 30        # pause for 30 minutes; 0: until you resume
omarchy-shell passport0819.sunshift resume
omarchy-shell passport0819.sunshift evening         # pause until the evening starts
omarchy-shell passport0819.sunshift tomorrow        # pause until tomorrow evening
omarchy-shell passport0819.sunshift extend 5        # a pause lasts 5 minutes longer
omarchy-shell passport0819.sunshift brightness down # 5 % darker; up for brighter
omarchy-shell passport0819.sunshift profile reading # also movie, candlelight, late-night; until the morning
omarchy-shell passport0819.sunshift profile off     # back to your schedule
omarchy-shell passport0819.sunshift hold 3500 60        # hold 3500 K for an hour; 0: until you let go
omarchy-shell passport0819.sunshift hold 3500 evening   # or tomorrow: until that evening starts
omarchy-shell passport0819.sunshift holdExtend 5        # a held colour lasts longer
omarchy-shell passport0819.sunshift holdColour 3000     # another colour, same end; a pause becomes a hold
omarchy-shell passport0819.sunshift holdOff             # back to your schedule
omarchy-shell passport0819.sunshift preview 3000        # show 3000 K for 10 seconds, then the schedule again; off ends it
omarchy-shell passport0819.sunshift warmer              # 100 K warmer, as the wheel up over the icon: by day a held
                                                        # colour, from the evening on the evening colour
omarchy-shell passport0819.sunshift cooler              # 100 K cooler, the same way
omarchy-shell passport0819.sunshift status          # current temperature and pause state as JSON
omarchy-shell passport0819.sunshift quit            # turn Sunshift off until you start it or log in again
omarchy-shell passport0819.sunshift start           # turn it back on
omarchy-shell passport0819.sunshift keys add        # the Super + brightness keys; also remove, status
omarchy-shell passport0819.sunshift indicator hide  # Omarchy's night-light icon out of the bar; also show, status
omarchy-shell passport0819.sunshift version
```

Each command has a fixed number of words after its name, which is how the bar finds it; so `sunshift pause
--minutes 30` of 1.9 is `pause 30` now, and `hold extend` is `holdExtend`. A command answers `ok` as soon as the bar
has passed it on, or says how it is used. What it did, or why it failed, is in the answer of

```bash
omarchy-shell passport0819.sunshift result          # the last command's answer as JSON
```

Omarchy's own night-light commands work too: `omarchy-shell nightlight toggle`, `enable`, `disable` and `status`.

Settings live in `~/.config/sunshift/config.json`; the panel is the easiest way to change them. The apps that pause
Sunshift, the full-screen pause and the other settings can also be set from a terminal:

```bash
hyprctl activewindow -j | jq -r .class                                       # the class of the window in front
omarchy-shell passport0819.sunshift set '{"pause_apps": ["org.kde.krita", "mpv"]}'   # an empty list turns it off
omarchy-shell passport0819.sunshift appAdd                                   # adds the app in front, as the panel does
omarchy-shell passport0819.sunshift appRemove mpv                            # takes one app off the list
omarchy-shell passport0819.sunshift appList                                  # the apps that pause Sunshift (see result)
omarchy-shell passport0819.sunshift set '{"pause_fullscreen": true}'         # true colours while a window fills the screen
omarchy-shell passport0819.sunshift set '{"twilight": true}'                 # with sun times: fade through dawn and dusk
omarchy-shell passport0819.sunshift set '{"bedtime": true, "bedtime_start": "23:30"}'   # the late stage from 23:30
omarchy-shell passport0819.sunshift set '{"laptop_low": true}'  # the laptop's own brightness at 1 % while a profile or the bedtime dims
omarchy-shell passport0819.sunshift set '{"bedtime_night": 2500, "bedtime_brightness": 70}'  # its colour (1000-6500 K)
                                                                             # and brightness (40-100 %)
omarchy-shell passport0819.sunshift set '{"hints": false}'                   # as "Hide hints": no grey notes, except what is sent
                                                                             # while you search for a place or Wi-Fi location is on
omarchy-shell passport0819.sunshift locate 'Springfield, Illinois'           # search the place list on this computer only
omarchy-shell passport0819.sunshift locateOnline Bern                        # also ask the network, as "Search online" does
omarchy-shell passport0819.sunshift set '{"osm_search": true}'               # online searches also ask OpenStreetMap
omarchy-shell passport0819.sunshift forgetSearches                           # remove the saved online searches
omarchy-shell passport0819.sunshift repairSettings                          # set a damaged settings file aside, start with defaults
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

Text typed as an argument of a command in a terminal, such as the place after `locate` or the settings after `set`, is
visible to other accounts on this computer while the command runs, because every account can read the list of
processes. This also goes for the `omarchy-shell passport0819.sunshift` commands. The panel does not do this: it hands
places, app names and the settings it saves with `set` to the program over standard input. Only plain values such as a
colour, a number of minutes, a profile or a screen's connector name (`DP-1`) are still arguments. You can do the same with `--stdin`, which `set`,
`locate` and `app remove` accept (at most 64 KiB, and the input has to end within 10 seconds):

```bash
sunshift locate --stdin < place.txt
```

## Super + brightness keys

Sunshift can dim the picture below the screen's own minimum. To do that from the keyboard, open the panel's settings
and click **Add Super + brightness keys** (or run `omarchy-shell passport0819.sunshift keys add`). This is the one
thing Sunshift writes into Hyprland's settings, and only on that click: the file `~/.config/hypr/sunshift_keys.lua`
and one line in `~/.config/hypr/hyprland.lua` that loads it. Keys you already use for something else are left alone.
**Remove Super + brightness keys** takes both out again.

Lines of your own that you add to `sunshift_keys.lua` stay: **Remove** then takes out only Sunshift's three
shortcuts and keeps the file and the line that loads it for yours. A link in its place is yours too and is never
replaced or deleted, but **Remove**, and removing Sunshift, take out the line Sunshift wrote in `hyprland.lua` that loads it.
A plain `require("hypr.sunshift_keys")` of your own for such a file stays, so load it with that if you need it.

Removing Sunshift takes the keys out too, as long as Sunshift is switched on then (see [Removing](#removing)).
If you removed it while it was switched off, without removing the keys first, they stay, do nothing and show no
error. To take them out by hand, first the line that loads the file (only that line as Sunshift wrote it, with or
without its comment; not a commented-out line, a similarly named module, or a line you joined another statement to. If
you rewrote it as a plain `require`, delete it yourself before the file):

```bash
sed -i --follow-symlinks '/^[[:space:]]*pcall(require, "hypr\.sunshift_keys")[[:space:]]*;\{0,1\}[[:space:]]*\(--.*\)\{0,1\}$/d' ~/.config/hypr/hyprland.lua
```

`--follow-symlinks` keeps a `hyprland.lua` that is a link (into a folder of dotfiles, say) a link and changes the file
it points to; without it, `sed` would put a new file in the link's place.

Then open `~/.config/hypr/sunshift_keys.lua`: if it holds nothing of yours below Sunshift's lines, delete it; if it
does, keep it and load it again from `hyprland.lua` with a line of your own.

## Omarchy's night-light icon

Sunshift's icon in the bar shows the night light, so Omarchy's own night-light icon among the bar's indicators says
the same again. Sunshift leaves the bar as it is unless you ask: **Hide Omarchy's night-light icon** in the panel's
settings (or `omarchy-shell passport0819.sunshift indicator hide`) takes `NightLight` out of the indicators' list in
`~/.config/omarchy/shell.json`, through Omarchy's own `omarchy bar set omarchy.indicators items … --json`, and
remembers the entry (with its own settings, if it had any) and its place in `~/.local/state/sunshift/indicator.json`.
**Show Omarchy's night-light icon** puts it back at that place and forgets it. With nothing remembered (you took the
icon out by hand), it goes right after the last indicator in your list that comes before it in Omarchy's own order,
or first if there is none. The button is offered only when the bar has indicators, and the icon is never added twice.
When it is the only indicator in your bar it stays, because Omarchy reads an empty list as all of its indicators.
Put the icon back in Omarchy's own settings, and Sunshift forgets that it hid it, the next time the panel is opened or
the bar starts Sunshift (not within 10 minutes of the hide, which may still be under way). If the bar does not confirm
a change in time, Sunshift says that the bar may still make it, and keeps the entry remembered until then.

## Single screens

hyprsunset gives every screen the same colour. With the package `python-pywayland` installed
(`sudo pacman -S python-pywayland`), **Screens** in the panel's settings lists the connected screens, each with
**Follows schedule** or **Stays neutral**: a monitor for photo work stays true while the laptop's screen warms. A
neutral screen gets neither colour nor dimming. The choice is kept by the screen's name (`DP-1`, `HDMI-A-1`), so a
monitor plugged in again keeps it, and a neutral screen that is not connected is listed too. From a terminal:
`screens` and `screen <name> follow|neutral` (see [Commands](#commands)); the setting is `neutral_screens`.

Each screen in the list also names the colour it gets right now, from what the service sent last: a screen that follows
shows the colour in Kelvin (`3800 K now`; 6500 K while Sunshift is off), one that is held neutral shows **Neutral · left
out**. A screen chosen to stay neutral that the helper does not hold yet shows **not neutral yet** with the colour it gets
meanwhile; one the helper failed to hold shows **Not neutral, gets 3800 K** in bold, and the line below the list says
why. In `screens` each entry carries the same as `state` (`follows`, `neutral`, `waiting`, `failed`, `away` for a neutral
screen that is not connected) and `kelvin` (empty where no colour applies or nothing was sent yet).

While at least one screen stays neutral, Sunshift's own helper (`share/ctm.py`) takes hyprsunset's place: it takes
over hyprsunset's colour, ends your hyprsunset (only your own), sets each screen through Hyprland's protocol
`hyprland-ctm-control-v1` with hyprsunset's colour formula, and answers hyprsunset's socket, so `hyprctl
hyprsunset`, `Super + Alt + N` and the brightness keys work as before. When no screen stays neutral any more while Sunshift runs, or when you quit
Sunshift, the helper ends and hyprsunset is started again; not when you switch the plugin off or remove it (see
[Removing](#removing)). Should the helper end by accident, Sunshift starts it again; after three failures within ten
minutes, or at once when another program holds the screens' colours, every screen follows the schedule through
hyprsunset and the panel says why. After three failures it also says how to try again: click the button of the
screen that is to stay neutral, wait until its text changes, then click it again (two clicks faster than the panel
redraws both switch the screen off). Across a reload of the bar's settings the helper stays and keeps the colours:
once its process is gone it waits, and the next one takes it over; when none comes within 20 seconds, it ends
and the screens go neutral. Without `python-pywayland` the panel says which package to install, and nothing changes.

A list in `neutral_screens` that Sunshift cannot read (edited by hand: an entry that is no screen name, more than 16
entries, a damaged file) is taken as a whole or not at all: the last choice that could be read stays, the panel
names the error, and the repaired list counts at once. An empty list, or a settings file that was removed, ends the
exception for every screen.

## Language

The panel and Sunshift's messages follow the language picked in Omarchy (Setup > Language, kept in
`~/.config/omarchy/language`): German or English, English for any other language and for any text without a
translation. The panel changes language together with the bar; the command line with its next message. Names of
commands and settings, and machine-readable output such as the JSON of `status`, stay English. Translations lie in
`i18n/`, one file a language, keyed by the English text.

## Updating from Sunshift 1.9

Up to 1.9, `install.sh` set up a background service, a `sunshift` command and changes to the menu, the shortcuts
and hyprsunset's settings. Sunshift 2 needs none of them. After the update (`omarchy plugin update
passport0819.sunshift`, or `omarchy plugin add` as in the README if you installed with `install.sh`) restart the bar
(`omarchy restart shell`), open the panel and click **Finish the update**. It stops and removes the old service and
command, puts back your earlier `hyprsunset.conf` and menu file, takes Sunshift's line and shortcut file out of
Hyprland's settings and removes the old panel, as the `uninstall.sh` of 1.9.3 did. Your Sunshift settings, a running
pause and your saved searches stay. Omarchy's night-light icon, which 1.9 took out of the bar, stays out: Sunshift's
own icon shows the state. **Show Omarchy's night-light icon** in the panel's settings brings it back to where it was
(see [Omarchy's night-light icon](#omarchys-night-light-icon)). Until you click it, the old service keeps the schedule and
Sunshift 2 does not start beside it.

Before you click, **Show what will change** lists what the update would do: the service it would stop, each file or
folder it would remove (a folder that goes with everything in it is one line), each file it would put back or take
lines out of, and what stays as it is and why. Nothing is changed by looking: the panel runs the same script with
`--preview` (`bash migration/finish-update.sh --preview` from a terminal prints every file, one `Would:` line each),
which checks the menu file and whether the old program folder can be marked for removal before the service stops.
If the preview stops with an error, you can still see the steps it had already listed. The list is made again
each time you open it. A preview cannot predict a failed write or a service that refuses to
stop. The real update may already have completed some steps when a later step fails. Fix the problem and run it
again. The script takes no other option.

The button runs `migration/finish-update.sh` from the plugin's folder; you can run it from a terminal of your
desktop session too, or say `omarchy-shell passport0819.sunshift finishUpdate`. It can be run again: what is already
undone is left alone, and a run that failed is finished by the next one once the cause is gone, also one cut off (a
power cut, say) while it removed the old program: a mark it leaves in that folder first says that it is 1.9's. From the old
program folder `~/.local/share/sunshift` and the install backup only the files Sunshift 1.9 put there go, one by
one, never a whole folder and never through a link: a file of your own there, or one behind a link, stays, and
the output names the folder that stays with it. A file of 1.9 that you changed since is not lost either. The files are judged by what they hold:

- The service file `sunshift.service`: when you changed a line and it still starts the program of 1.9, the service is
  stopped and disabled, because its program goes, and your file is kept beside it as
  `sunshift.service.before-sunshift-2`, a name systemd does not read. A `sunshift.service` that starts anything else,
  also a `sunshift.py` in a folder of your own, is yours: it is neither stopped nor removed. If it runs a Sunshift of
  your own, the one in the bar cannot start beside it; the output says so and how to end it.
- The files of the old program in `~/.local/share/sunshift`: each one that is not as a release from 1.3.0 to 1.9.4
  installed it (`migration/program-of-1-9.sha256` lists them) is kept in `~/.local/share/sunshift-changed-files`. The
  index of the place list and Python's compiled copies, which the program made itself, are not kept.
- The menu file: when a line between Sunshift's marks is not one 1.9 wrote, the whole file as it was is kept beside it
  as `omarchy-menu.jsonc.before-sunshift-2` before the rows go.
- The addition for hyprsunset's service (`hyprsunset.service.d/sunshift.conf`) and the old panel folder
  `~/.config/omarchy/plugins/sunshift.panel` stay where they are when you changed them; the panel folder stays whole
  when its `Panel.qml` or `manifest.json` was changed.

When one of these names is taken, a number is put behind it. The files are kept before anything is removed; when one
cannot be kept, nothing is changed. The output and the preview name each of them, and the panel does not offer
**Finish the update** again because of them. `hyprland.lua`, the menu file and `hyprsunset.conf` are compared once more
with what was read right before they are replaced: when something else saved one meanwhile, it stays as it is and the
update asks you to try again. Only a save in the very moment between that look and the replacement cannot be seen. A menu file that cannot be read, or one that is a link to a file
that cannot be reached right now (on a drive that is not mounted, say), stops the update before anything changes:
Sunshift's rows may be in it, and they would come back with it. After a run from the button the panel shows these notes (where an
earlier `hyprsunset.conf` was put, what stays and why, a step left to do by hand) until you hide them or the bar
restarts. The `Super` + brightness keys of 1.9 go with the old shortcut file: add them again with the
button in the panel's settings. A shortcut file with lines of your own stays; the keys of 1.9 in it do nothing any more,
because the command they run is gone, so you can delete those lines. The `sunshift` command is gone; see [Commands](#commands).

## Removing

`omarchy plugin remove passport0819.sunshift` ends Sunshift, sets every screen back to neutral, and gives the
night-light key and menu entries back to Omarchy. A colour that is not the one Sunshift sent last stays: Omarchy's
own night light was switched on meanwhile. Removed while it is switched on, Sunshift also tidies up after
itself: it takes its `Super` + brightness keys out of Hyprland's settings (a key or note of your own in
`~/.config/hypr/sunshift_keys.lua` stays, and the file with it), and it puts Omarchy's night-light icon back at its
place if Sunshift took it out of the bar, by the button **Hide Omarchy's night-light icon** or in the update from 1.9.
An icon you hid in Omarchy's own settings stays hidden. As the plugin's folder is gone at once, this runs from a copy
of the few files it needs, kept in Sunshift's state folder (`~/.local/state/sunshift/removal`) whenever the bar
starts Sunshift, from 2.2 on; switching it off (`omarchy plugin disable`), an update or a restart of the bar changes
none of it. A new copy supersedes the old one. When clearing old copies Sunshift leaves a folder with any other file or
link in it as it is.

If the keys cannot be taken out (Hyprland's settings cannot be written, say) or the bar does not take the icon back, a
desktop notification in English says what is left to do by hand and in which file. It needs `notify-send`; without it
the keys or the icon stay without a word, and the steps under "Already removed" below apply.

If a screen was set to stay neutral when you switched Sunshift off or removed it, no hyprsunset runs afterwards:
Sunshift's helper had taken its place, and nothing starts it again. The helper lets go of the screens about 20 seconds
after Sunshift was switched off; until then no hyprsunset can start. After that Omarchy's night light starts one when you
switch it on, or start it yourself, for example for the times in your `hyprsunset.conf`: `omarchy-restart-hyprsunset`.

After an update, two things come first:

- After an update from 1.9, click **Finish the update** first: removing the plugin does not end Sunshift 1.9. Until
  that click the old service keeps the schedule and colours the screens, and its keys, its menu entries and the
  `sunshift` command stay, also after the plugin is gone. If you removed the plugin without the click,
  install Sunshift again (the install command in the README), open the panel, click **Finish the update**, and then
  remove the plugin. The uninstaller of 1.9, `~/.local/share/sunshift/uninstall.sh`, ends 1.9 too, but it removes the
  service, the addition for hyprsunset's service, the program, the `sunshift` command, the old panel and the shortcut
  file `~/.config/hypr/sunshift.lua` by their names, with everything between Sunshift's marks in the menu file, and the one of 1.9.1 and older puts the `hyprsunset.conf`
  from before Sunshift over yours without a look at it. Copy any of these files you changed before you run it. What
  Sunshift remembers (`~/.local/state/sunshift`) goes with it; your settings stay.
- After an update from 2.0, restart the bar once (`omarchy restart shell`, or log in anew) before you remove
  Sunshift. The tidying is the work of the 2.2 that the bar has loaded; a bar that still runs the 2.0 it loaded
  before the update keeps no copy and tidies nothing. Removed without the restart: see "Already removed" below.

Switched off before, nothing of this runs. Omarchy gives a plugin no hook for its removal: `omarchy plugin remove` (`omarchy-plugin-remove`) only switches it off, moves or deletes its folder and rescans, and a switched-off plugin's service is not loaded, so nothing of Sunshift is left to run. Tidying up on switching off instead would take your keys away from a plugin you meant to switch on again, and a permanent background service only for this is not worth it. So switch it on first (`omarchy plugin enable passport0819.sunshift`),
then remove it. Already removed: take the keys out by hand (see [Super + brightness keys](#super--brightness-keys)),
and add `"NightLight"` to the `items` of `omarchy.indicators` in `~/.config/omarchy/shell.json`
(`omarchy bar set omarchy.indicators items '<the list>' --json`).

Your settings and what Sunshift remembers stay for a later install. Not after an update from 1.9 that is not
finished yet: `~/.local/state/sunshift/install-backup` then holds your files from before Sunshift 1.9 (your earlier
`hyprsunset.conf` and menu file), in their only copy, until **Finish the update** (or the uninstaller of 1.9, see above) has put
them back. To remove the settings and what Sunshift remembers too, wait about twenty seconds after removing the plugin,
until the keys are gone, the icon is back and a laptop's screen at 1 % is as bright as before: the tidying starts from the folder this deletes. Once it has started it
finishes without that folder; deleted before that, the keys and the icon stay as they are.

```bash
rm -rf ~/.config/sunshift ~/.local/state/sunshift ~/.cache/sunshift
```

## Privacy

Out of the box Sunshift sends nothing anywhere. The suggested location comes from your time zone and the
time-zone table on your computer, or from the place Omarchy's weather already uses (read from Omarchy's
settings on disk; its time zone comes from the nearest town in the place list on your computer, or from the
time-zone table). Sunrise and sunset are calculated locally.
Window titles are dropped as soon as Hyprland hands them over, never stored or sent.

Network access happens only when you ask for it:

- **Location search** looks in the place list that comes with Sunshift, on your computer: suggestions while you
  type and the search on Enter send nothing, also when the list finds nothing. A town or postal code is enough; no
  street address is needed. Only when you press **Search online** (offered after a search, and again after it failed,
  beside the place list's results, and also when the place list on this computer cannot be read) does the typed text go to
  [Open-Meteo](https://open-meteo.com)'s geocoding service. [OpenStreetMap Nominatim](https://nominatim.org) is
  asked too only if you switch it on in the search ("Online search also asks OpenStreetMap", or
  `omarchy-shell passport0819.sunshift set '{"osm_search": true}'`); it then also gets the two-letter country code
  of your computer's time zone for a postal code, so codes in your own country come first, and Sunshift keeps to one
  request a second. Switched off while a search runs, OpenStreetMap is asked nothing more by that search. Answers from the network are kept for 30 days (as Nominatim's usage policy asks) in
  `~/.local/state/sunshift/search-cache.json`; **Forget searches** in the panel removes them. Older answers are
  deleted the next time Sunshift runs, also while its settings are broken, so while it is off or removed they stay on
  disk: press **Forget searches** before you remove Sunshift, or delete the file. A file of saved answers that is
  damaged (cut off, say) is deleted as soon as it is read, since nothing in it can be used. The time zone of an
  OpenStreetMap result is taken from the nearest town in the place list (or the time-zone table on your computer);
  no coordinates are sent for it.
  If the index of the place list in `~/.cache/sunshift` turns out to be damaged during a search, Sunshift removes it, says
  so (search again to build it anew, or search online), and the next search builds it again.
- **What an online search leaves on your computer.** A place found online is kept to two decimals of a degree, about
  1 km, like one found via Wi-Fi: in the list of results, in your settings (`~/.config/sunshift/config.json`), in
  the sun calendars (`~/.local/state/sunshift/calendars/`) and in the saved answers. Sun times need no more. Its
  name stays as the service gave it: for a street address that OpenStreetMap found, the name holds the house number
  and the street, so search for a town or a postal code if you do not want those kept. The saved answers also hold
  the text you typed, in small letters, as the name each answer is filed under, for the same 30 days or until
  **Forget searches**. A place chosen with Sunshift 2.0 or earlier stays as exact as it was saved until you choose
  it again; an answer saved by 2.0 is shown rounded, and its exact numbers leave the file with the answer.
- **Wi-Fi location** (off by default) sends the hardware addresses and signal strengths of nearby Wi-Fi
  access points to [BeaconDB](https://beacondb.net) right when you switch it on, and after that at most once every
  12 hours while Sunshift runs: a new login or a restart of the bar within that time sends nothing, and after a
  longer break the lookup follows at the next start. While a lookup fails (for example without network), it is
  repeated every 15 minutes. If the very first lookup fails, the switch stays off. The note under the switch says
  when the next lookup comes at the earliest, worked out from the last one.
  Switching it off ends a lookup that is still running, and a request that has not left by then is not sent;
  that also holds for the first lookup right after it was switched on, and for a switching-off sent with the `set`
  command of the bar, which does not wait behind the commands before it. An earlier request to turn the switch
  on, still waiting in the panel or the bar, cannot turn it back on after that. Other settings saved during that first
  lookup stop it too: switch it on again then. When you switch the plugin off or remove it while a background lookup runs,
  a request that has not left by then is not sent either, and nothing is saved. With fixed times Wi-Fi location sends nothing, though its switch
  stays on; it looks the place up again once you choose sun times.
  Network names are not sent, networks whose name ends in `_nomap` (in any spelling) are skipped, so are addresses
  that a device made up itself (phone hotspots and the like: the second hex digit is 2, 6, A or E), and your IP address
  is not used to guess the location. Sunshift lists the networks NetworkManager has already seen and starts no new
  scan. With fewer than two networks left the lookup says so and nothing is sent. The result is stored rounded to about 1 km and named after the nearest town of
  the place list on your computer. Choosing a city in the search turns Wi-Fi location off.
- **A settings file that is broken.** With a value in `config.json` that does not pass (edited by hand, say) the
  panel shows defaults for the schedule, but Wi-Fi location and OpenStreetMap as they are saved, so both can be
  switched off; Wi-Fi location looks nothing up until the value is fixed (the note under its switch says so, not
  that fixed times are chosen), and switching it on sends nothing while
  the save would be refused for such a value. A file that cannot be read at all (no JSON) lets nothing go to
  BeaconDB or OpenStreetMap either: both switches are locked then, and once the file is fixed what it says counts
  again. An online search you start yourself still asks Open-Meteo, which has no switch.
- **A settings file that cannot be used can be repaired.** With a settings file that is no JSON or holds a value that
  does not pass, the panel offers **Repair settings file** right under its top line, with the settings still folded. Only the click changes anything: the damaged
  file is kept as a copy named `config.json.broken-<date>-<time>` in `~/.config/sunshift/` (an older copy is never
  written over: a second one in the same second gets `-2`), its settings are saved in its place, and the
  note names the copy and the settings it reset in the panel's own words ("Evening starts", "Late colour"; in German "Abend beginnt",
  "Spätfarbe"), never the keys of the file. The note goes after a few seconds; a line under the location keeps naming the settings it reset, found again from the copy itself, only while the settings file still holds
  the default for them (one you have set again drops off the line, and the line goes with the last one), and the line naming the copy stays until the copy is taken away. Only a file in which nothing passes, or that is no JSON, is said
  to start over; a file whose good values merely equal the defaults is not. Every value that passes Sunshift's checks on its own stays (the place,
  the pause list, the times; only the two consents are never carried over, even when they were fine); a value that does not pass goes back to the default, and so does a mode that needs a place
  that is gone. A file that is no JSON gets the default settings. Wi-Fi location and OpenStreetMap are off after it, as in the defaults, whatever the old file
  said; choose a place and switch them on again if you want them. A file that is fine is refused with a message, and
  when the folder cannot be written (or the disk is full) nothing is changed and the panel says why. Without the panel:
  `omarchy-shell passport0819.sunshift repairSettings`.
  Morning, evening and fade are checked together so an overnight schedule survives an unrelated error.
  Repair copies may include the old location. Sunshift never automatically discards them. Move them to a private
  backup folder when you no longer want the repair reminder.
- **A place that was not saved leaves nothing.** A place Sunshift refuses, or whose settings could not be written,
  leaves no calendar with its name and coordinates in `~/.local/state/sunshift/`.

Like any web request, these services see your IP address. Their own privacy policies apply.

## Known limits

- When `Super + Alt + N` or a menu entry is used, the screen may show Omarchy's own colour for a moment before
  Sunshift's, because Omarchy's toggle script sets its colour before it tells the bar.
- A colour set by another program without telling Sunshift (for example `hyprctl hyprsunset temperature` typed by
  hand) stays until Sunshift sets its colour again, at most 5 minutes later.
- `Super` + the brightness keys are not there until you add them in the panel: Hyprland's key bindings live in its
  own settings, which Sunshift changes only on that click.
- Sunshift replaces a settings, state, calendar, menu or key file by writing a copy beside it, flushing the copy to the
  disk, swapping it in and flushing the folder, so a power cut leaves the old or the new file, not an empty one. Where
  a file system refuses to flush a folder, the file is in place all the same. Only the index of the place list and its
  stamp, which are built again when lost, and the link to the removal helper are swapped in without that.
  A file that is replaced keeps its mode (a settings file you made `0644` stays `0644`); a new file (the home
  coordinates, the Wi-Fi lookup result, the calendars) stays private, `0600`, whatever your umask is. The panel does not put the coordinates into the arguments of a command either, which other accounts could read. The one exception is a new Hyprland menu file, which gets the mode any new file would get from your umask (`0644` under the usual `022`); Sunshift only reads the umask and never sets it.
  This includes putting the remembered bar layout back after a hide that was refused or cancelled: it is written the same way, never in place.
- When an editor or another program saves `config.json` while Sunshift is changing it, Sunshift makes its change once
  more on the newly saved file, so both stay. If the file changes a second time, Sunshift saves nothing and says so.
  Left is the moment between the last look at the file and its replacement.
- After `omarchy plugin update`, the running bar keeps the old panel until it restarts. The panel notices the new version in the plugin folder (`share/VERSION`, else `manifest.json`) and says so at its top, naming both versions, with a **Restart the bar** button (it runs `omarchy restart shell`). The note goes away when the folder holds the loaded version again.
- Sunshift takes its plugin folder gone for more than 2 seconds as removed, while it was switched on: a folder moved
  or deleted by hand counts like `omarchy plugin remove`, and the `Super` + brightness keys go and Omarchy's
  night-light icon comes back (see [Removing](#removing)). An update does not: it changes files inside the folder.
- At the very first start of 2.2 the copy that tidies up after removal may still be on its way. The helper waits
  up to about a second for it. If the plugin disappears before the files can be copied, the copy is late or the
  path is occupied by another file, the keys and icon can stay as they are. See [Removing](#removing) for manual steps.
- Quit lasts until you start Sunshift again or log in next time; a restart of the computer starts it again.
- When an idle dimmer (hypridle, say) already holds the laptop's screen down as a profile or the bedtime begins to dim,
  its way back counts as yours, and **Laptop screen at 1 % while dimmed** leaves it there until the next dimming begins.
- Sunshift cannot tell who made a laptop's screen brighter. A screen that comes back from a dip to at most where it
  stood, within half an hour, counts as an idle dimmer's or a light sensor's doing, also when you did it by hand;
  turn it up further, or use the slider, to end the dimming. After half an hour only a return to exactly where it
  stood, in one go, still counts as the dimmer's, as that is how an idle dimmer puts the screen back however long
  the computer was left alone. The half hour is time the computer runs; time asleep does not count. A light sensor
  that makes the screen brighter than it was before, or brings it back part of the way after more than half an
  hour, still sets Brightness to 100 %.
- Sunshift knows only the dips it saw or saved. Each time a laptop's screen gets darker, Sunshift writes down the level
  it stood at (`dimmer.json` in the state folder, swapped in as the other state files are). When it is started again
  while an idle dimmer or a light sensor still holds the screen down (after a crash, an update, or when the bar
  restarts while the computer is left alone), it reads that and treats the way back as before: Brightness stays. Only
  a dip that began while Sunshift was not running (it was off, or the file was lost) is unknown, and its way back past
  half counts as turning up: Brightness goes to 100 %, and in the late stage that counts until the morning. Move the
  Brightness slider back where it was. A damaged `dimmer.json` is ignored and named in the panel, and Sunshift writes
  it anew the next time the screen gets darker.
- Single screens need `python-pywayland`; without it every screen gets the same colour.
- hyprsunset older than 0.4.0 works, but the first fade after a start begins from neutral instead of the colour the
  screen had.

## Tests

```bash
tests/run.sh               # needs python3; some tests also use jq and node
tests/run.sh --parallel    # every test class in a process of its own
```

The tests work in temporary folders with stand-ins for Omarchy's commands. They don't touch your desktop,
your settings or the network.

The program is laid out by task, so that no file is longer than 2000 lines (`tests/test_layout.py` holds it to that):
`share/sunshift.py` (the settings, the schedule, the colour and brightness to show, and `main`), `share/holds.py` (holds,
previews, profiles and pauses), `share/desktop.py` (hyprsunset, Hyprland's events, the watched files, the loop's sleep),
`share/screens.py` (a colour for each screen), `share/loop.py` (the daemon) and `share/panel_data.py` (what the panel and
the bar icon read). `sunshift.py` imports the others at its end and gives their names out again, so a call or a test
reaches every name as `sunshift.name`; a part looks a name that a test may replace up in `sunshift` when it uses it.

The panel is laid out the same way: `Panel.qml` holds the panel's state, its functions and the order of its parts, and
the parts are files beside it: `Hero.qml`, `PauseBlock.qml` (Pause and Hold), `ScheduleBlock.qml`, `BedtimeBlock.qml`,
`ScreensBlock.qml`, `LocationBlock.qml` and `WifiBlock.qml` for what is shown, `SectionHead.qml`, `Note.qml`,
`PanelButton.qml`, `TimeRow.qml` and `SliderBlock.qml` for what they are made of. A part is handed the panel as its
`root` and says `root.` as before; the few things of the panel it needs besides (the list's column, the curve) the panel
gives it as properties. The tests read the panel as one text again (`panel_text` in `tests/common.py`), so what they
hold is what the panel does, not which file says it.

What the panel decides from plain values lives in `PanelRules.js` and is run with node in `tests/test_rules.py`: whether
Start is offered, when the first start is on, when a status is too old, what the bar icon takes from the status, which
number the curve's mark and the sliders stand at, how far a sun time may be moved, the command a search runs, and which
of the switches that send something may be clicked. Where the program decides the same, `tests/test_cross.py` runs both
on the same cases (the hold's range, the steps of the wheel, the late colour, the sun-time limit, the 12 seconds) and
holds them to one answer.

A status file that is valid JSON but holds a number the panel cannot be sent (infinity from `1e999`, `NaN`, a colour
outside 1 to 20000 K, a brightness outside 0 to 200, a time more than 8.64e12 seconds from 1970) is read as one that
cannot be read at all: nothing of it is used and the panel stays usable. It shows Sunshift as not running when the service
does not run, and no colour until the service writes a new status when it does.

The files `tests/test_mutation_*.py` hold tests that came out of mutation testing: `tools/mutation.py` changes one
place of the program at a time on a throw-away copy of the repository (a number, a comparison, a string, a return
value), runs the test classes that cover that place, and reports the changes that no test noticed. Each of these tests
pins down one behaviour such a change used to leave unnoticed (`test_mutation_gaps.py` from the first run, one file per
part of the program from the second); the tool runs them with the other tests, so a test that stops catching its
change shows up as a survivor. The tool is for development only (`tools/mutation.py prepare`, `cover`, `run`, `report`;
it needs `coverage` and `pytest`); the plugin never runs it.

The Wayland part of the helper for single screens (`Wayland` and `load_protocol` in `share/ctm.py`) needs
`python-pywayland` and a running Hyprland, so no automated test runs it. With the package installed, check by hand: choose
**Stays neutral** for one screen and see it turn neutral while the others stay warm; plug that screen out and in
again; press `Super + Alt + N` and the `Super` + brightness keys; run `hyprctl hyprsunset temperature`; end the helper
(`pkill -f share/ctm.py`) and see it come back; choose **Follows schedule** again and see hyprsunset back
(`pgrep -x hyprsunset`); Quit leaves every screen neutral. With one screen neutral and another warm, have the bar's
settings saved again (which reloads them) and see the warm screen stay warm.
