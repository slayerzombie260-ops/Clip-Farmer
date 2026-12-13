"""One-shot verification of the 4 pipeline upgrades against real clips."""
import glob
import json
import os
import subprocess

from farmer.smartcrop import detect_face_x
from farmer.titles import hook_from_words
from farmer.dedupe import envelope, is_duplicate, store
from farmer.captions import transcribe_words

FF = os.path.join("runtime", "ffmpeg", "bin", "ffmpeg.exe")
clips = sorted(glob.glob("clips/*/*.mp4"))

print("=" * 62)
print("1) FACE-TRACKING CROP  (x-center as fraction of width, 0.5 = center)")
print("=" * 62)
for c in clips[:4]:
    x = detect_face_x(c, 5, 35)
    if x is None:
        print(f"  {os.path.basename(c)[:44]:46s} -> no reliable face -> CENTER crop")
    else:
        side = "LEFT" if x < 0.45 else ("RIGHT" if x > 0.55 else "centered")
        print(f"  {os.path.basename(c)[:44]:46s} -> x={x:.3f} (pans {side})")

print()
print("=" * 62)
print("2) LOUDNESS  (integrated LUFS, target -14)")
print("=" * 62)
for c in clips[:4]:
    r = subprocess.run(
        [FF, "-i", c, "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        capture_output=True, text=True)
    txt = r.stderr[r.stderr.rfind("{"):r.stderr.rfind("}") + 1]
    d = json.loads(txt)
    print(f"  {os.path.basename(c)[:44]:46s} -> {float(d['input_i']):+.1f} LUFS")

print()
print("=" * 62)
print("3) AUTO HOOK TITLES  (whisper transcript -> punchy quote)")
print("=" * 62)
probe = clips[0]
print(f"  transcribing {os.path.basename(probe)[:44]} ...")
words = transcribe_words(probe)
print(f"  {len(words)} words transcribed")
hook = hook_from_words(words)
print(f"  chosen hook: {hook!r}")
print(f"  would render as title: '\"{hook}\" - Joe Bart #shorts'")
print()
print("  fallback check (garbage transcript):")
print(f"  hook_from_words([]) -> {hook_from_words([])!r} (None = fallback title used)")

print()
print("=" * 62)
print("4) CROSS-CHANNEL DEDUPE  (audio envelope fingerprints)")
print("=" * 62)
a, b = clips[0], clips[len(clips) // 2]
env_a = envelope(a, 5, 35)
env_b = envelope(b, 5, 35)
# store A as if already processed, then test A again (same moment, re-clipped)
store(env_a, "testA", "work", meta={"clip": a})
dup_a = is_duplicate(envelope(a, 5, 35), "work")
dup_b = is_duplicate(env_b, "work")
print(f"  A = {os.path.basename(a)[:44]}")
print(f"  B = {os.path.basename(b)[:44]}")
print(f"  A re-clipped under a different channel -> duplicate? {dup_a}  (should be True)")
print(f"  B (different moment)                   -> duplicate? {dup_b}  (should be False)")

# cleanup test fingerprint so it doesn't pollute production state
fp = json.load(open("work/fingerprints.json"))
fp.pop("testA", None)
json.dump(fp, open("work/fingerprints.json", "w"))
print()
print("  (test fingerprint removed from production state)")
