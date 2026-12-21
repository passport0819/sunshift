#!/usr/bin/python3
"""Sunshift's changes outside its own folders go with it when the plugin is removed: the optional Super + brightness
keys (keys.remove, which keeps lines of the user's own) and, when Sunshift took it out, Omarchy's night-light icon,
back at its place (by the panel's button, or by the update from 1.9: both remember it). An icon the user hid in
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
FILES = ('share/removal.py', 'share/keys.py', 'share/indicator.py', 'migration/menu.py')
WAIT = 10.0  # seconds for the folder to go; `omarchy plugin remove` deletes it within moments
STEP = 0.1
SURE = 2.0  # seconds the folder must stay gone
OLD = 60  # seconds after which a replaced copy goes


def state():
    """Sunshift's state folder (stateDir in Service.qml), where the copy is kept: unlike the session's runtime folder
    it is still there after a restart of the computer (Codex re-audit 15.12., F-017)."""
    return Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'sunshift'


def runtime():
    """Where 2.1's first copies were kept: the session's runtime folder (None without one)."""
    folder = os.environ.get('XDG_RUNTIME_DIR') or ''
    return Path(folder) / 'sunshift' if folder.startswith('/') else None


def stale(path):
    try:
        return time.time() - path.lstat().st_mtime > OLD
    except OSError:
        return False


def copy_name(name):
    """The relative name made by mkdtemp in keep(), never a path elsewhere."""
    return re.fullmatch(r'\.removal-[a-z0-9_]{8}', name) is not None


def prune_files(fd, prefix=''):
    """Only descend into the directories the helper uses. Never follow links, even during a rename."""
    for name in os.listdir(fd):
        rel = prefix + name
        if rel in ('share', 'migration', 'share/__pycache__', 'migration/__pycache__'):
            with contextlib.suppress(OSError):
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    prune_files(child, rel + '/')
                finally:
                    os.close(child)
                os.rmdir(name, dir_fd=fd)  # succeeds only if no other files remain
        elif rel in FILES or rel == 'plugin' or (prefix.endswith('__pycache__/') and
                re.fullmatch(r'(keys|indicator|menu|removal)\.cpython-[0-9]+\.pyc', name)):
            os.unlink(name, dir_fd=fd)


def discard(old):
    """A similar name is no reason to remove somebody else's folder."""
    try:
        if not stale(old):
            return
        if old.is_symlink():
            if (old.name == 'removal' or re.fullmatch(r'\.removal-link-[0-9]+-[0-9]+', old.name)) and copy_name(os.readlink(old)):
                old.unlink(missing_ok=True)
            return
        if old.name != 'removal' and not copy_name(old.name):
            return
        fd = os.open(old, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            # First-generation runtime copies did not yet have a plugin marker.
            if old.name != 'removal' and 'plugin' not in os.listdir(fd):
                return
            share = os.open('share', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try:
                if 'removal.py' not in os.listdir(share):
                    return
            finally:
                os.close(share)
            prune_files(fd)
        finally:
            os.close(fd)
        old.rmdir()
    except OSError:
        pass  # old copies are best effort, never a reason to block the new service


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
    first = runtime()
    if first and first != folder and not first.is_symlink():
        for old in [first / 'removal', *first.glob('.removal-*')]:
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
    """Asked again right before each change: the folder is still gone and no new service has started."""
    try:
        current = os.readlink(state() / 'removal')
    except OSError:
        current = None
    return not os.path.lexists(plugin) and current == mine


def tidy(plugin, mine):
    import indicator
    import keys
    done = {}
    folder = keys.hypr()
    file = folder / keys.FILE
    try:
        if still(plugin, mine) and (keys.loaded(folder / 'hyprland.lua') or (file.is_file() and not keys.foreign(file))):
            done['keys'] = keys.remove()
    except (OSError, ValueError) as error:
        done['keys'] = dict(error=str(error))
    try:
        if still(plugin, mine) and indicator.remembered():
            done['indicator'] = indicator.show()
    except (OSError, ValueError) as error:
        done['indicator'] = dict(error=str(error))
    return done


def main(argv):
    sys.path.insert(0, str(HERE))
    if argv == ['--keep']:
        keep(HERE.parent, state() / 'removal')
        return 0
    if argv != ['--after']:
        return 2  # --keep from the plugin's folder, --after from the copy
    try:
        plugin = Path((HERE.parent / 'plugin').read_text().strip())
    except OSError:
        return 0
    import indicator  # noqa: F401  loaded now, from this copy
    import keys
    tools = keys.lua()  # loaded once: keys.py reads migration/menu.py at each use
    keys.lua = lambda: tools
    wait = number('SUNSHIFT_REMOVAL_WAIT', WAIT)
    try:
        mine = os.readlink(state() / 'removal')
    except OSError:
        mine = None
    # The service starts the specific copy it selected. A restart may already have replaced the link.
    if mine is None or (copy_name(HERE.parent.name) and mine != HERE.parent.name):
        return 0
    trace(f'read {mine}')
    if removed(plugin, wait, mine, number('SUNSHIFT_REMOVAL_SURE', SURE)):
        print(json.dumps(tidy(plugin, mine)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
