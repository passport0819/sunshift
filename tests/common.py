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


class TempCase(unittest.TestCase):
    """Sunshift's settings and state live in a fresh directory during each test."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix='sunshift-test-')
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name)
        self.patch(sunshift, 'CONFIG', self.tmp / 'config')
        self.patch(sunshift, 'STATE', self.tmp / 'state')
        solar._calendar.cache_clear()
        self.addCleanup(solar._calendar.cache_clear)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def env(self, **values):
        patcher = mock.patch.dict(os.environ, values)
        patcher.start()
        self.addCleanup(patcher.stop)
