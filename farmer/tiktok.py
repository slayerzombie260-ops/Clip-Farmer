"""TikTok posting via the official Content Posting API.

Auth model:
  - OAuth 2.0 with PKCE. The user authorizes once in a browser (run.py
    auth-tiktok), which yields a refresh token (valid ~1 year).
  - Access tokens last ~24h, so every run refreshes with the refresh token.
  - Tokens can come from tt_token.json (local) or env vars
    TT_CLIENT_KEY / TT_CLIENT_SECRET / TT_REFRESH_TOKEN (GitHub Actions).

Posting model:
  - tiktok.mode: "draft" (default) — INBOX DRAFT endpoint: every video lands
    in the creator's TikTok inbox as a draft; the creator taps to publish and
    can attach CSI topics/captions manually. Works pre- AND post-audit.
  - tiktok.mode: "direct" — direct post, fully automatic, caption included.
    Requires TikTok's Direct Post audit approval.
"""
import base64
import hashlib
import json
import os
import secrets as pysecrets
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://open.tiktokapis.com/v2"
_REDIRECT = "https://slayerzombie260-ops.github.io/Clip-Farmer/tiktok-callback.html"
_STATE_FILE = "work/tiktok_auth.json"
_UA = "clip-farmer/1.0"


# ---------------------------------------------------------------- auth -----

def _ssl_ctx():
    try:
        import certifi
        return __import__("ssl").create_default_context(cafile=certifi.where())
    except ImportError:
        return None


def _open(req, timeout):
    ctx = _ssl_ctx()
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=ctx)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {e.code} from {req.full_url}: {body[:500]}") from e


def _post_form(url, data, headers=None):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded",
                                          "User-Agent": _UA,
                                          **(headers or {})}, method="POST")
    with _open(req, 30) as r:
        return json.load(r)


def auth_url(client_key, redirect=_REDIRECT):
    state = pysecrets.token_urlsafe(16)
    verifier = pysecrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    os.makedirs("work", exist_ok=True)
    with open(_STATE_FILE, "w") as f:
        json.dump({"verifier": verifier, "state": state}, f)
    params = {
        "client_key": client_key,
        "response_type": "code",
        "scope": "user.info.basic,video.publish,video.upload",
        "redirect_uri": redirect,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return "https://www.tiktok.com/v2/auth/authorize/?" + urllib.parse.urlencode(params)


def exchange_code(client_key, client_secret, code, redirect=_REDIRECT):
    with open(_STATE_FILE) as f:
        st = json.load(f)
    resp = _post_form(f"{API}/oauth/token/", {
        "client_key": client_key,
        "client_secret": client_secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect,
        "code_verifier": st["verifier"],
    })
    _save_tokens(resp)
    return resp


def _save_tokens(resp):
    os.makedirs("work", exist_ok=True)
    keep = {k: resp[k] for k in ("access_token", "refresh_token") if resp.get(k)}
    keep["ts"] = time.time()
    with open("work/tiktok_token.json", "w") as f:
        json.dump(keep, f)


def _credentials(cfg):
    tk_cfg = cfg.get("tiktok", {})
    client_key = tk_cfg.get("client_key") or os.environ.get("TT_CLIENT_KEY")
    client_secret = tk_cfg.get("client_secret") or os.environ.get("TT_CLIENT_SECRET")
    refresh = None
    p = os.path.join(cfg.get("work_dir", "work"), "tiktok_token.json")
    if os.path.exists(p):
        with open(p) as f:
            refresh = json.load(f).get("refresh_token")
    refresh = refresh or tk_cfg.get("refresh_token") or os.environ.get("TT_REFRESH_TOKEN")
    if not (client_key and client_secret and refresh):
        raise RuntimeError(
            "TikTok credentials missing: need client_key, client_secret and "
            "refresh_token (config.yaml tiktok section, work/tiktok_token.json, "
            "or TT_CLIENT_KEY/TT_CLIENT_SECRET/TT_REFRESH_TOKEN env vars)")
    return client_key, client_secret, refresh


def get_access_token(cfg):
    client_key, client_secret, refresh = _credentials(cfg)
    resp = _post_form(f"{API}/oauth/token/", {
        "client_key": client_key,
        "client_secret": client_secret,
        "grant_type": "refresh_token",
        "refresh_token": refresh,
    })
    if not resp.get("access_token"):
        raise RuntimeError(
            f"TikTok refresh failed: {json.dumps(resp)[:300]} "
            f"(old refresh token likely invalid — re-run: python run.py auth-tiktok)")
    _save_tokens(resp)
    new_refresh = resp.get("refresh_token")
    if new_refresh and new_refresh != refresh:
        print("  note: TikTok rotated the refresh token; new one saved locally")
        # persist the rotation back to the repo secret so the next run survives
        try:
            from . import ghsecret
            ghsecret.set_secret("TT_REFRESH_TOKEN", new_refresh)
        except Exception as e:
            print(f"  !! could not persist rotated token to secrets: {e}")
    return resp["access_token"]


# ---------------------------------------------------------------- post -----

def post_video(cfg, path, caption):
    """Upload a video to TikTok. Returns publish_id.

    Unaudited apps (pre-audit): inbox draft — appears in the creator's TikTok
    inbox; the creator taps to publish (caption added in-app).
    Audited (tiktok.privacy == PUBLIC_TO_EVERYONE): direct public post with
    the full caption.
    """
    token = get_access_token(cfg)
    tk_cfg = cfg.get("tiktok", {})
    privacy = tk_cfg.get("privacy", "SELF_ONLY")
    mode = tk_cfg.get("mode", "draft")  # "draft" = inbox drafts, "direct" = auto post
    direct = mode == "direct"
    size = os.path.getsize(path)
    ctx = _ssl_ctx()

    if direct:
        endpoint = f"{API}/post/publish/video/init/"
        payload = {
            "post_info": {
                "title": caption[:2200],
                "privacy_level": privacy,
                "disable_duet": False,
                "disable_comment": False,
                "disable_stitch": False,
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": size,
                "chunk_size": size,
                "total_chunk_count": 1,
            },
        }
    else:
        endpoint = f"{API}/post/publish/inbox/video/init/"
        payload = {
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": size,
                "chunk_size": size,
                "total_chunk_count": 1,
            },
        }

    req = urllib.request.Request(
        endpoint, data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json; charset=UTF-8",
                 "User-Agent": _UA},
        method="POST")
    with _open(req, 60) as r:
        init = json.load(r)
    if init.get("error", {}).get("code") != "ok":
        raise RuntimeError(f"TikTok init failed: {init.get('error')}")
    upload_url = init["data"]["upload_url"]
    publish_id = init["data"]["publish_id"]

    with open(path, "rb") as f:
        data = f.read()
    req = urllib.request.Request(upload_url, data=data,
                                 headers={"Content-Type": "video/mp4",
                                          "Content-Range": f"bytes 0-{size-1}/{size}",
                                          "User-Agent": _UA},
                                 method="PUT")
    with _open(req, 300) as r:
        r.read()

    if not direct:
        return publish_id  # inbox draft: no status polling endpoint

    for _ in range(12):
        time.sleep(5)
        req = urllib.request.Request(
            f"{API}/post/publish/status/fetch/",
            data=json.dumps({"publish_id": publish_id}).encode(),
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json; charset=UTF-8",
                     "User-Agent": _UA},
            method="POST")
        with _open(req, 30) as r:
            st = json.load(r)
        status = st.get("data", {}).get("status")
        if status in ("PUBLISH_COMPLETE", "SENT_TO_TIKTOK", "FAILED"):
            if status == "FAILED":
                raise RuntimeError(f"TikTok publish failed: {st}")
            return publish_id
    return publish_id  # still processing; TikTok finishes async
