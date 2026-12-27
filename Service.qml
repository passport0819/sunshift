import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import "ServiceLogic.js" as Logic
import "Registry.js" as Registry

// Sunshift's service in the bar. It runs Sunshift's program (share/sunshift.py) as a child of the bar, so nothing
// is installed outside the plugin's folder: no background service of the system, no command in the home folder.
//
// - The background process (`daemon`) keeps the schedule. It is started with the bar and started again when it
//   dies, later each time it fails in a row; "Quit" ends it until Start or the next login. After
//   `omarchy plugin update` it notices the new version on disk, ends with its own code and is started again at once.
// - Omarchy hands its own night light over to this plugin (manifest: clonedFrom omarchy.nightlight), so the
//   `nightlight` target is answered here: the night-light key and the menu entries pause and resume Sunshift.
// - `omarchy-shell passport0819.sunshift <command>` reaches the program's commands (see the README).
// - After an update from Sunshift 1.9.x, "Finish the update" in the panel runs migration/finish-update.sh from here.
//
// What it decides is in ServiceLogic.js, where the tests can run it.
Item {
  id: root

  // Injected by the bar.
  property var shell: null
  property var manifest: null

  readonly property string pluginId: Logic.PLUGIN_ID
  // Answers for people in the language picked under Setup > Language (Strings.qml); JSON answers stay English.
  Strings { id: words }
  readonly property string here: decodeURIComponent(Qt.resolvedUrl(".").toString().replace(/^file:\/\//, ""))
  // -P keeps the current folder out of Python's search path; run.py adds the program's own.
  readonly property var program: ["/usr/bin/python3", "-P", root.here + "share/run.py"]
  readonly property string stateDir: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/sunshift"
  // Keep the command ready even if the plugin folder disappears before teardown.
  readonly property var removalCommand: Logic.removalCommand(root.stateDir)
  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") && Quickshell.env("XDG_RUNTIME_DIR").startsWith("/") ? Quickshell.env("XDG_RUNTIME_DIR") + "/sunshift" : root.stateDir

  // The bar's own night-light indicator reads `enabled` from whoever took the night light over. Sunshift's icon
  // already shows its state, so that indicator stays in its quiet form instead of showing the same thing twice;
  // `nightlight status` says what is going on. Its click sends the opposite of `enabled`, so always "on": Omarchy's
  // indicator is the only caller of setNightlight, and a click there pauses and resumes in turn, whatever it sends
  // (release audit 14.12., A09). The commands `nightlight enable` and `disable` come through the IPC target below.
  readonly property bool enabled: false
  function setNightlight(value) { root.nightlight("toggle") }

  // ------------------------------------------------------------ state
  property string statusText: ""
  property real now: Date.now() / 1000
  readonly property var view: Logic.view(root.statusText, root.now, daemon.running)
  readonly property bool running: root.view.running
  readonly property bool daemonRunning: daemon.running  // the panel's word for "the status is current"
  readonly property bool stopped: root.view.stopped
  readonly property bool paused: root.view.paused

  property bool wanted: true          // false once the plugin is switched off: nothing is started any more
  property int failures: 0            // starts in a row that ended by accident
  property real startedAt: 0
  property bool coloursLeft: false    // the last process ended without resetting the colours (an update, a crash)
  property string check: ""           // what migration/check.sh said: service, leftovers or nothing
  property bool checked: false
  property bool startPending: true    // the background process is still to be started once the check allows it
  property bool ownsNightlight: true  // false while Omarchy's own night light still answers its commands
  property bool finishing: false      // "Finish the update" is running
  property string updateError: ""
  property var updateNotes: []        // the notes of the last run of the update's script, for the panel
  // What "Show what will change" asked finish-update.sh --preview (ServiceLogic.updatePlan): the steps it would take,
  // what stays and why, or the error the real run would stop at. Nothing is changed by asking.
  property bool planning: false
  property bool planned: false        // an answer is in
  property var planSteps: []
  property var planNotes: []
  property string planError: ""
  property var last: ({ command: "", ok: true, code: 0, output: "", error: "" })  // for `result`
  // What the panel shows at its top (ServiceLogic.updateState).
  readonly property string update: Logic.updateState({ service: true, finishing: root.finishing, error: root.updateError, check: root.check, checked: root.checked, ownsNightlight: root.ownsNightlight, newVersion: root.newVersion })
  // The version this running service was loaded with; the manifest is handed over anew after `omarchy plugin update`.
  property string loadedVersion: ""
  // The version in the plugin's folder, read from share/VERSION (watched: an update replaces it); "" until read.
  property string diskVersion: ""
  // A version in the folder that is not the loaded one, from share/VERSION or the manifest ("" when they agree).
  readonly property string newVersion: Logic.newerVersion(root.loadedVersion, root.manifest ? root.manifest.version : "", root.diskVersion)
  readonly property bool restartNeeded: root.newVersion !== ""
  FileView {
    id: versionFile
    path: root.here + "share/VERSION"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: root.diskVersion = text().trim()
    onLoadFailed: root.diskVersion = ""
  }
  onManifestChanged: if (root.loadedVersion === "" && root.manifest && root.manifest.version) root.loadedVersion = String(root.manifest.version)

  function readStatus() { root.now = Date.now() / 1000; statusFile.reload() }
  // For an answer that cannot wait for the next read.
  function freshView() {
    statusFile.reload()
    statusFile.waitForJob()
    root.now = Date.now() / 1000
    return Logic.view(statusFile.text(), root.now, daemon.running)
  }

  FileView {
    id: statusFile
    path: root.runtimeDir + "/status.json"
    watchChanges: true
    blockLoading: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: { root.now = Date.now() / 1000; root.statusText = text() }
    onLoadFailed: { root.now = Date.now() / 1000; root.statusText = "" }
  }
  // The status is written when it changes, and the watcher above reads it within milliseconds (tried 15.12. with
  // Quickshell: made, replaced, removed and made again). This keeps `now` current for the age of a status that no
  // process of this bar writes. The file itself is read again only while it is missing, because a folder that is
  // not there yet cannot be watched, and otherwise every 30 seconds in case the watcher stops. Up to 2.0 it was read
  // every 2 seconds besides the watcher, and the panel read it once more (Astra on 2.0, A17 idle).
  property int ticks: 0
  Timer { interval: 2000; running: true; repeat: true; onTriggered: root.tick() }
  function tick() { root.now = Date.now() / 1000; if (Logic.readDue(root.statusText, ++root.ticks)) statusFile.reload() }

  // ------------------------------------------------------------ the background process
  function startDaemon(resume) {
    restartTimer.stop()
    if (daemon.running || !root.wanted || !Logic.mayStart(root.check)) return
    daemon.resume = !!resume
    daemon.running = true
  }

  Process {
    id: daemon
    property bool resume: false
    command: root.program.concat(["daemon", "--child"], daemon.resume ? ["--resume"] : [])
    onStarted: { root.startedAt = Date.now(); root.coloursLeft = false }
    onExited: function(exitCode, exitStatus) {
      root.coloursLeft = !(exitStatus === 0 && exitCode === 0)  // 0: Quit or the end of the session, reset by itself
      var next = Logic.afterExit({ code: exitStatus === 0 ? exitCode : -1, wanted: root.wanted && Logic.mayStart(root.check), failures: root.failures, ranMs: Date.now() - root.startedAt })
      root.failures = next.failures
      if (next.restart) { restartTimer.interval = next.delayMs; restartTimer.restart() }
      root.readStatus()
    }
  }
  Timer { id: restartTimer; onTriggered: root.startDaemon(false) }

  // Start after Quit, or after the process died: from the panel, a right-click, the key or a command.
  function start() {
    root.failures = 0
    if (daemon.running) return
    root.startDaemon(true)
  }

  // ------------------------------------------------------------ commands
  // Each command is a process of its own: key presses repeat faster than Python starts, and the program's own
  // locks keep them in order.
  Component {
    id: runner
    Process {
      id: job
      property string name: ""
      property var parts: ({})
      property var done: null
      property string input: ""
      stdinEnabled: true
      onStarted: { job.write(job.input); job.stdinEnabled = false }
      function arrived(part, value) {
        job.parts[part] = value
        if (!("out" in job.parts && "err" in job.parts && "code" in job.parts)) return
        var result = Logic.result(job.name, job.parts.out, job.parts.err, job.parts.code)
        root.last = result
        root.readStatus()
        if (job.done) job.done(result)
        job.destroy()
      }
      stdout: StdioCollector { waitForEnd: true; onStreamFinished: job.arrived("out", text) }
      stderr: StdioCollector { waitForEnd: true; onStreamFinished: job.arrived("err", text) }
      onExited: function(exitCode) { job.arrived("code", exitCode) }
      // A command that could not start leaves parts out: filled in after a while, so it still ends.
      onRunningChanged: if (!running) settle.restart()
      property Timer settle: Timer {
        interval: 2000
        onTriggered: {
          var missing = [["out", ""], ["err", words.t("Sunshift's program could not be started.")], ["code", -1]]
          for (var i = 0; i < missing.length; i++) if (!(missing[i][0] in job.parts)) { job.arrived(missing[i][0], missing[i][1]); if (i === 2) return }
        }
      }
    }
  }

  // Runs the program with these arguments; done(result) is called when it has ended. One command at a time, in the
  // order they came: started together, the processes took the program's locks in whichever order Python got there,
  // so a resume pressed right after a pause could run first and the pause win (Astra on 2.0, open risks). A location
  // search runs apart (Logic.apart): it may take half a minute and must not hold up a key. A command still running
  // after 30 seconds no longer holds up the next one.
  // Taking back a consent (Wi-Fi location or the online search switched off) does not wait in the queue either: the
  // switching-on before it may be running its first lookup, for up to 20 seconds, and would have sent by the time the
  // "off" got its turn (F-302). It starts at once, beside whatever runs; what switches the same consent on and still
  // waits is dropped; and the queue waits for it, so a switching-on that comes after it is saved after it. Switched
  // off along with other settings, the "off" alone goes ahead and the whole command keeps its place in the queue.
  property var jobs: []
  property int jobRunning: 0          // the number of the command the queue waits for; 0: none
  property int jobCount: 0
  property int withdrawing: 0         // consents being taken back right now: the queue waits for them
  property int withdrawRound: 0       // goes up when the queue gives up waiting: an answer after that counts for nothing
  function run(name, args, done) {
    // Every way in (the panel, the bar's commands, the keys, Omarchy's night light): a command that ends the preview
    // in the program also drops the one waiting here (release audit 14.12., A08).
    if (Logic.endsPreview(args[0])) root.dropPreview()
    var keys = Logic.revokedKeys(args)
    if (keys.length && root.withdraw(name, args, keys, done)) return
    if (Logic.apart(args)) { root.launch(name, args, done || null); return }
    root.jobs = root.jobs.concat([{ name: name, args: args, done: done || null }])
    root.nextJob()
  }
  // Starts the "off" of these consents at once. Returns whether that was the whole command.
  function withdraw(name, args, keys, done) {
    var whole = Logic.onlyRevokes(args, keys), left = Logic.withoutGrants(root.jobs, keys)
    root.jobs = left.jobs
    // Whoever waits for the answer of a switching-on dropped here gets the program's own, as if it had run after.
    left.dropped.forEach(function(job) { if (job.done) job.done(Logic.result(job.name, "", Logic.WITHDRAWN, 1)) })
    var round = root.withdrawRound
    root.withdrawing++
    withdrawLimit.restart()
    root.launch(name, Logic.revokeArgs(args, keys), function(result) {
      // Given up on after 30 seconds, it must not take the place of a newer one still running.
      if (round === root.withdrawRound) {
        root.withdrawing--
        if (root.withdrawing === 0) withdrawLimit.stop()
      }
      if (whole && done) done(result)
      root.nextJob()
    })
    return whole
  }
  function nextJob() {
    if (root.withdrawing > 0 || root.jobRunning !== 0 || root.jobs.length === 0) return
    var next = root.jobs[0], number = ++root.jobCount
    root.jobs = root.jobs.slice(1)
    root.jobRunning = number
    jobLimit.restart()
    root.launch(next.name, next.args, function(result) {
      if (root.jobRunning === number) { root.jobRunning = 0; jobLimit.stop() }
      if (next.done) next.done(result)
      root.nextJob()
    })
  }
  Timer { id: jobLimit; interval: 30000; onTriggered: { root.jobRunning = 0; root.nextJob() } }
  // The same patience for a revoke that hangs: the keys, the wheel and the pause go on after it.
  Timer { id: withdrawLimit; interval: 30000; onTriggered: { root.withdrawRound++; root.withdrawing = 0; root.nextJob() } }
  function launch(name, args, done) {
    var job = runner.createObject(root, { name: name, done: done })
    var over = Logic.overStdin(args)
    job.command = root.program.concat(over.args)
    job.input = over.input
    job.running = true
  }

  // A command from the bar: "ok" once it is on its way, or how to use it. What it said is under `result`.
  function send(name, args) {
    var found = Logic.command(name, args)
    if (found.error) return words.localize(found.error)
    // The right-click, the key and `toggle` start Sunshift again after Quit, or when its process died.
    if (name === "toggle" && !root.freshView().running) { root.start(); return "ok" }
    // When it was asked for: a consent switched on, waiting here behind one that takes it back, must not win over
    // it, and one switched on after it must (F-302). Only `set`: a preview or wheel step sent here goes by the
    // moment its process starts, so one a script sends right after a pause still shows over that pause (F-303).
    if (name === "set") found.args.push("--asked", String(Date.now() / 1000))
    root.run(name, found.args)
    return "ok"
  }

  // ------------------------------------------------------------ preview and the wheel
  // A dragged colour slider asks for a preview many times a second, and the wheel over the bar icon turns in quick
  // steps: one process at a time, then the latest colour (or the steps that came meanwhile, added up while they go
  // the same way). The panel ends the preview once the slider is let go; the program ends it itself 10 seconds after
  // the last colour, also when the panel closes or the bar restarts.
  property var previewQueue: Logic.idle()
  property var stepQueue: Logic.idle()

  // When the colour waiting (or the one about to run) was asked for: the program leaves it out when a pause, a
  // profile, a hold or Quit came after it, also one still on its way (release audit 14.12., A08).
  property real previewAsked: 0
  function showPreview(kelvin) { root.previewAsked = Date.now() / 1000; root.previewNext(Logic.enqueue(root.previewQueue, Math.round(kelvin), false)) }
  // The slider was let go: the same way, so the end comes after every colour shown before it and before any after it.
  function endPreview() { root.previewAsked = Date.now() / 1000; root.previewNext(Logic.enqueue(root.previewQueue, "off", false)) }
  // A command that ends the preview in the program: the one waiting here must not start after it (review 13.12., F-005).
  // The wheel's steps waiting here go as well: they were turned under what the wheel did before (by day it holds a
  // colour, during a pause it changes the evening colour) and would do something else after it (F-303). The step
  // already running is still counted, and its answer is the colour that shows beside the icon.
  function dropPreview() {
    root.previewQueue = Logic.drop(root.previewQueue)
    root.stepQueue = Logic.drop(root.stepQueue)
    // The first physical step may have left stepQueue but still be waiting for a process (F-403).
    // Only physical steps carry --asked. Their callback owns the busy flag and will never run now.
    var kept = root.jobs.filter(function(job) {
      return !((job.name === "warmer" || job.name === "cooler") && job.args.indexOf("--asked") >= 0)
    })
    if (kept.length !== root.jobs.length) {
      root.jobs = kept
      root.stepQueue = Logic.idle()
    }
  }
  function previewNext(step) {
    root.previewQueue = step.q
    if (step.send !== null) root.run("preview", ["preview", String(step.send), "--asked", String(root.previewAsked)], function() { root.previewNext(Logic.dequeue(root.previewQueue)) })
  }

  // steps: up is warmer. By day the program holds the new colour on the screen until the evening; from the evening on
  // it changes the evening colour and previews it on the screen at once. The colour the last step led to, as the
  // program said it, is for the panel to show beside the icon (after Quit the status names none).
  property int wheelKelvin: 0
  property int wheelAnswers: 0  // counts the answers, so the same colour twice is still news
  // When the steps waiting (or the one about to run) were turned, the oldest of them: the program leaves the preview
  // of a step out when a pause, a profile, a hold or Quit came after it (F-303).
  property real wheelAsked: 0
  function stepWheel(steps) {
    if (!steps) return
    if (root.stepQueue.waiting === null) root.wheelAsked = Date.now() / 1000
    root.stepNext(Logic.enqueue(root.stepQueue, steps, true))
  }
  function stepNext(step) {
    root.stepQueue = step.q
    if (step.send === null) return
    var args = step.send > 0 ? ["warmer", String(step.send)] : ["cooler", String(-step.send)]
    args.push("--asked", String(root.wheelAsked))
    root.run(args[0], args, function(result) { var next = Logic.dequeue(root.stepQueue); var kelvin = Logic.wheelSettled(result, next); root.stepNext(next); if (kelvin > 0) { root.wheelKelvin = kelvin; root.wheelAnswers++ } })
  }

  // ------------------------------------------------------------ Omarchy's night light
  // What the commands sent from here lead to, for the next one to go by (Logic.nightWish): a second click right
  // after the first reads a status written before it.
  property var nightWish: null
  property int nightWaiting: 0
  property real nightEnded: 0
  function nightlight(action) {
    var v = root.freshView()
    root.nightWish = Logic.nightWish(root.nightWish, root.nightWaiting, root.nightEnded, v, Date.now())
    var step = Logic.nightlightAction(action, v, !Logic.mayStart(root.check), root.nightWish)
    if (step.start) root.start()
    if (step.run) {
      root.nightWish = step.run[0] === "resume"
      root.nightWaiting++
      root.run("nightlight " + action, step.run, function() { root.nightWaiting--; root.nightEnded = Date.now() })
    }
    return step.answer
  }

  // Omarchy's night-light key and menu entries run omarchy-toggle-nightlight, which sets 4000 K or 6500 K on
  // hyprsunset itself and then says `nightlight refresh`. The program works out whether that was a key press:
  // while Sunshift runs, its background process compares the screen with what it set last and pauses or resumes;
  // while Sunshift is off, the key starts it again if it turned the night light on.
  function refresh() {
    if (!Logic.mayStart(root.check)) return  // Sunshift 1.9 is in charge and corrects the colour itself
    root.run("nightlight refresh", ["nightlight", "refresh"], function(result) {
      if (result.ok && result.output && result.output.start === true) root.start()
    })
  }

  ShellIpc {
    id: nightlightIpc
    target: "nightlight"

    function status(): string { return JSON.stringify(Logic.nightlightStatus(root.freshView())) }
    function refresh(): void { root.refresh() }
    function enable(): string { return root.nightlight("enable") }
    function disable(): string { return root.nightlight("disable") }
    function toggle(): string { return root.nightlight("toggle") }
  }

  // ------------------------------------------------------------ Sunshift's own commands
  // omarchy-shell passport0819.sunshift <command> <arguments>. The bar wants a fixed number of arguments for each
  // command; ServiceLogic.command() maps them onto the program's.
  ShellIpc {
    target: root.pluginId

    function open(): string { return root.openPanel() ? "ok" : words.t("The panel is not in the bar.") }
    function status(): string { root.freshView(); return JSON.stringify(Logic.statusAnswer(statusFile.text(), root.now, daemon.running), null, 2) }
    function result(): string { return JSON.stringify(root.last) }
    function version(): string { return root.restartNeeded ? words.t("Sunshift %1 (%2 is installed: restart the bar with `omarchy restart shell`)", root.loadedVersion, root.newVersion) : "Sunshift " + (root.loadedVersion || "?") }
    function start(): string { root.start(); return "ok" }
    function quit(): string { return root.send("quit", []) }
    function toggle(): string { return root.send("toggle", []) }
    function pause(minutes: string): string { return root.send("pause", [minutes]) }
    function resume(): string { return root.send("resume", []) }
    function extend(minutes: string): string { return root.send("extend", [minutes]) }
    function evening(): string { return root.send("evening", []) }
    function tomorrow(): string { return root.send("tomorrow", []) }
    function brightness(direction: string): string { return root.send("brightness", [direction]) }
    function profile(name: string): string { return root.send("profile", [name]) }
    function hold(kelvin: string, length: string): string { return root.send("hold", [kelvin, length]) }
    function holdExtend(minutes: string): string { return root.send("holdExtend", [minutes]) }
    function holdColour(kelvin: string): string { return root.send("holdColour", [kelvin]) }
    function holdOff(): string { return root.send("holdOff", []) }
    function set(json: string): string { return root.send("set", [json]) }
    function appAdd(): string { return root.send("appAdd", []) }
    function appList(): string { return root.send("appList", []) }
    function appRemove(name: string): string { return root.send("appRemove", [name]) }
    function locate(text: string): string { return root.send("locate", [text]) }
    function locateOnline(text: string): string { return root.send("locateOnline", [text]) }
    function screen(name: string, choice: string): string { return root.send("screen", [name, choice]) }
    function screens(): string { return root.send("screens", []) }
    function forgetSearches(): string { return root.send("forgetSearches", []) }
    function repairSettings(): string { return root.send("repairSettings", []) }
    function keys(what: string): string { return root.send("keys", [what]) }
    function indicator(what: string): string { return root.send("indicator", [what]) }
    function preview(kelvin: string): string { return root.send("preview", [kelvin]) }
    function warmer(): string { return root.send("warmer", []) }
    function cooler(): string { return root.send("cooler", []) }
    function finishUpdate(): string { return root.finishUpdate() ? "ok" : words.t("Nothing to finish.") }
  }

  function openPanel() {
    if (root.shell && typeof root.shell.summon === "function" && root.shell.summon(root.pluginId, "{}")) return true
    return Registry.openPanel()
  }

  // ------------------------------------------------------------ update from Sunshift 1.9.x
  // Asked when the bar starts, when the panel opens and after "Finish the update".
  function recheck() {
    root.ownsNightlight = IpcRegistry.handlerFor("nightlight") === nightlightIpc
    if (!checkProc.running && !finishProc.running) checkProc.running = true
  }

  Process {
    id: checkProc
    command: ["bash", root.here + "migration/check.sh"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        root.check = text.trim()
        root.checked = true
        root.ownsNightlight = IpcRegistry.handlerFor("nightlight") === nightlightIpc
        // Once when the bar starts, and again when the service of Sunshift 1.9 has gone. Not at every look: after
        // Quit the process would start only to end again.
        if (!Logic.mayStart(root.check)) root.startPending = true
        else if (root.startPending) { root.startPending = false; root.startDaemon(false) }
      }
    }
  }

  // The preview of the update: the same script and the same decisions, with --preview, so it writes, stops and starts
  // nothing. Asked when the panel's list is opened, again at each opening, and not while the update runs.
  function previewUpdate() {
    if (planProc.running || finishProc.running || !Logic.canPreview(root.check)) return false
    root.planSteps = []
    root.planNotes = []
    root.planError = ""
    root.planned = false
    planProc.said = ""
    planProc.code = -1
    planProc.heard = false
    root.planning = true
    planProc.running = true
    return true
  }

  Process {
    id: planProc
    property string said: ""
    property int code: -1
    property bool heard: false
    command: ["bash", root.here + "migration/finish-update.sh", "--preview"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var plan = Logic.updatePlan(text)
        root.planSteps = plan.steps
        root.planNotes = plan.notes
      }
    }
    stderr: StdioCollector { waitForEnd: true; onStreamFinished: { planProc.said = text; planProc.heard = true; planProc.settle() } }
    onExited: function(exitCode) {
      planProc.code = exitCode
      if (!planProc.heard) planGrace.restart()
      planProc.settle()
    }
    // As with the update itself: the outcome waits for the exit code and the error text, in either order.
    function settle() {
      var outcome = Logic.updateOutcome(planProc.code, planProc.said, planProc.heard)
      if (outcome === null || !root.planning) return
      planGrace.stop()
      root.planning = false
      root.planError = outcome
      root.planned = true
    }
  }
  Timer { id: planGrace; interval: 2000; onTriggered: { planProc.heard = true; planProc.settle() } }

  // The update button: finish-update.sh after Sunshift 1.9, else take-over.sh, which only enables the plugin once more
  // (release audit 14.12., A01).
  function finishUpdate() {
    if (finishProc.running || root.update === "") return false
    root.updateError = ""
    planProc.running = false  // a look that is still running would see the run's own changes
    root.planning = false
    root.planned = false  // what was shown is no longer what is left to do
    root.planSteps = []
    root.planNotes = []
    root.planError = ""
    finishProc.said = ""
    finishProc.code = -1
    finishProc.heard = false
    finishProc.script = Logic.updateScript(root.check)
    root.finishing = true
    finishProc.running = true
    return true
  }

  Process {
    id: finishProc
    property string said: ""
    property int code: -1
    property bool heard: false
    property string script: Logic.updateScript("service")
    command: ["bash", root.here + finishProc.script]
    stdout: StdioCollector { waitForEnd: true; onStreamFinished: root.updateNotes = Logic.updateNotes(text, root.updateNotes) }
    stderr: StdioCollector { waitForEnd: true; onStreamFinished: { finishProc.said = text; finishProc.heard = true; finishProc.settle() } }
    // The error text may come before or after the exit code: the outcome waits for both (release audit 14.12., A02),
    // and for the text at most two seconds, should something the script started still hold its error output.
    onExited: function(exitCode) {
      finishProc.code = exitCode
      if (!finishProc.heard) finishGrace.restart()
      finishProc.settle()
    }
    function settle() {
      var outcome = Logic.updateOutcome(finishProc.code, finishProc.said, finishProc.heard)
      if (outcome === null || !root.finishing) return
      finishGrace.stop()
      root.finishing = false
      root.updateError = outcome
      Qt.callLater(root.recheck)
    }
  }
  Timer { id: finishGrace; interval: 2000; onTriggered: { finishProc.heard = true; finishProc.settle() } }

  // ------------------------------------------------------------ coming and going
  Component.onCompleted: {
    Registry.service = root
    if (root.manifest && root.manifest.version) root.loadedVersion = String(root.manifest.version)
    root.readStatus()
    // The check decides whether the background process may start (not beside the service of Sunshift 1.9).
    checkProc.running = true
    // What tidies up after `omarchy plugin remove` must not need the plugin's folder, gone right after: a copy of it
    // in Sunshift's state folder, started below at the end (share/removal.py).
    Quickshell.execDetached(["/usr/bin/python3", "-P", root.here + "share/removal.py", "--keep"])
  }

  // The plugin is switched off or removed, a reload of the bar's settings makes a new service, or the bar ends: the
  // background process ends with this service. Done by a command of its own that outlives it; the plugin's folder
  // may be gone by the time it runs, so it uses nothing from there. The process is asked to end and leave the colours
  // (SIGUSR1), and ended by force when it is still there after 3 seconds. Quickshell usually ends it first, and its
  // number may belong to another process by then: before each signal its command line must be the background process's
  // own (ours). Killed like that it leaves the colours too, and Sunshift's helper for single screens waits by itself
  // (ctm.Keeper). When the next service's process holds the lock within 15 seconds, it goes on from them, so a reload
  // does not show the screen neutral and fading back (a restart of the bar once took about 10 seconds). Otherwise
  // the colours are reset from here and the status says so. A reset sent late would undo the colour of the next
  // bar's Sunshift, hence the check of the lock first; and the reset itself runs under the lock, so a process that
  // starts after the last look either holds it (nothing is reset) or starts once the reset is over (Codex on 2.0,
  // F-001). A hyprsunset that hangs holds each call up for 3 seconds at most, and no call keeps the lock (9>&-), or
  // Sunshift could not start again. Without the lock's file the reset runs as it is. A reset that fails is no error when nothing can hold a
  // colour any more: no hyprsunset runs and no socket of it (or of Sunshift's helper, which ends when no next process
  // takes it over) is left, so every screen is neutral (review of 13.12., Antigravity F-005).
  // Also when no process runs right now but the last one left its colours: an update hands them to the next one,
  // and a process that died may have had no time to reset them. Switched off in that moment, nothing would start to
  // take them over (Astra on 2.0, open risks). And a colour hyprsunset shows that is not the one Sunshift sent last
  // is someone else's, Omarchy's own night light switched on meanwhile: the late reset leaves it (gamma is reset).
  // The colour sent is the status file's "sent", not its "temperature": a slow fade sends only every 4 K, and the
  // steps between were never on the screen (bildschirme-1). A status without "sent" names the fade's colour only,
  // so one less than 4 K away from it still counts as Sunshift's own.
  Component.onDestruction: {
    root.wanted = false
    if (Registry.service === root) Registry.service = null
    // Removed rather than switched off: the copy kept at the start takes Sunshift's keys out and shows Omarchy's
    // night-light icon again if Sunshift hid it; it waits for the folder to go and otherwise changes nothing.
    Quickshell.execDetached(root.removalCommand)
    if (!daemon.running && !root.coloursLeft) return
    Quickshell.execDetached(["sh", "-c",
      'ours() { [ -n "$1" ] && case "$({ tr "\\0" " " <"/proc/$1/cmdline"; } 2>/dev/null)" in *" $2 daemon "*) return 0;; esac; return 1; }; ' +
      'ours "$1" "$5" && kill -USR1 "$1" 2>/dev/null; n=0; while ours "$1" "$5" && [ "$n" -lt 30 ]; do sleep 0.1; n=$((n + 1)); done; ' +
      'ours "$1" "$5" && kill -KILL "$1" 2>/dev/null; n=0; while [ "$n" -lt 150 ]; do flock -n "$3" true 2>/dev/null; [ $? -eq 1 ] && exit 0; sleep 0.1; n=$((n + 1)); done; ' +
      'reset() { e=null; near=0; mine=$(sed -n "s/.*\\"sent\\": *\\([0-9][0-9]*\\).*/\\1/p" "$2" 2>/dev/null | head -n 1); ' +
      '[ -n "$mine" ] || { near=3; mine=$(sed -n "s/.*\\"temperature\\": *\\([0-9][0-9]*\\).*/\\1/p" "$2" 2>/dev/null | head -n 1); }; ' +
      // ask: the number hyprsunset names now, empty when it does not say. own: still the one Sunshift sent last.
      'ask() { now=$(timeout 3 hyprctl hyprsunset temperature 2>/dev/null 9>&-); [ "$now" -gt 0 ] 2>/dev/null || now=; }; own() { [ -z "$mine" ] || [ -z "$now" ] || { d=$((now - mine)); [ "${d#-}" -le "$near" ]; }; }; ' +
      // Neutral, and 6500 K as the number: `identity` leaves the number, and Omarchy's night light reads a warm one as
      // switched on. Looked at again after each try; a colour somebody else set stays. Fails when it is refused each time.
      'neutral() { said=; k=0; while [ "$k" -lt 4 ]; do k=$((k + 1)); ask; [ "$now" = 6500 ] && [ -n "$said" ] || own || return 0; took=; if [ -z "$now" ]; then timeout 3 hyprctl hyprsunset temperature 6500 >/dev/null 2>&1 9>&- && took=1; elif [ "$now" != 6500 ]; then said=1; timeout 3 hyprctl hyprsunset temperature 6500 >/dev/null 2>&1 9>&-; ask; [ "$now" = 6500 ] || own || return 0; fi; ' +
      'if timeout 3 hyprctl hyprsunset identity >/dev/null 2>&1 9>&-; then { [ "$now" != 6500 ] && [ -z "$took" ]; } || return 0; elif [ -z "$now" ]; then e=1; return 0; fi; sleep 0.2; done; return 1; }; ' +
      // Refused for good: a new hyprsunset forgets the number. It may bring a colour of its own profile, once it has started.
      'neutral || { timeout 5 omarchy-restart-hyprsunset >/dev/null 2>&1 9>&- && mine=; k=0; now=; while [ -z "$now" ] && [ "$k" -lt 10 ]; do k=$((k + 1)); sleep 0.3; ask; done; sleep 1; neutral || e=1; }; timeout 3 hyprctl hyprsunset gamma 100 >/dev/null 2>&1 9>&- || e=1; ' +
      // The laptop's brightness back where it stood before the dimming, unless somebody changed it since (laptop.py).
      'l="${3%/*}/laptop.json"; if [ -f "$l" ]; then of() { sed -n "s/.*\\"$1\\": *\\"\\{0,1\\}\\([A-Za-z0-9_.:-]*\\).*/\\1/p" "$l" | head -n 1; }; v=$(of device); b="/sys/class/backlight/$v/brightness"; low=$(of low); was=$(of before); open=; ' +
      // Cut off before it noted the level: the driver's own lowest if it stops there again, else the user's (settle).
      'if grep -q "\\"pending\\": *true" "$l" && [ -r "$b" ] && x=$(cat "$b") && [ "$x" != "$low" ] && [ "$x" != "$was" ]; then timeout 3 brightnessctl -q -d "$v" set "$low" >/dev/null 2>&1 9>&- || open=1; ' +
      'if [ -n "$open" ]; then :; elif [ "$(cat "$b")" = "$x" ]; then low=$x; else timeout 3 brightnessctl -q -d "$v" set "$x" >/dev/null 2>&1 9>&- || { was=$x; low=$(cat "$b"); ' +
      'sed -i "s/\\(before\\": *\\)[0-9]*/\\1$x/; s/\\(low\\": *\\)[0-9]*/\\1$low/; s/\\(pending\\": *\\)true/\\1false/" "$l"; }; fi; fi; ' +
      'if [ -n "$v" ] && [ -r "$b" ] && [ "$(cat "$b")" = "$low" ] && [ "$was" -ge 0 ] 2>/dev/null; then ' +
      'n=1; until [ "$(cat "$b")" != "$low" ] || timeout 3 brightnessctl -q -d "$v" set "$was" >/dev/null 2>&1 9>&- || [ "$n" -ge 3 ] && n=4; do n=$((n + 1)); sleep 1; done; [ "$(cat "$b")" = "$low" ] || rm -f "$l"; elif [ -z "$open" ]; then rm -f "$l"; fi; fi; ' +
      's="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/hypr/${HYPRLAND_INSTANCE_SIGNATURE:+$HYPRLAND_INSTANCE_SIGNATURE/}.hyprsunset.sock"; [ "$e" = 1 ] && [ ! -S "$s" ] && { pgrep -x -u "$(id -u)" hyprsunset >/dev/null 2>&1; [ $? -eq 1 ]; } && e=null; [ "$e" = null ] || e="\\"$4\\""; ' +
      't=$(mktemp "$2.XXXXXX") && printf \'{"updated": %s, "stopped": true, "error": %s}\\n\' "$(date +%s)" "$e" > "$t" && mv -f "$t" "$2" || rm -f "$t"; }; ' +
      // Last, Omarchy's night light looks at the screen again: it did when it came back, before the reset.
      '( flock -n 9 2>/dev/null; [ $? -eq 1 ] && exit 9; reset "$@"; exit 0 ) 9>>"$3"; r=$?; [ "$r" -eq 9 ] && exit 0; [ "$r" -eq 0 ] || reset "$@"; timeout 3 omarchy-shell -q nightlight refresh >/dev/null 2>&1 || :',
      "sunshift-teardown", daemon.running ? String(daemon.processId) : "", root.runtimeDir + "/status.json", root.stateDir + "/daemon.lock", Logic.NOT_NEUTRAL, root.program[2]])
  }
}
