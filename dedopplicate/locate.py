"""Deterministic stages of the locate workflow. Large artifacts live in cases/<id>/locate/."""
from __future__ import annotations

import calendar
import datetime as dt
import json
import pickle
import time

import numpy as np

from . import data as D
from . import engine as E
from . import search as Se
from .cases import case_dir, estimate_cost, fetch_box, load_spec, search_box, start_window
from .contracts import Candidate, FittedTrack, LocateRequest
from .geo import Frame

WX_BLOCK = 6.0              # one weather profile per 6-degree block
_STORES: dict = {}          # (day, cache box) -> FlightStore, reused by the search, check and render stages


def out_dir(case_id):
    p = case_dir(case_id) / 'locate'
    p.mkdir(parents=True, exist_ok=True)
    return p


def log_to(case_id):
    p = out_dir(case_id) / 'progress.log'

    def log(msg):
        with open(p, 'a') as fh:
            fh.write(time.strftime('%H:%M:%S ') + msg + '\n')
    return log


def as_event(tr: FittedTrack, every=4):
    return dict(id=tr.track_id, t=np.array(tr.t)[::every], f=np.array(tr.f)[::every],
                t0=tr.t0, v=tr.speed_ms, d=tr.slant_m)


def plan(req: LocateRequest) -> dict:
    h = req.hints
    cost = estimate_cost(h, req.budget)
    if cost is None:
        return dict(refused=True, reason='A date or date range is required.')
    if cost.over_budget:
        return dict(refused=True, reason=f'Search too large: {cost.reason}.', cost=cost.model_dump())
    if len(req.events) < 2 and not req.thunder:
        return dict(refused=True, reason='Two confirmed aircraft passes, or usable thunder, are required.')
    box = list(search_box(h))
    step = 800.0 if cost.area_km2 > 5000 else 400.0
    return dict(refused=False, days=cost.days, box=box, fetch_box=list(fetch_box(h)),
                center=[(box[0] + box[1]) / 2, (box[2] + box[3]) / 2], step=step,
                start_window=list(start_window(h)), timezone=h.timezone or 'UTC', cost=cost.model_dump())


def _store(p, day):
    key = (day, tuple(p['fetch_box']))
    if key not in _STORES:
        _STORES.clear()                      # keep one day in memory
        _STORES[key] = E.FlightStore(D.fetch_traces(day, key[1], log=lambda m: None), D.engine_class)
    return _STORES[key]


def fetch_flights(case_id, p):
    if p['refused']:
        return {}
    log = log_to(case_id); out = {}
    for day in p['days']:
        tr = D.fetch_traces(day, tuple(p['fetch_box']), log=log)
        out[day] = len(tr)
    return out


def _blocks(box):
    s, n, w, e = box
    return [(float(a + WX_BLOCK / 2), float(b + WX_BLOCK / 2))
            for a in np.arange(np.floor(s / WX_BLOCK) * WX_BLOCK, n, WX_BLOCK)
            for b in np.arange(np.floor(w / WX_BLOCK) * WX_BLOCK, e, WX_BLOCK)]


def _block_of(lat, lon):
    return (float(np.floor(lat / WX_BLOCK) * WX_BLOCK + WX_BLOCK / 2),
            float(np.floor(lon / WX_BLOCK) * WX_BLOCK + WX_BLOCK / 2))


def fetch_weather(case_id, p):
    """Open-Meteo temperature profiles, one per 6-degree block (cached); missing ones fall back to 343 m/s."""
    if p['refused']:
        return {}
    out = {}
    for day in p['days']:
        ok = 0
        for la, lo in _blocks(p['box']):
            try:
                D.fetch_weather(day, la, lo); ok += 1
            except Exception:
                pass
        out[day] = f'{ok} of {len(_blocks(p["box"]))} profiles'
    return out


def _atmos(day, lat, lon, cache={}):
    k = (day,) + _block_of(lat, lon)
    if k not in cache:
        try:
            cache[k] = D.Atmos(D.fetch_weather(day, k[1], k[2]))
        except Exception:
            cache[k] = None
    return cache[k]


def thunder_prepass(case_id, req: LocateRequest, p):
    """Match the recording's thunder against GOES lightning (see thunder.py). Returns a summary
    (best place, score, region, start window, confident) or None when there is no usable thunder."""
    if p['refused'] or not req.thunder:
        return None
    from . import lightning as LG
    from . import thunder as TH
    ep = case_dir(case_id) / 'thunder_env.npy'
    if not ep.exists():
        return None
    log = log_to(case_id)
    e = np.load(ep).astype(float)
    best, allc = None, []
    for day in p['days']:
        fl = LG.flashes(day, tuple(p['fetch_box']), log=log)
        log(f'{day}: matching thunder against {len(fl):,} lightning flashes')
        cands, coarse = TH.search(e, fl, tuple(p['box']), p['start_window'][0], p['start_window'][1], log=log)
        s = TH.summarize(cands, coarse)
        if s and (best is None or s['score'] > best['score']):
            best = dict(s, day=day)
            allc = coarse
    if best:
        np.save(out_dir(case_id) / 'thunder_scores.npy',
                np.array([[c['lat'], c['lon'], c['score']] for c in allc], float))
        log(f"thunder: best {best['lat']:.3f},{best['lon']:.3f} score {best['score']:.2f} "
            f"(runner-up {best['runner_up']:.2f}), {'confident' if best['confident'] else 'not confident'}")
    return best


def search(case_id, req: LocateRequest, p, th=None, procs=10):
    if p['refused'] or len(req.events) < 2:
        return dict(n=0)
    log = log_to(case_id)
    if th and th.get('confident'):
        r = th['region']; b = p['box']
        p = dict(p, box=[max(b[0], r['south']), min(b[1], r['north']), max(b[2], r['west']), min(b[3], r['east'])],
                 start_window=th['start_window'], days=[th['day']])
        log(f"thunder narrowed the aircraft search to {p['box']} and a 3-minute start window")
    evA, evB = as_event(req.events[0]), as_event(req.events[1])
    track_t0s = []
    rp = case_dir(case_id) / 'tracks.json'
    if rp.exists():
        track_t0s = [t['t0'] for t in json.loads(rp.read_text())['tracks']]
    track_t0s += [e.t0 for e in req.events]
    allc = []
    for day in p['days']:
        log(f'{day}: searching {p["box"]}')
        st = _store(p, day)
        tl = E.tiles(p['box'])
        atms = {ti: _atmos(day, (tb[0] + tb[1]) / 2, (tb[2] + tb[3]) / 2) for ti, tb in enumerate(tl)}
        day0 = calendar.timegm(time.strptime(day, '%Y-%m-%d'))
        res = E.search(st, p['box'], evA, evB, atms, day0, start_window=p['start_window'],
                       track_t0s=sorted(set(track_t0s)), step=p['step'], procs=procs, log=log)
        for r in res:
            r['day'] = day
        allc += res
    allc.sort(key=lambda r: r['rms'])
    pickle.dump(dict(cands=allc[:20000], plan=p), open(out_dir(case_id) / 'candidates.pkl', 'wb'))
    log(f'search done: {len(allc)} refined pairs')
    return dict(n=len(allc), best_rms=allc[0]['rms'] if allc else None)


def extra_tracks(case_id, req: LocateRequest):
    """Detected curves not used for the search that may still be aircraft: the request's extras,
    plus tracks the reviewer labelled aircraft_pass or unsure."""
    used = {e.track_id for e in req.events[:2]}
    out = {e.track_id: e for e in req.events[2:]}
    rp = case_dir(case_id) / 'review.json'
    if rp.exists():
        rv = json.loads(rp.read_text())
        lab = {p['track_id']: p['label'] for p in rv['review']['proposals']}
        for t in rv['tracks']['tracks']:
            if t['track_id'] not in used and lab.get(t['track_id']) in ('aircraft_pass', 'unsure'):
                out.setdefault(t['track_id'], FittedTrack(**t))
    return [dict(id=t.track_id, t=np.array(t.t)[::2], f=np.array(t.f)[::2], t0=t.t0) for t in out.values()]


def _local_context(p, c, duration, radius=30000.0):
    """Frame centred on a candidate, the flights near it around the recording, and its weather."""
    from . import dem
    fr = Frame(c['lat'], c['lon'])
    ear = float(dem.elevation(c['lat'], c['lon'])[0]) + E.MIC          # heights relative to the listener
    fl = _store(p, c['day']).near(c['lat'], c['lon'], radius, fr, c['base'] - 900, c['base'] + duration + 900, ear)
    c['x'] = c['y'] = 0.0
    return fr, fl, _atmos(c['day'], c['lat'], c['lon'])


def distinct(cands, sep_m=2000.0, k=12):
    """Best candidate per place (closer than sep_m on the same day merge)."""
    out = []
    for c in cands:
        if all(c['day'] != o['day'] or
               np.hypot((c['lat'] - o['lat']) * 111200, (c['lon'] - o['lon']) * 111200 * np.cos(np.radians(c['lat'])))
               > sep_m for o in out):
            out.append(c)
        if len(out) >= k:
            break
    return out


def corroborate(case_id, req: LocateRequest, p, k=12):
    if p['refused']:
        return []
    log = log_to(case_id)
    d = pickle.load(open(out_dir(case_id) / 'candidates.pkl', 'rb'))
    top = distinct(d['cands'], k=k)
    spec = load_spec(case_id); duration = float(spec[1][-1])
    extra = extra_tracks(case_id, req)
    log(f'checking {len(top)} places against {len(extra)} unused curves')
    for c in top:
        fr, fl, atm = _local_context(p, c, duration)
        c['explained'] = Se.explain_tracks(c, fl, extra, atm, D.engine_class)
        c['corr'] = Se.corroborate(c, fl, spec, atm, D.engine_class, duration)[:5]
    top = Se.rerank(top)
    pickle.dump(top, open(out_dir(case_id) / 'top.pkl', 'wb'))
    return top


def to_candidates(top) -> list[Candidate]:
    out = []
    for i, c in enumerate(top):
        out.append(Candidate(rank=i + 1, lat=c['lat'], lon=c['lon'], day=c['day'], fit_rms_hz=c['rms'],
                             rms_a=c['rmsA'], rms_b=c['rmsB'],
                             start_utc=dt.datetime.fromtimestamp(c['base'], dt.timezone.utc).isoformat(),
                             aircraft_a=f"{c['fa'].split('_')[0]} ({c['typeA']})",
                             aircraft_b=f"{c['fb'].split('_')[0]} ({c['typeB']})",
                             corroboration_z=max([x['z'] for x in c.get('corr', [])] or [0.0]),
                             explained=c.get('explained', []),
                             corroborating=[x for x in c.get('corr', []) if x['z'] >= 4]))
    return out


# ------------------------------------------------------------------ evidence
def _heat_cell(args):
    x, y = args
    g = Se._G
    best = None
    for dtt in np.arange(-6, 6.01, 1.5):
        r = Se.pair_cost((x, y), g['fa'], g['fb'], g['base'] + dtt, g['evA'], g['evB'], g['atm'])
        if r and (best is None or r[0] < best):
            best = r[0]
    return best if best is not None else np.nan


def render(case_id, req: LocateRequest, p, top, half=4000.0, step=100.0, procs=10):
    """Heatmap around the best candidate, flight tracks GeoJSON, and a curve overlay image."""
    if p['refused'] or not top:
        return {}
    import multiprocessing as mp
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    od = out_dir(case_id)
    c = dict(top[0])
    f, t, S = load_spec(case_id)
    fr, fl, atm = _local_context(p, c, float(t[-1]))
    evA, evB = as_event(req.events[0], 2), as_event(req.events[1], 2)
    Se._G.update(fa=fl[c['fa']], fb=fl[c['fb']], base=c['base'], evA=evA, evB=evB, atm=atm)
    xs = np.arange(-half, half + 1, step); ys = np.arange(-half, half + 1, step)
    cells = [(x, y) for y in ys for x in xs]
    with mp.get_context('fork').Pool(procs) as pool:
        H = np.array(pool.map(_heat_cell, cells, chunksize=64), float).reshape(len(ys), len(xs))
    rmin = np.nanmin(H)
    score = np.clip((2 * rmin - H) / rmin, 0, 1)          # 1 at best, 0 at twice the best rms
    rgba = plt.get_cmap('inferno')(score)
    rgba[..., 3] = np.where(np.isnan(H), 0, 0.15 + 0.75 * score) * (score > 0)
    plt.imsave(od / 'heatmap.png', rgba[::-1])
    la0, lo0 = fr.lla(xs[0] - step / 2, ys[0] - step / 2); la1, lo1 = fr.lla(xs[-1] + step / 2, ys[-1] + step / 2)
    heat = dict(url='locate/heatmap.png', west=float(lo0), south=float(la0), east=float(lo1), north=float(la1),
                within_20pct_m=float(np.sqrt((H <= 1.2 * rmin).sum()) * step / 2),
                within_2x_m=float(np.sqrt((H <= 2 * rmin).sum()) * step / 2))
    feats = []
    for fid, ev, role in ((c['fa'], evA, 'A'), (c['fb'], evB, 'B')):
        g = fl[fid]; tc = c['base'] + ev['t0']
        m = (g['t'] > tc - 900) & (g['t'] < tc + 900)
        la, lo = fr.lla(g['X'][m, 0], g['X'][m, 1])
        feats.append(dict(type='Feature', properties=dict(role=role, icao=g['icao'], type=g['type'], reg=g['reg']),
                          geometry=dict(type='LineString', coordinates=[[float(a), float(b)] for a, b in zip(lo[::5], la[::5])])))
    for cc in top[:10]:
        feats.append(dict(type='Feature', properties=dict(role='candidate', rms=cc['rms']),
                          geometry=dict(type='Point', coordinates=[cc['lon'], cc['lat']])))
    (od / 'tracks.geojson').write_text(json.dumps(dict(type='FeatureCollection', features=feats)))
    fig, ax = plt.subplots(1, 2, figsize=(14, 4.5))
    for a, ev, fid, rf in ((ax[0], evA, c['fa'], c['f0A']), (ax[1], evB, c['fb'], c['f0B'])):
        lo_t, hi_t = ev['t'][0] - 30, ev['t'][-1] + 30
        m = (t >= lo_t) & (t <= hi_t)
        fm = (f >= ev['f'].min() - 25) & (f <= ev['f'].max() + 25)
        a.pcolormesh(t[m], f[fm], S[np.ix_(fm, m)], vmin=0, vmax=12, cmap='magma', shading='auto')
        tt = np.arange(lo_t, hi_t, 1.0)
        g = Se.model(fl[fid], (0.0, 0.0), c['base'] + tt, atm)
        a.plot(tt, rf * g, color='#4dd4ff', lw=1.5, label='model from flight data')
        a.plot(ev['t'], ev['f'], '.', color='#ffffff', ms=2, label='tracked curve')
        a.set_title(f"{ev['id']}: {fid.split('_')[0]} ({fl[fid]['type']})"); a.set_xlabel('audio time (s)'); a.set_ylabel('Hz')
        a.legend(loc='upper right', fontsize=8)
    plt.tight_layout(); plt.savefig(od / 'curves.png', dpi=90); plt.close('all')
    return dict(heatmap=heat, tracks_geojson='locate/tracks.geojson', curves_png='locate/curves.png')
