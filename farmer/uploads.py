"""Upload helpers.

- YouTube: real upload via YouTube Data API (OAuth desktop flow).
- Pacing: `release_one` uploads at most 1 clip per randomized 4-6h window so
  the channel never looks like a spam uploader. An hourly scheduled task calls
  `run.py upload` and the cooldown decides when a video actually ships.
- TikTok/others: manual for now — TikTok's Content Posting API requires an
  approved developer app, so clips are staged in clips/ ready to drag-and-drop.
"""
import datetime
import json
import os
import random

from .pipeline import _slug


def _scopes():
    return [
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.force-ssl",
    ]


def get_service(cfg):
    from googleapiclient.discovery import build
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.oauth2.credentials import Credentials

    secrets = cfg["client_secrets"]
    token = cfg["token"]
    creds = None
    if os.path.exists(token) and os.path.getsize(token) > 0:
        try:
            creds = Credentials.from_authorized_user_file(token, _scopes())
        except Exception:
            creds = None  # corrupt/stale token -> re-auth
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            from google.auth.transport.requests import Request
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(secrets, _scopes())
            creds = flow.run_local_server(port=0)
        with open(token, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    return build("youtube", "v3", credentials=creds)


def upload_short(service, path, title, description="", privacy="private"):
    from googleapiclient.http import MediaFileUpload

    body = {
        "snippet": {
            "title": title[:100],
            "description": description,
            "categoryId": "24",  # Entertainment
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(path, chunksize=8 * 1024 * 1024, resumable=True)
    req = service.videos().insert(part="snippet,status", body=body, media_body=media)
    while True:
        status, resp = req.next_chunk()
        if resp and "id" in resp:
            return f"https://youtube.com/watch?v={resp['id']}"
        if not status:
            continue
    raise RuntimeError("upload failed")


_COOLDOWN_MIN_H = 4.0   # anti-spam pacing: next upload after 4-6h (randomized)
_COOLDOWN_MAX_H = 6.0
_META_LAST = "_last_upload"
_META_NEXT = "_next_upload"


def _ts(iso=None):
    return (datetime.datetime.now() if iso is None
            else datetime.datetime.fromisoformat(iso))


def _cooldown_left(meta):
    if not meta.get(_META_NEXT):
        return 0.0
    left = (_ts(meta[_META_NEXT]) - _ts()).total_seconds() / 3600.0
    return max(0.0, left)


_STOPWORDS = {"the", "and", "and", "for", "with", "this", "that", "was", "his", "her", "get", "got", "she", "him", "has", "had", "are", "not", "but", "you", "all", "can", "her", "who", "say", "says", "when", "what", "how", "why", "new", "one", "two", "its", "it's"}


def _tag(word):
    t = "".join(c for c in word.lower() if c.isalnum())
    return t if len(t) >= 3 and t not in _STOPWORDS else None


def build_description(entry, creator, hook=None):
    """Build a Short description with hashtags relevant to the clip."""
    title = (entry.get("title") or "").strip()
    game = entry.get("game")
    tags = ["shorts", "clips", "viral", "funny", "funnymoments"]
    for t in (_tag(creator), _tag(game) if game else None):
        if t and t not in tags:
            tags.append(t)
    for w in title.split():
        t = _tag(w)
        if t and t not in tags:
            tags.append(t)
        if len(tags) >= 12:
            break
    lines = []
    if hook:
        lines.append(f'{hook} - {creator}')
    elif title:
        lines.append(title)
    lines.append(f"{creator} best moments! Watch till the end")
    lines.append("")
    lines.append(" ".join("#" + t for t in tags))
    return "\n".join(lines)


def release_one(upload_cfg, root, force=False):
    """Upload the oldest pending clip if the cooldown allows. Returns status string."""
    from .pipeline import backfill_queue
    """Upload the oldest pending clip if the cooldown allows. Returns status string."""
    state_p = os.path.join(root["work_dir"], "upload_state.json")
    ledger = {}
    if os.path.exists(state_p):
        with open(state_p) as f:
            ledger = json.load(f)
    meta = {k: v for k, v in ledger.items() if k.startswith("_")}

    # metadata (title/game/creator) lives in the farm state; index it by output path
    farm_state_p = os.path.join(root["work_dir"], "state.json")
    meta_by_path = {}
    if os.path.exists(farm_state_p):
        with open(farm_state_p) as f:
            farm_state = json.load(f)
        for creator, cids in farm_state.items():
            for e in cids.values():
                for p in e.get("paths") or e.get("clips") or []:
                    meta_by_path[p] = {"title": e.get("title"), "game": e.get("game"), "creator": e.get("creator", creator)}

    import glob
    files = sorted(glob.glob(os.path.join(root["out_dir"], "*", "*.mp4")))
    pending = [p for p in files if p not in ledger]
    if not pending:
        # queue empty: go back through older viral clips before giving up
        print("queue empty -> backfilling from older top clips...")
        backfill_queue(root, min_pending=1)
        import glob as _g
        files = sorted(_g.glob(os.path.join(root["out_dir"], "*", "*.mp4")))
        pending = [p for p in files if p not in ledger]
    if not pending:
        return "nothing pending — even the backfill found nothing new"

    left = _cooldown_left(meta)
    if left > 0 and not force:
        return f"cooldown: next upload in {left:.1f}h"

    path = pending[0]
    entry = meta_by_path.get(path) or ledger.get(path, {})
    name_map = {_slug(ch["name"]): ch["name"] for ch in root["channels"]}
    folder = os.path.basename(os.path.dirname(path))
    creator = entry.get("creator") or name_map.get(folder, folder)
    entry.setdefault("title", "")
    hook = (entry.get("hooks") or {}).get(path)
    if hook:
        title = f'"{hook}" - {creator} #shorts'[:100]
    else:
        title = root.get("title_template", "{creator} BEST MOMENTS #shorts").format(creator=creator)
    description = build_description(entry, creator, hook=hook)

    service = get_service(upload_cfg)
    url = upload_short(service, path, title, description=description, privacy=root.get("upload", {}).get("privacy", "private"))

    # mirror to TikTok if configured (same clip, same caption)
    tt_status = ""
    if root.get("tiktok", {}).get("enabled"):
        try:
            from . import notifier, tiktok
            tiktok.post_video(root, path, f"{title}\n\n{description}")
            tt_status = " + TikTok"
            notifier.notify_tiktok(root.get("notify", {}),
                                   f"posted to TikTok inbox: {os.path.basename(path)}")
        except Exception as e:
            print(f"  !! TikTok post failed: {e}")
            tt_status = " (TikTok FAILED)"
            try:
                from . import notifier
                notifier.notify_tiktok(root.get("notify", {}),
                                       f"post FAILED for {os.path.basename(path)} — {e}")
            except Exception:
                pass

    ledger[path] = url
    delay_h = random.uniform(_COOLDOWN_MIN_H, _COOLDOWN_MAX_H)
    ledger[_META_LAST] = _ts().isoformat(timespec="seconds")
    ledger[_META_NEXT] = (_ts() + datetime.timedelta(hours=delay_h)).isoformat(timespec="seconds")
    with open(state_p, "w") as f:
        json.dump(ledger, f, indent=2)
    return f"uploaded {os.path.basename(path)} -> {url} (next release in {delay_h:.1f}h){tt_status}"


def upload_all_clips(cfg):
    import glob

    from .config import load_config
    root = load_config()
    name_map = {_slug(ch["name"]): ch["name"] for ch in root["channels"]}
    out_dir = root["out_dir"]
    service = get_service(cfg)
    privacy = root.get("upload", {}).get("privacy", "private")
    tmpl = root.get("title_template", "{creator} BEST MOMENTS #shorts")

    files = sorted(glob.glob(os.path.join(out_dir, "*", "*.mp4")))
    state_p = os.path.join(root["work_dir"], "upload_state.json")
    import json
    uploaded = {}
    if os.path.exists(state_p):
        with open(state_p) as f:
            uploaded = json.load(f)
    n_new = 0
    for path in files:
        if path in uploaded:
            continue
        n_new += 1
        folder = os.path.basename(os.path.dirname(path))
        creator = name_map.get(folder, folder)
        title = tmpl.format(creator=creator)
        url = upload_short(service, path, title, privacy=privacy)
        uploaded[path] = url
        with open(state_p, "w") as f:
            json.dump(uploaded, f, indent=2)
        print(f"uploaded {path} -> {url}")
    return n_new
