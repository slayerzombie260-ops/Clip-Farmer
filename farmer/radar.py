"""Clipper radar v1 (YouTube side): watch big clipper channels on YouTube,
spot videos that are already proving popular, and steer the farm toward the
underlying creators so we re-render proven moments instead of hoping.

Uses plain YouTube RSS feeds (free, no API quota):
  https://www.youtube.com/feeds/videos.xml?channel_id=UC...

Config (config.yaml):
  radar:
    mode: radar          # radar | fresh  (fresh = old behavior, newest clips)
    min_views: 20000     # proof bar: only videos with at least this many views
    max_age_hours: 96    # ...and no older than this
    max_per_run: 3       # stop after queueing this many per scan
    channels:            # each entry maps a clipper channel to our creator
      - name: "Example Clips"
        url: "https://www.youtube.com/@ExampleClips"   # or channel/UC...
        creator: "Joe Bart"                            # our config.yaml creator name

Queue lives in work/radar.json. The farm consumes one entry per run: it farms
the matched creator's current top Twitch clips, which are exactly the moments
the clippers just proved have demand.
"""
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

ATOM = "http://www.w3.org/2005/Atom"
MEDIA = "http://search.yahoo.com/mrss/"
_UA = {"User-Agent": "Mozilla/5.0 (compatible; ClipFarmer/1.0)"}


def _queue_path(cfg):
    return os.path.join(cfg.get("work_dir", "work"), "radar.json")


def _load_queue(cfg):
    p = _queue_path(cfg)
    if os.path.exists(p):
        try:
            return json.load(open(p))
        except json.JSONDecodeError:
            pass
    return {"seen": [], "queue": []}


def _save_queue(cfg, data):
    json.dump(data, open(_queue_path(cfg), "w"), indent=2)


def _resolve_channel_id(url_or_id):
    """Accept a UC... channel id, a /channel/UC... URL, or an @handle URL."""
    u = (url_or_id or "").strip()
    m = re.search(r"(UC[\w-]{20,})", u)
    if m:
        return m.group(1)
    handle = u[1:] if u.startswith("@") else u.rstrip("/").split("/@")[-1].split("/")[0]
    if not handle:
        return None
    req = urllib.request.Request(f"https://www.youtube.com/@{handle}", headers=_UA)
    html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    m = re.search(r'"channelId":"(UC[\w-]{20,})"', html) or re.search(r"channel/(UC[\w-]{20,})", html)
    return m.group(1) if m else None


def _parse_feed(channel_id):
    """Return entries: [{video_id, title, views, published(datetime utc)}]."""
    req = urllib.request.Request(
        f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}", headers=_UA)
    root = ET.fromstring(urllib.request.urlopen(req, timeout=20).read())
    out = []
    for e in root.findall(f"{{{ATOM}}}entry"):
        vid = (e.findtext("{http://www.youtube.com/xml/schemas/2015}videoId") or "")
        title = (e.findtext(f"{{{ATOM}}}title") or "").strip()
        pub = e.findtext(f"{{{ATOM}}}published") or ""
        try:
            published = datetime.fromisoformat(pub.replace("Z", "+00:00"))
        except ValueError:
            published = datetime.now(timezone.utc)
        stats = e.find(f"{{{MEDIA}}}community/{{{MEDIA}}}statistics")
        views = int(stats.get("views", "0")) if stats is not None else 0
        out.append({"video_id": vid, "title": title, "views": views,
                    "published": published})
    return out


def scan(cfg):
    """Scan all configured clipper channels, queue proven bangers.
    Safe to run often; skips already-seen videos."""
    r_cfg = (cfg.get("radar") or {})
    channels = r_cfg.get("channels") or []
    if not channels:
        print("radar: no channels configured — nothing to scan")
        return []
    min_views = int(r_cfg.get("min_views", 20000))
    max_age = timedelta(hours=int(r_cfg.get("max_age_hours", 96)))
    max_add = int(r_cfg.get("max_per_run", 3))
    data = _load_queue(cfg)
    added = []
    now = datetime.now(timezone.utc)

    # Discovery is read-only. Only an approved channel can enter farm_clips.
    from .clips import top_clips
    data['discovery']=[]
    for name,login in cfg.get('discovery',{}).items():
        try:
            for item in top_clips(login,limit=2,period='LAST_DAY'):
                data['discovery'].append(dict(creator=name,title=item['title'],views=item['views'],url=item['url']))
        except Exception as exc:
            print('Discovery unavailable',name,type(exc).__name__)
    data['discovery'].sort(key=lambda v:-v['views'])
    for ch in channels:
        name = ch.get("name") or ch.get("url")
        creator = ch.get("creator")
        try:
            cid = _resolve_channel_id(ch.get("url", ""))
            if not cid:
                print(f"radar: !! could not resolve channel id for {name}")
                continue
            entries = _parse_feed(cid)
        except Exception as e:
            print(f"radar: !! feed failed for {name}: {e}")
            continue
        for v in entries:
            if v["video_id"] in data["seen"]:
                continue
            age = now - v['published']
            if age > max_age or v['views'] < min_views:
                continue
            if creator and len(data["queue"]) < 200:
                data["seen"].append(v["video_id"])
                data["queue"].append({
                    "video_id": v["video_id"], "title": v["title"],
                    "views": v["views"], "creator": creator,
                    "published": v["published"].timestamp(), "channel": name, "age_hours": int(age.total_seconds() // 3600),
                })
                added.append((creator, v["title"], v["views"]))
            if len(added) >= max_add:
                break
        if len(added) >= max_add:
            break

    data['seen'] = list(dict.fromkeys(data['seen']))[-2000:]
    data['queue'] = [q for q in data['queue'] if now.timestamp()-q.get('published',0) <= max_age.total_seconds()]
    data['queue'].sort(key=lambda q: -q['views']/max(1,(now.timestamp()-q['published'])/3600))
    _save_queue(cfg,data)
    print('Radar added',len(added),'moments')
    return added
