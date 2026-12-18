"""The development tool for mutation tests (tools/mutation.py): which tests it runs, and that it cleans up after itself."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import mutation  # noqa: E402


class WhichTests(unittest.TestCase):
    def test_every_file_of_tests_written_against_mutants_is_run_with_the_others(self):
        # The tests that came out of mutation testing are worth nothing if a later run does not use them: then the
        # mutants they kill come back as survivors, and a test that stopped catching its mutant is never noticed.
        written = sorted(p.stem for p in (ROOT / 'tests').glob('test_mutation_*.py') if p.stem != 'test_mutation_tool')
        self.assertGreaterEqual(len(written), 7)
        self.assertEqual([name for name in written if name not in mutation.TEST_FILES], [])

    def test_this_file_is_not_among_them(self):
        # It runs the tool, not the program: covering it would only cost time.
        self.assertNotIn('test_mutation_tool', mutation.TEST_FILES)


class TimeLimit(unittest.TestCase):
    def test_a_run_over_its_time_ends_the_processes_it_started_too(self):
        # Most tests start the program as a process of its own. A mutant that keeps such a process waiting is ended by
        # the time limit; the process it started must end with it, or it runs on and slows every later mutant.
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as folder:
            note = Path(folder) / 'child'
            wait = 'import os; r, w = os.pipe(); os.read(r, 1)'  # waits for ever, without a clock
            parent = ('import subprocess, sys\n'
                      f'child = subprocess.Popen([sys.executable, "-c", {wait!r}])\n'
                      f'open({str(note)!r}, "w").write(str(child.pid))\n'
                      f'{wait}\n')
            with self.assertRaises(subprocess.TimeoutExpired):
                mutation.run_limited([sys.executable, '-c', parent], 2)
            pid = int(note.read_text())
            deadline = time.monotonic() + 10
            while alive(pid) and time.monotonic() < deadline:
                os.sched_yield()
            self.assertFalse(alive(pid), 'the process the run started is still running')

    def test_a_run_within_its_time_gives_its_output_and_exit_code(self):
        done = mutation.run_limited([sys.executable, '-c', 'import sys; print("out"); sys.exit(3)'], 60)
        self.assertEqual((done.returncode, done.stdout.strip()), (3, 'out'))


def alive(pid):
    """True while the process runs (a finished one that nobody has waited for yet counts as ended)."""
    try:
        state = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state not in ('Z', 'X')


if __name__ == '__main__':
    unittest.main()
