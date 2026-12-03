import avalanche as ava
from pydantic import BaseModel

from dedopplicate.contracts import (Budget, CostEstimate, FittedTrack, Hints, LocateRequest, ReviewPacket,
                                  SpectrogramInfo, ThunderClues, Tone, TrackEvidence, TrackReview, TrackSet)

__all__ = ['DetectInput', 'CaseInfo', 'GateDecision', 'Budget', 'CostEstimate', 'FittedTrack', 'Hints',
           'LocateRequest', 'ReviewPacket', 'SpectrogramInfo', 'ThunderClues', 'Tone', 'TrackEvidence', 'TrackReview', 'TrackSet']


class DetectInput(ava.BaseInput):
    """One uploaded recording plus whatever the person knows about it."""
    case_id: str
    media_path: str
    hints: Hints = Hints()
    budget: Budget = Budget()


class CaseInfo(BaseModel):
    case_id: str
    case_dir: str
    media_path: str
    duration_s: float
    creation_time: str | None = None


class GateDecision(BaseModel):
    decision: str
    reasons: list[str]
    cost: CostEstimate | None = None
    locate_request: LocateRequest | None = None
