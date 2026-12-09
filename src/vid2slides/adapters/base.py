from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Protocol

import numpy as np

from vid2slides.models import VideoSourceMeta


def find_binary(name: str, fallback: str) -> str:
    return shutil.which(name) or fallback


FFMPEG = find_binary("ffmpeg", "/opt/homebrew/bin/ffmpeg")
FFPROBE = find_binary("ffprobe", "/opt/homebrew/bin/ffprobe")


class VideoSourceAdapter(Protocol):
    """Unified interface for platform-specific video source adapters."""

    name: str

    def can_handle(self, raw_input: str) -> bool: ...

    def resolve(self, raw_input: str) -> VideoSourceMeta: ...

    def stream_lowres_frames(
        self,
        meta: VideoSourceMeta,
        fps: float = 1.0,
        size: tuple[int, int] = (320, 180),
        time_range: tuple[float, float] | None = None,
    ) -> tuple[np.ndarray, np.ndarray]: ...

    def fetch_hd_frame(
        self,
        meta: VideoSourceMeta,
        timestamp: float,
        out_path: Path,
        crop_bottom: float = 0.0,
        img_format: str = "jpg",
    ) -> bool: ...

    def cleanup(self, meta: VideoSourceMeta) -> None: ...


class FFmpegStreamMixin:
    """Reusable zero-full-download ffmpeg streaming & range-seek implementation."""

    @staticmethod
    def _headers_args(meta: VideoSourceMeta) -> list[str]:
        if not meta.headers:
            return []
        header_str = "".join(f"{k}: {v}\r\n" for k, v in meta.headers.items())
        return ["-headers", header_str]

    def stream_lowres_frames(
        self,
        meta: VideoSourceMeta,
        fps: float = 1.0,
        size: tuple[int, int] = (320, 180),
        time_range: tuple[float, float] | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        w, h = size
        cmd = [FFMPEG, "-v", "error", *self._headers_args(meta)]
        t_offset = 0.0
        if time_range is not None:
            t_start, t_end = time_range
            t_start = max(0.0, t_start)
            dur = max(0.2, t_end - t_start)
            t_offset = t_start
            cmd += ["-ss", f"{t_start:.3f}", "-t", f"{dur:.3f}"]
        cmd += [
            "-i",
            meta.stream_url,
            "-vf",
            f"fps={fps},scale={w}:{h}",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        frame_bytes = w * h
        frames = []
        assert proc.stdout is not None
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            frames.append(np.frombuffer(buf, dtype=np.uint8).reshape((h, w)))
        proc.wait()
        if proc.returncode != 0 and not frames:
            err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
            raise RuntimeError(f"ffmpeg stream failed: {err}")
        if not frames:
            return np.empty((0, h, w), dtype=np.uint8), np.empty((0,), dtype=np.float64)

        arr = np.stack(frames, axis=0)
        timestamps = t_offset + (np.arange(len(frames), dtype=np.float64) + 0.5) / fps
        return arr, timestamps

    def fetch_hd_frame(
        self,
        meta: VideoSourceMeta,
        timestamp: float,
        out_path: Path,
        crop_bottom: float = 0.0,
        img_format: str = "jpg",
    ) -> bool:
        import io
        from PIL import Image

        fmt = img_format.lower()
        vf_args: list[str] = []
        if 0.0 < crop_bottom < 0.5:
            keep_h = 1.0 - crop_bottom
            vf_args = ["-vf", f"crop=iw:ih*{keep_h:.4f}:0:0"]

        cmd = [
            FFMPEG,
            "-v",
            "error",
            *self._headers_args(meta),
            "-ss",
            f"{timestamp:.3f}",
            "-i",
            meta.stream_url,
            *vf_args,
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ]
        for attempt in range(3):
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=30)
                if r.returncode == 0 and r.stdout:
                    with Image.open(io.BytesIO(r.stdout)) as im:
                        rgb = im.convert("RGB")
                        if fmt in ("jpg", "jpeg"):
                            rgb.save(out_path, format="JPEG", quality=85, optimize=True)
                        elif fmt == "webp":
                            rgb.save(out_path, format="WEBP", quality=85)
                        else:
                            rgb.save(out_path, format="PNG", optimize=True)
                    if out_path.exists() and out_path.stat().st_size > 0:
                        return True
            except Exception:
                pass
            time.sleep(0.5 * (attempt + 1))
        return False

    def cleanup(self, meta: VideoSourceMeta) -> None:
        return None
