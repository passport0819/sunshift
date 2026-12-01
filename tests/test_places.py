"""The place list shipped with Sunshift: the same search quality everywhere, without the network."""
import gzip
import json
import unittest
from unittest import mock

from common import ROOT, TempCase, solar
import places


def first(query, country, postal=False):
    found = places.search(query, country, postal)
    return (found[0]['name'], found[0]['timezone']) if found else None


class Offline(TempCase):
    def setUp(self):
        super().setUp()
        # Nothing in here may go online.
        self.patch(solar, '_fetch_json', mock.Mock(side_effect=AssertionError('asked the network')))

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
            self.assertEqual(solar.search_locations('München')[0]['name'], 'München, Bavaria, Germany')
            self.assertTrue(solar.search_locations('10115')[0]['name'].startswith('10115, Mitte'))


class Index(TempCase):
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
        self.assertEqual(sorted(p.name for p in self.tmp.glob('index-*.sqlite')), ['index-b.sqlite'])

    def test_suggestions_do_not_wait_for_a_build_in_progress(self):
        import fcntl
        path = self.tmp / 'index-c.sqlite'
        with open(self.tmp / '.index.lock', 'w') as lock, mock.patch.object(places, 'index_path', return_value=path):
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIsNone(places.connect(wait=False))
            self.assertEqual(places.search('Bern', 'CH', wait=False), [])

    def test_a_folder_name_with_uri_characters(self):
        # Review 01.12.: '#', '?' or '%' in the path cut the address of the index short.
        path = self.tmp / 'a#b?c%20d' / 'index-d.sqlite'
        with mock.patch.object(places, 'index_path', return_value=path):
            self.assertEqual(places.search('Bern', 'CH')[0]['name'], 'Bern, Switzerland')
        self.assertFalse((self.tmp / 'a').exists())  # no stray file named after the cut-off address

    def test_a_stopped_build_leaves_nothing_behind(self):
        left = self.tmp / '.index-old.sqlite.4242'
        left.write_bytes(b'x' * 10)
        with mock.patch.object(places, 'index_path', return_value=self.tmp / 'index-e.sqlite'):
            places.connect().close()
        self.assertFalse(left.exists())

    def test_a_failed_build_leaves_no_half_index(self):
        import sqlite3
        path = self.tmp / 'index-f.sqlite'
        real = sqlite3.connect

        def failing(name, *args, **kwargs):
            db = real(name, *args, **kwargs)
            if str(name).endswith(f'.{__import__("os").getpid()}'):
                db.execute('CREATE TABLE places(x)')  # the build's own CREATE then fails, as a full disk would
            return db
        with mock.patch.object(places.sqlite3, 'connect', failing), self.assertRaises(sqlite3.OperationalError):
            places.build(path)
        self.assertEqual(list(self.tmp.glob('.index-*')), [])
        self.assertFalse(path.exists())

    def test_the_name_of_the_index_follows_the_data(self):
        with mock.patch.dict('os.environ', {'SUNSHIFT_PLACES_INDEX': ''}):
            name = places.index_path()
        self.assertEqual(name.parent, places.DATA)
        self.assertRegex(name.name, r'^index-[0-9a-f]{12}\.sqlite$')

    def test_without_the_list_the_search_is_empty(self):
        with mock.patch.object(places, 'DATA', self.tmp / 'missing'):
            self.assertFalse(places.available())
            self.assertEqual(places.search('Bern', 'CH'), [])

    def test_a_zone_this_computer_does_not_know_falls_back_to_zone_tab(self):
        self.assertEqual(places._zone('Nowhere/Gone', 'CH', 47.37, 8.54), 'Europe/Zurich')


class ShippedData(unittest.TestCase):
    def test_source_and_licence_are_named(self):
        source = json.loads((places.DATA / 'SOURCE.json').read_text())
        self.assertEqual((source['source'], source['license']), ('GeoNames', 'CC BY 4.0'))
        self.assertGreater(source['places'], 150_000)
        self.assertGreater(source['postcode_countries'], 100)
        notice = (ROOT / 'NOTICE').read_text()
        self.assertIn('GeoNames', notice)
        self.assertIn('CC BY 4.0', notice)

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
