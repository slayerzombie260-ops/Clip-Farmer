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

    sub.add_parser("auth-youtube")

    up = sub.add_parser("upload")
    up.add_argument("--all", action="store_true",
                    help="bypass pacing and upload every pending clip at once")
    up.add_argument("--force", action="store_true",
                    help="upload the next clip now, ignoring the cooldown")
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
        uploads.get_service(cfg["upload"])
        print("YouTube credentials saved.")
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
                queued = len(pipeline._pending_paths(load_config()))
                notifier.notify(cfg.get("notify", {}),
                                f"Clip Farmer: {status} ({queued} left in queue)")


if __name__ == "__main__":
    main()
