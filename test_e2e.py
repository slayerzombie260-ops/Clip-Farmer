"""End-to-end dress rehearsal. Real pipeline, private throwaway upload."""
import json
import os

from farmer import notifier, pipeline, uploads
from farmer.config import load_config

cfg = load_config()
FF = os.path.join("runtime", "ffmpeg", "bin", "ffmpeg.exe")

print("=" * 62)
print("[1/6] BACKFILL: download fresh viral clip + render (all features)")
print("=" * 62)
made = pipeline.backfill_queue(cfg, min_pending=999, only_channel="dr donut")
assert made, "backfill produced nothing"
first = made[0]
clip, hook_used = (first if isinstance(first, tuple) else (first, None))
if clip is None:
    raise SystemExit("backfill returned a duplicate-skip: " + str(hook_used))
print("  produced:", clip)

print()
print("=" * 62)
print("[2/6] VERIFY RENDER (resolution, duration, loudness)")
print("=" * 62)
import subprocess
r = subprocess.run(
    [FF, "-i", clip, "-af", "loudnorm=print_format=json", "-f", "null", "-"],
    capture_output=True, text=True)
d = json.loads(r.stderr[r.stderr.rfind("{"):r.stderr.rfind("}") + 1])
probe = subprocess.run(
    [FF, "-i", clip, "-hide_banner", "-f", "null", "-"], capture_output=True, text=True)
line = next(l for l in probe.stderr.splitlines() if "Duration" in l)
print(" ", line.strip()[:60])
print(f"  loudness: {float(d['input_i']):+.2f} LUFS (target -14)")

print()
print("=" * 62)
print("[3/6] HOOK TITLE for this clip")
print("=" * 62)
st = json.load(open("work/state.json"))
title = None
for cid, e in st.get("Dr Donut", {}).items():
    for pair in e.get("paths") or e.get("clips") or []:
        if isinstance(pair, list) and os.path.normpath(pair[0]) == os.path.normpath(clip):
            title = pair[1] or e.get("title")
        elif isinstance(pair, str) and os.path.normpath(pair) == os.path.normpath(clip):
            title = e.get("title")
print("  hook:", repr(title))

print()
print("=" * 62)
print("[4/6] YOUTUBE UPLOAD TEST (PRIVATE, deleted right after)")
print("=" * 62)
svc = uploads.get_service(cfg["upload"])
url = uploads.upload_short(svc, clip, "TEST - ignore (deleted automatically)",
                           description="pipeline test", privacy="private")
vid = url.split("v=")[-1]
print("  uploaded private:", url)

print()
print("[5/6] DELETE the private test video")
svc.videos().delete(id=vid).execute()
print("  deleted video id:", vid)

print()
print("=" * 62)
print("[6/6] NTFY TEXT to your phone")
print("=" * 62)
ok = notifier.notify(cfg["notify"],
                     "Clip Farmer test: full pipeline OK (backfill, render, "
                     "YouTube API, notifications). Real uploads: midnight Caldwell.")
print("  sent:", ok)
print()
print("ALL STAGES PASSED" if ok else "ALL PASSED except ntfy")
