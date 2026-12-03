import pickle

from dedopplicate import cases, locate, search

from .schema import Evidence, LocateInput, LocateRequest, LocateResult, SearchPlan, TopCandidates


def check_request(inp: LocateInput) -> LocateRequest:
    req = inp.request
    if not (cases.case_dir(req.case_id) / 'spec.npz').exists():
        raise FileNotFoundError(f'case {req.case_id} has no spectrogram')
    (cases.case_dir(req.case_id) / 'locate').mkdir(exist_ok=True)
    (cases.case_dir(req.case_id) / 'locate' / 'progress.log').write_text('')
    return req


def make_plan(req: LocateRequest) -> SearchPlan:
    p = locate.plan(req)
    if p['refused']:
        msg = f"plan: refused, {p['reason']}"
    else:
        msg = f"plan: {', '.join(p['days'])} on a {p['step']:.0f} m grid, about {p['cost']['minutes']:.0f} min"
    locate.log_to(req.case_id)(msg)
    return SearchPlan(**p)


def top_from_disk(case_id):
    return pickle.load(open(locate.out_dir(case_id) / 'top.pkl', 'rb'))


def evidence(req: LocateRequest, plan: SearchPlan, top: TopCandidates) -> Evidence:
    if plan.refused or not top.candidates:
        return Evidence()
    return Evidence(**locate.render(req.case_id, req, plan.model_dump(), top_from_disk(req.case_id)))


def result(req: LocateRequest, plan: SearchPlan, top: TopCandidates, ev: Evidence, th: dict | None = None) -> LocateResult:
    if plan.refused:
        res = LocateResult(case_id=req.case_id, verdict='refused', reasons=[plan.reason or 'refused'])
    elif len(req.events) < 2:
        # thunder only: an area, never a street
        if th is None:
            res = LocateResult(case_id=req.case_id, verdict='no_match',
                               reasons=['No lightning data matched the thunder in the recording.'])
        else:
            why = [f"Thunder matches lightning best around {th['lat']:.3f}, {th['lon']:.3f} (similarity "
                   f"{th['score']:.2f}; best place more than 50 km away {th['runner_up']:.2f}).",
                   'GOES lightning positions are only good to about 8-10 km, so this is an area, not a street.']
            res = LocateResult(case_id=req.case_id, verdict='plausible' if th['confident'] else 'inconclusive',
                               reasons=why, thunder=th,
                               searched=dict(days=plan.days, box=plan.box, clue='thunder'))
    else:
        raw = top_from_disk(req.case_id) if top.candidates else []
        v, why = search.verdict(raw, len(plan.days))
        res = LocateResult(case_id=req.case_id, verdict=v, reasons=why,
                           best=top.candidates[0] if top.candidates else None, candidates=top.candidates,
                           heatmap=ev.heatmap, tracks_geojson=ev.tracks_geojson, curves_png=ev.curves_png,
                           searched=dict(days=plan.days, box=plan.box, grid_m=plan.step,
                                         events=[e.track_id for e in req.events[:2]]), thunder=th)
        if th:
            res.reasons.append(f"Thunder pre-pass: best match {th['lat']:.3f}, {th['lon']:.3f} (similarity "
                               f"{th['score']:.2f}), {'used to narrow the search' if th['confident'] else 'not confident enough to narrow the search'}.")
    (cases.case_dir(req.case_id) / 'result.json').write_text(res.model_dump_json())
    locate.log_to(req.case_id)(f'verdict: {res.verdict}')
    return res
