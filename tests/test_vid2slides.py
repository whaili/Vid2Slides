import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from vid2slides.adapters import build_default_registry
from vid2slides.curator import (
    DEFAULT_AGY_MODEL,
    VLMConfig,
    _curate_batch_with_fallback,
    _extract_json_object,
    call_agy_curate_batch,
    resolve_vlm_config,
)
from vid2slides.models import clean_video_title, format_section_heading, parse_timestamp
from vid2slides.publisher import _render_article_readme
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

    def test_distinct_section_and_slide_numbering(self) -> None:
        self.assertEqual(format_section_heading(1, "01 整体认知"), "一、整体认知")
        self.assertEqual(format_section_heading(2, "02 核心训练"), "二、核心训练")
        md = _render_article_readme(
            title="测试笔记",
            canonical_url="https://example.com",
            platform="douyin",
            original_count=10,
            items=[
                {"page": 1, "rep_time": 4, "section": "01 整体认知", "title": "总览", "summary": "s1", "pub_filename": "a.webp"},
                {"page": 3, "rep_time": 24, "section": "01 整体认知", "title": "公式", "summary": "s2", "pub_filename": "b.webp"},
                {"page": 5, "rep_time": 60, "section": "02 训练", "title": "预训练", "summary": "s3", "pub_filename": "c.webp"},
            ],
            published_date="2026-12-09",
        )
        self.assertIn("## 一、整体认知", md)
        self.assertIn("### 1.1 总览（`00:04`，原第 1 页）", md)
        self.assertIn("### 1.2 公式（`00:24`，原第 3 页）", md)
        self.assertIn("## 二、训练", md)
        self.assertIn("### 2.1 预训练（`01:00`，原第 5 页）", md)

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

    def test_resolve_vlm_config_defaults_and_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_agy = Path(td) / "agy"
            fake_agy.write_text("#!/bin/sh\n", encoding="utf-8")
            env_file = Path(td) / ".env"
            env_file.write_text(
                f"AGY_BIN={fake_agy}\nVLM_BASE_URL=https://api.example.com\nVLM_API_KEY=k\nVLM_MODEL=m\n",
                encoding="utf-8",
            )
            cfg = resolve_vlm_config(env_file=env_file)
            self.assertEqual(cfg.provider, "auto")
            self.assertEqual(cfg.agy_model, DEFAULT_AGY_MODEL)
            self.assertTrue(cfg.has_agy_config)
            self.assertTrue(cfg.has_api_config)

            api_only = resolve_vlm_config(env_file=env_file, provider="api")
            self.assertEqual(api_only.provider, "api")

    def test_curate_batch_agy_first_and_api_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_agy = Path(td) / "agy"
            fake_agy.write_text("#!/bin/sh\n", encoding="utf-8")
            batch_dir = Path(td) / "_batches"
            batch_dir.mkdir()
            cfg = VLMConfig(
                provider="auto",
                agy_model="gemini-4-neon-medium",
                agy_bin=str(fake_agy),
                base_url="https://api.example.com",
                api_key="test-key",
                model="deepseek-flash",
            )
            batch = [{"page": 1, "rep_time": 1.0, "filename": "slide_001.jpg"}]

            with (
                mock.patch("vid2slides.curator.call_agy_curate_batch", return_value={"kept": [{"page": 1}], "dropped": []}) as m_agy,
                mock.patch("vid2slides.curator.call_vlm_curate_batch") as m_api,
            ):
                res, prov, mod = _curate_batch_with_fallback(cfg, "Demo", batch, b"jpeg", batch_dir, 1, 1)
                self.assertEqual(prov, "agy")
                self.assertEqual(mod, "gemini-4-neon-medium")
                self.assertEqual(len(res["kept"]), 1)
                m_agy.assert_called_once()
                m_api.assert_not_called()

            with (
                mock.patch("vid2slides.curator.call_agy_curate_batch", side_effect=RuntimeError("quota exceeded")) as m_agy,
                mock.patch("vid2slides.curator.call_vlm_curate_batch", return_value={"kept": [{"page": 1}], "dropped": []}) as m_api,
            ):
                res, prov, mod = _curate_batch_with_fallback(cfg, "Demo", batch, b"jpeg", batch_dir, 1, 1)
                self.assertEqual(prov, "api")
                self.assertEqual(mod, "deepseek-flash")
                self.assertEqual(len(res["kept"]), 1)
                m_agy.assert_called_once()
                m_api.assert_called_once()

    def test_call_agy_curate_batch_parses_json_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_agy = Path(td) / "agy"
            fake_agy.write_text("#!/bin/sh\n", encoding="utf-8")
            grid_path = Path(td) / "batch_01.jpg"
            grid_path.write_bytes(b"fake-jpg")
            cfg = VLMConfig(provider="agy", agy_model="gemini-4-neon-medium", agy_bin=str(fake_agy))
            batch = [{"page": 1, "rep_time": 1.0}]
            fake_stdout = json.dumps(
                {
                    "status": "SUCCESS",
                    "response": '```json\n{"kept": [{"page": 1, "section": "01", "title": "T", "summary": "S"}], "dropped": []}\n```',
                }
            )
            fake_proc = mock.Mock(returncode=0, stdout=fake_stdout, stderr="")
            with mock.patch("subprocess.run", return_value=fake_proc):
                parsed = call_agy_curate_batch(cfg, "Demo", batch, grid_path, 1, 1)
                self.assertEqual(parsed["kept"][0]["page"], 1)


if __name__ == "__main__":
    unittest.main()
