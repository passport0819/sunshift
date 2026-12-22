"""The place list shipped with Sunshift: the same search quality everywhere, without the network."""
import fcntl
import gzip
import json
import itertools
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from zoneinfo import ZoneInfoNotFoundError

from common import ROOT, TempCase, solar
import places


def first(query, country, postal=False):
    found = places.search(query, country, postal)
    return (found[0]['name'], found[0]['timezone']) if found else None


class Offline(TempCase):
    @classmethod
    def setUpClass(cls):
        # An index of its own, built from the shipped files by this class: the shared one of the run is built
        # before any test, so a fault in building would show only in the few Index tests (mutmut, 01.12.).
        cls.folder = tempfile.mkdtemp(prefix='sunshift-places-own-')
        cls.own = mock.patch.dict(os.environ, {'SUNSHIFT_PLACES_INDEX': str(Path(cls.folder) / 'index.sqlite')})
        cls.own.start()

    @classmethod
    def tearDownClass(cls):
        cls.own.stop()
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        super().setUp()
        # Nothing in here may go online.
        self.patch(solar, '_fetch_json', mock.Mock(side_effect=AssertionError('asked the network')))

    def test_checking_a_whole_index_does_not_read_it_whole(self):
        # A17: the check runs on every suggestion while typing. One row per table, not 400,000 names.
        db = places.connect()
        try:
            steps = []
            db.set_progress_handler(lambda: steps.append(1), 100)
            places.probe(db)
            db.set_progress_handler(None, 0)
            self.assertGreater(db.execute('SELECT count(*) FROM names').fetchone()[0], 100_000)
        finally:
            db.close()
        self.assertLess(len(steps) * 100, 2_000)

    def test_names_in_many_languages_and_scripts(self):
        for query, country, name, zone in [
                ('München', 'DE', 'München, Bavaria, Germany', 'Europe/Berlin'),
                ('Munich', 'US', 'Munich, Bavaria, Germany', 'Europe/Berlin'),
                ('Мюнхен', 'RU', 'Мюнхен, Bavaria, Germany', 'Europe/Berlin'),
                ('東京', 'JP', '東京, Tokyo, Japan', 'Asia/Tokyo'),
                ('St. Pölten', 'AT', 'St. Pölten, Lower Austria, Austria', 'Europe/Vienna'),
                ('st polten', 'AT', 'St. Pölten, Lower Austria, Austria', 'Europe/Vienna'),
                ('Sao Paulo', 'BR', 'São Paulo, Brazil', 'America/Sao_Paulo'),
                ('Lagos', 'NG', 'Lagos, Nigeria', 'Africa/Lagos'),  # region of the same name shown once
                ('Mumbai', 'IN', 'Mumbai, Maharashtra, India', 'Asia/Kolkata'),
                ('Reykjavík', 'IS', 'Reykjavík, Capital Region, Iceland', 'Atlantic/Reykjavik')]:
            with self.subTest(query=query):
                self.assertEqual(first(query, country), (name, zone))

    def test_the_part_after_the_comma_in_other_languages(self):
        # Review 01.12. (FEAT-001): "Zürich, Schweiz" and "Frankfurt, Hessen" went to the network, because only the
        # English names of countries and regions were known.
        for query, latitude, zone in [('Zürich, Schweiz', 47.37, 'Europe/Zurich'), ('Frankfurt, Hessen', 50.12, 'Europe/Berlin'),
                                      ('Paris, Frankreich', 48.85, 'Europe/Paris'), ('Wien, Österreich', 48.21, 'Europe/Vienna')]:
            with self.subTest(query=query):
                found = places.search(query, 'DE')
                self.assertTrue(found)
                self.assertEqual((round(found[0]['latitude'], 1), found[0]['timezone']), (round(latitude, 1), zone))
        # A region that does not fit still leaves the place out: Frankfurt am Main is not in Bavaria.
        self.assertFalse([p for p in places.search('Frankfurt, Bayern', 'DE') if abs(p['latitude'] - 50.12) < .1])

    def test_postal_codes_with_a_word_of_letters(self):
        # Review 01.12. (F-004): Malta, Irish Eircodes and Bermuda have codes with a part without digits; they
        # were taken for place names and went to the network.
        for query, country, start in [('VLT 1117', 'MT', 'VLT 1117, Valletta'), ('D02 TYKP', 'IE', 'D02 TYKP, Dublin'),
                                      ('HM 11', 'BM', 'HM 11, Hamilton')]:
            with self.subTest(query=query):
                found = places.search(query, country)
                self.assertTrue(found and found[0]['name'].startswith(start), found[:1])
        self.assertEqual(first('Malta', 'DE')[0].split(',')[0], 'Malta')  # a name stays a name
        # Re-audit 01.12. (F-013): words without a digit are no codes; Malta's routing keys must not catch them.
        for word in ('Planai', 'Plagne', 'Vltava', 'Islet', 'Paris 15'):
            with self.subTest(word=word):
                self.assertFalse(places._code_like(word))

    def test_a_country_whose_codes_are_all_merged(self):
        # Review 01.12. (F-005): Micronesia's codes are one merged beginning; 96941 gave a town in Mexico only.
        self.assertEqual(places.search('96941', 'FM', postal=True)[0]['country'], 'FM')
        self.assertIn('FM', [p['country'] for p in places.search('96941', 'DE', postal=True)])

    def test_places_of_the_same_name_in_one_region_both_stay(self):
        # Review 01.12. (F-009): Richmond near London and Richmond in North Yorkshire looked the same, so the
        # second was dropped as a double.
        found = solar._best(places.search('Richmond, England', 'GB'))
        north = [p for p in found if p['latitude'] > 54]
        self.assertTrue(north, [p['name'] for p in found])
        self.assertEqual(found[0]['name'], 'Richmond, England, United Kingdom')  # the bigger one keeps its name
        self.assertEqual(north[0]['name'], 'Richmond, England, United Kingdom (54.40°N 1.73°W)')
        self.assertEqual(len({p['name'] for p in found}), len(found))

    def test_a_region_or_country_after_a_comma_picks_one_of_many(self):
        self.assertEqual(first('Springfield, Illinois', 'DE'),
                         ('Springfield, Illinois, United States', 'America/Chicago'))
        self.assertEqual(first('Springfield, mass', 'DE')[1], 'America/New_York')
        self.assertEqual(first('Frankfurt, Brandenburg', 'DE')[0], 'Frankfurt, Brandenburg, Germany')  # (Oder)
        self.assertEqual(places.search('Springfield, Atlantis', 'US'), [])

    def test_whole_names_before_beginnings_and_home_before_abroad(self):
        names = [p['name'] for p in places.search('Paris', 'DE')]
        self.assertEqual(names[0], 'Paris, Île-de-France, France')
        self.assertTrue(all(places.norm(n).startswith('paris') for n in names))
        self.assertEqual(places.search('Frankfurt', 'DE')[0]['name'], 'Frankfurt, Hesse, Germany')  # am Main, the biggest

    def test_short_beginnings_bring_the_big_places(self):
        # Review 01.12.: "san" listed thousands of names alphabetically; "ber" showed "Berlijn" before Berlin.
        names = ' '.join(p['name'] for p in places.search('san', 'US')[:6])
        self.assertIn('San Antonio, Texas', names)
        self.assertIn('San Diego, California', names)
        self.assertEqual(places.search('ber', 'DE')[0]['name'], 'Berlin, State of Berlin, Germany')

    def test_an_unlisted_code_of_the_own_country_takes_its_neighbour(self):
        found = places.search('01310-100', 'BR', postal=True)[0]
        self.assertEqual((found['country'], found['timezone']), ('BR', 'America/Sao_Paulo'))
        self.assertLess(abs(found['latitude'] + 23.5), 0.5)  # São Paulo, not elsewhere in Brazil

    def test_postal_codes_around_the_world(self):
        for query, country, start, zone in [
                ('10115', 'DE', '10115, Mitte, State of Berlin, Germany', 'Europe/Berlin'),
                ('90210', 'US', '90210, Beverly Hills, California', 'America/Los_Angeles'),
                ('SW1A 1AA', 'GB', 'SW1A 1AA, City of Westminster', 'Europe/London'),
                ('sw1a1aa', 'GB', 'SW1A1AA, City of Westminster', 'Europe/London'),
                ('75001', 'FR', '75001, Paris', 'Europe/Paris'),
                ('100-0001', 'JP', '100-0001, Chūō, Tokyo', 'Asia/Tokyo'),
                ('1012 JS', 'NL', '1012 JS, Amsterdam', 'Europe/Amsterdam'),
                ('K1A 0B1', 'CA', 'K1A 0B1, Ottawa, Ontario', 'America/Toronto'),
                ('k1a0b1', 'CA', 'K1A0B1, Ottawa, Ontario', 'America/Toronto'),
                ('1012js', 'NL', '1012JS, Amsterdam', 'Europe/Amsterdam'),
                ('01310-100', 'BR', '01310-100', 'America/Sao_Paulo'),  # Brazil lists one code per town
                ('110001', 'IN', '110001, Delhi', 'Asia/Kolkata'),
                ('1000-001', 'PT', '1000-001, Lisbon', 'Europe/Lisbon'),
                ('00-001', 'PL', '00-001, Warsaw', 'Europe/Warsaw'),
                ('2000', 'AU', '2000, Sydney', 'Australia/Sydney')]:
            with self.subTest(query=query):
                name, found = first(query, country, postal=True)
                self.assertTrue(name.startswith(start), name)
                self.assertEqual(found, zone)

    def test_the_same_postal_code_abroad_comes_after_home(self):
        found = places.search('10115', 'US', postal=True)
        self.assertEqual(found[0]['country'], 'US')
        self.assertIn('DE', [p['country'] for p in found])

    def test_a_merged_code_stands_only_for_codes_of_its_length(self):
        # Germany's 1010 (merged 10101-10109) must not answer a six-digit Russian code.
        self.assertNotIn('DE', [p['country'] for p in places.search('101000', 'RU', postal=True)])

    def test_the_place_s_own_name_wins_over_another_spelling(self):
        self.assertEqual(places.search("xi'an", 'CN')[0]['name'], 'Xi’an, Shaanxi, China')
        self.assertEqual(places.search('Bern', 'CH')[0]['country'], 'CH')

    def test_a_country_after_the_comma_by_code_or_name(self):
        for query in ('Springfield, US', 'Springfield, us', 'Springfield, United States'):
            with self.subTest(query=query):
                self.assertEqual(places.search(query, 'DE')[0]['name'], 'Springfield, Missouri, United States')

    def test_a_country_code_after_a_postal_code(self):
        # Carbon on 1.9.2 (F-004): "8001, ZA" was read as a Dutch code with letters; other countries came back under
        # that label, and South Africa fell off the end of the list.
        for query, country in (('8001, CH', 'CH'), ('8001, ZA', 'ZA'), ('8001,za', 'ZA')):
            with self.subTest(query=query):
                found = places.search(query, 'DE', postal=True)
                self.assertEqual([p['country'] for p in found], [country])
                self.assertTrue(found[0]['name'].startswith('8001, ') and country not in found[0]['name'].split(', ')[1:2],
                                found[0]['name'])
        # No country after the comma: the Dutch form as without the comma.
        self.assertEqual(places.search('1012, JS', 'NL', postal=True)[0]['timezone'], 'Europe/Amsterdam')

    def test_up_to_four_times_the_shown_places_go_on_for_sorting(self):
        self.assertEqual(len(places.search('san', 'US')), 24)

    def test_two_characters_and_the_part_before_the_space(self):
        self.assertEqual(places.search('B1', 'GB', postal=True)[0]['name'], 'B1, Birmingham, England, United Kingdom')
        found = places.search('ST1 1AA', 'GB', postal=True)[0]
        self.assertEqual(found['name'], 'ST1 1AA, Stoke-on-Trent, England, United Kingdom')
        self.assertEqual(places.search('L-8541', 'LU', postal=True)[0]['name'], 'L-8541, Saeul, Redange, Luxembourg')

    def test_cutting_a_code_only_where_the_list_holds_parts(self):
        # Britain lists four characters: a typed four-character code is not cut to a British three.
        self.assertEqual([p['country'] for p in places.search('L3ZZ', 'GB', postal=True)], ['CA'])
        self.assertEqual(places.search('H4ZZ', 'CA', postal=True)[0]['name'], 'H4ZZ, Ville-Marie, Quebec, Canada')
        self.assertEqual(places.search('L854ZZ', 'LU', postal=True), [])

    def test_an_irish_eircode_with_or_without_the_space(self):
        # Review of the mutants, 01.12.: without the space it found nothing.
        for query in ('D02 X285', 'D02X285', 'd02x285'):
            with self.subTest(query=query):
                self.assertEqual(places.search(query, 'IE', postal=True)[0]['timezone'], 'Europe/Dublin')
                self.assertIn('Dublin', places.search(query, 'IE', postal=True)[0]['name'])

    def test_a_merged_beginning_is_no_code_of_its_own(self):
        # Mutants, 01.12.: "1211" found Albany, because 01211 to 01219 were merged into a four-digit "1211".
        self.assertNotIn('US', [p['country'] for p in places.search('1211', 'US', postal=True)])
        self.assertNotIn('DE', [p['country'] for p in places.search('1011', 'DE', postal=True)])
        self.assertEqual(places.search('10115', 'DE', postal=True)[0]['country'], 'DE')

    def test_the_nearest_listed_neighbour_of_an_unlisted_code(self):
        self.assertEqual(places.search('2003', 'AU', postal=True)[0]['name'], '2003, Sydney, New South Wales, Australia')
        self.assertTrue(places.search('8970-214', 'PT', postal=True)[0]['name'].startswith('8970-214, Alcoutim'))
        self.assertTrue(places.search('74562', 'US', postal=True)[0]['name'].startswith('74562, Antlers, Oklahoma'))

    def test_a_postal_code_far_from_any_town_of_its_country(self):
        # Mutants, 01.12.: a US code on Okinawa got Alaska's clock, the nearest US zone in zone.tab.
        found = places.search('96374', 'US', postal=True)[0]
        self.assertEqual((found['name'], found['timezone']), ('96374, United States', 'Asia/Tokyo'))
        found = places.search('98751', 'PF', postal=True)[0]
        self.assertEqual(found['name'], '98751, French Polynesia')
        self.assertTrue(found['timezone'].startswith('Pacific/'))

    def test_without_the_data_s_zone_the_country_s_zone_tab_entry(self):
        with mock.patch.object(places, 'ZoneInfo', side_effect=ZoneInfoNotFoundError):
            self.assertEqual(places.search('Windsor, Ontario', 'CA')[0]['timezone'], 'America/Toronto')
            self.assertEqual(places.search('N9A', 'CA', postal=True)[0]['timezone'], 'America/Toronto')

    def test_short_or_unknown_text_finds_nothing(self):
        self.assertEqual(places.search('x', 'DE'), [])
        self.assertEqual(places.search('Qqqqzzzz', 'DE'), [])
        self.assertEqual(places.search('1', 'DE', postal=True), [])

    def test_every_answer_is_a_valid_location(self):
        for query, postal in (('San', False), ('Spring', False), ('10', True), ('100', True)):
            for place in places.search(query, 'DE', postal):
                with self.subTest(place=place['name']):
                    self.assertEqual(solar.validate_location(place)['name'], place['name'])

    def test_the_search_uses_the_list_first(self):
        with mock.patch.object(solar, 'system_country', return_value='DE'):
            self.assertEqual(solar.find_locations('München')[0][0]['name'], 'München, Bavaria, Germany')
            self.assertTrue(solar.find_locations('10115')[0][0]['name'].startswith('10115, Mitte'))


class Index(TempCase):
    """How the index is built, found, locked and cleaned up. These tests build it again and again, so they use a
    small made-up list in the shipped format; Offline builds the real one once and checks what it holds."""
    PLACES = [('Bern', 'Berne|Berna', '46.948', '7.447', 'CH', 'Bern', 'Europe/Zurich', '121631'),
              ('Zürich', 'Zurich|Zuerich', '47.367', '8.550', 'CH', 'Zurich', 'Europe/Zurich', '341730'),
              ('Bern', '', '35.108', '-77.044', 'US', 'North Carolina', 'America/New_York', '29524')]

    @classmethod
    def setUpClass(cls):
        folder = tempfile.mkdtemp(prefix='sunshift-places-small-')
        cls.addClassCleanup(shutil.rmtree, folder)
        cls.data = Path(folder)
        rows = {'places.tsv.gz': cls.PLACES,
                'postcodes.tsv.gz': [('CH', '3000', '46.95', '7.44', ''), ('CH', '80', '47.37', '8.54', '*')],
                'areas.tsv.gz': [('CH', '', 'Schweiz|Suisse'), ('CH', 'Zurich', 'Zürich')]}
        for name, lines in rows.items():
            with gzip.open(cls.data / name, 'wt', encoding='utf-8') as stream:
                stream.writelines('\t'.join(row) + '\n' for row in lines)
        (cls.data / 'countries.tsv').write_text('CH\tSwitzerland\nUS\tUnited States\n', encoding='utf-8')

    def setUp(self):
        super().setUp()
        self.patch(places, 'DATA', self.data)
        # Never the index the run shares with the other classes, nor the user's cache: both hold the real list.
        self.env(SUNSHIFT_PLACES_INDEX=str(self.tmp / 'own' / 'index.sqlite'), XDG_CACHE_HOME=str(self.tmp / 'cache'))

    def test_the_small_list_is_built_like_the_real_one(self):
        db = places.connect()
        try:
            self.assertEqual(db.execute('SELECT count(*) FROM places').fetchone()[0], len(self.PLACES))
            self.assertEqual(places.search_names(db, 'zurich')[0]['name'], 'Zürich, Zurich, Switzerland')
            self.assertEqual(places.search_names(db, 'bern, schweiz')[0]['name'], 'Bern, Switzerland')
            self.assertEqual(db.execute('SELECT n, count FROM lengths').fetchall(), [(4, 1)])
        finally:
            db.close()
        self.assertEqual(places.search('3000', 'CH', postal=True)[0]['timezone'], 'Europe/Zurich')

    def test_the_index_is_the_same_in_batches_of_any_size(self):
        # The build writes places a batch at a time (Astra on 2.0: its peak was 240 MB). Every batch size gives the
        # same tables, and a name counts once per place in its first spelling.
        def content(size):
            path = self.tmp / f'batch-{size}.sqlite'
            with mock.patch.object(places, 'BATCH', size):
                places.build(path)
            db = sqlite3.connect(path)
            try:
                return [db.execute(f'SELECT * FROM {t} ORDER BY 1, 2').fetchall() for t in places.PROBES]  # noqa: S608
            finally:
                db.close()
        whole = content(10_000)
        for size in (1, 2):
            with self.subTest(size=size):
                self.assertEqual(content(size), whole)
        names = whole[1]
        self.assertIn(('zurich', 2, '', 341730), names)  # "Zurich" is the same key as "Zürich": the place's own name
        self.assertIn(('zuerich', 2, 'Zuerich', 341730), names)
        self.assertEqual(len(names), len(set((k, i) for k, i, *_ in names)))

    def test_opening_the_index_loads_no_network_code(self):
        # Path.as_uri() loads urllib.request with ssl and email (17 ms), on every suggestion while typing.
        path = self.tmp / 'empty.sqlite'
        sqlite3.connect(path).execute('CREATE TABLE places(a)').connection.close()
        code = ('import sys\n'
                f'sys.path.insert(0, {str(ROOT / "share")!r})\n'
                'import places\n'
                'places.connect().close()\n'
                'print(" ".join(m for m in ("urllib.request", "http.client", "ssl") if m in sys.modules))\n')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                              env={**os.environ, 'SUNSHIFT_PLACES_INDEX': str(path)})
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr), (0, '', ''))

    def test_built_once_and_rebuilt_for_new_data(self):
        path = self.tmp / 'index-a.sqlite'
        with mock.patch.object(places, 'index_path', return_value=path):
            places.connect().close()
            built = path.stat().st_mtime_ns
            places.connect().close()
            self.assertEqual(path.stat().st_mtime_ns, built)
        newer = self.tmp / 'index-b.sqlite'
        with mock.patch.object(places, 'index_path', return_value=newer):
            places.connect().close()
        # The newest other one stays for a second version side by side (review F-011); older ones go.
        self.assertEqual(sorted(p.name for p in self.tmp.glob('index-*.sqlite')), ['index-a.sqlite', 'index-b.sqlite'])
        with mock.patch.object(places, 'index_path', return_value=self.tmp / 'index-c.sqlite'):
            places.connect().close()
        self.assertEqual(sorted(p.name for p in self.tmp.glob('index-*.sqlite')), ['index-b.sqlite', 'index-c.sqlite'])

    def test_an_index_removed_meanwhile_is_built_again(self):
        path = self.tmp / 'index-r.sqlite'
        real, calls = places.sqlite3.connect, []

        def vanish(target, *args, **kwargs):
            calls.append(target)
            if len(calls) == 2 and str(target).endswith('mode=ro'):
                path.unlink()  # another version's build removed it between the check and the opening
            return real(target, *args, **kwargs)
        with mock.patch.object(places, 'index_path', return_value=path):
            places.connect().close()
            with mock.patch.object(places.sqlite3, 'connect', vanish):
                db = places.connect()
        db.close()
        self.assertTrue(path.exists())

    def test_suggestions_do_not_wait_for_a_build_in_progress(self):
        import fcntl
        path = self.tmp / 'index-c.sqlite'
        with open(self.tmp / '.index.lock', 'w') as lock, mock.patch.object(places, 'index_path', return_value=path):
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIsNone(places.connect(wait=False))
            self.assertEqual(places.search('Bern', 'CH', wait=False), [])

    def test_a_damaged_index_is_built_again(self):
        # Codex on 2.0, F-002: garbage bytes at the index path counted as prepared (sqlite opens lazily), then every
        # search logged "file is not a database" and found nothing.
        path = self.tmp / 'index-g.sqlite'
        path.write_bytes(os.urandom(700))
        with mock.patch.object(places, 'index_path', return_value=path):
            self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')
        self.assertEqual(list(self.tmp.glob('.index-*')), [])

    def test_an_index_that_lost_a_table_is_built_again(self):
        # Re-audit 13.12., Codex F-002: a file whose places table answered but whose names table was gone counted as
        # whole, and every search found nothing.
        path = self.tmp / 'index-t.sqlite'
        with mock.patch.object(places, 'index_path', return_value=path):
            places.connect().close()
            db = sqlite3.connect(path)
            db.execute('DROP TABLE names')
            db.commit()
            db.close()
            self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')

    def test_a_damaged_index_is_not_built_again_while_typing(self):
        import fcntl
        path = self.tmp / 'index-h.sqlite'
        path.write_bytes(b'garbage' * 100)
        with open(self.tmp / '.index.lock', 'w') as lock, mock.patch.object(places, 'index_path', return_value=path):
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIsNone(places.connect(wait=False))
            self.assertEqual(path.read_bytes(), b'garbage' * 100)

    def test_a_damaged_index_that_cannot_be_built_again_is_an_error(self):
        path = self.tmp / 'index-i.sqlite'
        path.write_bytes(b'garbage' * 100)
        with mock.patch.object(places, 'index_path', return_value=path), \
                mock.patch.object(places, 'build', side_effect=sqlite3.OperationalError('disk full')) as build, \
                self.assertRaises(sqlite3.OperationalError):
            places.connect()
        build.assert_called_once()

    def test_a_damaged_index_that_stays_damaged_is_an_error_after_one_rebuild(self):
        path = self.tmp / 'index-j.sqlite'
        path.write_bytes(b'garbage' * 100)
        with mock.patch.object(places, 'index_path', return_value=path), \
                mock.patch.object(places, 'build', side_effect=lambda p: Path(p).write_bytes(b'garbage' * 100)) as build, \
                self.assertRaises(sqlite3.DatabaseError):
            places.connect()
        build.assert_called_once()

    # Astra on 2.0, A17: a file with the right table names but empty tables or other columns counted as whole, and
    # every search then failed with "no such column" or found nothing. Each case is built again once, then searched.
    def unusable(self, name, script):
        path = self.tmp / name
        db = sqlite3.connect(path)
        db.executescript(script)
        db.close()
        builds = []
        real = places.build
        with mock.patch.object(places, 'index_path', return_value=path), \
                mock.patch.object(places, 'build', side_effect=lambda p: builds.append(p) or real(p)):
            self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')
            places.connect().close()  # whole now: not built a second time
        self.assertEqual(builds, [path])

    def test_an_index_with_empty_tables_is_built_again(self):
        self.unusable('index-k.sqlite', '''
            CREATE TABLE places(id INTEGER PRIMARY KEY, name, lat, lon, cc, region, tz, pop);
            CREATE TABLE names(key, id, label, pop); CREATE TABLE postcodes(code, cc, lat, lon, merged);
            CREATE TABLE countries(cc, name); CREATE TABLE areas(key, cc, region); CREATE TABLE lengths(cc, n, count);''')

    def test_an_index_with_other_columns_is_built_again(self):
        self.unusable('index-l.sqlite', '''
            CREATE TABLE places(a); CREATE TABLE names(a); CREATE TABLE postcodes(a); CREATE TABLE countries(a);
            CREATE TABLE areas(a); CREATE TABLE lengths(a);
            INSERT INTO places VALUES (1); INSERT INTO names VALUES (1); INSERT INTO postcodes VALUES (1);
            INSERT INTO countries VALUES (1); INSERT INTO areas VALUES (1); INSERT INTO lengths VALUES (1);''')

    def test_an_index_missing_one_column_is_built_again(self):
        path = self.tmp / 'index-m.sqlite'
        with mock.patch.object(places, 'index_path', return_value=path):
            places.connect().close()
        db = sqlite3.connect(path)
        db.execute('ALTER TABLE names DROP COLUMN label')
        db.commit()
        db.close()
        with mock.patch.object(places, 'index_path', return_value=path):
            self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')

    def corrupted_index(self, name):
        """An index whose first row of every table still reads (so the probe passes) but whose later pages of the
        places are garbage: only a search that reaches them fails."""
        path = self.tmp / name
        # Enough places to fill several pages, Bern last: the first row, which the probe reads, stays whole.
        data = self.tmp / f'data-{name}'
        shutil.copytree(self.data, data)
        fillers = [(f'Filler {n}', '', '46.0', '7.0', 'CH', 'Bern', 'Europe/Zurich', '10') for n in range(1500)]
        with gzip.open(data / 'places.tsv.gz', 'wt', encoding='utf-8') as stream:
            stream.writelines('\t'.join(row) + '\n' for row in [*fillers, self.PLACES[0]])
        with mock.patch.object(places, 'DATA', data), mock.patch.object(places, 'index_path', return_value=path):
            places.connect().close()
        db = sqlite3.connect(path)
        leaves = [row[0] for row in db.execute("SELECT pageno FROM dbstat WHERE name = 'places' AND pagetype = 'leaf' "
                                               'ORDER BY pageno')]
        db.close()
        with open(path, 'r+b') as stream:
            for page in leaves[1:]:
                stream.seek((page - 1) * 4096)
                stream.write(b'\xff' * 4096)
        return path

    def test_an_index_damaged_beyond_the_probe_is_discarded_and_built_again(self):
        path = self.corrupted_index('index-d.sqlite')
        with mock.patch.object(places, 'index_path', return_value=path):
            places.connect().close()  # the probe reads one row per table: it passes
            with self.assertRaises(places.IndexDamaged):
                places.search('Bern', 'CH')
            self.assertFalse(path.exists())
            self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')

    def test_a_damaged_index_says_so_and_the_next_search_works(self):
        for number, (search, found) in enumerate(((lambda: solar.find_locations('Bern', self.tmp), lambda r: r[0][0]['name']),
                                                  (lambda: solar.suggest_locations('Bern'), lambda r: r[0]['name']))):
            with self.subTest(number=number):
                path = self.corrupted_index(f'index-e{number}.sqlite')
                with mock.patch.object(places, 'index_path', return_value=path), \
                        mock.patch.object(solar, 'system_country', return_value='CH'):
                    with self.assertRaisesRegex(solar.PlaceListError, '^The place index on this computer was damaged') as raised:
                        search()
                    self.assertNotIn('reinstall', str(raised.exception).lower())
                    self.assertFalse(path.exists())
                    self.assertEqual(found(search()), 'Bern, Switzerland')

    def test_an_index_with_one_empty_table_is_built_again(self):
        path = self.tmp / 'index-n.sqlite'
        with mock.patch.object(places, 'index_path', return_value=path):
            places.connect().close()
            db = sqlite3.connect(path)
            db.execute('DELETE FROM lengths')
            db.commit()
            db.close()
            self.assertEqual(places.search('3000', 'CH', postal=True)[0]['timezone'], 'Europe/Zurich')

    def test_an_empty_index_that_comes_back_empty_is_an_error_not_no_places(self):
        # No endless repair: one build, then the caller gets the error.
        path = self.tmp / 'index-o.sqlite'
        empty = 'CREATE TABLE places(id, name, lat, lon, cc, region, tz, pop)'

        def build_empty(target):
            db = sqlite3.connect(target)
            db.execute(empty)
            db.close()
        build_empty(path)
        with mock.patch.object(places, 'index_path', return_value=path), \
                mock.patch.object(places, 'build', side_effect=build_empty) as build:
            with self.assertRaisesRegex(sqlite3.DatabaseError, 'no such table|has no'):
                places.search('Bern', 'CH')
        build.assert_called_once()

    def test_damaged_lists_are_an_error_and_leave_no_index(self):
        # A broken row and a cut-off file: the build fails, nothing half is left, and the next search tries again.
        for name, damage in (('places.tsv.gz', b'Bern\t\tnot a number\t7.4\tCH\tBern\tEurope/Zurich\t1\n'),
                             ('postcodes.tsv.gz', None)):
            with self.subTest(name=name):
                data = self.tmp / f'data-{name}'
                shutil.copytree(self.data, data)
                if damage is None:
                    whole = (data / name).read_bytes()
                    (data / name).write_bytes(whole[:len(whole) // 2])
                else:
                    with gzip.open(data / name, 'wb') as stream:
                        stream.write(damage)
                path = self.tmp / f'index-{name}.sqlite'
                with mock.patch.object(places, 'DATA', data), mock.patch.object(places, 'index_path', return_value=path):
                    with self.assertRaises((ValueError, EOFError, OSError)):
                        places.search('Bern', 'CH')
                    self.assertFalse(path.exists())
                    self.assertEqual(list(self.tmp.glob(f'.index-{name}*')), [])
                    shutil.copy(self.data / name, data / name)
                    self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')

    def test_a_full_disk_is_an_error_and_the_next_search_tries_again(self):
        import errno
        path = self.tmp / 'index-p.sqlite'
        real = places._rows

        def full(name):
            if name == 'postcodes.tsv.gz':
                raise OSError(errno.ENOSPC, 'No space left on device')
            return real(name)
        with mock.patch.object(places, 'index_path', return_value=path):
            with mock.patch.object(places, '_rows', full), self.assertRaisesRegex(OSError, 'No space'):
                places.connect()
            self.assertFalse(path.exists())
            self.assertEqual(list(self.tmp.glob('.index-*')), [])
            self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')

    def test_searches_arriving_together_build_the_index_once(self):
        # Several processes at once, the index not built yet: each one gets the place, one build, no half file.
        code = ('import sys\n'
                f'sys.path.insert(0, {str(ROOT / "share")!r})\n'
                'from pathlib import Path\n'
                'import places\n'
                f'places.DATA = Path({str(self.data)!r})\n'
                'real = places.build\n'
                'def counted(path):\n'
                '    print("built", flush=True)\n'
                '    real(path)\n'
                'places.build = counted\n'
                'print(places.search("Bern", "CH")[0]["name"])\n')
        path = self.tmp / 'together' / 'index.sqlite'
        env = {**os.environ, 'SUNSHIFT_PLACES_INDEX': str(path)}
        runs = [subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, env=env) for _ in range(6)]
        outputs = [run.communicate(timeout=60) for run in runs]
        self.assertEqual([run.returncode for run in runs], [0] * 6, outputs)
        lines = [line for out, _ in outputs for line in out.split()]
        self.assertEqual(sum(1 for out, _ in outputs if out.startswith('built')), 1)
        self.assertEqual([out.splitlines()[-1] for out, _ in outputs], ['Bern, Switzerland'] * 6, lines)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ['.index.lock', 'index.sqlite'])

    def test_a_folder_name_with_uri_characters(self):
        # Review 01.12.: '#', '?' or '%' in the path cut the address of the index short.
        path = self.tmp / 'a#b?c%20d' / 'index-d.sqlite'
        with mock.patch.object(places, 'index_path', return_value=path):
            self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')
        self.assertFalse((self.tmp / 'a').exists())  # no stray file named after the cut-off address

    def test_a_stopped_build_leaves_nothing_behind(self):
        # Up to 2.1 the temporary names ended in the process number, since then in letters nobody can guess.
        left = [self.tmp / name for name in ('.index-old.sqlite.4242', '.index-old.sqlite.k3_9xq2a', '.stamp.4242', '.stamp-k3_9xq2a')]
        for path in left:
            path.write_bytes(b'x' * 10)
        with mock.patch.object(places, 'index_path', return_value=self.tmp / 'index-e.sqlite'):
            places.connect().close()
        self.assertEqual([path.name for path in left if path.exists()], [])

    def test_the_cache_is_never_written_through_a_link_put_at_a_temporary_name(self):
        # files-1, network-2: the stamp went to .stamp.<process number>, and through a link that lay there.
        cache, victim = self.tmp / 'cache/sunshift/places', self.tmp / 'notes.txt'
        cache.mkdir(parents=True)
        victim.write_text('keep this')
        with mock.patch.dict(os.environ, {'SUNSHIFT_PLACES_INDEX': ''}):
            digest = places._digest()
            (cache / 'stamp').unlink()
            for name in ('.stamp', f'.index-{digest}.sqlite'):
                (cache / f'{name}.{os.getpid()}').symlink_to(victim)
            index = places.index_path()
            places.build(index)
        self.assertEqual(victim.read_text(), 'keep this')
        self.assertFalse((cache / 'stamp').is_symlink())
        self.assertFalse(index.is_symlink())
        self.assertEqual((cache / 'stamp').read_text().split('\n')[1], digest)
        self.assertTrue((cache / f'.index-{digest}.sqlite.{os.getpid()}').is_symlink(), 'no name that can be guessed is used')

    def test_a_stamp_that_cannot_be_put_in_place_leaves_no_temporary_file(self):
        with mock.patch.object(places.os, 'replace', side_effect=OSError('read-only')):
            self.assertRegex(places._digest(), '^[0-9a-f]{12}$')
        self.assertEqual(list((self.tmp / 'cache/sunshift/places').iterdir()), [])

    def test_a_failed_build_leaves_no_half_index(self):
        import sqlite3
        path = self.tmp / 'index-f.sqlite'
        real = sqlite3.connect

        def failing(name, *args, **kwargs):
            db = real(name, *args, **kwargs)
            if Path(name).name.startswith('.index-f.sqlite.'):
                db.execute('CREATE TABLE places(x)')  # the build's own CREATE then fails, as a full disk would
            return db
        with mock.patch.object(places.sqlite3, 'connect', failing), self.assertRaises(sqlite3.OperationalError):
            places.build(path)
        self.assertEqual(list(self.tmp.glob('.index-*')), [])
        self.assertFalse(path.exists())

    def test_the_index_is_opened_read_only(self):
        db = places.connect()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('CREATE TABLE t(a)')
        finally:
            db.close()

    def test_the_place_for_the_index_can_be_set(self):
        with mock.patch.dict(os.environ, {'SUNSHIFT_PLACES_INDEX': str(self.tmp / 'x.sqlite')}):
            self.assertEqual(places.index_path(), self.tmp / 'x.sqlite')

    def test_missing_folders_are_made(self):
        path = self.tmp / 'p' / 'q' / 'index-g.sqlite'
        with mock.patch.object(places, 'index_path', return_value=path):
            places.connect().close()
        self.assertTrue(path.exists())

    def test_a_search_waits_for_a_build_in_progress(self):
        # Only suggestions skip the wait; Enter waits for the other process's build and then answers.
        path = self.tmp / 'index-h.sqlite'
        lock = open(self.tmp / '.index.lock', 'w')
        fcntl.flock(lock, fcntl.LOCK_EX)
        threading.Timer(.3, lock.close).start()
        with mock.patch.object(places, 'index_path', return_value=path):
            self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')

    def test_opening_the_index_waits_for_a_build_in_progress_by_default(self):
        # The forecast and 'sunshift locate --prepare' call connect() without wait=: they must get the index,
        # not None (mutmut, 01.12.).
        path = self.tmp / 'index-i.sqlite'
        lock = open(self.tmp / '.index.lock', 'w')
        fcntl.flock(lock, fcntl.LOCK_EX)
        threading.Timer(.3, lock.close).start()
        with mock.patch.object(places, 'index_path', return_value=path):
            db = places.connect()
        self.assertIsNotNone(db)
        db.close()

    def test_a_new_index_layout_gets_an_index_of_its_own(self):
        # Without this an index of the old layout would be opened after an update (mutmut, 01.12.).
        with mock.patch.dict('os.environ', {'SUNSHIFT_PLACES_INDEX': ''}):
            name = places.index_path()
            with mock.patch.object(places, 'SCHEMA', places.SCHEMA + 1):
                self.assertNotEqual(places.index_path(), name)

    def test_the_zone_tab_fallback_stays_in_the_country_or_takes_the_nearest(self):
        self.assertEqual(places._zone('X', 'CH', 47.70, 8.68), 'Europe/Zurich')  # not Büsingen across the border
        self.assertEqual(places._zone('X', 'XX', 47.0, 8.5), 'Europe/Zurich')

    def test_the_name_of_the_index_follows_the_data(self):
        with mock.patch.dict('os.environ', {'SUNSHIFT_PLACES_INDEX': '', 'XDG_CACHE_HOME': str(self.tmp)}):
            name = places.index_path()
        # A cache of its own, not next to the program: an update replaces the program folder (IMP-01).
        self.assertEqual(name.parent, self.tmp / 'sunshift' / 'places')
        self.assertRegex(name.name, r'^index-[0-9a-f]{12}\.sqlite$')

    def _own_data(self):
        data = self.tmp / 'data'
        data.mkdir()
        for name in places.FILES:
            shutil.copy(places.DATA / name, data / name)
        return data

    def test_an_update_with_the_same_data_keeps_the_index(self):
        # An update copies the files again (new dates, same content): the 30-second build must not run again.
        data = self._own_data()
        with mock.patch.dict('os.environ', {'SUNSHIFT_PLACES_INDEX': '', 'XDG_CACHE_HOME': str(self.tmp)}), \
                mock.patch.object(places, 'DATA', data):
            before = places.index_path()
            for name in places.FILES:
                os.utime(data / name, (1_000_000, 1_000_000))
            self.assertEqual(places.index_path(), before)
            with open(data / 'countries.tsv', 'a', encoding='utf-8') as f:
                f.write('ZZ\tNowhere\n')
            self.assertNotEqual(places.index_path(), before)

    def test_an_index_left_next_to_the_program_is_removed(self):
        # Versions up to 1.8.3 built it in share/places: that 46 MB file must not stay behind.
        data = self._own_data()
        old = data / 'index-0123456789ab.sqlite'
        old.write_bytes(b'x')
        with mock.patch.dict('os.environ', {'SUNSHIFT_PLACES_INDEX': '', 'XDG_CACHE_HOME': str(self.tmp)}), \
                mock.patch.object(places, 'DATA', data):
            places.connect().close()
            self.assertTrue(places.index_path().exists())
        self.assertFalse(old.exists())

    def test_without_the_list_the_search_is_empty(self):
        with mock.patch.object(places, 'DATA', self.tmp / 'missing'):
            self.assertFalse(places.available())
            self.assertEqual(places.search('Bern', 'CH'), [])

    def test_a_zone_this_computer_does_not_know_falls_back_to_zone_tab(self):
        self.assertEqual(places._zone('Nowhere/Gone', 'CH', 47.37, 8.54), 'Europe/Zurich')


class Nearest(unittest.TestCase):
    def db(self, *rows):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)  # A19: closed, not left to the garbage collector
        db.execute('CREATE TABLE places(id INTEGER PRIMARY KEY, name TEXT, lat REAL, lon REAL, cc TEXT, region TEXT, '
                   'tz TEXT, pop INTEGER)')
        db.executemany('INSERT INTO places(name, lat, lon, cc, region, tz, pop) VALUES (?,?,?,?,?,?,?)', rows)
        return db

    def test_the_nearest_place_across_the_date_line(self):
        # Taveuni in Fiji lies across 180°: a point just east of it is 10 km away, not 359° (IMP-11).
        db = self.db(('Far', -16.8, 170.0, 'FJ', '', 'Pacific/Fiji', 2000),
                     ('Across', -16.8, -179.95, 'FJ', '', 'Pacific/Fiji', 2000))
        self.assertEqual(places.nearest(db, 'FJ', -16.8, 179.95)[0], 'Across')
        self.assertEqual(places.nearest(db, None, -16.8, 179.95)[0], 'Across')

    def test_the_index_has_the_latitude_for_any_country(self):
        db = places.connect()
        try:
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        finally:
            db.close()
        self.assertIn('places_lat', names)

    def test_countries_hold_no_unused_column(self):
        db = places.connect()
        try:
            self.assertEqual([r[1] for r in db.execute('PRAGMA table_info(countries)')], ['cc', 'name'])
        finally:
            db.close()


class Norm(unittest.TestCase):
    @staticmethod
    def slow(text):
        """The full way of norm(), which the shortcut for plain ASCII must match."""
        import re
        import unicodedata
        text = unicodedata.normalize('NFKD', str(text).casefold())
        text = ''.join(c for c in text if not unicodedata.combining(c))
        return ' '.join(re.sub(r'[\W_]+', ' ', text).split())

    def test_plain_ascii_skips_the_unicode_work(self):
        # Three of five names in the lists are plain ASCII; building the index calls norm() half a million times.
        with mock.patch.object(places.unicodedata, 'normalize', side_effect=AssertionError('not for ASCII')):
            self.assertEqual(places.norm('St. Paul_Park  (MN)'), 'st paul park mn')

    def test_the_shortcut_gives_the_same_keys(self):
        samples = [chr(i) for i in range(128)] + [
            'St. Pölten', 'A_B', '  x  ', 'ǅ', 'ﬁ', 'İstanbul', 'Straße', 'L’Andorre', 'São Paulo', '東京',
            "Parròquia d'Andorra la Vella", 'Ñuñoa', 'x\u0301y', 42, 'AD100', 'Saint-Étienne-du-Rouvray']
        for text in samples:
            self.assertEqual(places.norm(text), self.slow(text), repr(text))
        with gzip.open(places.DATA / 'places.tsv.gz', 'rt', encoding='utf-8') as stream:
            for line in itertools.islice(stream, 3000):
                name, others = line.split('\t')[:2]
                for text in [name, *others.split('|')]:
                    self.assertEqual(places.norm(text), self.slow(text), repr(text))


class ShippedData(unittest.TestCase):
    def test_source_and_licence_are_named(self):
        source = json.loads((places.DATA / 'SOURCE.json').read_text())
        self.assertEqual((source['source'], source['license']), ('GeoNames', 'CC BY 4.0'))
        self.assertGreater(source['places'], 150_000)
        self.assertGreater(source['postcode_countries'], 100)
        notice = (ROOT / 'NOTICE').read_text()
        self.assertIn('GeoNames', notice)
        self.assertIn('CC BY 4.0', notice)

    def test_the_description_is_what_the_next_build_would_write(self):
        # Astra on 2.0, A20: SOURCE.json and NOTICE said "1,000 people or more", while GeoNames' list also holds smaller
        # seats and places without a known population. The build now counts them; this runs its description over the
        # shipped rows and compares it with SOURCE.json, and NOTICE says no strict lower limit.
        sys.path.insert(0, str(ROOT / 'tools'))
        self.addCleanup(sys.path.remove, str(ROOT / 'tools'))
        import build_places

        def rows(name):
            with gzip.open(places.DATA / name, 'rt', encoding='utf-8') as stream:
                return [line.rstrip('\n').split('\t') for line in stream]
        source = json.loads((places.DATA / 'SOURCE.json').read_text())
        built = build_places.describe(rows('places.tsv.gz'), rows('postcodes.tsv.gz'), rows('areas.tsv.gz'),
                                      source['downloaded'])
        self.assertEqual(json.dumps(built, indent=2) + '\n', (places.DATA / 'SOURCE.json').read_text())
        self.assertGreater(source['places_without_population'], 0)
        self.assertGreater(source['places_below_1000'], 0)
        for text in ((ROOT / 'NOTICE').read_text(), source['changes'], (ROOT / 'share' / 'places.py').read_text()):
            self.assertNotRegex(' '.join(text.split()), r'1,000 people or more|only places (of|with) 1,000')

    def test_the_files_have_the_documented_columns(self):
        with gzip.open(places.DATA / 'places.tsv.gz', 'rt', encoding='utf-8') as stream:
            row = stream.readline().rstrip('\n').split('\t')
        self.assertEqual(len(row), 8)
        with gzip.open(places.DATA / 'postcodes.tsv.gz', 'rt', encoding='utf-8') as stream:
            rows = [line.rstrip('\n').split('\t') for line in stream]
        self.assertEqual({len(r) for r in rows}, {5})
        self.assertNotIn('AE', {r[0] for r in rows})
        self.assertEqual({r[4] for r in rows}, {'', '*'})


if __name__ == '__main__':
    unittest.main()
