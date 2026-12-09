import unittest

import numpy as np

from vid2slides.adapters import build_default_registry
from vid2slides.curator import _extract_json_object
from vid2slides.models import clean_video_title, parse_timestamp
from vid2slides.pipeline import DetectionConfig, detect_slides_from_frames


def _make_slide(rects: list[tuple[int, int, int, int, int]]) -> np.ndarray:
    img = np.full((180, 320), 15, dtype=np.uint8)
    for x0, y0, x1, y1, val in rects:
        img[y0:y1, x0:x1] = val
    return img


class TestVid2SlidesCore(unittest.TestCase):
    def test_clean_video_title(self) -> None:
        raw = "大模型训练全过程及其基本原理。# 大模型训练 #大模型入门 #科技干货分享 - 抖音"
        self.assertEqual(clean_video_title(raw), "大模型训练全过程及其基本原理")
        self.assertEqual(clean_video_title("   ", fallback="默认标题"), "默认标题")

    def test_parse_timestamp(self) -> None:
        self.assertIsNone(parse_timestamp(None))
        self.assertEqual(parse_timestamp("90"), 90.0)
        self.assertEqual(parse_timestamp("05:30"), 330.0)
        self.assertEqual(parse_timestamp("1:02:03"), 3723.0)

    def test_extract_json_object_fenced_and_raw(self) -> None:
        fenced = '好的，结果如下：\n```json\n{"kept": [{"page": 1}], "dropped": []}\n```'
        self.assertEqual(_extract_json_object(fenced)["kept"][0]["page"], 1)
        raw = 'prefix {"kept": [], "dropped": [{"page": 2}]} suffix'
        self.assertEqual(_extract_json_object(raw)["dropped"][0]["page"], 2)

    def test_subtitle_immunity_and_additive_animation_merge(self) -> None:
        # Slide 1: progressive build (rect A -> rect A+B -> rect A+B+C), with changing bottom subtitles
        s1_a = _make_slide([(30, 30, 120, 60, 230), (40, 155, 200, 175, 240)])
        s1_b = _make_slide([(30, 30, 120, 60, 230), (30, 75, 160, 105, 230), (80, 155, 260, 175, 240)])
        s1_c = _make_slide(
            [(30, 30, 120, 60, 230), (30, 75, 160, 105, 230), (180, 30, 290, 110, 230), (20, 155, 290, 175, 240)]
        )
        # Slide 2: completely different layout
        s2 = _make_slide([(100, 40, 260, 120, 220), (50, 155, 220, 175, 240)])

        frames = np.stack([s1_a, s1_a, s1_b, s1_b, s1_c, s1_c, s2, s2], axis=0)
        ts = np.arange(len(frames), dtype=np.float64) + 0.5
        slides = detect_slides_from_frames(frames, ts, DetectionConfig(scan_fps=1.0))

        # Should merge all additive builds of Slide 1 into 1 slide + Slide 2 = 2 slides total
        self.assertEqual(len(slides), 2)
        # Slide 1 representative frame should be from the most complete build (t >= 4.5s)
        self.assertGreaterEqual(slides[0].rep_time, 4.5)
        self.assertLess(slides[0].rep_time, slides[1].rep_time)

    def test_cross_chapter_dedup_preserves_chronological_order(self) -> None:
        s1 = _make_slide([(30, 30, 140, 110, 230)])
        s2 = _make_slide([(160, 40, 290, 120, 220)])
        # s1 reappears later after s2
        frames = np.stack([s1, s1, s2, s2, s1, s1], axis=0)
        ts = np.arange(len(frames), dtype=np.float64) + 0.5
        slides = detect_slides_from_frames(frames, ts, DetectionConfig(scan_fps=1.0))

        self.assertEqual(len(slides), 2)
        # First slide's rep_time must stay at its first appearance (< 2.0s), NOT jump to t=5.5s
        self.assertLess(slides[0].rep_time, 2.0)
        self.assertGreaterEqual(len(slides[0].appearances), 2)

    def test_registry_routing(self) -> None:
        reg = build_default_registry()
        self.assertEqual(reg.match("分享视频 https://v.douyin.com/B78FGTaiURg/").name, "douyin")
        with self.assertRaises(ValueError):
            reg.match("https://example.com/unknown")


if __name__ == "__main__":
    unittest.main()
