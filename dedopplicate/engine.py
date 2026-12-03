"""Country-scale search, after the video's method.

1. Keep propeller and unknown aircraft only (known jets dropped: they leave no tonal curve).
2. Work in 2-degree tiles, each with its own local frame, so distances stay accurate anywhere.
3. For each flight, only lattice points near its path whose closest approach matches an event's
   fitted speed and slant-distance range (the video's "lay points only at the measured range").
4. Offset filter: the two heard closest approaches must be the curves' offset apart (+-10 s).
5. Silence filter: drop places where another propeller aircraft would have passed close
   between the two events at a time when the recording shows no curve.
6. Coarse score with the full Doppler model (vectorised over sampled points and clock shifts),
   then refine the best pairs in a frame centred on each candidate.
"""
from __future__ import annotations

import multiprocessing as mp
import time
import numpy as np
from scipy.optimize import minimize

from . import dem
from . import search as Se
from .geo import Frame

C0 = 343.0
US_BOX = (24.0, 50.0, -125.5, -66.5)       # continental US (south, north, west, east)
TILE_DEG = 2.0
FT = 0.3048
MIC = 2.0                                  # m, microphone height above the ground
_G: dict = {}                               # shared with forked workers


# ------------------------------------------------------------------ flight store
class FlightStore:
    """Non-jet flight segments resampled to 1 s, kept in lat/lon so any local frame can be used.
    Altitudes stay above sea level; each use subtracts the ground elevation under the listener."""

    def __init__(self, traces: dict, engine_class, tag=''):
        self.seg = []
        for icao, d in traces.items():
            if engine_class(d.get('t')) == 'J':
                continue
            if 'a' in d:                                   # compact: columns t, lat, lon, alt_baro, alt_geom (ft)
                a = d['a']; t, lat, lon = a[:, 0], a[:, 1], a[:, 2]
                alt = np.where(np.isnan(a[:, 4]), a[:, 3], a[:, 4]) * FT
            else:                                          # legacy tuples
                p = d['pts']
                t = np.array([q[0] for q in p], float); lat = np.array([q[1] for q in p], float)
                lon = np.array([q[2] for q in p], float)
                alt = np.array([(q[4] if q[4] is not None else q[3]) if (q[4] is not None or q[3] is not None)
                                else np.nan for q in p], float) * FT
            ok = ~np.isnan(alt); t, lat, lon, alt = t[ok], lat[ok], lon[ok], alt[ok]
            if len(t) < 5:
                continue
            o = np.argsort(t); t, lat, lon, alt = t[o], lat[o], lon[o], alt[o]
            cut = np.where(np.diff(t) > 60)[0] + 1
            for si, idx in enumerate(np.split(np.arange(len(t)), cut)):
                if len(idx) < 5 or t[idx[-1]] - t[idx[0]] < 60:
                    continue
                ts = np.arange(np.ceil(t[idx[0]]), t[idx[-1]], 1.0)
                k = np.ones(5) / 5
                sm = lambda v: np.convolve(np.pad(np.interp(ts, t[idx], v[idx]), 2, mode='edge'), k, 'valid')
                self.seg.append(dict(id=f'{icao}_{si}{tag}', icao=icao, type=d.get('t'), reg=d.get('r'),
                                     t=ts, lat=sm(lat), lon=sm(lon), h=sm(alt).astype(np.float32)))
        self.ids = {s['id']: i for i, s in enumerate(self.seg)}
        self.bb = np.array([[s['lat'].min(), s['lat'].max(), s['lon'].min(), s['lon'].max(), s['t'][0], s['t'][-1]]
                            for s in self.seg]) if self.seg else np.zeros((0, 6))

    def __len__(self):
        return len(self.seg)

    def select(self, s, n, w, e, t0=None, t1=None):
        b = self.bb
        m = (b[:, 1] >= s) & (b[:, 0] <= n) & (b[:, 3] >= w) & (b[:, 2] <= e)
        if t0 is not None:
            m &= (b[:, 5] >= t0) & (b[:, 4] <= t1)
        return np.where(m)[0]

    def local(self, i, fr: Frame, z0=0.0):
        """Segment in frame fr; heights relative to z0 (m above sea level, e.g. the listener's ear)."""
        s = self.seg[i]
        x, y = fr.enu(s['lat'], s['lon'])
        return dict(t=s['t'], X=np.c_[x, y, s['h'] - z0], id=s['id'], icao=s['icao'], type=s['type'], reg=s['reg'])

    def near(self, lat, lon, radius_m, fr: Frame, t0=None, t1=None, z0=0.0):
        dl = radius_m / 111200.0; dw = dl / max(np.cos(np.radians(lat)), 0.2)
        return {self.seg[i]['id']: self.local(i, fr, z0) for i in self.select(lat - dl, lat + dl, lon - dw, lon + dw, t0, t1)}


# ------------------------------------------------------------------ tiles
def tiles(box, size=TILE_DEG):
    s, n, w, e = box
    out = []
    for a in np.arange(s, n, size):
        for b in np.arange(w, e, size):
            out.append((float(a), float(min(a + size, n)), float(b), float(min(b + size, e))))
    return out


def _tile_frame(tb):
    return Frame((tb[0] + tb[1]) / 2, (tb[2] + tb[3]) / 2)


# ------------------------------------------------------------------ closest-approach scan
def _disk(radius, step):
    r = int(np.ceil(radius / step)) + 1
    g = np.arange(-r, r + 1)
    X, Y = np.meshgrid(g, g)
    m = (X * X + Y * Y) * step * step <= (radius + step) ** 2
    return np.c_[X[m], Y[m]]


def _scan(task):
    """(tile, segment, which) -> lattice keys, heard closest-approach UTC, slant distance."""
    ti, si, which = task
    tb = _G['tiles'][ti]; fr = _G['frames'][ti]; step = _G['step']
    vr, dr = _G['rng'][which]
    f = _G['store'].local(si, fr)
    sub = 8
    t, X = f['t'][::sub], f['X'][::sub]
    if len(t) < 3:
        return None
    sp = np.linalg.norm(np.gradient(f['X'], f['t'], axis=0), axis=1)[::sub]
    hx = (tb[3] - tb[2]) / 2 * fr.kx * np.pi / 180; hy = (tb[1] - tb[0]) / 2 * 6371008.8 * np.pi / 180
    near = np.where((np.abs(X[:, 0]) <= hx + dr[1]) & (np.abs(X[:, 1]) <= hy + dr[1]))[0]
    if len(near) < 3:
        return None
    a, b = max(0, near[0] - 1), min(len(t), near[-1] + 2)      # only the part of the flight near this tile
    t, X, sp = t[a:b], X[a:b], sp[a:b]
    agl = X[:, 2] - dem.elevation(*fr.lla(X[:, 0], X[:, 1]))       # height above the ground below it
    valid = (sp > vr[0]) & (sp < vr[1]) & (agl < dr[1])
    if not valid.any():
        return None
    cen = np.round(X[valid, :2] / step).astype(np.int64)
    cand = (cen[:, None, :] + _G['disk'][dr[1]][None]).reshape(-1, 2)
    u = np.unique((cand[:, 1] + 100000) * 200000 + (cand[:, 0] + 100000))      # 1-D unique is much faster
    cand = np.c_[u % 200000 - 100000, u // 200000 - 100000]
    P = cand * step
    inside = (np.abs(P[:, 0]) <= hx) & (np.abs(P[:, 1]) <= hy)
    cand, P = cand[inside], P[inside]
    if len(P) == 0:
        return None
    ear = dem.elevation(*fr.lla(P[:, 0], P[:, 1])) + MIC                 # listener height above sea level
    keys, th, dd = [], [], []
    for ch in np.array_split(np.arange(len(P)), max(1, len(P) * len(t) // 3_000_000 + 1)):
        D = np.sqrt(((P[ch, None, :] - X[None, :, :2]) ** 2).sum(-1) + (X[None, :, 2] - ear[ch, None]) ** 2)
        j = D.argmin(1); d = D[np.arange(len(ch)), j]
        ok = (d > dr[0]) & (d < dr[1]) & (sp[j] > vr[0]) & (sp[j] < vr[1]) & (j > 0) & (j < len(t) - 1)
        c = cand[ch][ok]
        keys.append((ti * 4000 + c[:, 1] + 2000) * 4000 + c[:, 0] + 2000)
        th.append(t[j[ok]] + d[ok] / C0); dd.append(d[ok])
    k = np.concatenate(keys)
    return (si, which, k, np.concatenate(th), np.concatenate(dd)) if len(k) else None


def key_xy(key, step):
    ti = key // 16_000_000; iy = (key // 4000) % 4000 - 2000; ix = key % 4000 - 2000
    return int(ti), ix * step, iy * step


# ------------------------------------------------------------------ vectorised scoring
def model_many(f, P, T, atm, Pz=None):
    """Frequency ratios for observers P (M,2) at heights Pz (M,) and UTC times T (M,N).
    Same physics as search.model; X heights and Pz share the same datum (sea level here)."""
    t, X = f['t'], f['X']
    if 'V' not in f:
        f['V'] = np.gradient(X, t, axis=0)
    V = f['V']
    Pz = np.zeros(len(P)) if Pz is None else np.asarray(Pz, float)
    hm = float(np.interp(np.median(T), t, X[:, 2])) - float(np.median(Pz))
    c = atm.c_path(float(np.median(T)), hm) if atm is not None else C0
    O = np.c_[P, Pz][:, None, :]
    te = T.copy()
    for _ in range(5):
        Q = np.stack([np.interp(te, t, X[:, j]) for j in range(3)], -1)
        te = T - np.linalg.norm(Q - O, axis=-1) / c
    Q = np.stack([np.interp(te, t, X[:, j]) for j in range(3)], -1)
    W = np.stack([np.interp(te, t, V[:, j]) for j in range(3)], -1)
    L = Q - O; L /= np.linalg.norm(L, axis=-1, keepdims=True)
    g = c / (c + (W * L).sum(-1))
    g[(te < t[0]) | (te > t[-1])] = np.nan
    return g


def _rms_rows(g, fobs):
    f0 = (fobs[None] * g).sum(1) / (g * g).sum(1)
    return np.sqrt(np.mean((f0[:, None] * g - fobs[None]) ** 2, axis=1))


def _score_pair(item):
    (sa, sb, ti), keys, tA = item
    fr = _G['frames'][ti]; step = _G['step']; atm = _G['atm'].get(ti)
    fa = _G['store'].local(sa, fr); fb = _G['store'].local(sb, fr)
    evA, evB = _G['evA'], _G['evB']
    sel = slice(None, None, max(1, len(keys) // 24))
    keys, tA = keys[sel], tA[sel]
    dts = np.array([-6.0, -3.0, 0.0, 3.0, 6.0])
    P = np.array([key_xy(k, step)[1:] for k in keys], float)
    PP = np.repeat(P, len(dts), 0)
    PZ = np.repeat(dem.elevation(*fr.lla(P[:, 0], P[:, 1])) + MIC, len(dts))
    base = (np.repeat(tA, len(dts)) - evA['t0'] + np.tile(dts, len(keys)))
    ga = model_many(fa, PP, base[:, None] + evA['t'][None], atm, PZ)
    gb = model_many(fb, PP, base[:, None] + evB['t'][None], atm, PZ)
    tot = np.hypot(_rms_rows(ga, evA['f']), _rms_rows(gb, evB['f']))
    tot[np.isnan(tot)] = np.inf
    j = int(np.argmin(tot))
    if not np.isfinite(tot[j]):
        return None
    lat, lon = fr.lla(*PP[j])
    return dict(coarse=float(tot[j]), sa=int(sa), sb=int(sb), ti=int(ti), lat=float(lat), lon=float(lon),
                tA=float(np.repeat(tA, len(dts))[j]), dt=float(np.tile(dts, len(keys))[j]))


def _refine(r):
    """Nelder-Mead on (x, y, clock shift) in a frame centred on the coarse point."""
    fr = Frame(r['lat'], r['lon']); st = _G['store']; evA, evB = _G['evA'], _G['evB']
    ear = float(dem.elevation(r['lat'], r['lon'])[0]) + MIC
    fa = st.local(r['sa'], fr, ear); fb = st.local(r['sb'], fr, ear); atm = _G['atm'].get(r['ti'])

    def cost(p):
        c = Se.pair_cost(p[:2], fa, fb, r['tA'] - evA['t0'] + p[2], evA, evB, atm)
        return 1e3 if c is None else c[0]
    x0 = [0.0, 0.0, r['dt']]
    m = minimize(cost, x0, method='Nelder-Mead',
                 options=dict(initial_simplex=[x0, [400, 0, x0[2]], [0, 400, x0[2]], [0, 0, x0[2] + 3]],
                              xatol=5, fatol=1e-3, maxfev=300))
    if np.hypot(m.x[0], m.x[1]) > 5000.0:          # wandered off the matched place: not this pair's answer
        return None
    c = Se.pair_cost(m.x[:2], fa, fb, r['tA'] - evA['t0'] + m.x[2], evA, evB, atm)
    if c is None:
        return None
    lat, lon = fr.lla(m.x[0], m.x[1])
    return dict(rms=c[0], fa=fa['id'], fb=fb['id'], sa=r['sa'], sb=r['sb'], ti=r['ti'], ground_m=ear - MIC,
                lat=float(lat), lon=float(lon), dt=float(m.x[2]), tA=r['tA'],
                rmsA=c[1][0], rmsB=c[2][0], f0A=c[1][1], f0B=c[2][1], base=float(r['tA'] - evA['t0'] + m.x[2]),
                typeA=fa['type'], typeB=fb['type'], coarse=r['coarse'])


# ------------------------------------------------------------------ silence filter
def silence_ok(keys, tA, tB, S, base, track_t0s, guard=90.0, min_unexplained=2):
    """For candidates (lattice key, heard A, heard B): False when, between the two events, other
    aircraft passed close to the place (S: sorted composite keys of close-pass hits) and most of
    those passes do NOT line up with a curve detected in the recording.
    At the right place the close passes mostly match detected curves; the detector misses some,
    so a few unexplained passes are tolerated. At a wrong place they are mostly unexplained.
    Vectorised with searchsorted on key*2e5 + seconds-of-day."""
    if S is None or len(S) == 0:
        return np.ones(len(keys), bool)
    lo = np.minimum(tA, tB) + guard; hi = np.maximum(tA, tB) - guard
    day0 = _G['day0']
    kk = keys.astype(float) * 2e5
    total = np.clip(np.searchsorted(S, kk + (hi - day0)) - np.searchsorted(S, kk + (lo - day0)), 0, None)
    explained = np.zeros(len(keys), int)
    for t0 in track_t0s:
        a = np.maximum(lo, base + t0 - guard); b = np.minimum(hi, base + t0 + guard)
        explained += np.where(b > a, np.searchsorted(S, kk + (b - day0)) - np.searchsorted(S, kk + (a - day0)), 0)
    explained = np.minimum(explained, total)
    unexplained = total - explained
    # Busy sky: more close passes predicted than curves found in the whole recording means the
    # detector cannot have caught every pass there (overlapping helicopters, city noise), so a
    # missing curve is not evidence against the place. Silence only counts where the sky is quiet.
    busy = total > max(len(track_t0s), min_unexplained)
    return busy | ~((unexplained >= min_unexplained) & (unexplained > explained))


# ------------------------------------------------------------------ driver
def search(store: FlightStore, box, evA, evB, atms: dict, day0: float, start_window=None, track_t0s=(),
           step=800.0, procs=10, log=print, v_scale=(0.65, 1.5), d_scale=(0.4, 2.5), tol=10.0,
           silence_m=2000.0, max_refine=20000):
    """Search one UTC day over box. atms: tile index -> Atmos (or missing). Returns refined candidates."""
    T0 = time.time()
    tl = tiles(box)
    rng = {k: ((e['v'] * v_scale[0], e['v'] * v_scale[1]), (e['d'] * d_scale[0], e['d'] * d_scale[1]))
           for k, e in (('A', evA), ('B', evB))}
    rng['S'] = ((15.0, 400.0), (0.0, silence_m))
    disks = {r[1][1]: _disk(r[1][1], step) for r in rng.values()}
    n_dem = dem.prefetch((box[0] - 0.3, box[1] + 0.3, box[2] - 0.4, box[3] + 0.4))   # workers inherit the tiles
    log(f'  terrain: {n_dem} elevation tiles loaded')
    frames = [_tile_frame(tb) for tb in tl]
    _G.update(store=store, tiles=tl, frames=frames, step=step, rng=rng, disk=disks, evA=evA, evB=evB,
              atm=atms, day0=day0)
    tasks = []
    for ti, tb in enumerate(tl):
        segs = store.select(tb[0] - 0.25, tb[1] + 0.25, tb[2] - 0.35, tb[3] + 0.35)
        tasks += [(ti, int(si), w) for si in segs for w in ('A', 'B', 'S')]
    log(f'  {len(store)} non-jet flight segments, {len(tl)} tiles, {len(tasks)} scan tasks')
    H = {'A': [], 'B': [], 'S': []}
    ctx = mp.get_context('fork')
    with ctx.Pool(procs) as pool:
        for r in pool.imap_unordered(_scan, tasks, chunksize=32):
            if r is not None:
                si, w, k, th, dd = r
                H[w].append((np.full(len(k), si), k, th))
    log(f'  closest-approach scan: {time.time() - T0:.0f} s')
    if not H['A'] or not H['B']:
        return []
    cat = {w: tuple(np.concatenate([x[i] for x in H[w]]) for i in range(3)) for w in H if H[w]}
    (sA, kA, tAh), (sB, kB, tBh) = cat['A'], cat['B']
    if start_window is not None:
        st = tAh - evA['t0']
        m = (st >= start_window[0] - 60) & (st <= start_window[1] + 60)
        sA, kA, tAh = sA[m], kA[m], tAh[m]
    OFF = evB['t0'] - evA['t0']
    compB = kB.astype(float) * 2e5 + (tBh - day0)
    o = np.argsort(compB); cBs = compB[o]
    q = kA.astype(float) * 2e5 + (tAh - day0) + OFF
    lo = np.searchsorted(cBs, q - tol); hi = np.searchsorted(cBs, q + tol)
    n = hi - lo
    ia = np.repeat(np.arange(len(q)), n)
    jb = o[np.repeat(lo, n) + (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n))]
    keep = sA[ia] != sB[jb]
    ia, jb = ia[keep], jb[keep]
    log(f'  {len(ia):,} place/time matches for the {OFF:.0f} s offset')
    if len(ia) == 0:
        return []
    if 'S' in cat:
        sS, kS, tS = cat['S']
        S = np.sort(kS.astype(float) * 2e5 + (tS - day0))
        okS = silence_ok(kA[ia], tAh[ia], tBh[jb], S, tAh[ia] - evA['t0'], track_t0s)
        log(f'  silence filter: {int((~okS).sum()):,} of {len(okS):,} matches would have heard close aircraft between '
            'the events that mostly do not match curves in the recording')
        ia, jb = ia[okS], jb[okS]
    ga, gb, gt = sA[ia].astype(np.int64), sB[jb].astype(np.int64), kA[ia] // 16_000_000
    grp = (ga * (len(store) + 1) + gb) * (len(tl) + 1) + gt
    order = np.argsort(grp, kind='stable')
    _, first = np.unique(grp[order], return_index=True)
    K, TT = kA[ia][order], tAh[ia][order]                    # sort once, then slice per pair
    GA, GB, GT = ga[order], gb[order], gt[order]
    items = [((int(GA[a]), int(GB[a]), int(GT[a])), K[a:b], TT[a:b])
             for a, b in zip(first, list(first[1:]) + [len(order)])]
    log(f'  {len(items):,} flight pairs to score')
    with ctx.Pool(procs) as pool:
        coarse = [r for r in pool.imap_unordered(_score_pair, items, chunksize=8) if r]
    coarse.sort(key=lambda r: r['coarse'])
    log(f'  coarse scoring: {time.time() - T0:.0f} s')
    with ctx.Pool(procs) as pool:
        out = [r for r in pool.imap_unordered(_refine, coarse[:max_refine], chunksize=8) if r]
    out.sort(key=lambda r: r['rms'])
    log(f'  refined {len(out):,} pairs: {time.time() - T0:.0f} s')
    return out
