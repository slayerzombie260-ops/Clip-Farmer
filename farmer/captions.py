"""Auto-captions with faster-whisper, rendered as a TikTok-style .ass file.

Word-by-word "karaoke pop" styling: 3-5 words on screen at a time, the word
currently being spoken is highlighted yellow.
"""
import os

HIGHLIGHT_COLOR = "&H00FFFF&"   # yellow (BGR)
BASE_COLOR = "&HFFFFFF&"        # white

_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Pop,Impact,64,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,2,0,1,5,0,{align},60,60,{popmv},1
Style: Hook,Impact,64,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,1,0,1,6,0,8,60,60,200,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

_ALIGNMENT = {"bottom": 2, "center": 5}


from functools import lru_cache


@lru_cache(maxsize=1)
def _model(size):
    from faster_whisper import WhisperModel
    return WhisperModel(size,device='cpu',compute_type='int8')


def transcribe_words(path, model_size="small"):
    """Return [{start, end, word}] for an audio/video file."""
    import av
    # PyAV >= 15 removed the `metadata_errors` kwarg that faster-whisper still
    # passes; drop it so decoding works on any av version.
    _orig_av_open = av.open
    def _av_open_compat(*args, **kwargs):
        kwargs.pop("metadata_errors", None)
        return _orig_av_open(*args, **kwargs)
    if getattr(av.open,'__name__','') != '_av_open_compat':
        av.open = _av_open_compat

    model = _model(model_size)
    segments, _ = model.transcribe(path, word_timestamps=True, vad_filter=True,
        hotwords='CaseOh OhnePixel Jynxzi StableRonaldo Joe Bartolozzi LosPollosTV DrDonut Twitch')
    words = []
    for seg in segments:
        for w in seg.words or []:
            token = w.word.strip()
            if token:
                words.append({"start": w.start, "end": w.end, "word": token})
    return words


def _chunk_words(words, max_words=4, max_gap=0.7, max_dur=2.2):
    chunks = []
    cur = []
    for w in words:
        if cur and (w["start"] - cur[-1]["end"] > max_gap
                    or w["end"] - cur[0]["start"] > max_dur
                    or len(cur) >= max_words):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def _ts(t):
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _escape(text):
    return text.replace("{", "(").replace("}", ")").replace("\n", " ")


_FILLERS = {"um", "uh", "uhh", "umm", "er", "ah", "hmm", "mmm", "mhm"}


def _visible_words(chunk):
    """Drop filler words (um/uh/...) — they read badly on screen."""
    import re
    out = []
    for w in chunk:
        tok = re.sub(r"[^\w']", "", w["word"]).lower()
        if tok not in _FILLERS:
            out.append(w)
    return out


def build_ass(words, out_path, max_words=4, position="bottom",
              clip_start=0.0, clip_end=None, hook_text=None, margin_v=220):
    """Write styled captions covering [clip_start, clip_end] to out_path.

    Timestamps in `words` are absolute (source VOD time); they are shifted so
    the .ass file starts at 0 for the rendered clip.
    """
    lines = [_HEADER.format(align=_ALIGNMENT.get(position, 2), popmv=margin_v)]

    if hook_text:
        hook = _escape(hook_text).upper()
        dur = (clip_end or clip_start + 5.0) - clip_start
        hook_end = min(3.0, max(1.0, dur))  # burn the hook for the first 3s only
        lines.append(
            f"Dialogue: 1,{_ts(0)},{_ts(hook_end)},Hook,,0,0,0,,"
            f"{{\\fad(150,150)}}{hook}"
        )

    chunks = _chunk_words(words, max_words=max_words)
    clip_dur = (clip_end or clip_start + 5.0) - clip_start
    filler_free = [c for c in (_visible_words(ch) for ch in chunks) if c]
    for ci, chunk in enumerate(filler_free):
        # hold each phrase until the next one starts (no gaps where captions vanish)
        next_start = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else None
        hold_end = min(clip_dur, (next_start - clip_start) if next_start
                       else max(clip_dur, chunk[-1]["end"] - clip_start))
        for i, w in enumerate(chunk):
            start = max(0.0, w["start"] - clip_start)
            if i + 1 < len(chunk):
                end = max(start + 0.05, chunk[i + 1]["start"] - clip_start)
            else:
                end = max(start + 0.05, hold_end)  # phrase holds until the next one
            parts = []
            for j, other in enumerate(chunk):
                token = _escape(other["word"]).upper()
                if j == i:
                    parts.append("{\\c" + HIGHLIGHT_COLOR + "}" + token + "{\\c" + BASE_COLOR + "}")
                else:
                    parts.append(token)
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Pop,,0,0,0,,{' '.join(parts)}")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return out_path
