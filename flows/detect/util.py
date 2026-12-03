import os
import shutil
from pathlib import Path

from dedopplicate import audio, cases
from dedopplicate.contracts import PassProposal, SpectrogramInfo, TrackReview, TrackSet

from .schema import CaseInfo, DetectInput

CODEX_PROFILE = os.environ.get('CODEX_LM_AUTH_PROFILE')


def make_lm(spec: str):
    """A DSPy LM from a model spec.
    'codex:<model>' goes through a ChatGPT/Codex subscription login (codex-lm auth profile named by
    CODEX_LM_AUTH_PROFILE); anything else is a LiteLLM model string passed to dspy.LM, e.g.
    'anthropic/claude-sonnet-5-5' or 'openai/gpt-5.6' (API key from the provider's usual env var)."""
    if spec.startswith('codex:'):
        from dspy_codex_lm import CodexLM
        return CodexLM(model=spec[len('codex:'):], auth_profile=CODEX_PROFILE)
    import dspy
    return dspy.LM(spec)


# Main model for the reviewer agent, and a cheaper one for its sub-calls.
LM = os.environ.get('DEDOPPLICATE_LM', 'codex:gpt-5.6-sol')
SUB_LM = os.environ.get('DEDOPPLICATE_SUB_LM', 'codex:gpt-5.6-terra')


def open_case_dir(request: DetectInput) -> CaseInfo:
    d = cases.case_dir(request.case_id)
    d.mkdir(parents=True, exist_ok=True)
    src = Path(request.media_path)
    if not src.is_file():
        raise FileNotFoundError(f'media not found: {src}')
    if src.parent.resolve() != d.resolve():
        dst = d / ('media' + src.suffix.lower())
        shutil.copyfile(src, dst); src = dst
    info = audio.probe(str(src))
    return CaseInfo(case_id=request.case_id, case_dir=str(d), media_path=str(src),
                    duration_s=info['duration'], creation_time=info['creation_time'])


def make_spectrogram(case: CaseInfo) -> SpectrogramInfo:
    import numpy as np
    d = Path(case.case_dir)
    wav = d / 'audio_2k.wav'
    dur = audio.decode(case.media_path, wav)
    f, t, S = audio.spectrogram(wav)
    np.savez_compressed(d / 'spec.npz', f=f, t=t, S=S)
    tiles = audio.tiles(f, t, S, d / 'tiles')
    return SpectrogramInfo(duration_s=dur, f_min=float(f[0]), f_max=float(f[-1]), df=float(f[1] - f[0]),
                           hop_s=float(t[1] - t[0]), n_bins=len(f), tiles=tiles)


def complete_review(ts: TrackSet, review: TrackReview) -> TrackReview:
    """Keep exactly one proposal per detected track; anything the agent skipped becomes 'unsure'."""
    known = {t.track_id for t in ts.tracks}
    seen, props = set(), []
    for p in review.proposals:
        if p.track_id in known and p.track_id not in seen:
            props.append(p); seen.add(p.track_id)
    for t in ts.tracks:
        if t.track_id not in seen:
            props.append(PassProposal(track_id=t.track_id, label='unsure', confidence=0.0,
                                      reason='The reviewer did not label this track.'))
    return TrackReview(proposals=props, ambiguities=review.ambiguities, summary=review.summary)


def write_packet(case_id: str, packet_json: str):
    (cases.case_dir(case_id) / 'review.json').write_text(packet_json)
