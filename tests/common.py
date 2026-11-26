"""Shared helpers. Every test gets its own temporary directory, so tests can run in parallel."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'share'))
import solar  # noqa: E402
import sunshift  # noqa: E402

# Programs that act on the running desktop. A test must never reach the real ones: Omarchy's display would
# show up on the user's screen, hyprctl and systemctl would change the real night light.
DESKTOP = ('omarchy-osd', 'omarchy-shell', 'omarchy-hw-display', 'hyprctl', 'hyprsunset', 'systemctl',
           'brightnessctl', 'notify-send')


class TempCase(unittest.TestCase):
    """Sunshift's settings and state live in a fresh directory during each test, and the desktop's programs
    are stand-ins that only note their call. A test that needs answers from them puts its own in front."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix='sunshift-test-')
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name)
        self.patch(sunshift, 'CONFIG', self.tmp / 'config')
        self.patch(sunshift, 'STATE', self.tmp / 'state')
        solar._calendar.cache_clear()
        self.addCleanup(solar._calendar.cache_clear)
        self.desktop = self.tmp / 'desktop'
        self.desktop.mkdir()
        for name in DESKTOP:
            (self.desktop / name).write_text(f'#!/bin/bash\necho "{name} $*" >> "{self.tmp}/desktop-calls"\nexit 1\n')
            (self.desktop / name).chmod(0o755)
        self.env(PATH=self.path())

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
