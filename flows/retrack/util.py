from dedopplicate import cases

from .schema import RetrackInput, RetrackResult, TrackBox


def validate_box(r: RetrackInput) -> TrackBox:
    if not (cases.case_dir(r.case_id) / 'spec.npz').exists():
        raise FileNotFoundError(f'case {r.case_id} has no spectrogram yet')
    t0, t1 = sorted((r.t_start, r.t_end))
    if t1 - t0 < 15:
        raise ValueError('draw at least 15 s of the curve')
    return TrackBox(case_id=r.case_id, t_start=t0, t_end=t1, f_start=r.f_start, f_end=r.f_end, track_id=r.track_id)


def follow(box: TrackBox) -> RetrackResult:
    tr = cases.retrack(box.case_id, box.t_start, box.t_end, box.f_start, box.f_end, box.track_id)
    if tr is None:
        return RetrackResult(ok=False, message='No flyover-shaped ridge could be fitted in that box.')
    return RetrackResult(ok=True, track=tr,
                         message=f'Fitted {tr.speed_ms:.0f} m/s, closest {tr.slant_m:.0f} m, '
                                 f'{tr.fit_rms_hz:.2f} Hz rms, {tr.contrast_db:.1f} dB contrast.')
