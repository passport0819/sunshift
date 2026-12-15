#!/usr/bin/python3
"""Sunshift's changes outside its own folders go with it when the plugin is removed: the optional Super + brightness
keys (keys.remove, which keeps lines of the user's own) and, when Sunshift took it out, Omarchy's night-light icon,
back at its place (by the panel's button, or by the update from 1.9: both remember it). An icon the user hid in
Omarchy is not Sunshift's to show, so it stays hidden.

`omarchy plugin remove` switches the plugin off and deletes its folder right after, so what tidies up cannot run from
that folder. When the bar's service starts, it keeps a copy of the four files this takes in the session's runtime
folder (`removal.py --keep`), with the plugin's folder noted beside them; when the service ends, it starts that copy
(`--after`, Service.qml). The copy waits a few seconds: when the folder goes, the plugin was removed and it tidies up. When the folder stays (the
plugin was switched off or updated, or the bar restarted), it changes nothing. Removed while switched off, nothing
runs: the README says what to do then."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
FILES = ('share/removal.py', 'share/keys.py', 'share/indicator.py', 'migration/menu.py')
WAIT = 10.0  # seconds for the folder to go; `omarchy plugin remove` deletes it within moments
STEP = 0.1


def runtime():
    """The service's runtimeDir (Service.qml): the session's runtime folder, else Sunshift's state folder."""
    folder = os.environ.get('XDG_RUNTIME_DIR') or ''
    if not folder.startswith('/'):
        folder = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local/state')
    return Path(folder) / 'sunshift'


def keep(plugin, target):
    """Copy the files into target, replacing an older copy (the version may have changed since)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = Path(tempfile.mkdtemp(dir=target.parent, prefix='.removal-'))
    try:
        for name in FILES:
            (fresh / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(plugin / name, fresh / name)
        (fresh / 'plugin').write_text(str(plugin.resolve()) + '\n')
        if target.exists():
            old = Path(tempfile.mkdtemp(dir=target.parent, prefix='.removal-old-'))
            target.rename(old / 'removal')
            fresh.rename(target)
            shutil.rmtree(old, ignore_errors=True)
        else:
            fresh.rename(target)
    finally:
        if fresh.exists():
            shutil.rmtree(fresh, ignore_errors=True)


def removed(plugin, wait):
    """Whether the plugin's folder goes within wait seconds."""
    deadline = time.monotonic() + wait
    while (plugin / 'manifest.json').exists():
        if time.monotonic() >= deadline:
            return False
        time.sleep(STEP)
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
