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


from .pipeline import _relkey, _slug


def _scopes():
    return [
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.force-ssl",
        "https://www.googleapis.com/auth/yt-analytics.readonly",
    ]


def get_service(cfg, force=False, allow_browser=True):
    """YouTube API client. On headless runners (GitHub Actions) use
    allow_browser=False: a missing/invalid token then fails with a clear
    message instead of trying to open a browser that cannot exist."""
    from googleapiclient.discovery import build
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.oauth2.credentials import Credentials

    secrets = cfg["client_secrets"]
    token = cfg["token"]
    creds = None
    if not force and os.path.exists(token) and os.path.getsize(token) > 0:
        try:
            # load with the token's OWN scopes: requesting scopes the user never
            # consented to makes Google reject the refresh with invalid_scope
            creds = Credentials.from_authorized_user_file(token)
        except Exception:
            creds = None  # corrupt/stale token -> re-auth
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            from google.auth.transport.requests import Request
            creds.refresh(Request())
        elif allow_browser:
            flow = InstalledAppFlow.from_client_secrets_file(secrets, _scopes())
            creds = flow.run_local_server(port=0)
        else:
            raise RuntimeError(
                "YouTube credentials missing or invalid on this runner — "
                "re-copy token.json into the YT_TOKEN GitHub secret")
        with open(token, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    return build("youtube", "v3", credentials=creds)


def upload_short(service, path, title, description="", privacy="private", tags=None):
    from googleapiclient.http import MediaFileUpload

    snippet = {
        "title": title[:100],
        "description": description,
        "categoryId": "24",  # Entertainment
    }
    if tags:
        snippet["tags"] = [t[:50] for t in tags]  # YouTube caps tag length at 50 chars
    body = {
        "snippet": snippet,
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


# Release schedule: fixed slots every 6 hours in Caldwell, Idaho local time
# (America/Boise, handles MST/MDT automatically): 6:00 AM, 12:00 PM, 6:00 PM,
# 12:00 AM. The hourly release workflow checks in; the slot guard below does
# the pacing, so GitHub cron lag or hourly reruns can't double-upload.
_RELEASE_HOURS = (0, 6, 12, 18)
_TZ_NAME = "America/Boise"
_META_LAST = "_last_upload"
_META_NEXT = "_next_upload"
_META_DEFER = "_deferred"


def _boise_now():
    from zoneinfo import ZoneInfo
    return datetime.datetime.now(ZoneInfo(_TZ_NAME))


def _ts(iso=None):
    """UTC-naive datetime. `iso` may be naive (treated as Caldwell local) or
    timezone-aware — both normalize to UTC-naive for safe arithmetic."""
    from zoneinfo import ZoneInfo
    if iso is None:
        return _boise_now().astimezone(datetime.timezone.utc).replace(tzinfo=None)
    dt = datetime.datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(_TZ_NAME))
    return dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)


def _next_slot(now):
    """Datetime of the next release slot after `now` (Boise local)."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for h in _RELEASE_HOURS:
        s = day.replace(hour=h)
        if s > now:
            return s
    return day + datetime.timedelta(days=1, hours=_RELEASE_HOURS[0])


def _slot_check(meta):
    """Return (allowed, reason) for uploading right now.

    Slots are 6:00/12:00/18:00/00:00 Caldwell. The hour AFTER each slot also
    counts as a retry window: if the on-slot poke fails, the next hourly poke
    still ships that slot. The 5h guard prevents double uploads within one
    slot (an 18:10 upload makes the 19:10 poke a no-op).
    """
    now = _boise_now()
    now_u = now.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    slot_hours = set()
    for h in _RELEASE_HOURS:
        slot_hours.add(h)
        slot_hours.add((h + 1) % 24)  # retry window hour
    if now.hour not in slot_hours:
        nxt = _next_slot(now)
        return False, (f"outside release slot — uploads go out at 6AM/noon/6PM/midnight "
                       f"Caldwell time; next: {nxt.strftime('%a %I:%M %p')} "
                       f"({nxt.strftime('%I:%M %p').lstrip('0')} Caldwell)")
    # same-slot repeat guard: block only if the last upload already happened
    # inside THIS slot's window (slot hour + retry hour). Uploads from other
    # windows — including forced manual tests — never suppress a slot.
    last = meta.get(_META_LAST)
    if last:
        # _META_LAST is written as UTC-naive (_ts().isoformat()); parse directly
        last_u = datetime.datetime.fromisoformat(last)
        last_local = last_u.replace(tzinfo=datetime.timezone.utc).astimezone(now.tzinfo)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        for h in _RELEASE_HOURS:
            w0 = day.replace(hour=h)
            w1 = w0 + datetime.timedelta(hours=2)
            if w0 <= now < w1 and w0 <= last_local < w1:
                return False, "already uploaded in this slot"
    return True, ""


def _cooldown_left(meta):
    if not meta.get(_META_NEXT):
        return 0.0
    left = (_ts(meta[_META_NEXT]) - _ts()).total_seconds() / 3600.0
    return max(0.0, left)


_STOPWORDS = {"the", "and", "and", "for", "with", "this", "that", "was", "his", "her", "get", "got", "she", "him", "has", "had", "are", "not", "but", "you", "all", "can", "her", "who", "say", "says", "when", "what", "how", "why", "new", "one", "two", "its", "it's"}


def _tag(word):
    t = "".join(c for c in word.lower() if c.isalnum())
    return t if len(t) >= 3 and t not in _STOPWORDS else None


def _tag_list(entry, creator):
    """Shared tag pool for the description hashtags and the snippet tags field."""
    title = (entry.get("title") or "").strip()
    game = entry.get("game")
    collab = entry.get("collab") or []
    tags = ["shorts", "clips", "viral", "funny", "funnymoments"]
    for t in (_tag(creator), *( _tag(n) for n in collab )):
        if t and t not in tags:
            tags.append(t)
    for t in (_tag(game) if game else None,):
        if t and t not in tags:
            tags.append(t)
    for w in title.split():
        t = _tag(w)
        if t and t not in tags:
            tags.append(t)
        if len(tags) >= 15:
            break
    return tags


def build_tags(entry, creator):
    """YouTube snippet tags (search metadata, invisible to viewers)."""
    return _tag_list(entry, creator)


import re as _re

# characters YouTube's API rejects in metadata: control chars, zero-width /
# direction marks, line/paragraph separators, BOM
_BAD_CHARS = _re.compile(
    "[\x00-\x1f\x7f\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u206f\ufeff]")


def _clean_text(s, limit=4500):
    """Make arbitrary transcript text safe for YouTube title/description."""
    s = _BAD_CHARS.sub(" ", str(s or ""))
    s = _re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def build_description(entry, creator, hook=None):
    """Build a Short description with hashtags relevant to the clip."""
    title = _clean_text(entry.get("title"), 100)
    tags = _tag_list(entry, creator)
    lines = []
    collab = entry.get("collab") or []
    if hook:
        lines.append(f'{_clean_text(hook, 200)} - {creator}' + (f" ft. {' & '.join(collab)}" if collab else ""))
    elif title:
        lines.append(title)
    if collab and not hook:
        lines.append(f"ft. {' & '.join(collab)}")
    if entry.get('url'):
        lines.append(f"Source: {creator} • {entry['url']}")
    lines.append("")
    lines.append(" ".join("#" + t for t in tags))
    return _clean_text("\n".join(lines))


from . import engine


def retry_draft(root, ledger):
    from . import notifier, tiktok
    if not root.get('tiktok',{}).get('enabled'):
        return
    jobs = ledger.setdefault('_drafts',{})
    for key,job in list(jobs.items()):
        if job['attempts']>=3 or job['retry']>engine.time.time():
            continue
        try:
            tiktok.post_video(root,key,job['caption'])
        except Exception as exc:
            job['attempts'] += 1
            job['retry'] = engine.time.time()+3600*job['attempts']
            msg = f"Draft attempt {job['attempts']}/3 failed ({type(exc).__name__}) {key}"
        else:
            del jobs[key]
            msg = 'Draft submitted: '+key+'\n'+job['caption'][:150]
        engine.store('upload_state',ledger)
        notifier.notify_tiktok(root.get('notify',{}),msg)
        break


def release_one(upload_cfg, root, force=False):
    """Upload the oldest pending clip if we're inside a release slot.

    Returns status string. Slot check runs FIRST (cheap): off-slot calls exit
    in milliseconds without touching the queue or doing any work.
    """
    from .pipeline import backfill_queue
    state_p = os.path.join(root["work_dir"], "upload_state.json")
    ledger = {}
    if os.path.exists(state_p):
        with open(state_p) as f:
            ledger = json.load(f)
    meta = {k: v for k, v in ledger.items() if k.startswith("_")}

    if ledger.get('_paused'):
        return 'Paused'
    retry_draft(root,ledger)
    ok, reason = _slot_check(meta)
    if not ok and not force:
        return reason

    # metadata (title/game/creator) lives in the farm state; index it by output path
    farm_state_p = os.path.join(root["work_dir"], "state.json")
    meta_by_path = {}
    if os.path.exists(farm_state_p):
        with open(farm_state_p) as f:
            farm_state = json.load(f)
        for creator, cids in farm_state.items():
            for e in cids.values():
                for p in e.get("paths") or e.get("clips") or []:
                    if isinstance(p, list):
                        p = p[0]  # legacy [path, hook] pair
                    if isinstance(p, str):
                        meta_by_path[_relkey(p)] = dict(e, creator=e.get("creator",creator))

    import glob
    files = sorted(glob.glob(os.path.join(root["out_dir"], "*", "*.mp4")))
    def candidates(paths):
        now = engine.time.time()
        return [p for p in paths if engine.eligible(_relkey(p),ledger,now)
                and now-meta_by_path.get(_relkey(p),{}).get('staged',now)<7*86400]
    pending = candidates(files)
    if not pending:
        backfill_queue(root, min_pending=1)
        pending = candidates(sorted(glob.glob(os.path.join(root['out_dir'],'*','*.mp4'))))
    if not pending:
        return 'nothing eligible'
    pending = engine.rank(pending,meta_by_path,ledger,_relkey)
    path = pending[0]
    entry = meta_by_path.get(_relkey(path)) or ledger.get(_relkey(path), {})
    name_map = {_slug(ch["name"]): ch["name"] for ch in root["channels"]}
    folder = os.path.basename(os.path.dirname(path))
    creator = entry.get("creator") or name_map.get(folder, folder)
    entry.setdefault("title", "")
    hook = next((v for k,v in (entry.get('hooks') or {}).items() if os.path.basename(k)==os.path.basename(path)),None)
    if hook:
        title = _clean_text(f'"{hook}" - {creator} #shorts', 100)
    else:
        title = _clean_text(root.get("title_template", "{creator} BEST MOMENTS #shorts").format(creator=creator), 100)
    description = build_description(entry, creator, hook=hook)

    service = get_service(upload_cfg, allow_browser=False)
    try:
        url = upload_short(service, path, title, description=description,
                           privacy=root.get("upload", {}).get("privacy", "private"),
                           tags=build_tags(entry, creator))
    except Exception as e:
        # defer this clip so one bad clip can't wedge the whole queue:
        # skipped for 48h, then it gets another chance
        ledger.setdefault(_META_DEFER, {})[_relkey(path)] = _ts().isoformat(timespec="seconds")
        with open(state_p, "w") as f:
            json.dump(ledger, f, indent=2)
        raise RuntimeError(f"{os.path.basename(path)} deferred (will retry in 48h): {e}") from e

    key = _relkey(path)
    ledger[key] = url
    ledger.setdefault('_features',{})[engine.video_id(url)] = [entry.get('game'),int(entry.get('duration') or 0)//10,bool(hook),_boise_now().hour//6]
    nxt = _next_slot(_boise_now())
    ledger[_META_LAST] = _ts().isoformat(timespec='seconds')
    ledger[_META_NEXT] = nxt.isoformat(timespec='seconds')
    ledger.get(_META_DEFER,{}).pop(key,None)
    if root.get('tiktok',{}).get('enabled'):
        ledger.setdefault('_drafts',{})[key] = dict(caption=title+'\n'+description,attempts=0,retry=0)
    engine.store('upload_state',ledger)
    retry_draft(root,ledger)
    tt_status = ' • TikTok queued' if key in ledger.get('_drafts',{}) else ''
    return (f"uploaded {creator} • {entry.get('duration','?')}s • score {entry.get('score','?')} • {os.path.basename(path)} -> {url} "
            f"(next release: {nxt.strftime('%a %I:%M %p').lstrip('0')} Caldwell time){tt_status}")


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
