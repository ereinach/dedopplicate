import avalanche as ava

from .schema import RetrackInput, RetrackResult, TrackBox
from .util import follow, validate_box


@ava.source
def load_box(request: RetrackInput) -> TrackBox:
    return validate_box(request)


@ava.dest
def follow_ridge(box: TrackBox) -> RetrackResult:
    return follow(box)


@ava.workflow(input=RetrackInput)
def retrack():
    return load_box() >> follow_ridge()
