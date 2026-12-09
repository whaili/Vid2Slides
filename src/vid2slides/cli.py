from __future__ import annotations

import argparse
import time
from pathlib import Path

from vid2slides.adapters import build_default_registry
from vid2slides.curator import curate_slides_dir, resolve_vlm_config
from vid2slides.models import parse_timestamp
from vid2slides.exporters import export_images, write_index_json
from vid2slides.pipeline import DetectionConfig, detect_slides_from_frames, refine_slide_tails
from vid2slides.publisher import publish_to_github


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="vid2slides",
        description="Extract presentation slides from videos via pluggable platform adapters.",
    )
    parser.add_argument("input_source", help="Share text, video URL (e.g. Douyin), or local file path")
    parser.add_argument("--fps", type=float, default=1.0, help="Low-res scan FPS (default: 1.0)")
    parser.add_argument("--start", default=None, help="Optional start timestamp (e.g. 05:00 or 300)")
    parser.add_argument("--end", default=None, help="Optional end timestamp (e.g. 15:00 or 900)")
    parser.add_argument(
        "--format",
        choices=["jpg", "webp", "png"],
        default="jpg",
        help="Output image format (default: jpg)",
    )
    parser.add_argument(
        "--crop-bottom",
        type=float,
        default=0.0,
        help="Optional bottom fraction to crop from exported slides (e.g. 0.16 to remove subtitles)",
    )
    parser.add_argument(
        "--no-tail-refine",
        action="store_true",
        help="Disable 0.25s local tail refinement before slide transitions",
    )
    parser.add_argument(
        "--curate",
        action="store_true",
        help="Run VLM core-slide curation after extraction",
    )
    parser.add_argument(
        "--vlm-provider",
        choices=["auto", "agy", "api"],
        default=None,
        help="VLM provider: auto (AGY local subscription first, fallback to .env API), agy, or api",
    )
    parser.add_argument("--agy-model", default=None, help="AGY model name (default: gemini-4-neon-medium)")
    parser.add_argument("--vlm-base-url", default=None, help="OpenAI-compatible VLM base URL")
    parser.add_argument("--vlm-api-key", default=None, help="VLM API key")
    parser.add_argument("--vlm-model", default=None, help="VLM model name")
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Publish generated Markdown notes to a public GitHub repo",
    )
    parser.add_argument(
        "--github-repo",
        default=None,
        help="Target GitHub repo (default: whaili/vid2slides-notes or GITHUB_NOTES_REPO)",
    )
    parser.add_argument("--title", default=None, help="Optional custom clean title for published notes")
    parser.add_argument(
        "--out",
        default=str(Path(__file__).resolve().parents[2] / "output"),
        help="Output base directory",
    )
    parser.add_argument("--keep-tab", action="store_true", help="Keep opened Chrome tab after resolution")
    args = parser.parse_args(argv)

    t0 = time.time()
    registry = build_default_registry(keep_tab=args.keep_tab)
    adapter = registry.match(args.input_source)
    print(f"[1/6] Matched adapter: {adapter.name}")

    meta = adapter.resolve(args.input_source)
    try:
        print(
            f"[2/6] Resolved {meta.video_id}: {meta.width}x{meta.height}, "
            f"duration={meta.duration:.1f}s, title={meta.title[:50]}"
        )
        cfg = DetectionConfig(scan_fps=args.fps, tail_refine=not args.no_tail_refine)

        t1 = time.time()
        print(f"[3/6] Streaming low-res frames at {cfg.scan_fps} fps (zero full-video disk save)...")
        t_start = parse_timestamp(args.start)
        t_end = parse_timestamp(args.end)
        time_range = None
        if t_start is not None or t_end is not None:
            s_val = t_start if t_start is not None else 0.0
            e_val = t_end if t_end is not None else meta.duration
            time_range = (s_val, e_val)
            print(f"      Time range filter: {s_val:.1f}s -> {e_val:.1f}s")
        frames, timestamps = adapter.stream_lowres_frames(
            meta, fps=cfg.scan_fps, size=cfg.scan_size, time_range=time_range
        )
        print(f"      Decoded {len(frames)} frames in {time.time() - t1:.1f}s")

        slides = detect_slides_from_frames(frames, timestamps, cfg)
        print(f"[4/6] Detected {len(slides)} unique slides (additive animations merged)")

        if cfg.tail_refine:
            t_ref = time.time()
            refined = refine_slide_tails(adapter, meta, slides, frames, cfg)
            print(f"[5/6] Tail 0.25s refinement updated {refined} slides in {time.time() - t_ref:.1f}s")
        else:
            print("[5/6] Tail refinement skipped")

        out_dir = Path(args.out) / meta.video_id
        t2 = time.time()
        print(f"[6/6] Extracting {len(slides)} HD {args.format.upper()} slides...")
        ok_cnt, grid_path = export_images(
            adapter,
            meta,
            slides,
            out_dir,
            img_format=args.format,
            crop_bottom=args.crop_bottom,
        )
        print(f"      Extracted {ok_cnt}/{len(slides)} images in {time.time() - t2:.1f}s")

        index_path = write_index_json(meta, slides, out_dir, time.time() - t0, args.crop_bottom)
        print(f"DONE in {time.time() - t0:.1f}s!")
        print(f"  Output dir:    {out_dir}")
        print(f"  Contact sheet: {grid_path}")
        print(f"  Index JSON:    {index_path}")

        if args.curate:
            vlm_cfg = resolve_vlm_config(
                base_url=args.vlm_base_url,
                api_key=args.vlm_api_key,
                model=args.vlm_model,
                provider=args.vlm_provider,
                agy_model=args.agy_model,
            )
            curate_slides_dir(out_dir, vlm_cfg)

        if args.publish:
            publish_to_github(
                out_dir,
                repo=args.github_repo,
                img_format="webp",
                title_override=args.title,
                max_width=1280,
            )
    finally:
        adapter.cleanup(meta)


def curate_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="vid2slides-curate",
        description="Curate core slides & generate Markdown notes from an existing Vid2Slides output folder using a VLM.",
    )
    parser.add_argument("slides_dir", help="Path to output/<video_id> directory containing slides_index.json")
    parser.add_argument(
        "--vlm-provider",
        choices=["auto", "agy", "api"],
        default=None,
        help="VLM provider: auto (AGY first, fallback to .env API), agy, or api",
    )
    parser.add_argument("--agy-model", default=None, help="AGY model name (default: gemini-4-neon-medium)")
    parser.add_argument("--vlm-base-url", default=None, help="OpenAI-compatible VLM base URL")
    parser.add_argument("--vlm-api-key", default=None, help="VLM API key")
    parser.add_argument("--vlm-model", default=None, help="VLM model name")
    parser.add_argument("--batch-size", type=int, default=36, help="Slides per VLM grid batch (default: 36)")
    args = parser.parse_args(argv)

    cfg = resolve_vlm_config(
        base_url=args.vlm_base_url,
        api_key=args.vlm_api_key,
        model=args.vlm_model,
        batch_size=args.batch_size,
        provider=args.vlm_provider,
        agy_model=args.agy_model,
    )
    curate_slides_dir(Path(args.slides_dir).expanduser().resolve(), cfg)


def publish_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="vid2slides-publish",
        description="Publish Vid2Slides Markdown notes & images to a public GitHub repo with catalog index.",
    )
    parser.add_argument("slides_dir", help="Path to output/<video_id> directory")
    parser.add_argument("--repo", default=None, help="Target GitHub repo (default: whaili/vid2slides-notes)")
    parser.add_argument("--format", choices=["webp", "jpg", "png"], default="webp", help="Image format for publishing (default: webp)")
    parser.add_argument("--max-width", type=int, default=1280, help="Max image width in px for web viewing (default: 1280; 0=original)")
    parser.add_argument("--title", default=None, help="Optional custom clean title")
    args = parser.parse_args(argv)

    publish_to_github(
        Path(args.slides_dir).expanduser().resolve(),
        repo=args.repo,
        img_format=args.format,
        title_override=args.title,
        max_width=args.max_width,
    )


if __name__ == "__main__":
    main()
