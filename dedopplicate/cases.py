"""Case folder layout and the deterministic pieces of the detect workflow:
track packaging, agent evidence, cost estimate, clear/ambiguous gate, manual re-tracking."""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo
import json
import os
from pathlib import Path

import numpy as np

from . import data as D
from . import tracks as T
from .contracts import (Budget, CostEstimate, FittedTrack, Hints, LocateRequest, PassProposal, ThunderBurst, ThunderClues, Tone,
                        TrackEvidence, TrackReview, TrackSet)
from .geo import box_area_km2

CASES_DIR = Path(os.environ.get('DEDOPPLICATE_CASES', D.HOME / 'cases'))

# gate thresholds (start strict: calibrated on one recording only)
CLEAR_CONFIDENCE = 0.8
CLEAR_MAX_RMS = 1.0
CLEAR_MIN_CONTRAST = 3.5
CLEAR_MIN_SPAN = 40.0


def case_dir(case_id: str) -> Path:
    if not case_id or '/' in case_id or case_id.startswith('.'):
        raise ValueError(f'bad case id {case_id!r}')
    return CASES_DIR / case_id


def load_spec(case_id: str):
    d = np.load(case_dir(case_id) / 'spec.npz')
    return d['f'], d['t'], d['S']


# ------------------------------------------------------------------ packaging
def _track_model(tid, tt, ff, sv, fit, harmonics=(), source='auto') -> FittedTrack:
    return FittedTrack(track_id=tid, source=source, t=[round(float(x), 2) for x in tt],
                       f=[round(float(x), 3) for x in ff], t_start=float(tt[0]), t_end=float(tt[-1]),
                       f_start=float(np.mean(ff[:6])), f_end=float(np.mean(ff[-6:])),
                       drop_hz=float(np.mean(ff[:6]) - np.mean(ff[-6:])), t0=fit['t0'], speed_ms=fit['v'],
                       slant_m=fit['d'], f0=fit['f0'], fit_rms_hz=fit['rms'],
                       contrast_db=float(np.mean(sv)), harmonics=list(harmonics))


def _annotate(tracks: list[FittedTrack], tones: list[Tone]):
    for a in tracks:
        a.overlaps = []; a.tone_crossings = []
        for b in tracks:
            if a is b:
                continue
            lo, hi = max(a.t_start, b.t_start), min(a.t_end, b.t_end)
            if hi - lo < 10:
                continue
            tt = np.arange(lo, hi, 0.5)
            close = np.abs(np.interp(tt, a.t, a.f) - np.interp(tt, b.t, b.f)) < 3.0
            if close.sum() * 0.5 >= 10:
                a.overlaps.append(b.track_id)
        for tn in tones:
            lo, hi = max(a.t_start, tn.t_start), min(a.t_end, tn.t_end)
            if hi - lo < 3:
                continue
            tt = np.arange(lo, hi, 0.5)
            if (np.abs(np.interp(tt, a.t, a.f) - tn.f) < 2.0).any():
                a.tone_crossings.append(round(tn.f, 1))
        a.tone_crossings = sorted(set(a.tone_crossings))


def detect_tracks(case_id: str) -> TrackSet:
    f, t, S = load_spec(case_id)
    passes, tones = T.detect(f, t, S)
    tl = [_track_model(f'T{k + 1}', p['t'], p['f'], p['strength'], p['fit'], p['harmonics'])
          for k, p in enumerate(passes)]
    tn = [Tone(**x) for x in tones]
    _annotate(tl, tn)
    ts = TrackSet(duration_s=float(t[-1]), tracks=tl, tones=tn)
    (case_dir(case_id) / 'tracks.json').write_text(ts.model_dump_json())
    return ts


def residual_pattern(tr: FittedTrack) -> str:
    tt = np.array(tr.t); ff = np.array(tr.f)
    r = T.ideal((tr.t0, tr.speed_ms, tr.slant_m, tr.f0), tt) - ff
    thirds = np.array_split(np.abs(r), 3)
    worst = int(np.argmax([x.mean() for x in thirds]))
    flat = np.mean(np.abs(np.diff(ff)) < 0.05)
    return (f'mean |residual| by thirds {", ".join(f"{x.mean():.2f}" for x in thirds)} Hz '
            f'(worst: {["start", "middle", "end"][worst]}); {flat * 100:.0f}% of steps are flat')


def evidence(ts: TrackSet) -> list[TrackEvidence]:
    keys = TrackEvidence.model_fields.keys()
    return [TrackEvidence(**{k: v for k, v in tr.model_dump().items() if k in keys},
                          residual_pattern=residual_pattern(tr)) for tr in ts.tracks]


# ------------------------------------------------------------------ hints and cost
def parse_day(s):
    return dt.date.fromisoformat(s[:10])


US_BOX = (24.0, 50.0, -125.5, -66.5)      # default search area: continental US


def _tz(h: Hints):
    try:
        return ZoneInfo(h.timezone or 'UTC')
    except Exception:
        return dt.timezone.utc


def _local(s: str, tz) -> dt.datetime:
    d = dt.datetime.fromisoformat(s.replace('Z', '+00:00'))
    return d.replace(tzinfo=tz) if d.tzinfo is None else d


def start_window(h: Hints):
    """(earliest, latest) possible recording start, UTC epoch seconds, from local dates and times."""
    tz = _tz(h); lo = hi = None
    if h.date_start or h.date_end:
        a = parse_day(h.date_start or h.date_end); b = parse_day(h.date_end or h.date_start)
        a, b = min(a, b), max(a, b)
        lo = dt.datetime.combine(a, dt.time(), tz).timestamp()
        hi = dt.datetime.combine(b + dt.timedelta(1), dt.time(), tz).timestamp()
    if h.start_utc_earliest:
        x = _local(h.start_utc_earliest, tz).timestamp(); lo = max(lo, x) if lo else x
    if h.start_utc_latest:
        x = _local(h.start_utc_latest, tz).timestamp(); hi = min(hi, x) if hi else x
    if lo is None and hi is None:
        return None
    return (lo if lo is not None else hi - 86400, hi if hi is not None else lo + 86400)


def search_days(h: Hints) -> list[str]:
    """UTC archive days that the possible recording start window touches."""
    w = start_window(h)
    if w is None:
        return []
    a = dt.datetime.fromtimestamp(w[0], dt.timezone.utc).date()
    b = dt.datetime.fromtimestamp(max(w[0], w[1] - 1), dt.timezone.utc).date()
    return [(a + dt.timedelta(n)).isoformat() for n in range((b - a).days + 1)]


def search_box(h: Hints):
    r = h.region
    return US_BOX if r is None else (r.south, r.north, r.west, r.east)


def fetch_box(h: Hints):
    """Download cut: the continental US when the area lies inside it (reusable by later cases)."""
    s, n, w, e = search_box(h)
    U = US_BOX
    return U if (s >= U[0] and n <= U[1] and w >= U[2] and e <= U[3]) else (s, n, w, e)


def estimate_cost(h: Hints, b: Budget) -> CostEstimate | None:
    days = search_days(h)
    if not days:
        return None
    box = search_box(h)
    area = float(box_area_km2(*box))
    cached = [d for d in days if D.cached_traces_exists(d, fetch_box(h))]
    dl = (len(days) - len(cached)) * D.DAY_BYTES
    # Measured on 10 cores, one day: 28,000 km2 around New York (dense traffic) 2.5 min with the
    # path-local engine. Elsewhere traffic is sparser; this scales with area and overestimates there.
    per_day_search = 1.0 + 1.5 * (area / 28000.0) ** 0.8
    minutes = dl / D.DOWNLOAD_BPS / 60 + len(days) * per_day_search
    why = []
    if len(days) > b.max_days:
        why.append(f'{len(days)} days is more than the {b.max_days}-day limit')
    if area > b.max_area_km2:
        why.append(f'{area:,.0f} km² is more than the {b.max_area_km2:,.0f} km² limit')
    if minutes > b.max_minutes:
        why.append(f'about {minutes:.0f} min is more than the {b.max_minutes:.0f} min limit')
    return CostEstimate(days=days, area_km2=area, minutes=round(minutes, 1), download_gb=round(dl / 1e9, 1),
                        cached_days=cached, over_budget=bool(why), reason='; '.join(why) or None)


# ------------------------------------------------------------------ gate
def quality(tr: FittedTrack) -> float:
    return tr.contrast_db * np.sqrt(max(tr.t_end - tr.t_start, 1.0))


def choose_events(tracks: list[FittedTrack], ids: list[str]) -> list[FittedTrack]:
    """Primary pair = the two best-quality tracks with distinct closest-approach times; extras after."""
    sel = sorted([t for t in tracks if t.track_id in ids], key=quality, reverse=True)
    if len(sel) < 2:
        return sel
    first = sel[0]
    second = next((t for t in sel[1:] if abs(t.t0 - first.t0) >= 60), None)
    if second is None:
        return sel
    rest = [t for t in sel if t is not first and t is not second]
    return [first, second] + rest


def detect_thunder(case_id: str) -> ThunderClues:
    """Thunder bursts in the 20-250 Hz loudness envelope; the envelope is saved for the locate pre-pass."""
    from scipy.io import wavfile
    from . import thunder as TH
    sr, x = wavfile.read(case_dir(case_id) / 'audio_2k.wav')
    e, rms, bg = TH.envelope(x, sr)
    np.save(case_dir(case_id) / 'thunder_env.npy', e.astype(np.float32))
    usable, good = TH.thunder_like(TH.bursts(e, rms, bg))
    loop = TH.loop_period(e)
    if loop:
        usable = False
        note = f'The audio repeats itself every {loop:.0f} s: a looped clip, not live sound.'
    else:
        note = ('Enough rumble-shaped bursts to match against lightning data.' if usable else
                f'{len(good)} rumble-shaped burst(s); at least 4 are needed to match against lightning data.')
    return ThunderClues(usable=usable, n_bursts=len(good), loop_period_s=loop,
                        bursts=[ThunderBurst(t=b['t'], db=b['db'], dur=b['dur']) for b in good][:200], note=note)


def gate(case_id: str, ts: TrackSet, review: TrackReview, h: Hints, b: Budget, th: ThunderClues | None = None):
    """Returns (decision, reasons, cost, locate_request)."""
    reasons = []
    if th and th.loop_period_s:
        return 'insufficient', [f'The audio repeats itself every {th.loop_period_s:.0f} s, so it is a looped clip '
                                '(common on webcams), not live sound. Aircraft and thunder in it say nothing about '
                                'where or when the video was filmed.'], None, None
    thunder_ok = bool(th and th.usable)
    if ts.duration_s < 300 and not thunder_ok:
        reasons.append(f'The recording is {ts.duration_s:.0f} s long. This method needs two aircraft flyovers '
                       'at different times, so it usually needs 10 minutes or more of audio. A short clip can '
                       'only be located with a known recording time and one clear flyover, which is not built yet.')
    by_id = {t.track_id: t for t in ts.tracks}
    props = {p.track_id: p for p in review.proposals if p.track_id in by_id}
    passes = [i for i, p in props.items() if p.label == 'aircraft_pass']
    confident = [i for i in passes if props[i].confidence >= CLEAR_CONFIDENCE]
    events = choose_events(ts.tracks, confident)
    if len(events) < 2 or abs(events[0].t0 - events[1].t0) < 60:
        n = len(passes)
        reasons.append(f'Found {len(confident)} confident aircraft pass(es) ({n} possible); a search needs two '
                       'passes at different times.')
    for tr in events[:2]:
        p = props[tr.track_id]
        if tr.fit_rms_hz > CLEAR_MAX_RMS:
            reasons.append(f'{tr.track_id}: the ideal-pass fit is loose ({tr.fit_rms_hz:.2f} Hz rms).')
        if tr.contrast_db < CLEAR_MIN_CONTRAST:
            reasons.append(f'{tr.track_id}: the curve is faint ({tr.contrast_db:.1f} dB above its surroundings).')
        if tr.t_end - tr.t_start < CLEAR_MIN_SPAN:
            reasons.append(f'{tr.track_id}: only {tr.t_end - tr.t_start:.0f} s of the curve could be followed.')
        rivals = [o for o in tr.overlaps if o in props and props[o].label in ('aircraft_pass', 'unsure')]
        if rivals:
            reasons.append(f'{tr.track_id}: another trace ({", ".join(rivals)}) runs along the same curve; '
                           'the tracker may have followed the wrong one.')
    # Doubts about other curves only matter when they leave fewer than two confident passes:
    # the extra curves are used to check an answer, not to find it.
    if len(events) < 2:
        unsure = [i for i, p in props.items() if p.label == 'unsure']
        if unsure:
            reasons.append(f'The reviewer could not decide on {", ".join(unsure)}.')
        reasons += review.ambiguities
    cost = estimate_cost(h, b)
    if not search_days(h):
        reasons.append('No date given: enter a date or date range.')
    if cost is not None and cost.over_budget:
        reasons.append(f'Search too large: {cost.reason}.')
    req = None
    if len(events) >= 2:
        req = LocateRequest(case_id=case_id, events=events, hints=h, budget=b, thunder=thunder_ok)
    possible = [i for i, p in props.items() if p.label in ('aircraft_pass', 'unsure')]
    if len(possible) < 2 and thunder_ok:
        # Thunder alone: a rough area (several km), so a person decides whether to search.
        req = LocateRequest(case_id=case_id, events=[], hints=h, budget=b, thunder=True)
        lead = (f'No usable aircraft curves, but {th.n_bursts} thunder bursts: a search can match them against '
                'lightning data for a rough area (several km), not a street.')
        return 'ambiguous', [lead] + [r for r in reasons if 'confident aircraft pass' not in r], cost, req
    if len(possible) < 2:
        # Not enough clues: nothing to review into a search, so say so plainly instead of "ambiguous".
        lead = (f'Found {len(possible)} possible aircraft curve{"s" if len(possible) != 1 else ""}. '
                'Locating a recording needs at least two flyovers heard at different times.')
        return 'insufficient', [lead] + [r for r in reasons if 'confident aircraft pass' not in r], cost, None
    decision = 'clear' if not reasons and req is not None else 'ambiguous'
    return decision, reasons, cost, req


# ------------------------------------------------------------------ manual re-track
def retrack(case_id: str, t0, t1, f_start, f_end, track_id='M1') -> FittedTrack | None:
    f, t, S = load_spec(case_id)
    flo, fhi = min(f_start, f_end) - 8, max(f_start, f_end) + 8
    tt, ff = T.viterbi(f, t, S, t0, t1, f_start, f_end, flo, fhi)
    fit = T.fit_pass(tt, ff)
    if fit is None:
        return None
    _, _, sv = T.contrast(f, t, S, fit, tt)
    return _track_model(track_id, tt, ff, sv, fit, source='manual')
