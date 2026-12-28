"""How the program is laid out: files of a size one can read, parts that give their names out again, and parts that
see what a test (or the daemon's caller) replaces in `sunshift`."""
import ast
import importlib
import re
import unittest
from unittest import mock

from common import PROGRAM_FILES, ROOT, SHARED_PIECES, panel_text, sunshift

LONGEST = 2000  # lines
SOURCES = [ROOT / 'share' / name for name in PROGRAM_FILES] + sorted(ROOT.glob('*.qml'))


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


BLOCKS = ('Hero', 'PauseBlock', 'ScheduleBlock', 'BedtimeBlock', 'ScreensBlock', 'LocationBlock', 'WifiBlock')


class PanelParts(unittest.TestCase):
    def test_each_block_of_the_panel_is_used_once_and_has_its_file(self):
        panel = (ROOT / 'Panel.qml').read_text()
        for name in BLOCKS:
            with self.subTest(block=name):
                self.assertEqual(len(re.findall(rf'^ +{name} \{{ (?:id: \w+; )?root: rootItem \}}$', panel, re.M)), 1)
                self.assertTrue((ROOT / f'{name}.qml').exists())

    def test_the_quality_check_names_only_files_that_exist(self):
        # External review of 2.3, F-003: HoldBlock.qml was gone and still named.
        named = re.search(r'^sonar\.sources=(.*)$', (ROOT / '.sonarcloud.properties').read_text(), re.M)[1].split(',')
        self.assertEqual([name for name in named if not (ROOT / name).exists()], [])
        self.assertEqual({path.name for path in ROOT.glob('*.qml')} - set(named), set())

    def test_the_text_of_the_whole_panel_has_nothing_left_of_the_move(self):
        # Tests that read what the panel does take it as one text again (common.panel_text); what only hands the panel on
        # to its parts is not in it, and every part is.
        text = panel_text()
        for left in ('rootItem', 'panelBlock', 'required property var root'):
            self.assertNotIn(left, text)
        for name in SHARED_PIECES:
            self.assertEqual(len(re.findall(rf'^  component {name}: ', text, re.M)), 1)
        for name in BLOCKS:
            self.assertNotRegex(text, rf'^ +{name} \{{', name)

    def test_the_parts_find_the_panel_through_one_property_and_name_the_panel_items_they_need(self):
        # A part takes `root` and names no id of the panel: what it needs of those, the panel hands it as properties.
        for path in sorted(ROOT.glob('*.qml')):
            if path.name in ('Panel.qml', 'Service.qml', 'Strings.qml'):
                continue
            text = path.read_text()
            with self.subTest(part=path.name):
                self.assertIn('required property var root', text)
                own = set(re.findall(r'\bid: (\w+)', text))
                code = re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', re.sub(r'//.*', '', text))
                for item in sorted(set(re.findall(r'\bid: (\w+)', (ROOT / 'Panel.qml').read_text())) - own - {'root', 'rootItem'}):
                    if re.search(rf'(?<![\w.]){item}\b(?!:)', code):
                        self.assertRegex(text, rf'readonly property var {item}: root\.\w+Item', item)

    def test_no_name_stands_for_a_property_and_a_function(self):
        # Review of 2.5, F-005: QML loads a file with both and keeps the property, so each call of the function failed.
        for path in sorted(ROOT.glob('*.qml')):
            text = path.read_text()
            with self.subTest(file=path.name):
                names = set(re.findall(r'^  (?:\w+ )*property [\w<>.]+ (\w+)', text, re.M))  # of the file's own object
                self.assertTrue(names)
                self.assertEqual(names & set(re.findall(r'^  function (\w+)\(', text, re.M)), set())

    def test_each_file_that_uses_the_rules_imports_them(self):
        for path in sorted(ROOT.glob('*.qml')):
            text = path.read_text()
            with self.subTest(file=path.name):
                self.assertEqual('Rules.' in text, 'import "PanelRules.js" as Rules' in text)
