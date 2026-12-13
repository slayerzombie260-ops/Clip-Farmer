"""VOD discovery + download via yt-dlp (supports Twitch VODs and YouTube)."""
import glob
import os

import yt_dlp


def list_recent_videos(url, limit=2):
    """Return newest videos/VODs of a channel as dicts (id, title, url, duration)."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "playlistend": limit,
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    entries = info.get("entries") or [info]
    out = []
    for e in entries:
        if not e:
            continue
        out.append({
            "id": e.get("id"),
            "title": e.get("title") or "untitled",
            "url": e.get("webpage_url") or e.get("url") or e.get("original_url"),
            "duration": e.get("duration"),
        })
    return out


def download_video(url, workdir, video_id):
    """Download a single VOD capped at 1080p mp4. Returns local file path."""
    os.makedirs(workdir, exist_ok=True)
    outtmpl = os.path.join(workdir, f"{video_id}.%(ext)s")
    opts = {
        "outtmpl": outtmpl,
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b",
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 3,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    for ext in ("mp4", "mkv", "webm"):
        p = os.path.join(workdir, f"{video_id}.{ext}")
        if os.path.exists(p):
            return p
    matches = glob.glob(os.path.join(workdir, f"{video_id}.*"))
    if matches:
        return matches[0]
    raise FileNotFoundError(f"download of {url} produced no file")
