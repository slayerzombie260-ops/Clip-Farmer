"""Cross-channel duplicate detection.

Multiple channels clip the same stream moment; this catches near-identical
audio envelopes so the same viral moment isn't uploaded three times under
three different creator names.
"""
import json
import os
import subprocess
import tempfile

import numpy as np

from . import ffmpeg_bin

_FP_POINTS = 120  # every fingerprint resampled to this length


def envelope(video, start, end, sr_frame=0.25):
    """Normalized RMS audio envelope of [start, end], resampled to FP_POINTS."""
    ffmpeg = ffmpeg_bin()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav = tmp.name
    try:
        subprocess.run(
            [ffmpeg, "-y", "-ss", f"{start:.2f}", "-to", f"{end:.2f}",
             "-i", video, "-vn", "-ac", "1", "-ar", "8000", wav],
            check=True, capture_output=True,
        )
        import wave
        with wave.open(wav) as w:
            data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        data = data.astype(np.float32) / 32768.0
        win = max(1, int(sr_frame * 8000))
        n = len(data) // win
        if n < 8:
            return None
        rms = np.sqrt((data[: n * win].reshape(n, win) ** 2).mean(axis=1))
        rms = rms / (np.max(rms) + 1e-9)
        # resample to fixed length so clips of different lengths still compare
        idx = np.linspace(0, len(rms) - 1, _FP_POINTS)
        env = np.interp(idx, np.arange(len(rms)), rms)
        env = (env - env.mean()) / (env.std() + 1e-9)
        return env
    except Exception:
        return None
    finally:
        os.unlink(wav)


def _load(work_dir):
    p = os.path.join(work_dir, "fingerprints.json")
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return {}


def _save(work_dir, fps):
    with open(os.path.join(work_dir, "fingerprints.json"), "w") as f:
        json.dump(fps, f)


def is_duplicate(env, work_dir, threshold=0.85):
    """True if env closely matches any stored fingerprint."""
    if env is None:
        return False
    for rec in _load(work_dir).values():
        stored = np.array(rec["env"], dtype=np.float32)
        corr = float(np.corrcoef(env, stored)[0, 1])
        if corr >= threshold:
            return True
    return False


def store(env, key, work_dir, meta=None):
    if env is None:
        return
    fps = _load(work_dir)
    fps[key] = {"env": [round(float(x), 4) for x in env],
                "meta": meta or {}, "key": key}
    _save(work_dir, fps)
