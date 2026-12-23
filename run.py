#!/usr/bin/env python3
"""Clip Farmer CLI.

Usage:
  python run.py farm                      # download new VODs, cut, caption, render
  python run.py farm --channel "joe"      # restrict to channels matching a name
  python run.py auth-youtube              # one-time OAuth for the uploader
  python run.py upload                    # upload all rendered clips to YouTube
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from farmer.config import load_config  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    farm = sub.add_parser("farm")
    farm.add_argument("--channel", default=None)

    tops = sub.add_parser("clips")
    tops.add_argument("--channel", default=None)

    auth_p = sub.add_parser("auth-youtube")
    auth_p.add_argument("--force", action="store_true",
                        help="ignore the existing token and re-run OAuth to pick up new scopes")

    sub.add_parser("auth-tiktok")

    sub.add_parser("tiktok-check", help="refresh the TikTok access token and verify the rotated token is persisted")

    sub.add_parser("demo-tiktok", help="run the TikTok sandbox demo (for the review video)")

    sub.add_parser("radar-scan", help="watch clipper channels on YouTube, queue proven bangers")
    sub.add_parser("status", help="queue + next-release report (texted via ntfy)")

    sub.add_parser("report", help="weekly retention scoreboard (texted via ntfy)")

    up = sub.add_parser("upload")
    up.add_argument("--force", action="store_true",
                    help="upload even outside a release slot (for manual verification)")
    up.add_argument("--all", action="store_true",
                    help="bypass pacing and upload every pending clip at once")
    up.add_argument("--notify", action="store_true", help="text when batch is done")

    args = ap.parse_args()
    cfg = load_config()

    from farmer import notifier

    if args.cmd == "farm":
        from farmer import pipeline
        try:
            made = pipeline.farm(cfg, only_channel=args.channel)
        except Exception as e:
            notifier.notify(cfg.get("notify", {}), f"Clip Farmer: farm CRASHED — {e}")
            raise
        if made:
            queued = len(pipeline._pending_paths(cfg))
            notifier.notify(cfg.get("notify", {}),
                            f"Clip Farmer: {len(made)} new clip(s) rendered ({queued} in queue).")
        else:
            queued = len(pipeline._pending_paths(cfg))
            notifier.notify(cfg.get("notify", {}),
                            f"Clip Farmer: no new clips found (queue still has {queued} staged).")
    elif args.cmd == "clips":
        from farmer import pipeline
        try:
            made = pipeline.farm_clips(cfg, only_channel=args.channel)
        except Exception as e:
            notifier.notify(cfg.get("notify", {}), f"Clip Farmer: farm CRASHED — {e}")
            raise
    elif args.cmd == "radar-scan":
        from farmer import radar
        try:
            radar.scan(cfg)
        except Exception as e:
            print(f"radar scan failed (non-fatal): {e}")
        if made:
            queued = len(pipeline._pending_paths(cfg))
            notifier.notify(cfg.get("notify", {}),
                            f"Clip Farmer: {len(made)} new clip(s) rendered ({queued} in queue).")
        else:
            queued = len(pipeline._pending_paths(cfg))
            notifier.notify(cfg.get("notify", {}),
                            f"Clip Farmer: no new clips found (queue still has {queued} staged).")
    elif args.cmd == "auth-youtube":
        from farmer import uploads
        uploads.get_service(cfg["upload"], force=getattr(args, "force", False))
        print("YouTube credentials saved.")
    elif args.cmd == "demo-tiktok":
        import demo_tiktok
        demo_tiktok.main()
    elif args.cmd == "status":
        import glob as _g
        import json as _json
        import os as _os

        from farmer import notifier, uploads
        from farmer.pipeline import _relkey
        root = cfg
        now = uploads._boise_now()
        nxt = uploads._next_slot(now)

        state_p = _os.path.join(root["work_dir"], "upload_state.json")
        ledger = {}
        if _os.path.exists(state_p):
            with open(state_p) as f:
                ledger = _json.load(f)
        last = ledger.get(uploads._META_LAST, "never")

        farm_state_p = _os.path.join(root["work_dir"], "state.json")
        hooks_by_path = {}
        if _os.path.exists(farm_state_p):
            with open(farm_state_p) as f:
                fs = _json.load(f)
            for creator, cids in fs.items():
                for e in cids.values():
                    for p in e.get("paths") or e.get("clips") or []:
                        if isinstance(p, list):
                            p = p[0]
                        h = (e.get("hooks") or {}).get(p) if isinstance(e.get("hooks"), dict) else None
                        if h:
                            hooks_by_path[_relkey(p)] = h

        from farmer import pipeline
        pending = pipeline._pending_paths(root)
        if pending:
            p = pending[0]
            creator = _os.path.basename(_os.path.dirname(p))
            msg = (f"Clip Farmer: {len(pending)} in queue — one loaded and "
                   f"ready — next up: {creator}")
        else:
            msg = ("Clip Farmer: 0 pre-staged — queue refills automatically at "
                   f"the next slot ({nxt.strftime('%a %I:%M %p').lstrip('0')} "
                   f"Caldwell); a fresh clip is farmed on demand, never runs dry")
        print(msg)
        notifier.notify_status(root.get("notify", {}), msg)
    elif args.cmd == "report":
        from farmer import report
        report.run(cfg)
    elif args.cmd == "demo-tiktok":
        import demo_tiktok
        demo_tiktok.main()
    elif args.cmd == "auth-tiktok":
        from farmer import tiktok
        tk = cfg.get("tiktok", {})
        client_key = tk.get("client_key") or os.environ.get("TT_CLIENT_KEY")
        if not client_key:
            sys.exit("put client_key in config.yaml tiktok section or TT_CLIENT_KEY env")
        url = tiktok.auth_url(client_key)
        print("Open this URL in your browser, log into TikTok, approve, then copy the")
        print("code shown on the page and paste it here:")
        print(url)
        code = input("code: ").strip()
        client_secret = tk.get("client_secret") or os.environ.get("TT_CLIENT_SECRET") or input("client_secret: ").strip()
        resp = tiktok.exchange_code(client_key, client_secret, code)
        print("TikTok tokens saved locally. refresh_token present:", bool(resp.get("refresh_token")))
        new_refresh = resp.get("refresh_token")
        if new_refresh:
            try:
                from farmer import ghsecret
                if ghsecret.set_secret("TT_REFRESH_TOKEN", new_refresh):
                    print("TT_REFRESH_TOKEN GitHub secret updated from this login.")
                else:
                    print("NOTE: update the GitHub secret TT_REFRESH_TOKEN with the refresh_token from work/tiktok_token.json")
            except Exception as e:
                print(f"!! could not update the TT_REFRESH_TOKEN GitHub secret ({e}) — set it by hand from work/tiktok_token.json")
    elif args.cmd == "tiktok-check":
        from farmer import tiktok
        if os.environ.get("GITHUB_ACTIONS") == "true":
            from farmer import ghsecret
            ok, why = ghsecret.preflight()
            print(f"preflight — rotated-token persistence available: {ok} ({why})")
            if not ok:
                sys.exit("GH_PAT cannot manage repo secrets — aborting BEFORE the TikTok refresh so the token is not rotated without being saved")
        tok = tiktok.get_access_token(cfg)
        print(f"TikTok token refresh OK — access token received ({len(tok)} chars).")
        try:
            from farmer import ghsecret
            ts = ghsecret.get_secret_updated_at("TT_REFRESH_TOKEN")
            if ts:
                print(f"TT_REFRESH_TOKEN secret updated_at: {ts}")
        except Exception:
            pass
    elif args.cmd == "upload":
        from farmer import uploads
        if args.all:
            n = uploads.upload_all_clips(cfg["upload"])
            notifier.notify(cfg.get("notify", {}),
                            f"Clip Farmer: {n} clip(s) uploaded to YouTube (bulk mode).")
        else:
            try:
                status = uploads.release_one(cfg["upload"], cfg, force=args.force)
            except Exception as e:
                notifier.notify(cfg.get("notify", {}), f"Clip Farmer: upload FAILED — {e}")
                raise
            print(status)
            if status.startswith("uploaded"):
                from farmer import pipeline
                queued = len(pipeline._pending_paths(load_config()))
                notifier.notify(cfg.get("notify", {}),
                                f"Clip Farmer: {status} ({queued} left in queue)")


if __name__ == "__main__":
    main()
