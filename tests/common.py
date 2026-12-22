"""Shared helpers. Every test gets its own temporary directory, so tests can run in parallel."""
import atexit
import os
import re
from pathlib import Path
import shlex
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


def library(path, name):
    """A pragma library of the panel (its functions and variables) as the constant `name` in a node script."""
    source = (ROOT / path).read_text().replace('.pragma library', '')
    names = re.findall(r'^(?:function|var) (\w+)', source, re.M)
    return f'const {name} = (() => {{ {source}\nreturn {{ {", ".join(names)} }} }})()\n'


def run_node(script):
    """What a node script prints with console.log(JSON.stringify(...)), parsed."""
    import json
    import subprocess
    return json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)


SHARED_PIECES = ('SectionHead', 'Note', 'PanelButton', 'TimeRow', 'SliderBlock')
# What a file of the panel holds that only passes the panel on to it (the same text as one file would have had).
PASSED_ON = re.compile(r'^(?:\s*root: (?:\w+\.root|rootItem)|  id: panelBlock|  required property var root|  property alias \w+Item: \w+|'
                       r'  readonly property var \w+: root\.\w+Item|  readonly property var scrollArea: root\.scrollItem)$')


def piece_lines(path):
    """A file of the panel without the lines that only pass the panel on: (comments before it, kind, body lines)."""
    lines = path.read_text().split('\n')
    start = next(i for i, line in enumerate(lines) if re.fullmatch(r'\w+ \{', line))
    comments = []
    i = start - 1
    while i >= 0 and lines[i].startswith('//'):
        comments.insert(0, lines[i])
        i -= 1
    body = [re.sub(r'(\w+) \{ root: [\w.]+; ', r'\1 { ', line) for line in lines[start + 1:] if not PASSED_ON.match(line)]
    while body and body[-1] == '':
        body.pop()
    return comments, lines[start][:-2], body


def panel_text(folder=ROOT):
    """The text of the panel as it was written before its parts were moved into files of their own: Panel.qml with each
    part put back where it is used. Tests that read what the panel does read this."""
    text = (folder / 'Panel.qml').read_text()
    text = re.sub(r'\n// The parts of the panel in files of their own.*?// qmllint disable id-shadows-member\n', '', text, flags=re.S)
    text = re.sub(r'\n  // Parts of the panel that are files of their own.*?  // end of the parts\n', '', text, flags=re.S)

    def part(match):
        pad, name = match[1], match[2]
        path = folder / f'{name}.qml'
        if not path.exists():
            return match[0]
        _, _, body = piece_lines(path)
        first = next(line for line in path.read_text().split('\n') if re.fullmatch(r'\w+ \{', line))
        return '\n'.join([pad + first] + [pad + line if line else '' for line in body])
    text = re.sub(r'^( *)(\w+) \{ (?:id: \w+; )?root: rootItem \}$', part, text, flags=re.M)
    text = re.sub(r'(\w+) \{ root: [\w.]+; ', r'\1 { ', text)
    text = '\n'.join(line for line in text.split('\n') if not re.fullmatch(r'\s*root: rootItem', line))

    def pieces(_):
        out = []
        for name in SHARED_PIECES:
            comments, kind, body = piece_lines(folder / f'{name}.qml')
            out.append('\n'.join(['  ' + c for c in comments] + [f'  component {name}: {kind} {{'] + ['  ' + line if line else '' for line in body]))
        return '\n\n'.join(out)
    return re.sub(r'^  // SectionHead, Note, PanelButton, TimeRow and SliderBlock are files of their own.*$', pieces, text, flags=re.M)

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


NODE = shutil.which('node')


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
        # The search path below holds only the system's folders, and node may be elsewhere (a version manager, GitHub's
        # runners): without it here, tests that need it failed there or were left out (22.12.).
        if NODE:
            # Started by its own path, not through a link: a version manager's start script looks beside itself.
            (self.desktop / 'node').write_text(f'#!/bin/sh\nexec {shlex.quote(NODE)} "$@"\n')
            (self.desktop / 'node').chmod(0o755)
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
