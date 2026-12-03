"""Typed payloads shared by the detect, retrack and locate workflows and the review app."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Region(BaseModel):
    south: float
    north: float
    west: float
    east: float


class Hints(BaseModel):
    """What the person knows about the recording. Everything is optional.
    Dates and times are local to `timezone` (IANA name, default UTC); a time with an explicit
    offset is taken as is. No region means the continental US."""
    timezone: str | None = Field(None, description='IANA timezone the dates and times are in, e.g. America/New_York.')
    date_start: str | None = Field(None, description='First possible local date, YYYY-MM-DD.')
    date_end: str | None = Field(None, description='Last possible local date, YYYY-MM-DD.')
    start_utc_earliest: str | None = Field(None, description='Earliest possible recording start, local ISO time.')
    start_utc_latest: str | None = Field(None, description='Latest possible recording start, local ISO time.')
    region: Region | None = None


class Budget(BaseModel):
    max_days: int = 7
    max_area_km2: float = 20_000_000.0     # whole continental US allowed; time is the real limit
    max_minutes: float = 720.0


class Tone(BaseModel):
    f: float
    t_start: float
    t_end: float


class FittedTrack(BaseModel):
    """One descending ridge with its ideal straight-pass fit (audio seconds, Hz, m/s, m)."""
    track_id: str
    source: Literal['auto', 'manual'] = 'auto'
    t: list[float]
    f: list[float]
    t_start: float
    t_end: float
    f_start: float
    f_end: float
    drop_hz: float
    t0: float
    speed_ms: float
    slant_m: float
    f0: float
    fit_rms_hz: float
    contrast_db: float
    harmonics: list[int] = []
    overlaps: list[str] = Field(default_factory=list, description='Other tracks sharing this curve for >= 10 s.')
    tone_crossings: list[float] = Field(default_factory=list, description='Steady tones (Hz) the ridge crosses or touches.')


class SpectrogramInfo(BaseModel):
    duration_s: float
    f_min: float
    f_max: float
    df: float
    hop_s: float
    n_bins: int
    tiles: list[dict]


class TrackSet(BaseModel):
    duration_s: float
    tracks: list[FittedTrack]
    tones: list[Tone]


class TrackEvidence(BaseModel):
    """Compact per-track facts given to the reviewing agent (no raw arrays)."""
    track_id: str
    t_start: float
    t_end: float
    f_start: float
    f_end: float
    drop_hz: float
    t0: float
    speed_ms: float
    slant_m: float
    f0: float
    fit_rms_hz: float
    contrast_db: float
    harmonics: list[int]
    overlaps: list[str]
    tone_crossings: list[float]
    residual_pattern: str


class PassProposal(BaseModel):
    track_id: str
    label: Literal['aircraft_pass', 'steady_tone', 'other', 'unsure']
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


class TrackReview(BaseModel):
    proposals: list[PassProposal]
    ambiguities: list[str] = Field(default_factory=list,
                                   description='Plain-language reasons a person should look before searching.')
    summary: str


class CostEstimate(BaseModel):
    days: list[str]
    area_km2: float
    minutes: float
    download_gb: float
    cached_days: list[str] = []
    over_budget: bool
    reason: str | None = None


class ThunderBurst(BaseModel):
    t: float = Field(description='Peak time, seconds into the recording.')
    db: float = Field(description='Peak loudness above the background, 20-250 Hz.')
    dur: float = Field(description='Duration above half the peak, seconds.')


class ThunderClues(BaseModel):
    """Thunder found in the recording: bursts in the 20-250 Hz loudness envelope."""
    usable: bool
    n_bursts: int
    bursts: list[ThunderBurst] = []
    note: str = ''
    loop_period_s: float | None = Field(None, description='Set when the audio repeats itself (a looped clip, not live sound).')


class LocateRequest(BaseModel):
    """Everything the locate workflow needs. Events: the primary pair first, extras after.
    Events may be empty when the case has usable thunder only."""
    case_id: str
    events: list[FittedTrack]
    thunder: bool = False
    hints: Hints
    budget: Budget = Budget()


class ReviewPacket(BaseModel):
    case_id: str
    decision: Literal['clear', 'ambiguous', 'insufficient', 'refused']
    reasons: list[str]
    spectrogram: SpectrogramInfo
    tracks: TrackSet
    review: TrackReview
    cost: CostEstimate | None = None
    locate_request: LocateRequest | None = None
    thunder: ThunderClues | None = None


class Candidate(BaseModel):
    rank: int
    lat: float
    lon: float
    day: str
    fit_rms_hz: float
    rms_a: float
    rms_b: float
    start_utc: str
    aircraft_a: str
    aircraft_b: str
    corroboration_z: float
    corroborating: list[dict] = []
    explained: list[dict] = Field(default_factory=list, description='Unused curves reproduced by other aircraft from here.')


class LocateResult(BaseModel):
    case_id: str
    verdict: Literal['strong', 'plausible', 'inconclusive', 'no_match', 'refused']
    reasons: list[str]
    best: Candidate | None = None
    candidates: list[Candidate] = []
    heatmap: dict | None = None
    tracks_geojson: str | None = None
    curves_png: str | None = None
    searched: dict = {}
    thunder: dict | None = Field(None, description='Thunder pre-pass: best place, score, region, start, confidence.')
