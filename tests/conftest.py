import functools
import shutil
import subprocess

import pytest


@functools.cache
def _ffmpeg_names(what):
    out = subprocess.check_output(["ffmpeg", "-hide_banner", what], text=True, stderr=subprocess.DEVNULL)
    return {line.split()[1] for line in out.splitlines() if len(line.split()) > 1}


def pytest_runtest_setup(item):
    marker = item.get_closest_marker("ffmpeg")
    if marker is None:
        return
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg/ffprobe not installed")
    try:
        missing = [f"filter '{f}'" for f in marker.kwargs.get("filters", ()) if f not in _ffmpeg_names("-filters")]
        missing += [f"encoder '{e}'" for e in marker.kwargs.get("encoders", ()) if e not in _ffmpeg_names("-encoders")]
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("ffmpeg could not be queried")
    if missing:
        pytest.skip(f"ffmpeg lacks {', '.join(missing)}")
