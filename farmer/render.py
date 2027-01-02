"""Render horizontal VOD segments into 1080x1920 vertical clips with burned captions."""
import json
import os
import subprocess

from . import ffmpeg_bin


def _ffmpeg_bin():
    return ffmpeg_bin()


def _ffprobe_bin():
    import os as _os
    return _os.path.join(_os.path.dirname(_ffmpeg_bin()), "ffprobe.exe") if _os.name == "nt" else _os.path.join(_os.path.dirname(_ffmpeg_bin()), "ffprobe")


def _loudnorm_filter(src, start, end):
    """Two-pass loudnorm: measure the slice, then normalize to exactly -14 LUFS."""
    FF = _ffmpeg_bin()
    r = subprocess.run(
        [FF, "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", os.path.abspath(src),
         "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True)
    try:
        m = json.loads(r.stderr[r.stderr.rfind("{"):r.stderr.rfind("}") + 1])
        return (f"loudnorm=I=-14:TP=-1.5:LRA=11"
                f":measured_I={m['input_i']}:measured_TP={m['input_tp']}"
                f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}"
                f":offset={m['target_offset']}:linear=true")
    except Exception:
        return "loudnorm=I=-14:TP=-1.5:LRA=11"


CAM_H, GAME_H = 1000, 920  # stacked layout: face band ~52%, gameplay band ~48%
INTRO_S = 0.0              # full-camera intro/outro (0 = off; the cut reads as a zoom)


def _src_dims(src):
    """Return (width, height) of the first video stream."""
    r = subprocess.run(
        [_ffprobe_bin(), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0",
         os.path.abspath(src)],
        capture_output=True, text=True)
    try:
        w, h = r.stdout.strip().split(",")
        return int(w), int(h)
    except Exception:
        return 1920, 1080


def _title_font():
    """Bold display font per OS (runner is ubuntu, dev box is Windows)."""
    if os.name == "nt" and os.path.exists("C:/Windows/Fonts/impact.ttf"):
        return "C\\:/Windows/Fonts/impact.ttf"
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"):
        if os.path.exists(p):
            return p.replace(":", "\\:")
    return None


def _wrap_title(text, max_chars=22, max_lines=3):
    words = (text or "").split()
    lines, cur = [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > max_chars:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _render_titlecard(src, start, end, out_path, title_text, ass_path=None,
                      crf=21, face_box=None, loudnorm=True):
    """AI-clipper format: ENTIRE video frame (nothing cropped, ever) over a
    blurred fill of the same video, one big top title, captions live in the
    bottom blur bar just under the frame."""
    base = os.path.splitext(os.path.basename(src))[0]
    txt = os.path.join(os.path.dirname(os.path.abspath(src)), f"{base}_title.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write("\n".join(_wrap_title((title_text or "").upper())))

    # full 16:9 frame fits 1080x608 exactly — zero cropping, zero stretching
    fg_w, fg_h = 1080, 608
    fg_y = (1920 - fg_h) // 2      # 656: centered, blur bars top + bottom
    font = _title_font()
    font_opt = f"fontfile='{font}':" if font else ""
    fc = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "gblur=sigma=28,eq=brightness=-0.08[bgb];"
        f"[bgb]drawtext={font_opt}textfile={os.path.basename(txt)}:fontsize=76:fontcolor=white:"
        "borderw=8:bordercolor=black:x=(w-text_w)/2:y=130:line_spacing=10[t];"
        f"[fg]scale={fg_w}:{fg_h}:flags=lanczos[fgo];"
        f"[t][fgo]overlay=x=(W-w)/2:y={fg_y}"
        + (f",subtitles={os.path.basename(ass_path)}" if ass_path else "")
        + ",format=yuv420p[v]"
    )
    af = [_loudnorm_filter(src, start, end)] if loudnorm else []
    cmd = [
        _ffmpeg_bin(), "-y",
        "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", os.path.abspath(src),
        "-filter_complex", fc, "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-r", "30",
        "-pix_fmt", "yuv420p",
        *( ["-af", ",".join(af)] if af else [] ),
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        os.path.abspath(out_path),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True,
                       cwd=os.path.dirname(os.path.abspath(src)))
    finally:
        try:
            os.unlink(txt)
        except OSError:
            pass
    out = os.path.abspath(out_path)
    if loudnorm:
        out = _loudness_trim(out)
    return out


def _render_stacked(src, start, end, out_path, ass_path=None, crf=21,
                    face_box=None, loudnorm=True):
    """Copy the reference layout: full-camera frame for a beat at the start
    and end, and between them a facecam band on top (~55%) + gameplay band
    below (~45%). Static integer crops (no ffmpeg expressions) for reliability.
    """
    iw, ih = _src_dims(src)
    fx, fy, fh = face_box
    D = max(0.0, end - start)

    def even(n):
        return max(2, int(n) // 2 * 2)

    # full-camera 9:16 crop around the face (intro / outro)
    fw_px = even(ih * 0.5625)
    fh_px = even(ih)
    icx = even(iw * fx - fw_px / 2)
    icx = max(0, min(iw - fw_px, icx))
    full_cam = f"crop={fw_px}:{fh_px}:{icx}:0,scale=1080:1920,setsar=1"

    # cam band: tight face crop — head top near the band's top edge, chin low,
    # so the face fills the band completely (no sky/background spill)
    side = min(0.92, max(0.18, fh * 1.5))
    ch_px = even(side * ih)
    cw_px = even(ch_px * (1080 / CAM_H))
    cw_px = min(cw_px, iw - 2)
    face_top = (fy - fh / 2) * ih
    cy = max(0, min(ih - ch_px, int(face_top - ch_px * 0.10)))
    cx = max(0, min(iw - cw_px, int(iw * fx - cw_px / 2)))
    cam = f"crop={cw_px}:{ch_px}:{cx}:{cy},scale=1080:{CAM_H},setsar=1"

    # gameplay band: depends on the streamer's layout. Small face = game runs
    # fullscreen with the cam as a corner overlay -> keep full frame height and
    # bias away from the cam. Big cam panel -> the game area starts below it.
    if fh < 0.13:
        gh_px = even(ih)
        gy = 0
    else:
        y0_frac = min(0.62, max(0.30, fy + fh * 2.6))
        gh_px = even(ih - y0_frac * ih)
        gy = even(ih * y0_frac)
    gw_px = min(iw - 2, even(gh_px * (1080 / GAME_H)))
    if fx < 0.45:
        gx = iw - gw_px            # cam left -> keep right
    elif fx > 0.55:
        gx = 0
    else:
        gx = (iw - gw_px) // 2
    game = f"crop={gw_px}:{gh_px}:{gx}:{gy},scale=1080:{GAME_H},setsar=1"

    mid_len = D - 2 * INTRO_S
    if mid_len < 1.5 or INTRO_S <= 0:
        # too short for intro/outro: single stacked section
        fc = (f"[0:v]{cam}[cam];[0:v]{game}[game];"
              f"[cam][game]vstack,setsar=1[stack]")
        tail = "[stack]"
        if ass_path:
            fc += f";[stack]subtitles={os.path.basename(ass_path)}[out]"
            tail = "[out]"
        af = [_loudnorm_filter(src, start, end)] if loudnorm else []
        cmd = [
            _ffmpeg_bin(), "-y",
            "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", os.path.abspath(src),
            "-filter_complex", fc, "-map", tail, "-map", "0:a?",
            "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-r", "30",
            "-pix_fmt", "yuv420p",
            *( ["-af", ",".join(af)] if af else [] ),
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            os.path.abspath(out_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True,
                       cwd=os.path.dirname(os.path.abspath(src)))
        out = os.path.abspath(out_path)
        if loudnorm:
            out = _loudness_trim(out)
        return out

    fc = (
        f"[0:v]trim=0:{INTRO_S:.3f},setpts=PTS-STARTPTS,{full_cam}[intro];"
        f"[0:v]trim={INTRO_S:.3f}:{D - INTRO_S:.3f},setpts=PTS-STARTPTS[mid];"
        f"[mid]{cam}[camB];[mid]{game}[gameB];"
        f"[camB][gameB]vstack,setsar=1[stack]"
    )
    tail = "[stack]"
    if ass_path:
        fc += f";[stack]subtitles={os.path.basename(ass_path)}[stacked]"
        tail = "[stacked]"
    fc += (f";[0:v]trim={D - INTRO_S:.3f}:{D:.3f},setpts=PTS-STARTPTS,"
           f"{full_cam}[outro];[intro]{tail}[outro]concat=n=3:v=1:a=0[outv]")
    tail = "[outv]"
    af = [_loudnorm_filter(src, start, end)] if loudnorm else []
    cmd = [
        _ffmpeg_bin(), "-y",
        "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", os.path.abspath(src),
        "-filter_complex", fc, "-map", tail, "-map", "0:a?",
        "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-r", "30",
        "-pix_fmt", "yuv420p",
        *( ["-af", ",".join(af)] if af else [] ),
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        os.path.abspath(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True,
                   cwd=os.path.dirname(os.path.abspath(src)))
    out = os.path.abspath(out_path)
    if loudnorm:
        out = _loudness_trim(out)
    return out


def render_clip(src, start, end, out_path, ass_path=None, crf=21, x_center=None,
                loudnorm=True, layout="camera", face_box=None, title_text=None):
    """Cut [start, end] from src and render a 1080x1920 Short.

    layout="titlecard": AI-clipper format — full frame over blurred fill,
    one big top title, no captions.
    layout="camera": one 9:16 crop following the face (classic).
    layout="stacked": facecam band on top + gameplay band below, both cropped
    from the source frame (for clips where gameplay is on screen).

    `ass_path` must live in the same directory as src (referenced by bare
    filename in the subtitles filter to avoid path-escaping pain).
    """
    if layout == "titlecard":
        return _render_titlecard(src, start, end, out_path, title_text,
                                 ass_path=ass_path, crf=crf, face_box=face_box,
                                 loudnorm=loudnorm)
    if layout == "stacked" and face_box:
        return _render_stacked(src, start, end, out_path, ass_path=ass_path,
                               crf=crf, face_box=face_box, loudnorm=loudnorm)
    vf = ["scale=1080:1920:force_original_aspect_ratio=increase", "crop=1080:1920", "setsar=1"]
    if isinstance(x_center,tuple):
        def pane(x):
            return f"crop='min(iw,ih*9/8)':ih:'clip(iw*{x}-ow/2,0,iw-ow)':0,scale=1080:960:force_original_aspect_ratio=increase,crop=1080:960"
        vf=[f"split=2[a][b];[a]{pane(x_center[0])}[u];[b]{pane(x_center[1])}[v];[u][v]vstack=inputs=2",'setsar=1']
    elif x_center is not None:
        from .smartcrop import crop_filter
        vf[1] = crop_filter(x_center)
        vf.append('scale=1080:1920')
        if end-start<=15:
            vf.extend(['scale=1124:1998','crop=1080:1920'])
    if ass_path:
        vf.append(f"subtitles={os.path.basename(ass_path)}")
    af = [_loudnorm_filter(src, start, end)] if loudnorm else []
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
    out = os.path.abspath(out_path)
    if loudnorm:
        out = _loudness_trim(out)
    return out


def _loudness_trim(path, target=-14.0, tol=0.6):
    """Final correction: measure integrated LUFS and apply exact gain on the
    audio stream (video copied). Fixes residual error on high-dynamic-range
    content where loudnorm's linear mode can't converge."""
    FF = _ffmpeg_bin()
    r = subprocess.run(
        [FF, "-i", path, "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        capture_output=True, text=True)
    try:
        m = json.loads(r.stderr[r.stderr.rfind("{"):r.stderr.rfind("}") + 1])
        delta = target - float(m["input_i"])
    except Exception:
        return path
    if abs(delta) <= tol:
        return path
    tmp = path + ".trim.mp4"
    subprocess.run(
        [FF, "-y", "-i", path, "-af", f"volume={delta:.2f}dB",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", tmp],
        check=True, capture_output=True)
    os.replace(tmp, path)
    return path


def cut_audio(src, start, end, out_wav):
    """Extract a mono wav segment for transcription."""
    subprocess.run(
        [_ffmpeg_bin(), "-y", "-ss", f"{start:.2f}", "-to", f"{end:.2f}",
         "-i", src, "-vn", "-ac", "1", "-ar", "16000", out_wav],
        check=True, capture_output=True,
    )
    return out_wav
