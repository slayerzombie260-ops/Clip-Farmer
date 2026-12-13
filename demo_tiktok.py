"""Demo script for the TikTok app review video.

Run while recording your screen:
    python run.py demo-tiktok

Uploads one clip via the Content Posting API (inbox/draft flow for unaudited
apps) and prints TikTok's own status confirmation - which is the documented
proof reviewers look for that the integration works end-to-end.
"""
import json
import time

from farmer import tiktok
from farmer.config import load_config


def main():
    cfg = load_config()
    clip = "clips/joe-bart/AcceptableKindChinchillaCurseLit-7ypQY1ylfv-1xE8k_clip0.mp4"

    print("=" * 60)
    print("Clip Farmer - TikTok Content Posting API demo")
    print("=" * 60)
    print()
    print("[1/3] Uploading clip via Content Posting API (inbox draft")
    print("      flow - unaudited apps may only deliver drafts)...")
    pid = tiktok.post_video(cfg, clip, "Clip Farmer demo")
    print(f"      upload accepted. publish_id: {pid}")
    print()
    print("[2/3] Asking TikTok for the delivery status...")
    token = tiktok.get_access_token(cfg)
    import urllib.request
    for _ in range(10):
        time.sleep(4)
        req = urllib.request.Request(
            "https://open.tiktokapis.com/v2/post/publish/status/fetch/",
            data=json.dumps({"publish_id": pid}).encode(),
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json; charset=UTF-8",
                     "User-Agent": "clip-farmer/1.0"},
            method="POST")
        with tiktok._ssl_ctx() and urllib.request.urlopen(
                req, timeout=30, context=tiktok._ssl_ctx()) as r:
            st = json.load(r)
        status = st.get("data", {}).get("status")
        print(f"      status: {status}")
        if status in ("SEND_TO_USER_INBOX", "PUBLISH_COMPLETE", "FAILED"):
            break
    print()
    print("[3/3] Result")
    if status == "SEND_TO_USER_INBOX":
        print("      TikTok confirmed delivery to the creator's inbox.")
        print("      (Unaudited apps are draft-only by TikTok policy;")
        print("       after this audit, the pipeline direct-posts publicly.)")
    elif status == "PUBLISH_COMPLETE":
        print("      TikTok published the video.")
    else:
        print(f"      Final status: {status}")
    print()
    print("Demo complete.")


if __name__ == "__main__":
    main()
