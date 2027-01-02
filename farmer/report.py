"""Weekly retention report.

Pulls the past 7 days of uploads from the channel, fetches per-video views
and average view percentage from the YouTube Analytics API, and texts a
top/bottom scoreboard via ntfy. Runs Sundays (report.yml) and on demand:
    python run.py report
"""
import datetime
import os

from .uploads import _scopes


def _analytics_service(cfg):
    from googleapiclient.discovery import build
    from google.oauth2.credentials import Credentials

    creds = Credentials.from_authorized_user_file(cfg["token"])  # token's own scopes
    return build("youtubeAnalytics", "v2", credentials=creds)


def _titles(cfg, video_ids):
    from .uploads import get_service
    if not video_ids:
        return {}
    yt = get_service(cfg)
    out = {}
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i:i + 50]
        resp = yt.videos().list(part="snippet", id=",".join(chunk)).execute()
        for v in resp.get("items", []):
            out[v["id"]] = v["snippet"]["title"]
    return out


def build_report(cfg, days=7):
    """Return (message, ok). ok=False means auth/scope trouble."""
    now = datetime.datetime.now(datetime.timezone.utc)
    start = (now - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
    end = now.strftime("%Y-%m-%d")

    from .uploads import get_service
    up = cfg["upload"]
    yt = get_service(up)

    # last `days` days of the channel's uploads
    me = yt.channels().list(part="contentDetails,snippet", mine=True).execute()
    chans = me.get("items", [])
    if not chans:
        return ("[Report] could not read channel — token may be stale", False)
    uploads_pl = chans[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    vids, page = [], None
    while True:
        kw = {"part": "snippet,contentDetails", "playlistId": uploads_pl, "maxResults": 50}
        if page:
            kw["pageToken"] = page
        resp = yt.playlistItems().list(**kw).execute()
        for it in resp.get("items", []):
            sn = it["snippet"]
            if sn["publishedAt"][:10] >= start:
                vids.append((sn["title"], it["contentDetails"]["videoId"]))
        page = resp.get("nextPageToken")
        if not page:
            break
    if not vids:
        return (f"[Report] no uploads in the last {days} days", True)

    ya = _analytics_service(up)
    # NOTE: bulk dimensions=video queries return 400 for this channel, so we
    # query each video individually with filters=video==ID (small N, fine).
    from . import engine
    scores = engine.load('scores')
    scored = []
    scope_err = None
    for title, vid in vids:
        try:
            r = ya.reports().query(
                ids="channel==MINE", startDate=start, endDate=end,
                metrics="views,averageViewPercentage,subscribersGained,shares,comments,likes",
                filters=f"video=={vid}",
            ).execute()
            rows = r.get("rows", [])
            if not rows:
                continue
            sample = engine.load('pulse').get(vid,{}).get('day')
            result = engine.performance(rows[0])
            if result is not None and sample is not None:
                import math
                result += 25*(min(1,math.log10(1+sample)/5)-min(1,math.log10(1+rows[0][0])/5))
            if result is None:
                continue
            scores[vid] = result
            views,avg_pct = rows[0][:2]
        except Exception as e:
            if "insufficient" in str(e).lower():
                scope_err = e
                break
            print("::warning::Missing analytics",type(e).__name__)
            continue
        scored.append((title, vid, views, avg_pct))
    if scope_err:
        return ("[Report] token missing analytics scope — run 'python run.py "
                "auth-youtube --force' once, then update the YT_TOKEN secret", False)
    if not scored:
        return ('[Report] No usable analytics yet',False)
    engine.store('scores',scores)
    total_views = sum(s[2] for s in scored)
    best_ret = max(scored, key=lambda s: s[3])
    worst_ret = min(scored, key=lambda s: s[3])
    top_view = max(scored, key=lambda s: s[2])

    L = [
        f"[Report] last {days} days: {len(scored)} uploads, {total_views} views",
        f"top views: {top_view[0][:50]} ({top_view[2]})",
        f"best retention: {best_ret[0][:50]} ({best_ret[3]:.0f}% avg watched)",
        f"worst retention: {worst_ret[0][:50]} ({worst_ret[3]:.0f}% — consider dropping this style)",
    ]
    return ("\n".join(L), True)


def run(cfg):
    from . import notifier
    msg, ok = build_report(cfg)
    print(msg)
    notifier.notify_report(cfg.get("notify", {}), msg)
    return ok


def pulse(cfg):
    """Sample public counters for the latest releases. Never store subscriber totals privately hidden by the channel."""
    from . import engine,notifier
    from .uploads import get_service
    import time
    yt=get_service(cfg['upload'],allow_browser=False)
    ledger=engine.load('upload_state')
    ids=[engine.video_id(url) for k,url in ledger.items() if k.endswith('.mp4')][-16:]
    if not ids:
        return
    data=engine.load('pulse')
    counters=yt.channels().list(part='statistics',mine=True).execute()['items'][0]['statistics']
    data['views']=int(counters['viewCount'])
    data['subscribers']=None if counters.get('hiddenSubscriberCount') else counters.get('subscriberCount')
    for video in yt.videos().list(part='snippet,statistics',id=','.join(ids)).execute().get('items',[]):
        vid=video['id']
        age=(time.time()-engine.epoch(video['snippet']['publishedAt']))/3600
        views=int(video['statistics'].get('viewCount',0))
        rec=data.setdefault(vid,{})
        rec['views']=views
        if 23<=age<=25 and abs(age-24)<abs(rec.get('hours',100)-24):
            rec.update(hours=round(age,2),day=views)
        if views>=10000 and age<=24 and not rec.get('alert'):
            rec['alert']=notifier.notify(cfg['notify'],f"Trending • {views:,} views in {age:.1f}h\nhttps://youtu.be/{vid}")
    engine.store('pulse',data)
