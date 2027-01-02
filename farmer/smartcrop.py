"""Face-aware smart cropping for 9:16 renders.

Samples frames across the clip, detects faces with OpenCV's Haar cascade, and
returns the median face x-center as a fraction of frame width so the crop can
follow where the action actually is. Falls back to center crop when few faces
are detected.
"""
import os
import shutil
import statistics
import subprocess
import tempfile

import numpy as np

from . import ffmpeg_bin


def _cascade():
    import cv2
    path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
    return cv2.CascadeClassifier(path)


def detect_face_box(video, start, end, samples=8):
    """Return (cx, cy, face_h) — the median face position/size as fractions
    of frame width/height — or None when too few faces are found."""
    ffmpeg = ffmpeg_bin()
    tmp = tempfile.mkdtemp(prefix="faces")
    boxes = []
    try:
        cascade = _cascade()
        span = max(1.0, end - start)
        for i in range(samples):
            t = start + span * (i + 0.5) / samples
            frame = os.path.join(tmp, f"f{i}.jpg")
            subprocess.run(
                [ffmpeg, "-y", "-ss", f"{t:.2f}", "-i", video,
                 "-frames:v", "1", "-q:v", "5", frame],
                capture_output=True, check=False,
            )
            if not os.path.exists(frame):
                continue
            import cv2
            img = cv2.imread(frame)
            if img is None:
                continue
            h, w = img.shape[:2]
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, 1.15, 5, minSize=(60, 60))
            if len(faces) == 0:
                continue
            x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
            boxes.append(((x + fw / 2) / w, (y + fh / 2) / h, fh / h))
        if len(boxes) < max(2, samples // 3):
            return None
        cx = float(statistics.median(b[0] for b in boxes))
        cy = float(statistics.median(b[1] for b in boxes))
        fh = float(statistics.median(b[2] for b in boxes))
        return min(0.95, max(0.05, cx)), min(0.95, max(0.05, cy)), fh
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def detect_face_x(video, start, end, samples=8):
    """Return x-center of the action as a fraction of width (0..1), or None."""
    ffmpeg = ffmpeg_bin()
    tmp = tempfile.mkdtemp(prefix="faces")
    fractions = []
    pairs = []
    try:
        cascade = _cascade()
        span = max(1.0, end - start)
        for i in range(samples):
            t = start + span * (i + 0.5) / samples
            frame = os.path.join(tmp, f"f{i}.jpg")
            subprocess.run(
                [ffmpeg, "-y", "-ss", f"{t:.2f}", "-i", video,
                 "-frames:v", "1", "-q:v", "5", frame],
                capture_output=True, check=False,
            )
            if not os.path.exists(frame):
                continue
            import cv2
            img = cv2.imread(frame)
            if img is None:
                continue
            h, w = img.shape[:2]
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, 1.15, 5, minSize=(60, 60))
            if len(faces) == 0:
                continue
            if len(faces)>=2:
                a,b=sorted(faces,key=lambda box:-int(box[2])*int(box[3]))[:2]
                xs=sorted((float(box[0]+box[2]/2)/w for box in (a,b)))
                if xs[1]-xs[0]>.3:
                    pairs.append(xs)
            # largest face = primary subject
            x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
            fractions.append((x + fw / 2) / w)
        if len(fractions) < max(2, samples // 3):
            return None  # not enough faces found -> plain center crop
        if len(pairs)>=samples//2:
            return tuple(float(statistics.median(col)) for col in zip(*pairs))
        if len(fractions)>=4 and abs(statistics.median(fractions[-2:])-statistics.median(fractions[:2]))>.12:
            return [float(statistics.median(fractions[:2])),float(statistics.median(fractions[-2:])),span]
        frac = float(statistics.median(fractions))
        return min(0.95, max(0.05, frac))
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def crop_filter(width_frac, out_w_num=9, out_w_den=16):
    """Build the crop filter string for an x-center at `width_frac` of the width."""
    if width_frac is None:
        return "crop=ih*9/16:ih"
    pos = (f"({width_frac[0]}+({width_frac[1]-width_frac[0]})*clip(t/{width_frac[2]},0,1))"
           if isinstance(width_frac,list) else f"{width_frac:.4f}")
    expr = f"clip(in_w*{pos}-ih*{out_w_num}/{out_w_den}/2,0,in_w-ih*{out_w_num}/{out_w_den})"
    return f"crop=ih*{out_w_num}/{out_w_den}:ih:'{expr}':0"
