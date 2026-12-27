#!/usr/bin/python3
"""Sunshift's changes outside its own folders go with it when the plugin is removed: the optional Super + brightness
keys (keys.remove, which keeps lines of the user's own) and, when Sunshift took it out, Omarchy's night-light icon,
back at its place (by the panel's button, or by the update from 1.9 up to 2.4: both remember it). An icon the user hid in
Omarchy is not Sunshift's to show, so it stays hidden.

`omarchy plugin remove` switches the plugin off and deletes its folder right after, so what tidies up cannot run from
that folder. When the bar's service starts, it keeps a copy of the four files this takes in Sunshift's own state
folder (`removal.py --keep`; the name is a link to the newest copy), with the plugin's folder noted beside them. When
the service ends, it starts that copy (`--after`, Service.qml), which waits a few seconds: when the folder itself
goes, is still gone two seconds later, and no new service has kept a copy since, the plugin was removed and it tidies
up. When the folder stays (the plugin was switched off or updated, or the bar restarted), it changes nothing (Codex
re-audit 15.12., F-016). Removed while switched off, nothing runs: the README says what to do then."""
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

# As the bar named it, links not followed: a plugin installed as a link is removed by unlinking it.
HERE = Path(os.path.abspath(__file__)).parent
FILES = ('share/removal.py', 'share/keys.py', 'share/indicator.py', 'share/lualines.py')
BEFORE = 'migration/menu.py'  # in a copy that 2.2 to 2.4 kept, in the place of share/lualines.py
WAIT = 10.0  # seconds for the folder to go; `omarchy plugin remove` deletes it within moments
STEP = 0.1
SURE = 2.0  # seconds the folder must stay gone
OLD = 60  # seconds after which a replaced copy goes


def state():
    """Sunshift's state folder (stateDir in Service.qml), where the copy is kept: unlike the session's runtime folder
    it is still there after a restart of the computer (Codex re-audit 15.12., F-017)."""
    return Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'sunshift'


def stale(path):
    try:
        return time.time() - path.lstat().st_mtime > OLD
    except OSError:
        return False


def copy_name(name):
    """The relative name made by mkdtemp in keep(), never a path elsewhere."""
    return re.fullmatch(r'\.removal-[a-z0-9_]{8}', name) is not None


def ours(folder):
    """Whether a folder holds nothing but what keep() copies (perhaps not all of it: a start may have been cut off) and
    what Python compiled from it. One other file or folder, or a link, and it is not touched (F-408, F-417)."""
    def known(path):
        name = str(path.relative_to(folder))
        if path.is_symlink():
            return False
        if path.is_dir():
            return name in ('share', 'migration', 'share/__pycache__', 'migration/__pycache__')
        return name in (*FILES, BEFORE, 'plugin') or path.parent.name == '__pycache__' and path.suffix == '.pyc'
    return all(known(path) for path in folder.rglob('*'))


def discard(old):
    """Take an old copy away, or a link left by a start that ended before it was put in place."""
    with contextlib.suppress(OSError):  # best effort: never a reason to stop the new service
        if not stale(old):
            return
        if old.is_symlink():
            if old.name.startswith('.removal-link-') and copy_name(os.readlink(old)):
                old.unlink()
        elif copy_name(old.name) and ours(old):
            shutil.rmtree(old)


def keep(plugin, target):
    """Copy the files into a folder of their own beside target and point target at it, a link replaced in one step:
    a whole copy is there at every moment, also while another start replaces it (Codex re-audit 15.12., F-017).
    Copies older than a minute go; a command at the end that runs from one has read all it needs by then."""
    folder = target.parent
    folder.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(target) and not (target.is_symlink() and copy_name(os.readlink(target))):
        raise FileExistsError('The removal helper path is already in use.')
    fresh = Path(tempfile.mkdtemp(dir=folder, prefix='.removal-'))
    try:
        for name in FILES:
            (fresh / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(plugin / name, fresh / name)
        (fresh / 'plugin').write_text(str(plugin) + '\n')
        link = folder / f'.removal-link-{os.getpid()}-{time.monotonic_ns()}'
        os.symlink(fresh.name, link)
        os.replace(link, target)  # no fsync: a link to a folder made anew at every start, nothing of the user's
    except BaseException:
        shutil.rmtree(fresh, ignore_errors=True)
        raise
    for old in folder.glob('.removal-*'):
        if old != fresh:
            discard(old)


def trace(event):
    """For the tests only (SUNSHIFT_REMOVAL_TRACE names a file): a line for each step, so a test waits for the step
    instead of guessing how long the start takes (final review of 2.1, update-4). Without it nothing is written."""
    path = os.environ.get('SUNSHIFT_REMOVAL_TRACE')
    if path:
        with open(path, 'a', encoding='utf-8') as file:
            file.write(event + '\n')


def number(name, default):
    """A number of seconds from the environment (the tests set them), else the default."""
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def removed(plugin, wait, mine, sure=SURE):
    """Whether the plugin's folder goes within wait seconds and is still gone SURE seconds later, while no new service
    has kept a copy of its own since this one started (mine: where the copy's name pointed then). The folder itself,
    not its manifest: `omarchy plugin remove` deletes or unlinks the whole folder, while an update (git) replaces a
    changed manifest.json, which is then missing for a moment; a folder back after a while was moved or installed
    anew, and a new service then keeps its copy (Codex re-audit 15.12., F-016)."""
    deadline = time.monotonic() + wait
    while True:
        while os.path.lexists(plugin):
            if time.monotonic() >= deadline:
                return False
            time.sleep(STEP)
        trace('gone')
        time.sleep(sure)
        if not os.path.lexists(plugin):
            return still(plugin, mine)
        trace('back')


def still(plugin, mine):
    """Asked again right before each change: the folder is still gone and no new service has started. One would have
    made a link of its own, so a link that is missing is Sunshift's state deleted along with the plugin (promises-3)."""
    try:
        current = os.readlink(state() / 'removal')
    except OSError:
        current = None
    return not os.path.lexists(plugin) and current in (None, mine)


def tidy(plugin, mine, memory):
    """memory: the icon's entry and place as they were remembered before the wait; the file may be gone by now."""
    import indicator
    import keys
    done = {}
    folder = keys.hypr()
    file = folder / keys.FILE
    try:
        if still(plugin, mine) and (keys.loaded(folder / 'hyprland.lua', keys.line_for(file)) or (file.is_file() and not keys.foreign(file))):
            done['keys'] = keys.remove()
    except (OSError, ValueError) as error:
        done['keys'] = dict(error=str(error))
    try:
        # Only when the state was deleted along with the plugin, its link too: a memory gone alone was cleared, as the
        # icon came back meanwhile, and what the user did since counts.
        memory = indicator.remembered() or (None if os.path.lexists(state() / 'removal') else memory)
        if still(plugin, mine) and memory:
            done['indicator'] = indicator.show(memory)
    except (OSError, ValueError) as error:
        done['indicator'] = dict(error=str(error))
    return done


def tell(done):
    """Say on the desktop what is left to do by hand after a step failed: the bar starts this and forgets it, so nobody
    reads its output (files-7). In English only: the words of other languages went with the plugin."""
    import indicator
    import keys
    import subprocess
    folder = keys.hypr()
    left = []
    if 'error' in done.get('keys', {}):
        left.append(f"The Super + brightness keys could not be taken out. Take Sunshift's lines out of {folder / keys.FILE}. "
                    f"If none of your own are left in it, delete it, and the line with hypr.sunshift_keys in {folder / 'hyprland.lua'}.")
    if 'error' in done.get('indicator', {}):
        left.append("Omarchy's night-light icon could not be brought back. If it is not in the bar, add \"NightLight\" to the "
                    f"items of omarchy.indicators in {indicator.bar_file()}.")
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):  # no notify-send, or no answer: the exit code is left
        subprocess.run(['notify-send', '-a', 'Sunshift', '-u', 'critical', 'Sunshift is removed, but not tidied up',
                        '\n'.join(left)], capture_output=True, timeout=5)


def main(argv):
    sys.path.insert(0, str(HERE))
    if argv == ['--keep']:
        keep(HERE.parent, state() / 'removal')
        sys.dont_write_bytecode = True  # the plugin's folder stays as git made it (run.py)
        import indicator
        indicator.status()  # an icon the user put back since is forgotten as Sunshift's, also without the panel
        return 0
    if argv != ['--after']:
        return 2  # --keep from the plugin's folder, --after from the copy
    try:
        plugin = Path((HERE.parent / 'plugin').read_text().strip())
    except OSError:
        return 0
    import indicator  # loaded now, from this copy
    import keys
    tools = keys.lua()  # loaded once: keys.py reads share/lualines.py at each use
    keys.lua = lambda: tools
    wait = number('SUNSHIFT_REMOVAL_WAIT', WAIT)
    try:
        mine = os.readlink(state() / 'removal')
    except OSError:
        mine = None
    # The service starts the specific copy it selected. A restart may already have replaced the link.
    if mine is None or (copy_name(HERE.parent.name) and mine != HERE.parent.name):
        return 0
    memory = indicator.remembered()
    trace(f'read {mine}')
    if removed(plugin, wait, mine, number('SUNSHIFT_REMOVAL_SURE', SURE)):
        done = tidy(plugin, mine, memory)
        print(json.dumps(done))
        if any('error' in step for step in done.values()):
            tell(done)
            return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
