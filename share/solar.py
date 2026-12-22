"""Location sources (time zone, city search, Wi-Fi) and offline yearly solar calendars."""
import contextlib
import datetime as dt
from functools import lru_cache
import json
import math
import os
import re
from pathlib import Path
import shutil
import sys
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Imported where they are used: Python starts anew for every key press and every look of the panel, and these are
# needed only by the service, a search online, a pause or a write (Neon review I-002). Callers and tests still
# reach them as module attributes.
_LATER = frozenset({'select', 'socket', 'subprocess', 'tempfile'})


def __getattr__(name):
    if name in _LATER:
        return __import__(name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')

sys.path.insert(0, str(Path(__file__).resolve().parent / 'vendor'))  # Astral, imported in build_calendar

VERSION = 'astral-3.2-v4'  # of the saved calendars; v3 fills the day Astral 3.2 misses (Fable R-005), v4 adds dawn and dusk
TWILIGHT_LIMIT = 4 * 3600  # civil twilight longer than this is a time of another day: none that day


def validate_location(value):
    if not isinstance(value, dict):
        raise ValueError('Choose a location first.')
    for key, lo, hi in [('latitude', -90, 90), ('longitude', -180, 180)]:
        # The range first: it compares a whole number of any size exactly, where a float of it overflows, and it
        # leaves out not-a-number and infinity too (external review of 2.1, F-005b).
        if type(value.get(key)) not in (int, float) or not lo <= value[key] <= hi:
            raise ValueError('Invalid location coordinates.')
    try:
        ZoneInfo(value['timezone'])
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError):
        raise ValueError('This location has no valid time zone.') from None
    name = value.get('name')
    if not isinstance(name, str) or not name.strip() or len(name) > 240:
        raise ValueError('Invalid location name.')
    return {k: value[k] for k in ('name', 'latitude', 'longitude', 'timezone')}


NOMINATIM_URL = 'https://nominatim.openstreetmap.org/search'
APP_VERSION = (Path(__file__).resolve().parent / 'VERSION').read_text().strip()
USER_AGENT = f'Sunshift/{APP_VERSION} (Omarchy night light)'
SEARCH_CACHE_DAYS = 30


def _zone_rows():
    """(country, latitude, longitude, zone) for every row of zone.tab: one country per row."""
    rows = []
    try:
        lines = Path(ZONE_TABLES[0]).read_text().splitlines()
    except OSError:
        return rows
    for line in lines:
        fields = line.split('\t')
        if line.startswith('#') or len(fields) < 3:
            continue
        match = re.fullmatch(r'([+-]\d{4,6})([+-]\d{5,7})', fields[1])
        if match:
            rows.append((fields[0], _degrees(match[1], 2), _degrees(match[2], 3), fields[2]))
    return rows


def _km(lat1, lon1, lat2, lon2):
    rad = math.radians
    a = (math.sin(rad(lat2 - lat1) / 2) ** 2
         + math.cos(rad(lat1)) * math.cos(rad(lat2)) * math.sin(rad(lon2 - lon1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(min(1.0, a)))  # rounding can push a just past 1 for opposite points


def zone_near(lat, lon):
    """Time zone for a place without asking the network: this computer's, unless the place is
    clearly somewhere else (a traveller whose clock still shows home)."""
    rows = _zone_rows()
    home = system_timezone()
    if not rows:
        return home
    country, _, _, near = min(rows, key=lambda r: _km(lat, lon, r[1], r[2]))
    if home:
        # Next to a border, or far from any listed city, the nearest city can be one zone off.
        year = dt.date.today().year
        hours = max(abs((ZoneInfo(home).utcoffset(p) - ZoneInfo(near).utcoffset(p)).total_seconds()) / 3600
                    for p in (dt.datetime(year, 1, 15, 12), dt.datetime(year, 7, 15, 12)))
        if hours <= (2 if any(r[0] == country and r[3] == home for r in rows) else 1):
            return home
    return near


SEARCH_SECONDS = 20  # a whole search gives up after this, however many services it asks (F-015)
WIFI_SECONDS = 20  # the same for the Wi-Fi lookup: the panel's queue waits for it (marketplace review of 1.9.0)


_SEARCH = threading.local()  # the search this thread runs: still on? Checked before a request sends anything
_REQUEST = threading.local()  # the gate of the request this worker thread sends


class _NotSent(OSError):
    """The gate let nothing out: the request did not leave."""


class _Gate:
    """What a request left behind may still send: nothing once its search gave up or ended, or Sunshift was removed.
    The typed text goes out only after the name lookup and connecting, so a request that hung there past the deadline
    could still send it, maybe after uninstall.sh removed Sunshift (Codex on 1.9.2, F-002). Checked and sent under one
    lock: a request either went out before its search gave up, or not at all; then its connection is cut."""

    def __init__(self, deadline, on):
        self.lock, self.closed, self.socks, self.deadline, self.on = threading.Lock(), False, [], deadline, on

    def check(self):
        """Called with self.lock held."""
        if not self.closed and (time.monotonic() >= self.deadline or (self.on is not None and not self.on())):
            self.closed = True
        if self.closed:
            self._cut()
            raise _NotSent('The search ended before this request was sent')

    def close(self):
        with self.lock:
            self.closed = True
            self._cut()

    def _cut(self):
        import socket
        for sock in self.socks:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
        self.socks.clear()


def _within(deadline, work, allowed=None):
    """work() by the deadline, whatever it waits for: name lookup, connecting to each address, reading, nmcli. Left
    behind past the deadline, it sends nothing more, and its connection is cut (review 05.12., F-002, F-005; Codex on
    1.9.2, F-002). allowed: the consent this request needs (Wi-Fi location, OpenStreetMap), asked again right before
    it connects and before it sends: switched off meanwhile, nothing leaves (Codex release review 15.12., F-002,
    F-003)."""
    checks = [check for check in (getattr(_SEARCH, 'on', None), allowed) if check is not None]
    box, gate = {}, _Gate(deadline, (lambda: all(check() for check in checks)) if checks else None)

    def run():
        _REQUEST.gate = gate
        try:
            box['value'] = work()
        except BaseException as error:  # noqa: BLE001  handed to the caller below
            box['error'] = error
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(max(0., deadline - time.monotonic()))
    if worker.is_alive():
        gate.close()
        raise OSError('Search took too long')
    if 'error' in box:
        raise box['error']
    return box['value']


def _read_within(response, limit, deadline):
    """The answer, at most limit bytes, by the deadline: the socket's timeout bounds each read, not the whole, so a
    server sending a byte now and then kept a lookup going for minutes (marketplace review of 1.9.0, #16856)."""
    read = getattr(response, 'read1', None) or response.read  # read1: what has arrived, without waiting for limit
    chunks, size = [], 0
    while size < limit:
        if time.monotonic() >= deadline:
            raise OSError('Search took too long')
        chunk = read(min(65_536, limit - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b''.join(chunks)


def _fetch_json(url, what, deadline=None, allowed=None):
    import http.client  # loaded by urllib.request anyway
    import urllib.request
    if deadline is None:
        deadline = time.monotonic() + SEARCH_SECONDS
    timeout = min(10., deadline - time.monotonic())
    if timeout <= 0.5:
        raise OSError('Search took too long')
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})  # noqa: S310
    def ask():
        with OPENER.open(request, timeout=timeout) as response:
            return _read_within(response, 512_000, deadline)
    try:
        payload = json.loads(_within(deadline, ask, allowed))
    except http.client.HTTPException as error:
        # A cut-off answer (IncompleteRead, BadStatusLine) is a network failure like any other.
        raise OSError(f'Broken answer ({type(error).__name__})') from None
    if not isinstance(payload, (dict, list)):
        raise ValueError(f'{what} returned an invalid response.')
    return payload


def _coarse(degrees):
    """A coordinate from an online search as it is shown and kept: to two decimals, about 1 km, like a place from
    Wi-Fi. Sun times need no more, and a street address that was searched for would otherwise stay to the centimetre
    in the settings, the calendars and the saved searches (datenschutz-1). Anything that is no number is left as it
    is and refused where every place is checked."""
    return round(degrees, 2) if type(degrees) in (int, float) else degrees


def _open_meteo(name, deadline=None):
    params = dict(name=name, count=6, language='en', format='json')
    from urllib.parse import urlencode  # here, like Astral: commands that stay offline load neither (Neon F-004)
    payload = _fetch_json('https://geocoding-api.open-meteo.com/v1/search?' + urlencode(params), 'Open-Meteo', deadline)
    results = payload.get('results', []) if isinstance(payload, dict) else []
    places = []
    for item in results if isinstance(results, list) else []:
        if not isinstance(item, dict):
            continue
        parts = list(dict.fromkeys(str(item[k]) for k in ('name', 'admin1', 'country') if item.get(k)))
        places.append(dict(name=', '.join(parts), latitude=_coarse(item.get('latitude')),
                           longitude=_coarse(item.get('longitude')),
                           timezone=item.get('timezone'), country=str(item.get('country_code') or '').upper()))
    return places


def _lock_file(path, mode):
    """A lock file of Sunshift's own, opened without emptying it and never through a link put in its place: that
    could empty or write into another file (review of 1.9.2). A link fails like a missing file (OSError)."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    return os.fdopen(fd, mode)


def _polite_wait(root, deadline=None):
    """OpenStreetMap's Nominatim allows one request per second per app: every Sunshift process waits its
    turn behind the same lock file, and the time of the last request stays in it (F-004)."""
    import fcntl
    state = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'sunshift'
    path = Path(root or state) / 'nominatim.lock'  # in the user's own folder, never a shared one
    if root is None:
        path.parent.mkdir(parents=True, exist_ok=True)
    # A search's own folder is made when the search starts: gone since then, uninstall.sh removed it, and the lock
    # must not bring it back (open() fails, the search counts OpenStreetMap as down; Neon on 1.9.2, F-002).
    stream = _lock_file(path, 'a+')  # held until the request was sent, closed by _nominatim
    while True:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if deadline is not None and time.monotonic() >= deadline:
                stream.close()
                raise OSError('Search took too long') from None
            time.sleep(.05)
    stream.seek(0)
    try:
        last = float(stream.read().strip() or 0)
    except ValueError:
        last = 0.
    wait = last + 1.1 - time.time()
    if 0 < wait <= 1.1:
        time.sleep(wait)
    if root is not None and os.fstat(stream.fileno()).st_nlink == 0:
        # The lock file is gone: uninstall.sh removed the folder while this waited its turn, and nothing is sent
        # (Codex on 1.9.2, F-002).
        stream.close()
        raise OSError('Sunshift was removed meanwhile')
    return stream


def _polite_done(stream):
    """Note the time of the request just sent and let the next one go."""
    stream.seek(0)
    stream.truncate()
    stream.write(str(time.time()))
    stream.close()


def _nominatim(query, country=None, root=None, deadline=None, allowed=None):
    """allowed: whether OpenStreetMap is still switched on, asked after the wait for its turn and again when the
    request leaves (see _within)."""
    params = {'q': query, 'format': 'jsonv2', 'limit': 6, 'addressdetails': 1, 'accept-language': 'en'}
    if country:
        params['countrycodes'] = country.lower()
    from urllib.parse import urlencode
    lock = _polite_wait(root, deadline)
    try:
        if allowed is not None and not allowed():
            raise OSError('OpenStreetMap was switched off meanwhile')
        payload = _fetch_json(NOMINATIM_URL + '?' + urlencode(params), 'OpenStreetMap', deadline, allowed)
    finally:
        _polite_done(lock)
    places = []
    for item in payload if isinstance(payload, list) else []:
        try:
            lat, lon = float(item['lat']), float(item['lon'])
            cc = str(item.get('address', {}).get('country_code', '')).upper()
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        parts = [p.strip() for p in str(item.get('display_name', '')).split(',') if p.strip()]
        name = ', '.join(parts[:3] + parts[-1:]) if len(parts) > 4 else ', '.join(parts)
        # The time zone is looked up at the exact spot, the place itself is kept to about 1 km.
        places.append(dict(name=name, latitude=_coarse(lat), longitude=_coarse(lon), country=cc,
                           timezone=_offline_zone(cc, lat, lon)))
    return places


def _offline_zone(country, lat, lon):
    """Time zone of a place from the shipped place list (the nearest town of that country), else the nearest
    main city of that country in zone.tab. Never asks the network."""
    import sqlite3
    import places
    try:
        db = places.connect() if places.available() else None
        if db is not None:
            try:
                with places.guarded(db):
                    near = places.nearest(db, country, lat, lon)
            finally:
                db.close()
            if near:
                return places._zone(near[4], country, lat, lon)
    except (OSError, EOFError, ValueError, sqlite3.Error) as error:
        print(f'sunshift: place list: {error}', file=sys.stderr)
    return places._zone('', country, lat, lon)


class _CacheLock:
    """Reading, saving and forgetting the saved searches take turns: a cleanup that read the file before "Forget
    searches" would write the searches back (review of 1.9.2, F-006)."""

    def __init__(self, root, make=True):
        self.path = Path(root) / 'search-cache.lock'
        self.make = make  # False: a folder removed meanwhile stays removed (open() fails)

    def __enter__(self):
        import fcntl
        if self.make:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = _lock_file(self.path, 'a')
        fcntl.flock(self.stream, fcntl.LOCK_EX)
        return self

    def __exit__(self, *_):
        self.stream.close()


def _forgotten(root):
    """When the saved searches were last forgotten (0: never): an answer to a search asked before is not saved."""
    try:
        return float((Path(root) / 'search-cache.forgotten').read_text())
    except (OSError, ValueError):
        return 0.0


def _fresh_cache(root):
    if not Path(root).is_dir():
        return Path(root) / 'search-cache.json', {}  # nothing saved, and no folder made just to look
    try:
        lock = _CacheLock(root).__enter__()
    except OSError:
        return _fresh_cache_locked(root)  # a read-only folder: nothing is written there, so nothing to take turns with
    try:
        return _fresh_cache_locked(root)
    finally:
        lock.__exit__()


def _fresh_cache_locked(root):
    """The saved online searches younger than 30 days. Older and damaged ones leave the file as soon as it is read,
    not only when a new search is saved: someone who later searches only offline keeps nothing longer (review F-008)."""
    path = Path(root) / 'search-cache.json'
    try:
        cache = json.loads(path.read_text())
    except OSError:  # not there, or not readable: nothing to serve, and nothing this could remove
        return path, {}
    except (ValueError, RecursionError):  # RecursionError: nested too deeply
        cache = None
    if not isinstance(cache, dict):
        # Damaged: nothing in it is served, but a typed text may still stand in it. It leaves now, not only with the
        # next online search, and with it the panel's reason to hide "Forget searches" (external review of 2.1, F-011).
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass  # a read-only folder: still never served
        return path, {}
    now = dt.datetime.now().timestamp()
    # Compare before doing arithmetic on untrusted values. A future date must not extend retention.
    oldest = now - SEARCH_CACHE_DAYS * 86400
    kept = {k: v for k, v in cache.items() if isinstance(v, list) and len(v) == 2
            and type(v[0]) in (int, float) and oldest < v[0] <= now and isinstance(v[1], list)}
    if len(kept) != len(cache):
        try:
            if kept:
                _write(path, kept)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            pass  # a read-only folder: the old entries are still never served
    return path, kept


def _folder(root):
    """Which folder this is: a folder removed and made anew by a later install is another one."""
    try:
        found = Path(root).stat()
    except OSError:
        return None
    return found.st_dev, found.st_ino


def _cache(root, key, value=None, asked=None, folder=None):
    """Answers from the network, kept for 30 days, at most 100 searches (Nominatim asks clients to cache).
    The panel's "Forget searches" removes them (F-023); an answer to a search asked before that is not saved."""
    if root is None:
        return value  # no cache: hand back what was found, and find nothing when asked
    if not Path(root).is_dir():
        # Removed meanwhile (uninstall.sh): an answer still on its way brings nothing back (review of 1.9.2, F-008).
        return value
    try:
        lock = _CacheLock(root, make=False).__enter__()  # removed since the check: not made again (Codex on 1.9.2)
    except FileNotFoundError:
        return value
    try:  # entered above already: `with lock` would open the lock file a second time (Antigravity 14.12., F-002)
        # uninstall.sh removes the folder only with this lock held: gone now, it was removed while this waited.
        if not Path(root).is_dir() or (folder is not None and _folder(root) != folder):
            return value  # removed, or removed and installed again meanwhile: the old search stays out
        path, cache = _fresh_cache_locked(root)
        if value is None:
            hit = cache.get(key)
            return hit[1] if hit else None
        if asked is not None and asked <= _forgotten(root):
            return value
        cache[key] = [dt.datetime.now().timestamp(), value]
        for old in sorted(cache, key=lambda k: cache[k][0])[:-100]:
            del cache[old]
        try:
            _write(path, cache, make=False)
        except FileNotFoundError:
            pass  # removed meanwhile (Codex on 1.9.2, F-002)
    finally:
        lock.__exit__()
    return value


REMOVED_SEARCH = 'Sunshift was removed meanwhile, so nothing was searched online.'


def _wait_for_removal(stream):
    """Wait while uninstall.sh holds the searches' lock (exclusive) to remove the state folder."""
    import fcntl
    fcntl.flock(stream, fcntl.LOCK_SH)


@contextlib.contextmanager
def _held_search(root, folder):
    """The online part of a search runs with online-search.lock held, shared, so searches do not wait for each
    other. uninstall.sh takes it exclusively before it removes the state folder: a search in progress ends first, and
    one that waited finds its lock file gone and asks and saves nothing (Codex on 1.9.2, F-002)."""
    if folder is None:
        yield
        return
    try:
        stream = _lock_file(Path(root) / 'online-search.lock', 'a')  # held for the whole online part
    except FileNotFoundError:
        raise ValueError(REMOVED_SEARCH) from None
    except OSError:  # a link put in its place (Fable on 1.9.2): nothing is asked
        raise ValueError('The online searches\' lock file cannot be opened.') from None
    def on():  # what every request checks before it sends the typed text (see _Gate)
        try:
            return os.fstat(stream.fileno()).st_nlink > 0 and _folder(root) == folder
        except (OSError, ValueError):  # closed: the search's online part is over
            return False
    try:
        _wait_for_removal(stream)
        if not on():
            raise ValueError(REMOVED_SEARCH)
        _SEARCH.on = on
        yield
    finally:
        _SEARCH.on = None
        stream.close()


def find_locations(query, cache_root=None, online=False, osm=False, osm_allowed=None):
    """See _find_locations. osm_allowed: whether OpenStreetMap is still switched on as saved, asked before each of
    its requests leaves: a search that is under way when the switch goes off asks it nothing more (Codex release
    review 15.12., F-003). Open-Meteo, which needs no switch, is still asked. The state folder is held open while the search runs (pin): a removed folder's inode
    number is then not handed to a new one, which ext4 does at once, so a folder made anew by a later install is
    told apart from it (CI on 1.9.2)."""
    pin = []
    try:
        return _find_locations(query, cache_root, online, osm, pin, osm_allowed)
    finally:
        for fd in pin:
            os.close(fd)


def _find_locations(query, cache_root, online, osm, pin, osm_allowed=None):
    """Places for the typed text, and whether the answer holds the network's (asked now or its saved answer): the
    panel then offers no second "Search online" (review F-002). The place list shipped with Sunshift, on this computer.
    The network only when asked (online=True, the panel's "Search online"), never because the list found nothing
    (marketplace review of 1.8.7): Open-Meteo, and OpenStreetMap's Nominatim only if switched on (osm=True). Only the
    typed text is sent."""
    asked = time.time()  # before any work: "Forget searches" meanwhile also counts (CodeRabbit on 1.9.2)
    query = ' '.join(query.split())
    if not 2 <= len(query) <= 160:
        raise ValueError('Enter a city, district or postal code (at least 2 characters).')
    folder = None
    if online and cache_root is not None:
        # Before anything else, also before the place list, which may wait for its index: a folder that is gone
        # afterwards, or is another one, was removed (uninstall.sh), and nothing is asked or saved then (Codex on 1.9.2, F-002).
        Path(cache_root).mkdir(parents=True, exist_ok=True)
        try:
            pin.append(os.open(cache_root, os.O_RDONLY | os.O_DIRECTORY))
        except FileNotFoundError:
            raise ValueError(REMOVED_SEARCH) from None  # removed right after it was made
        except OSError:  # no permission, a file in its place (CodeRabbit on 1.9.2): nothing is asked
            raise ValueError('The folder for the online searches cannot be opened.') from None
        found = os.fstat(pin[0])
        folder = found.st_dev, found.st_ino
    country = system_country()
    postal = is_postal(query)
    failure = PlaceListError(PLACE_LIST_FAILED)
    try:
        offline, readable = _offline_search(query, country, postal)
    except PlaceIndexDamaged as damaged:  # removed by now: the network may still help, the next search builds it
        offline, readable, failure = [], False, damaged
    if not online:
        if not readable:
            raise failure
        return _best(offline), False
    def removed():  # before every request: removed meanwhile, nothing more is asked (Codex on 1.9.2, F-002)
        if folder is not None and _folder(cache_root) != folder:
            raise ValueError(REMOVED_SEARCH)
    removed()
    with _held_search(cache_root, folder):
        # The country is part of the question: a postal code is looked up there first (Neon F-008).
        # 5: 1.8.2 asks Nominatim only when switched on, so its answers are kept apart.
        key = f'5:{int(bool(osm))}:{country or ""}:{query.lower()}'
        cached = _cache(cache_root, key, folder=folder)
        # A damaged answer (a hand edit, a broken disk) is asked again instead of breaking this search (review of 1.9.2).
        if cached is not None and all(isinstance(place, dict) for place in cached):
            # An answer an earlier version saved to the centimetre is shown as roughly as a new one (datenschutz-1).
            cached = [place | {key: _coarse(place.get(key)) for key in ('latitude', 'longitude')} for place in cached]
            return _best(_make_room(offline, cached) + _home_first(cached, country)), True
        removed()  # it may have waited for the searches' lock while uninstall.sh removed the folder (Codex on 1.9.2)
        deadline = time.monotonic() + SEARCH_SECONDS
        found, failures, local_postal, switched_off = [], 0, False, False
        if osm:
            try:
                nominatim = _nominatim(query, country, cache_root, deadline, osm_allowed) if postal and country else []
                local_postal = bool(nominatim)
                if not nominatim and folder is not None and _folder(cache_root) != folder:
                    raise OSError('removed meanwhile')  # counted below, then removed() ends the search
                if not nominatim:
                    nominatim = _nominatim(query, None, cache_root, deadline, osm_allowed)
                found += nominatim
            except (OSError, ValueError):
                if osm_allowed is not None and not osm_allowed():
                    # Switched off while this search ran: not a service that is down. The answer is Open-Meteo's
                    # alone then, and is not kept as the answer of both.
                    switched_off = True
                else:
                    failures += 1
            removed()  # outside the try: this one ends the search
        # A postal code found in this computer's country is the answer; Open-Meteo would only add
        # the same digits abroad, because several countries use five-digit codes.
        if not local_postal:
            try:
                found += _open_meteo(query, deadline)
            except (OSError, ValueError):
                failures += 1
        found = _home_first(found, country)
        locations = _best(_make_room(offline, found) + found)
        # Every service down, or one down and the other without a match: "no results" would say the place does not exist.
        # After "Search online" the list's places alone would look like the network's answer (review F-001).
        if failures and not (found if online else locations):
            if time.monotonic() >= deadline - 0.5:
                raise ValueError('Location search took too long. Check your connection and try again. Your saved location is unchanged.')
            raise ValueError('Location search is unavailable. Check your connection and try again. Your saved location is unchanged.')
        if not readable and not locations:
            raise failure  # the network found nothing, and the list could not be asked
        # Only answers from the network are kept, and only complete ones: a result missing one source would be
        # served for 30 days without that source being asked again.
        if found and not failures and not switched_off:
            _cache(cache_root, key, _best(found), asked, folder)
        return locations, True


def _make_room(offline, online):
    """Search online must show what the network found: the list keeps half of the six places when there is more."""
    return offline[:3] if online else offline


PLACE_LIST_FAILED = 'The place list on this computer could not be read. Search online, or reinstall Sunshift.'


class PlaceListError(ValueError):
    """PLACE_LIST_FAILED: the panel's answer says so in a word of its own (unreadable), in every language, so the
    panel offers the Search online its message advises (external review of 2.1, F-010)."""


PLACE_INDEX_DAMAGED = ('The place index on this computer was damaged and has been removed. Search again to build it '
                       'anew, or search online.')


class PlaceIndexDamaged(PlaceListError):
    """PLACE_INDEX_DAMAGED: not a reinstall's matter, as the shipped files are fine; the next search builds the index."""


def _offline_search(query, country, postal, wait=True):
    """The shipped place list: its places, and whether it could be read. A damaged or unreadable list finds nothing,
    so the network can still help, but it is not "no results" either (Astra on 2.0, A17)."""
    import sqlite3
    import places
    try:
        if not places.available():
            # A file of the list is missing (an update cut off): the search would find nothing, which is not "this
            # place is not in the list" (Codex release review 15.12., F-006).
            raise OSError('a file of the place list is missing')
        return places.search(query, country, postal, wait=wait), True
    except places.IndexDamaged as error:
        print(f'sunshift: place list: {error}', file=sys.stderr)
        raise PlaceIndexDamaged(PLACE_INDEX_DAMAGED) from error
    except (OSError, EOFError, ValueError, sqlite3.Error) as error:
        print(f'sunshift: place list: {error}', file=sys.stderr)
        return [], False


def forget_searches(cache_root):
    """Remove the saved online searches (the typed texts and their answers). The time is kept, so a search still on
    its way does not save its answer afterwards (review of 1.9.2, F-006)."""
    with _CacheLock(cache_root):
        (Path(cache_root) / 'search-cache.json').unlink(missing_ok=True)
        _write(Path(cache_root) / 'search-cache.forgotten', time.time())


def has_searches(cache_root):
    return bool(_fresh_cache(cache_root)[1])


def is_postal(query):
    """Every word has a digit (also '1012 JS', the Dutch form): a postal code, not a place name."""
    words = query.replace(',', ' ').split()
    if len(words) == 2 and re.fullmatch(r'[0-9]{4}', words[0]) and re.fullmatch(r'[A-Za-z]{2}', words[1]):
        return True
    return bool(words) and all(re.search('[0-9]', w) for w in words)


def suggest_locations(query):
    """Suggestions while typing, from the place list on this computer only: nothing typed leaves it
    before Enter. Place names from 2 characters, postal codes from 3."""
    query = ' '.join(query.split())
    postal = is_postal(query)
    if not (3 if postal else 2) <= len(query) <= 160:
        return []
    found, readable = _offline_search(query, system_country(), postal, wait=False)
    if not readable:
        raise PlaceListError(PLACE_LIST_FAILED)
    return _best(found)


def _home_first(found, country):
    return sorted(found, key=lambda place: place.get('country') != country)


def _best(found):
    """Drop places within 3 km of one listed before and places whose name is already listed (they would
    look the same in the panel). The order stays: the place list ranks its own answers."""
    locations = []
    for place in found:
        try:
            location = validate_location(place)
        except ValueError:
            continue
        if all(_km(location['latitude'], location['longitude'], other['latitude'], other['longitude']) > 3
               and location['name'] != other['name'] for other in locations):
            locations.append(location)
        if len(locations) == 6:
            break
    return locations


_DEFAULT_TIMEOUT = object()  # socket's own default, without loading socket when this module is imported


def _connect_ipv4_first(address, timeout=_DEFAULT_TIMEOUT, source_address=None, **_):
    """Like socket.create_connection, but IPv4 first: on networks with broken IPv6 every
    request would otherwise wait for the IPv6 attempt to time out."""
    import socket
    host, port = address
    infos = sorted(socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM), key=lambda info: info[0] != socket.AF_INET)
    error = OSError(f'Cannot resolve {host}')
    for family, kind, proto, _, addr in infos:
        sock = socket.socket(family, kind, proto)
        try:
            if timeout is not _DEFAULT_TIMEOUT and timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(addr)
            return sock
        except OSError as failure:
            error = failure
            sock.close()
    raise error


def _build_opener():
    import http.client
    import urllib.request

    class HTTPSConnection(http.client.HTTPSConnection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._create_connection = _connect_ipv4_first  # http.client sets this per instance

        def connect(self):
            gate = getattr(_REQUEST, 'gate', None)
            if gate is not None:
                with gate.lock:
                    gate.check()
            super().connect()  # name lookup, connecting, TLS: sends the service's name, never the typed text
            if gate is not None:
                with gate.lock:
                    gate.socks.append(self.sock)
                    gate.check()

        def send(self, data):
            """The request itself, with the typed text: only while its search is still on (see _Gate)."""
            gate = getattr(_REQUEST, 'gate', None)
            if gate is None:
                return super().send(data)
            if self.sock is None:
                self.connect()
            with gate.lock:
                gate.check()
                return super().send(data)

    class HTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(HTTPSConnection, req, context=self._context)

    class NoRedirects(urllib.request.HTTPRedirectHandler):
        """The typed text goes to the service the settings name and nowhere else: a redirect is a failed lookup
        (marketplace review of 1.9.0, #16856)."""
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise urllib.error.HTTPError(req.full_url, code, f'Redirect refused ({code})', headers, fp)

    import urllib.error
    return urllib.request.build_opener(HTTPSHandler, NoRedirects)


class _LazyOpener:
    """urllib's opener, built on first use. Its modules take a good part of a second to load on a busy laptop,
    and most calls (the panel, the keys) never go online."""
    real = None

    def open(self, *args, **kwargs):
        if _LazyOpener.real is None:
            _LazyOpener.real = _build_opener()
        return _LazyOpener.real.open(*args, **kwargs)


OPENER = _LazyOpener()


ZONE_TABLES = ('/usr/share/zoneinfo/zone.tab', '/usr/share/zoneinfo/zone1970.tab')
GEOLOCATE_URL = 'https://api.beacondb.net/v1/geolocate'


def system_timezone():
    """The IANA name of this computer's time zone, e.g. 'America/Chicago', or None."""
    name = os.environ.get('TZ', '').lstrip(':')
    if not name:
        try:
            name = os.readlink('/etc/localtime').split('zoneinfo/', 1)[1]
        except (OSError, IndexError):
            return None
    try:
        ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return None
    return name


def _degrees(text, width):
    sign = -1 if text[0] == '-' else 1
    digits = text[1:]
    value = int(digits[:width]) + int(digits[width:width + 2]) / 60
    if len(digits) > width + 2:
        value += int(digits[width + 2:width + 4]) / 3600
    return sign * value


def system_country():
    """Two-letter country code of this computer's time zone (first one listed), or None."""
    zone = system_timezone()
    for table in ZONE_TABLES:
        try:
            for line in Path(table).read_text().splitlines():
                fields = line.split('\t')
                if not line.startswith('#') and len(fields) >= 3 and fields[2] == zone:
                    return fields[0].split(',')[0]
        except OSError:
            continue
    return None


def timezone_suggestion():
    """The main city of this computer's time zone, from the tz database on disk. No network."""
    zone = system_timezone()
    if not zone or '/' not in zone or zone.startswith('Etc/'):
        return None
    for table in ZONE_TABLES:
        try:
            lines = Path(table).read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            fields = line.split('\t')
            if line.startswith('#') or len(fields) < 3 or fields[2] != zone:
                continue
            match = re.fullmatch(r'([+-]\d{4,6})([+-]\d{5,7})', fields[1])
            if not match:
                continue
            city = zone.rsplit('/', 1)[1].replace('_', ' ')
            return validate_location(dict(name=city, latitude=round(_degrees(match[1], 2), 2),
                                          longitude=round(_degrees(match[2], 3), 2), timezone=zone))
    return None


def weather_suggestion():
    """The place set for Omarchy's weather, from Omarchy's settings on disk. No network."""
    path = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'omarchy/settings/weather.json'
    try:
        place = json.loads(path.read_text())
        location = validate_location(place | dict(timezone='UTC'))
        location.update(latitude=round(location['latitude'], 2), longitude=round(location['longitude'], 2))
        return validate_location(location | dict(timezone=place_zone(location['latitude'], location['longitude'])))
    except (OSError, ValueError, TypeError, RecursionError):  # RecursionError: nested too deeply
        return None


def suggestion():
    """A location to offer when none is chosen yet, and where it comes from."""
    for source, find in (('weather', weather_suggestion), ('timezone', timezone_suggestion)):
        location = find()
        if location:
            return location | dict(source=source)
    return None


def _nmcli_fields(line):
    """Split a line of nmcli's terse output, where ':' and '\\' inside a value are escaped."""
    fields, escaped = [''], False
    for char in line:
        if escaped or char not in '\\:':
            fields[-1] += char
            escaped = False
        elif char == ':':
            fields.append('')
        else:
            escaped = True
    return fields


class _Points(list):
    """The access points to send; skipped counts those left out because their address is made up."""
    skipped = 0


def nearby_wifi():
    """Access points NetworkManager already sees (no new scan: --rescan no): hardware address and signal in dBm, no
    names. Addresses that a device made up itself (phone hotspots and the like: the second hex digit is 2, 6, A or
    E, "locally administered") say nothing about the place and are left out."""
    import subprocess
    try:
        listing = subprocess.run(['nmcli', '-t', '-e', 'yes', '-f', 'SSID,BSSID,SIGNAL', 'device', 'wifi', 'list', '--rescan', 'no'],
                                 capture_output=True, text=True, timeout=15, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        raise ValueError('Wi-Fi location needs NetworkManager (nmcli), which is not available.') from None
    points, skipped = {}, 0
    for line in listing.splitlines():
        fields = _nmcli_fields(line)
        if len(fields) != 3:
            continue
        ssid, bssid, signal = fields
        # Networks named *_nomap have opted out of location services.
        if ssid.lower().endswith('_nomap') or not re.fullmatch(r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}', bssid) or not signal.isdigit():
            continue
        if bssid[1] in '26aeAE':
            skipped += 1
            continue
        points[bssid.lower()] = round(int(signal) / 2 - 100)
    found = _Points(dict(macAddress=mac, signalStrength=dbm) for mac, dbm in points.items())
    found.skipped = skipped
    return found


WIFI_OFF = 'Wi-Fi location was switched off, so nothing was sent.'


def locate_wifi(build=False, allowed=None):
    """Ask BeaconDB where the nearby access points are. Sends their hardware addresses
    and signal strengths, never network names; the answer is rounded to about 1 km. The place list names the town
    and its time zone; its index is built first only when asked (build: the daemon's lookup in the background), never
    while the panel's queue waits, which the 20 seconds are for (Neon on 1.9.2, F-005)."""
    deadline = time.monotonic() + WIFI_SECONDS  # from the start: listing the networks may take a while (F-005)
    try:
        points = _within(deadline, nearby_wifi)
    except OSError:
        raise ValueError('Wi-Fi location is unavailable right now. Your saved location is unchanged.') from None
    if len(points) < 2:
        if getattr(points, 'skipped', 0):
            raise ValueError('Not enough Wi-Fi networks nearby to find this place: phone hotspots and networks with '
                             'changing addresses are not used. Search for your city instead.')
        raise ValueError('Not enough Wi-Fi networks nearby to find this place. Search for your city instead.')
    if allowed is not None and not allowed():
        # Switched off while the networks were listed: nothing is sent (release audit 14.12., A04).
        raise ValueError(WIFI_OFF)
    body = json.dumps(dict(considerIp=False, wifiAccessPoints=points)).encode()
    import http.client
    import urllib.error
    import urllib.request
    request = urllib.request.Request(GEOLOCATE_URL, data=body, method='POST', headers={
        'Content-Type': 'application/json', 'User-Agent': USER_AGENT})
    def ask():
        with OPENER.open(request, timeout=max(0.5, min(15., deadline - time.monotonic()))) as response:
            return _read_within(response, 64_000, deadline)
    try:
        # The consent once more when the request connects and when it sends: switched off while it waited for the
        # name lookup or the connection, the access points do not leave (Codex release review 15.12., F-002).
        payload = json.loads(_within(deadline, ask, allowed))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise ValueError('BeaconDB does not know the Wi-Fi networks here yet. Search for your city instead.') from None
        raise ValueError('Wi-Fi location is unavailable right now. Your saved location is unchanged.') from None
    except (OSError, ValueError, http.client.HTTPException) as error:  # also an answer cut off on the way
        # urllib hands on what stopped the request as the error's reason.
        held_back = isinstance(error, _NotSent) or isinstance(getattr(error, 'reason', None), _NotSent)
        if held_back and allowed is not None and not allowed():
            raise ValueError(WIFI_OFF) from None
        raise ValueError('Wi-Fi location is unavailable right now. Your saved location is unchanged.') from None
    try:
        lat, lng = float(payload['location']['lat']), float(payload['location']['lng'])
    except (KeyError, TypeError, ValueError):
        raise ValueError('Wi-Fi location returned an invalid answer. Your saved location is unchanged.') from None
    near = _place_near(lat, lng, build)  # asked once, for the name and the zone
    return validate_location(dict(name=_wifi_name(lat, lng, near), latitude=round(lat, 2),
                                  longitude=round(lng, 2), timezone=place_zone(lat, lng, near=near)))


def _place_near(lat, lng, build=False):
    """The town of the shipped place list next to these coordinates, any country, as (name, km, time zone); None
    without the list, while another process builds its index, without an index unless build (the panel's read must
    not wait half a minute for one), or on an error. Never asks the network."""
    import sqlite3
    import places
    try:
        ready = places.available() and (build or places.index_path().exists())
        db = places.connect(wait=False) if ready else None
        if db is None:
            return None
        try:
            with places.guarded(db, wait=False):  # a damaged index is removed here too; the next search builds it
                near = places.nearest(db, None, lat, lng)
        finally:
            db.close()
    except (OSError, EOFError, ValueError, sqlite3.Error):
        # Quietly: the name and zone fall back to the old rules, and a line on stderr made the panel report a Wi-Fi
        # lookup that worked as failed (review F-012).
        return None
    return (near[0], _km(lat, lng, near[1], near[2]), near[4]) if near else None


_ASK = object()  # "look the town up": None is an answer, no town found


def place_zone(lat, lng, build=False, near=_ASK):
    """The time zone of the nearest town of the place list, also when it is not this computer's (a traveller's
    clock still at home: the user's choice, 02.12., IMP-05); far from any town, or without the list, zone_near()."""
    if near is _ASK:
        near = _place_near(lat, lng, build)
    if near and near[1] <= 100:
        import places
        zone = places._zone(near[2], '', lat, lng)
        if zone:
            return zone
    return zone_near(lat, lng)


def _wifi_name(lat, lng, near=_ASK):
    """'Near Munich · Wi-Fi' after the nearest town of the place list (IMP-05), else the time zone's main city when it
    is close, else plain coordinates."""
    if near is _ASK:
        near = _place_near(lat, lng)
    if near and near[1] <= 25:
        return f'Near {near[0]} · Wi-Fi'
    city = timezone_suggestion()
    if city:
        if _km(lat, lng, city['latitude'], city['longitude']) <= 60:
            return f"Near {city['name']} · Wi-Fi"
    return f'Wi-Fi location · {lat:.2f}, {lng:.2f}'


def location_key(location):
    return json.dumps(validate_location(location), sort_keys=True)


def sync_folder(folder):
    """After a file was put in place: the folder's entry reaches the disk too. Where a file system refuses (or the
    folder is gone), the file is in place anyway, so that is no error."""
    try:
        descriptor = os.open(folder, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def set_mode(temporary, target):
    """Give the file that replaces `target` the old file's own mode (mkstemp makes every file private, which would
    turn a 0644 settings file into 0600). A new file stays private (0600): it can hold the home coordinates. The
    umask is never read, because that can only be done by changing it for the whole process."""
    try:
        mode = os.stat(target).st_mode & 0o7777
    except OSError:
        return
    os.chmod(temporary, mode)


def _write(path, value, make=True):
    import tempfile
    if make:  # False: a folder removed meanwhile stays removed (mkstemp fails)
        path.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix='.calendar-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, separators=(',', ':'))
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        set_mode(filename, path)
        os.replace(filename, path)
        sync_folder(path.parent)
    finally:
        if os.path.exists(filename):
            os.unlink(filename)


def cache_path(root, location, year):
    import hashlib  # only commands that need sun times get here (Neon F-004)
    digest = hashlib.sha256((VERSION + location_key(location)).encode()).hexdigest()[:20]
    return Path(root) / 'calendars' / digest / f'{year}.json'


def dates(year):
    day = dt.date(year, 1, 1)
    while day.year == year:
        yield day
        day += dt.timedelta(days=1)


def sun_day(location, year):
    """A function giving the local-solar-time date whose noon falls on a calendar date."""
    solar_tz = dt.timezone(dt.timedelta(minutes=round(location['longitude'] * 4)))
    # A fixed offset for the whole year: daylight saving must not skip or repeat a solar day.
    local_tz = dt.timezone(ZoneInfo(location['timezone']).utcoffset(dt.datetime(year, 1, 15, 12)))
    noon = dt.datetime(year, 1, 15, 12, tzinfo=solar_tz).astimezone(local_tz)
    shift = noon.date() - dt.date(year, 1, 15)
    return solar_tz, lambda date: date - shift


def _event(calculate, observer, date, tz):
    """The time of one sunrise or sunset, or None on polar day or night."""
    try:
        return calculate(observer, date=date, tzinfo=tz).timestamp()
    except ValueError as error:
        if 'Unable to find' not in str(error):
            return None  # polar day/night: preserve missing events explicitly, never invent times
    # Astral 3.2 moves a sunrise just before 00:00 UTC to the end of that UTC day and then finds none for
    # this date (once a year between about 40 and 135 degrees east, Delhi on 17 May 2026). Halfway between
    # the days before and after is within seconds of the real time (Fable R-005).
    try:
        before, after = (calculate(observer, date=date + dt.timedelta(days=step), tzinfo=tz).timestamp()
                         for step in (-1, 1))
    except ValueError:
        return None
    return (before + after) / 2


def build_calendar(location, year):
    # Astral and what it loads take a good part of every command's start; only a new calendar needs it.
    from astral import Observer
    from astral.sun import dawn, dusk, sunrise, sunset
    location = validate_location(location)
    observer = Observer(location['latitude'], location['longitude'])
    # Asked by the sun's own clock, sunrise comes before noon and sunset after it on the same
    # date. By the official clock a sunset can fall after midnight (Iceland, Alaska), and the
    # pair found for one date would belong to two different days.
    tz, solar_date = sun_day(location, year)
    days = {}
    for date in dates(year):
        events = {name: _event(calculate, observer, solar_date(date), tz)
                  for name, calculate in [('sunrise', sunrise), ('sunset', sunset)]}
        if None not in events.values() and events['sunrise'] >= events['sunset']:
            events = dict(sunrise=None, sunset=None)
        # Civil twilight, the sun 6 degrees down; none in white nights, on polar days and nights, and on a day next to
        # them with only a sunrise or only a sunset (review 04.12., F-001), which falls back to fixed times anyway.
        events['dawn'] = events['dusk'] = None
        if None not in (events['sunrise'], events['sunset']):
            for name, calculate, sun, side in (('dawn', dawn, 'sunrise', 1), ('dusk', dusk, 'sunset', -1)):
                stamp = _event(calculate, observer, solar_date(date), tz)
                if stamp is not None and 0 < (events[sun] - stamp) * side < TWILIGHT_LIMIT:
                    events[name] = stamp
        days[date.isoformat()] = events
    return dict(version=VERSION, year=year, location=location, days=days)


def plausible_stamp(stamp):
    return type(stamp) in (int, float) and -1e11 < stamp < 1e11


def valid_calendar(value, location, year):
    if not isinstance(value, dict) or value.get('version') != VERSION or value.get('location') != location or value.get('year') != year:
        return False
    days = value.get('days')
    if not isinstance(days, dict) or set(days) != {d.isoformat() for d in dates(year)}:
        return False
    tz, solar_date = sun_day(location, year)
    for date in dates(year):
        events = days[date.isoformat()]
        if not isinstance(events, dict) or set(events) != {'sunrise', 'sunset', 'dawn', 'dusk'}:
            return False
        noon = dt.datetime.combine(solar_date(date), dt.time(12), tzinfo=tz).timestamp()
        for name, stamp in events.items():
            if stamp is None:
                continue
            # Within some 3000 years of 1970 before any sum with a float, which a whole number too large for one would
            # break with an OverflowError; not-a-number and infinity fail here too (external review of 2.1, F-005b).
            if not plausible_stamp(stamp):
                return False
            if name in ('dawn', 'dusk'):
                sun = events['sunrise' if name == 'dawn' else 'sunset']
                if not plausible_stamp(sun) or not 0 < (sun - stamp) * (1 if name == 'dawn' else -1) < TWILIGHT_LIMIT:
                    return False
                continue
            # Sunrise within the half day before the sun's noon, sunset within the half day after.
            hours = (stamp - noon) / 3600 * (-1 if name == 'sunrise' else 1)
            if not -1 <= hours <= 13:
                return False
    return True


@lru_cache(maxsize=24)
def _calendar(root, key, year):
    location = json.loads(key)
    path = cache_path(root, location, year)
    try:
        value = json.loads(path.read_text())
        if valid_calendar(value, location, year):
            return value
    except (OSError, ValueError, ArithmeticError, RecursionError):  # RecursionError: nested too deeply
        pass
    value = build_calendar(location, year)
    # The file only saves building it again: a full disk, or a folder another process just tidied away, must not
    # stop Sunshift.
    try:
        _write(path, value)
        _tidy(path, year)
    except OSError:
        pass
    return value


def _tidy(path, year):
    """Keep the calendars of this place only, and of the years still needed (Fable R-012). A sun time near New Year
    looks two days back, and next year's calendar is made in advance, so two years before the newest stay."""
    folder = path.parent
    for other in folder.parent.iterdir():
        if other != folder and other.is_dir() and re.fullmatch('[0-9a-f]{20}', other.name):
            shutil.rmtree(other, ignore_errors=True)
    for old in folder.iterdir():
        if re.fullmatch(r'[0-9]{4}\.json', old.name) and int(old.name[:4]) < year - 2:
            old.unlink(missing_ok=True)


def calendar(root, location, year):
    return _calendar(str(root), location_key(location), year)


def day(root, location, date):
    return calendar(root, location, date.year)['days'][date.isoformat()]


def prepare(root, location, year):
    # Complete current and upcoming years are available immediately; later years
    # are generated locally on demand with the same saved location and offsets.
    for selected_year in (year, year + 1):
        calendar(root, location, selected_year)


def drop_candidates(root):
    """Remove the trial folders of a run that was killed while it tried a place: they hold the name and the
    coordinates of a place that was never saved. Every caller holds the settings lock, so none is in use."""
    for stale in Path(root).glob('.candidate-*'):
        shutil.rmtree(stale, ignore_errors=True)


@contextlib.contextmanager
def prepare_checked(root, location, year, rise_offset, set_offset, twilight=False):
    """prepare() and check_offsets() for a place about to be saved, around the save itself: the caller writes the
    settings inside the `with`. A place whose calendars are not there yet is tried in a folder of its own first: only
    when it passes and the settings are written do its calendars move in (and replace those of the earlier place).
    A place that is refused, or whose settings could not be written, leaves nothing behind, neither its name nor its
    coordinates, and the calendars of the saved place stay (release audit 14.12., A13; F-307)."""
    drop_candidates(root)
    if all(cache_path(root, location, y).is_file() for y in (year, year + 1)):
        # Both years are there, so nothing new is written to the folder before the settings are.
        prepare(root, location, year)
        check_offsets(root, location, year, rise_offset, set_offset, twilight)
        yield
        return
    import tempfile
    Path(root).mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=root, prefix='.candidate-', ignore_cleanup_errors=True) as trial:
            prepare(trial, location, year)
            check_offsets(trial, location, year, rise_offset, set_offset, twilight)
            yield  # the caller saves the settings here; an error there ends this function, and nothing moves in
            # The settings are saved: from here on nothing may fail the save. A calendar that does not move in is
            # built again on demand (see _calendar), which also tidies the earlier place away.
            with contextlib.suppress(OSError):
                moved = None
                for selected_year in (year, year + 1):
                    made, kept = cache_path(trial, location, selected_year), cache_path(root, location, selected_year)
                    try:
                        kept.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(made, kept)  # written with fsync by _write; a lost one is built again on demand
                        moved = kept
                    except OSError:
                        pass
                if moved is not None:
                    _tidy(moved, year)
    finally:
        _calendar.cache_clear()  # nothing stays cached for the trial folder, also after an error


def check_offsets(root, location, year, rise_offset, set_offset, twilight=False):
    """Refuse offsets that would swap day and night on some day of the next two years. With twilight the morning
    starts at dawn where there is one, so that start must stay after the evening before (review 04.12., F-003)."""
    shift = dict(sunrise=rise_offset * 60, sunset=set_offset * 60)
    previous = None
    for selected_year in (year, year + 1):
        for date in dates(selected_year):
            today = day(root, location, date)
            if None in (today['sunrise'], today['sunset']):
                previous = None
                continue
            starts = dict(today, sunrise=today['dawn'] if twilight and today['dawn'] is not None else today['sunrise'])
            for name in ('sunrise', 'sunset'):
                if previous:
                    gap = starts[name] - previous[1]
                    moved = gap + shift[name] - shift[previous[0]]
                    # Short nights and days near the poles are real; only offsets can be wrong.
                    if moved < min(300, gap):
                        raise ValueError('These offsets would reverse sunrise and sunset on some days. Keep at least 5 minutes between them.')
                previous = (name, starts[name])
