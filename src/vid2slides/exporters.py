from __future__ import annotations

import concurrent.futures
import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from vid2slides.adapters.base import VideoSourceAdapter
from vid2slides.models import SlideCandidate, VideoSourceMeta


def fmt_ts(sec: float) -> str:
    m, s = divmod(int(round(sec)), 60)
    return f"{m:02d}m{s:02d}s"


def export_images(
    adapter: VideoSourceAdapter,
    meta: VideoSourceMeta,
    slides: list[SlideCandidate],
    out_dir: Path,
    img_format: str = "jpg",
    crop_bottom: float = 0.0,
    max_workers: int = 4,
) -> tuple[int, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    slides_subdir = out_dir / "slides"
    slides_subdir.mkdir(parents=True, exist_ok=True)
    fmt = img_format.lower()
    ext = "jpg" if fmt in ("jpg", "jpeg") else ("webp" if fmt == "webp" else "png")

    for old in slides_subdir.glob("slide_*.*"):
        old.unlink()

    for idx, sl in enumerate(slides, 1):
        sl.page = idx
        sl.filename = f"slide_{idx:03d}_{fmt_ts(sl.rep_time)}.{ext}"

    ok_cnt = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [
            pool.submit(
                adapter.fetch_hd_frame,
                meta,
                sl.rep_time,
                slides_subdir / sl.filename,
                crop_bottom,
                ext,
            )
            for sl in slides
        ]
        for fut in concurrent.futures.as_completed(futs):
            if fut.result():
                ok_cnt += 1

    grid_path = build_contact_sheet(slides, out_dir)
    return ok_cnt, grid_path


def build_contact_sheet(slides: list[SlideCandidate], out_dir: Path, cols: int = 4) -> Path:
    thumb_w = 480
    # Determine aspect ratio from first existing slide
    thumb_h = 270
    for sl in slides:
        p = (out_dir / "slides" / sl.filename) if (out_dir / "slides" / sl.filename).exists() else (out_dir / sl.filename)
        if p.exists():
            with Image.open(p) as im:
                thumb_h = max(120, int(round(thumb_w * im.height / max(1, im.width))))
            break

    pad = 12
    label_h = 28
    rows = max(1, (len(slides) + cols - 1) // cols)
    sheet_w = cols * thumb_w + (cols + 1) * pad
    sheet_h = rows * (thumb_h + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 24, 28))
    draw = ImageDraw.Draw(sheet)

    for idx, sl in enumerate(slides):
        r, c = divmod(idx, cols)
        x = pad + c * (thumb_w + pad)
        y = pad + r * (thumb_h + label_h + pad)
        img_path = (out_dir / "slides" / sl.filename) if (out_dir / "slides" / sl.filename).exists() else (out_dir / sl.filename)
        if img_path.exists():
            im = Image.open(img_path).resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
            sheet.paste(im, (x, y))
        tag = " *" if sl.tail_refined else ""
        label = f"#{sl.page:02d}  {fmt_ts(sl.rep_time)}{tag}  ({sl.start_time:.0f}s-{sl.end_time:.0f}s)"
        draw.rectangle([x, y + thumb_h, x + thumb_w, y + thumb_h + label_h], fill=(38, 38, 44))
        draw.text((x + 8, y + thumb_h + 6), label, fill=(235, 235, 240))

    grid_path = out_dir / "preview_grid.jpg"
    sheet.save(grid_path, quality=88)
    return grid_path


def write_index_json(
    meta: VideoSourceMeta,
    slides: list[SlideCandidate],
    out_dir: Path,
    elapsed_sec: float,
    crop_bottom: float,
) -> Path:
    payload: dict[str, Any] = {
        "platform": meta.platform,
        "video_id": meta.video_id,
        "canonical_url": meta.canonical_url,
        "title": meta.title,
        "width": meta.width,
        "height": meta.height,
        "duration": meta.duration,
        "crop_bottom": crop_bottom,
        "slide_count": len(slides),
        "elapsed_sec": round(elapsed_sec, 2),
        "slides": [s.to_dict() for s in slides],
    }
    path = out_dir / "slides_index.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    return path
