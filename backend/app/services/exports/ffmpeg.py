"""Thin ffmpeg runner: progress from `-progress pipe:1`, cooperative cancel.

ffmpeg is located from FFMPEG_PATH, then the imageio-ffmpeg bundled static
binary, then PATH. Arguments are always passed as a list (never a shell),
so no user value is ever interpreted by a shell.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from collections import deque
from functools import lru_cache
from typing import Callable

from app.services.jobs import Cancelled


class FfmpegError(Exception):
    pass


@lru_cache
def ffmpeg_exe() -> str:
    env = os.environ.get("FFMPEG_PATH")
    if env and os.path.isfile(env):
        return env
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # not installed or binary missing
        pass
    found = shutil.which("ffmpeg")
    if not found:
        raise FfmpegError("ffmpeg is not available (set FFMPEG_PATH or install imageio-ffmpeg)")
    return found


def run(args: list[str], duration_s: float | None = None, on_progress: Callable[[float], None] | None = None,
        cancel: threading.Event | None = None, timeout_s: float = 1800) -> None:
    """Run ffmpeg; report progress 0..1 of `duration_s`; terminate on cancel."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats", *args]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=flags)
    err_tail: deque[str] = deque(maxlen=20)
    t = threading.Thread(target=lambda: [err_tail.append(line.rstrip()) for line in p.stderr], daemon=True)
    t.start()
    killer = None
    if cancel is not None:
        def watch() -> None:
            while p.poll() is None:
                if cancel.wait(0.2):
                    p.kill()
                    return
        killer = threading.Thread(target=watch, daemon=True)
        killer.start()
    try:
        for line in p.stdout:
            k, _, v = line.strip().partition("=")
            if k == "out_time_us" and duration_s and on_progress and v.isdigit():
                on_progress(min(1.0, int(v) / 1e6 / duration_s))  # may raise Cancelled
        rc = p.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise FfmpegError("ffmpeg timed out") from exc
    finally:
        # Never leave ffmpeg running behind an exception: on Windows its open output
        # file would stop the caller from deleting the job's temp directory.
        if p.poll() is None:
            p.kill()
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
    t.join(2)
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if rc != 0:
        raise FfmpegError(f"ffmpeg failed ({rc}): {' | '.join(err_tail)[-400:]}")
