"""GitHub Actions cloud mode: persist farm/upload state by committing it back.

On a cloud runner the local filesystem is ephemeral, so the scheduled workflows
call this after each run to push state.json / upload_state.json back to the
repo. Called only inside GitHub Actions.
"""
import os
import subprocess


def _git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


def commit_state():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return False  # local runs: state lives on disk, nothing to do
    _git("config", "user.name", "clip-farmer-bot")
    _git("config", "user.email", "actions@github.com")
    for f in ("work/state.json", "work/upload_state.json"):
        if os.path.exists(f):
            _git("add", "-f", f)
    done = subprocess.run(["git", "diff", "--cached", "--quiet"], capture_output=True)
    if done.returncode == 0:
        return False  # nothing changed
    _git("commit", "-m", "state update (automated)")
    # remote may have moved if the other workflow ran meanwhile
    subprocess.run(["git", "pull", "--rebase", "origin"], capture_output=True)
    _git("push")
    return True
