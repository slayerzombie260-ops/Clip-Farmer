"""Render horizontal VOD segments into 1080x1920 vertical clips with burned captions."""
import os
import subprocess

from . import ffmpeg_bin


def _ffmpeg_bin():
    return ffmpeg_bin()


def render_clip(src, start, end, out_path, ass_path=None, crf=21, x_center=None,
                loudnorm=True):
    """Cut [start, end] from src, crop to 9:16, scale to 1080x1920, burn captions.

    `ass_path` must live in the same directory as src (referenced by bare
    filename in the subtitles filter to avoid path-escaping pain).
    """
    vf = ["crop=ih*9/16:ih", "scale=1080:1920", "setsar=1"]
    if x_center is not None:
        from .smartcrop import crop_filter
        vf[0] = crop_filter(x_center)
    if ass_path:
        vf.append(f"subtitles={os.path.basename(ass_path)}")
    af = ["loudnorm=I=-14:TP=-1.5:LRA=11"] if loudnorm else []
    cmd = [
        _ffmpeg_bin(), "-y",
        "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", os.path.abspath(src),
        "-vf", ",".join(vf),
        "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-r", "30",
        "-pix_fmt", "yuv420p",
        *( ["-af", ",".join(af)] if af else [] ),
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        os.path.abspath(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True,
                   cwd=os.path.dirname(os.path.abspath(src)))
    return os.path.abspath(out_path)


def cut_audio(src, start, end, out_wav):
    """Extract a mono wav segment for transcription."""
    subprocess.run(
        [_ffmpeg_bin(), "-y", "-ss", f"{start:.2f}", "-to", f"{end:.2f}",
         "-i", src, "-vn", "-ac", "1", "-ar", "16000", out_wav],
        check=True, capture_output=True,
    )
    return out_wav
