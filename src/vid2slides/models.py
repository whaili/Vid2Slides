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


_CN_DIGITS = "零一二三四五六七八九"


def int_to_cn(n: int) -> str:
    """Convert a positive integer (1..99) to Chinese numeral (一, 二, ..., 十, 十一, ..., 九十九)."""
    if n <= 0:
        return str(n)
    if n < 10:
        return _CN_DIGITS[n]
    if n < 20:
        return "十" + ("" if n == 10 else _CN_DIGITS[n - 10])
    if n < 100:
        tens, ones = divmod(n, 10)
        return _CN_DIGITS[tens] + "十" + ("" if ones == 0 else _CN_DIGITS[ones])
    return str(n)


def strip_section_prefix(raw_section: str) -> str:
    """Remove leading numeric/Chinese prefixes like '01 ', '1. ', '一、', '第1章 ' from a section title."""
    s = (raw_section or "").strip()
    if not s:
        return ""
    s = _re.sub(
        r"^(?:第\s*[0-9一二三四五六七八九十百]+\s*[章节部分篇]\s*[:：.\-·\s]*|[0-9]{1,2}\s*[.、:：\-·\s]+|[一二三四五六七八九十]{1,3}\s*[、.．:：\s]+)",
        "",
        s,
    )
    return s.strip() or raw_section.strip()


def format_section_heading(sec_idx: int, raw_section: str) -> str:
    """Format a top-level section heading with Chinese numerals, e.g. '一、整体认知'."""
    name = strip_section_prefix(raw_section)
    return f"{int_to_cn(sec_idx)}、{name}" if name else f"{int_to_cn(sec_idx)}、核心内容"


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
