"""The documents: a short README with the details in docs/DETAILS.md, the pictures still wanted in docs/PICTURES.md,
and the changelog: the entry of 2.0.0 starts with what breaks and how to update, and the newest entry is the version
the manifest names."""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from common import ROOT, panel_text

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
        self.assertIn('~/.local/state/sunshift/removal', details)
        self.assertIn('omarchy plugin enable passport0819.sunshift', details)
        self.assertIn('`"NightLight"`', details)

    def test_remove_names_what_an_update_needs_first(self):
        # migration-1: removed before "Finish the update", the service, keys and command of 1.9 stay and go on, and
        # the command that deletes the state folder takes the only copy of the files from before 1.9 with it.
        # doku-2: the tidying is the work of a 2.1 the bar has loaded, which a 2.0 still running is not.
        part = ' '.join(README[README.index('## Remove'):README.index('## Commands')].split())
        self.assertIn('**Finish the update** first', part)
        self.assertIn('does not end Sunshift 1.9', part)
        self.assertRegex(part, r'After an update from 2\.0[^.]*`omarchy restart shell`')
        details = ' '.join(read(DETAILS_PATH).split('## Removing')[1].split('## Privacy')[0].split())
        self.assertIn('**Finish the update** first', details)
        self.assertIn('does not end Sunshift 1.9', details)
        self.assertIn('~/.local/share/sunshift/uninstall.sh', details)
        self.assertRegex(details, r'update from 2\.0[^.]*`omarchy restart shell`')
        # The copy is kept by 2.2 and later: "an update changes none of it" held only from there on.
        self.assertIn('from 2.2 on', details)
        # The warning stands before the command, not after it.
        self.assertLess(details.index('~/.local/state/sunshift/install-backup'), details.index('rm -rf ~/.config/sunshift'))
        self.assertIn('your files from before Sunshift 1.9', details)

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
        # Since 22.12. it did run, with virtual screens: the section says so, and what is still missing.
        self.assertIn('with virtual screens', ' '.join(part.split()))
        self.assertIn('No second physical screen was used', ' '.join(part.split()))

    def test_tested_with_says_what_was_run_of_this_version(self):
        # doku-4: the section named only 2.0, three days before the tidying on removal was written. It names this
        # version and distinguishes the isolated installation from a full desktop.
        details = read(DETAILS_PATH)
        part = details[details.index('## Tested with'):]
        part = ' '.join(part[:part.index('\n## ', 1)].split())
        version = json.loads((ROOT / 'manifest.json').read_text())['version']
        self.assertIn('Sunshift ' + '.'.join(version.split('.')[:2]), part)
        self.assertIn('Omarchy removal command', part)
        self.assertIn('temporary installation', part)
        self.assertIn('2.4.0 was removed from a full everyday desktop', part)
        self.assertIn('tests/test_removal.py', part)

    def test_the_key_line_by_hand_keeps_a_linked_file(self):
        # doku-3 = migration-4: `sed -i` puts a new file in the place of a link, so a hyprland.lua linked from a
        # folder of dotfiles lost its link and the linked file kept the line. The command is run as DETAILS gives it.
        details = read(DETAILS_PATH)
        commands = re.findall(r'^sed -i .*sunshift_keys.*$', details, re.M)
        self.assertEqual(len(commands), 1)
        text = ('require("default.hypr.omarchy")\n'
                'pcall(require, "hypr.sunshift_keys")\n'
                '  pcall(require, "hypr.sunshift_keys")\n'
                '-- pcall(require, "hypr.sunshift_keys")\n'
                'pcall(require, "hypr.sunshift_keys_of_mine")\n'
                'pcall(require, "hyprxsunshift_keys")\n')
        kept = text.replace('pcall(require, "hypr.sunshift_keys")\n  pcall(require, "hypr.sunshift_keys")\n', '')
        for linked in (True, False):
            with self.subTest(linked=linked), tempfile.TemporaryDirectory(prefix='sunshift-docs-') as tmp:
                home = Path(tmp) / 'a home'
                file = home / '.config/hypr/hyprland.lua'
                file.parent.mkdir(parents=True)
                target = home / 'dotfiles/hyprland.lua' if linked else file
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
                if linked:
                    file.symlink_to('../../dotfiles/hyprland.lua')
                done = subprocess.run(['bash', '-c', commands[0]], env=dict(PATH='/usr/bin:/bin', HOME=str(home), LC_ALL='C.UTF-8'),
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
                self.assertEqual(file.is_symlink(), linked)
                if linked:
                    self.assertEqual(os.readlink(file), '../../dotfiles/hyprland.lua')
                self.assertEqual(target.read_text(), kept)
                self.assertEqual(sorted(p.name for p in target.parent.iterdir()), ['hyprland.lua'])

    def test_known_limits_name_the_two_rests_of_removing(self):
        # Two accepted rests of the reviews of 2.1 (F-016, F-017), not built on purpose: both are said where the
        # limits are, with the numbers of share/removal.py.
        import importlib.util
        spec = importlib.util.spec_from_file_location('removal_for_docs', ROOT / 'share/removal.py')
        removal = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(removal)
        details = read(DETAILS_PATH)
        part = ' '.join(details[details.index('## Known limits'):details.index('## Tests')].split())
        self.assertIn(f'gone for more than {removal.SURE:g} seconds', part)
        self.assertIn('moved or deleted by hand', part)
        self.assertIn('very first start', part)
        self.assertIn('[Removing](#removing)', part)

    def test_known_limits_name_a_start_during_an_idle_dim(self):
        # Final review of 2.1, dienst-2: a daemon started while an idle dimmer holds the screen down never saw the dip.
        # Built since: the dips are kept in dimmer.json across restarts; only a dip begun while Sunshift was not
        # running stays unknown, and the limits say so.
        details = read(DETAILS_PATH)
        part = ' '.join(details[details.index('## Known limits'):details.index('## Tests')].split())
        self.assertIn('Sunshift knows only the dips it saw or saved.', part)
        self.assertIn('`dimmer.json` in the state folder', part)
        self.assertIn('counts as turning up: Brightness goes to 100 %', part)
        self.assertIn('Move the Brightness slider back where it was.', part)
        self.assertIn('A damaged `dimmer.json` is ignored and named in the panel', part)

    def test_the_tools_the_tests_are_said_to_use_are_called_by_one(self):
        # P7: the line named lua, which no test calls. A tool counts as used when a test file names it as a command
        # (not as the ending of a file or a name in the code).
        line = next(line for line in read(DETAILS_PATH).splitlines() if line.startswith('tests/run.sh  '))
        tools = re.findall(r'\b[a-z0-9]+\b', line.split('also use', 1)[1])
        tools = [tool for tool in tools if tool != 'and']
        self.assertEqual(tools, ['jq', 'node'])
        tests = ''.join(path.read_text() for path in sorted((ROOT / 'tests').glob('test_*.py')) if path.name != 'test_docs.py')
        for tool in [*tools, 'lua']:
            used = re.search(rf"""(?<![\w./])(?:\['{tool}'|which\('{tool}'\)|{tool} -)""", tests) is not None
            self.assertEqual(used, tool in tools, tool)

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

    def test_privacy_says_wifi_location_rests_with_fixed_times(self):
        # Final review of 2.1, datenschutz-1.
        details = ' '.join(read(DETAILS_PATH).split())
        part = details[details.index('- **Wi-Fi location** (off by default)'):details.index('- **A settings file that is broken.**')]
        self.assertIn('With fixed times Wi-Fi location sends nothing, though its switch stays on; it looks the place up '
                      'again once you choose sun times.', part)

    def test_the_take_over_names_the_script_it_runs(self):
        # Final review of 2.1, doku-1: DETAILS said "Let Sunshift take over" runs finish-update.sh. It runs
        # take-over.sh (ServiceLogic.updateScript), which only enables the plugin again; finish-update.sh by hand
        # does nothing on a first install without 1.9.
        details = ' '.join(read(DETAILS_PATH).split())
        part = details[details.index('**Let Sunshift take over**'):details.index('## In detail')]
        self.assertIn('`migration/take-over.sh`', part)
        self.assertNotIn('finish-update.sh', part)
        logic = (ROOT / 'ServiceLogic.js').read_text()
        for name in re.findall(r'migration/[\w.-]+\.sh(?:a256)?\b', read(DETAILS_PATH)):
            self.assertTrue((ROOT / name).exists(), name)
        self.assertIn('"migration/take-over.sh"', logic)

    def test_what_ends_a_preview_and_drops_wheel_notches_is_said_as_the_bar_does_it(self):
        # Final review of 2.1, doku-2 and leiste-2: DETAILS said the brightness keys do not end a preview, although
        # brightness down during a timed pause ends the pause and the preview, and it left a longer pause out. The
        # bar drops wheel notches still waiting for every command of ServiceLogic.endsPreview, the brightness keys
        # and +5 min included, and the sentence named only four of them.
        part = read(DETAILS_PATH).split('**See a colour before the evening.**')[1].split('\n- **')[0]
        part = ' '.join(part.split())
        listed = re.search(r'function endsPreview\(name\) \{ return (\[.*?\])', (ROOT / 'ServiceLogic.js').read_text())[1]
        said = {'pause': 'Pausing', 'resume': 'resuming', 'extend': 'making a pause longer', 'evening': 'Pausing',
                'tomorrow': 'Pausing', 'profile': 'choosing a profile', 'hold': 'holding or letting go of a colour',
                'quit': 'Quit', 'toggle': 'the night-light key', 'brightness': 'brightness down during a timed pause'}
        for name in json.loads(listed):
            self.assertIn(said[name], part, name)
        self.assertNotIn('or the brightness keys do not', part)
        notches = part[part.index('Notches of the wheel'):]
        notches = notches[:notches.index('are dropped')]
        self.assertIn('any of these', notches)
        self.assertIn('brightness key', notches)
        self.assertIn('wheel notches still waiting in the bar', ' '.join(CHANGELOG.split()))

    def test_a_way_by_hand_the_panel_points_to_is_in_that_document(self):
        # Final review of 2.1, doku-3: the note under the Super + brightness keys said to take them out "by hand as
        # the README says"; the README holds no such steps, docs/DETAILS.md does.
        panel = panel_text()
        files = {'the README': ROOT / 'README.md', 'docs/DETAILS.md': DETAILS_PATH}
        pointers = re.findall(r'by hand as (the README|docs/DETAILS\.md) says', panel)
        self.assertEqual(pointers, ['docs/DETAILS.md'])
        for pointer in pointers:
            self.assertIn('sunshift_keys', read(files[pointer]))

class Pictures(unittest.TestCase):
    def test_lists_each_wanted_picture_with_name_and_size(self):
        pictures = read(PICTURES_PATH)
        for what in ('panel', 'wheel', 'Screens'):
            self.assertIn(what, pictures)
        names = re.findall(r'`(docs/[a-z0-9-]+\.png)`', pictures)
        self.assertGreaterEqual(len(set(names)), 5)
        self.assertGreaterEqual(len(re.findall(r'\b\d{3,4} × \d{3,4}\b', pictures)), 5)
        # doku-1 (the half that needs no new picture): the list is about this version, and it names the card of the
        # marketplace, whose panel is an older one.
        version = json.loads((ROOT / 'manifest.json').read_text())['version']
        short = '.'.join(version.split('.')[:2])
        head = pictures[:pictures.index('| File')]
        self.assertIn(f'still wanted for {short}', head)
        self.assertIn(f'Sunshift {short}', head)
        self.assertNotIn('2.0', head)
        # The card of the marketplace and the README's panel show the panel of this version now: there, in their
        # size, and no longer in the list of wanted pictures.
        for name, size in (('preview.png', (1920, 1080)), ('docs/panel.png', (760, 1378)), ('docs/before-after.png', (1600, 600))):
            with self.subTest(name=name):
                head_bytes = (ROOT / name).read_bytes()[:24]
                self.assertEqual(head_bytes[:8], b'\x89PNG\r\n\x1a\n')
                self.assertEqual((int.from_bytes(head_bytes[16:20], 'big'), int.from_bytes(head_bytes[20:24], 'big')), size)
                self.assertEqual([line for line in pictures.splitlines() if line.startswith(f'| `{name}`')], [])
                self.assertIn(f'`{name}`', head)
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


class Newest(unittest.TestCase):
    """The newest entry, whatever its number."""
    def section(self):
        start = CHANGELOG.index('\n## ') + 1
        return CHANGELOG[start:CHANGELOG.index('\n## ', start)]

    def test_is_the_version_of_the_manifest(self):
        self.assertTrue(self.section().startswith('## ' + json.loads((ROOT / 'manifest.json').read_text())['version'] + ' ('))

    def test_each_list_is_one_list(self):
        # doku-5: a blank line in the middle of "Fixed" made two groups of it in the text, and every point a
        # paragraph of its own once rendered. A part is its heading, a blank line, and then points only.
        parts = re.split(r'^### (.+)\n', self.section(), flags=re.M)
        self.assertGreaterEqual(len(parts), 3)  # a small release has one list
        for head, body in zip(parts[1::2], parts[2::2], strict=True):
            with self.subTest(part=head):
                self.assertTrue(body.startswith('\n- '), body[:40])
                self.assertNotIn('\n\n', body.strip('\n'))
                for line in body.strip('\n').splitlines():
                    self.assertRegex(line, r'^(- |  +)\S')
                    self.assertEqual(line, line.rstrip())


class Reviewed(unittest.TestCase):
    """The entry of 2.2.0, which counts the findings of its reviews."""
    def section(self):
        start = CHANGELOG.index('## 2.2.0')
        return CHANGELOG[start:CHANGELOG.index('\n## ', start)]

    def test_the_introduction_counts_what_the_list_holds(self):
        # doku-5: "13 findings" stayed while the last review before the release added its own. The introduction
        # names that review with the numbers of its findings, and each of them is named at a point below.
        intro = ' '.join(self.section().split('### ')[0].split())
        self.assertIn('audit of 2.0', intro)
        last = re.search(r'a last review after that \((\d+) findings, (F-\d+) to (F-\d+)\)', intro)
        self.assertTrue(last, intro)
        named = sorted(set(re.findall(r'\bF-3\d\d\b', self.section().split('### ', 1)[1])))
        self.assertEqual((int(last[1]), last[2], last[3]), (len(named), named[0], named[-1]))
        self.assertEqual(named, [f'F-{number}' for number in range(int(named[0][2:]), int(named[-1][2:]) + 1)])
        # The search by area: the introduction says how its points are told, and there are such points.
        self.assertIn('a name like migration-1', intro)
        self.assertRegex(self.section().split('### ', 1)[1], r'\(migration-1\)')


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
