"""Shared helpers."""
import os

_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def ffmpeg_bin():
    """FFMPEG_BIN env var if set, else the bundled portable build."""
    env = os.environ.get("FFMPEG_BIN")
    if env:
        return env
    bundled = os.path.join(_project_root, "runtime", "ffmpeg", "bin", "ffmpeg.exe")
    return bundled if os.path.exists(bundled) else "ffmpeg"
