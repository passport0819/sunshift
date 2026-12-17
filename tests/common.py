"""Shared helpers. Every test gets its own temporary directory, so tests can run in parallel."""
import atexit
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
# The program is split over these files (sunshift.py holds the rest and imports them); a test that reads its text takes all.
PROGRAM_FILES = ('sunshift.py', 'holds.py', 'desktop.py', 'screens.py', 'loop.py', 'panel_data.py')


def program_text():
    return '\n'.join((ROOT / 'share' / name).read_text() for name in PROGRAM_FILES)

sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'share'))
# Sunshift keeps its status in the session's runtime folder: a test must never read or write the real one, where
# the running Sunshift of this desktop keeps its own (IMP-04).
_RUNTIME = tempfile.mkdtemp(prefix='sunshift-run-')
atexit.register(shutil.rmtree, _RUNTIME, True)
os.environ['XDG_RUNTIME_DIR'] = _RUNTIME
# The language picked in Omarchy: none, so the tests read English, whatever this desktop speaks. A test that wants
# another language points OMARCHY_LANGUAGE_FILE at a file of its own.
os.environ['OMARCHY_LANGUAGE_FILE'] = str(Path(_RUNTIME) / 'no-language')
import solar  # noqa: E402
import sunshift  # noqa: E402

# The programs the tests start keep their compiled code in a folder of this run, not in the repository: compiling
# Sunshift and Astral anew for each of them took a good part of a second each time.
_PYCACHE = tempfile.mkdtemp(prefix='sunshift-pycache-')
atexit.register(shutil.rmtree, _PYCACHE, True)
PYTHON_ENV = dict(PYTHONPYCACHEPREFIX=_PYCACHE)
# The index of the place list is built once per test run in a folder of that run (run.sh sets it for all
# processes of a parallel run), never next to the shipped list in the repository.
if not os.environ.get('SUNSHIFT_PLACES_INDEX'):
    _PLACES = tempfile.mkdtemp(prefix='sunshift-places-')
    atexit.register(shutil.rmtree, _PLACES, True)
    os.environ['SUNSHIFT_PLACES_INDEX'] = str(Path(_PLACES) / 'index.sqlite')
os.environ.pop('PYTHONDONTWRITEBYTECODE', None)
os.environ.update(PYTHON_ENV)

# Programs that act on the running desktop. A test must never reach the real ones: Omarchy's display would
# show up on the user's screen, hyprctl and systemctl would change the real night light, pkill would end the real
# hyprsunset and uwsm-app start another, nmcli would scan the real Wi-Fi.
DESKTOP = ('omarchy-osd', 'omarchy-shell', 'omarchy-hw-display', 'omarchy', 'omarchy-restart-hyprsunset', 'hyprctl',
           'hyprsunset', 'systemctl', 'pgrep', 'pkill', 'uwsm-app', 'brightnessctl', 'notify-send', 'nmcli')


class TempCase(unittest.TestCase):
    """Sunshift's settings and state live in a fresh directory during each test, and the desktop's programs
    are stand-ins that only note their call. A test that needs answers from them puts its own in front."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix='sunshift-test-')
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name)
        self.patch(sunshift, 'CONFIG', self.tmp / 'config')
        self.patch(sunshift, 'STATE', self.tmp / 'state')
        self.patch(sunshift, 'RUNTIME', self.tmp / 'state')  # one folder, as without a runtime folder
        solar._calendar.cache_clear()
        self.addCleanup(solar._calendar.cache_clear)
        self.desktop = self.tmp / 'desktop'
        self.desktop.mkdir()
        for name in DESKTOP:
            (self.desktop / name).write_text(f'#!/bin/bash\necho "{name} $*" >> "{self.tmp}/desktop-calls"\nexit 1\n')
            (self.desktop / name).chmod(0o755)
        # Code that falls back to the user's own folders finds the test's folders instead.
        self.env(PATH=self.path(), XDG_STATE_HOME=str(self.tmp / 'xdg-state'), XDG_CONFIG_HOME=str(self.tmp / 'xdg-config'),
                 XDG_RUNTIME_DIR=str(self.tmp / 'xdg-run'))

    def path(self, *first):
        """A search path for a test's own programs: theirs first, then the stand-ins, then the system."""
        return ':'.join([*map(str, first), str(self.desktop), '/usr/bin', '/bin'])

    def desktop_calls(self):
        try:
            return (self.tmp / 'desktop-calls').read_text().splitlines()
        except FileNotFoundError:
            return []

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def env(self, **values):
        patcher = mock.patch.dict(os.environ, values)
        patcher.start()
        self.addCleanup(patcher.stop)
