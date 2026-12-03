"""Decode any audio/video to 2 kHz mono, whitened spectrogram, and spectrogram tiles for the app."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import stft

SR = 2000
FMIN, FMAX = 40.0, 400.0
TILE_PX = 1200          # frames per spectrogram tile image


def resolution(duration_s: float):
    """(nperseg, hop) at 2 kHz. Long recordings need fine frequency detail (0.24 Hz, 4 s window);
    a short clip would be smeared into a few columns, so trade frequency for time detail."""
    if duration_s >= 600:
        return 8192, 1000       # 0.24 Hz, 4.1 s window, 0.5 s step
    if duration_s >= 120:
        return 4096, 500        # 0.49 Hz, 2 s window, 0.25 s step
    return 2048, 200            # 0.98 Hz, 1 s window, 0.1 s step


def probe(path: str) -> dict:
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:format_tags=creation_time',
                          '-of', 'json', path], capture_output=True, text=True, check=True)
    d = json.loads(out.stdout).get('format', {})
    return dict(duration=float(d.get('duration', 0) or 0), creation_time=(d.get('tags') or {}).get('creation_time'))


def decode(src: str, wav: Path) -> float:
    """ffmpeg -> 2 kHz mono 16-bit wav (low-pass applied by the resampler). Returns duration (s)."""
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', src, '-vn', '-ac', '1', '-ar', str(SR),
                    '-c:a', 'pcm_s16le', str(wav)], check=True)
    sr, x = wavfile.read(wav)
    return len(x) / sr


def spectrogram(wav: Path):
    sr, x = wavfile.read(wav)
    nper, hop = resolution(len(x) / sr)
    f, t, Z = stft(x.astype(float), sr, nperseg=nper, noverlap=nper - hop)
    S = 20 * np.log10(np.abs(Z) + 1e-9)
    m = (f >= FMIN) & (f <= FMAX)
    f = f[m]; S = S[m]
    S = S - np.median(S, axis=1, keepdims=True)       # whiten per frequency
    S = S - np.median(S, axis=0, keepdims=True)       # remove broadband bursts
    return f, t, S.astype(np.float32)


def tiles(f, t, S, out_dir: Path, vmin=-6.0, vmax=14.0) -> list[dict]:
    """Greyscale PNG tiles (1 px per frame, 1 px per bin, low frequencies at the bottom).
    The range starts a few dB below the noise floor so the app's colour scale shows texture there."""
    import matplotlib.image as mpimg
    out_dir.mkdir(parents=True, exist_ok=True)
    img = np.clip((S - vmin) / (vmax - vmin), 0, 1)[::-1]     # top row = highest frequency
    img = 1.0 - img                                       # dark ridges on white
    per = TILE_PX; res = []
    for k, a in enumerate(range(0, S.shape[1], per)):
        b = min(S.shape[1], a + per)
        p = out_dir / f'tile_{k:03d}.png'
        mpimg.imsave(p, img[:, a:b], cmap='gray', vmin=0, vmax=1)
        res.append(dict(file=p.name, t_start=float(t[a]), t_end=float(t[b - 1]), width=b - a))
    return res
