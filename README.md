# Sunshift

A night light on a schedule for [Omarchy](https://omarchy.org). Sunshift warms your screen in the evening
and cools it again in the morning, following either fixed times or the real sunrise and sunset at your
location. It lives in the Omarchy bar as a small icon with a panel underneath, in the look of Omarchy's
own panels, and takes the place of Omarchy's own night light.

<p align="center"><img src="docs/before-after.png" alt="The same white page by day and in the evening: neutral on the left, a warm 3000 K on the right" width="800"></p>

A screenshot does not show a night light, so the evening half is worked out with the colour formula Sunshift uses.

<p align="center"><img src="docs/panel.png" alt="The Sunshift panel under the Omarchy bar" width="380"></p>

## Why Sunshift

- **Warm evenings without thinking about it**: at fixed times or by the sun at your place, fading over minutes or
  through twilight, and if you like warmer and darker still from your bedtime.
- **True colours when you need them**: pause for a while or until the evening, or let Sunshift step aside by
  itself while a photo editor or a film is in front, or in full screen.
- **The colour you want, right now**: quick profiles (Reading, Movie, Candlelight, Late night), a colour you hold for
  as long as you like, and the mouse wheel over the icon: by day a warmer screen until the evening, from the evening
  on a warmer or cooler evening, with a 10-second preview. Drag along today's curve in the panel to see the colour
  of any time of day on your screen.
- **Darker than the screen allows**, with a slider or, if you add them, `Super` + the brightness keys. On a laptop, a
  profile or the bedtime can take the screen's own brightness to 0 % as well, and back afterwards.
- **One key for everything**: `Super + Alt + N` and the menu's night-light entries pause and resume Sunshift; every
  screen follows, also ones plugged in later, and single screens can stay neutral if you like.
- **Private and offline**: sun times and the place search run on your computer; nothing is sent unless you ask.
- **Easy to use**: German or English as your desktop speaks, and a panel that works with the keyboard alone.

## Install

```bash
omarchy plugin add https://github.com/passport0819/sunshift.git --enable
```

That is all: the icon appears in the bar. Click it: until you choose a place, a line right under the curve says
which fixed times keep the screen warm meanwhile (while Sunshift runs) and offers the suggested place and a search.
Sunshift needs nothing outside Omarchy (`hyprsunset` and `python3` come with it). It is a plugin of the bar and
nothing else: no installer, no background service of the system, no command in your home folder, and no change to
Hyprland's or hyprsunset's settings. Requirements in full: [docs/DETAILS.md](docs/DETAILS.md#requirements).

## Update

```bash
omarchy plugin update passport0819.sunshift
```

The schedule switches to the new version by itself within seconds; restart the bar (`omarchy restart shell`) so that
the panel is new as well.

### From Sunshift 1.9.x

1. Update as above (or run the install command if you installed 1.9 with its `install.sh`), then restart the bar: `omarchy restart shell`, or **Restart the bar** when the panel offers it.
2. Open the panel, look at **Show what will change** if you like, and click **Finish the update**: it removes the old service, command and changes to the menu, the shortcuts and hyprsunset's settings, and puts your earlier files back. A file of 1.9 that you changed yourself stays, or is kept under another name when it cannot stay in use; the panel then says where.
3. Your settings, a running pause and your saved searches stay; `sunshift …` is now `omarchy-shell passport0819.sunshift …`. [More](docs/DETAILS.md#updating-from-sunshift-19)

## Remove

```bash
omarchy plugin remove passport0819.sunshift
```

This ends Sunshift, sets every screen back to neutral, and gives the night-light key back to Omarchy. It also takes
out the `Super` + brightness keys if you added them (lines of your own in their file stay), and brings Omarchy's
night-light icon back if Sunshift took it out of the bar (by its button, or the update from 1.9 did). That needs
Sunshift switched on while you remove it; [DETAILS](docs/DETAILS.md#removing) says what to do otherwise, and how to
remove your settings and the place index (about 51 MB in `~/.cache/sunshift`), which stay for a later install.

Two things come first after an update. After an update from 1.9, click **Finish the update** first: removing the
plugin does not end Sunshift 1.9, whose service, keys and command stay until then. After an update from 2.0, restart
the bar once (`omarchy restart shell`) before you remove Sunshift, so that the bar runs the version that tidies up.

## Commands

Click the icon for the panel, right-click it to pause for an hour or resume, turn the wheel over it for a warmer or
cooler screen (by day held until the evening, from the evening on the evening colour). From a terminal or a key
binding, through the bar:

| Command | What it does |
|---|---|
| `omarchy-shell passport0819.sunshift open` | open the panel |
| `omarchy-shell passport0819.sunshift toggle` | pause for an hour, or resume |
| `omarchy-shell passport0819.sunshift pause 30` | pause for 30 minutes (0: until you resume); `resume` ends it |
| `omarchy-shell passport0819.sunshift profile reading` | also `movie`, `candlelight`, `late-night`; `off` goes back to the schedule |
| `omarchy-shell passport0819.sunshift hold 3500 60` | hold 3500 K for an hour (0: until you let go); `holdOff` lets go |
| `omarchy-shell passport0819.sunshift preview 3000` | show 3000 K for 10 seconds |
| `omarchy-shell passport0819.sunshift warmer` | 100 K warmer, as the wheel up: by day held until the evening, else the evening colour; `cooler` for cooler |
| `omarchy-shell passport0819.sunshift status` | the current colour and state as JSON |
| `omarchy-shell passport0819.sunshift result` | the last command's answer as JSON |
| `omarchy-shell passport0819.sunshift quit` | off until you `start` it or log in again |

The full list, the settings you can set from a terminal and the keys of the panel are in
[docs/DETAILS.md](docs/DETAILS.md#commands).

## Privacy

Out of the box Sunshift sends nothing anywhere: the suggested location comes from your time zone or Omarchy's weather
settings, and sun times are calculated on your computer. Only when you press **Search online** does the typed text go
to Open-Meteo (and to OpenStreetMap, if you switch that on); only with **Wi-Fi location** turned on (off by default)
do nearby access points go to BeaconDB. Window titles are never stored or sent. In full:
[docs/DETAILS.md](docs/DETAILS.md#privacy).

## More

[docs/DETAILS.md](docs/DETAILS.md) explains each feature, how Sunshift takes over Omarchy's night light, the optional
`Super` + brightness keys, single screens that stay neutral and the package they need, the translations, the known
limits and the tests.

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
