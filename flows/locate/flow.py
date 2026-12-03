import avalanche as ava

from dedopplicate import locate

from .schema import (Evidence, FeedSummary, LocateInput, LocateRequest, LocateResult, SearchPlan, SearchSummary,
                     ThunderResult, TopCandidates)
from .util import check_request, evidence, make_plan, result


@ava.source
def load_confirmed(request: LocateInput) -> LocateRequest:
    return check_request(request)


@ava.step
def plan_search(req: LocateRequest) -> SearchPlan:
    return make_plan(req)


@ava.step
def thunder_prepass(plan: SearchPlan, req: LocateRequest) -> ThunderResult:
    s = locate.thunder_prepass(req.case_id, req, plan.model_dump())
    return ThunderResult(found=s is not None, summary=s)


@ava.step
def fetch_flights(plan: SearchPlan, req: LocateRequest) -> FeedSummary:
    return FeedSummary(per_day=locate.fetch_flights(req.case_id, plan.model_dump()))


@ava.step
def fetch_weather(plan: SearchPlan, req: LocateRequest) -> FeedSummary:
    return FeedSummary(per_day=locate.fetch_weather(req.case_id, plan.model_dump()))


@ava.step
def search_candidates(req: LocateRequest, plan: SearchPlan, thunder: ThunderResult, flights: FeedSummary,
                      weather: FeedSummary) -> SearchSummary:
    s = locate.search(req.case_id, req, plan.model_dump(), thunder.summary)
    return SearchSummary(n_pairs=s['n'], best_rms=s.get('best_rms'))


@ava.step
def corroborate(summary: SearchSummary, req: LocateRequest, plan: SearchPlan) -> TopCandidates:
    if plan.refused or summary.n_pairs == 0:
        return TopCandidates(candidates=[])
    return TopCandidates(candidates=locate.to_candidates(locate.corroborate(req.case_id, req, plan.model_dump())))


@ava.step
def render_evidence(top: TopCandidates, req: LocateRequest, plan: SearchPlan) -> Evidence:
    return evidence(req, plan, top)


@ava.dest
def publish_result(top: TopCandidates, ev: Evidence, thunder: ThunderResult, req: LocateRequest,
                   plan: SearchPlan) -> LocateResult:
    return result(req, plan, top, ev, thunder.summary)


@ava.workflow(input=LocateInput)
def locate_recording():
    req = load_confirmed()
    plan = plan_search(req)
    thunder = thunder_prepass(plan, req)
    flights = fetch_flights(plan, req)
    weather = fetch_weather(plan, req)
    summary = search_candidates(req, plan, thunder, flights, weather)
    top = corroborate(summary, req, plan)
    return publish_result(top, render_evidence(top, req, plan), thunder, req, plan)
