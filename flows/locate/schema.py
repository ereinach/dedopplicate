import avalanche as ava
from pydantic import BaseModel

from dedopplicate.contracts import Candidate, LocateRequest, LocateResult

__all__ = ['LocateInput', 'SearchPlan', 'FeedSummary', 'SearchSummary', 'TopCandidates', 'Evidence', 'ThunderResult',
           'Candidate', 'LocateRequest', 'LocateResult']


class LocateInput(ava.BaseInput):
    """Confirmed passes and hints, as produced by the detect workflow or the review app."""
    request: LocateRequest


class SearchPlan(BaseModel):
    refused: bool
    reason: str | None = None
    days: list[str] = []
    box: list[float] = []
    fetch_box: list[float] = []
    center: list[float] = []
    timezone: str = 'UTC'
    step: float = 800.0
    start_window: list[float] | None = None
    cost: dict | None = None


class FeedSummary(BaseModel):
    per_day: dict[str, int | str]


class SearchSummary(BaseModel):
    n_pairs: int
    best_rms: float | None = None


class TopCandidates(BaseModel):
    candidates: list[Candidate]


class ThunderResult(BaseModel):
    found: bool
    summary: dict | None = None


class Evidence(BaseModel):
    heatmap: dict | None = None
    tracks_geojson: str | None = None
    curves_png: str | None = None
