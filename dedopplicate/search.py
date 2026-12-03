"""Doppler physics, corroboration checks and the verdict (the search itself is in engine.py).

Audio time a (seconds into the recording) maps to UTC as  utc = base + a, where
base = (modelled heard-CPA of event A in UTC) - A.t0 + dt.  Event B is locked to the
same base, so a wrong flight-geometry offset counts against a candidate.
"""
from __future__ import annotations


import numpy as np

C0 = 343.0
_G = {}        # state shared with forked worker processes


# ------------------------------------------------------------------ physics
def model(f, obs_xy, t_obs, atm):
    """Frequency ratio g(t) = f/f0 heard at t_obs (UTC s) from flight segment f.
    Retarded (emission) time, mean-path sound speed, Doppler on ground velocity."""
    t, X = f['t'], f['X']
    if 'V' not in f:
        f['V'] = np.gradient(X, t, axis=0)
    V = f['V']
    o = np.array([obs_xy[0], obs_xy[1], 0.0])
    hm = float(np.interp(np.median(t_obs), t, X[:, 2]))
    c = atm.c_path(float(np.median(t_obs)), hm) if atm is not None else C0
    te = np.asarray(t_obs, float).copy()
    for _ in range(6):
        P = np.c_[[np.interp(te, t, X[:, j]) for j in range(3)]].T
        te = t_obs - np.linalg.norm(P - o, axis=1) / c
    P = np.c_[[np.interp(te, t, X[:, j]) for j in range(3)]].T
    Vv = np.c_[[np.interp(te, t, V[:, j]) for j in range(3)]].T
    los = P - o
    los /= np.linalg.norm(los, axis=1, keepdims=True)
    g = c / (c + (Vv * los).sum(1))
    g[(te < t[0]) | (te > t[-1])] = np.nan
    return g


def event_rms(f, xy, base, ev, atm):
    """rms mismatch between the tracked curve and the model, with f0 solved in closed form."""
    g = model(f, xy, base + ev['t'], atm)
    if np.isnan(g).any():
        return None
    f0 = float((ev['f'] * g).sum() / (g * g).sum())
    return float(np.sqrt(np.mean((f0 * g - ev['f']) ** 2))), f0


def pair_cost(xy, fa, fb, base, evA, evB, atm):
    a = event_rms(fa, xy, base, evA, atm)
    if a is None:
        return None
    b = event_rms(fb, xy, base, evB, atm)
    if b is None:
        return None
    return float(np.hypot(a[0], b[0])), a, b


# ------------------------------------------------------------------ corroboration
def _scan(f, t, S, tt, g, F0=np.arange(40, 300, 0.5)):
    """Max over f0 of the mean whitened brightness along f0 * g(t)."""
    hop = t[1] - t[0]; df = f[1] - f[0]
    ti = np.round((tt - t[0]) / hop).astype(int); ok = (ti >= 0) & (ti < len(t))
    if ok.sum() < 60:
        return None
    ti = ti[ok]; g = g[ok]
    fi = np.round((F0[:, None] * g[None, :] - f[0]) / df).astype(int)
    m = (fi > 1) & (fi < len(f) - 2)
    v = np.where(m, np.maximum.reduce([S[np.clip(fi + k, 0, len(f) - 1), ti[None, :]] for k in (-1, 0, 1)]), 0).mean(1)
    j = int(v.argmax())
    return float(v[j]), float(F0[j])


def corroborate(cand, fl, spec, atm, engine_class, duration, dmax=9000.0, span=70.0):
    """At a candidate's location and clock, which other non-jet aircraft line up with a curve
    in the recording? z-score of curve brightness against time-shifted nulls."""
    f, t, S = spec
    S = np.clip(S, 0, 15)
    base = cand['base']; xy = np.array([cand['x'], cand['y']]); res = []
    for fid, fd in fl.items():
        if fid in (cand['fa'], cand['fb']) or engine_class(fd['type']) == 'J':
            continue
        m = (fd['t'] >= base + span) & (fd['t'] <= base + duration - span)
        if m.sum() < 5:
            continue
        X = fd['X'][m]; dd = np.sqrt(((X[:, :2] - xy) ** 2).sum(1) + X[:, 2] ** 2); j = int(dd.argmin())
        if not (dd[j] < dmax and 0 < j < len(dd) - 1):
            continue
        tc = fd['t'][m][j] + dd[j] / 340 - base
        tt = np.arange(tc - span, tc + span, 0.5); g = model(fd, xy, base + tt, atm)
        if np.isnan(g).any() or g.max() / g.min() < 1.08:
            continue
        s = _scan(f, t, S, tt, g)
        if s is None:
            continue
        nul = [_scan(f, t, S, tt + sh, g) for sh in (-900, -700, -500, -300, -150, 150, 300, 500, 700, 900)]
        nul = np.array([n[0] for n in nul if n])
        if len(nul) < 4:
            continue
        z = (s[0] - nul.mean()) / (nul.std() + 1e-6)
        res.append(dict(z=float(z), icao=fd['icao'], type=fd['type'], slant_m=int(dd[j]),
                        audio_t=float(tc), f0=round(s[1], 1)))
    return sorted(res, key=lambda r: -r['z'])


def trimmed_rms(f, xy, base, ev, atm, trim=0.15):
    """Like event_rms but ignores the worst 15% of points (auto tracks can clip a crossing tone)."""
    g = model(f, xy, base + ev['t'], atm)
    if np.isnan(g).any():
        return None
    f0 = float(np.median(ev['f'] / g))
    for _ in range(2):
        r2 = (f0 * g - ev['f']) ** 2
        k = np.argsort(r2)[:max(5, int(np.ceil(len(g) * (1 - trim))))]
        f0 = float((ev['f'][k] * g[k]).sum() / (g[k] * g[k]).sum())
    r2 = np.sort((f0 * g - ev['f']) ** 2)[:max(5, int(np.ceil(len(g) * (1 - trim))))]
    return float(np.sqrt(r2.mean())), f0


def explain_tracks(cand, fl, extra, atm, engine_class, max_rms=1.0, shift=10.0):
    """For each unused detected curve: is there a non-jet aircraft in the feed whose flyover,
    heard from this candidate place at this candidate clock, reproduces the curve?"""
    xy = np.array([cand['x'], cand['y']]); out = []
    for ev in extra:
        tc = cand['base'] + ev['t0']; best = None
        for fid, fd in fl.items():
            if fid in (cand['fa'], cand['fb']) or engine_class(fd['type']) == 'J':
                continue
            if fd['t'][0] > tc + 60 or fd['t'][-1] < tc - 120:
                continue
            m = (fd['t'] > tc - 120) & (fd['t'] < tc + 60)
            X = fd['X'][m]
            if not len(X) or np.sqrt(((X[:, :2] - xy) ** 2).sum(1) + X[:, 2] ** 2).min() > 15000:
                continue
            for dt in np.arange(-shift, shift + 0.1, 1.0):
                r = trimmed_rms(fd, xy, cand['base'] + dt, ev, atm)
                if r and (best is None or r[0] < best['rms']):
                    best = dict(track=ev['id'], rms=r[0], icao=fd['icao'], type=fd['type'], dt=float(dt))
        if best and best['rms'] <= max_rms:
            out.append(best)
    return out


BAND = 1.10   # calibrated on 2 runs: true place +2% of best fit (8 Sept); chance match +14% (7 Sept)


def rerank(top):
    """Fits within 10% of the best are not distinguishable by fit alone: among them, prefer the
    place where more of the unused curves are explained by real aircraft, then the better fit."""
    if not top:
        return top
    r0 = min(c['rms'] for c in top)
    return sorted(top, key=lambda c: (0 if c["rms"] <= BAND * r0 else 1,
                                      -len(c.get('explained', [])), c['rms']))


# ------------------------------------------------------------------ verdict
def verdict(top, n_days):
    """Deterministic verdict from re-ranked distinct candidates carrying 'explained' and 'corr'."""
    if not top:
        return 'no_match', ['No flight pair in the search area matched both curves.']
    lead = top[0]; others = top[1:]
    r1 = lead['rms']; rmin_other = min((c['rms'] for c in others), default=None)
    margin = (rmin_other - r1) / r1 if rmin_other else 1.0
    n1 = len(lead.get('explained', [])); nrest = max((len(c.get('explained', [])) for c in others), default=0)
    z1 = max([c['z'] for c in lead.get('corr', [])] or [0.0])
    why = [f'Fit of the two curves here: {r1:.2f} Hz rms; best other place: '
           + (f'{rmin_other:.2f} Hz ({margin * 100:+.0f}%).' if rmin_other else 'none.')]
    if n1:
        why.append('Other curves in the recording explained by aircraft in the feed from this place: '
                   + '; '.join(f"{e['track']} by {e['icao']} ({e['type']}, {e['rms']:.2f} Hz)" for e in lead['explained'])
                   + f'. Best other place explains {nrest}.')
    else:
        why.append(f'No other curve in the recording is explained from this place (best other place: {nrest}).')
    why.append(f'Brightness check along other aircraft: best z = {z1:.1f}.')
    need = 1 if n_days <= 3 else 2                  # more days -> more look-alikes -> stricter
    if r1 > 1.5:
        return 'no_match', why + ['No candidate reproduces the curves within 1.5 Hz.']
    if r1 < 1.0 and ((n1 >= need + 1 and nrest == 0) or (n1 >= need and nrest == 0 and margin >= 0.1)
                     or (margin >= 0.25 and n1 >= nrest)):
        return 'strong', why
    # Plausible needs a third curve that agrees (a better pair fit alone is easy to get by chance
    # across the whole US) and must not be clearly beaten on the main fit (10% is within noise:
    # the right place in the Long Island clip fits 5% worse than the best look-alike US-wide).
    if r1 < 1.2 and n1 >= 1 and margin >= -0.10 and (n1 > nrest or margin >= 0.1):
        return 'plausible', why
    return 'inconclusive', why + ['Several places explain the curves about equally well.']
