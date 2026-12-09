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
