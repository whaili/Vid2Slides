from __future__ import annotations

import json
import subprocess
from pathlib import Path

from vid2slides.adapters.base import FFPROBE, FFmpegStreamMixin
from vid2slides.models import VideoSourceMeta


class LocalFileAdapter(FFmpegStreamMixin):
    """Local video file adapter (MP4/MOV/MKV/WebM) for offline runs & fallback."""

    name = "local"

    def can_handle(self, raw_input: str) -> bool:
        p = Path(raw_input.strip()).expanduser()
        return p.exists() and p.is_file()

    def resolve(self, raw_input: str) -> VideoSourceMeta:
        p = Path(raw_input.strip()).expanduser().resolve()
        cmd = [
            FFPROBE,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "format=duration:stream=width,height",
            "-of",
            "json",
            str(p),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=True)
        data = json.loads(r.stdout)
        stream = (data.get("streams") or [{}])[0]
        fmt = data.get("format") or {}
        return VideoSourceMeta(
            platform=self.name,
            video_id=p.stem,
            canonical_url=str(p),
            title=p.stem,
            width=int(stream.get("width", 0)),
            height=int(stream.get("height", 0)),
            duration=float(fmt.get("duration", 0.0)),
            stream_url=str(p),
            headers={},
        )
