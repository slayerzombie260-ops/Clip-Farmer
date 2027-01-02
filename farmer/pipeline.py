"""Pipeline: fetch sources -> cut highlights -> caption -> render 9:16."""
import json
import os
import shutil
import sys

from . import captions, clips, dedupe, downloader, highlights, render, smartcrop, titles


def _load_state(work_dir):
    p = os.path.join(work_dir, "state.json")
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_state(work_dir, state):
    os.makedirs(work_dir, exist_ok=True)
    with open(os.path.join(work_dir, "state.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def _slug(s):
    keep = [c if c.isalnum() else "-" for c in s.lower()]
    slug = "".join(keep).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug[:60]


def _collab_matches(text, cfg, own_name):
    """Return other pool streamers mentioned in `text` (clip titles, stream
    audio, VOD titles). Collab clips pull two fanbases at once, so they get
    selection priority and cross-creator tags."""
    if not text:
        return []
    t = text.lower()
    out = []
    for ch in cfg["channels"]:
        name = ch["name"]
        if name == own_name:
            continue
        variants = [name.lower(), name.lower().replace(" ", "")]
        slug = ch.get("url", "").rstrip("/").split("/")[-1].lower()
        if slug:
            variants.append(slug)
        variants += [a.lower() for a in ch.get("aliases", [])]
        words = name.lower().split()
        if len(words) > 2:  # "Los Pollos TV" -> also match "los pollos"/"lospollos"
            variants.append(" ".join(words[:2]))
            variants.append("".join(words[:2]))
        for variant in variants:
            if variant and variant in t and name not in out:
                out.append(name)
    return out


def _collab_from_words(words, cfg, own_name):
    """Collab detection from clip transcript words."""
    return _collab_matches(" ".join(w["word"] for w in words or []), cfg, own_name)


from . import engine, radar

def process_clip(vod_path, hl, creator, video_id, idx, cfg, out_dir):
    """Cut one highlight, dedupe-check it, transcribe, caption, render.

    Returns (output_path, hook) or (None, reason) if skipped as a duplicate."""
    work = os.path.join(cfg["work_dir"], f"{video_id}_clip{idx}")
    os.makedirs(work, exist_ok=True)

    # duplicate-moment guard: same stream moment clipped by several channels
    dd_cfg = cfg.get("dedupe", {})
    if dd_cfg.get("enabled", True):
        env = dedupe.envelope(vod_path, hl["start"], hl["end"])
        if dedupe.is_duplicate(env, cfg["work_dir"], dd_cfg.get("threshold", 0.85)):
            shutil.rmtree(work, ignore_errors=True)
            print(f"      skipped: duplicate moment")
            return None, "duplicate", None

    clip_cfg = cfg.get("captions", {})
    ass_path = None
    words = []
    hook = None
    if clip_cfg.get("enabled", True):
        wav = os.path.join(work, "seg.wav")
        render.cut_audio(vod_path, hl["start"], hl["end"], wav)
        sys.stderr.write(f"    transcribing clip {idx}...\n")
        words = captions.transcribe_words(wav, clip_cfg.get("model", "small"))
        words = engine.trim(hl, words)
        hook = titles.hook_from_words(words)

    hook_text = hook or f"{creator} BEST MOMENTS" if cfg.get("hook_text", True) else None

    # default: titlecard (AI-clipper) format — full frame over blurred fill,
    # big top title, no captions. "stacked" = facecam strip + gameplay strip
    # (for gameplay clips), "camera" = classic face crop.
    layout = (cfg.get("render", {}) or {}).get("layout", "auto")
    _no_gameplay = ("just chatting", "irl", "music", "chatting", "podcast")
    game_name = (hl.get("game") if isinstance(hl, dict) else None) or ""
    stacked_wanted = layout == "stacked" or (
        layout == "auto" and bool(game_name)
        and not any(k in game_name.lower() for k in _no_gameplay)
    )

    x_center = None
    face_box = None
    if cfg.get("smart_render", {}).get("face_tracking", True):
        x_center = smartcrop.detect_face_x(vod_path, hl["start"], hl["end"])
        if isinstance(x_center,tuple):
            stacked_wanted=False
        if stacked_wanted or layout == "titlecard":
            face_box = smartcrop.detect_face_box(vod_path, hl["start"], hl["end"])

    mv = None
    ass_path = None
    if layout == "titlecard":
        # karaoke captions just below screen-center (reference-style), no hook overlay
        if words:
            ass_path = captions.build_ass(
                words,
                os.path.join(os.path.dirname(vod_path), f"{video_id}_clip{idx}.ass"),
                max_words=clip_cfg.get("max_words", 4),
                position="bottom",
                clip_start=0.0,
                clip_end=hl["end"] - hl["start"],
                margin_v=420,
            )
    else:
        if words:
            # stacked layout: captions ride the seam between cam and game bands
            mv = render.GAME_H - 60 if face_box or isinstance(x_center,tuple) else 355
        ass_path = captions.build_ass(
            words,
            os.path.join(os.path.dirname(vod_path), f"{video_id}_clip{idx}.ass"),
            max_words=clip_cfg.get("max_words", 4),
            position=clip_cfg.get("position", "bottom"),
            clip_start=0.0,  # transcript times are already clip-relative
            clip_end=hl["end"] - hl["start"],
            hook_text=hook_text, margin_v=mv,
        )

    out_path = os.path.join(out_dir, _slug(creator), f"{video_id}_clip{idx}.mp4")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    temporary = os.path.join(work,"rendering.mp4")
    render.render_clip(vod_path, hl["start"], hl["end"], temporary,
                       ass_path=ass_path, x_center=x_center,
                       loudnorm=cfg.get("smart_render", {}).get("loudnorm", True),
                       layout="stacked" if stacked_wanted and face_box else ("camera" if layout == "auto" else layout),
                       face_box=face_box,
                       title_text=hook or creator)
    try:
        engine.validate(temporary)
        os.replace(temporary, out_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    if hl.get('source'):
        engine.record(cfg,creator,hl['source'],hl,words)
    if dd_cfg.get("enabled", True):
        dedupe.store(env, f"{video_id}_{idx}", cfg["work_dir"],
                     {"creator": creator, "hook": hook})

    shutil.rmtree(work, ignore_errors=True)
    if ass_path and os.path.exists(ass_path):
        os.unlink(ass_path)
    return out_path, hook, _collab_from_words(words, cfg, creator)


def _mark_done(state, work_dir, name, cid, c, made, hooks=None, collab=None):
    state.setdefault(name, {})[cid] = {
        **{k:c[k] for k in ('created','velocity','staged','views','duration','trend','url') if k in c},
        "title": c["title"], "clips": made,
        "game": c.get("game"), "creator": name,
        "paths": made,
        "hooks": hooks or {},
        "collab": collab or [],
    }
    _save_state(work_dir, state)


def _delete_download(work_dir, cid):
    for ext in ("mp4", "mkv", "webm"):
        p = os.path.join(work_dir, f"{cid}.{ext}")
        if os.path.exists(p):
            os.unlink(p)


def _relkey(p):
    """Normalize a clip path to a repo-relative forward-slash key so the
    ledger matches on any machine (Windows local, Linux cloud)."""
    try:
        r = os.path.relpath(p, os.getcwd())
    except ValueError:
        r = p
    return r.replace("\\", "/")


def _pending_paths(cfg):
    """Rendered clips that haven't been uploaded yet (the release queue)."""
    import glob
    ledger_p = os.path.join(cfg["work_dir"], "upload_state.json")
    ledger = {}
    if os.path.exists(ledger_p):
        with open(ledger_p) as f:
            ledger = json.load(f)
    files = glob.glob(os.path.join(cfg["out_dir"], "*", "*.mp4"))
    return [f for f in sorted(files) if engine.eligible(_relkey(f),ledger,engine.time.time())]


def backfill_queue(cfg, min_pending=None, only_channel=None):
    """If the release queue is thin, look back at OLDER viral clips.

    First tries the channel's configured period, then falls back to ALL_TIME
    so there is always something processed and waiting for the paced releaser.
    Returns list of produced clip paths.
    """
    if min_pending is None:
        min_pending = cfg.get("min_queue", 3)
    made = []
    need = min_pending - len(_pending_paths(cfg))
    if need <= 0:
        return made
    work_dir = cfg["work_dir"]
    state = _load_state(work_dir)
    hooks = {}

    # radar mode: an empty queue farms the hottest proven moment's creator
    targets = radar._load_queue(cfg).get('queue',[]) if cfg.get('radar',{}).get('mode')=='radar' else []
    # higher-priority channels get first pick at the queue
    import random
    channels = list(cfg['channels'])
    random.shuffle(channels)
    channels.sort(key=lambda c: not any(q['creator']==c['name'] for q in targets))
    for ch in channels:
        name = ch["name"]
        if only_channel and only_channel.lower() not in name.lower():
            continue
        if need <= 0:
            break
        url = ch["url"]
        if "twitch.tv" not in url:
            continue  # backfill only supports twitch top-clips for now
        login = url.rstrip("/").split("/")[-1]
        period0 = ch.get("period", "LAST_MONTH")
        periods = [period0] + (["ALL_TIME"] if period0 != "ALL_TIME" else [])
        for period in periods:
            try:
                items = clips.top_clips(login, limit=15, period=period)
            except Exception as e:
                print(f"  !! backfill list failed for {name} ({period}): {e}")
                continue
            unseen = [c for c in items if str(c["id"]) not in state.get(name, {})]
            # collab clips (pool streamers mentioned in the title) jump the line
            unseen.sort(key=lambda c: -len(_collab_matches(c.get("title"), cfg, name)))
            for c in unseen:
                if need <= 0:
                    break
                cid = str(c["id"])
                print(f"  backfill [{c.get('views', '?')} views, {period}] {c['title'][:55]}")
                try:
                    vod_path = downloader.download_video(c["url"], work_dir, cid)
                    spots = highlights.find_highlights(
                        vod_path, c.get("duration"), clip_length=cfg["clip_length"],
                        n_clips=1, min_gap=1)
                    for hl in spots:
                        hl['game'], hl['source'] = c.get('game'), c
                    for i, hl in enumerate(spots):
                        out, _hook, _collab = process_clip(vod_path, hl, name, cid, i, cfg, cfg["out_dir"])
                        if not out:
                            continue
                        made.append(out)
                        need -= 1
                        print(f"      -> {out}")
                    if spots and out:
                        _mark_done(state,work_dir,name,cid,c,[out],{out:_hook} if _hook else {},collab=_collab)
                except Exception as e:
                    print(f"  !! backfill failed on {cid}: {e}")
                finally:
                    _delete_download(work_dir, cid)
            if need <= 0:
                break
    return made


def farm_clips(cfg, only_channel=None):
    """Top-clips mode: pull already-viral clips (Twitch most-viewed), convert + caption.

    Radar mode: when config radar.mode == 'radar' and the clipper radar has
    queued proven bangers, farm the hottest one's creator first. Set
    radar.mode to 'fresh' to go back to plain newest-clip farming.

    Returns the list of produced clip paths."""
    results = []
    out_dir = cfg["out_dir"]
    work_dir = cfg["work_dir"]
    state = _load_state(work_dir)

    targets = radar._load_queue(cfg).get('queue',[]) if cfg.get('radar',{}).get('mode')=='radar' else []
    limit = max(0, min(6,cfg.get("min_queue",12)-len(_pending_paths(cfg))))
    if not limit:
        if targets and len(_pending_paths(cfg))<16:
            limit=1
        else:
            return []
    # higher-priority channels get farmed first (and their clips land earlier
    # in the release queue)
    import random
    channels = list(cfg['channels'])
    random.shuffle(channels)
    channels.sort(key=lambda c: not any(q['creator']==c['name'] for q in targets))
    for ch in channels:
        name = ch["name"]
        if only_channel and only_channel.lower() not in name.lower():
            continue
        print(f"== {name} ==")
        url = ch["url"]
        try:
            if "twitch.tv" in url:
                login = url.rstrip("/").split("/")[-1]
                items = clips.top_clips(login, limit=ch.get("clips", 5),
                                        period=ch.get("period", "LAST_MONTH"))
            else:  # youtube / direct playlist
                items = downloader.list_recent_videos(url, ch.get("clips", 5))
        except Exception as e:
            print(f"  !! could not list clips for {name}: {e}")
            continue
        relevant = [q for q in targets if q['creator']==name]
        items.sort(key=lambda c:max((engine.match(q,c['title']) for q in relevant),default=0),reverse=True)
        before = len(results)
        for c in items:
            if len(results)>=limit:
                return results
            if len(results)-before>=2:
                break
            cid = str(c["id"])
            if cid in state.get(name, {}):
                print(f"  - [{c.get('views', '?')} views] {c['title'][:55]} (done)")
                continue
            print(f"  + [{c.get('views', '?')} views] {c['title'][:55]}")
            try:
                vod_path = downloader.download_video(c["url"], work_dir, cid)
                spots = highlights.find_highlights(
                    vod_path, c.get("duration"), clip_length=cfg["clip_length"],
                    n_clips=1, min_gap=1)
                for hl in spots:
                    hl['game'], hl['source'] = c.get('game'), c
                made, hooks, collabs = [], {}, {}
                for i, hl in enumerate(spots):
                    out, hook, collab = process_clip(vod_path, hl, name, cid, i, cfg, out_dir)
                    if not out:
                        continue
                    made.append(out)
                    results.append(out)
                    if hook:
                        hooks[out] = hook
                    if collab:
                        collabs[out] = collab
                    print(f"      -> {out}")
                if made:
                    _mark_done(state, work_dir, name, cid, c, made, hooks,
                               collab=next(iter(collabs.values()), None))
                else:
                    state.setdefault(name, {})[cid] = {
                        "title": c["title"], "clips": [], "skipped": "duplicate"}
                    _save_state(work_dir, state)
            except Exception as e:
                print(f"  !! failed on {cid}: {e}")
            finally:
                _delete_download(work_dir, cid)

    # top the queue back up (digs into ALL_TIME if needed)
    made = backfill_queue(cfg, only_channel=only_channel)
    results.extend(made)
    return results


def farm(cfg, only_channel=None):
    """VOD mode: download full streams and mine them for highlights.

    Returns the list of produced clip paths."""
    results = []
    """VOD mode: download full streams and mine them for highlights."""
    out_dir = cfg["out_dir"]
    work_dir = cfg["work_dir"]
    state = _load_state(work_dir)
    hl_cfg = cfg.get("highlights", {})

    for ch in cfg["channels"]:
        name = ch["name"]
        if only_channel and only_channel.lower() not in name.lower():
            continue
        print(f"== {name} ==")
        try:
            videos = downloader.list_recent_videos(ch["url"], ch.get("videos", 2))
        except Exception as e:
            print(f"  !! could not list videos for {ch['url']}: {e}")
            continue
        for v in videos:
            vid = str(v["id"])
            if vid in state.get(name, {}):
                print(f"  - {v['title'][:60]} (already processed)")
                continue
            print(f"  + {v['title'][:60]}")
            try:
                vod_path = downloader.download_video(v["url"], work_dir, vid)
                spots = highlights.find_highlights(
                    vod_path, v.get("duration") or 0,
                    clip_length=cfg["clip_length"],
                    n_clips=cfg["clips_per_video"],
                    min_gap=hl_cfg.get("min_gap", 90),
                )
                made, hooks = [], {}
                for i, hl in enumerate(spots):
                    out, hook, collab = process_clip(vod_path, hl, name, vid, i, cfg, out_dir)
                    if not out:
                        continue
                    made.append(out)
                    results.append(out)
                    if hook:
                        hooks[out] = hook
                    print(f"      clip {i}: {out}")
                if made:
                    _mark_done(state, work_dir, name, vid, v, made, hooks,
                               collab=collab)
                else:
                    state.setdefault(name, {})[vid] = {"title": v["title"], "clips": []}
                    _save_state(work_dir, state)
            except Exception as e:
                print(f"  !! failed on {vid}: {e}")
            finally:
                _delete_download(work_dir, vid)
    return results
