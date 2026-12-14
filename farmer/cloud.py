"""GitHub Actions cloud mode: persist farm/upload state by committing it back.

On a cloud runner the local filesystem is ephemeral, so the scheduled workflows
commit state AND rendered clips back to the repo. Rendered verticals under
clips/ are force-added (they're gitignored for local dev); clips already
uploaded (present in the upload ledger) are pruned so the repo stays lean.
Called only inside GitHub Actions.
"""
import glob
import json
import os
import subprocess


def _git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


def _prune_uploaded():
    """Delete rendered clips that are already in the upload ledger."""
    ledger_path = "work/upload_state.json"
    if not os.path.exists(ledger_path):
        return
    with open(ledger_path) as f:
        ledger = json.load(f)
    keys = {os.path.basename(k) for k in ledger if not k.startswith("_")}
    for mp4 in glob.glob(os.path.join("clips", "*", "*.mp4")):
        if os.path.basename(mp4) in keys:
            os.remove(mp4)


def commit_state():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return False  # local runs: state lives on disk, nothing to do
    _git("config", "user.name", "clip-farmer-bot")
    _git("config", "user.email", "actions@github.com")
    _prune_uploaded()
    for f in ("work/state.json", "work/upload_state.json", "work/fingerprints.json"):
        if os.path.exists(f):
            _git("add", "-f", f)
    for mp4 in glob.glob(os.path.join("clips", "*", "*.mp4")):
        _git("add", "-f", mp4)
    done = subprocess.run(["git", "diff", "--cached", "--quiet"], capture_output=True)
    if done.returncode == 0:
        return False  # nothing changed
    _git("commit", "-m", "state update (automated)")
    # remote may have moved if the other workflow ran meanwhile
    subprocess.run(["git", "pull", "--rebase", "origin"], capture_output=True)
    _git("push")
    return True
