"""Open data feeds: adsb.lol daily ADS-B archive, Open-Meteo upper-air profile, aircraft type table.

Everything is cached under DATA_DIR so a second case on the same day and area is fast.
"""
from __future__ import annotations

import gzip
import json
import os
import pickle
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

# Runtime data lives beside the project, not inside it: the Avalanche operator reloads workflows on
# every file change under the project folder, and a run submitted during a reload fails.
HOME = Path(os.environ.get('DEDOPPLICATE_HOME', Path(__file__).resolve().parent.parent.parent / 'dedopplicate-data'))
DATA_DIR = Path(os.environ.get('DEDOPPLICATE_DATA', HOME / 'data'))
UA = {'User-Agent': 'dedopplicate/0.1'}
FT = 0.3048
DAY_BYTES = 3.9e9          # typical size of one adsb.lol day archive
DOWNLOAD_BPS = 8e6         # measured once on this machine (~8 min per day)


def _get(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=timeout)


# ------------------------------------------------------------------ ADS-B
def archive_parts(day: str) -> list[str]:
    """URLs of the split tar parts for one UTC day (YYYY-MM-DD)."""
    y = day[:4]
    tag_base = f"v{day.replace('-', '.')}-planes-readsb-prod-"
    for n in range(3):
        tag = f"{tag_base}{n}"
        try:
            with _get(f"https://api.github.com/repos/adsblol/globe_history_{y}/releases/tags/{tag}") as r:
                assets = json.load(r)['assets']
            urls = sorted(a['browser_download_url'] for a in assets if '.tar' in a['name'])
            if urls:
                return urls
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
    raise FileNotFoundError(f'no adsb.lol archive found for {day}')


class _Concat:
    """File-like object streaming several URLs back to back."""

    def __init__(self, urls):
        self.urls = list(urls); self.cur = None; self.read_bytes = 0

    def read(self, n=-1):
        while True:
            if self.cur is None:
                if not self.urls:
                    return b''
                self.cur = _get(self.urls.pop(0), timeout=120)
            b = self.cur.read(n if n and n > 0 else 1 << 20)
            if b:
                self.read_bytes += len(b)
                return b
            self.cur.close(); self.cur = None


def _cache_path(day, box, props_only=False):
    s, n, w, e = box
    return DATA_DIR / 'adsb' / f'{day}_{s:.2f}_{n:.2f}_{w:.2f}_{e:.2f}{"_props" if props_only else ""}.pkl'


def cached_traces(day, box):
    """Return a cached trace dict covering box, or None."""
    d = DATA_DIR / 'adsb'
    if not d.exists():
        return None
    for p in d.glob(f'{day}_*.pkl'):
        s, n, w, e = map(float, p.stem.split('_')[1:5])
        if s <= box[0] and n >= box[1] and w <= box[2] and e >= box[3]:
            return pickle.load(open(p, 'rb'))
    return None


def cached_traces_exists(day, box):
    d = DATA_DIR / 'adsb'
    for p in d.glob(f'{day}_*.pkl') if d.exists() else []:
        s, n, w, e = map(float, p.stem.split('_')[1:5])
        if s <= box[0] and n >= box[1] and w <= box[2] and e >= box[3]:
            return True
    return False


def fetch_traces(day: str, box, log=print, margin=(0.5, 0.7), props_only=True):
    """Stream one day's archive and keep traces that enter box=(south, north, west, east).
    Points within a margin around the box are kept so tracks are not cut at the edge.
    props_only drops known jets (they leave no tonal Doppler curve), as in the video.
    Traces are stored compactly: a = rows of (t, lat, lon, alt_baro_ft, alt_geom_ft)."""
    hit = cached_traces(day, box)
    if hit is not None:
        log(f'{day}: flight data from cache')
        return hit
    s, n, w, e = box
    ms, mw = margin
    src = _Concat(archive_parts(day))
    tf = tarfile.open(fileobj=src, mode='r|')
    out, k, T0 = {}, 0, time.time()
    for m in tf:
        if not m.isfile() or 'trace_full_' not in m.name:
            continue
        k += 1
        try:
            raw = tf.extractfile(m).read()
            try:
                raw = gzip.decompress(raw)
            except OSError:
                pass
            d = json.loads(raw)
        except Exception:
            continue
        if props_only and engine_class(d.get('t')) == 'J':
            continue
        pts, inside, base = [], False, d['timestamp']
        for p in d['trace']:
            lat, lon = p[1], p[2]
            if s - ms < lat < n + ms and w - mw < lon < e + mw:
                if s < lat < n and w < lon < e:
                    inside = True
                ab = p[3]
                if ab == 'ground':
                    continue
                ag = p[10] if len(p) > 10 else None
                pts.append((base + p[0], lat, lon, ab if isinstance(ab, (int, float)) else np.nan,
                            ag if isinstance(ag, (int, float)) else np.nan))
        if inside and len(pts) > 5:
            out[d['icao']] = dict(r=d.get('r'), t=d.get('t'), desc=d.get('desc'), a=np.array(pts, float))
        if k % 20000 == 0:
            log(f'{day}: {k} aircraft scanned, {len(out)} kept, {src.read_bytes / 1e9:.1f} GB, {time.time() - T0:.0f} s')
    log(f'{day}: done, {k} aircraft scanned, {len(out)} kept in {time.time() - T0:.0f} s')
    p = _cache_path(day, box, props_only); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.tmp')
    pickle.dump(out, open(tmp, 'wb'), protocol=pickle.HIGHEST_PROTOCOL)
    tmp.rename(p)
    return out


def segments(traces, frame, ground=20.0, tag=''):
    """Split traces at gaps > 60 s, resample to 1 s, light smoothing. Altitude above ground."""
    fl = {}
    for icao, d in traces.items():
        a = d['pts']
        t = np.array([q[0] for q in a], float)
        lat = np.array([q[1] for q in a]); lon = np.array([q[2] for q in a])
        alt = np.array([(q[4] if q[4] is not None else q[3]) if (q[4] is not None or q[3] is not None) else np.nan
                        for q in a], float) * FT
        ok = ~np.isnan(alt); t, lat, lon, alt = t[ok], lat[ok], lon[ok], alt[ok]
        if len(t) < 5:
            continue
        o = np.argsort(t); t, lat, lon, alt = t[o], lat[o], lon[o], alt[o]
        cut = np.where(np.diff(t) > 60)[0] + 1
        for si, idx in enumerate(np.split(np.arange(len(t)), cut)):
            if len(idx) < 5 or t[idx[-1]] - t[idx[0]] < 60:
                continue
            ts = np.arange(np.ceil(t[idx[0]]), t[idx[-1]], 1.0)
            x, y = frame.enu(lat[idx], lon[idx])
            X = np.c_[np.interp(ts, t[idx], x), np.interp(ts, t[idx], y), np.interp(ts, t[idx], alt[idx]) - ground]
            k = np.ones(5) / 5
            Xs = np.c_[[np.convolve(np.pad(X[:, j], 2, mode='edge'), k, 'valid') for j in range(3)]].T
            fl[f'{icao}_{si}{tag}'] = dict(t=ts, X=Xs, icao=icao, type=d.get('t'), reg=d.get('r'), desc=d.get('desc'))
    return fl


# ------------------------------------------------------------------ aircraft types
_TYPES = None


def engine_class(icao_type):
    """'J' jet, 'P' piston, 'T' turboprop/turboshaft, 'E' electric, '?' unknown."""
    global _TYPES
    if _TYPES is None:
        p = DATA_DIR / 'types.json'
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            with _get('https://raw.githubusercontent.com/wiedehopf/tar1090-db/csv/icao_aircraft_types.json') as r:
                p.write_bytes(r.read())
        _TYPES = json.load(open(p))
    d = _TYPES.get(icao_type or '', {}).get('desc', '')
    return d[2:3] if len(d) == 3 else '?'


# ------------------------------------------------------------------ weather
LEVELS = ['925hPa', '850hPa', '700hPa', '500hPa']


def fetch_weather(day: str, lat: float, lon: float):
    p = DATA_DIR / 'wx' / f'{day}_{lat:.1f}_{lon:.1f}.json'
    if p.exists():
        return json.load(open(p))
    hourly = ['temperature_2m', 'wind_speed_10m', 'wind_direction_10m'] + \
        [f'{v}_{l}' for v in ('temperature', 'wind_speed', 'wind_direction', 'geopotential_height') for l in LEVELS]
    url = ('https://historical-forecast-api.open-meteo.com/v1/forecast?'
           f'latitude={lat:.2f}&longitude={lon:.2f}&start_date={day}&end_date={day}'
           f'&hourly={",".join(hourly)}&wind_speed_unit=ms&timezone=GMT')
    with _get(url) as r:
        d = json.load(r)
    p.parent.mkdir(parents=True, exist_ok=True)
    json.dump(d, open(p, 'w'))
    return d


class Atmos:
    """Hourly temperature profile -> sound speed at height (m above ground)."""

    def __init__(self, wx, ground=20.0):
        h = wx['hourly']
        self.day0 = time.mktime(time.strptime(h['time'][0][:10], '%Y-%m-%d')) - time.timezone
        self.H = np.c_[[np.full(len(h['time']), 2.0)] + [np.array(h['geopotential_height_' + l], float) for l in LEVELS]].T
        self.T = np.c_[[h['temperature_2m']] + [h['temperature_' + l] for l in LEVELS]].T.astype(float)
        self.ground = ground

    def c_path(self, t_utc, h_top):
        """Mean sound speed along the path from the ground to h_top (m above ground)."""
        hr = int(np.clip(round((t_utc - self.day0) / 3600), 0, len(self.H) - 1))
        hh = np.linspace(0, max(h_top, 1.0), 8) + self.ground
        Tk = np.interp(hh, self.H[hr], self.T[hr]) + 273.15
        Tk = np.where(hh > self.H[hr, -1], self.T[hr, -1] + 273.15 - 0.0065 * (hh - self.H[hr, -1]), Tk)
        return float(np.mean(331.3 * np.sqrt(Tk / 273.15)))
