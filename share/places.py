"""Offline place search: the places of GeoNames' cities1000 list (more than 1,000 people, and seats of administrative
divisions) and postal codes of about 120 countries, shipped with Sunshift (share/places, CC BY 4.0). Nothing here
goes online.

The shipped lists are packed text. The first search unpacks them into an SQLite index in the user's cache folder
(a few seconds, once per version of the lists: an update that ships the same lists keeps it); every later
search reads only the rows it needs."""
import contextlib
import fcntl
import gzip
import hashlib
import math
import os
import re
import sqlite3
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DATA = Path(__file__).resolve().parent / 'places'
FILES = ('places.tsv.gz', 'postcodes.tsv.gz', 'countries.tsv', 'areas.tsv.gz')
SCHEMA = 8  # raise when the index layout changes
LIMIT = 6
BATCH = 5000  # places written at a time while the index is built


_NON_WORD = re.compile(r'[\W_]+')



def _open_lock(path):
    """A lock file opened without emptying it and never through a link put in its place (Fable on 1.9.2)."""
    return os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), 'a')

def norm(text):
    """Lower case, no accents, punctuation as spaces: 'St. Pölten' and 'st polten' are the same key.
    Plain ASCII has no accents to take off and folds like lower(): building the index takes this short way
    for three of five names."""
    text = str(text)
    if text.isascii():
        return ' '.join(_NON_WORD.sub(' ', text.lower()).split())
    text = unicodedata.normalize('NFKD', text.casefold())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(_NON_WORD.sub(' ', text).split())


def postal_key(text):
    return re.sub(r'[\s\-]', '', str(text)).upper()


def cache_dir():
    return Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'sunshift' / 'places'


def _digest():
    """A hash of the lists' content. Hashing 7 MB takes about 20 ms, so it is kept next to the index under the
    files' sizes and dates and only made again when those change."""
    stamp = '|'.join(f'{name}:{(DATA / name).stat().st_size}:{(DATA / name).stat().st_mtime_ns}' for name in FILES)
    stamp = f'{SCHEMA}|{DATA}|{stamp}'
    saved = cache_dir() / 'stamp'
    try:
        kept, digest = saved.read_text(encoding='utf-8').split('\n')[:2]
        if kept == stamp and re.fullmatch(r'[0-9a-f]{12}', digest):
            return digest
    except (OSError, ValueError):
        pass
    hashed = hashlib.sha256(str(SCHEMA).encode())
    for name in FILES:
        hashed.update(f'{name}:'.encode())
        hashed.update((DATA / name).read_bytes())
    digest = hashed.hexdigest()[:12]
    import tempfile  # loaded only here and in build(): a suggestion while typing runs without it
    temp = None
    try:
        saved.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=saved.parent, prefix='.stamp-')  # a new file, never a link at its name
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(f'{stamp}\n{digest}\n')
        os.replace(temp, saved)  # no fsync: a stamp that is made anew when it is lost
    except OSError:  # a read-only cache only costs the hash next time
        if temp:
            with contextlib.suppress(OSError):
                os.unlink(temp)
    return digest


def index_path():
    """The index belongs to exactly the content of these data files: new lists build a new one, an update that
    only copies the same lists again keeps it (IMP-01)."""
    override = os.environ.get('SUNSHIFT_PLACES_INDEX')
    if override:
        return Path(override)
    return cache_dir() / f'index-{_digest()}.sqlite'


def available():
    return all((DATA / name).is_file() for name in FILES)


def _rows(name):
    with gzip.open(DATA / name, 'rt', encoding='utf-8') as stream:
        for line in stream:
            yield line.rstrip('\n').split('\t')


def build(path):
    """Write the index to a temporary file and move it into place, so a reader never sees half of it."""
    import tempfile
    path = Path(path)
    # A new, empty file under a name nobody can guess, never a link that lay there: sqlite fills it.
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.')
    os.close(fd)
    db = sqlite3.connect(temp)
    done = False
    try:
        db.executescript('''
            PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
            CREATE TABLE places(id INTEGER PRIMARY KEY, name TEXT, lat REAL, lon REAL, cc TEXT, region TEXT,
                                tz TEXT, pop INTEGER);
            CREATE TABLE names(key TEXT, id INTEGER, label TEXT, pop INTEGER, PRIMARY KEY(key, id)) WITHOUT ROWID;
            CREATE TABLE postcodes(code TEXT, cc TEXT, lat REAL, lon REAL, merged INTEGER,
                                   PRIMARY KEY(code, cc)) WITHOUT ROWID;
            CREATE TABLE countries(cc TEXT PRIMARY KEY, name TEXT);
            CREATE TABLE areas(key TEXT, cc TEXT, region TEXT, PRIMARY KEY(key, cc, region)) WITHOUT ROWID;
        ''')
        # A batch of places at a time, inside the one transaction: all 170,000 places with their 420,000 names held at
        # once made the build's peak 240 MB (Astra on 2.0). A name counts once per place, so the names seen are kept
        # for one place only; its first spelling stays.
        batch, names = [], []
        for number, (name, others, lat, lon, cc, region, tz, pop) in enumerate(_rows('places.tsv.gz'), 1):
            batch.append((number, name, float(lat), float(lon), cc, region, tz, int(pop)))
            seen = set()
            for label in [name, *filter(None, others.split('|'))]:
                key = norm(label)
                if key and key not in seen:
                    seen.add(key)
                    names.append((key, number, '' if label == name else label, int(pop)))
            if len(batch) == BATCH:
                db.executemany('INSERT INTO places VALUES (?,?,?,?,?,?,?,?)', batch)
                db.executemany('INSERT INTO names VALUES (?,?,?,?)', names)
                batch, names = [], []
        db.executemany('INSERT INTO places VALUES (?,?,?,?,?,?,?,?)', batch)
        db.executemany('INSERT INTO names VALUES (?,?,?,?)', names)
        db.executemany('INSERT OR IGNORE INTO postcodes VALUES (?,?,?,?,?)',
                       ((code, cc, float(lat), float(lon), int(mark == '*'))
                        for cc, code, lat, lon, mark in _rows('postcodes.tsv.gz')))
        # The lengths of the full codes each country lists: a merged beginning only stands in for a code
        # of the length that country uses (no German 1010 for a six-digit Russian code).
        db.execute('CREATE TABLE lengths AS SELECT cc, length(code) AS n, count(*) AS count FROM postcodes '
                   'WHERE merged = 0 GROUP BY cc, n')
        countries = [line.split('\t') for line in (DATA / 'countries.tsv').read_text(encoding='utf-8').splitlines()]
        db.executemany('INSERT INTO countries VALUES (?,?)', countries)
        # Other names of countries and regions ('' for the country): "Zürich, Schweiz" (review FEAT-001).
        db.executemany('INSERT OR IGNORE INTO areas VALUES (?,?,?)',
                       ((key, cc, region) for cc, region, others in _rows('areas.tsv.gz')
                        for key in map(norm, others.split('|')) if key))
        db.execute('CREATE INDEX near ON places(cc, lat)')
        db.execute('CREATE INDEX places_lat ON places(lat)')  # nearest() of any country
        db.commit()
        done = True
    finally:
        db.close()
        if not done:
            os.unlink(temp)  # a full disk or a broken row leaves no half index
    os.replace(temp, path)  # no fsync of the folder: sqlite committed the file, and a lost index is built again


def connect(wait=True, retry=True):
    """The index, built first if needed. With wait=False (suggestions while typing) None while another
    process is still building it, so typing never waits for the build."""
    path = index_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with _open_lock(path.with_name('.index.lock')) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                return None
            if not path.exists():
                # Halves left by a build that was stopped, also under the names up to 2.1 (a stamp another process is
                # writing just now is only made again), and indexes of older lists. The newest other one stays:
                # two versions side by side (an installed one and a test copy) must not delete each other's index
                # on every switch (review F-011).
                others = sorted(path.parent.glob('index-*.sqlite'), key=lambda p: p.stat().st_mtime_ns)
                for old in [*others[:-1], *path.parent.glob('.index-*.sqlite.*'), *path.parent.glob('.stamp[.-]*')]:
                    old.unlink(missing_ok=True)
                # Up to 1.8.3 the index lay next to the lists, in the program folder.
                if path.parent != DATA:
                    for old in DATA.glob('index-*.sqlite'):
                        try:
                            old.unlink()
                        except OSError:
                            pass
                build(path)
    # As a URI, so the folder's name may hold '#', '?' or '%'. Written here, not with Path.as_uri(): that loads
    # urllib.request with ssl and email, 17 ms on every suggestion while typing.
    uri = 'file://' + re.sub(r'[%?#]', lambda m: f'%{ord(m[0]):02X}', str(path.resolve())) + '?mode=ro'
    try:
        db = sqlite3.connect(uri, uri=True)
    except sqlite3.OperationalError:
        if path.exists() or not retry:
            raise
        return connect(wait, retry=False)  # removed by another version's build meanwhile: build it again
    try:
        # sqlite opens lazily: a damaged file shows only on the first query (F-002).
        probe(db)
        return db
    except sqlite3.DatabaseError:
        db.close()
        if not retry:
            raise  # built again and still damaged: the caller gets the error, not an empty search
    if not _discard(path, wait):
        return None
    return connect(wait, retry=False)


# Each table with exactly the columns the search reads, and one row at least: a file with the right table names but
# empty tables or other columns opened fine, and every search then failed or found nothing (Astra on 2.0, A17).
# One row per table: an intact index is never read whole on a keystroke.
PROBES = {'places': 'id, name, lat, lon, cc, region, tz, pop', 'names': 'key, id, label, pop',
          'postcodes': 'code, cc, lat, lon, merged', 'countries': 'cc, name', 'areas': 'key, cc, region',
          'lengths': 'cc, n, count'}


def probe(db):
    """Raises sqlite3.DatabaseError if the index is not whole: each table the search reads must answer with the
    columns it reads (a file that lost a table still opened, and every search then found nothing; release re-audit
    13.12., F-002) and hold a row (A17)."""
    for table, columns in PROBES.items():
        if db.execute(f'SELECT {columns} FROM {table} LIMIT 1').fetchone() is None:  # noqa: S608 - PROBES' own names
            raise sqlite3.DatabaseError(f'the place index has no {table}')


class IndexDamaged(sqlite3.DatabaseError):
    """A search met a damaged page that the probe's one row per table does not reach. The index has been removed, so
    the next search builds it again."""


@contextlib.contextmanager
def guarded(db, wait=True):
    """Around the reads of a search: a DatabaseError means the index is damaged somewhere the probe did not look.
    The index is closed and removed (as connect does for a missing or unusable one), and IndexDamaged says so."""
    try:
        yield
    except IndexDamaged:
        raise
    except sqlite3.DatabaseError as error:
        db.close()
        _discard(index_path(), wait, deep=True)
        raise IndexDamaged(str(error)) from error


def _discard(path, wait, deep=False):
    """Removes a damaged index under the lock of the build, unless another process has mended it meanwhile.
    False if the lock is held and wait is off: typing never waits for a build. deep: the whole file is checked, as
    the damage may lie where the probe does not look."""
    with _open_lock(path.with_name('.index.lock')) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            return False
        try:
            check = sqlite3.connect(path)
            try:
                probe(check)
                if deep and check.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise sqlite3.DatabaseError('the place index is damaged')
                return True
            finally:
                check.close()
        except sqlite3.DatabaseError:
            path.unlink(missing_ok=True)
        return True


def _zone(tz, cc, lat, lon):
    """GeoNames' zone, if this computer knows it; else the nearest zone of the same country in zone.tab."""
    try:
        ZoneInfo(tz)
        return tz
    except (ValueError, ZoneInfoNotFoundError):
        pass
    import solar  # zone.tab reader; imported here so this module stays usable alone
    rows = [r for r in solar._zone_rows() if r[0] == cc] or solar._zone_rows()
    return min(rows, key=lambda r: solar._km(lat, lon, r[1], r[2]))[3] if rows else None


def _label(*parts):
    return ', '.join(dict.fromkeys(p for p in parts if p))


def _country_names(db):
    return dict(db.execute('SELECT cc, name FROM countries'))


def _qualifies(qualifiers, cc, region, countries, areas=None):
    """'Springfield, Illinois' or 'Springfield, US': every part after a comma names the region or country, in
    English or in another name of it ('Zürich, Schweiz'; areas: the countries and regions each part begins)."""
    for q in qualifiers:
        other = (areas or {}).get(q, ())
        if not (q == cc.lower() or norm(region).startswith(q) or norm(countries.get(cc, '')).startswith(q)
                or (cc, '') in other or (cc, region) in other):
            return False
    return True


def _areas(db, qualifiers):
    return {q: set(db.execute('SELECT cc, region FROM areas WHERE key >= ? AND key < ?', (q, q + '\U0010ffff')))
            for q in qualifiers}


def search_names(db, query, country=None):
    parts = [norm(p) for p in query.split(',')]
    key, qualifiers = parts[0], [p for p in parts[1:] if p]
    if len(key) < 2:
        return []
    # The places come with the names in one query each, not one query per place (IMP-01: "san" 49 -> 33 ms).
    rows = list(db.execute('SELECT n.key, n.id, n.label, p.name, p.lat, p.lon, p.cc, p.region, p.tz, p.pop '
                           'FROM names n JOIN places p ON p.id = n.id WHERE n.key = ?', (key,)))
    if len(key) >= 3:
        # A short beginning ("san") fits thousands of names: the biggest places come first, not the first letters.
        rows += db.execute('SELECT n.key, n.id, n.label, p.name, p.lat, p.lon, p.cc, p.region, p.tz, p.pop '
                           'FROM (SELECT key, id, label FROM names WHERE key > ? AND key < ? '
                           'ORDER BY pop DESC LIMIT 3000) n JOIN places p ON p.id = n.id', (key, key + '\U0010ffff'))
    best = {}
    for found, number, label, *place in rows:
        exact = found == key
        # An exact match beats a beginning; between equals the place's own name beats another language's.
        if number not in best or (exact, not label) > (best[number][0], not best[number][1]):
            best[number] = (exact, label, place)
    countries = _country_names(db)
    areas = _areas(db, qualifiers)
    found = []
    for exact, label, (name, lat, lon, cc, region, tz, pop) in best.values():
        if not _qualifies(qualifiers, cc, region, countries, areas):
            continue
        found.append((not exact, cc != country, -pop, label or name, lat, lon, cc, region, tz))
    found.sort()
    places = []
    for *_, shown, lat, lon, cc, region, tz in found[:LIMIT * 4]:
        zone = _zone(tz, cc, lat, lon)
        if zone:
            places.append(dict(name=_label(shown, region, countries.get(cc, cc)), latitude=lat, longitude=lon,
                               timezone=zone, country=cc))
    return _apart(places)


def _apart(places):
    """A smaller place of the same name in the same region (Richmond in North Yorkshire after Richmond near London)
    gets its position, so both look different and can be chosen (review F-009). The first, biggest one keeps its
    plain name; a double entry within 3 km keeps it too and is dropped as a double later."""
    first = {}
    for place in places:
        lat, lon = place['latitude'], place['longitude']
        if place['name'] not in first:
            first[place['name']] = (lat, lon)
        elif math.dist(first[place['name']], (lat, lon)) > 0.03:
            # Two decimals (about 1 km): places more than 3 km apart never share it (CodeRabbit 02.12.).
            place['name'] += f" ({abs(lat):.2f}°{'N' if lat >= 0 else 'S'} {abs(lon):.2f}°{'E' if lon >= 0 else 'W'})"
    return places


def _east(a, b):
    """Degrees of longitude between two places, the short way round: 179.9° and -179.9° are 0.2° apart (Fiji)."""
    d = abs(a - b) % 360
    return min(d, 360 - d)


def nearest(db, cc, lat, lon):
    """The place of that country (of any country with cc None) next to a postal code, for its name and time zone."""
    for spread in (0.25, 1, 5):
        if cc is None:
            rows = db.execute('SELECT name, lat, lon, region, tz, pop FROM places WHERE lat BETWEEN ? AND ?',
                              (lat - spread, lat + spread)).fetchall()
        else:
            rows = db.execute('SELECT name, lat, lon, region, tz, pop FROM places WHERE cc = ? AND lat BETWEEN ? AND ?',
                              (cc, lat - spread, lat + spread)).fetchall()
        rows = [r for r in rows if _east(r[2], lon) <= spread / max(0.1, math.cos(math.radians(lat)))]
        if rows:
            # Within a few km, the bigger place names the area better than the closest hamlet.
            def score(r):
                distance = math.hypot(r[1] - lat, _east(r[2], lon) * math.cos(math.radians(lat)))
                return distance - (0.03 if r[5] >= 50_000 else 0)
            return min(rows, key=score)
    return None


# A country whose codes were all merged has no usual length; its merged beginnings stand for codes of any length
# (Micronesia, review F-005).
MERGED = ('SELECT cc, lat, lon FROM postcodes WHERE code = ? AND merged = 1 '
          'AND (cc IN (SELECT cc FROM lengths WHERE n = ?) OR cc NOT IN (SELECT cc FROM lengths))')
NEIGHBOUR = ('SELECT code, lat, lon FROM postcodes WHERE cc = ? AND code > ? AND code < ? AND length(code) = ? '
             'AND merged = 0')
PART = ('SELECT cc, lat, lon FROM postcodes WHERE code = ? AND merged = 0 AND cc IN (SELECT cc FROM lengths AS l '
        'WHERE count = (SELECT max(count) FROM lengths WHERE cc = l.cc) AND n < ?)')


def search_postal(db, query, country=None):
    # "8001, ZA": a country code after the comma asks for that country only. Without one the comma is a space, so
    # "1012, JS" stays the Dutch code it is (Carbon on 1.9.2, F-004).
    head, comma, tail = query.partition(',')
    if comma:
        cc = tail.strip().upper()
        if head.strip() and re.fullmatch('[A-Z]{2}', cc) and cc in _country_names(db):
            there = [p for p in search_postal(db, head, cc) if p['country'] == cc]
            if there:
                return there
        query = query.replace(',', ' ')
    code = postal_key(query)
    if len(code) < 2:
        return []
    # 1. The code itself. 2. Its first part as typed ("1012 JS", "SW1A 1AA", "K1A 0B1"): some lists hold only
    # that. 3. A shorter beginning that stands for merged neighbours (marked when the list was built).
    # Typed without the space ("SW1A1AA"), a code with letters is cut the same way: GeoNames lists only the first
    # part of the British, Dutch and Canadian codes, all of which mix letters and digits, and only in countries
    # whose usual listed code is shorter than the typed one.
    first = postal_key(re.split(r'[\s\-]', query.strip(), maxsplit=1)[0])
    tries = [(code, 'exact'), (first, 'exact')] + [(code[:n], 'merged') for n in range(len(code) - 1, 3, -1)]
    if not code.isdigit():
        tries += [(code[:n], 'part') for n in range(len(code) - 1, max(1, len(code) - 4), -1)]
        if len(code) == 7:
            tries.append((code[:3], 'part'))  # an Irish Eircode: GeoNames lists its three-character routing key
    found = {}
    for wanted, how in tries:
        rows = (db.execute(MERGED, (wanted, len(code))) if how == 'merged'
                else db.execute(PART, (wanted, len(code))) if how == 'part'
                # A merged beginning is no code of its own: German "1011" stands for 10115 to 10119, not for "1011".
                else db.execute('SELECT cc, lat, lon FROM postcodes WHERE code = ? AND merged = 0', (wanted,)))
        for cc, lat, lon in rows:
            found.setdefault(cc, (lat, lon))
    # 4. Some countries list only part of their codes (Brazil: one per town). A code of this computer's
    # country that is not listed takes its listed neighbour with the longest shared beginning: same area,
    # same sun. Only for the own country, where a postal code is most likely meant.
    if country and country not in found and len(code) >= 4:
        for n in range(len(code) - 1, 1, -1):
            area = (country, code[:n], code[:n] + '\uffff', len(code))
            # The listed codes right below and right above the typed one, within the shared beginning.
            near = [*db.execute(NEIGHBOUR + ' AND code < ? ORDER BY code DESC LIMIT 1', (*area, code)),
                    *db.execute(NEIGHBOUR + ' AND code > ? ORDER BY code LIMIT 1', (*area, code))]
            if near:
                best = min(near, key=lambda r: (abs(int(r[0], 36) - int(code, 36))
                                                if (r[0] + code).isascii() and (r[0] + code).isalnum() else 0))
                found[country] = (best[1], best[2])
                break
    countries = _country_names(db)
    shown = ' '.join(query.split()).upper()
    places = []
    for cc in sorted(found, key=lambda cc: (cc != country, cc))[:LIMIT]:
        lat, lon = found[cc]
        near = nearest(db, cc, lat, lon)
        name, region, tz = (near[0], near[3], near[4]) if near else ('', '', '')
        if not near:
            # No town of that country nearby (a US postal code on Okinawa): the clock of the nearest town of any
            # country fits better than the nearest zone of that country's main cities.
            far = nearest(db, None, lat, lon)
            tz = far[4] if far else ''
        zone = _zone(tz, cc, lat, lon)
        if zone:
            places.append(dict(name=_label(shown, name, region, countries.get(cc, cc)), latitude=lat, longitude=lon,
                               timezone=zone, country=cc))
    return places


def _code_like(query):
    """A digit, and words of letters only as short as postal parts ("VLT", "TYKP", "HM"): "Planai" or "Paris 15"
    stay names and go to the network (review F-013)."""
    words = query.replace(',', ' ').split()
    code = ''.join(words)
    return (len(words) <= 2 and 3 <= len(code) <= 8 and code.isascii() and code.isalnum()
            and any(c.isdigit() for c in code) and all(len(w) <= 4 or any(c.isdigit() for c in w) for w in words))


def search(query, country=None, postal=False, wait=True):
    """Places for the typed text, this computer's country first. Empty when the lists are missing."""
    if not available():
        return []
    db = connect(wait)
    if db is None:
        return []
    try:
        with guarded(db, wait):
            if postal:
                return search_postal(db, query, country)
            # Codes with a part of letters only ("VLT 1117", "D02 TYKP", "HM 11") look like names; when no name fits,
            # they are tried as postal codes (review F-004). Names come first, so a name never turns into a code.
            return search_names(db, query, country) or (search_postal(db, query, country) if _code_like(query) else [])
    finally:
        db.close()


if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['build']:
        connect().close()  # A19: closed here too, not left to the end of the process
    else:
        raise SystemExit('usage: places.py build')
