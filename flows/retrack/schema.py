import avalanche as ava
from pydantic import BaseModel

from dedopplicate.contracts import FittedTrack

__all__ = ['RetrackInput', 'TrackBox', 'RetrackResult', 'FittedTrack']


class RetrackInput(ava.BaseInput):
    """A box drawn on the spectrogram: follow the ridge from (t_start, f_start) to (t_end, f_end)."""
    case_id: str
    t_start: float
    t_end: float
    f_start: float
    f_end: float
    track_id: str = 'M1'


class TrackBox(BaseModel):
    case_id: str
    t_start: float
    t_end: float
    f_start: float
    f_end: float
    track_id: str


class RetrackResult(BaseModel):
    ok: bool
    message: str
    track: FittedTrack | None = None
