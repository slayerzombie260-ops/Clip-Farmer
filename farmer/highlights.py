"""Highlight detection: audio-energy peak finding over a VOD.

Loud/energetic moments (laughter, screaming, hype reactions) correlate strongly
with the parts of streams that go viral, so we score every candidate clip
window by its loudness distribution and pick the best non-overlapping ones.
"""
import contextlib
import os
import subprocess
import tempfile
import wave

import numpy as np

from . import ffmpeg_bin

FRAME_SEC = 0.5   # RMS analysis window
STEP_SEC = 5.0    # candidate windows slide by this


def _ffmpeg_bin():
    return ffmpeg_bin()


def load_wav_rms(video_path):
    """Extract mono 16k audio from the video and return (rms_per_frame, frame_sec)."""
    with contextlib.closing(tempfile.NamedTemporaryFile(suffix=".wav", delete=False)) as tmp:
        wav_path = tmp.name
    try:
        subprocess.run(
            [_ffmpeg_bin(), "-y", "-i", video_path, "-vn", "-ac", "1", "-ar", "16000",
             "-f", "wav", wav_path],
            check=True, capture_output=True,
        )
        with contextlib.closing(wave.open(wav_path)) as w:
            sr = w.getframerate()
            data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        data = data.astype(np.float32) / 32768.0
        win = int(FRAME_SEC * sr)
        n_frames = len(data) // win
        if n_frames == 0:
            raise ValueError("audio too short")
        rms = np.sqrt((data[: n_frames * win].reshape(n_frames, win) ** 2).mean(axis=1))
        return rms, FRAME_SEC
    finally:
        with contextlib.suppress(OSError):
            os.unlink(wav_path)


def find_highlights(video_path, duration=None, clip_length=45, n_clips=3, min_gap=90):
    """Return up to n_clips highlights: [{'start': s, 'end': e, 'score': x}, ...].

    For short sources (pre-made clips <= 75s) the whole thing is kept: they are
    already proven highlights — we only convert + caption them.
    """
    rms, frame_sec = load_wav_rms(video_path)
    total = len(rms) * frame_sec
    if total <= 75:
        return [{"start": 0.0, "end": round(min(total, 60.0), 2), "score": 1.0}]
    clip_frames = int(clip_length / frame_sec)
    step = int(STEP_SEC / frame_sec)
    frames = len(rms)

    candidates = []
    for i in range(0, max(1, frames - clip_frames), step):
        seg = rms[i:i + clip_frames]
        if len(seg) < clip_frames:
            break
        # score = mean of the loudest 20% of frames in the window
        top = np.sort(seg)[-max(1, len(seg) // 5):]
        candidates.append((float(top.mean()), i))

    candidates.sort(reverse=True, key=lambda c: c[0])
    picked = []
    for score, i in candidates:
        start = i * frame_sec
        end = start + clip_length
        if any(abs(start - p["start"]) < min_gap for p in picked):
            continue
        picked.append({"start": round(start, 2), "end": round(end, 2), "score": round(score, 5)})
        if len(picked) >= n_clips:
            break
    picked.sort(key=lambda p: p["start"])
    return picked
