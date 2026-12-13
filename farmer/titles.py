"""Auto-generate attention-grabbing titles from clip transcripts.

Picks the most energetic, self-contained quote from the spoken words instead
of a generic "BEST MOMENTS" title.
"""
import re

_ENERGY = {"bro", "dude", "what", "wow", "insane", "crazy", "no", "way", "damn",
           "yo", "chat", "look", "watch", "gone", "wrong", "lost", "won", "free",
           "money", "banned", "caught", "exposed", "million", "worst", "best",
           "ever", "never", "why", "how", "stop", "wait", "hello", "haha", "lol"}


def _clean(w):
    return re.sub(r"[^\w'!?%$-]", "", w).strip()


def hook_from_words(words, max_words=9):
    """Return a title hook string, or None if nothing punchy is found."""
    if not words:
        return None
    # split into sentence-ish chunks on pauses
    chunks, cur = [], []
    for w in words:
        token = _clean(w["word"])
        if not token:
            continue
        cur.append((token, w))
        if token.endswith(("!", "?")) or len(cur) >= max_words:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)

    # score sliding windows over each chunk so we can grab the punchy part
    # of a long sentence instead of needing a clean sentence boundary
    best, best_s = None, -1e9
    for chunk in chunks:
        n = len(chunk)
        for size in range(3, max_words + 1):
            for i in range(0, max(1, n - size + 1)):
                window = chunk[i:i + size]
                text = " ".join(t for t, _ in window)
                s = sum(1 for t, _ in window if t.lower().strip("!?") in _ENERGY) * 2
                s += text.count("!") * 1.5 + text.count("?")
                s += 1  # window length is in the sweet spot
                # bonus if the window starts/ends at a sentence boundary
                if i == 0:
                    s += 1
                if i + size >= n:
                    s += 1
                if s > best_s:
                    best, best_s = window, s
    if best is None or best_s <= 0:
        return None

    text = " ".join(t for t, _ in best)
    text = text.strip(",. ")
    if not text:
        return None
    # title-case everything but keep ALL-CAPS emphasis words
    out = []
    for t, _w in best:
        out.append(t.upper() if len(t) <= 3 else t.capitalize())
    return " ".join(out)[:60]
