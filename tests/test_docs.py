"""The documents: a short README with the details in docs/DETAILS.md, the pictures still wanted in docs/PICTURES.md,
and a 2.0.0 changelog that starts with what breaks and how to update."""
import json
import re
import unittest

from common import ROOT

README = (ROOT / 'README.md').read_text()
DETAILS_PATH = ROOT / 'docs/DETAILS.md'
PICTURES_PATH = ROOT / 'docs/PICTURES.md'
CHANGELOG = (ROOT / 'CHANGELOG.md').read_text()


def read(path):
    return path.read_text() if path.exists() else ''


def links(text):
    """Every Markdown link and image target, and every <img src>, without a web address or an anchor."""
    found = re.findall(r'\]\(([^)\s]+)\)', text) + re.findall(r'<img [^>]*src="([^"]+)"', text)
    return [t.split('#')[0] for t in found if not re.match(r'[a-z]+:', t) and not t.startswith('#')]


class Readme(unittest.TestCase):
    def test_is_short_and_points_to_the_details(self):
        self.assertTrue(DETAILS_PATH.exists())
        self.assertIn('](docs/DETAILS.md', README)
        self.assertLess(len(README.splitlines()), 150)

    def test_install_update_remove_and_the_update_from_1_9(self):
        for line in ('omarchy plugin add https://github.com/passport0819/sunshift.git --enable',
                     'omarchy plugin update passport0819.sunshift', 'omarchy plugin remove passport0819.sunshift',
                     'Finish the update'):
            self.assertIn(line, README)
        # Install comes before anything long: within the first 40 lines.
        self.assertLess(README.index('omarchy plugin add'), len('\n'.join(README.splitlines()[:40])))

    def test_remove_says_what_it_tidies_up_and_what_stays(self):
        # 2.1, first-use review: removing tidies up by itself (share/removal.py), so the README no longer asks for
        # clicks in the panel first; it says what goes, that this needs the plugin switched on, and what stays. UX C8
        # still holds: the icon 1.9 took out is named as such, not as one the user hid. The place index of about 51 MB
        # stays as well, not only the settings.
        part = ' '.join(README[README.index('## Remove'):README.index('## Commands')].split())
        self.assertIn('omarchy plugin remove passport0819.sunshift', part)
        self.assertNotIn('In the panel first', part)
        self.assertIn('takes out the `Super` + brightness keys', part)
        self.assertIn("brings Omarchy's night-light icon back if Sunshift took it out of the bar", part)
        self.assertIn('1.9', part)
        self.assertIn('switched on', part)
        self.assertNotIn('hid Omarchy', part)
        self.assertIn('about 51 MB', part)
        self.assertIn('~/.cache/sunshift', part)
        self.assertIn('](docs/DETAILS.md#removing)', part)
        details = ' '.join(read(DETAILS_PATH).split('## Removing')[1].split('## Privacy')[0].split())
        # What stays hidden, where the copy lives, and the way by hand when it was switched off.
        self.assertIn("An icon you hid in Omarchy's own settings stays hidden", details)
        self.assertIn('$XDG_RUNTIME_DIR/sunshift/removal', details)
        self.assertIn('omarchy plugin enable passport0819.sunshift', details)
        self.assertIn('`"NightLight"`', details)

    def test_every_link_and_picture_is_there(self):
        for path, text in ((ROOT / 'README.md', README), (DETAILS_PATH, read(DETAILS_PATH)), (PICTURES_PATH, read(PICTURES_PATH))):
            for target in links(text):
                self.assertTrue((path.parent / target).exists(), f'{path.name}: {target}')

    def test_nothing_of_1_9_is_described_as_now(self):
        for name, text in (('README', README), ('DETAILS', read(DETAILS_PATH))):
            # No "Tested with Omarchy" line of 1.9, no systemd, no command in ~/.local/bin,
            # no correction every ten seconds, no replaced toggle script or hidden indicator.
            for old in ('Tested with Omarchy', 'systemctl', 'within ten seconds', 'is hidden',
                        '`omarchy-toggle-nightlight` is\n  handed', 'handed to Sunshift (in programs'):
                self.assertNotIn(old, text, name)
            # install.sh is named only where the update from 1.9 is described.
            for paragraph in text.split('\n\n'):
                if 'install.sh' in paragraph:
                    self.assertIn('1.9', paragraph, name)


class Details(unittest.TestCase):
    def test_holds_what_left_the_readme(self):
        details = read(DETAILS_PATH)
        for heading in ('## In detail', '## Commands', '## Omarchy\'s night light', '## Super + brightness keys',
                        '## Single screens', '## Language', '## Known limits', '## Privacy', '## Tested with'):
            self.assertIn(heading, details)

    def test_tested_with_names_the_measured_versions(self):
        details = read(DETAILS_PATH)
        part = details[details.index('## Tested with'):]
        part = part[:part.index('\n## ', 1)] if '\n## ' in part[1:] else part
        for version in ('Omarchy 4.5.0', 'Hyprland 0.57.1', 'hyprsunset 0.4.0', 'Python 3.14'):
            self.assertIn(version, part)
        self.assertNotIn('not yet', part)
        # Says how far the test went: one laptop, one screen, single screens only with a stand-in.
        self.assertIn('one laptop with one screen', part)
        self.assertIn('python-pywayland', part)
        self.assertIn('stand-in', part)
        # Review of U22: the Tests section says no test runs the Wayland part that needs python-pywayland; this
        # section said single screens were tested "with python-pywayland". It says what was run and what was not.
        self.assertNotIn('(with `python-pywayland`) were tested', part)
        self.assertIn('the Wayland part that needs `python-pywayland` was not run', ' '.join(part.split()))

    def test_requirements_name_a_known_good_version_not_a_minimum(self):
        details = read(DETAILS_PATH)
        part = details[details.index('## Requirements'):details.index('## Tested with')]
        self.assertIn('tested with Omarchy 4.5', part)
        # No older version was measured, so no minimum is claimed.
        self.assertNotRegex(part.lower(), r'minimum|at least|or newer|or later')

    def test_every_command_example_reaches_a_command_of_the_bar(self):
        # Astra on 2.0, A18: an example (status --json) asked for what the program does not know. Each
        # `omarchy-shell passport0819.sunshift …` in README and DETAILS names a function of the service's IPC target
        # with as many arguments as it takes, words in quotes counted as one.
        import shlex
        service = (ROOT / 'Service.qml').read_text()
        takes = {}
        for m in re.finditer(r'function (\w+)\(([^)]*)\): string', service):
            takes.setdefault(m[1], set()).add(len([a for a in m[2].split(',') if a.strip()]))
        seen = 0
        for name in ('README.md', 'docs/DETAILS.md'):
            for m in re.finditer(r'omarchy-shell passport0819\.sunshift ([^`\n|)]*)', (ROOT / name).read_text()):
                text = m[1].split(' #')[0].strip()
                if text in ('', '…'):
                    continue
                words = shlex.split(text)
                seen += 1
                with self.subTest(name=name, example=text):
                    self.assertIn(len(words) - 1, takes.get(words[0], set()))
        self.assertGreater(seen, 40)

class Pictures(unittest.TestCase):
    def test_lists_each_wanted_picture_with_name_and_size(self):
        pictures = read(PICTURES_PATH)
        for what in ('before', 'after', 'panel', 'wheel', 'Screens'):
            self.assertIn(what, pictures)
        names = re.findall(r'`(docs/[a-z0-9-]+\.png)`', pictures)
        self.assertGreaterEqual(len(set(names)), 5)
        self.assertGreaterEqual(len(re.findall(r'\b\d{3,4} × \d{3,4}\b', pictures)), 5)
        # Not shown in the README before they exist.
        for name in names:
            if not (ROOT / name).exists():
                self.assertNotIn(name, README)
                self.assertNotIn(name, read(DETAILS_PATH))


class Changelog(unittest.TestCase):
    def section(self):
        start = CHANGELOG.index('## 2.0.0')
        return CHANGELOG[start:CHANGELOG.index('\n## ', start + 1)]

    def test_breaking_changes_and_the_update_come_first(self):
        heads = re.findall(r'^### (.+)$', self.section(), re.M)
        self.assertEqual(heads[:2], ['Breaking changes', 'Updating from 1.9.x'])
        self.assertIn('New', heads)

    def test_names_each_feature_of_the_release(self):
        section = self.section()
        for word in ('Finish the update', 'clonedFrom', 'sleeps', 'Preview', 'mouse wheel', 'Stays neutral',
                     'keyboard alone', 'German', 'docs/DETAILS.md', 'migration/finish-update.sh', '`result`'):
            self.assertIn(word, section)


class Manifest(unittest.TestCase):
    def test_descriptions_are_one_line_about_2_0(self):
        manifest = json.loads((ROOT / 'manifest.json').read_text())
        for text in (manifest['description'], manifest['barWidget']['description']):
            self.assertNotIn('\n', text)
            self.assertLess(len(text), 160)
            self.assertIn('night light', text.lower())
        self.assertIn("Omarchy's", manifest['description'])


if __name__ == '__main__':
    unittest.main()
