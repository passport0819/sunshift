"""How the program is laid out: files of a size one can read, parts that give their names out again, and parts that
see what a test (or the daemon's caller) replaces in `sunshift`."""
import ast
import importlib
import unittest
from unittest import mock

from common import PROGRAM_FILES, ROOT, sunshift

LONGEST = 2000  # lines
SOURCES = [ROOT / 'share' / name for name in PROGRAM_FILES]


def defined_names(path):
    """The names a file defines at its top level: functions, classes and constants."""
    names = []
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            names += [target.id for target in node.targets if isinstance(target, ast.Name)]
    return names


class Layout(unittest.TestCase):
    def test_no_file_of_the_program_or_the_panel_is_longer_than_it_can_be_read(self):
        for path in SOURCES:
            with self.subTest(file=path.name):
                self.assertLessEqual(len(path.read_text().splitlines()), LONGEST)

    def test_every_part_gives_each_of_its_names_out_again(self):
        # Callers, the other programs of the plugin and the tests reach everything as `sunshift.name`.
        for name in PROGRAM_FILES[1:]:
            part = importlib.import_module(name[:-3])
            for member in defined_names(ROOT / 'share' / name):
                with self.subTest(part=name, name=member):
                    self.assertIs(getattr(sunshift, member), getattr(part, member))

    def test_no_name_is_defined_in_two_files(self):
        seen = {}
        for name in PROGRAM_FILES:
            for member in defined_names(ROOT / 'share' / name):
                self.assertNotIn(member, seen, f'{member} is in {seen.get(member)} and in {name}')
                seen[member] = name

    def test_a_part_sees_a_name_that_a_test_replaces_in_sunshift(self):
        # The parts look up what may be replaced (the programs they call, the clock, the folders) in `sunshift` when
        # they use it; a copy taken at import would leave a test, and the real desktop, talking to the old one.
        asked = []
        with mock.patch.object(sunshift, 'ipc', lambda *args: asked.append(args) or '5000'):
            self.assertEqual(sunshift.screen_temperature(), 5000)
        self.assertEqual(asked, [('temperature',)])
