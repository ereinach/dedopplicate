"""Thunder pre-pass, after colsto's two thunder videos.

Observed: the 20-250 Hz loudness envelope of the recording (thunder lives there).
Modelled: for a candidate place, every lightning flash is heard at t + slant/c (source ~2 km up),
with amplitude falling as 1/distance (capped close in), each flash shaped like a rumble.
Compared by cosine similarity at every possible recording start (FFT cross-correlation).
Flashes inside a dense cluster are down-weighted so the few outliers, which fix the position,
count more (the second video's fix for storms where most strikes come from one place).
"""
from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter
from scipy.signal import butter, fftconvolve, find_peaks, sosfiltfilt

C = 343.0
SRC_H = 2000.0           # m, typical acoustic source height of a cloud-to-ground stroke
DT = 0.5                 # s, envelope resolution
HEAR_M = 30000.0         # thunder is rarely heard beyond ~25-30 km
SMOOTH_S = 5.0           # s, both curves are smoothed this much before matching: GOES positions (~8 km)
                         # shift arrival times by tens of seconds, so sharp peaks rarely line up


# ------------------------------------------------------------------ observed
def envelope(x, sr, band=(20.0, 250.0)):
    """Loudness above the slowly varying background, 20-250 Hz, every 0.5 s, normalised to 1."""
    sos = butter(4, band, btype='band', fs=sr, output='sos')
    y = sosfiltfilt(sos, x.astype(float))
    w = int(sr * DT); n = len(y) // w
    rms = np.sqrt((y[:n * w].reshape(n, w) ** 2).mean(1) + 1e-12)
    bg = median_filter(rms, size=int(120 / DT) | 1, mode='nearest')
    e = gaussian_filter1d(np.clip(rms - bg, 0, None), 1.0 / DT)
    return e / (e.max() + 1e-12), rms, bg


def bursts(e, rms, bg, min_db=6.0, min_s=1.5, max_s=45.0):
    """Thunder-like bursts: rise well above the background and last a few seconds."""
    snr = 20 * np.log10((rms + 1e-12) / (bg + 1e-12))
    pk, pr = find_peaks(gaussian_filter1d(snr, 1.0), height=min_db, distance=int(4 / DT), prominence=4.0)
    out = []
    for p in pk:
        half = snr[p] - 6.0
        a = p
        while a > 0 and snr[a - 1] > half:
            a -= 1
        b = p
        while b < len(snr) - 1 and snr[b + 1] > half:
            b += 1
        dur = (b - a + 1) * DT
        if min_s <= dur <= max_s:
            out.append(dict(t=float(p * DT), db=float(snr[p]), dur=float(dur), rise=float((p - a) * DT),
                            decay=float((b - p) * DT)))
    return out


def loop_period(e, min_s=30.0, max_s=1800.0, min_corr=0.6, min_repeats=3):
    """Period (s) if the loudness envelope repeats itself, e.g. a webcam that plays a canned audio
    loop instead of live sound; None otherwise. Needs a strong repeat seen several times."""
    x = e - e.mean()
    if len(x) * DT < min_repeats * min_s or not x.any():
        return None
    n = 1 << int(np.ceil(np.log2(2 * len(x))))
    F = np.fft.rfft(x, n)
    ac = np.fft.irfft(F * np.conj(F), n)[:len(x)]
    ac /= ac[0] + 1e-12
    lo, hi = int(min_s / DT), min(int(max_s / DT), len(x) // min_repeats)
    if hi <= lo:
        return None
    k = lo + int(np.argmax(ac[lo:hi]))
    if ac[k] < min_corr or (2 * k < len(ac) and ac[2 * k] < 0.8 * min_corr):
        return None
    return float(k * DT)


def thunder_like(bs, min_n=4):
    """Enough separate bursts, mostly rumble-shaped (decay longer than rise), to try a match."""
    good = [b for b in bs if b['decay'] >= b['rise']]
    return len(good) >= min_n, good


# ------------------------------------------------------------------ modelled
_KERNEL = None


def _kernel():
    """Rumble shape: fast rise, exponential decay (~4 s), at 0.5 s resolution."""
    global _KERNEL
    if _KERNEL is None:
        t = np.arange(0, 20, DT)
        k = (1 - np.exp(-t / 0.6)) * np.exp(-t / 4.0)
        _KERNEL = k / k.max()
    return _KERNEL


def cluster_weights(fl, r_km=10.0, dt_s=600.0):
    """1/sqrt(neighbours within r_km and dt_s): flashes in a dense cluster count less."""
    n = len(fl)
    if n == 0:
        return np.zeros(0)
    lat, lon, t = fl[:, 1], fl[:, 2], fl[:, 0]
    w = np.ones(n)
    kx = 111.2 * np.cos(np.radians(np.median(lat)))
    o = np.argsort(t); j0 = 0
    for ii in range(n):
        i = o[ii]
        while t[o[j0]] < t[i] - dt_s:
            j0 += 1
        j1 = np.searchsorted(t[o], t[i] + dt_s, side='right')
        jj = o[j0:j1]
        d = np.hypot((lat[jj] - lat[i]) * 111.2, (lon[jj] - lon[i]) * kx)
        w[i] = 1.0 / np.sqrt(max(1, (d < r_km).sum()))
    return w


def model(fl, w, lat, lon, t_lo, n):
    """Modelled envelope at (lat, lon) for times t_lo + k*DT, k < n."""
    kx = 111200.0 * np.cos(np.radians(lat))
    r = np.hypot((fl[:, 1] - lat) * 111200.0, (fl[:, 2] - lon) * kx)
    m = r < HEAR_M
    if m.sum() == 0:
        return None, 0
    s = np.sqrt(r[m] ** 2 + SRC_H ** 2)
    k = np.round((fl[m, 0] + s / C - t_lo) / DT).astype(int)
    ok = (k >= 0) & (k < n)
    if ok.sum() == 0:
        return None, 0
    a = w[m][ok] / np.maximum(s[ok], 3000.0)                   # amplitude ~ 1/distance, capped
    y = np.bincount(k[ok], weights=a, minlength=n)[:n]
    y = np.convolve(y, _kernel())[:n]
    return gaussian_filter1d(y, SMOOTH_S / DT), int(ok.sum())


def match(e, fl, w, lat, lon, start_lo, start_hi):
    """Best cosine similarity of the observed envelope e against the model at (lat, lon) over
    recording starts in [start_lo, start_hi]. Returns (score, start_epoch, n_flashes)."""
    e = gaussian_filter1d(e, SMOOTH_S / DT)
    N = len(e)
    n = int((start_hi - start_lo) / DT) + N + 1
    y, nf = model(fl, w, lat, lon, start_lo, n)
    if y is None or nf < 3:
        return 0.0, None, nf
    # Pearson correlation in every window: remove the window mean from both curves, so a steady
    # distant rumble (always loud) scores zero instead of matching any noise floor.
    ec = e - e.mean()
    num = fftconvolve(y, ec[::-1], mode='valid')             # sum_k ec[k] * y[tau + k]
    c1 = np.concatenate([[0.0], np.cumsum(y)])
    c2 = np.concatenate([[0.0], np.cumsum(y * y)])
    s1 = c1[N:] - c1[:-N]; s2 = c2[N:] - c2[:-N]
    var = np.clip(s2 - s1 * s1 / N, 0, None)
    wn = np.sqrt(var)
    ok = wn > 0.02 * (wn.max() + 1e-12)                      # windows with (almost) no modelled thunder are not matches
    sc = np.where(ok, num / (wn * np.linalg.norm(ec) + 1e-12), 0.0)
    j = int(np.argmax(sc))
    return float(sc[j]), float(start_lo + j * DT), nf


def search(e, fl, box, start_lo, start_hi, step_km=10.0, log=print):
    """Coarse grid over box (only where flashes were within earshot), then a 2 km refinement
    around the best places. Returns ranked candidates and the coarse score grid."""
    dur = len(e) * DT
    m = (fl[:, 0] >= start_lo - 120) & (fl[:, 0] <= start_hi + dur)
    fl = fl[m]
    if len(fl) < 3:
        return [], None
    w = cluster_weights(fl)
    s, n, wst, est = box
    lat0 = (s + n) / 2
    dl = step_km / 111.2; dw = dl / np.cos(np.radians(lat0))
    la = np.arange(s, n, dl); lo = np.arange(wst, est, dw)
    # keep grid cells with flashes within earshot
    near = np.zeros((len(la), len(lo)), bool)
    rr = int(np.ceil(HEAR_M / 1000 / step_km))
    iy = np.clip(((fl[:, 1] - s) / dl).astype(int), 0, len(la) - 1)
    ix = np.clip(((fl[:, 2] - wst) / dw).astype(int), 0, len(lo) - 1)
    for a in range(-rr, rr + 1):
        for b in range(-rr, rr + 1):
            near[np.clip(iy + a, 0, len(la) - 1), np.clip(ix + b, 0, len(lo) - 1)] = True
    pts = [(la[i], lo[j]) for i, j in zip(*np.where(near))]
    log(f'  thunder: {len(fl):,} flashes in the time window, {len(pts):,} places within earshot')
    res = []
    for p in pts:
        sc, st, nf = match(e, fl, w, p[0], p[1], start_lo, start_hi)
        if st is not None:
            res.append(dict(lat=float(p[0]), lon=float(p[1]), score=sc, start=st, n=nf))
    res.sort(key=lambda r: -r['score'])
    coarse = list(res)
    # refine around the 3 best distinct places
    fine = []
    seen = []
    for r in res:
        if any(np.hypot((r['lat'] - q[0]) * 111.2, (r['lon'] - q[1]) * 111.2 * np.cos(np.radians(r['lat']))) < 30 for q in seen):
            continue
        seen.append((r['lat'], r['lon']))
        if len(seen) > 3:
            break
        for a in np.arange(-12, 12.1, 2.0):
            for b in np.arange(-12, 12.1, 2.0):
                la2 = r['lat'] + a / 111.2; lo2 = r['lon'] + b / (111.2 * np.cos(np.radians(r['lat'])))
                sc, st, nf = match(e, fl, w, la2, lo2, start_lo, start_hi)
                if st is not None:
                    fine.append(dict(lat=float(la2), lon=float(lo2), score=sc, start=st, n=nf))
    fine.sort(key=lambda r: -r['score'])
    return fine or res, coarse


def summarize(cands, coarse):
    """Region and start window for the aircraft search, plus a confidence read-out."""
    if not cands:
        return None
    b = cands[0]
    near = [c for c in cands if c['score'] >= 0.92 * b['score']]
    lats = [c['lat'] for c in near]; lons = [c['lon'] for c in near]
    pad = 15.0 / 111.2
    region = dict(south=min(lats) - pad, north=max(lats) + pad,
                  west=min(lons) - pad / np.cos(np.radians(b['lat'])), east=max(lons) + pad / np.cos(np.radians(b['lat'])))
    others = [c['score'] for c in coarse if np.hypot((c['lat'] - b['lat']) * 111.2,
                                                    (c['lon'] - b['lon']) * 111.2 * np.cos(np.radians(b['lat']))) > 50]
    runner = max(others) if others else 0.0
    sc = np.array([c['score'] for c in coarse]) if coarse else np.array([b['score']])
    z = (b['score'] - np.median(sc)) / (1.4826 * np.median(np.abs(sc - np.median(sc))) + 1e-6)
    confident = b['score'] >= 0.5 and b['score'] - runner >= 0.08 and z >= 4
    return dict(lat=b['lat'], lon=b['lon'], score=b['score'], start=b['start'], n_flashes=b['n'],
                runner_up=runner, z=float(z), confident=bool(confident), region=region,
                start_window=[b['start'] - 90, b['start'] + 90])
