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
    keys = {k for k in ledger if not k.startswith("_") and k not in ledger.get("_drafts",{})}
    for mp4 in glob.glob(os.path.join("clips", "*", "*.mp4")):
        if mp4.replace(os.sep,'/') in keys:
            os.remove(mp4)


_STATE_FILES = ("work/pulse.json", "work/queue.json", "work/scores.json", "work/state.json", "work/upload_state.json", "work/fingerprints.json", "work/radar.json")


def _stage(path, n):
    """Read conflict stage n (2=ours, 3=theirs) of a file, or None."""
    out = subprocess.run(["git", "show", f":{n}:{path}"], capture_output=True, text=True)
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout or "{}")
    except json.JSONDecodeError:
        return None


def _union_state(path):
    """Resolve a conflicted state file by union-merging both sides.
    Cloud wins per-key on the upload ledger (the runner is authoritative)."""
    ours, theirs = _stage(path, 2), _stage(path, 3)
    if ours is None:
        merged = theirs
    elif theirs is None:
        merged = ours
    elif path.endswith("state.json"):
        merged = dict(ours)
        for creator, cids in theirs.items():
            if isinstance(cids, dict) and isinstance(merged.get(creator), dict):
                merged[creator] = {**merged[creator], **cids}
            else:
                merged[creator] = cids
    else:
        merged = {**theirs, **ours}
    if merged is not None:
        with open(path, "w") as f:
            json.dump(merged, f)


def _sync_remote():
    """Integrate with origin before pushing. Rebase first; if it conflicts on
    the state files (both sides wrote them), union-merge and finish the merge
    so neither side's state is ever lost."""
    pull = subprocess.run(["git", "pull", "--rebase", "origin"],
                          capture_output=True, text=True)
    if pull.returncode == 0:
        return
    subprocess.run(["git", "rebase", "--abort"], capture_output=True)
    merge = subprocess.run(["git", "merge", "origin/main", "--no-edit"],
                           capture_output=True, text=True)
    if merge.returncode == 0:
        return
    # conflicted merge: union-merge the state files, accept ours for clips,
    # then finish the merge commit
    conflicted = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"],
                                capture_output=True, text=True).stdout.split()
    for path in conflicted:
        if path.replace("\\", "/") in _STATE_FILES:
            _union_state(path)
        subprocess.run(["git", "add", "-f", path], check=False)
    subprocess.run(["git", "commit", "--no-edit"], capture_output=True)


def commit_state():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return False  # local runs: state lives on disk, nothing to do
    _git("config", "user.name", "clip-farmer-bot")
    _git("config", "user.email", "actions@github.com")
    _prune_uploaded()
    for f in _STATE_FILES:
        if os.path.exists(f):
            _git("add", "-f", f)
    if subprocess.check_output(['git','ls-files','clips']):
        _git('add','-u','--','clips')
    if not os.getenv('ARTIFACT_QUEUE'):
        for mp4 in glob.glob('clips/*/*.mp4'):
            _git('add','-f',mp4)
    done = subprocess.run(["git", "diff", "--cached", "--quiet"], capture_output=True)
    if done.returncode == 0:
        return False  # nothing changed
    _git("commit", "-m", "state update (automated)")
    # remote may have moved if the other workflow ran meanwhile
    _sync_remote()
    _git("push")
    return True
