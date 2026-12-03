import avalanche as ava

from dedopplicate import cases

from .schema import (CaseInfo, DetectInput, GateDecision, ReviewPacket, SpectrogramInfo, ThunderClues,
                     TrackReview, TrackSet)
from .signature import ReviewTracks
from .util import LM, SUB_LM, complete_review, make_lm, make_spectrogram, open_case_dir, write_packet


@ava.source
def open_case(request: DetectInput) -> CaseInfo:
    return open_case_dir(request)


@ava.step
def build_spectrogram(case: CaseInfo) -> SpectrogramInfo:
    return make_spectrogram(case)


@ava.step
def detect_tracks(spec: SpectrogramInfo, request: DetectInput) -> TrackSet:
    return cases.detect_tracks(request.case_id)


@ava.step
def find_thunder(spec: SpectrogramInfo, request: DetectInput) -> ThunderClues:
    return cases.detect_thunder(request.case_id)


@ava.agent_step(ReviewTracks)
async def review_tracks(tracks: TrackSet, *, agent: ava.Agent) -> TrackReview:
    if not tracks.tracks:
        return TrackReview(proposals=[], ambiguities=['No descending ridges were found in the recording.'],
                           summary='No aircraft-like curves were detected.')
    result = await agent(tracks=cases.evidence(tracks), tones=tracks.tones, duration_s=tracks.duration_s)
    return complete_review(tracks, TrackReview.model_validate(result.outputs.review, from_attributes=True))


@ava.step
def gate_case(tracks: TrackSet, review: TrackReview, thunder: ThunderClues, request: DetectInput) -> GateDecision:
    decision, reasons, cost, req = cases.gate(request.case_id, tracks, review, request.hints, request.budget, thunder)
    return GateDecision(decision=decision, reasons=reasons, cost=cost, locate_request=req)


@ava.dest
def publish_review_packet(spec: SpectrogramInfo, tracks: TrackSet, review: TrackReview, thunder: ThunderClues,
                          gate: GateDecision, request: DetectInput) -> ReviewPacket:
    packet = ReviewPacket(case_id=request.case_id, decision=gate.decision, reasons=gate.reasons,
                          spectrogram=spec, tracks=tracks, review=review, cost=gate.cost,
                          locate_request=gate.locate_request, thunder=thunder)
    write_packet(request.case_id, packet.model_dump_json())
    return packet


@ava.workflow(
    input=DetectInput,
    agent_defaults={'runtime': ava.runtimes.PredictRLM(lm=make_lm(LM), sub_lm=make_lm(SUB_LM),
                                                       max_iterations=12)},
)
def detect():
    spec = build_spectrogram(open_case())
    tracks = detect_tracks(spec)
    thunder = find_thunder(spec)
    review = review_tracks(tracks)
    return publish_review_packet(spec, tracks, review, thunder, gate_case(tracks, review, thunder))
