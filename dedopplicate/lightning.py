"""Lightning flashes from NOAA GOES Geostationary Lightning Mapper (GLM), public on AWS.

GOES-East (G19) and GOES-West (G18) each publish a file every 20 s with every optical flash
they see over the Americas: time to the millisecond, position to roughly 8-10 km. Flashes are
cut to the search area, kept as compact arrays and cached per UTC day.
"""
from __future__ import annotations

import io
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .data import DATA_DIR, UA

SATS = {'G19': 'noaa-goes19', 'G18': 'noaa-goes18'}
SPLIT_LON = -102.5           # east of this use GOES-East, west of it GOES-West (avoid double counting)


def _get(url, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout)


def _keys(bucket, day, hour):
    doy = time.strptime(day, '%Y-%m-%d').tm_yday
    url = f'https://{bucket}.s3.amazonaws.com/?list-type=2&prefix=GLM-L2-LCFA/{day[:4]}/{doy:03d}/{hour:02d}/'
    with _get(url) as r:
        return re.findall(r'<Key>([^<]+\.nc)</Key>', r.read().decode())


def _read(bucket, key, box):
    import h5py
    for attempt in range(3):
        try:
            with _get(f'https://{bucket}.s3.amazonaws.com/{key}') as r:
                raw = r.read()
            break
        except Exception:
            if attempt == 2:
                return None
            time.sleep(1 + attempt)
    with h5py.File(io.BytesIO(raw), 'r') as f:
        lat = f['flash_lat'][:].astype(float); lon = f['flash_lon'][:].astype(float)
        if len(lat) == 0:
            return None
        v = f['flash_time_offset_of_first_event']
        off = v[:].astype(np.uint16).astype(float) * float(v.attrs['scale_factor'][0]) + float(v.attrs['add_offset'][0])
        base = re.search(rb'seconds since (\S+ \S+)', v.attrs['units']).group(1).decode()
        t0 = time.mktime(time.strptime(base[:19], '%Y-%m-%d %H:%M:%S')) - time.timezone
        e = f['flash_energy']
        en = e[:].astype(np.uint16).astype(float) * float(e.attrs['scale_factor'][0]) + float(e.attrs['add_offset'][0])
        q = f['flash_quality_flag'][:]
    s, n, w, ea = box
    m = (lat >= s) & (lat <= n) & (lon >= w) & (lon <= ea) & (q == 0)
    sat = 'G19' if 'goes19' in bucket else 'G18'
    m &= (lon > SPLIT_LON) if sat == 'G19' else (lon <= SPLIT_LON)
    if not m.any():
        return None
    return np.c_[t0 + off[m], lat[m], lon[m], en[m]]


def _cache_path(day, box):
    s, n, w, e = box
    return DATA_DIR / 'lightning' / f'{day}_{s:.2f}_{n:.2f}_{w:.2f}_{e:.2f}.npz'


def cached(day, box):
    d = DATA_DIR / 'lightning'
    for p in d.glob(f'{day}_*.npz') if d.exists() else []:
        s, n, w, e = map(float, p.stem.split('_')[1:5])
        if s <= box[0] and n >= box[1] and w <= box[2] and e >= box[3]:
            return p
    return None


def flashes(day: str, box, log=print, workers=32):
    """All GLM flashes inside box on one UTC day: array of (t_epoch, lat, lon, energy_J), sorted by time."""
    p = cached(day, box)
    if p is not None:
        log(f'{day}: lightning from cache')
        a = np.load(p)['f']
        s, n, w, e = box
        return a[(a[:, 1] >= s) & (a[:, 1] <= n) & (a[:, 2] >= w) & (a[:, 2] <= e)]
    sats = [k for k, (w0, e0) in (('G19', (SPLIT_LON, 180)), ('G18', (-180, SPLIT_LON))) if box[3] > w0 and box[2] < e0]
    T0 = time.time()
    keys = []
    with ThreadPoolExecutor(8) as ex:
        for sat, ks in zip([s for s in sats for _ in range(24)],
                           ex.map(lambda a: _keys(SATS[a[0]], day, a[1]), [(s, h) for s in sats for h in range(24)])):
            keys += [(SATS[sat], k) for k in ks]
    log(f'{day}: {len(keys)} lightning files from {", ".join(sats)}')
    out, done = [], 0
    with ThreadPoolExecutor(workers) as ex:
        for r in ex.map(lambda bk: _read(bk[0], bk[1], box), keys):
            done += 1
            if r is not None:
                out.append(r)
            if done % 1000 == 0:
                log(f'{day}: {done}/{len(keys)} lightning files, {time.time() - T0:.0f} s')
    a = np.concatenate(out) if out else np.zeros((0, 4))
    a = a[np.argsort(a[:, 0])]
    p = _cache_path(day, box); p.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(p, f=a)
    log(f'{day}: {len(a):,} flashes in the area ({time.time() - T0:.0f} s)')
    return a
