"""The German interface (gate N7): every word a person sees comes from the catalogues in i18n/, the panel and the
program pick the same words, and German fits where the English did."""
import ast
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest
from unittest import mock

from common import ROOT, TempCase, panel_text, program_text
import i18n
import sunshift

EN = json.loads((ROOT / 'i18n' / 'en.json').read_text())
DE = json.loads((ROOT / 'i18n' / 'de.json').read_text())
QML_FILES = tuple(sorted(p.name for p in ROOT.glob('*.qml') if p.name != 'Strings.qml'))  # the panel is in several files
PY_FILES = ('share/sunshift.py', 'share/holds.py', 'share/desktop.py', 'share/screens.py', 'share/laptop.py', 'share/loop.py', 'share/panel_data.py', 'share/solar.py', 'share/keys.py', 'share/indicator.py', 'share/places.py', 'share/ctm.py', 'migration/menu.py')
LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'')
# A key handed to tr() (the panel's, the service's words.t()), as the first argument.
KEY_BEFORE = re.compile(r'(?:\btr|\bwords\.t)\(\s*$')

# Literals in the QML that are no words for people: commands and their options, settings and state names, paths,
# environment variables, keys of the panel's own test commands, symbols, glyphs and the brand.
NOT_WORDS = {
    '', ' ', ' K', ' · ', '· ', '%', ')', '+', ',', ', ', '.', '/', ':', '?', '{}', '\\"', '\\n', '\\n\\n', '–', '—', '…', '−', 'K', 'Sunshift',
    'Sunshift · ', 'Sunshift ', 'hh:mm', 'px \\"', 'rgba(', '00', '06', '12', '18', '24', '0', '5', '15', '60', '180', '2d',
    '00:00', '07:00', '20:00', '23:00',
    # The name the program gives a held colour in its status file, read back by profileLabel().
    'Hold ',
    # The keys and words of the panel's own test commands (key, locationKey), for scripts.
    'down, up, enter, online',
}
MACHINE = re.compile(r'^(?:--?(?:[A-Za-z][a-z-]*)?|[a-z][A-Za-z0-9_.+-]*|[A-Z_]+|[A-Za-z]+\.(?:js|py|sh|qml)|share/(?:(?:run|removal)\.py|VERSION)|'
                     r'migration/[a-z-]+\.sh|/[\w./-]*|\\u[0-9a-f]{4}(?:\\u[0-9a-f]{4})?|nightlight refresh|nightlight )$')
# Shell code the service runs, and its own words for Omarchy's night-light commands.
SHELL_CODE = re.compile(r'(?:kill|hyprctl|grep|printf|flock|sed|tr|case|cat|brightnessctl) ')


def qml_literals(path):
    """(text, is a tr() key) for every string literal in a QML file, comments left out."""
    found = []
    for line in (ROOT / path).read_text().splitlines():
        pos = 0
        while True:
            m = LITERAL.search(line, pos)
            comment = line.find('//', pos)
            if not m or (comment != -1 and comment < m.start()):
                break
            text = m[1] if m[1] is not None else m[2]
            found.append((text, bool(KEY_BEFORE.search(line[:m.start()]))))
            pos = m.end()
    return found


def qml_keys():
    return {text for path in QML_FILES for text, key in qml_literals(path) if key}


def template(node):
    """The English text an expression makes, with %1, %2 … for what goes in; None when it is no text."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out, n = '', 0
        for part in node.values:
            if isinstance(part, ast.Constant):
                out += part.value
            else:
                n += 1
                out += f'%{n}'
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = template(node.left), template(node.right)
        if left is None and right is None:
            return None
        left = '%1' if left is None else left
        right = '%9' if right is None else right
        merged = left + right
        n = 0

        def renumber(_):
            nonlocal n
            n += 1
            return f'%{n}'
        return re.sub(r'%\d', renumber, merged)
    return None


def texts(node):
    """The English texts an expression can make: both sides of `a if c else b`."""
    if isinstance(node, ast.IfExp):
        return texts(node.body) + texts(node.orelse)
    t = template(node)
    return [t] if t is not None else []


# Messages of the program that no person reads: hyprsunset's own answers (Sunshift's helper speaks its protocol),
# an internal reason a search gives up, a developer's tool, and Python's own error for a missing attribute.
PY_INTERNAL = {
    'No profile is currently loaded', 'Invalid identity value (should be true or false)',
    'Invalid temperature (should be an integer in range 1000-20000)', 'Invalid gamma value (should be in range 0-%1%)',
    'removed meanwhile', 'usage: places.py build', 'module %1 has no attribute %2',
}
RAISES = {'ValueError', 'RuntimeError', 'OSError', 'SystemExit', '_NotSent'}
# Text that is code, not words: the shortcuts' Lua, a database query, the user agent sent to web services.
CODE = re.compile(r'(?s)^(?:.*\n|SELECT |pcall\(|omarchy-shell -q |Sunshift/%1 )')


def python_messages():
    """Every message the program's sources make for people: what they raise, refuse, note, hint, hand to tr(), and
    the sentences they keep in constants."""
    found = {}
    for path in PY_FILES:
        tree = ast.parse((ROOT / path).read_text())
        for node in ast.walk(tree):
            exprs = []
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and getattr(node.exc.func, 'id', None) in RAISES:
                exprs += node.exc.args[:1]
            if isinstance(node, ast.Call):
                name = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
                if name in ('tr', 'refuse', 'said', 'error') and node.args:
                    exprs.append(node.args[0])
                exprs += [k.value for k in node.keywords if k.arg in ('note', 'hint')]
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    name = getattr(target, 'id', None) or getattr(target, 'attr', None)
                    if name in ('note', 'error', 'message', 'too_long') or (isinstance(target, ast.Name) and target.id.isupper()):
                        exprs.append(node.value)
            for expr in exprs:
                for text in texts(expr):
                    if ' ' in text and re.search(r'[A-Za-z]{2}', text) and text not in PY_INTERNAL and not CODE.match(text):
                        found.setdefault(text, f'{path}:{getattr(node, "lineno", "?")}')
    return found


# The errors of migration/finish-update.sh and common.sh, as the panel shows them after "The update did not finish:",
# with the paths for %1 …; stop_here() puts its two parts together.
def migration_messages():
    out = set()

    def numbered(text):
        """The text with %1 … for its variables (a path after one belongs to it)."""
        count = iter(range(1, 100))
        return re.sub(r'\$\{?[A-Za-z_][A-Za-z_0-9]*\}?(?:/[\w$/-]+(?:\.[\w$-]+)*)?|\$\d', lambda _: f'%{next(count)}', text)
    for name in ('finish-update.sh', 'common.sh', 'take-over.sh'):
        for m in re.finditer(r'echo "Error: (.*?)" >&2', (ROOT / 'migration' / name).read_text()):
            if not m[1].startswith('$1, so nothing was changed'):  # stop_here(), below
                out.add(numbered(m[1]))
        # The notes, which the panel shows after a run (final review of 2.1, update-1), without their "Note: ".
        for m in re.finditer(r'echo "Note: (.*?)"(?=;|\s*$)', (ROOT / 'migration' / name).read_text(), re.M):
            out.add(numbered(m[1]))
    # The steps of the preview (finish-update.sh --preview), which say what the real run would do: plan "<text>".
    for name in ('finish-update.sh', 'common.sh'):
        for m in re.finditer(r'\bplan "(.*?)"', (ROOT / 'migration' / name).read_text()):
            out.add(numbered(m[1]))
    # A folder the preview names with everything in it: ServiceLogic.updatePlan puts this one together.
    out.add('Remove %1 and everything in it')
    # The notes put together by put_beside() and those of cleanup.py (test_every_note_of_the_update_is_one_of_these).
    out |= {'the %1 you had before Sunshift is in %2; your newer one is put back.', 'the %1 you had before Sunshift is in %2.',
            'a %1 saved by an earlier update is in %2.',
            '%1 was changed after Sunshift was installed, so it stays as it is. The file you had before is in %2.',
            '%1 could not be opened, so it stays as it is. Files of Sunshift 1.9 that may be in it are not removed; to '
            'remove them yourself, make the folder readable and writable first.',
            '%1 holds files Sunshift 1.9 did not put there, so they stay, and so does the folder.'}
    out.add("a copy of %1 could not be put beside %2, so nothing was changed, but the service of Sunshift 1.9 did not "
            "start again. Start it with 'systemctl --user start sunshift.service'.")
    out.add('a copy of %1 could not be put beside %2, so nothing was changed. Every saved file stays in %3. '
            'Make %4 writable, then try again.')
    return out


def node_available():
    return shutil.which('node') is not None


class Catalogue(unittest.TestCase):
    def test_every_word_in_the_panel_and_service_has_a_german_entry(self):
        missing = sorted(k for k in qml_keys() if k not in DE)
        self.assertEqual(missing, [])

    def test_every_message_of_the_program_has_a_german_entry(self):
        missing = {t: where for t, where in python_messages().items() if t not in DE}
        self.assertEqual(missing, {})

    def test_every_error_of_the_update_has_a_german_entry(self):
        self.assertEqual(sorted(t for t in migration_messages() if t not in DE), [])
        self.assertIn('The update did not finish.', DE)

    def test_every_note_of_the_update_is_one_of_these(self):
        # Final review of 2.1, update-1: the panel shows the notes of "Finish the update". Those written with echo are
        # read from the script; the ones put_beside() puts together and cleanup.py prints are listed by hand above,
        # so here each of them is found in its script, and no note is left out.
        script = (ROOT / 'migration/finish-update.sh').read_text()
        cleanup = ' '.join((ROOT / 'migration/cleanup.py').read_text().replace("'\n", ' ').replace("              '", '').split())
        self.assertEqual(len(re.findall(r'Note: ', script)), len(re.findall(r'echo "Note: ', script)) + 3)
        endings = [quoted or bare for quoted, bare in re.findall(r"\bending=(?:'([^']*)'|([^\s;']+))", script)]
        self.assertEqual(sorted(endings), ['.', '; your newer one is put back.'])
        for head, tail in re.findall(r'put_beside "[^"]+" "Note: (.*?)" "(.*?)"', script):
            for ending in endings if tail == '$ending' else [tail]:
                self.assertIn(re.sub(r'\$conf', '%1', head) + '%2' + ending, migration_messages())
        self.assertEqual(len(re.findall(r"Note: ", cleanup)), 2)
        for text in re.findall(r"Note: \{\w+\}(.*?)'\)", cleanup):
            self.assertIn('%1' + text.replace("' '", ''), migration_messages())
        self.assertIn('"Note: "', (ROOT / 'ServiceLogic.js').read_text())

    def test_no_word_for_people_is_left_outside_the_catalogue(self):
        for path in QML_FILES:
            left = sorted({t for t, key in qml_literals(path) if not key and t not in NOT_WORDS and not MACHINE.match(t)
                           and not SHELL_CODE.search(t)})
            self.assertEqual(left, [], path)

    def test_the_catalogue_holds_no_word_nobody_uses(self):
        used = qml_keys() | set(python_messages()) | migration_messages() | set(SERVICE_USAGE) | EXTRA
        self.assertEqual(sorted(set(DE) - used), [])

    def test_placeholders_match_between_the_languages(self):
        def holes(value):
            forms = value.values() if isinstance(value, dict) else [value]
            return [sorted(set(re.findall(r'%\d', f))) for f in forms]
        for key, value in DE.items():
            for found in holes(value):
                self.assertEqual(found, sorted(set(re.findall(r'%\d', key))), key)
        for key, value in EN.items():
            self.assertIsInstance(value, dict, key)  # en.json holds only plural forms; any other English is its key
            self.assertEqual(set(value), {'one', 'other'}, key)
            self.assertEqual(value['other'], key)
            for found in holes(value):
                self.assertEqual(found, sorted(set(re.findall(r'%\d', key))), key)

    def test_german_counts_have_both_forms(self):
        for key in EN:
            self.assertIsInstance(DE.get(key), dict, key)
            self.assertEqual(set(DE[key]), {'one', 'other'}, key)

    def test_the_bottom_toggles_say_what_a_click_does(self):
        # "Hinweise an" read as a state (the notes are on), not as the action; both toggles say what the click does,
        # the same way.
        for thing in ('settings', 'hints'):
            self.assertTrue(DE[f'Show {thing}'].endswith(' zeigen'), DE[f'Show {thing}'])
            self.assertTrue(DE[f'Hide {thing}'].endswith(' ausblenden'), DE[f'Hide {thing}'])

    def test_buttons_that_show_or_hide_different_things_say_different_things(self):
        # Independent grading of 2.1: "Hide hints" and "Hide these notes" (under the notes of "Finish the update")
        # both read "Hinweise ausblenden", so the two buttons could not be told apart.
        for verb in ('Show ', 'Hide '):
            keys = [key for key in DE if key.startswith(verb) and isinstance(DE[key], str)]
            german = [DE[key] for key in keys]
            self.assertEqual(len(set(german)), len(german), {key: DE[key] for key in keys})
        self.assertIn('Update', DE['Hide these notes'])

    def test_the_folded_area_has_one_german_name(self):
        # Review of U6: the button says "Optionen zeigen", while the hints button beside it spoke of the notes
        # "unter den Einstellungen". The same area gets the same word.
        for key in ('Show settings', 'Hide settings', 'The grey notes under the settings'):
            self.assertIn('Optionen', DE[key], key)
            self.assertNotIn('Einstellungen', DE[key], key)

    def test_the_wifi_note_names_the_waits_the_program_keeps(self):
        # F-309: the note said "when you log in and every 12 hours"; the lookup runs right at the switch, and a
        # login within the wait sends nothing. The numbers are the program's, so a changed wait shows up here.
        import sunshift
        panel = panel_text()
        note = panel[panel.index('function locatedMore()'):]
        english = re.findall(r'root\.tr\("([^"]+)"\)', note[:note.index('\n  }')])
        # The third is for a lookup that rests or cannot run, while the switch is already on (external review of
        # 2.1, F-004): it names the waits but not the switching on.
        self.assertEqual(len(english), 3)
        details = (ROOT / 'docs' / 'DETAILS.md').read_text()
        details = details[details.index('- **Wi-Fi location** (off by default)'):]
        details = ' '.join(details[:details.index('\n- **', 1)].split())
        every, retry = sunshift.RELOCATE_EVERY // 3600, sunshift.RELOCATE_RETRY // 60
        self.assertEqual((every * 3600, retry * 60), (sunshift.RELOCATE_EVERY, sunshift.RELOCATE_RETRY))
        notes = [(text, 'hours', 'minutes', 'log in') for text in english] + \
            [(DE[text], 'Stunden', 'Minuten', 'anmeldest') for text in english]
        for text, hours, minutes, login in notes + [(details, 'hours', 'minutes', 'at login')]:
            with self.subTest(text=text[:40]):
                self.assertIn(f'at most once every {every} {hours}' if hours == 'hours' else f'höchstens einmal alle {every} {hours}', text)
                self.assertIn(f'every {retry} {minutes}' if minutes == 'minutes' else f'alle {retry} {minutes}', text)
                self.assertNotIn(login, text)
                if not text.startswith(('When the place is looked up', 'Wird der Ort gesucht')):
                    self.assertRegex(text, 'right when you switch|sofort beim Einschalten')

    def test_the_catalogue_is_sorted_by_its_keys(self):
        # Review of U3: "NONE" and "NOT PAUSED" stood after "OFF". The keys are in character-code order (capitals
        # before small letters), so an entry has one place to be found and added.
        self.assertEqual(list(DE), sorted(DE))

    def test_the_curve_description_names_the_evening_colour(self):
        # The slider and the notes call the warm colour "Abendfarbe"; the curve's screen-reader sentence said
        # "nachts", a word found nowhere in the settings. The slider title "ABENDS" stays as it is.
        for key in ('Day colour %1 K, night %2 K.', 'Day colour %1 K from %2 to %3, night %4 K.'):
            self.assertIn('Abendfarbe', DE[key], key)
            self.assertNotIn('nachts', DE[key], key)
        self.assertEqual(DE['EVENING'], 'ABENDS')

    def test_the_curve_captions_in_german(self):
        # UX A6: the words written into the curve and the tooltip of the big Kelvin number.
        self.assertEqual([DE['daylight'], DE['warm'], DE['now'], DE['Lower Kelvin is warmer light.']],
                         ['Tageslicht', 'warm', 'jetzt', 'Weniger Kelvin ist wärmeres Licht.'])

    def test_the_hardest_notes_are_in_plain_words(self):
        # UX A8: three notes leaned on words a newcomer does not know ("takes the hold's place", "window class",
        # a bare package name). They stay whole (no More, the user's choice of 03.12.) and say it plainly instead.
        qml = panel_text()
        program = program_text()
        for old in ("takes the hold's place", 'window class is read', 'to keep single screens neutral'):
            self.assertNotIn(old, qml + program, old)
            self.assertFalse([k for k in DE if old in k], old)
        hold = ("A pause still shows true colours. Picking a profile ends the held colour, and holding a colour ends the "
                "profile. Brightness stays with its slider.")
        app = ("For photo editing or films. Add adds the app you used last before opening this panel; Sunshift reads "
               "only the app's name, never what is in its window.")
        screens = 'To leave one screen without the filter, for example a TV, install the extra package python-pywayland.'
        self.assertIn(f'more: root.tr("{hold}")', qml)
        self.assertIn(f'more: root.tr("{app}")', qml)
        self.assertIn(f"SCREENS_HINT = '{screens}'", program)
        self.assertIn('Wählst du ein Profil, endet die gehaltene Farbe, und hältst du eine Farbe, endet das Profil.',
                      DE[hold])
        self.assertIn('Sunshift liest nur den Namen der App, nie, was in ihrem Fenster steht.', DE[app])
        self.assertEqual(DE[screens], 'Um einen Bildschirm ohne Filter zu lassen, etwa einen Fernseher, installiere '
                                      'das Zusatzpaket python-pywayland.')

    def test_notes_say_whom_they_mean(self):
        # The brightness note: it is Sunshift's slider that goes back to 100 %, not the screen that turns bright.
        key = next(k for k in DE if k.startswith("Brightness dims below the screen's own minimum"))
        self.assertIn('Brightness slider', key)
        self.assertIn('Helligkeitsregler', DE[key])
        # The hold note: a pause sets full brightness, so the sentence on brightness speaks of the hold alone.
        hold = DE["A pause still shows true colours. Picking a profile ends the held colour, and holding a colour ends "
                  "the profile. Brightness stays with its slider."]
        self.assertNotIn('beim Schieberegler', hold)
        self.assertIn('Das Halten selbst ändert die Helligkeit nicht', hold)
        # UX B5: "Halten" alone read as a command ("Halten 3400 K"); the hold's words say what is held, as a state.
        self.assertEqual(DE['HOLD'], 'FARBE HALTEN')
        self.assertEqual(DE['Hold %1 K'], '%1 K gehalten')
        self.assertEqual(DE['Hold'], 'Farbe gehalten')
        self.assertEqual(DE['Hold extended'], 'Haltezeit verlängert')
        self.assertEqual(DE['True colours for a while: the filter is off, then fades back.'],
                         'Eine Weile echte Farben: Der Filter ist aus und blendet danach wieder ein.')
        # "nach Minuten" read as a delay; the button is a fixed length of fade.
        self.assertEqual(DE['Fade for set minutes'], 'Feste Übergangszeit')
        fade = next(v for k, v in DE.items() if k.startswith('Lower Kelvin is warmer light. Fade'))
        self.assertNotIn('mit Übergang mit', fade)
        self.assertIn('„Übergang mit Dämmerung“', fade)

    def test_german_says_du_and_never_sie(self):
        formal = re.compile(r'\b(Sie|Ihnen|Ihr|Ihre|Ihren|Ihrem|Ihrer|Ihres)\b')
        for key, value in DE.items():
            for form in (value.values() if isinstance(value, dict) else [value]):
                self.assertIsNone(formal.search(form), f'{key} -> {form}')

    def test_german_is_not_english_left_as_it_was(self):
        # Words that are the same in both languages (brands, commands, units) may stay.
        same = {k for k, v in DE.items() if v == k}
        self.assertEqual(sorted(same - SAME_IN_GERMAN), [])

    def test_the_terms_are_used_alike(self):
        # One German word for one thing, throughout.
        words = ' '.join(f for v in DE.values() for f in (v.values() if isinstance(v, dict) else [v]))
        for avoid in ('Zeitschema', 'Nachtmodus', 'Ortung', 'Wifi', 'WiFi', 'W-LAN', 'Bildschirmfarbe halten', 'Leiste oben',
                      'Hinweistexte', 'Standpunkt'):
            self.assertNotIn(avoid, words)


# Usage lines of the service's own commands (ServiceLogic.command), put into the desktop's language by Service.qml.
SERVICE_USAGE = (
    'Use: omarchy-shell %1 %2',
    'Use: omarchy-shell %1 pause <minutes>   (0: until you resume)',
    'Use: omarchy-shell %1 extend <minutes>',
    'Use: omarchy-shell %1 hold <Kelvin> <minutes>|evening|tomorrow   (0 minutes: until you let go)',
    'Use: omarchy-shell %1 holdExtend <minutes>',
    'Use: omarchy-shell %1 holdColour <Kelvin>',
    "Use: omarchy-shell %1 set '<JSON object of settings>'",
    'Use: omarchy-shell %1 appRemove <window class>',
    'Use: omarchy-shell %1 locate <town or postal code>',
    'Use: omarchy-shell %1 locateOnline <town or postal code>',
    'Use: omarchy-shell %1 preview <Kelvin>|off   (shows the colour for 10 seconds)',
    'Use: omarchy-shell %1 screen <name> follow|neutral   (the names: screens)',
    "Use: omarchy-shell %1 <command>   (see the README's command list)",
)
# Words that reach the catalogue another way: the profiles' names, the days of the week, names the program gives a
# place found via Wi-Fi (shown by the panel), and the service's fallback for a failed update.
EXTRA = {'Reading', 'Movie', 'Candlelight', 'Late night', 'Hold %1 K', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun',
         'Near %1 · Wi-Fi', 'Wi-Fi location · %1, %2', 'The update did not finish.'} | \
    set(sunshift.SETTING_NAMES.values())  # the names the repair gives the settings it reset
# Units and a word German shares with English.
# 'warm': the caption at the bottom of the curve is the same word in German (UX A6).
SAME_IN_GERMAN = {'%1 h %2 min', '%1 min', '+5 min', '15 min', 'min', 'PAUSE', 'neutral', 'warm'}


class Usage(unittest.TestCase):
    @unittest.skipUnless(node_available(), 'node is not installed')
    def test_every_usage_line_of_the_service_has_a_german_entry(self):
        logic = (ROOT / 'ServiceLogic.js').read_text().replace('.pragma library', '')
        names = ['pause', 'extend', 'brightness', 'profile', 'hold', 'holdExtend', 'holdColour', 'set', 'appRemove',
                 'locate', 'locateOnline', 'keys', 'indicator', 'preview', 'screen', 'nothing']
        script = logic + f'\nconsole.log(JSON.stringify({json.dumps(names)}.map(n => command(n, [""]).error)))'
        errors = json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)
        for error in errors:
            self.assertTrue(error.startswith('Use: omarchy-shell passport0819.sunshift '), error)
            localized = i18n.localize(error, lang='de')
            self.assertTrue(localized.startswith('So geht'), (error, localized))
            self.assertNotIn('until you', localized)
            self.assertNotIn('postal code', localized)


class Choice(TempCase):
    def language(self, content):
        path = self.tmp / 'language'
        if content is not None:
            path.write_text(content)
        with mock.patch.dict(os.environ, OMARCHY_LANGUAGE_FILE=str(path)):
            return i18n.language()

    def test_a_catalogue_nested_too_deeply_reads_as_english(self):
        # robustheit-3: RecursionError is no ValueError.
        (self.tmp / 'de.json').write_text('[' * 200000)
        with mock.patch.object(i18n, 'FOLDER', self.tmp), mock.patch.object(i18n, '_cache', {}):
            self.assertEqual(i18n._read('de'), {})

    def test_the_language_follows_omarchys_choice(self):
        self.assertEqual(self.language('de\n'), 'de')
        self.assertEqual(self.language('en\n'), 'en')

    def test_any_other_language_falls_back_to_english(self):
        for code in ('fr', 'pt-BR', 'zh-CN', 'xx', '', '../../etc', 'DE DE', None):
            self.assertEqual(self.language(code), 'en', code)

    def test_without_the_override_the_language_lies_in_the_config_folder(self):
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.tmp)):
            os.environ.pop('OMARCHY_LANGUAGE_FILE', None)
            (self.tmp / 'omarchy').mkdir()
            (self.tmp / 'omarchy' / 'language').write_text('de')
            self.assertEqual(i18n.language(), 'de')

    def test_the_tests_never_read_the_desktops_own_choice(self):
        self.assertIn('OMARCHY_LANGUAGE_FILE', os.environ)
        self.assertFalse(Path(os.environ['OMARCHY_LANGUAGE_FILE']).exists())

    def test_a_missing_key_says_the_english_text(self):
        self.assertEqual(i18n.tr('Nothing like this is in the catalogue %1', 7, lang='de'), 'Nothing like this is in the catalogue 7')
        self.assertEqual(i18n.localize('A program said this.', lang='de'), 'A program said this.')

    def test_a_missing_catalogue_says_english(self):
        with mock.patch.object(i18n, 'FOLDER', self.tmp):
            self.assertEqual(i18n.tr('Following your schedule', lang='de'), 'Following your schedule')
            self.assertEqual(i18n.tr('%1 hours', 1, lang='de'), '1 hours')  # no catalogue, so no plural form either

    def test_a_broken_catalogue_says_english(self):
        (self.tmp / 'de.json').write_text('{ not json')
        (self.tmp / 'en.json').write_text(json.dumps(EN))
        with mock.patch.object(i18n, 'FOLDER', self.tmp):
            self.assertEqual(i18n.tr('Following your schedule', lang='de'), 'Following your schedule')
            self.assertEqual(i18n.tr('%1 hours', 1, lang='de'), '1 hour')


# The same questions to the panel's I18n.js and the program's i18n.py, in German and in English.
CASES = [
    ('t', 'Following your schedule', []),
    ('t', 'Holding %1 K', [3400]),
    ('t', '%1 hours', [1]),
    ('t', '%1 hours', [2]),
    ('t', '%1 minutes earlier', [15]),
    ('t', 'Not in the catalogue %1 %2', ['a', '%1']),
    ('l', 'Sunshift is not running.', []),
    ('l', 'Hold a colour between 1800 and 6500 K, in steps of 100.', []),
    ('l', 'pause_apps: List up to 50 window classes, e.g. ["gimp", "mpv"].', []),
    ('l', 'night: Value must be between 1800 and 6500.', []),
    ('l', 'Near Munich · Wi-Fi', []),
    ('l', 'Hold 3400 K', []),
    ('l', '1 hour', []),
    ('l', '3 hours', []),
    ('l', 'hyprctl: something odd happened', []),
    ('l', '', []),
]


class NoCountOfItsOwn(unittest.TestCase):
    def test_translate_takes_the_plural_from_the_first_value_only(self):
        # wartbarkeit-4: a separate count was passed by i18n.tn alone, which is gone; no caller on either side
        # names one, so the plural form goes by the first value, in the program and in the panel alike.
        self.assertEqual(list(inspect.signature(i18n.translate).parameters), ['cat', 'key', 'args'])
        self.assertIn('function translate(catalogue, key, args) {', (ROOT / 'I18n.js').read_text())
        self.assertEqual(i18n.translate({'%1 h': dict(one='%1 Stunde', other='%1 Stunden')}, '%1 h', (1,)), '1 Stunde')


@unittest.skipUnless(node_available(), 'node is not installed')
class SameWords(unittest.TestCase):
    def node(self, lang):
        catalogue = dict(EN) | (DE if lang == 'de' else {})
        script = (ROOT / 'I18n.js').read_text().replace('.pragma library', '') + \
            f'\nconst C = {json.dumps(catalogue)}, E = {json.dumps(EN)};\n' \
            f'console.log(JSON.stringify({json.dumps(CASES)}.map(([f, k, a]) => f === "t" ? translate(C, k, a) : localize(C, E, k))))'
        return json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)

    def python(self, lang):
        return [i18n.tr(k, *a, lang=lang) if f == 't' else i18n.localize(k, lang=lang) for f, k, a in CASES]

    def test_the_panel_and_the_program_say_the_same(self):
        for lang in ('en', 'de'):
            self.assertEqual(self.node(lang), self.python(lang), lang)

    def test_english_stays_english(self):
        said = self.python('en')
        self.assertEqual(said[:6], ['Following your schedule', 'Holding 3400 K', '1 hour', '2 hours', '15 minutes earlier',
                                    'Not in the catalogue a %1'])
        self.assertEqual(said[6:], [k for f, k, a in CASES[6:]])

    def test_german(self):
        said = self.python('de')
        self.assertEqual(said, [
            'Folgt deinem Zeitplan', '3400 K wird gehalten', '1 Stunde', '2 Stunden', '15 Minuten früher', 'Not in the catalogue a %1',
            'Sunshift läuft nicht.', 'Halte eine Farbe zwischen 1800 und 6500 K, in Schritten von 100.',
            'pause_apps: Höchstens 50 Fensterklassen, z. B. ["gimp", "mpv"].',
            'night: Der Wert muss zwischen 1800 und 6500 liegen.', 'Bei Munich · WLAN', '3400 K gehalten', '1 Stunde',
            '3 Stunden', 'hyprctl: something odd happened', ''])

    def test_the_shells_language_codes_are_read_alike(self):
        script = (ROOT / 'I18n.js').read_text().replace('.pragma library', '') + \
            '\nconsole.log(JSON.stringify(["de", "en", "pt-BR", "fr", "", null, "DE"].map(language)))'
        out = json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out, ['de', 'en', 'en', 'en', 'en', 'en', 'de'])


class InTheProgram(TempCase):
    """The program's answers for people in German, its machine-readable output in English."""

    def german(self):
        path = self.tmp / 'language'
        path.write_text('de\n')
        return mock.patch.dict(os.environ, OMARCHY_LANGUAGE_FILE=str(path))

    def test_status_line_and_times(self):
        import sunshift
        with self.german():
            self.assertEqual(sunshift.status_text({}), 'Folgt deinem Zeitplan')
            self.assertEqual(sunshift.status_text(dict(stopped=True, error=None)), 'Aus · alle Bildschirme neutral')
            self.assertEqual(sunshift.status_text(dict(stopped=True, error=sunshift.NOT_NEUTRAL)),
                             'Aus · Farben nicht zurückgesetzt; führe aus: omarchy-restart-hyprsunset')
            self.assertEqual(sunshift.status_text(dict(app='gimp')), 'Pausiert · gimp ist im Vordergrund')
            self.assertEqual(sunshift.status_text(dict(profile='Hold 3400 K', profile_until='until you let go')),
                             '3400 K gehalten · bis du loslässt')
            self.assertEqual(sunshift.status_text(dict(profile='Movie')), 'Film · bis zum Morgen')
        self.assertEqual(sunshift.status_text({}), 'Following your schedule')

    def test_until_clock_names_tomorrow_and_the_weekday(self):
        import datetime as dt
        from zoneinfo import ZoneInfo
        import sunshift
        zone = ZoneInfo('Europe/Berlin')
        now = dt.datetime(2026, 12, 7, 12, 0, tzinfo=zone).timestamp()  # a Monday
        tomorrow = dt.datetime(2026, 12, 8, 18, 0, tzinfo=zone).timestamp()
        later = dt.datetime(2026, 12, 10, 18, 0, tzinfo=zone).timestamp()
        with self.german():
            self.assertEqual(sunshift.until_clock(tomorrow, zone, now), 'morgen 18:00')
            self.assertEqual(sunshift.until_clock(later, zone, now), 'Do 18:00')
        self.assertEqual(sunshift.until_clock(later, zone, now), 'Thu 18:00')

    def test_errors_and_notes_go_out_in_german(self):
        import contextlib
        import io
        import sunshift
        out = io.StringIO()
        with self.german(), contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            sunshift.answer(lambda: (_ for _ in ()).throw(ValueError('Hold a colour first.')))
        self.assertEqual(json.loads(out.getvalue()), dict(ok=False, error='Halte zuerst eine Farbe.'))
        out = io.StringIO()
        with self.german(), contextlib.redirect_stdout(out):
            sunshift.answer(lambda: dict(note='Super + brightness keys removed', shortcuts=False))
        self.assertEqual(json.loads(out.getvalue()), dict(ok=True, note='Super + Helligkeitstasten entfernt', shortcuts=False))
        with self.german():
            self.assertEqual(sunshift.said('Extension must be positive.'), 'sunshift: Die Verlängerung muss positiv sein.')


class Fits(unittest.TestCase):
    """German fits where the English does, the way Panel.qml lays it out: Omarchy's font is monospaced (JetBrains Mono,
    0.6 em a character) at 11 px on buttons and 10 px for captions; the panel is 380 px wide, and every size grows with
    the font, so the number of characters that fit stays the same. A button gives its label its width less half its
    padding (5 px a side) and the border."""
    WIDTH, GAP, PAD = 380, 6, 10

    @staticmethod
    def chars(width, px):
        return int(width / (px * 0.6))

    def button(self, columns):
        cell = (self.WIDTH - self.GAP * (columns - 1)) / columns
        return self.chars(cell - self.PAD - 2, 11)

    def de(self, key, *args):
        return i18n.translate(i18n.catalogue('de'), key, args)

    def test_buttons_in_rows_of_three(self):
        room = self.button(3)
        for key in ('15 min', '1 hour', '3 hours', '+5 min', '+1 hour', 'Resume', 'Let go'):
            self.assertLessEqual(len(self.de(key)), room, self.de(key))

    def test_the_end_of_a_hold_reads_as_a_button(self):
        # 2.1, first-use review: "Loslassen" read like letting go of the mouse button. The button and the tooltip that
        # names it say "Halten beenden".
        self.assertEqual(self.de('Let go'), 'Halten beenden')
        self.assertIn('Halten beenden', self.de('Hold this colour day and night until you press Let go'))
        self.assertNotIn('Loslassen', json.dumps(i18n.catalogue('de'), ensure_ascii=False))

    def test_buttons_in_rows_of_two(self):
        room = self.button(2)
        for key in ('Until this evening', 'Until tomorrow evening', 'Off', 'On', 'Fixed times', 'Sun times', 'Fade for set minutes',
                    'Fade through twilight', 'Search online', 'Forget searches', 'Finding …'):
            self.assertLessEqual(len(self.de(key)), room, self.de(key))
        for name in ('Reading', 'Movie', 'Candlelight', 'Late night'):
            self.assertLessEqual(len(self.de(name)), room, self.de(name))

    def test_a_chosen_half_needs_no_more_room_than_any_button(self):
        # The chosen half of a pair is the stock Button's selected state: a bold label and no mark beside it (it
        # replaced a check mark, the user's choice of 16.12.). Omarchy's font is monospaced, so bold is as wide, and a
        # choice keeps the padding of any button: every chosen label fits where the plain one does.
        qml = panel_text()
        button = qml.split('component PanelButton: Button {')[1].split('component TimeRow')[0]
        self.assertIn('    horizontalPadding: Style.spacing.controlPaddingX\n', button)
        self.assertNotIn('u2713', qml)
        room = self.button(2)
        for key in ('Off', 'On', 'Fixed times', 'Sun times', 'Fade for set minutes', 'Fade through twilight', 'Finding …',
                    'Reading', 'Movie', 'Candlelight', 'Late night'):
            self.assertLessEqual(len(self.de(key)), room, self.de(key))
            self.assertLessEqual(len(key), room, key)

    def test_buttons_across_the_panel(self):
        room = self.button(1)
        for key in ('Start Sunshift', 'Until you let go', 'Add the app in front', 'Finish the update', 'Try again',
                    'Let Sunshift take over', 'Restart the bar',
                    'Remove Super + brightness keys', 'Add Super + brightness keys', "Hide Omarchy's night-light icon",
                    "Show Omarchy's night-light icon"):
            self.assertLessEqual(len(self.de(key)), room, self.de(key))

    def test_the_bottom_buttons_fit_in_one_row(self):
        # Quit, the settings and the hints share a Flow; in English they fit in one row, and so must German.
        # Each of the two toggles may show either of its labels, so every pairing has to fit.
        for settings in ('Hide settings', 'Show settings'):
            for hints in ('Hide hints', 'Show hints'):
                labels = [self.de('Quit Sunshift'), self.de(settings), self.de(hints)]
                width = sum(len(label) * 11 * 0.6 + 2 * self.PAD + 2 for label in labels) + 2 * self.GAP
                self.assertLessEqual(width, self.WIDTH, labels)

    def test_buttons_beside_a_name_leave_it_room(self):
        # Remove beside an app, the screen's choice beside its name, Change and Use beside the location: at most a
        # third of the panel, so the name keeps the rest.
        for key in ('Remove', 'Stays neutral', 'Follows schedule', 'Change', 'Cancel', 'Use', 'Search'):
            self.assertLessEqual(len(self.de(key)) * 11 * 0.6 + 2 * self.PAD, self.WIDTH / 3, self.de(key))

    def test_section_heads_leave_room_for_their_value(self):
        # A section's title (10 px bold caps) and its value share a line; the value is cut short only when a name
        # in it (an app, a place) is long.
        room = self.chars(self.WIDTH - 6 - 10, 10)
        heads = [('PAUSE', 'UNTIL YOU RESUME'), ('PAUSE', 'SUNSHIFT IS OFF'), ('PAUSE', 'NOT RUNNING'), ('FOR A WHILE', 'NOT PAUSED'), ('PROFILE', 'NONE'),
                 ('SCHEDULE', 'SAME TIMES EVERY DAY'), ('SCREENS', 'ALL ALIKE · SEE BELOW'), ('SCREENS', 'EACH ON ITS OWN'),
                 ('BEDTIME', 'OFF')]
        self.assertLessEqual(len(self.de('BEDTIME')) + len(self.de('FROM %1', '23:00')), room)
        for title, value in heads:
            self.assertLessEqual(len(self.de(title)) + len(self.de(value)), room, (self.de(title), self.de(value)))
        self.assertLessEqual(len(self.de('PAUSE')) + len('01:00:00 · ') + len(self.de('until %1', self.de('tomorrow %1', '20:00'))), room)
        # The brightness head names a hold beside the brightness it holds now (UX B5).
        self.assertLessEqual(len(self.de('BRIGHTNESS')) + len(self.de('now %1 % · %2', 100, self.de('Hold'))), room)
        for title in ('HOLD', 'DAYTIME', 'EVENING', 'FADE', 'BRIGHTNESS', 'LATE COLOUR', 'LATE BRIGHTNESS'):
            value = '6500 K · ' + self.de('twilight · %1 min today', 41)
            self.assertLessEqual(len(self.de(title)) + len(value), room, self.de(title))

    def test_the_state_line_under_the_title(self):
        # Caption bold with 1.2 px between letters, beside the moon and the Kelvin: about 34 characters.
        room = int((self.WIDTH - 28 - 12 - 10 - 28 * 0.6 * 5) / (10 * 0.6 + 1.2))
        for key, args in (('Following your schedule', ()), ('Paused · until you resume', ()), ('Paused · until %1', ('morgen 18:30',)),
                          ('Off · all screens neutral', ()), ('Loading …', ()), ('Not loaded', ()), ('Bedtime · until the morning', ())):
            self.assertLessEqual(len(self.de(key, *args)), room, self.de(key, *args))
        # A hold's status (UX B5): the longest it says is "3400 K gehalten · bis du loslässt".
        hold = i18n.localize('Hold 3400 K', lang='de') + ' · ' + self.de('until you let go')
        self.assertLessEqual(len(hold), room, hold)

    def test_the_times_under_day_and_evening(self):
        # Caption beside the time and its two buttons; the English with twilight is cut short there too, so German
        # is held to the English length where that is longer than the room.
        room = self.chars(self.WIDTH - 8 - 5 * 14 * 0.6 - 10 - 48 - 6 - 48, 10)
        for key, args in (('sunrise %1 · %2', ('06:12', self.de('%1 min later', 30))), ('sunset %1 · %2', ('16:12', self.de('no offset'))),
                          ('no sunrise today · fixed time used', ()), ('no sunset today · fixed time used', ()),
                          ('then %1 min to the late colour', (30,))):
            self.assertLessEqual(len(self.de(key, *args)), room, self.de(key, *args))
        for key, times in (('from dawn %1 · sunrise %2 · %3', ('05:30', '06:12')), ('sunset %1 until dusk %2 · %3', ('16:12', '16:55'))):
            english = i18n.translate(i18n.catalogue('en'), key, (*times, '30 min later'))
            german = self.de(key, *times, self.de('%1 min later', 30))
            self.assertLessEqual(len(german), max(room, len(english)), german)
