#!/usr/bin/python3
"""Sunshift's changes outside its own folders go with it when the plugin is removed: the optional Super + brightness
keys (keys.remove, which keeps lines of the user's own) and, when Sunshift took it out, Omarchy's night-light icon,
back at its place (by the panel's button, or by the update from 1.9: both remember it). An icon the user hid in
Omarchy is not Sunshift's to show, so it stays hidden.

`omarchy plugin remove` switches the plugin off and deletes its folder right after, so what tidies up cannot run from
that folder. When the bar's service starts, it keeps a copy of the four files this takes in the session's runtime
folder (`removal.py --keep`; the name is a link to the newest copy), with the plugin's folder noted beside them. When
the service ends, it starts that copy (`--after`, Service.qml), which waits a few seconds: when the folder itself
goes and is still gone a second later, the plugin was removed and it tidies up. When the folder stays (the plugin was
switched off or updated, or the bar restarted), it changes nothing (Codex re-audit 15.12., F-016). Removed while
switched off, nothing runs: the README says what to do then."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

# As the bar named it, links not followed: a plugin installed as a link is removed by unlinking it.
HERE = Path(os.path.abspath(__file__)).parent
FILES = ('share/removal.py', 'share/keys.py', 'share/indicator.py', 'migration/menu.py')
WAIT = 10.0  # seconds for the folder to go; `omarchy plugin remove` deletes it within moments
STEP = 0.1
SURE = 1.0  # seconds the folder must stay gone
OLD = 60  # seconds after which a replaced copy goes


def runtime():
    """The service's runtimeDir (Service.qml): the session's runtime folder, else Sunshift's state folder."""
    folder = os.environ.get('XDG_RUNTIME_DIR') or ''
    if not folder.startswith('/'):
        folder = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local/state')
    return Path(folder) / 'sunshift'


def keep(plugin, target):
    """Copy the files into a folder of their own beside target and point target at it, a link replaced in one step:
    a whole copy is there at every moment, also while another start replaces it (Codex re-audit 15.12., F-017).
    Copies older than a minute go; a command at the end that runs from one has read all it needs by then."""
    folder = target.parent
    folder.mkdir(parents=True, exist_ok=True)
    fresh = Path(tempfile.mkdtemp(dir=folder, prefix='.removal-'))
    try:
        for name in FILES:
            (fresh / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(plugin / name, fresh / name)
        (fresh / 'plugin').write_text(str(plugin) + '\n')
        link = folder / f'.removal-link-{os.getpid()}-{time.monotonic_ns()}'
        os.symlink(fresh.name, link)
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)  # the first kind of copy, a plain folder
        os.replace(link, target)
    except BaseException:
        shutil.rmtree(fresh, ignore_errors=True)
        raise
    for old in folder.glob('.removal-*'):
        try:
            if old != fresh and old.is_dir() and not old.is_symlink() and time.time() - old.stat().st_mtime > OLD:
                shutil.rmtree(old, ignore_errors=True)
            elif old.is_symlink() and time.time() - old.lstat().st_mtime > OLD:
                old.unlink()  # a link left by a start that ended before it was put in place
        except OSError:
            pass


def removed(plugin, wait):
    """Whether the plugin's folder goes within wait seconds and is still gone a moment later. The folder itself, not
    its manifest: `omarchy plugin remove` deletes or unlinks the whole folder, while an update (git) replaces a
    changed manifest.json, which is then missing for a moment; and a folder back at once was moved, not removed."""
    deadline = time.monotonic() + wait
    while True:
        while os.path.lexists(plugin):
            if time.monotonic() >= deadline:
                return False
            time.sleep(STEP)
        time.sleep(SURE)
        if not os.path.lexists(plugin):
            return True


def tidy():
    import indicator
    import keys
    done = {}
    folder = keys.hypr()
    file = folder / keys.FILE
    try:
        if keys.loaded(folder / 'hyprland.lua') or (file.is_file() and not keys.foreign(file)):
            done['keys'] = keys.remove()
    except (OSError, ValueError) as error:
        done['keys'] = dict(error=str(error))
    try:
        if indicator.remembered():
            done['indicator'] = indicator.show()
    except (OSError, ValueError) as error:
        done['indicator'] = dict(error=str(error))
    return done


def main(argv):
    sys.path.insert(0, str(HERE))
    if argv == ['--keep']:
        keep(HERE.parent, runtime() / 'removal')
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
    try:
        wait = float(os.environ.get('SUNSHIFT_REMOVAL_WAIT') or WAIT)
    except ValueError:
        wait = WAIT
    if removed(plugin, wait):
        print(json.dumps(tidy()))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
