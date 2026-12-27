# Changelog

## 2.5.0 (2026-12-28)

The slider for pause and hold shows the colour now, and a preview ends when you let go.

### Changed

- While nothing runs, the slider under **FOR A WHILE** stands at the colour the screen shows and follows it. Before, it
  stood at its right end, whatever the screen showed. A click on a length now keeps the colour shown: in the evening the
  warm one. For a pause, move the slider to its right end first; a right-click on the bar icon still pauses for an hour
  at once. As before, moving the slider while a pause or a held colour runs changes the colour and not the end.
- A preview ends as soon as you let the slider go, and the screen fades back within about a second (before: ten seconds
  after the last move). That goes for the Evening, Hold and late colour sliders and for today's curve; with the arrow
  keys it ends about half a second after the last press. The wheel over the bar icon, Enter on the curve and the
  `preview` command, which have nothing to let go, still show their colour for ten seconds.

### Fixed

- The laptop's own brightness comes back after a dimming also when its level cannot be read at that very moment. Before,
  Sunshift then forgot where it had stood, and the screen stayed at 1 %.
- A laptop screen you turned up during the bedtime, on a computer then switched off, is dimmed again the next night, also
  when the computer is started only after that night's bedtime.
- Taking the Super + brightness keys out keeps a command of your own that stands behind Sunshift's line in
  `hyprland.lua`, after a comment closed on the same line.
  A line that stands in a quoted text of your own over several lines stays, too, and so does what follows a line end of
  the old Mac kind.
- A colour you show from a terminal, or with a slider taken again, while an earlier click still waits for another command
  (a place looked up over Wi-Fi) stays on the screen when that click is carried out. Before, the click ended it.
- Moving a colour slider with the arrow keys and then at once holding today's curve no longer ends the curve's colour half
  a second later.
- **Let Sunshift take over** gives up after a minute also when the command it runs never comes back.

### Removed

- **Finish the update**, the tool that took Sunshift 1.9 away after an update to 2.x. With it went every `systemctl`
  call. Where the service of 1.9 is still installed, Sunshift does not start beside it and the panel says so;
  [two lines in a terminal](docs/DETAILS.md#updating-from-sunshift-19) take it away with the tool of 2.4.2.
- The bar command `finishUpdate`. `takeOver` does what the button **Let Sunshift take over** does.

## 2.4.2 (2026-12-27)

Rare cases that reviews had named and earlier versions left as they were.

### Fixed

- Omarchy's own night light no longer goes on counting as switched on when hyprsunset refuses to be told 6500 K as
  Sunshift is removed: Sunshift says it again, up to three times, and starts hyprsunset afresh if that does not help. A
  colour somebody sets meanwhile stays. **Quit** and the end of Sunshift's background process from outside say it again,
  too, and name the command that helps when it is refused each time.
- A restart of the bar by day no longer turns the screen a trace warmer (2 % less blue) for half a second.
- **Laptop screen at 1 % while dimmed**: a screen whose driver goes no lower than 5 % or more, or rounds 1 % down to 0,
  stayed that dark after the dimming. It now comes back to where it stood, also when Sunshift was cut off just then.
- With a settings file that cannot be read, the helper for single screens that ended is started again, with the screens
  and the colour last used. Before, every screen stayed neutral until the file was repaired.
- When the helper for single screens ends by accident, a screen that is to stay neutral is no longer coloured for the
  seconds until the next one starts; every screen is neutral meanwhile.
- A helper for single screens that hangs is ended after a few seconds also when it does not answer at all. It reads the
  settings again once a file it was not allowed to read can be read.

## 2.4.1 (2026-12-27)

Omarchy's night light is off once Sunshift is gone.

### Fixed

- Removed or switched off while the screen was warm, Sunshift set the screen neutral, but Omarchy's own night light
  still counted as switched on, so the first click on its icon did nothing. It now counts as off, and the icon in the
  bar is told to look again.

## 2.4.0 (2026-12-24)

One slider for pause and hold.

### Changed

- The switch between True colours and Own colour is gone. The slider's right end is the true colours, a pause; further
  left it is a colour of your own, a hold. It stands at the right end whenever the panel opens and nothing runs, so one
  click on a length pauses, as before.
- Moving the slider while a pause or a hold runs turns one into the other, at once and with the same end.
- Only one of the two runs at a time: a new pause ends a held colour, and a new hold ends a pause, also from the icon,
  a key or a terminal. Before, a pause ran over a hold, and the held colour came back after it. A pause for an app or
  a full-screen window still only interrupts a hold.
- `holdColour` during a pause turns it into a hold of that colour, with the pause's end.
- A colour still held under a running pause when this version starts is let go; it does not come back after the pause.
- **Laptop screen at 1 % while dimmed** (was 0 %): at 0 % many screens are black and look switched off or crashed.
  Omarchy's brightness keys stop at 1 % too. A level you set yourself, also 0 %, stays as before.

### New

- The panel can pause without an end (**Until you resume**), as `pause 0` does.

## 2.3.0 (2026-12-24)

A calmer panel. The schedule, the settings and the commands are as in 2.2.

### Changed

- Pause and Hold share one row of lengths. A switch above it says what you want for that time: **True colours** (a
  pause) or **Own colour** (a colour you hold, with its slider and **Until you let go**). Each had buttons of its own, so
  the panel showed the same lengths twice. It opens on True colours, or on what runs.
- A pause over a held colour says what comes after it: the held colour again and until when, or your schedule when the
  hold is over by then.
- The daemon's loop in `share/loop.py` is divided into a method for each step of a round; it was one function of 466
  lines. It does the same as before.

### Documentation

- The README shows a white page by day and in the evening, worked out with Sunshift's own colour formula, and the
  pictures of the panel show this version.

## 2.2.0 (2026-12-22)

Fixes from an audit of 2.0 (20 findings), from a review of this version before its release (13 findings), from a last
review after that (9 findings, F-301 to F-309) with a search area by area that followed it (the points with a name
like migration-1), from a final check before the release (the points marked "final review"), and from an external
review of 2.1 (10 findings, the points marked "external review of 2.1"), and from an independent grading after it (the
points marked "independent grading of 2.1"). The fixes do not change how Sunshift is used, except that Wi-Fi location
rests while fixed times are chosen and leaves out addresses that a device made up itself, such as a phone's hotspot.
New things to try are listed under New: a preview of the day on today's curve, fixed times without a place, a repair
button for a settings file that cannot be used, a look at what "Finish the update" would change, the colour each
screen gets, and a note when a new version of the plugin is waiting for the bar.

- Tests that came out of mutation testing (`tests/test_mutation_*.py`, `tools/mutation.py`): the program's decisions,
  files, colours and the removal's safety are pinned by tests that fail when one place of the program is changed
  slightly (independent grading of 2.1). Nothing changes for the user.

### New

- On a laptop, **Laptop screen at 0 % while dimmed** in the settings takes the screen's own brightness to 0 % as long as
  a quick profile or the bedtime dims, and puts it back afterwards. It is off until you switch it on. A brightness you
  set meanwhile stays.
- Today's curve in the panel previews the day: the pointer over it names the time and its colour, and held and
  dragged along it the screen shows the colour of each time for a moment (10 seconds after the last move, as the
  colour sliders do). With the keyboard the cursor stops on the curve: Left and Right walk the day by a quarter of an
  hour (Shift: an hour), Enter shows the time under the cursor, at first now. Only the colour is previewed, not the
  brightness. Before the curve is read it does nothing, and while Sunshift is not running it names the time and its
  colour but says that the screen cannot show them.
- Removing the plugin tidies up after itself: it takes the `Super` + brightness keys out (your own lines in their
  file stay) and brings Omarchy's night-light icon back if Sunshift took it out of the bar. Before, both had to be
  done in the panel first. It needs Sunshift switched on while it is removed, and after an update from 2.0 a bar
  that was restarted once since (`omarchy restart shell`).
- Fixed times need no place: the first-start line has a third button, **Keep fixed times**, which folds the open
  place settings for good (kept in the settings file, so it stays after a restart). A place can still be chosen under
  **Show settings**, and **Sun times** without a place still asks for one instead of switching on (user's choice after the
  final review of 2.1).
- For newcomers: a word under the big Kelvin number says how warm the colour is (neutral, almost neutral, slightly
  warm, warm, very warm); a line under today's curve says how to try the preview, until it was tried once; in German the button that
  ends a held colour says "Halten beenden" instead of "Loslassen"; the picture in the README shows this panel.
- A settings file that cannot be used (no JSON, or a value that does not pass) shows a **Repair settings file** button
  right under the top line of the panel (so it is in sight without opening the settings), and `repairSettings` from a terminal does the same. One click keeps the damaged file as
  `config.json.broken-<date>-<time>` beside it (a copy, never over an older one) and saves its settings in its place:
  every value that passes the checks on its own stays (the place, the pause list, the times; only the two consents are never
  carried over), and only the ones that do
  not pass go back to the default, so one bad time no longer costs everything; a file that is no JSON gets the default
  settings. The note names the copy and the settings it reset in the panel's own words ("Evening starts", "Late colour", in German
  "Abend beginnt", "Spätfarbe"), never the keys of the file, and a line under the location keeps naming them, from the copy,
  after the note has gone, until you have set them again (a setting that no longer holds the default drops off the line, and the line goes with the last one). A file whose good values merely equal the defaults is not said to start over: only a file in which
  nothing passes, or that is no JSON, is. Wi-Fi location and OpenStreetMap are off after it,
  whatever the old file said.
  Nothing happens without the click; a file that is fine is left alone, and a folder that cannot be written changes
  nothing and says so (user's choice after the final review of 2.1).
- **Show what will change** under the update from 1.9 opens a list of what **Finish the update** would do, before you
  click it: each file it would remove (a folder with everything in it counts as one line), each file it would put
  back or take lines out of, the service it would stop, and what stays as it is and why. It is the same script with
  `--preview` (`migration/finish-update.sh --preview`, also from a terminal), which goes through the same rules and
  writes, stops and starts nothing; where the preview stops with an error, the list says so and
  shows the steps planned before it. The list is
  made again at each opening and is in German too. Nothing happens without the click (user's choice after the final
  review of 2.1).
- The note under the Wi-Fi location switch says when the next lookup comes at the earliest ("Next at the earliest
  21:40"), worked out from the last one; nothing more is looked up or kept for it.
- After `omarchy plugin update`, the panel says that a new version was installed and the bar must restart: it names both
  versions and offers **Restart the bar** (`omarchy restart shell`). Before, the old panel stayed until the bar was
  restarted, without a word (independent grading of 2.1).
- Under **Screens** each screen now says which colour it gets right now ("3800 K now"), or "Neutral · left out" for a
  screen held neutral. A screen chosen to stay neutral that is not held yet says "not neutral yet", and one the helper
  failed to hold says in bold "Not neutral, gets 3800 K", so it can be told from one that works. The numbers come
  from what the service sent last (the same ones `sunshift screens` prints as `state` and `kelvin`), not from a second
  calculation in the panel (user's choice after the final review of 2.1).

### Fixed

- A display that lost its colour filter during suspend gets it back on resume even at the same scheduled temperature
  (F-407). The colour is set at once and again 2, 5, 15 and 30 seconds later, as a screen often comes back after the
  computer; a send that fails is tried again a second later, and any sleep of more than half a second counts. Before,
  one failed or early send left the screen neutral for up to five minutes (F-410).
- A resume or a clock set while Sunshift was busy, or reported together with another event, no longer ends the
  background process, which set the screens neutral until the bar had started it again (F-411).
- A brightness above 100 % that another program set (hyprsunset's `max-gamma`) no longer makes the panel and the bar
  drop the whole status; during a pause the night-light key had paused again instead of resuming (F-412).
- With a settings file that cannot be read, a screen plugged in or an ended helper no longer keeps a processor core busy
  until the file is repaired (F-413, F-414).
- A `set` of several settings in the bar's queue that switches a consent off no longer cancels the same consent given
  again since (F-415). The second copy of a switch-off in the panel no longer stops a search started after it (F-416).
- A brightness that hyprsunset refuses right after it took the colour is tried again a second later, not five minutes
  later (F-419).
- By day the screen no longer turns a trace warmer (2 % less blue) for half a second every five minutes and after a
  resume, when Sunshift says neutral again (F-420).
- Screens of their own: when another program already holds the screen colours, Sunshift says so at once. The helper
  crashed instead, was started three times, and the panel then named the wrong reason. It also ends without an error
  trace when Hyprland ends (F-421).
- Clearing old removal helpers leaves unrelated files alone: a copy with any other file, folder or link in it stays as it is (F-408, F-417).
  A link that leads out of Sunshift's state folder starts nothing (F-418).
- Removing Sunshift just after its first start briefly waits for a pending helper. A superseded helper cannot
  take the new service's shortcuts away (F-409).
- When one of several bars goes away, the open command can still reach a panel on a remaining bar
  even when the shell cannot open it itself.
- A permission switched off in the panel or through the bar stays off even if an older request to turn it on
  waited in the other queue (F-401). A repeated copy of the same switch-off no longer cancels a later grant.
- Damaged and future dates in saved searches no longer stop the schedule, block the panel or keep searches
  beyond their normal lifetime (F-402).
- A wheel turn waiting behind another bar command is dropped on pause too. Explicit commands are kept (F-403).
- Repair keeps valid times together, including a day that starts at night (F-404). A link or unrelated file
  cannot take the place of the newest repair copy in the panel.
- The update checks both old program folders for a blocked removal marker before stopping the service.
  The preview explains that it has made no changes itself (F-405).
- The panel and the bar ignore invalid status numbers and keep showing the current colour during a preview.
- A status file of valid JSON with a number that cannot be shown (`1e999`, which reads as infinity, `NaN` written by
  hand, a colour no screen has, a brightness above 200 or a time thousands of years ahead) is treated like one that
  cannot be read: nothing of it is used and the panel keeps working. It shows Sunshift as not running when the service
  does not run, and no colour until the service writes a new status when it does. Before, such a number went out in
  a form the panel cannot read, and the whole panel stayed empty (checked: `temperature`, `sent`, `target`, `held`,
  `night`, `day`, `brightness`, `until`, `updated` and `preview`).
- A settings, state, calendar or bar-memory file that Sunshift replaces keeps its file mode: before, the temporary copy's
  private mode (`0600`) replaced it, so a settings file you had made `0644` lost its mode. A new file stays private (`0600`), so the
  home coordinates, the Wi-Fi lookup result and the calendars are not readable by other accounts, and the umask of the
  process is never changed (not even for a moment: the menu file writer reads it from `/proc/self/status`, and a new
  Hyprland menu file, the one file that follows the umask, gets the mode a plain file would get).
- Putting the remembered bar layout back after a refused or cancelled hide (the bar memory file) now goes through the
  same flushed temporary copy, mode-keeping replace as every other file Sunshift writes: before, the file was
  rewritten in place, so a crash or a full disk in the middle left it truncated.
- An idle dimmer or a light sensor holding the screen down while Sunshift starts (after a crash, an update or a bar
  restart) no longer sets Brightness to 100 % when the screen comes back: the level from before each dip is saved
  (`dimmer.json`, state folder) and read again at the start. A damaged file is ignored and named in the panel (user's
  choice after the final review of 2.1).
- The Brightness slider's header names what really rules the screen's brightness, not only a dimming profile as
  before: the late stage ("now 60 % · bedtime" beside the slider's 100 %), a pause ("now 100 % · paused") or a
  pause for an app ("now 100 % · paused (mpv in front)"), a profile's own brightness or a held colour. Nothing is
  added while the screen shows what the slider says. The service says which one rules, from the same rule that sets
  the brightness (`brightness_by` in its status), so the panel does not work the order out a second time
  (independent grading of 2.1).
- After "Remove Super + brightness keys" with lines of your own in the key file, its first line is a whole sentence
  instead of the first half of Sunshift's old note.
- In the late stage, under a held colour or a profile without its own brightness (Reading, Movie), the `Super` +
  brightness keys step from the brightness the screen shows, the slider's. Before, one press could take the slider
  from 100 % to 55 %.
- Until "Finish the update" after an update from 1.9, the curve and the colour sliders no longer send a preview the
  old service cannot show, and the curve's tooltip says so.
- The note under the `Super` + brightness keys in the panel says that removing Sunshift takes them out, instead of
  asking to remove them first.
- A status file that is gone is written again in the daemon's next round, and a saved profile or held colour with
  unusable values (also an end no clock can show) is reported as damaged in the panel instead of ending without a
  word or keeping the panel from loading.
- A damaged profile file that is replaced (by choosing a profile or a held colour) is kept as
  `profile.json.broken-<date>-<time>` beside it, each one under a name of its own: a second damaged file no longer
  takes the place of the first copy. On a file system without hard links the copy is a new file
  created under a free name, so a file that appears under that name meanwhile is never replaced.
- The update from 1.9 and "Let Sunshift take over" touch only what 1.9 wrote: files of your own at the same places,
  your own lines in the key file and another program's service stay. A step that fails is reported in the panel,
  and a second run after the cause is gone finishes the update.
- "Finish the update" removes the old program of 1.9 file by file, never a whole folder and never through a link.
  Before, a link inside `~/.local/share/sunshift` was followed and files outside that folder could be removed, as
  could files of your own inside the old library folder or a folder of yours with the name of a program file. Such
  files now stay, and the output names the folder they keep. A file of 1.9 that cannot be removed (a folder that is
  not writable) stops the update with a sentence the panel shows, and the next run finishes it (F-301).
- "Finish the update" says so when a folder inside the old program folder cannot be opened at all (no permission to
  read it). Such a folder may be your own or one of 1.9, so it stays as it is and does not stop the update; the
  output names it and says that files of 1.9 in it are not removed. Before, the output called whatever it held
  files of your own.
- A "Finish the update" that failed right after it removed the service files of 1.9 is followed by a run that
  still tells systemd to read its files anew and lets hyprsunset run as it did before 1.9. Before, that waited for
  the next login (migration-2).
- A "Finish the update" that is run again after a failure no longer puts the same earlier `hyprsunset.conf` beside
  the file a second time under a new name (migration-3).
- Switching the Wi-Fi location or OpenStreetMap off takes effect also when other settings are broken, and also in the
  middle of a lookup; a place that is refused leaves no calendars behind, and the wait after a failed lookup survives
  a restart.
- A pause sets the screens neutral also with broken settings, and an older colour preview can no longer undo it.
  Rapid opposite commands from the keys, the menu or the command line now run in the order they came.
- A pause, a profile or a held colour that has ended stays ended when the clock is set back.
- Switching the plugin off in the seconds of an update no longer leaves a warm screen behind, and the late reset
  leaves Omarchy's own night light alone if it was switched on meanwhile.
- Switching the plugin off or removing it during the evening or morning fade sets the screens neutral. Before, in
  about every second moment of a fade, the screen stayed slightly warm and no error was said: a slow fade sends a
  colour only every 4 K, the status named the step between, and the reset took the screen's colour for another
  program's. The status now names the colour sent (`sent`), and the reset compares with that (bildschirme-1,
  leiste-1).
- A laptop screen that an idle dimmer or a light sensor darkens and brings back no longer sets Brightness to 100 %.
  Coming back to at most where the screen stood, within half an hour, is no turning up, and neither is a return to
  exactly that level in one go later on, as after a long time away; further up still ends the dimming at once
  (bildschirme-2).
- `quit` waits 24 seconds instead of 12 for the screens to be reset, which a hyprsunset that hangs can take. Before,
  it could say "it stays on" about a Sunshift that then went off. Should even that not be enough, Sunshift is
  started again, as the message says (leiste-2).
- When Sunshift's program ends by an error, the panel names the error and then says NOT RUNNING. Before, it said
  "Off · all screens neutral", as after Quit, and said no reason when the program failed before its first round
  (robustheit-1).
- Without hyprsunset the panel says so in a sentence: that it is not installed and how to install it, or that it
  is not running and Sunshift keeps trying to start it. Before, it showed "Couldn't connect to hyprsunset socket".
  One that is not installed is no longer started every 10 seconds, and one that does not come up is tried once a
  minute after the first minute (robustheit-4).
- Omarchy's night-light icon in the bar pauses and resumes Sunshift; a screen kept neutral keeps its choice when the
  settings file is damaged, and the panel tells the chosen and the working choice apart.
- A brightness set by another program is shown as it is; a brightness raised in the late stage counts for that
  night only; a damaged profile file no longer blocks the schedule.
- A place index that opens but is unusable (empty tables, other columns) is built again once; a place list that
  cannot be read is said as such instead of "no places".
- Hiding Omarchy's night-light icon reads the list back and keeps an indicator another program added meanwhile.
- A key or a note of your own in Sunshift's key file stays also when it calls or names Sunshift: "Remove Super +
  brightness keys" takes out only the lines Sunshift wrote, exactly as it wrote them, and the update from 1.9 counts
  only those lines as its own: a shortcut file of 1.9 with any other line in it stays whole, with the line in
  `hyprland.lua` that loads it. With a key of your own left in the file, the panel offers "Add Super + brightness
  keys" again.
- Wi-Fi location or OpenStreetMap switched off while a request still waits for its connection: the request does not
  leave. A search under way then goes on with Open-Meteo alone. The panel saves such a switch at once, also while
  another of its commands is still running.
- A menu file that the update from 1.9 puts back as it was is replaced in one step; a run cut off there is finished
  by the next one instead of losing the saved copy.
- Two quick clicks on Omarchy's night-light icon pause and resume, instead of pausing twice.
- A hyprland.lua that holds text in another encoding no longer keeps the update from 1.9 from finding Sunshift's
  line in it, and one that cannot be read stops the update before anything changes. The same holds for a
  hyprland.lua that is a link whose target is gone for the moment, and the shortcut file of 1.9 goes only once a last
  look has found Sunshift's line gone, not when that look could not read the file.
- A missing file of the place list is said as such when searching, not as "not in the place list".
- A place found via Wi-Fi that could not be taken over is looked up again after 15 minutes also when the bar was
  restarted meanwhile, not after 12 hours.
- A pause with broken settings sets the screens neutral again when another program coloured them behind it.
- Wi-Fi location switched off again while its very first lookup is still listing the networks or connecting: the
  access points no longer go to BeaconDB. Before, only the lookups in the background asked again before they sent
  (F-302).
- Switching Wi-Fi location or OpenStreetMap off with the `set` command of the bar no longer waits behind the
  commands before it, also when it comes with other settings; a switching-on that was still waiting is dropped, and
  one sent after the "off" counts. A switching-off that hangs holds the next commands up for 30 seconds at most
  (F-302).
- A switching-off that hung for more than those 30 seconds and answers after all no longer lets the commands
  waiting behind a newer switching-off start early (review of F-302).
- Another setting saved during that first lookup (the wheel over the icon, say) stops it with "Settings changed
  meanwhile", not with a note that Wi-Fi location was switched off.
- A pause, a profile or a hold right after turning the wheel over the icon: the evening colour no longer shows again
  over it for 10 seconds, and notches that had not run yet are dropped instead of changing the evening colour by day.
  The number beside the icon then shows the colour that was saved (F-303).
- A longer pause ("+5 min", "+1 hour", `extend`) and the `Super` + brightness keys also drop a colour preview and
  wheel notches still waiting in the bar, as the other commands that can end a preview do (wartbarkeit-2).
- With one broken value in the settings file (an evening colour of 7000 K, say) the panel shows Wi-Fi location and
  OpenStreetMap as they are saved, so they can be switched off. Before, it showed both as off, "Off" did nothing, and
  mending the value brought them back unasked (F-304).
- Switching Wi-Fi location on while another saved value is broken sends nothing: the settings are checked before
  the lookup, not after it. A broken saved place does not stand in the way, since the lookup replaces it (F-304).
- While the settings file cannot be read at all, both switches are locked and marked neither on nor off, and their
  notes say that nothing goes to BeaconDB or OpenStreetMap and that the file counts again once it is fixed
  (F-304).
- A pause file with an end no clock can show (milliseconds, infinity, a text, a negative number) is ignored and named
  in the panel, and the schedule goes on; a new pause or the `resume` command replaces the file. Before, such a pause
  kept the screens neutral for good, the panel did not load, and a very large number ended the service (F-306).
- A new place whose settings could not be written (a full disk, a folder that is not writable) leaves no calendars
  with its name and coordinates behind, and the calendars of the saved place stay. That also holds for a place found
  via Wi-Fi (F-307).
- Calendars that cannot be tidied after a place was saved no longer make the save look failed, and a trial folder
  left by a run that was killed goes with the next save, with fixed times as well (F-307).
- The pause commands (pause, resume, toggle, extend, evening, tomorrow) answer a full disk or a folder that is not
  writable with one line instead of a traceback, and a pause that was saved is not reported as failed when only the
  colour preview could not be ended (robustheit-2).
- A file nested too deeply to be read as JSON counts as damaged, like any other broken file: the settings are named
  with their path, in German too, a state file is ignored, a bar file is left alone. Before, the panel answered
  "Unexpected answer (RecursionError)" without naming the file (robustheit-3).
- A list of neutral screens with a damaged entry or more than 16 entries (edited by hand) no longer colours a screen
  that was to stay neutral: the helper for single screens keeps the last choice it could read until the list is
  repaired, as the settings refuse such a list as a whole, and the panel names the error. Two saves of the settings
  that carry the same time are both seen by the helper (F-305).
- In the hour that comes twice when the clocks go back, today's curve and the preview started from "now" follow the
  pass that is running. Before, the second pass drew that hour as the first (F-308).
- The panel and DETAILS.md say when Wi-Fi lookups really run: right when switched on, then at most once every 12
  hours while Sunshift runs, and every 15 minutes while a lookup fails. They said "when you log in" (F-309).
- With fixed times, a quick profile's morning and the evening a colour is held until follow a new time zone of the
  computer (a trip) while Sunshift runs, as a pause until the evening did. Before, a profile chosen at 21:00 in New
  York lasted until 13:00 in Berlin. The profile keeps the day its morning was chosen for: late in the evening in
  Berlin, it lasts until the next morning in Los Angeles too (zeitplan-1).
- A right-click on the icon, `toggle` or the night-light key while a listed app or a full-screen window pauses
  Sunshift no longer starts an hour's pause of its own. Before, the screen stayed neutral for up to an hour after
  the app had gone, though the icon had offered "resume" (zustand-1).
- In the late stage, a notch of the wheel over the icon no longer shows the evening colour for 10 seconds, which
  made "warmer" a cooler screen: the screen shows what the schedule gives with the new evening colour. The
  icon's tooltip then adds "preview on screen" only when the screen shows the evening colour it names (zustand-2).
- A place found with **Search online** is kept to two decimals of a degree, about 1 km, as one found via Wi-Fi
  already was: in the results, the settings, the sun calendars and the saved answers. Before, a street address
  that was searched for left its coordinates to the centimetre in all four. The name of the place stays as the
  service gave it, and an answer saved by 2.0 is shown rounded (datenschutz-1).
- An error in the state line at the top of the panel keeps its own spelling. Before, the whole line was set in
  capitals, also the path of a settings file that cannot be read and the command `omarchy-restart-hyprsunset`,
  neither of which exists in capitals. What is no error stays in capitals (bedienung-1).
- Every button and slider of the panel tells screen readers what it is: a button or one half of a choice with its
  label, its tooltip and a way to press it, the − and + beside a time with the name of their row, a slider with its
  title, its value and a step up or down. Before, only the curve and the search results did; a choice said whether
  it was chosen, but not that it was a button, and could not be pressed. Whether a screen reader reaches the panel
  at all is Omarchy's to decide and was not tried (bedienung-2).
- When a screen that is to stay neutral could not be set three times in ten minutes, the panel says "A screen could
  not be set on its own, so all screens show the same colour for now", and how to try again: click that screen's
  button, wait until its text changes, then click it again. Before, it said "Screens of their own stopped working"
  and "Choose again to retry" (bedienung-3).
- The message about a pause file with an unusable end names the command that is there,
  `omarchy-shell passport0819.sunshift resume`. It named "sunshift resume", the command of 1.9 that 2.0 took away.
- In the panel, too, a switching-off of Wi-Fi location or OpenStreetMap that hung for more than 30 seconds and ends
  after all no longer lets the commands waiting behind a newer switching-off start early, so a switch turned on
  again right after it stays on (final review, leiste-1).
- With fixed times Wi-Fi location sends nothing, since the place plays no part then. Before, the routers nearby
  still went to BeaconDB every 12 hours. The switch stays on, the lookup runs again once sun times are chosen, and
  the message on the change and the note under the switch say so (final review, datenschutz-1).
- After **Finish the update** from the panel, the panel shows what the run noted: where an earlier
  `hyprsunset.conf` was put, what stays and why, and a step left to do by hand. Before, only a run from a terminal
  showed it. When systemd did not answer, a run that stops before its last step asks it again the next time;
  otherwise the panel's note asks you to run `systemctl --user daemon-reload` (final review, update-1).
- **Finish the update** no longer says that your newer `hyprsunset.conf` is put back when that file was changed
  since and stays as it is (final review, update-2).
- A run of **Finish the update** cut off (a power cut, say) as it put `hyprsunset.conf` or the menu file back, or
  began a copy beside `hyprsunset.conf`, no longer leaves an empty or temporary file next to it for good: the next
  run takes it away (final review, update-3).
- With Wi-Fi location on and fixed times chosen, Sunshift sleeps between its rounds as it does without Wi-Fi
  location. Before, the resting lookup woke it 20 times a second, about 72,000 times an hour, which cost a laptop
  battery for as long as that setting stayed (external review of 2.1, F-001).
- Turning the laptop screen up during a pause while the settings file cannot be read keeps the pause in the status
  and ends a profile's own dimming (Candlelight, Late night). Before, the status lost "paused" for a second, and the
  turn-up was lost: once the file was repaired, the profile dimmed the screen again (external review of 2.1, F-005).
- A coordinate in the settings file that is a number of hundreds of digits counts as a broken setting, which the
  panel names and with which a pause still sets the screens neutral, and such a number in a saved sun calendar makes
  it built anew. Before, the panel showed only "Unexpected answer", Sunshift's program ended in every round, and the
  calendar was not built again (external review of 2.1, F-005b).
- A note of the last Wi-Fi lookup with a time no clock can show (a damaged restore, say) is left out, and the panel
  loads. Before, such a time went out in a form the panel cannot read, and the whole panel stayed empty on every
  open (external review of 2.1, F-012). The same goes for a time before 1970 or thousands of years ahead, with which
  the note read "Last found ." without a time (independent grading of 2.1).
- A file of saved online searches that is damaged (cut off, say) is deleted as soon as Sunshift reads it. Before, it
  stayed with the typed text in it, and the panel hid **Forget searches** because it found no searches. Searches
  older than 30 days now also leave while the settings file is broken (external review of 2.1, F-011).
- The note under the Wi-Fi location switch, while it is on with fixed times, says in its longer part what goes to
  BeaconDB when the place is looked up, instead of beginning "They are sent" after a short part that did not name
  them. With a value in the settings file that does not pass, the note says that nothing goes to BeaconDB until the
  file is fixed. Before, it said that fixed times were chosen, which the file may not say, and advised choosing sun
  times, which such a file refuses (external review of 2.1, F-004).
- When the place list on this computer cannot be read (a file of it missing after an update that was cut off, say),
  a search with Enter offers **Search online**, as its message advises. Before, the button was hidden, and only a
  reinstall was left to set a place (external review of 2.1, F-010).
- A place index that is damaged deeper than its first rows (the check on opening reads one row per table) is removed
  when a search runs into it, and the next search builds it again, as for a missing index. The message says that the
  index was damaged and removed and to search again or search online; before, a search failed with a database error
  and the message advised reinstalling Sunshift, which does not help, because the shipped files are fine.
- The service of Sunshift 1.9 is found also when the folder it was installed in has a double quote in its name.
  Before, it was taken for a service of your own: it kept running beside the bar's Sunshift, **Finish the update**
  left it enabled while removing its program, and it failed at every login (external review of 2.1, F-008).
- A run of **Finish the update** cut off (a power cut, say) while it removed the old program of 1.9 is finished by
  the next run, and the panel still offers it. Before, the files left in `~/.local/share/sunshift` were no longer
  known as 1.9's: they stayed for good, the output called the folder yours, and the panel stopped offering the
  update (external review of 2.1, F-006).
- **Finish the update** stops before anything changes when the menu file cannot be read, or is a link to a file that
  cannot be reached right now (a drive that is not mounted), and says so. Before, it took that for no menu file,
  removed the install backup and the old command and said it was done; once the file was back, the menu showed the
  rows of 1.9 again instead of Omarchy's own night-light entries (external review of 2.1, F-007).
- **Finish the update** takes Sunshift's rows out of a menu file that holds a character that is not UTF-8 (a comment
  saved as Latin-1, say), and leaves that character as it was. Before, it stopped with the message that the rows had
  no end mark, which was not true, and editing them did not help (independent grading of 2.1).
- In German, the button under the notes of **Finish the update** says "Update-Notizen ausblenden". Before, it said
  "Hinweise ausblenden", as the button that hides the grey hints does (independent grading of 2.1).
- Wi-Fi location no longer sends addresses that a device made up itself, such as a phone's hotspot (second hex digit
  of the address 2, 6, A or E): they say nothing about the place and change. If too few networks remain, the message
  says that phone hotspots and networks with changing addresses are not used (user's choice after the final review
  of 2.1).
- Wi-Fi location asks NetworkManager for the list it already has (`--rescan no`) and starts no new scan of the radio
  (user's choice after the final review of 2.1).
- Every file Sunshift replaces by a copy (settings, state, calendars, the bar memory, `hyprland.lua`, the key file and
  the menu file) is written to the disk before it takes the old file's place, and its folder after, so a power cut
  does not leave an empty file (user's choice after the final review of 2.1).
- **Finish the update** no longer loses a file of 1.9 that you changed since. Before, it took the service file, the
  addition for hyprsunset's service, the old panel folder and the old program by their names alone. Now each is judged
  by what it holds: an addition you changed stays, and a panel folder whose `Panel.qml` or `manifest.json` you changed
  stays whole. A changed service that still starts the program of 1.9 is stopped and disabled, as its program goes, and
  its file is kept as `sunshift.service.before-sunshift-2`; one that starts anything else is not touched. Changed files
  of the program are kept in `~/.local/share/sunshift-changed-files`. The output and the preview name each of them, and
  the panel does not offer the update again because of them (marketplace review of 2.0).
- **Finish the update** keeps the whole menu file beside it as `omarchy-menu.jsonc.before-sunshift-2` when a line
  between Sunshift's marks is not one 1.9 wrote. Before, a row or note of your own there went with Sunshift's rows.
- `hyprland.lua`, the menu file, `hyprsunset.conf` and Sunshift's key file are compared once more with what was read
  right before they are replaced. When something else saved one meanwhile, it stays as it is and Sunshift asks you to
  try again. Before, the newer version was overwritten.
- Taking Sunshift's line or rows out of a file with Windows line ends leaves those line ends as they are. Before, the
  whole file came back with other line ends.
- **Remove Super + brightness keys** also knows its line in `hyprland.lua` when you rewrote it as a plain `require`.
  Before, the line stayed and the file it loads was deleted, which stops Hyprland's settings at that line.
- **Finish the update** knows the unchanged panel folder of 1.3.0 to 1.7.3 and removes it. Before, it stayed, with a
  note that it had been changed.
- **Finish the update** says when keys in a shortcut file that stays run the removed command of 1.9, and explains a
  linked `hyprsunset.conf` that Sunshift 1.9.1 or older wrote its two lines into: it stays, and the note says where
  your earlier settings are.
- The command in the details that takes the line for the `Super` + brightness keys out by hand leaves a line alone
  that you joined another statement to.
- An edit of `config.json` saved by an editor or another program while Sunshift was changing the file is kept: the
  change is made once more on the newly saved file, and refused with a message if the file changes again. Before, the
  edit was silently put back.
- The place list's index and its stamp are written through newly created files with names nobody can guess, never
  through a link that lay at a temporary name.
- Omarchy's night-light icon that you put back yourself is no longer remembered as hidden by Sunshift, so hiding it
  later in Omarchy's own settings lasts when the plugin is removed.
- When the bar answers a hide too late, Sunshift looks once more before it reports a failure, and it keeps the icon's
  entry remembered while the bar may still carry the request out.
- Deleting `~/.local/state/sunshift` while the tidying after `omarchy plugin remove` is waiting no longer stops it:
  the keys go and the icon comes back.
- When the tidying after a removal fails, a desktop notification says what is left to do by hand and in which file.
  Before, the error went where nobody could see it.
- Screens of their own: a reload of the bar no longer sets every screen neutral for some seconds. Quickshell ends the
  background process before it can ask the helper to wait, so the helper now waits by itself, up to 20 seconds, for
  the next process.
- A Wi-Fi lookup that runs in the background while the plugin is switched off or removed no longer sends the access
  points nearby, and saves nothing. Before, it went on after Sunshift was gone.
- Switching the plugin off with a hyprsunset that hangs no longer keeps Sunshift from starting again: each call has 3
  seconds, and the status says that the colours were not reset.
- What the service leaves behind when it goes signals a process only after checking that it is Sunshift's own
  background process, and it writes the status through a new file of its own instead of a name known beforehand, so a
  link put there is not followed.
- A helper for single screens that was taken over from the process before is never mistaken for another process that
  got its number, and a helper that cannot be ended no longer holds the background process up for good.
- The place you search for, the place you choose with its coordinates, the settings the panel saves and the name of an app you
  take off the list no longer stand in the arguments of the processes the panel and the bar's service start, where
  every account on the computer could read them while they ran. They go to the program over standard input.
- `set`, `locate` and `app remove` accept `--stdin` and then read the settings, the place or the app from standard
  input, at most 64 KiB and for at most 10 seconds. The argument form works as before.
- The message about a missing hyprsunset names the package to install and no longer a command.

### Changed

- The chosen half of a pair (Off or On, Fixed or Sun times, the two fades) and a chosen profile no longer show a
  check mark: they are shaded with a bold label, the way Omarchy's own panels mark a choice, and they follow the
  theme (a theme that gives choices a border gives them one in Sunshift too).
- Building the place index needs about 33 MB of memory instead of 240 MB (and is a little faster), with the same
  content.
- The bar reads Sunshift's status file only when it changes: about 2 reads a minute instead of 60 while nothing
  happens. The panel uses the service's copy instead of reading the file again.
- For those who work on Sunshift's code: one test failed in the evening and at night because it read the real
  clock, and one failed on a computer whose clock is four or five hours from Zurich's; both now set their own
  time, as does a third that shared the second's assumption without failing (wartbarkeit-1).
- The tests try every limit of the panel's sliders on the program itself, also the daytime colour's, which no test
  held; the half hour of the late fade in the panel's words is tied to the program's, and the panel takes the 12
  seconds after which a status is too old from the bar instead of a number of its own (wartbarkeit-3).
- Code that nothing used is gone: `solar.search_locations`, which only the tests called, `i18n.tn` with the separate
  count that only it passed to `translate` (in the program and in the panel), and a check in `revoke` that could
  never apply (wartbarkeit-4).
- The details describe the late stage's brightness keys, the moment the place index is built, the screens during an
  update and the order of the steps to remove Sunshift correctly; the place data's description names its real
  selection (GeoNames' cities1000, which also holds smaller seats and places without a known population).
- The README and the details say what comes first when Sunshift is removed after an update from 1.9: **Finish the
  update**. Removing the plugin does not end Sunshift 1.9, whose service, keys and command then stay; the way out
  is to install Sunshift again and finish the update; the uninstaller of 1.9 is named too, with what it can overwrite. The command that deletes what Sunshift remembers now warns that after
  such an update the folder holds the only copy of the files from before 1.9 (migration-1).
- The README and the details say that after an update from 2.0 the bar is restarted once before Sunshift is
  removed: a bar that still runs the 2.0 it loaded keeps no copy for the tidying and tidies nothing (doku-2).
- The command in the details that takes the line for the `Super` + brightness keys out of `hyprland.lua` by hand is
  `sed -i --follow-symlinks`. Without that option a `hyprland.lua` that is a link (into a folder of dotfiles) became
  a file of its own, and the linked file kept the line (migration-4, doku-3).
- "Tested with" in the details names 2.1 and says what did not run on a desktop: a real `omarchy plugin remove`.
  The tidying on removal ran only in the tests, with a stand-in for the bar (doku-4).
- "Known limits" in the details names two things the reviews of 2.1 found and that stay as they are: a plugin
  folder moved or deleted by hand counts as a removal after 2 seconds, and a removal in the moment of the very
  first start of 2.1 tidies nothing.
- The details no longer name lua among the tools the tests use: no test calls it.
- In this entry "Fixed" is one list without a gap in the middle, and the introduction names the last review
  (doku-5).
- `docs/PICTURES.md` is about 2.1 and lists the card for the plugin marketplace (`preview.png`), whose panel is
  still that of 1.9.2; a new picture is wanted.
- The details and the tooltip of **Let Sunshift take over** name the script it runs, `migration/take-over.sh`,
  which only enables the plugin once more. They named `migration/finish-update.sh`, which does nothing on a first
  install without 1.9 (final review, doku-1).
- The details say all that ends a colour preview, also a longer pause and `Super` + brightness down during a timed
  pause, and that the `Super` + brightness keys drop wheel notches still waiting in the bar. They said the
  brightness keys end no preview (final review, doku-2, leiste-2).
- The note under the `Super` + brightness keys in the panel sends you to `docs/DETAILS.md` for the way by hand; it
  named the README, which does not hold it (final review, doku-3).
- For those who work on Sunshift's code: two tests hold that OpenStreetMap switched off while its request connects
  sends nothing, and that a switching-on overtaken at the settings lock by a later switching-off is refused (final
  review, datenschutz-2).
- For those who work on Sunshift's code: the two tests of the tidying on removal that slept half a second and hoped
  the helper had started by then wait for what it notes it has done (`SUNSHIFT_REMOVAL_TRACE`, for tests only), so
  a slow start under load no longer turns them red (final review, update-4).
- "Known limits" in the details say that Sunshift started while an idle dimmer holds the laptop's screen down
  takes the screen's way back as turning it up, as it never saw the dip (final review, dienst-2).
- For those who work on Sunshift's code: the program is no longer one file of 3600 lines. `share/sunshift.py` keeps the
  settings, the schedule and the colour and brightness to show; holds, previews, profiles and pauses are in
  `share/holds.py`, hyprsunset, Hyprland's events and the daemon's sleep in `share/desktop.py`, the colour for each
  screen in `share/screens.py`, the daemon's loop in `share/loop.py` and what the panel reads in `share/panel_data.py`.
  Nothing changes for anyone using Sunshift; every name stays reachable as `sunshift.name`, and a test checks that no
  file of the program or the panel grows beyond 2000 lines (independent grading of 2.1).
- The same for the panel: `Panel.qml` was one file of 2950 lines and is now 1850; eight parts of what it shows (the big
  Kelvin number, pause, hold, schedule, bedtime, screens, location and the Wi-Fi switch) and the five pieces they are
  made of (section head, note, button, time row, slider) are files beside it. The panel looks and works as before, and
  the tests read it as one text again (independent grading of 2.1).
- For those who work on Sunshift's code: eighteen decisions of the panel that were conditions inside its text (whether
  Start is offered, what the bar icon takes from the status, how far a sun time may be moved, the late colour's slider,
  the command of a search, which switches may be clicked, and the like) are functions in `PanelRules.js`, and the tests
  run them with node instead of reading their text. A new test runs the rules that the program applies as well (the
  hold's range, the steps of the wheel, the late colour, the limit of a sun time, when a status is too old) on both
  sides and holds them to one answer (independent grading of 2.1).

## 2.0.0 (2026-12-14)

Sunshift is a plugin of the bar and nothing else. `omarchy plugin add https://github.com/passport0819/sunshift.git
--enable` installs all of it, and `omarchy plugin remove passport0819.sunshift` removes all of it.

### Breaking changes

- `install.sh`, `uninstall.sh` and the panel's Set up button are gone. There is no systemd service, no `sunshift`
  command in `~/.local/bin` and no program in `~/.local/share/sunshift` any more: the bar runs Sunshift's program
  from the plugin's folder (`Service.qml`) for as long as the plugin is on, and starts it again should it end by
  accident.
- The commands go through the bar: `omarchy-shell passport0819.sunshift pause 30`, `toggle`, `hold 3500 60`,
  `profile reading` and the others. Each takes a fixed number of words, so `sunshift pause --minutes 30` is now
  `pause 30` and `sunshift hold extend` is `holdExtend`. A command answers `ok` once it is on its way; `result`
  gives its answer. The program itself still takes the 1.9 words (`python3 -P <plugin folder>/share/run.py`).
- `Super` + brightness keys are no longer set up with Sunshift: a button in the panel's settings adds and removes
  them (one file and one line in Hyprland's settings, harmless without Sunshift).
- Omarchy's night-light command, its menu file, `hyprland.lua`, `hyprsunset.conf` and the bar's indicator list are
  no longer changed unasked (see Changed below for how the night-light key reaches Sunshift now).
- A colour set by another program without telling Sunshift is put right within 5 minutes instead of 10 seconds.

### Updating from 1.9.x

- Update the plugin (`omarchy plugin update passport0819.sunshift`, or `omarchy plugin add … --enable` after an
  install with `install.sh`), restart the bar (**Restart the bar** in the panel, when it offers it, runs
  `omarchy restart shell`), open the panel and click **Finish the update**. It runs
  `migration/finish-update.sh`, which removes what `install.sh` had set up, as `uninstall.sh` of 1.9.3 did, and puts
  your earlier `hyprsunset.conf` and menu file back. Omarchy's night-light icon, which 1.9 took out of the bar, stays
  out; **Show Omarchy's night-light icon** in the panel's settings brings it back to its old place. Your settings, a
  running pause and your saved searches stay. It can be run again, also as `omarchy-shell passport0819.sunshift finishUpdate`.
- Until then the old service stays in charge and Sunshift 2 does not start beside it. If Omarchy's own night light
  still answers the key (`Super + Alt + N`), the panel says so and **Let Sunshift take over** gives it to Sunshift; this
  can also come on a first install without 1.9.
- Add the `Super` + brightness keys again with the button in the panel's settings, if you used them.

### New

- Preview: moving the Evening or the Hold slider shows its colour on the screen at once, also by day, until 10 seconds
  after the slider last moved; then the screen goes back to the schedule. Also as a command:
  `omarchy-shell passport0819.sunshift preview 3000` (`preview off` ends it). A preview shows over a pause, a profile
  or a held colour; pausing, resuming, a profile, a hold, the night-light key and Quit end it at once, and so does a
  restart of the bar.
- The mouse wheel over the bar icon makes the screen 100 K warmer (up) or cooler (down) a notch, without opening the
  panel. By day it holds the colour on the screen at once until the evening starts, as **Hold** does (a running hold
  gets the new colour and keeps its end; back at the day colour the hold ends). From the evening fade on, and during a
  pause or a profile, it changes the evening colour, within the slider's range and never cooler than the day, and the
  screen shows it at once for 10 seconds. The new value stands beside the icon while the wheel turns, and the icon's
  tooltip names it. After Quit it only saves the evening colour. A touchpad's small movements add up to whole
  notches. Also as commands: `warmer` and `cooler`,
  whose answer says which of the two happened (`step`: `hold`, `day` or `evening`) and the colour (`kelvin`).
- A new colour for a running hold shows on the screen at once instead of fading; when a hold ends, the screen glides
  back to the schedule over about a minute.
- Bedtime, a late stage of the evening (off by default): from a time you set, the screen fades over 30 minutes to a
  late colour, warmer still than the evening's, and if you like to a late brightness (the darker of it and
  Brightness counts; Brightness set during the late stage, also to the value it already has, counts alone through
  that night and its morning fade), and keeps them until the morning fade. A block of its own under the panel's settings; also as
  settings `bedtime`, `bedtime_start`, `bedtime_night` and `bedtime_brightness`. Pause, hold, profiles, a pause for an
  app and the preview still win; today's curve shows it, and the tooltip and the state line name it. Existing
  settings files stay valid.
- Warmer colours: the Evening and Hold sliders, the wheel and the `hold`, `holdColour` and `preview` commands go down
  to 1000 K (from 1800 K), the lowest hyprsunset takes; the helper for single screens takes the same range.
- Single screens can stay neutral (optional, needs `python-pywayland`): **Screens** in the panel's settings lists
  the connected screens with **Follows schedule** or **Stays neutral**, kept by the screen's name, so a monitor
  plugged in again keeps its choice. While a screen stays neutral, Sunshift's own helper (`share/ctm.py`) takes
  hyprsunset's place through Hyprland's `hyprland-ctm-control-v1` and answers hyprsunset's socket; otherwise
  hyprsunset stays in charge as before. A helper that ends by accident is started again; after repeated failures
  every screen follows the schedule through hyprsunset and the panel says why. New commands: `screens` and
  `screen <name> follow|neutral`; new setting `neutral_screens`. Without `python-pywayland` the panel names the
  package and nothing changes.
- The panel works with the keyboard alone. Every control (pause, profiles, hold, apps, Quit and Start, the settings,
  the screens, the location search and its results, Finish the update) is reached with `Tab` and `Shift + Tab` or the
  arrow keys and `h` `j` `k` `l`, and pressed with `Enter` or `Space`, as in Omarchy's own panels. Sliders move with
  `Left` and `Right` (`Shift`: five steps; the Evening and Hold sliders preview their colour at each press), `Delete`
  removes the app under the cursor, and `Esc` closes the location search and then the panel. The cursor shows from
  the first key, uses the stock highlight, and never rests on a hidden control. `Tab` past the last control goes on
  to the next panel of the bar, as `Tab` does in the stock panels. `omarchy-shell sunshift key tab` presses a key from
  a script and names the control under the cursor.
- **Hide Omarchy's night-light icon** in the panel's settings takes Omarchy's own night-light icon out of the bar's
  indicators, since Sunshift's icon shows the same; **Show Omarchy's night-light icon** puts it back where it was.
  Offered only when the bar has indicators; Sunshift changes the bar only on that click. Also as a command:
  `omarchy-shell passport0819.sunshift indicator hide` (`show`, `status`); the panel's data has an `indicator` field.
- German: the panel, its tooltips and notes, and every message for people speak the language picked in Omarchy
  (Setup > Language, `omarchy language`): German or English, and English for any other language and for any text
  without a translation. The words lie in `i18n/en.json` and `i18n/de.json`, read through the shell's own
  translations; a shell without them keeps English. The command line and the bar's commands answer in that language
  too; what a program reads (`status --json`, the status file, command names, setting names) stays English.
- The manifest names the license (MIT), the repository and the category (Appearance).

### Changed

- Omarchy hands its own night light over to the plugin (`clonedFrom` in the manifest): `Super + Alt + N` and the
  menu's night-light entries pause and resume Sunshift, and start it again after Quit; `omarchy-shell nightlight
  status`, `toggle`, `enable` and `disable` are answered by Sunshift. When the key is pressed, the screen may show
  Omarchy's own colour for a moment before Sunshift's. The bar's night-light indicator stays in its quiet form.
- `~/.config/hypr/hyprsunset.conf` is left alone and hyprsunset runs as Omarchy starts it. Sunshift starts it when
  it does not run, and sets its colour again within seconds of a time at which that file sets one of its own
  (Omarchy's sets neutral at 07:00).
- The background process sleeps until something is due instead of waking five times a second: the next step of a
  fade, the end of a pause, hold or profile, the next morning or evening, hyprsunset's own profile time, a Wi-Fi
  retry. A click, a key, a setting saved by hand, a screen plugged in, `nightlight refresh`, a resume from suspend
  and a change of the clock or time zone wake it at once. It sets the colour again every 5 minutes (was every 10
  seconds). In a simulated idle hour (`tests/test_sunshift.py`, `Asleep`): 13 wakeups instead of 20551, 42 programs
  started by day (all of them `hyprctl`) instead of 1083 (29 instead of 723 at night), one status write instead of
  720.
- The status file is written only when it changes. Whether Sunshift runs is told by the bar's own process and by the
  program's lock, not by the age of that file.
- After `omarchy plugin update` the background process notices the new version on disk and is started again from it
  at once, keeping the colour on the screen; the panel itself is new after a restart of the bar.
- Quit turns Sunshift off until you start it or log in again, also across a restart of the bar.
- A reload of the bar's settings (another program saving them, for example) no longer shows the screen neutral and
  fading back for half a minute: the old process leaves the colours and the next one goes on from them. When none
  takes over within 15 seconds (the plugin switched off or removed), the screens go neutral as before. With screens
  of their own the helper stays across the reload and the next process takes it over.
- A slider dragged with the pointer no longer keeps following it after the button is let go: the panel's list does
  not scroll while a slider is dragged, the wheel does not scroll it under a drag, and a drag that loses the pointer
  ends without saving, also when the button is let go later. Arrow keys still waiting to save do not save a drag
  begun meanwhile.
- The dim line under Day starts and Evening starts wraps onto a second line instead of being cut off, so sunrise or
  dusk and the offset at its end ("30 min later") stay readable; the row grows with it.
- The SCHEDULE header and the Show settings tooltip name the place instead of a postal code: a place found by its
  code shows the first part of its name without a digit ("80331, Munich, …" shows MUNICH, "SW1A 1AA, London, …"
  shows LONDON).
- Without a pause the PAUSE header says NOT PAUSED instead of FILTER ON, and without a profile the PROFILE header
  says NONE instead of OFF, which read as if Sunshift were off. BEDTIME keeps OFF, as it is a real switch.
- The pause and hold buttons say **Until this evening** and **Until tomorrow evening** instead of Until next sunset
  and Until tomorrow's sunset: they mean the evening's start on your schedule, which at fixed times is a clock time,
  not the sunset. After the evening has begun, the one button left says Until tomorrow evening.
- While the panel waits for its first data the state line says LOADING … (German WIRD GELADEN …) instead of
  READING …, which looked like the profile Reading. The profile keeps its name.
- The note under Brightness says that turning a laptop screen up past half sets the Brightness slider back to 100 %
  and ends the dimming. In German the bottom buttons say what a click does (Hinweise zeigen / Hinweise ausblenden,
  Optionen zeigen / Optionen ausblenden, still in one row), Fade for set minutes is Feste Übergangszeit, and the notes
  on Hold and on Fade read more plainly.
- In German the colour curve's description for screen readers names the warm colour Abendfarbe, as the slider and
  the notes do, instead of nachts.
- The PAUSE block has a grey note of its own, as the HOLD block has ("True colours for a while: the filter is off,
  then fades back."), shown with the pause buttons, so not while Sunshift is off or not running; Hide hints hides it
  with the others. In German HOLD is FARBE HALTEN, and a hold's state reads as a state, not a command: "3400 K
  gehalten" instead of "Halten 3400 K", "Farbe gehalten" in the bar's tooltip and beside Brightness, "Haltezeit
  verlängert" after +5 min or +1 hour.
- Three notes say it in plain words, still shown whole: under Hold, "Picking a profile ends the held colour, and
  holding a colour ends the profile"; under Pause for apps, "Sunshift reads only the app's name, never what is in its
  window" instead of window class and title; under Screens, without the extra package, "To leave one screen without
  the filter, for example a TV, install the extra package python-pywayland."
- **Quit Sunshift** has a tooltip, "Off on every screen until you start it again or log in next time", and its grey
  note stands right under the bottom buttons instead of after the unfolded settings, and only where the button is.
- Every error in the state line at the top wraps onto more lines instead of being cut off, so the part that says
  what to do stays readable (before, only colours that were not reset did). A settings file that cannot be read no
  longer looks like a first start: the settings stay folded, no place is suggested, and the place line says "Your
  settings file could not be read, so Sunshift uses its defaults for now. Nothing has been overwritten."
- When Sunshift has stopped unexpectedly, the panel hides the pause buttons, the profiles and the hold block as after
  Quit, and the PAUSE header says NOT RUNNING; only **Start Sunshift** is left there, where this bar can start it
  (not before the bar is restarted after an update). Before, those buttons stayed and reported success while the
  screen did not change. Pause for apps and full screen stay, as they are saved settings.
- The chosen half of every pair (Off or On, Fixed or Sun times, the two fades, Bedtime, Pause in full screen,
  OpenStreetMap, Wi-Fi) and a chosen profile show a small check mark beside their label. Before, only a slightly
  lighter fill said which one was set, and the cursor's highlight covered even that. No half is marked before the
  settings are read.
- Today's curve names its ends: small dim "daylight" at the top left and "warm" at the bottom left, and "now" beside
  the dot wherever it fits without crossing the curve, a caption, the ring or the hours. The big Kelvin number has
  the tooltip "Lower Kelvin is warmer light."
- A first start without a place says right under the curve what rules meanwhile: "No place yet: the screen is warm
  from 20:00 to 07:00. Choose your place for sun times." (the fixed times as set), with **Use** and the suggested
  place and **Search**. Search and "Sun times" without a place scroll the location search into sight; before, it
  opened at the very bottom of the panel without scrolling. The button beside "No location chosen" says **Choose**
  instead of **Change** while there is no place. While Sunshift is off or not running the line says only "No place
  yet. Choose your place for sun times.", since no fixed times warm the screen then. Esc in a search opened from
  there with the keyboard puts the keyboard cursor back on **Search** (or the button it came from), not on **Choose**
  at the bottom.
- Choosing the first place keeps the settings open and scrolls to SCHEDULE, so the new sun times can be checked;
  before, the settings folded away at once. The message names the evening's start: "Location saved · sun times on ·
  evening from 17:12". Changing a place later behaves as before.
- When **Search online** fails (no connection, a service down, the time limit), the results the place list found and
  the **Search online** button come back with the error, so a result can be picked or the network asked again.
  Before, both were gone until the next search on this computer.
- A chosen result closes the search only once the place is saved. When Sunshift rejects the place (for example
  because your offsets would swap morning and evening there), the error shows and the other results stay to pick
  from; before, they were gone and the search had to be run again. If you type on or start **Search online** while
  the place is saved, the search stays open with your new text; another click on a result does nothing until then.
- On a first start, **Use** for the suggested place waits until the panel has read the suggestion again after the
  place list was prepared. Before, a click in the moment between the two could save the place with this computer's
  time zone instead of the place's own. A place list that cannot be prepared says so: **Use** then stays off, and
  the line under the curve says to search for the place instead.
- When the panel's first read fails or gets no answer within 15 seconds, the top of the panel says that Sunshift's
  settings and times could not be loaded, why, and that it tries again every 30 seconds, with **Try again**; the
  state line says "Not loaded". Before, it said "Loading …" for good and the first-start rows stayed hidden. A read
  that hangs is ended and started afresh by **Try again** and every 30 seconds, and opening the panel again shows
  "Loading …" with a new 15 seconds instead of the old error.

- Found by two reviews of 2.0 before its release:
  - **Finish the update** removes `~/.local/bin/sunshift` only when it is the two-line launcher Sunshift 1.9 wrote. A
    command of your own with that name stays, is named in the output, and no longer makes the panel ask to finish
    the update.
    The same goes for the folder `~/.local/share/sunshift` (removed only when it holds 1.9's program) and for
    `hypr/sunshift.lua` (removed only when it starts with the note 1.9 wrote; with a file of your own the line in
    `hyprland.lua` that loads it stays too).
  - Hiding or showing Omarchy's night-light icon while the bar is busy reads the bar's indicator list again before
    each try, so an indicator added or moved in that moment is kept.
  - A later read of the panel that hangs is ended and started afresh by the 30-second read and by opening the panel
    again. Before, only the first read was; after it the panel could show old times and settings until the bar
    restarted.
  - A search you open while the first place is still being saved keeps the view and the cursor in its field instead
    of jumping to the schedule.
  - If a file of the place list that comes with Sunshift is missing, preparing it fails and says to reinstall, so
    **Use** stays off, also when the list had been prepared before. Before, the suggested place could be saved with
    a guessed time zone.
  - A right-click on the icon while Sunshift is not running and this bar cannot start it opens the panel. Before, it
    stored a pause unseen, which then kept the filter off for up to an hour once Sunshift ran again.
  - Turning a laptop screen up past half, or pressing brightness-up at full, ends the bedtime dimming also when the
    Brightness slider stands at 100 %.
  - Choosing the brightness the slider already shows during the late stage brightens the screen at once; before, it
    could take up to five minutes.
  - A new late brightness, switching the bedtime off and on, or moving it counts the same night, also after
    Brightness was changed earlier that night.
  - A hard spin of the wheel over the icon reaches the screen: steps that wait add up to at most 55, the most the
    program takes at once. Before, more were refused and the icon showed a colour the screen did not have.
  - When the plugin is switched off or removed while a screen is kept neutral, `status.json` no longer says the
    colours were not reset when they were. The helper for single screens waits 20 seconds instead of 12 for a new
    bar.
  - Should a copy of `hyprsunset.conf` fail halfway while **Finish the update** puts it back (a full disk), the file
    stays as it was; before, a second try took the partial file for one of your own and kept it.
  - A damaged place index on disk is built again when it is opened, and preparing fails when it cannot be; before, it
    counted as prepared, every offline search found nothing, and **Use** was offered with a guessed time zone.
  - Adding or removing the `Super` + brightness keys never replaces or deletes a `hypr/sunshift_keys.lua` that Sunshift
    did not write; adding says so and changes nothing.
  - **Off** ends the first Wi-Fi lookup while it still runs, as the privacy notes say; before, the button waited.
  - Pause, resume, a profile, a hold or quit drop a colour preview still waiting, so it no longer comes back after them.
  - With an unreadable settings file the panel says the screen keeps its colour until the file is fixed (it does not
    switch to the defaults).
  - Place results and the chosen half of a choice tell screen readers what they are and whether they are chosen.
  - The Wi-Fi lookup starts through `run.py`, so no compiled Python files appear in the plugin's folder.
  - A panel opened after an update runs its commands also while the bar still holds the older service.
  - Pausing in the evening stays neutral when `hyprsunset.conf` has an evening profile of its own: the restarted
    hyprsunset no longer warms the screen again for up to five minutes.
  - A colour held with the mouse wheel fades back in after a pause instead of jumping.
  - Saved place searches take their lock once and keep it until they are done.

### Documentation

- The README is short: what Sunshift does, install, update, the update from 1.9.x, removal, the main commands and
  privacy. Everything else (each feature, the full command list, how the night light is taken over, the optional
  keys, single screens, the translations, privacy in full, known limits, tests) is in `docs/DETAILS.md`;
  `docs/PICTURES.md` lists the pictures still to be taken. `docs/DETAILS.md` names the versions 2.0 was
  tested with (Omarchy 4.5.0, Hyprland 0.57.1, hyprsunset 0.4.0, Python 3.14, on one laptop with one screen; single
  screens only with a stand-in) and Omarchy 4.5 as the known-good version, without a minimum.
- The README's removal steps say that after an update from 1.9 Omarchy's night-light icon is out of the bar without
  your doing, so to click **Show Omarchy's night-light icon** first if the button says so, and that the place index
  (about 51 MB in `~/.cache/sunshift`) stays with the settings.
- `docs/DETAILS.md` says that searches older than 30 days are deleted the next time Sunshift runs, so to press
  **Forget searches** before removing Sunshift, and that an update keeping the same version number needs a restart of
  the bar.

## 1.9.4 (2026-12-10)

- A slider in the panel let go of late: when the panel was long enough to scroll and the pointer strayed up or down
  while dragging, the list took the pointer over, the slider never heard of the release, and its knob followed the
  pointer until the next click. While a slider is dragged the list no longer scrolls; should the pointer be lost
  another way, the drag ends without saving when the list moves or the panel closes, and the wheel does not scroll
  the list under a drag.

## 1.9.3 (2026-12-08)

- From the marketplace review of 1.9.2: `uninstall.sh` makes every copy of a saved `hyprsunset.conf` it puts beside
  the file first, while nothing is removed yet, and checks each one. One that cannot be made (a folder that is not
  writable) stops the uninstall: the copies made so far go, every saved file stays in the install backup, and the
  service runs again if it ran. Before, the copy ran inside the note, so a failed one still printed it, and the saved
  file went with the state folder. Putting a saved file back (`hyprsunset.conf`, the menu file) that fails now says
  where the saved copy stays.

## 1.9.2 (2026-12-06)

- From the marketplace review of 1.9.1: `uninstall.sh` puts the earlier `~/.config/hypr/hyprsunset.conf` back only
  while the file still holds Sunshift's note. A file changed since the install stays as it is, and the earlier one is
  put next to it as `hyprsunset.conf.before-sunshift`, as the install backup is removed.
- An update (`install.sh` or the panel's Set up) no longer loses a `hyprsunset.conf` changed since the install: that
  version is saved in the install backup before the note goes back, so `uninstall.sh` puts back the newest one. The
  file from before Sunshift is never replaced by it, nor is a version saved by an earlier update: `uninstall.sh` puts
  those next to it as `hyprsunset.conf.before-sunshift` (or under a free name beside it). Without a backup, `uninstall.sh` removes Sunshift's note instead of leaving it
  behind.
- An update of an install up to 1.9.1 whose `hyprsunset.conf` is a link no longer loses the settings from before:
  those versions saved the link's content and wrote the note through the link, and the update took that for a change
  of yours. The update says that the linked file still holds the note.
- A `hyprsunset.conf` that is a link (dotfiles) is saved and put back as the same link; its target is never written.
  The command in `~/.local/bin`, the service unit and `hypr/sunshift.lua` also replace a link instead of writing
  through it.
- `uninstall.sh` removes Sunshift's state (`~/.local/state/sunshift`: online searches, the Wi-Fi time stamp,
  calendars, a running pause or hold) also without `--purge`; only the settings in `~/.config/sunshift` stay.
- Suggestions while typing say `--offline` and wait for Set up after a plugin update, like Enter: a program up to
  1.8.1 went online there.
- **Forget searches** can no longer be undone by a cleanup or an online answer still on its way, and an answer that
  arrives after the uninstall makes no new folder.
- The panel offers Set up again when an earlier one was cut off halfway (a power cut), not only after an error.
- When quitting could not reset the colours, the panel keeps saying so instead of "all screens neutral".
- A quick profile keeps its morning when the new place lies several time zones west.
- A search right after OpenStreetMap was switched off no longer reaches it: the panel says what its switch shows
  (`sunshift locate --online --no-osm`) instead of the search reading a setting that was still being saved.
- An online search or a Wi-Fi lookup that ends after `uninstall.sh` brings nothing back: not the state folder with
  the lock file and the saved searches, and not the settings with the place just found.
- `install.sh`, the panel's Set up and `uninstall.sh` run one at a time; a second one says so and changes nothing.
- A menu file that is a link to a file that does not exist is left alone: `install.sh` made that file in the
  dotfiles, and `uninstall.sh` then removed the link. A menu file linked after the install keeps its link.
- `uninstall.sh` keeps the plugin folder of `omarchy plugin add` when you changed something in it (an edited file, a
  file or a commit of your own); it only comes off the bar. A commit counts on any branch or on none, and so does
  work put away with `git stash`. A folder brought up to date with `omarchy plugin update` is removed like a fresh one.
- A quick profile keeps its morning also when a sunrise offset moves that morning across midnight: it no longer ends
  at once or runs a day too long.
- `install.sh` says so when it cannot read the desktop's shortcuts, and sees a taken shortcut also where Hyprland
  reports the key together with its modifiers.
- Place search: a country code after a postal code (`8001, ZA`) gives that country only.
- `uninstall.sh` also keeps the plugin folder when it holds a file git ignores, such as a `config.json` of your own,
  also inside `__pycache__`; only Python's compiled leftovers do not count.
- An online place search outlived by `uninstall.sh` (it waited for the place list) no longer brings the removed state
  folder back, asks the network nothing more, and saves nothing into the folder of a later install; `uninstall.sh`
  waits for an online search still in progress (up to 30 seconds). A request that hangs in the name lookup or while
  connecting sends nothing once its search gave up or Sunshift was removed, and its connection is cut. A search
  still running after those 30 seconds (hanging or stopped) stops `uninstall.sh` before it removes anything, and it
  says so: run it again once the search has ended. The same when the searches' lock file cannot be made; the
  service it stopped then runs again.
- An install after an uninstall of 1.9.1 or earlier, which left the install backup behind, saves the files afresh
  (the old backup is kept as `install-backup.old`), so the next uninstall puts back the newer settings. An update cut
  off while it swapped the program keeps its backup.
- The panel's colour curve has a text for screen readers: the day and night colours with their times, the colour
  planned now and, during a pause or a profile, the colour the screen shows. The day's times are where the day colour
  itself holds, also when the evening colour is close to it.
- README: during Candlelight or Late night the first `Super` + brightness up goes 5 % above the slider's value.
- Switching Wi-Fi location on no longer overwrites settings saved in another window during the lookup (a place chosen,
  Wi-Fi location switched off); the newer settings stay and the switch says so.
- Morning and evening both inside the hour skipped in spring: the night colour now stays, instead of the day colour
  staying until the next morning.
- A Set up clicked while `./install.sh` runs in a terminal no longer leaves "failed" in the panel after that install
  ended well.
- Quattro's indicator list is read as Quattro reads it: the older `indicators` field and entries with settings of
  their own count, and an empty list means the defaults. A night-light indicator that is the only one stays, as
  hiding it brought back all seven. `uninstall.sh` puts the night light back only where Sunshift hid it, not into a
  list made later.
- Switching Wi-Fi location on keeps to its 20 seconds: the place list's index is no longer built while the panel
  waits, but beside it. Until it is ready, the place is named after the time zone's city or by its coordinates.
- Fixed times with an evening after midnight (a day from 08:00 to 01:00): "until tomorrow's evening" is offered and
  ends a day later than "until the evening", also for `sunshift tomorrow` and `sunshift hold … --until tomorrow`.
  An evening at 00:00 sharp counts the same way: tonight's midnight ends today.
- Colours that could not be reset when quitting are said in red and in full, with the command that mends it, and the
  bar icon says so too.
- The panel keeps a change that is still waiting to be saved when it reads the settings again in between: switched
  off, OpenStreetMap stays off for a search right after, also while another command runs.
- `uninstall.sh` stops the service once more after waiting for an online search: the night-light key or the bar's
  menu could have started it again, and it went on running without its unit. One that does not stop stops the
  uninstall before anything is removed.
- The service says "colours not reset" also when it is stopped by systemd while hyprsunset does not answer, not only
  after `sunshift quit`.
- An online search tells a state folder made anew by a later install from its own also on file systems that reuse a
  removed folder's number at once (ext4): it keeps its folder open while it runs.
- A damaged saved online answer is asked again instead of breaking that search. None of Sunshift's lock files (settings,
  pause, service, place list, online searches) is emptied or opened through a link put in its place; `uninstall.sh`
  stops before any change when one is a link, and the panel's Set up log replaces a link instead of writing through it.
- `uninstall.sh` also removes the program and panel an update cut off had staged (`~/.local/share/sunshift.new`,
  `~/.config/omarchy/.sunshift.panel.new`), and keeps the plugin folder of `omarchy plugin add` also when an edit of
  yours is hidden from `git status` (`--skip-worktree`, `--assume-unchanged`).
- Smaller things: the daemon's last status write cannot fail its shutdown, `sunshift` without `omarchy-shell` gives a
  message instead of a traceback, an empty `XDG_RUNTIME_DIR` counts as unset for Hyprland's socket too,
  `uninstall.sh` asks once for a panel whose folder is gone, and one reading of the panel takes its date from one
  moment.
- The first search prepares the place list about a fifth faster: names in plain ASCII skip the accent folding
  (the index it builds is the same, row for row).
- Tests: the index tests run on a small made-up list in the shipped format instead of building the real one
  eleven times, and they no longer touch the cache folder of the user who runs them.
- The panel, the keys and suggestions while typing start faster (here `sunshift status` 80 -> 56 ms, suggestions
  103 -> 64 ms): the program is compiled at install and imported by the `sunshift` command, modules only the service
  or the network needs are loaded where they are used, and opening the place list no longer loads the web modules.
  `sunshift --help` names itself `sunshift`.
- The service does less while nothing changes: it works out the days' mornings and evenings again only when the
  settings, the date or the time zone changed, not three times a second (here 10 to 20 % less processor time when
  idle with sun times).

## 1.9.1 (2026-12-05)

- A pause until the evening ends at the evening of the day it was meant for. When the evening was moved to a time
  that had already passed, the pause lasted until the next day's evening; one that had ended came back when the
  evening was set later.
- From the marketplace review of 1.9.0: the panel's search on Enter says `--offline`, so an older Sunshift program
  that the panel's update has not reached yet refuses it instead of going online, and the panel asks for Set up first.
  Place searches and the Wi-Fi lookup end after 20 seconds in all, also when a server answers very slowly, and follow
  no redirect to another address. `uninstall.sh` removes nothing when systemd cannot confirm that the service stopped
  or while the panel's Set up is running.

## 1.9.0 (2026-12-04)

- **Hold** a colour of your own: pick 1800 to 6500 K on a slider and keep it day and night for 15 minutes, an hour,
  three hours, until the next sunset, until tomorrow's sunset, or until you let go, the same choices as a pause.
  +5 min and +1 hour extend it, moving the slider changes the colour and keeps the end, **Let go** ends it. A pause
  still wins; a profile and a hold take each other's place. From a terminal: `sunshift hold`.
- With sun times the fades can follow **twilight**: the evening from sunset until civil dusk, the morning from civil
  dawn until sunrise (`"twilight": true`). Days without civil twilight keep the Fade minutes. The saved sun calendars
  are made again once, now with dawn and dusk.
- While a colour is held for a time, the panel counts it down like a pause; with twilight fades the Fade slider says
  how long today's evening fade lasts, and the schedule names dawn and dusk beside sunrise and sunset.
- The README starts with a short overview; the full description moved to **In detail**.

## 1.8.8 (2026-12-04)

- The location search on Enter stays on this computer also when the place list finds nothing: the typed text goes to
  Open-Meteo (and OpenStreetMap, if switched on) only when you press **Search online**, which the panel now offers after
  such a miss. `sunshift locate` without `--online` no longer goes online either.

## 1.8.7 (2026-12-03)

- **Show hints** shows every note whole, with no **More** to click; showing or hiding them no longer prints "Hints
  shown" or "Hints hidden".

## 1.8.6 (2026-12-03)

- **Show settings** is a button between **Quit Sunshift** and **Show hints**; schedule, colours and location unfold right
  under the three buttons.

## 1.8.5 (2026-12-02)

- **Settings** sit at the very bottom of the panel, below Quit, folded or not; unfolding them scrolls them into view.

## 1.8.4 (2026-12-02)

New:

- The curve in the panel has a point every 5 minutes instead of 15, so a short fade looks as short as it is. During
  a pause or a profile a ring marks where the screen really is.
- The header of the brightness slider says when a profile dims the screen instead ("now 60 % · Candlelight").
- The bar's tooltip names the app that pauses Sunshift ("paused (mpv in front)"); after **Quit Sunshift** the panel
  shows the off sign as the bar does.
- Wi-Fi location names the nearest town of the place list ("Near Munich · Wi-Fi") instead of coordinates wherever the
  main city of the time zone is far.
- `sunshift` without a command opens the panel through the shell, on the screen in use.
- Schedule, colours and location are folded under **Settings** whenever the panel opens (open by themselves while sun
  times still need a place), so pause, profiles, apps and Quit fit on a small screen.
- Wi-Fi location and the weather suggestion take the time zone of the town found, also on a trip with the laptop still
  on home time; the panel then says how far the place's clock is from this computer's.

Faster and lighter:

- The index of the place list lives in `~/.cache/sunshift` and is named after the list's content: an update that
  ships the same list no longer builds it again. The first search after an install waits for it with "Preparing the
  place list" instead of ending as a connection problem.
- The open panel reads its data every 30 seconds instead of every 3, and at once when the status changes; working
  it out takes about a third of the time.
- The service keeps its status in the session's runtime folder (in memory) instead of writing it to the disk every
  5 seconds.
- After the laptop slept, the screen fades to the evening colour in a few seconds, smoothly, instead of in steps of
  150 K a second for half a minute.

Fixed:

- The panel names Omarchy's colours in full (`Commons.Color`), as Omarchy's check asks for Qt 6.12, where QtQuick
  brings a `Color` type of its own (`qt612-unqualified-color`); the curve is drawn again when only the theme's accent
  colour changes.
- Searching nearby places across the date line (Fiji, Samoa) works.
- "Choose a location on the Location tab first" names the panel's **Location** section; there are no tabs.
- The manifest names the bar section beside the clock as `centerEnd`, where Omarchy 4.5 already put `center`, as the
  marketplace's check for Omarchy 4.5 / 4.6 asks.

## 1.8.3 (2026-12-01)

New:

- The part after a comma is understood in other languages too, without the network: "Zürich, Schweiz",
  "Frankfurt, Hessen", "Paris, Frankreich". The place list now brings the other names of countries and regions.

Fixed:

- Postal codes with a part of letters only are found without the network: Malta ("VLT 1117"), Irish Eircodes
  ("D02 TYKP") and Bermuda ("HM 11").
- A postal code of a country whose codes are all merged in the list (Micronesia) is found there, not only abroad.
- Two places of the same name in the same region (Richmond near London and in North Yorkshire) both show up; the
  smaller one carries its position.
- Saved online searches older than 30 days are also removed by the running service, for people who never open
  the panel again; **Forget searches** stops a search still running, so it cannot save its answer afterwards.
- Typing on in the location search stops a search for the text before, instead of blocking suggestions and Enter
  for up to 20 seconds.
- A fixed morning inside the hour the clocks skip in spring starts when they jump, instead of an hour later, where it
  could fall after the evening and leave no day at all.

- When Enter already asked the network because the place list found nothing, the panel no longer offers
  **Search online** again, which only repeated the same answer.
- **Search online** without a working connection now says the search is unavailable, instead of showing the list's
  places again as if the network had answered.
- Saved online searches older than 30 days are removed whenever the file is read, not only when a new online search
  is saved, so they also leave for people who search only offline afterwards.

## 1.8.2 (2026-12-01)

New:

- The location search works the same in every country, without the network. Sunshift brings a place list (GeoNames:
  172,220 places of 1,000 people or more in 246 countries, and postal codes of 123 countries). It finds names in the
  local language and in widely used ones (München, Munich, Мюнхен, 東京), postal codes typed with or without spaces
  ("SW1A 1AA", "1012 JS", "K1A 0B1", "100-0001"), and "Springfield, Illinois" picks one of many places of the same name.
- Suggestions while typing come from that list only, postal codes included, so nothing typed leaves the computer
  before Enter. Enter searches the list too; the network (Open-Meteo) is asked only when the list finds nothing, or
  with the new **Search online** button.
- OpenStreetMap's Nominatim is off by default and can be switched on in the search ("Online search also asks
  OpenStreetMap") or with `sunshift set '{"osm_search": true}'`. All Sunshift processes together keep to one request a second.
- **Forget searches** (and `sunshift locate --forget`) removes the saved online searches. Only answers from the
  network are kept now.
- A new preview image for the plugin marketplace shows at a glance that Sunshift is a blue-light filter.
- The time zone of a search result is always found on the computer. Before, a result in a country with several
  time zones sent its coordinates to Open-Meteo.

Fixed:

- Typing on in the location search hides the results for the text before at once, so none of them can be chosen by click or key.
- A location search gives up after 20 seconds with a message, instead of showing "Searching …" for minutes.
- Switching Wi-Fi location off ends a lookup that is still running. The panel and README say that a failed try is
  repeated every 15 minutes.
- When the setup started from the panel fails after the files were copied (for example when the service cannot start),
  the panel shows **Set up Sunshift** and the error again instead of nothing.
- `uninstall.sh` says so and stops when systemd does not stop the service, instead of reporting "removed".
- "Quit Sunshift" says "all screens neutral" only after hyprsunset confirmed it, and otherwise how to fix it.
- Starting Sunshift no longer takes the status of a Sunshift that just died as proof that it runs.
- A fixed morning or evening between 02:00 and 03:00 ramps once on the nights the clocks change, not twice or never.
- The installer writes the menu file through a temporary file with a random name and removes it on failure.
- The installer tests run on GitHub too.
- README: what "Brighter" does during a dimming profile, what happens to the window title, what `--status`
  means by `enabled`, what happens to changes in `hyprsunset.conf`, and the tested versions of Omarchy and hyprsunset.

## 1.8.1 (2026-11-29)

Fixed:

- The manifest names `center` as the default place in the bar, the value the Omarchy plugin marketplace accepts
  (it rejected `centerBegin`). After `omarchy plugin add … --enable` the icon now starts right of the clock;
  an icon that is already in the bar stays where it is.

## 1.8.0 (2026-11-29)

New:

- Sunshift can be added with `omarchy plugin add https://github.com/passport0819/sunshift.git`. The panel then
  offers **Set up Sunshift**, which runs `install.sh` from the plugin's folder, so Sunshift replaces Omarchy's night
  light as before. After `omarchy plugin update passport0819.sunshift` the same button brings the service to the new version.
- `install.sh` and the plugin share one panel: with the plugin added, `install.sh` puts no second icon in the bar
  and removes the one of an earlier install, at the same place.
- `uninstall.sh` is also installed in `~/.local/share/sunshift/`, so Sunshift can be removed after
  `omarchy plugin remove passport0819.sunshift` or without the cloned folder; it also takes away the plugin folder.

## 1.7.3 (2026-11-29)

Fixed:

- Scrolling the panel no longer moves the sliders the pointer passes: the wheel over a slider scrolls the panel.
  Sliders move by dragging or clicking.
- Typing on while a slow location search runs no longer fills the list with results for the old text; the new text
  gets suggestions instead. Closing the search and opening it again at once no longer says "Location search failed."
- After choosing a location or pressing Cancel, Esc and Tab close and switch the panel again.
- When Sunshift has stopped unexpectedly, the bar's tooltip says "not running · Right-click: start", and starting it
  with a right-click is confirmed. "Start Sunshift" reports an error pointing to `journalctl --user -u sunshift`
  when the service does not come up within five seconds, instead of saying it is on again.
- Before the panel has loaded, the Wi-Fi location switch no longer shows "Off" for any setting.
- `sunshift pause 30` and `sunshift extend 15` use the 30 or 15 minutes instead of an hour; any other value after a
  pause command is an error instead of being ignored.
- A settings file that exists but cannot be read, or is not text, is reported with its path instead of counting as the defaults, so
  the next change no longer writes over it.
- A place search no longer remembers a result for 30 days when one of its two search services did not answer;
  results remembered by earlier versions are asked for again.
- A cut-off answer from a search service no longer ends the whole search; the other service still delivers. When one
  service is down and the other finds nothing, the search says it is unavailable instead of "No results". A cut-off
  answer from the Wi-Fi location gives its usual message.
- `./uninstall.sh --help` or a mistyped option no longer uninstalls Sunshift; it shows the usage (`./install.sh`
  likewise).
- uninstall.sh removes Sunshift's line in `hyprland.lua` even after it was edited or written without brackets, install.sh no longer counts a
  commented-out line (also in a `--[[ ]]` block) as present, and uninstall.sh finishes with a note when the menu file
  cannot be rewritten.

Faster:

- Slow fades now really call hyprctl about a quarter as often (1.7.2 said so, but the saving never took effect): the
  exact end colour arrives with the reassertion every 10 seconds.

Changed:

- "Change" under Location selects the text of the search before, so typing replaces it.
- The panel's grey notes are one short sentence each; a click on "More" unfolds the rest. "Hide hints" at the
  bottom takes them all away (`hints` in the settings). What is sent stays in sight while you search for a place and
  while Wi-Fi location is on.
- Astral is shipped with only the three modules Sunshift uses (about 94 KB less); sun times are unchanged.
- The installer no longer cleans up after the one-day version 1.2; `bin/sunshift` in the source folder is gone
  (install.sh writes the command).
- The README lists every tool the installer needs and describes the backup and the sun calendar (this year and the
  next) as they work.
- A too long or negative `--minutes` exits with code 1 and a `sunshift:` message.
- Tests: 336 instead of 272, and the daemon tests no longer wait for the status heartbeat; checks run on
  Python 3.14, once per pull request.

## 1.7.2 (2026-11-28)

Fixed:

- An invalid value in the settings file no longer keeps a processor core busy; the panel shows the error.
- A settings file with a JSON syntax error is reported instead of being read as the defaults and overwritten.
- After a crash, the panel offers "Start Sunshift", and the shortcut and right-click start it again; "Quit" always
  leaves Sunshift stopped.
- A changed system time zone is noticed by the running daemon.
- The pause for apps and full screen also works while Hyprland's event socket is missing.
- Sunrise and sunset alternate next to polar day and night, also with a fixed evening after midnight or an early
  fixed morning.
- The one day a year without sun times between about 40° and 135° east (Astral missing a sunrise that crosses
  midnight UTC) has sun times again.
- A postal code is searched again in another country instead of coming from the cache.
- Scrolling the panel cannot leave its top cut off when a message goes away.
- Panel: clicks wait for the first load, a closed location search says nothing later, a search text starting with
  "-" is a text, and a process that ends after its message no longer blocks later clicks.
- uninstall.sh removes the require line however it is formatted, brings back Omarchy's night light indicator on a
  fresh install, and goes on when systemd cannot reload. install.sh refuses to run from its own program folder.
- Empty XDG_CONFIG_HOME and XDG_STATE_HOME mean the default folders; a linked settings file stays a link.
- Failing commands exit with code 1; odd answers from web services give a message, not a traceback.
- A pause lasts at most 7 days (0 minutes: until you resume).

Faster:

- The status file is written when it changes and every 5 seconds, not every second. The backlight is read five times
  a second only while there is dimming to end. Slow fades call hyprctl about a quarter as often.
- Commands start about 12 ms faster: the sun calculation is loaded only to build a new calendar.
- Old calendars and search entries older than 30 days are removed.

Tests:

- The daemon tests run on GitHub Actions too, and the workflow runs shellcheck.

## 1.7.1 (2026-11-28)

New:

- `sunshift app list` prints the apps that pause Sunshift, one window class a line.

Changed:

- After "Add the app in front", the message names the app that was added, or says it is already on the list.
- The panel's messages stay at its lower edge, outside the scrolling part. They used to sit at the end of the list,
  below the screen's edge on a tall panel, so a click seemed to get no answer.

Fixed:

- The distance check between two places cannot fail on points at opposite ends of the earth.
- The profile buttons show in the panel. Since 1.5.0 the section could hide itself for good when the panel's first
  read was still empty, so the quick profiles were reachable only from the command line.

## 1.7.0 (2026-11-27)

New:

- Pause in full screen: turned on in the panel (or `"pause_fullscreen": true`), the filter steps aside while a window
  fills the screen (`Super` + `F`). Full width and Omarchy's screensaver do not count. Only the window's class and
  full-screen state are read.
- Pause for apps in the panel: the list, a Remove for each app, and "Add the app in front" (also `sunshift app add`),
  which adds the app used last before the panel opened. Its window class is read only on that click.
  `sunshift app remove <class>` takes one app off the list.

## 1.6.0 (2026-11-27)

New:

- Location search in the panel: Down and Up pick a result, Enter takes it, without the mouse.
- A quick profile follows a moved morning: change the morning time (or the place, with sun times) while it runs,
  and it ends at the new morning, or at once if that has passed. A profile that is already over stays over.

Changed:

- `install.sh` waits up to a minute in all for a busy bar. If the icon is saved but the bar has not answered yet, it
  says so calmly instead of reporting that the bar does not answer.
- The mouse over a search result picks it like the arrow keys, so only one row is lit; the list scrolls to the
  picked result, and Esc in the search hands the keys back to the panel.

Fixed:

- Moving the Brightness slider while Candlelight or Late night was being chosen could end the new profile's dimming.
- Suggestions while typing wait for the typing pause also right after a lookup, instead of asking again at once.

## 1.5.0 (2026-11-27)

New:

- Quick profiles: Reading, Movie, Candlelight and Late night, from the panel or `sunshift profile`, until the
  next morning, without changing the schedule. The bar icon and tooltip show the profile in use. Changing the
  brightness during Candlelight or Late night (slider, keys, turning the screen up) ends only the profile's
  dimming; its colour stays.
- The bar icon's tooltip names the brightness while it is below 100 %.
- Moving the Day or Night temperature slider is followed at once, like the Brightness slider.

Changed:

- `Super` + brightness down during a timed pause ends the pause and dims. After "Quit Sunshift" the
  Super + brightness keys do nothing (before, they changed the slider and showed the display).
- Sunshift stops within a fraction of a second, and dimming left behind by a crash is undone at once.
- A pause or profile chosen in the panel is followed within a fifth of a second instead of up to a second.
- Each `sunshift` call starts quicker: the network modules load only for a place search or Wi-Fi location.
- `uninstall.sh` no longer waits 20 seconds for the bar when `shell.json` is broken.

Fixed:

- `install.sh` works when the data folder's path contains a backslash, a double quote or a `$`.
- A failed panel action (for example extending a pause that just ended) shows its error, never the success text.
- Turning Wi-Fi location on asks BeaconDB once, not twice within a second.

Tests:

- The service tests take about 23 s instead of about two minutes (`SUNSHIFT_FADE_SPEED`, set only by the tests).
- The install tests run side by side, each in a home of its own, and the programs the tests start keep their
  compiled code in a folder of the test run.

## 1.4.2 (2026-11-26)

Fixed:

- One broken value in `config.json` (a hand edit, a file from a newer version) no longer blocks every
  change: the panel, `sunshift set` and the Super + brightness keys can fix it again.
- `uninstall.sh` finishes when Omarchy's `shell.json` cannot be read, and says what to put back by hand.
- `install.sh` says so when `~/.config/hypr/hyprland.lua` is missing, since then nothing loads Sunshift's
  shortcuts.
- A long place name is cut short in the panel instead of running into the SCHEDULE header.
- Wi-Fi location also understands access point addresses written in lowercase.
- The panel and the README say that a postal-code search also sends the country code of your time zone.
- The tests no longer show Omarchy's on-screen display on the screen of whoever runs them.

## 1.4.1 (2026-11-26)

Fixed:

- The brightness-up key ends the dimming also when the laptop screen is already at full brightness. Before, it
  only did so from 50 to 95 %, because at 100 % the screen cannot get brighter and Sunshift did not notice the key.
  Omarchy's own key stays as it is; Sunshift listens to it as well. Not while an external monitor has the focus,
  since the key then turns up that monitor. Run `./install.sh` again to get it.

## 1.4.0 (2026-11-26)

Changed:

- Brightness (formerly "Night brightness") dims day and night, not only along the night schedule.
  A pause still brings full brightness.

New:

- `Super` + brightness keys make the picture 5 % darker or brighter (`sunshift brightness down|up`), with
  Omarchy's on-screen display. Left out when those keys are already taken.
- Turning a laptop's own screen up past half brightness ends the dimming at once, without a fade, and sets the
  slider back to 100 % until you move it again. External monitors (DDC/CI, Apple displays) do not.
- The slider and the keys take effect right away, with the quick fade used for pauses.

## 1.3.0 (2026-11-25)

New:

- Night brightness: dim the screen below its own minimum along with the schedule (off by default).
- Pause while listed apps are in front (`pause_apps`).
- The first location suggestion comes from Omarchy's weather setting when there is one. No network.
- Tests (`tests/run.sh`), this changelog, `sunshift --version`.

Changed:

- The shortcut is now `Super + Alt + N`. `Super + Ctrl + N` opens Omarchy's network panel again.
- The fade can be set in steps of 5 minutes, from 5 minutes on.

Fixed:

- Sun times work everywhere: Iceland, Greenland, Alaska and northern Canada were refused, and so were
  places far from the computer's own time zone. Wi-Fi location abroad takes the time zone of the place.
- `omarchy-toggle-nightlight` really reaches Sunshift, and its `--status` no longer reports a stopped or
  failing Sunshift as on.
- Both night-light entries in the current Omarchy menu lead to Sunshift.
- The installer copes with comments in the menu file and with another `XDG_DATA_HOME`.
- A Wi-Fi location refresh and a change in the panel no longer overwrite each other.
- `omarchy-shell sunshift pause 0` pauses until you resume, not for an hour.
- The installer waits for a bar that is busy instead of stopping halfway.
- Uninstalling puts the night-light indicator back in its place.
- The time marker stays on the curve on days when the clocks change.
- Networks ending in `_NOMAP` in capitals are skipped too, and names ending in a backslash are understood.
- A damaged search cache no longer breaks the location search; a search in a country with many time zones
  asks for all of them at once.
- No short "not running" warning after a monitor is plugged in; quitting ends a running Wi-Fi lookup.
- Dutch postal codes are recognized.

## 1.2.0 (2026-11-25)

- Takes the night light's place in the bar and takes over Omarchy's night-light command.

## 1.1.0 (2026-10-26)

- Pausing and plugging in a monitor reset every screen; "Quit Sunshift".

## 1.0.0 (2026-10-05)

- First release.
