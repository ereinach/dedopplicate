"""Find aircraft Doppler passes in a whitened spectrogram, track them, and fit an ideal pass.

A pass is a descending frequency ridge: f(t) = f0 * c / (c + v^2 (t - t0) / sqrt(d^2 + v^2 (t - t0)^2)).
Steady tones (flat ridges) are reported separately because they capture trackers.
"""
from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter, maximum_filter1d
from scipy.optimize import least_squares

C = 343.0


def ideal(p, tt, c=C):
    t0, v, d, f0 = p
    return f0 * c / (c + v * v * (tt - t0) / np.sqrt(d * d + (v * (tt - t0)) ** 2))


def fit_pass(tt, ff, c=C):
    """Least-squares ideal-pass fit. Returns dict(t0, v, d, f0, rms) or None."""
    tt = np.asarray(tt, float); ff = np.asarray(ff, float)
    if len(tt) < 20:
        return None
    best = None
    tm = tt[np.argmin(np.abs(ff - (ff.max() + ff.min()) / 2))]
    for v0 in (50, 80, 110, 140):
        for d0 in (300, 1000, 3000, 7000):
            try:
                r = least_squares(lambda p: ideal(p, tt, c) - ff, [tm, v0, d0, (ff.max() + ff.min()) / 2],
                                  loss='soft_l1', f_scale=0.5,
                                  bounds=([tt[0] - 90, 15, 30, 20], [tt[-1] + 90, 260, 25000, 400]))
            except ValueError:
                continue
            if best is None or r.cost < best.cost:
                best = r
    if best is None:
        return None
    p = best.x
    res = ideal(p, tt, c) - ff
    return dict(t0=float(p[0]), v=float(p[1]), d=float(p[2]), f0=float(p[3]),
                rms=float(np.sqrt(np.mean(res ** 2))))


def viterbi(f, t, S, t0, t1, fa, fb, flo, fhi, maxstep=None, anchor=5.0):
    """Best descending ridge between (t0, fa) and (t1, fb) inside [flo, fhi]."""
    if maxstep is None:     # steepest flyover descent ~2.9 Hz/s, in bins per frame (6 at 0.5 s / 0.24 Hz)
        maxstep = max(2, int(np.ceil(2.9 * (t[1] - t[0]) / (f[1] - f[0]))))
    m = (t >= t0) & (t <= t1)
    fm = (f >= flo) & (f <= fhi)
    P = np.clip(S[np.ix_(fm, m)], 0, 20).astype(float)
    ff = f[fm]; n = P.shape[1]; k = len(ff)
    if n < 2 or k < 2:
        return t[m], np.full(m.sum(), np.nan)
    cost = P[:, 0] - anchor * np.abs(ff - fa)
    back = np.zeros((k, n), int)
    idx = np.arange(k)
    for j in range(1, n):
        # previous bin must be >= current (descending), within maxstep bins
        win = np.full((k, maxstep + 1), -1e18)
        for s in range(maxstep + 1):
            src = idx + s
            ok = src < k
            win[ok, s] = cost[src[ok]]
        s = win.argmax(1)
        back[:, j] = idx + s
        cost = win[idx, s] + P[:, j]
    i = int(np.argmax(cost - 0.5 * np.abs(ff - fb)))
    path = [i]
    for j in range(n - 1, 0, -1):
        i = back[i, j]; path.append(i)
    return t[m], ff[path[::-1]]


def _peaks(S, thr, k_max=12):
    """Per-frame spectral peaks above thr (dB over median)."""
    loc = (S == maximum_filter1d(S, 5, axis=0)) & (S > thr)
    out = []
    for j in range(S.shape[1]):
        i = np.where(loc[:, j])[0]
        if len(i) > k_max:
            i = i[np.argsort(S[i, j])[-k_max:]]
        out.append(i)
    return out


def link(f, t, S, thr=4.0, gap_s=3.0, min_len=40.0):
    """Greedy frame-to-frame linking of spectral peaks into ridges (any slope >= small rise)."""
    hop = t[1] - t[0]
    gap = max(2, int(round(gap_s / hop)))
    Sm = gaussian_filter(np.clip(S, 0, 25), (1.0, 1.5))
    pk = _peaks(Sm, thr)
    df = f[1] - f[0]
    active, done = [], []
    for j, ii in enumerate(pk):
        fr = f[ii]; used = np.zeros(len(ii), bool)
        for tr in sorted(active, key=lambda r: -r['score']):
            slope = tr['slope']
            pred = tr['f'][-1] + slope * (j - tr['j'][-1])
            tol = 0.9 + 1.2 * hop * (j - tr['j'][-1])
            cand = np.where(~used & (np.abs(fr - pred) < tol) & (fr <= tr['f'][-1] + 2 * df))[0]
            if len(cand):
                c = cand[np.argmin(np.abs(fr[cand] - pred))]
                used[c] = True
                if len(tr['f']) >= 4:
                    s_new = (fr[c] - tr['f'][-4]) / (j - tr['j'][-4])
                    tr['slope'] = 0.6 * slope + 0.4 * min(s_new, 0.6 * hop)
                tr['f'].append(fr[c]); tr['j'].append(j); tr['v'].append(Sm[ii[c], j]); tr['score'] += Sm[ii[c], j]
        still = []
        for tr in active:
            (still if j - tr['j'][-1] <= gap else done).append(tr)
        active = still
        for c in np.where(~used)[0]:
            active.append(dict(f=[fr[c]], j=[j], v=[Sm[ii[c], j]], slope=0.0, score=Sm[ii[c], j]))
    done += active
    hop = t[1] - t[0]
    return [dict(t=t[np.array(r['j'])], f=np.array(r['f']), v=np.array(r['v']))
            for r in done if (r['j'][-1] - r['j'][0]) * hop >= min_len]


def _band_max(f, S, j0, fc, half_hz):
    df = f[1] - f[0]
    lo = np.clip(np.round((fc - half_hz - f[0]) / df).astype(int), 0, len(f) - 1)
    hi = np.clip(np.round((fc + half_hz - f[0]) / df).astype(int), 0, len(f) - 1)
    ff = np.empty(len(fc)); sv = np.empty(len(fc))
    for k in range(len(fc)):
        col = S[lo[k]:hi[k] + 1, j0 + k]
        if len(col) == 0:
            ff[k] = fc[k]; sv[k] = 0.0; continue
        i = int(np.argmax(col)); ff[k] = f[lo[k] + i]; sv[k] = col[i]
    return ff, sv


def contrast(f, t, S, fit, tt):
    """Per-frame brightness on the curve minus the median brightness of parallel curves
    offset by +-4..8 Hz. Pure noise gives ~0; a real ridge gives several dB."""
    j0 = np.searchsorted(t, tt[0])
    fc = ideal((fit['t0'], fit['v'], fit['d'], fit['f0']), tt)
    ff, on = _band_max(f, np.clip(S, 0, 25), j0, fc, 1.2)
    off = np.median([_band_max(f, np.clip(S, 0, 25), j0, fc + o, 1.2)[1]
                     for o in (-8, -6, -4, 4, 6, 8)], axis=0)
    return ff, on, on - off


def guided(f, t, S, fit, half=150.0, thr=2.0, ext=1.0, min_len=30.0):
    """Re-track along a fitted pass and keep the contiguous span around t0 where the
    curve stands out from its surroundings. Returns (tt, ff, contrast) or None."""
    tt_all = t[(t >= fit['t0'] - half) & (t <= fit['t0'] + half)]
    if len(tt_all) < 20:
        return None
    ff, on, sv = contrast(f, t, S, fit, tt_all)
    w = max(3, int(round(7.5 / (t[1] - t[0]))))
    sm = np.convolve(sv, np.ones(w) / w, mode='same')
    c = int(np.argmin(np.abs(tt_all - fit['t0'])))
    if sm[c] < thr:
        # centre may be faint; start from the strongest point within +-20 s
        w = np.where(np.abs(tt_all - fit['t0']) < 20)[0]
        c = int(w[np.argmax(sm[w])])
        if sm[c] < thr:
            return None
    a = c
    while a > 0 and sm[a - 1] >= ext:
        a -= 1
    b = c
    while b < len(sm) - 1 and sm[b + 1] >= ext:
        b += 1
    if tt_all[b] - tt_all[a] < min_len:
        return None
    return tt_all[a:b + 1], ff[a:b + 1], sv[a:b + 1]


def clean(g, fit, tones=(), floor=0.8, tone_hz=2.5):
    """Drop points that sit on a known steady tone or far from the fitted curve.
    Ends are trimmed until the residual is small again; isolated outliers are removed."""
    tt, ff, sv = g
    on_tone = np.zeros(len(tt), bool)
    for tn in tones:
        on_tone |= (tt >= tn['t_start']) & (tt <= tn['t_end']) & (np.abs(ff - tn['f']) < tone_hz)
    tt, ff, sv = tt[~on_tone], ff[~on_tone], sv[~on_tone]
    if len(tt) < 10:
        return tt, ff, sv
    res = np.abs(ideal((fit['t0'], fit['v'], fit['d'], fit['f0']), tt) - ff)
    lim = max(floor, 3 * 1.4826 * np.median(res))
    sm = np.convolve(res, np.ones(5) / 5, mode='same')
    a, b = 0, len(tt) - 1
    while a < b and sm[a] > lim:
        a += 1
    while b > a and sm[b] > lim:
        b -= 1
    keep = np.zeros(len(tt), bool); keep[a:b + 1] = True
    keep &= res <= 2 * lim
    return tt[keep], ff[keep], sv[keep]


def _seed(r, min_len=12.0):
    """Longest descending run of a linked ridge (drops flat tones that ran into it)."""
    tt, ff = r['t'], r['f']
    if len(tt) < 10:
        return None
    sl = np.gradient(np.convolve(ff, np.ones(7) / 7, mode='same'), tt)
    dn = sl < -0.04
    best, a = None, None
    for i, x in enumerate(np.r_[dn, False]):
        if x and a is None:
            a = i
        elif not x and a is not None:
            if best is None or tt[i - 1] - tt[a] > tt[best[1]] - tt[best[0]]:
                best = (a, i - 1)
            a = None
    if best is None or tt[best[1]] - tt[best[0]] < min_len:
        return None
    a, b = best
    pad = int(5 / max(tt[1] - tt[0], 1e-3))
    a = max(0, a - pad); b = min(len(tt) - 1, b + pad)
    return tt[a:b + 1], ff[a:b + 1]


def detect(f, t, S, min_drop=4.0, max_rms=1.2, min_contrast=3.0, min_d=150.0):
    """Whole-recording pass detection. Returns (passes, tones).
    passes: list of dict(t, f, strength, fit, harmonics, drop)
    tones: list of dict(t_start, t_end, f) for long flat ridges (interference)."""
    ridges = link(f, t, S)
    tones = [dict(t_start=float(r['t'][0]), t_end=float(r['t'][-1]), f=float(np.median(r['f'])))
             for r in ridges if abs(r['f'][0] - r['f'][-1]) < 1.5 and r['t'][-1] - r['t'][0] > 60]
    cands = []
    for r in ridges:
        if r['f'][0] - r['f'][-1] < min_drop:
            continue
        sd = _seed(r)
        if sd is None:
            continue
        fit = fit_pass(*sd)
        if fit is None:
            continue
        for _ in range(3):
            g = guided(f, t, S, fit)
            if g is None:
                fit = None; break
            nf = fit_pass(g[0], g[1])
            if nf is None:
                fit = None; break
            fit = nf
        if fit is None or g is None:
            continue
        tt, ff, sv = g
        drop = float(ff[:10].mean() - ff[-10:].mean())
        if fit['rms'] > max_rms or drop < min_drop or not (25 <= fit['v'] <= 250) or fit['d'] < min_d:
            continue
        if float(np.mean(sv)) < min_contrast:
            continue
        # the fitted CPA must sit inside the tracked span, or the shape is unconstrained
        if not (tt[0] + 5 <= fit['t0'] <= tt[-1] - 5):
            continue
        cands.append(dict(t=tt, f=ff, strength=sv, fit=fit, drop=drop,
                          score=float(np.clip(sv, 0, 20).mean() * np.sqrt(tt[-1] - tt[0]))))
    # merge duplicates (same curve found from several ridges)
    cands.sort(key=lambda c: -c['score'])
    keep = []
    for c in cands:
        dup = False
        for k in keep:
            if abs(c['fit']['t0'] - k['fit']['t0']) < 6 and abs(c['fit']['f0'] / k['fit']['f0'] - 1) < 0.02:
                dup = True; break
        if not dup:
            keep.append(c)
    # group harmonics: same t0 and speed, f0 at an integer ratio; keep the lowest as fundamental
    keep.sort(key=lambda c: c['fit']['f0'])
    out = []
    for c in keep:
        host = None
        for o in out:
            r = c['fit']['f0'] / o['fit']['f0']
            n = round(r)
            if n >= 2 and abs(r - n) < 0.04 * n and abs(c['fit']['t0'] - o['fit']['t0']) < 8 \
                    and abs(c['fit']['v'] / o['fit']['v'] - 1) < 0.2:
                host = o; break
        if host is not None:
            host['harmonics'].append(int(round(c['fit']['f0'] / host['fit']['f0'])))
            host['score'] += 0.5 * c['score']
        else:
            c['harmonics'] = []
            out.append(c)
    out.sort(key=lambda c: c['fit']['t0'])
    return out, tones


def harmonic_of(a, b, tol=0.025):
    """True when ridge b runs at an integer multiple (2..4) of ridge a over their overlap."""
    ta, fa = a['t'], a['f']; tb, fb = b['t'], b['f']
    lo, hi = max(ta[0], tb[0]), min(ta[-1], tb[-1])
    if hi - lo < 15:
        return 0
    tt = np.arange(lo, hi, 1.0)
    ra = np.interp(tt, ta, fa); rb = np.interp(tt, tb, fb)
    for n in (2, 3, 4):
        if np.median(np.abs(rb / ra - n)) < tol * n:
            return n
    return 0
