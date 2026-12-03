"""Ground elevation from the open AWS Terrain Tiles (Terrarium PNG, zoom 8, ~0.5 km cells).

ADS-B altitudes are above sea level; the microphone stands on the ground. Without this, every
aircraft looks as high above the listener as the ground is above the sea (600 m in Las Vegas).
elevation = R*256 + G + B/256 - 32768 (metres). Tiles are cached on disk and in memory.
"""
from __future__ import annotations

import io
import math
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .data import DATA_DIR, UA

Z = 8
URL = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'
_TILES: dict = {}


def _xy(lat, lon, z=Z):
    n = 2 ** z
    x = (np.asarray(lon, float) + 180.0) / 360.0 * n
    lr = np.radians(np.asarray(lat, float))
    y = (1.0 - np.log(np.tan(lr) + 1.0 / np.cos(lr)) / math.pi) / 2.0 * n
    return x, y


def _load(tx, ty):
    key = (tx, ty)
    if key in _TILES:
        return _TILES[key]
    p = DATA_DIR / 'dem' / f'{Z}_{tx}_{ty}.png'
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(URL.format(z=Z, x=tx, y=ty), headers=UA)
        with urllib.request.urlopen(req, timeout=60) as r:
            p.write_bytes(r.read())
    import matplotlib.image as mpimg
    a = mpimg.imread(io.BytesIO(p.read_bytes()), format='png')[..., :3].astype(np.float64) * 255.0
    e = (a[..., 0] * 256.0 + a[..., 1] + a[..., 2] / 256.0 - 32768.0).astype(np.float32)
    _TILES[key] = e
    return e


def prefetch(box, workers=24):
    """Download and decode every tile covering box=(south, north, west, east), in parallel."""
    s, n, w, e = box
    x0, y1 = _xy(s, w); x1, y0 = _xy(n, e)
    keys = [(tx, ty) for tx in range(int(x0), int(x1) + 1) for ty in range(int(y0), int(y1) + 1)
            if (tx, ty) not in _TILES]
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(lambda k: _load(*k), keys))
    return len(keys)


def elevation(lat, lon):
    """Ground elevation in metres above sea level (nearest cell), vectorised."""
    x, y = _xy(lat, lon)
    x = np.atleast_1d(x); y = np.atleast_1d(y)
    tx = np.floor(x).astype(int); ty = np.floor(y).astype(int)
    px = np.clip(((x - tx) * 256).astype(int), 0, 255); py = np.clip(((y - ty) * 256).astype(int), 0, 255)
    out = np.empty(len(x), np.float32)
    for k in set(zip(tx.tolist(), ty.tolist())):
        m = (tx == k[0]) & (ty == k[1])
        out[m] = _load(*k)[py[m], px[m]]
    return np.maximum(out, 0.0)       # sea surface, not the sea floor
