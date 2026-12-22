#!/usr/bin/env python3
"""Build Sunshift's offline place list from GeoNames dumps (CC BY 4.0, https://www.geonames.org).

Download these files from https://download.geonames.org/export/ into one folder and unpack the zips:
  dump/cities1000.zip         -> cities1000.txt
  dump/alternateNamesV2.zip   -> alternateNamesV2.txt
  dump/admin1CodesASCII.txt
  dump/countryInfo.txt
  zip/allCountries.zip        -> postal/allCountries.txt   (the postal code dump, unpacked into a subfolder)

Then run:  tools/build_places.py <that folder> [share/places]

Output (deterministic, so a rebuild from the same dumps gives the same bytes):
  places.tsv.gz     name, other names (|-separated), latitude, longitude, country, region, time zone, population
                    (0 where GeoNames knows none)
  postcodes.tsv.gz  country, postal code without spaces or dashes (upper case), latitude, longitude,
                    '*' if the code is the shared beginning of merged neighbours
  countries.tsv     country code, English name
  areas.tsv.gz      country code, region ('' for the country itself), other names of it (|-separated): in the
                    country's languages and the widely used ones, so "Zürich, Schweiz" or "Frankfurt, Hessen"
                    is understood without the network
  SOURCE.json       where and when the data came from
"""
import collections
import datetime as dt
import gzip
import io
import json
import math
import re
import sys
import unicodedata
from pathlib import Path

# Other names kept for a place: its country's own languages for every place, and these widely used
# languages for places of 50,000 people and more (München and Мюнхен, but not every village in Japanese).
MAJOR = {'ar', 'bn', 'cs', 'de', 'el', 'en', 'es', 'fa', 'fr', 'he', 'hi', 'id', 'it', 'ja', 'ko', 'nl', 'pl', 'pt',
         'ru', 'sv', 'th', 'tr', 'uk', 'vi', 'zh'}
MAJOR_FROM = 50_000
# Not names: links, airport and other codes, postal codes, historic spellings of the French Revolution.
NOT_NAMES = {'link', 'post', 'iata', 'icao', 'faac', 'abbr', 'wkdt', 'unlc', 'tcid', 'fr_1793'}
# The United Arab Emirates have no postal codes; the dump holds address numbers there instead.
NO_POSTAL = {'AE'}
MERGE_KM = 3  # postal codes that share all but the last character and lie this close become one entry
MIN_MERGED = 4  # but a merged code keeps four characters: shorter ones would mix up whole regions


def norm(text):
    """Lower case without accents, the form searches compare (same as places.norm)."""
    text = unicodedata.normalize('NFKD', text.casefold())
    return ''.join(c for c in text if not unicodedata.combining(c)).strip()


def km(lat1, lon1, lat2, lon2):
    rad = math.radians
    a = (math.sin(rad(lat2 - lat1) / 2) ** 2
         + math.cos(rad(lat1)) * math.cos(rad(lat2)) * math.sin(rad(lon2 - lon1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(min(1.0, a)))


def clean(text):
    return ' '.join(text.replace('|', ' ').replace('\t', ' ').split())


def read_tsv(path):
    with open(path, encoding='utf-8') as stream:
        for line in stream:
            if not line.startswith('#'):
                yield line.rstrip('\n').split('\t')


def countries(folder):
    names, languages, ids = {}, {}, {}
    for f in read_tsv(folder / 'countryInfo.txt'):
        if len(f) > 15 and re.fullmatch('[A-Z]{2}', f[0]):
            names[f[0]] = clean(f[4])
            languages[f[0]] = {x.split('-')[0] for x in f[15].split(',') if x}
            if len(f) > 16 and f[16]:
                ids[f[16]] = (f[0], '', names[f[0]])
    return names, languages, ids


def areas(folder, languages, ids):
    """Other names of the countries and regions, for the part after a comma: the country's own languages and
    the widely used ones, never historic or colloquial names."""
    ids = dict(ids)
    for f in read_tsv(folder / 'admin1CodesASCII.txt'):
        if len(f) > 3 and f[3] and '.' in f[0]:
            ids[f[3]] = (f[0].split('.')[0], clean(f[1]), clean(f[1]))
    others = collections.defaultdict(set)
    for f in read_tsv(folder / 'alternateNamesV2.txt'):
        area = ids.get(f[1]) if len(f) > 3 else None
        if area is None:
            continue
        language = f[2].split('-')[0]
        historic = len(f) > 7 and (f[6] == '1' or f[7] == '1')
        if language in NOT_NAMES or historic or not 0 < len(f[3]) < 60:
            continue
        if language == '' or language in MAJOR or language in languages.get(area[0], ()):
            others[area[:2]].add(clean(f[3]))
    rows = []
    for (cc, region), found in others.items():
        english = next(a[2] for a in ids.values() if a[:2] == (cc, region))
        seen, names = {norm(english)}, []
        for other in sorted(found):
            if other and norm(other) not in seen:
                seen.add(norm(other))
                names.append(other)
        if names:
            rows.append((cc, region, '|'.join(names)))
    return sorted(rows)


def places(folder, languages):
    regions = {f[0]: clean(f[1]) for f in read_tsv(folder / 'admin1CodesASCII.txt') if len(f) > 1}
    rows = {}
    for f in read_tsv(folder / 'cities1000.txt'):
        if len(f) < 19 or not f[17]:
            continue
        rows[f[0]] = f
    others = collections.defaultdict(set)
    for f in read_tsv(folder / 'alternateNamesV2.txt'):
        row = rows.get(f[1]) if len(f) > 3 else None
        if row is None:
            continue
        language = f[2].split('-')[0]
        historic = len(f) > 7 and (f[6] == '1' or f[7] == '1')  # colloquial or historic
        if language in NOT_NAMES or historic or not 0 < len(f[3]) < 60:
            continue
        if language == '' or language in languages.get(row[8], ()) or (
                language in MAJOR and int(row[14] or 0) >= MAJOR_FROM):
            others[f[1]].add(clean(f[3]))
    out = []
    for gid, f in rows.items():
        name = clean(f[1])
        seen, names = {norm(name)}, []
        for other in [clean(f[2]), *sorted(others.get(gid, ()))]:
            if other and norm(other) not in seen:
                seen.add(norm(other))
                names.append(other)
        out.append((name, '|'.join(names), f'{float(f[4]):.3f}', f'{float(f[5]):.3f}', f[8],
                    regions.get(f'{f[8]}.{f[10]}', ''), f[17], str(int(f[14] or 0))))
    out.sort(key=lambda r: (r[4], norm(r[0]), r[2], r[3]))
    return out


def postcodes(folder):
    codes = collections.defaultdict(dict)
    for f in read_tsv(folder / 'postal' / 'allCountries.txt'):
        if len(f) < 11 or not f[9] or not f[10] or f[0] in NO_POSTAL:
            continue
        code = re.sub(r'[\s-]', '', f[1]).upper()
        if code:
            codes[f[0]].setdefault(code, (float(f[9]), float(f[10]), ''))
    for found in codes.values():
        # Dense countries (Portugal, Singapore, Japan) list a code per street or building: codes that differ
        # only in the last character and lie within MERGE_KM become their shared prefix. A search for the
        # full code then finds the prefix.
        merged = True
        while merged:
            merged = False
            groups = collections.defaultdict(list)
            for code in found:
                if len(code) > MIN_MERGED:
                    groups[code[:-1]].append(code)
            for prefix, members in groups.items():
                if len(members) < 2 or prefix in found:
                    continue
                points = [found[m] for m in members]
                lat = sum(p[0] for p in points) / len(points)
                lon = sum(p[1] for p in points) / len(points)
                if all(km(lat, lon, p[0], p[1]) <= MERGE_KM for p in points):
                    for member in members:
                        del found[member]
                    found[prefix] = (lat, lon, '*')
                    merged = True
    # The fifth column marks a merged prefix: a search may shorten a code to reach it.
    return [(cc, code, f'{lat:.2f}', f'{lon:.2f}', mark)
            for cc in sorted(codes) for code, (lat, lon, mark) in sorted(codes[cc].items())]


def write_gz(path, rows):
    text = ''.join('\t'.join(row) + '\n' for row in rows).encode()
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode='wb', compresslevel=9, mtime=0) as stream:
        stream.write(text)
    path.write_bytes(buffer.getvalue())


def main():
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    folder = Path(sys.argv[1])
    target = Path(sys.argv[2] if len(sys.argv) == 3 else Path(__file__).resolve().parent.parent / 'share/places')
    target.mkdir(parents=True, exist_ok=True)
    names, languages, ids = countries(folder)
    place_rows = places(folder, languages)
    area_rows = areas(folder, languages, ids)
    code_rows = postcodes(folder)
    write_gz(target / 'places.tsv.gz', place_rows)
    write_gz(target / 'postcodes.tsv.gz', code_rows)
    (target / 'countries.tsv').write_text(''.join(f'{cc}\t{name}\n' for cc, name in sorted(names.items())))
    write_gz(target / 'areas.tsv.gz', area_rows)
    stamp = dt.datetime.fromtimestamp((folder / 'cities1000.txt').stat().st_mtime, dt.timezone.utc).date()
    source = describe(place_rows, code_rows, area_rows, stamp.isoformat())
    (target / 'SOURCE.json').write_text(json.dumps(source, indent=2) + '\n')
    print(json.dumps(source, indent=2))



def describe(place_rows, code_rows, area_rows, downloaded):
    """SOURCE.json for these rows. The selection is GeoNames' own (cities1000: "all cities with a population > 1000 or
    seats of adm div down to PPLA3", its readme), so smaller seats and places without a known population (0 here) are
    in it; how many is counted from the rows, not assumed (Astra on 2.0, A20)."""
    unknown = sum(1 for r in place_rows if int(r[7]) == 0)
    small = sum(1 for r in place_rows if 0 < int(r[7]) < 1000)
    return dict(source='GeoNames', url='https://www.geonames.org', license='CC BY 4.0',
                license_url='https://creativecommons.org/licenses/by/4.0/', downloaded=downloaded,
                files=['dump/cities1000.zip', 'dump/alternateNamesV2.zip', 'dump/admin1CodesASCII.txt',
                       'dump/countryInfo.txt', 'zip/allCountries.zip'],
                places=len(place_rows), places_without_population=unknown, places_below_1000=small,
                postcodes=len(code_rows), areas=len(area_rows), postcode_countries=len({r[0] for r in code_rows}),
                changes='The places of GeoNames\' cities1000 list as it is: places of more than 1,000 people and seats '
                        f'of administrative divisions down to the third level, also smaller ones ({small:,} with fewer '
                        f'than 1,000 people, {unknown:,} without a known population, kept as 0); other names limited '
                        f'to the country\'s languages and, for places of {MAJOR_FROM:,} or more, {len(MAJOR)} widely '
                        f'used languages; postal codes without spaces, rounded to 0.01 degrees, neighbours within '
                        f'{MERGE_KM} km merged into their shared prefix of at least {MIN_MERGED} characters; no postal '
                        'codes for ' + ', '.join(sorted(NO_POSTAL)) + '; other names of countries and regions in their '
                        'own and the widely used languages.')

if __name__ == '__main__':
    main()
