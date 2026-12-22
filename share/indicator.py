"""Omarchy's own night-light icon in the bar's indicators, hidden and shown again by a button in the panel's settings.

Sunshift takes Omarchy's night light over, so its own icon in the bar already shows the state and Omarchy's icon
beside it says the same again. Sunshift changes the bar only on that click: "hide" takes "NightLight" out of the list
of the bar's indicators (`omarchy.indicators` in ~/.config/omarchy/shell.json) and remembers the entry and its place
in Sunshift's state folder (indicator.json); "show" puts it back there and forgets it. The list is read as Omarchy
reads it (Indicators.qml), the same way the update from Sunshift 1.9 reads it (migration/common.sh)."""
import json
import os
from pathlib import Path
import re
import time

NAME = 'NightLight'
WIDGET = 'omarchy.indicators'
# Omarchy's own list when the bar has none of its own, should Indicators.qml not say (as in migration/common.sh).
FALLBACK = ['PasswordlessSudo', 'ScreenRecording', 'RemoteSession', 'Reminder', 'NightLight', 'Dnd', 'StayAwake']
PAUSE = 0.3  # between two asks while the bar does not answer
# Seconds after which no hide is still under way. It writes the memory again before each ask, one ask takes at most 10
# seconds, and a bar that answered too late has long carried it out by then.
HIDE_OVER = 600

HIDDEN = "Omarchy's night-light icon hidden"
SHOWN = "Omarchy's night-light icon shown again"
ALREADY_HIDDEN = "Omarchy's night-light icon is already hidden"
ALREADY_SHOWN = "Omarchy's night-light icon is already shown"
ABSENT = 'The bar has no indicators, so Sunshift changed nothing.'
ONLY = ("Omarchy's night-light icon is the only indicator in your bar, so it stays: an empty list would bring back "
        "all of Omarchy's indicators.")
NO_ANSWER = "The bar did not answer, so Omarchy's night-light icon was not changed. Try again."
NOT_SURE = ("The bar did not confirm the change to Omarchy's night-light icon in time and may still change it. If it does "
            "not, try again.")


def omarchy_dirs():
    """Where Omarchy may live, the session's own choice first (OMARCHY_DIRS in migration/common.sh)."""
    return [os.environ.get('OMARCHY_PATH') or '/usr/share/omarchy', '/usr/share/omarchy',
            str(Path.home() / '.local/share/omarchy')]


def omarchy_file(inside):
    """The first one of a file of Omarchy's that exists, or None."""
    for folder in omarchy_dirs():
        if (Path(folder) / inside).exists():
            return Path(folder) / inside
    return None


def bar_file():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'omarchy' / 'shell.json'


def memory_file():
    return Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'sunshift' / 'indicator.json'


def name(entry):
    """An entry is a name, or an object with the name as "id" and settings of its own."""
    return (entry.get('id') or '') if isinstance(entry, dict) else entry


def defaults():
    """The indicators Omarchy shows when the bar has no list of its own."""
    path = omarchy_file('shell/plugins/bar/widgets/Indicators.qml')
    try:
        found = re.search(r'defaultIndicatorEntries:\s*\[([^\]]*)', path.read_text()) if path else None
    except (OSError, UnicodeError):
        found = None
    names = [re.sub(r'["\s]', '', part) for part in found[1].split(',')] if found else []
    names = [n for n in names if n]
    return names or list(FALLBACK)


def widget_in(node):
    """The first entry of the indicators anywhere in the bar file, in the order jq's `..` walks it."""
    if isinstance(node, dict):
        if node.get('id') == WIDGET:
            return node
        children = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return None
    for child in children:
        found = widget_in(child)
        if found is not None:
            return found
    return None


def own_list(widget):
    """The widget's own list: "items", else the older "indicators"; an empty list is no list."""
    for key in ('items', 'indicators'):
        if isinstance(widget.get(key), list) and widget[key]:
            return widget[key]
    return None


def current():
    """The list of indicators the bar shows, or None when the bar has no indicators. A bar file that cannot be read
    is an error (ValueError)."""
    path = bar_file()
    try:
        layout = json.loads(path.read_text())
        widget = widget_in(layout)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, ValueError, RecursionError):
        # RecursionError: nested too deeply, for the JSON reader or for the search in it (robustheit-3).
        raise ValueError(f'{path} could not be read, so Sunshift changed nothing.') from None
    if widget is None:
        return None
    return list(own_list(widget) or defaults())


def forget_if_shown_again():
    """An icon that is back in the bar is no longer one Sunshift hid: when the user hides it in Omarchy's settings later,
    it is theirs to show again (files-5). Not while a hide runs, which remembers the entry before it asks the bar."""
    try:
        if time.time() - memory_file().stat().st_mtime > HIDE_OVER:
            memory_file().unlink()
    except OSError:
        pass  # nothing remembered, or tried again at the next look


def status():
    """shown, hidden, or absent: no indicators in the bar, or a bar file that cannot be read."""
    try:
        items = current()
    except ValueError:
        return 'absent'
    if items is None:
        return 'absent'
    if NAME not in map(name, items):
        return 'hidden'
    forget_if_shown_again()
    return 'shown'


def sync_folder(folder):
    """The folder's entry reaches the disk after a file was put in place; a file system that refuses is no error."""
    try:
        descriptor = os.open(folder, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def set_mode(temporary, target):
    """Give the file that replaces `target` the old file's own mode (mkstemp makes every file private, which would
    turn a 0644 settings file into 0600). A new file stays private (0600): it can hold the home coordinates. The
    umask is never read, because that can only be done by changing it for the whole process."""
    try:
        mode = os.stat(target).st_mode & 0o7777
    except OSError:
        return
    os.chmod(temporary, mode)


def write_atomic(path, content):
    """Put `content` (bytes) in place of `path` through a temporary copy that is flushed first, keeps the old file's
    mode and replaces it in one step, so a crash or a full disk leaves the old file whole."""
    import tempfile  # loaded only here: the panel's look at the status runs without it
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.tmp-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        set_mode(temporary, path)
        os.replace(temporary, path)
        sync_folder(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_memory(data):
    write_atomic(memory_file(), (json.dumps(data, indent=2) + '\n').encode())


def remembered():
    """The entry hidden last and its place, or None."""
    try:
        data = json.loads(memory_file().read_text())
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    if (isinstance(data, dict) and name(data.get('entry')) == NAME and isinstance(data.get('index'), int)
            and not isinstance(data.get('index'), bool)):
        return data
    return None


def set_items(build):
    """Write the list with Omarchy's own command, which asks the bar to save it. The bar does not answer while it
    loads a changed plugin, so ask again for a while (SUNSHIFT_BAR_PATIENCE seconds, 60 if not set), as the update
    from 1.9 does. Before each ask build(late) reads the bar file again and gives the list to write, or the answer
    when nothing is left to write; late says that an earlier ask ran out of time, which the bar may still have carried
    out. So an indicator added or moved while the bar was busy is not written over (review of 13.12., Codex F-002).
    Omarchy has no way to change one entry or to write only when nothing changed, so a change in the moment between
    the read and the ask can still be lost; one written right after the ask is read back and kept. True once the bar
    took the list and it holds the change, else the answer or False."""
    import subprocess  # loaded only here, as in keys.py: the panel's look at the status runs without it
    try:
        patience = float(os.environ.get('SUNSHIFT_BAR_PATIENCE') or 60)
    except ValueError:
        patience = 60
    deadline = time.monotonic() + patience
    late = False
    while True:
        items = build(late)
        if isinstance(items, dict):
            return items
        command = ['omarchy', 'bar', 'set', WIDGET, 'items', json.dumps(items), '--json']
        try:
            if subprocess.run(command, capture_output=True, timeout=10).returncode == 0:
                # Read back: a list another program wrote right after this one may have undone the change. Then it
                # is made again on that list, which keeps the other change (Astra on 2.0, open risks).
                if isinstance(build(True), dict):
                    return True
                late = True
                if time.monotonic() >= deadline:
                    return False
                continue
        except OSError:
            return False  # no omarchy command: asking again does not help
        except subprocess.TimeoutExpired:
            late = True
        if time.monotonic() >= deadline:
            # A last look: an ask that ran out of time may have been carried out meanwhile (files-6).
            answer = build(True) if late else None
            return answer if isinstance(answer, dict) else False
        time.sleep(PAUSE)


def default_place(items):
    """Where NightLight goes back when nothing was remembered: right after the last indicator present that comes
    before it in Omarchy's own order, else first."""
    order = defaults()
    before = set(order[:order.index(NAME)]) if NAME in order else set()
    places = [i for i, entry in enumerate(items) if name(entry) in before]
    return places[-1] + 1 if places else 0


def hide():
    items = current()
    if items is None:
        return dict(indicator='absent', note=ABSENT)
    names = list(map(name, items))
    if NAME not in names:
        return dict(indicator='hidden', note=ALREADY_HIDDEN)
    if not [entry for entry in items if name(entry) != NAME]:
        # Omarchy reads an empty list as its defaults: every indicator would appear, the night light among them.
        raise ValueError(ONLY)
    path = memory_file()
    try:
        before = path.read_bytes()
    except FileNotFoundError:
        before = None
    unsure = False

    def restore():
        # Nothing changed in the bar, so nothing new is remembered either. Unless an ask ran out of time: the bar may
        # still carry it out, and the entry would be lost. It is forgotten later if the icon stays (status).
        if unsure:
            return
        if before is None:
            path.unlink(missing_ok=True)
        else:
            write_atomic(path, before)

    def build(late):
        nonlocal unsure
        unsure = late
        fresh = current()
        if fresh is None:
            restore()
            return dict(indicator='absent', note=ABSENT)
        names = list(map(name, fresh))
        if NAME not in names:
            if late:
                return dict(indicator='hidden', note=HIDDEN)  # the ask that ran out of time was carried out
            restore()
            return dict(indicator='hidden', note=ALREADY_HIDDEN)  # taken out by hand meanwhile
        rest = [entry for entry in fresh if name(entry) != NAME]
        if not rest:
            raise ValueError(ONLY)  # the memory is restored below
        # Remembered before the ask, with its place in the list as it is now: should the process end right after
        # the bar took the list, an entry with settings of its own is not lost.
        at = names.index(NAME)
        write_memory(dict(entry=fresh[at], index=at))
        return rest

    try:
        done = set_items(build)
    except ValueError:
        restore()
        raise
    if isinstance(done, dict):
        return done
    if not done:
        restore()
        raise ValueError(NOT_SURE if unsure else NO_ANSWER)
    return dict(indicator='hidden', note=HIDDEN)


def show(saved=None):
    """saved: what was remembered, for the tidying after the plugin's removal, when the file may be gone."""
    items = current()
    if items is None:
        return dict(indicator='absent', note=ABSENT)
    if NAME in map(name, items):
        memory_file().unlink(missing_ok=True)  # added back by hand meanwhile: nothing left to bring back
        return dict(indicator='shown', note=ALREADY_SHOWN)
    saved = remembered() or saved
    unsure = False

    def build(late):
        nonlocal unsure
        unsure = late
        fresh = current()
        if fresh is None:
            return dict(indicator='absent', note=ABSENT)
        if NAME in map(name, fresh):
            # Put back by the ask that ran out of time, or by hand meanwhile.
            memory_file().unlink(missing_ok=True)
            return dict(indicator='shown', note=SHOWN if late else ALREADY_SHOWN)
        if saved:
            entry, at = saved['entry'], max(0, min(saved['index'], len(fresh)))
        else:
            entry, at = NAME, default_place(fresh)
        return fresh[:at] + [entry] + fresh[at:]

    done = set_items(build)
    if isinstance(done, dict):
        return done
    if not done:
        raise ValueError(NOT_SURE if unsure else NO_ANSWER)
    memory_file().unlink(missing_ok=True)
    return dict(indicator='shown', note=SHOWN)
