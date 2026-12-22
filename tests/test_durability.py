"""A file that is replaced by a copy is flushed to the disk first, and its folder after (power loss must not leave
an empty or half-written settings file). The order is read from the calls of os.fsync and os.replace."""
import os
import stat
import unittest
from unittest import mock

from common import TempCase, solar, sunshift
import indicator
import keys


class Durable(TempCase):
    def watch(self):
        """Patches os.fsync and os.replace to note, in order, what they were called on."""
        log = []
        real_fsync, real_replace = os.fsync, os.replace

        def fsync(fd):
            log.append('fsync-folder' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'fsync-file')
            return real_fsync(fd)

        def replace(source, target):
            log.append('replace')
            return real_replace(source, target)
        patcher = mock.patch.multiple(os, fsync=fsync, replace=replace)
        patcher.start()
        self.addCleanup(patcher.stop)
        return log

    def check(self, log):
        self.assertEqual(log, ['fsync-file', 'replace', 'fsync-folder'])

    def test_atomic_json(self):
        log = self.watch()
        sunshift.atomic_json(self.tmp / 'a' / 'x.json', {'a': 1})
        self.check(log)
        self.assertEqual((self.tmp / 'a' / 'x.json').read_text(), '{\n  "a": 1\n}\n')

    def test_calendar_cache_file(self):
        log = self.watch()
        solar._write(self.tmp / 'c' / 'x.json', [1, 2])
        self.check(log)
        self.assertEqual((self.tmp / 'c' / 'x.json').read_text(), '[1,2]\n')

    def test_indicator_memory(self):
        log = self.watch()
        indicator.write_memory({'k': 1})
        self.check(log)
        self.assertTrue(indicator.memory_file().exists())

    def test_hyprland_lua_and_menu_file(self):
        target = self.tmp / 'm' / 'hyprland.lua'
        target.parent.mkdir()
        target.write_text('old\n')
        log = self.watch()
        keys.lua().write(target, 'new\n')
        self.check(log)
        self.assertEqual(target.read_text(), 'new\n')

    def writers(self):
        def memory(path):
            self.patch(indicator, 'memory_file', lambda: path)
            indicator.write_memory({'k': 1})
        return {
            'atomic': lambda path: sunshift.atomic_json(path, {'a': 1}),
            'calendar': lambda path: solar._write(path, [1]),
            'memory': memory,
        }

    def test_a_replaced_file_keeps_its_mode_and_a_new_one_is_private(self):
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        for name, write in self.writers().items():
            for mode in (0o644, 0o600):
                with self.subTest(name, mode=oct(mode)):
                    kept = self.tmp / name / f'kept{mode:o}.json'
                    kept.parent.mkdir(exist_ok=True)
                    kept.write_text('{}')
                    kept.chmod(mode)
                    write(kept)
                    self.assertEqual(stat.S_IMODE(kept.stat().st_mode), mode)
            with self.subTest(name, new=True):
                fresh = self.tmp / name / 'fresh.json'
                write(fresh)
                self.assertEqual(stat.S_IMODE(fresh.stat().st_mode), 0o600)
                os.umask(0o000)
                loose = self.tmp / name / 'loose.json'
                write(loose)
                os.umask(0o022)
                self.assertEqual(stat.S_IMODE(loose.stat().st_mode), 0o600)

    def test_a_write_never_touches_the_process_umask(self):
        with mock.patch.object(os, 'umask', side_effect=AssertionError('umask called')) as umask:
            for name, write in self.writers().items():
                with self.subTest(name):
                    write(self.tmp / name / 'new.json')
                    write(self.tmp / name / 'new.json')
            umask.assert_not_called()

    def test_a_folder_that_cannot_be_flushed_does_not_fail_the_write(self):
        # Some file systems refuse fsync on a folder: the file is in place by then, so that is no error.
        real = os.fsync

        def fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(22, 'Invalid argument')
            return real(fd)
        with mock.patch.object(os, 'fsync', fsync):
            sunshift.atomic_json(self.tmp / 'x.json', {'a': 1})
            solar._write(self.tmp / 'y.json', [1])
            indicator.write_memory({'k': 1})
        self.assertTrue((self.tmp / 'x.json').exists() and (self.tmp / 'y.json').exists())


if __name__ == '__main__':
    unittest.main()
