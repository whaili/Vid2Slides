from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class VideoSourceMeta:
    platform: str
    video_id: str
    canonical_url: str
    title: str
    width: int
    height: int
    duration: float
    stream_url: str
    headers: dict[str, str] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class SlideCandidate:
    rep_idx: int
    rep_time: float
    start_time: float
    end_time: float
    frame_count: int
    edge_count: int
    appearances: list[dict[str, float]] = field(default_factory=list)
    tail_refined: bool = False
    page: int = 0
    filename: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "filename": self.filename,
            "rep_time": round(self.rep_time, 3),
            "start_time": round(self.start_time, 3),
            "end_time": round(self.end_time, 3),
            "frame_count": self.frame_count,
            "edge_count": self.edge_count,
            "tail_refined": self.tail_refined,
            "appearances": self.appearances,
        }


import re as _re


def clean_video_title(raw_title: str, fallback: str = "未命名视频笔记") -> str:
    if not raw_title:
        return fallback
    t = raw_title.strip()
    t = _re.sub(r"\s*[-–—|_]\s*(抖音|Douyin|哔哩哔哩|bilibili|YouTube).*$", "", t, flags=_re.I)
    t = _re.sub(r"#\s*[^\s#]+", "", t)
    t = _re.sub(r"\s+", " ", t).strip(" 。，、；：.,;:|/-—")
    return t or fallback


def parse_timestamp(val: str | float | int | None) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    if ":" not in s:
        return float(s)
    parts = [float(x) for x in s.split(":")]
    if len(parts) == 2:
        return parts[0] * 60.0 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
    raise ValueError(f"Invalid timestamp format: {val!r}")
