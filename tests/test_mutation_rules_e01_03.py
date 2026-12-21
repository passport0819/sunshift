"""Tests for what a mutation run of the 2.1 review (L12, group "e01-03") left unnoticed in flags of file and folder calls
and in the way the output of Hyprland is read. Each test names the behaviour, not the mutant. What happens "when another
process was quicker" is made by a stand-in for the system call that takes the file away just before the program does:
no clock is waited on."""
import contextlib
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

from common import TempCase, sunshift
import holds  # noqa: E402  (common puts the program's folder on the path)
import keys  # noqa: E402
import removal  # noqa: E402
import screens  # noqa: E402
import solar  # noqa: E402
import test_mutation_loop  # noqa: E402
import test_sunshift  # noqa: E402

VIENNA = dict(name='Vienna', latitude=48.21, longitude=16.37, timezone='Europe/Vienna')


def hyprctl_says(data):
    """subprocess.run as for a program that prints these bytes: bytes as they are, or text decoded as UTF-8 when asked for
    (text=True)."""
    def run(command, **options):
        return subprocess.CompletedProcess(command, 0, stdout=data.decode('utf-8') if options.get('text') else data, stderr='')
    return run


class ReadingHyprland(TempCase):
    """What Hyprland prints is read as text. Bytes that are not plain JSON text (a byte order mark in front) are no answer."""

    MONITORS = b'[{"name": "DP-1", "description": "A screen", "focused": true}]'
    BOM = b'\xef\xbb\xbf'

    def test_the_screens_are_read_from_plain_text_and_not_from_text_with_a_byte_order_mark(self):
        with mock.patch.object(subprocess, 'run', hyprctl_says(self.MONITORS)):
            self.assertEqual(screens.monitors(), [dict(name='DP-1', description='A screen')])
        with mock.patch.object(subprocess, 'run', hyprctl_says(self.BOM + self.MONITORS)):
            self.assertEqual(screens.monitors(), [])

    def test_the_focused_screen_is_read_from_plain_text_and_not_from_text_with_a_byte_order_mark(self):
        with mock.patch.object(subprocess, 'run', hyprctl_says(self.MONITORS)):
            self.assertEqual(sunshift.focused_monitor(), 'DP-1')
        with mock.patch.object(subprocess, 'run', hyprctl_says(self.BOM + self.MONITORS)):
            self.assertIsNone(sunshift.focused_monitor())

    def test_the_shortcuts_are_read_from_plain_text_and_not_from_text_with_a_byte_order_mark(self):
        with mock.patch.object(subprocess, 'run', hyprctl_says(b'[{"key": "F1"}]')):
            self.assertEqual(keys.desktop_binds(), [dict(key='F1')])
        with mock.patch.object(subprocess, 'run', hyprctl_says(self.BOM + b'[{"key": "F1"}]')):
            self.assertIsNone(keys.desktop_binds())


class FoldersThatAreNotThereYet(TempCase):
    """A state or runtime folder whose own parent does not exist yet (a new account has no ~/.local/state): the program
    makes the whole way, as it does for the folder itself."""

    def setUp(self):
        super().setUp()
        self.deep = self.tmp / 'not' / 'there' / 'yet'
        self.patch(sunshift, 'STATE', self.deep / 'state')

    def test_the_check_whether_the_daemon_runs_finds_no_daemon_and_not_a_failure(self):
        self.assertIs(sunshift.daemon_runs(), False)
        self.assertTrue((sunshift.STATE / 'daemon.lock').is_file())

    def test_a_place_found_through_wifi_is_noted_in_a_state_folder_made_for_it(self):
        self.patch(solar, 'locate_wifi', lambda **options: VIENNA)
        self.assertEqual(sunshift.wifi_location(), VIENNA)
        self.assertTrue((sunshift.STATE / 'locate.json').is_file())

    def test_a_pause_is_saved_in_a_state_folder_made_for_it(self):
        holds.pause_action('pause', 30)
        self.assertTrue((sunshift.STATE / 'pause.json').is_file())

    def test_the_pause_that_follows_a_changed_schedule_works_without_a_state_folder(self):
        holds.pause_follows_schedule(1000., test_sunshift.config())
        self.assertTrue((sunshift.STATE / 'pause.lock').is_file())

    def test_taking_consent_back_notes_the_request_for_a_lookup_that_is_under_way_in_a_runtime_folder_made_for_it(self):
        self.patch(sunshift, 'RUNTIME', self.deep / 'run')
        sunshift.atomic_json(sunshift.CONFIG / 'config.json', test_sunshift.config(osm_search=True))
        seen = []

        @contextlib.contextmanager
        def lock():  # what is noted when the settings' lock is waited for
            seen.append((sunshift.RUNTIME / 'osm_search.off').exists())
            yield
        self.patch(sunshift, 'config_lock', lock)
        sunshift.revoke(dict(osm_search=False))
        self.assertEqual(seen, [True])

    def test_a_search_cache_lock_makes_the_folder_it_lies_in(self):
        with solar._CacheLock(self.deep / 'cache'):
            self.assertTrue((self.deep / 'cache' / 'search-cache.lock').is_file())


class WhenAnotherProcessWasQuicker(TempCase):
    """The file or folder the program is about to remove is gone already: that is what it wanted, so it goes on."""

    def race(self, *names):
        """Every removal of a file with one of these names finds it gone: another process took it a moment before."""
        real = os.unlink

        def unlink(path, *args, **options):
            if not args and not options and os.path.basename(os.fspath(path)) in names:
                with contextlib.suppress(FileNotFoundError):
                    real(path)
            return real(path, *args, **options)
        self.patch(os, 'unlink', unlink)

    def test_quit_that_gave_up_says_so_even_when_the_daemon_took_the_mark_away_meanwhile(self):
        sunshift.RUNTIME.mkdir(parents=True, exist_ok=True)

        def daemon_ends_its_quit():
            (sunshift.RUNTIME / sunshift.QUIT).unlink()
            return True  # and it still holds its lock
        self.patch(sunshift, 'daemon_runs', daemon_ends_its_quit)
        with self.assertRaisesRegex(ValueError, 'did not stop in time'):
            sunshift.quit_sunshift(patience=0)

    def plugin(self):
        folder = self.tmp / 'plugin'
        for name in removal.FILES:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text('# ' + name + '\n')
        return folder

    def old_link(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        link = folder / '.removal-link-12-34'
        link.symlink_to('.removal-abcdefgh')
        aged = time.time() - 3600
        os.utime(link, (aged, aged), follow_symlinks=False)
        return link

    def test_the_copy_for_the_removal_is_kept_when_another_start_took_an_old_link_away_first(self):
        state = self.tmp / 'state-of-removal'
        link = self.old_link(state)
        self.race('.removal-link-12-34')
        removal.keep(self.plugin(), state / 'removal')
        self.assertFalse(os.path.lexists(link))
        self.assertTrue((state / 'removal' / 'share' / 'removal.py').is_file())

    def test_the_copy_for_the_removal_is_kept_when_another_start_took_an_old_link_of_the_runtime_folder_away_first(self):
        self.env(XDG_RUNTIME_DIR=str(self.tmp / 'run'))
        link = self.old_link(self.tmp / 'run' / 'sunshift')
        self.race('.removal-link-12-34')
        removal.keep(self.plugin(), self.tmp / 'state-of-removal' / 'removal')
        self.assertFalse(os.path.lexists(link))
        self.assertTrue((self.tmp / 'state-of-removal' / 'removal' / 'share' / 'removal.py').is_file())

    def test_an_old_leftover_in_the_runtime_folder_that_cannot_be_removed_does_not_stop_the_copy(self):
        self.env(XDG_RUNTIME_DIR=str(self.tmp / 'run'))
        leftover = self.tmp / 'run' / 'sunshift' / '.removal-file'  # a file where a folder is expected
        leftover.parent.mkdir(parents=True)
        leftover.write_text('')
        aged = time.time() - 3600
        os.utime(leftover, (aged, aged))
        removal.keep(self.plugin(), self.tmp / 'state-of-removal' / 'removal')
        self.assertTrue((self.tmp / 'state-of-removal' / 'removal' / 'share' / 'removal.py').is_file())

    def test_old_calendars_go_even_when_another_process_took_one_away_first(self):
        folder = self.tmp / 'root' / ('a' * 20)
        folder.mkdir(parents=True)
        for year in (2000, 2001, 2010):
            (folder / f'{year}.json').write_text('{}')
        self.race('2000.json', '2001.json')
        solar._tidy(folder / '2010.json', 2010)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['2010.json'])

    def test_trial_folders_that_cannot_be_removed_do_not_stop_the_others_from_going(self):
        root = self.tmp / 'root'
        root.mkdir()
        elsewhere = self.tmp / 'elsewhere'
        elsewhere.mkdir()
        (elsewhere / 'mine').write_text('')
        (root / '.candidate-link').symlink_to(elsewhere, target_is_directory=True)  # rmtree refuses a link
        (root / '.candidate-real').mkdir()
        (root / '.candidate-real' / 'place').write_text('')
        solar.drop_candidates(root)
        self.assertFalse((root / '.candidate-real').exists())
        self.assertTrue((elsewhere / 'mine').is_file(), 'what the link points at is not touched')

    def test_a_saved_place_stays_saved_when_its_trial_folder_cannot_be_cleaned_up(self):
        self.patch(solar, 'prepare', lambda *a: None)
        self.patch(solar, 'check_offsets', lambda *a, **k: None)
        root = self.tmp / 'root'
        with solar.prepare_checked(root, VIENNA, 2026, 0, 0):
            trial, = root.glob('.candidate-*')
            shutil.rmtree(trial)
            trial.write_text('')  # a file where the folder was: cleaning up it fails


class NightLightKeyRace(test_mutation_loop.LoopCase):
    """Omarchy's night-light key, whose request file is taken away by someone else just before the daemon uses it up."""

    def test_a_key_press_still_pauses_when_its_request_was_taken_away_at_that_moment(self):
        real = os.unlink

        def unlink(path, *args, **options):
            if not args and not options and os.path.basename(os.fspath(path)) == sunshift.TOGGLE_REQUEST:
                with contextlib.suppress(FileNotFoundError):
                    real(path)
            return real(path, *args, **options)
        self.patch(os, 'unlink', unlink)

        def foreign():
            self.advance(sunshift.REASSERT_EVERY)
            self.screen['temperature'] = '5000'

        def key():
            self.screen['temperature'] = '6500'
            sunshift.atomic_json(sunshift.RUNTIME / sunshift.TOGGLE_REQUEST, {})
            self.advance()
        rounds = self.drive([foreign, key, self.advance])
        self.assertEqual([r.status['paused'] for r in rounds[:3]], [False, False, True])

    def sleeping(self):
        case, plain = self, super().sleeping()

        class Sleeper(plain):
            def __init__(self, *args, **options):
                super().__init__(*args, **options)
                case.runtime_at_start = sunshift.RUNTIME.is_dir()
        return Sleeper

    def test_the_daemon_makes_its_runtime_folder_before_the_first_status_even_when_the_folder_above_it_is_missing(self):
        self.patch(sunshift, 'RUNTIME', self.tmp / 'not' / 'there' / 'run')
        self.drive([self.advance])
        self.assertTrue(self.runtime_at_start)


if __name__ == '__main__':
    unittest.main()
