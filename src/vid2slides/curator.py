from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from vid2slides.models import clean_video_title


@dataclass
class VLMConfig:
    base_url: str
    api_key: str
    model: str
    batch_size: int = 36
    timeout_sec: int = 120
    target_ratio: str = "25%~45%"


def load_dotenv(env_path: Path) -> dict[str, str]:
    vals: dict[str, str] = {}
    if not env_path.exists():
        return vals
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals


def resolve_vlm_config(
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    env_file: Path | None = None,
    batch_size: int = 36,
) -> VLMConfig:
    dotenv = load_dotenv(env_file or (Path(__file__).resolve().parents[2] / ".env"))

    def _get(*keys: str) -> str:
        for k in keys:
            v = os.environ.get(k) or dotenv.get(k)
            if v:
                return v.strip()
        return ""

    final_base = (base_url or _get("VLM_BASE_URL", "OPENAI_BASE_URL")).rstrip("/")
    final_key = api_key or _get("VLM_API_KEY", "OPENAI_API_KEY")
    final_model = model or _get("VLM_MODEL", "OPENAI_MODEL")

    missing = []
    if not final_base:
        missing.append("VLM_BASE_URL")
    if not final_key:
        missing.append("VLM_API_KEY")
    if not final_model:
        missing.append("VLM_MODEL")
    if missing:
        raise RuntimeError(
            f"Missing VLM configuration: {', '.join(missing)}. "
            "Set them in .env, environment variables, or CLI flags."
        )
    return VLMConfig(
        base_url=final_base,
        api_key=final_key,
        model=final_model,
        batch_size=batch_size,
    )


def _fmt_ts(sec: float) -> str:
    m, s = divmod(int(round(sec)), 60)
    return f"{m:02d}:{s:02d}"


def build_batch_grid_jpeg(
    batch_slides: list[dict[str, Any]],
    slides_dir: Path,
    cols: int = 4,
    thumb_w: int = 440,
) -> bytes:
    thumb_h = 248
    for sl in batch_slides:
        p = (slides_dir / "slides" / sl["filename"]) if (slides_dir / "slides" / sl["filename"]).exists() else (slides_dir / sl["filename"])
        if p.exists():
            with Image.open(p) as im:
                thumb_h = max(120, int(round(thumb_w * im.height / max(1, im.width))))
            break

    pad = 10
    label_h = 30
    rows = max(1, (len(batch_slides) + cols - 1) // cols)
    sheet_w = cols * thumb_w + (cols + 1) * pad
    sheet_h = rows * (thumb_h + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (20, 20, 24))
    draw = ImageDraw.Draw(sheet)

    for idx, sl in enumerate(batch_slides):
        r, c = divmod(idx, cols)
        x = pad + c * (thumb_w + pad)
        y = pad + r * (thumb_h + label_h + pad)
        p = (slides_dir / "slides" / sl["filename"]) if (slides_dir / "slides" / sl["filename"]).exists() else (slides_dir / sl["filename"])
        if p.exists():
            im = Image.open(p).resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
            sheet.paste(im, (x, y))
        draw.rectangle([x, y + thumb_h, x + thumb_w, y + thumb_h + label_h], fill=(42, 42, 52))
        label = f"PAGE #{sl['page']:03d}  [{_fmt_ts(sl['rep_time'])}]"
        draw.text((x + 10, y + thumb_h + 7), label, fill=(255, 224, 102))

    buf = io.BytesIO()
    sheet.save(buf, format="JPEG", quality=82)
    return buf.getvalue()


def _extract_json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    # Strip markdown fences if present
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if m:
        text = m.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


def call_vlm_curate_batch(
    cfg: VLMConfig,
    video_title: str,
    batch_slides: list[dict[str, Any]],
    grid_jpeg: bytes,
    batch_idx: int,
    total_batches: int,
) -> dict[str, Any]:
    page_nums = [s["page"] for s in batch_slides]
    b64 = base64.b64encode(grid_jpeg).decode("ascii")

    prompt = f"""你是一个专业的技术课程与演示文稿（PPT）整理专家。
这张网格大图是知识类视频《{video_title}》的第 {batch_idx}/{total_batches} 批候选用页，包含页面编号 {page_nums[0]} 到 {page_nums[-1]}（每张小图底部黄字标注了 `PAGE #编号 [时间戳]`）。

请你严格完成**精选核心页面**任务：
1. **必须保留（kept）**：包含核心知识干货的页面，例如：公式推导、架构图/流程图、对比表格、关键原理图示、核心概念定义、重要总结页、以及封面/完整路线图。
2. **果断剔除（dropped）**：
   - 纯过场页 / 只有一句大字提问或章节标题的过渡页；
   - 画面发暗的淡入淡出转场帧；
   - 相邻两页中信息量较少、已被后一页完全包含的动画中间状态页；
   - 纯举例铺垫、信息密度很低的页面。
3. 整体保留比例建议控制在 {cfg.target_ratio} 左右（视本批干货密度灵活调整，宁缺毋滥，但绝不漏掉核心公式和关键架构图）。

请**仅输出合法 JSON**（不要输出多余解释），格式如下：
{{
  "kept": [
    {{
      "page": 13,
      "section": "01 整体认知",
      "title": "简短页面标题(6-16字)",
      "summary": "一句话概括该页核心知识点"
    }}
  ],
  "dropped": [
    {{
      "page": 18,
      "reason": "淡出过渡帧 / 纯过场页 / 已被第19页包含"
    }}
  ]
}}"""

    url = cfg.base_url
    if not url.endswith("/chat/completions"):
        url = f"{url}/chat/completions"

    payload = {
        "model": cfg.model,
        "temperature": 0.1,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    },
                ],
            }
        ],
    }

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg.api_key}",
        },
        method="POST",
    )
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=cfg.timeout_sec) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            content = body["choices"][0]["message"]["content"]
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
            return _extract_json_object(content)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")[:500]
            last_err = RuntimeError(f"VLM API HTTP {e.code}: {err_body}")
            if 400 <= e.code < 500 and e.code != 429:
                raise last_err from e
        except Exception as e:
            last_err = e
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    assert last_err is not None
    raise last_err


def build_curated_grid(
    kept_items: list[dict[str, Any]],
    slides_dir: Path,
    out_path: Path,
    cols: int = 4,
) -> Path:
    thumb_w = 480
    thumb_h = 270
    for item in kept_items:
        p = (slides_dir / "slides" / item["filename"]) if (slides_dir / "slides" / item["filename"]).exists() else (slides_dir / item["filename"])
        if p.exists():
            with Image.open(p) as im:
                thumb_h = max(120, int(round(thumb_w * im.height / max(1, im.width))))
            break

    pad = 12
    label_h = 30
    rows = max(1, (len(kept_items) + cols - 1) // cols)
    sheet_w = cols * thumb_w + (cols + 1) * pad
    sheet_h = rows * (thumb_h + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 24, 28))
    draw = ImageDraw.Draw(sheet)

    for idx, item in enumerate(kept_items):
        r, c = divmod(idx, cols)
        x = pad + c * (thumb_w + pad)
        y = pad + r * (thumb_h + label_h + pad)
        p = (slides_dir / "slides" / item["filename"]) if (slides_dir / "slides" / item["filename"]).exists() else (slides_dir / item["filename"])
        if p.exists():
            im = Image.open(p).resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
            sheet.paste(im, (x, y))
        label = f"#{idx + 1:02d} (orig #{item['page']:03d} | {_fmt_ts(item['rep_time'])})"
        draw.rectangle([x, y + thumb_h, x + thumb_w, y + thumb_h + label_h], fill=(32, 48, 38))
        draw.text((x + 8, y + thumb_h + 7), label, fill=(220, 255, 225))

    sheet.save(out_path, quality=88)
    return out_path


def write_curated_notes(
    meta: dict[str, Any],
    kept_items: list[dict[str, Any]],
    curated_dir: Path,
) -> Path:
    lines = [
        f"# {clean_video_title(meta.get('title', ''), fallback=str(meta.get('video_id', 'Vid2Slides')))}",
        "",
        f"- 原视频：{meta.get('canonical_url', '')}",
        f"- 原始页数：{meta.get('slide_count', 0)} 页 → 精选核心页：**{len(kept_items)} 页**",
        "",
        "---",
        "",
    ]
    current_section = ""
    for idx, item in enumerate(kept_items, 1):
        sec = (item.get("section") or "").strip()
        if sec and sec != current_section:
            lines.append(f"## {sec}")
            lines.append("")
            current_section = sec
        ts_str = _fmt_ts(item["rep_time"])
        title = item.get("title") or f"第 {item['page']} 页"
        summary = item.get("summary") or ""
        rel_img = f"slides/{item['curated_filename']}"
        lines.append(f"### {idx:02d}. {title}（{ts_str}，原第 {item['page']} 页）")
        lines.append("")
        if summary:
            lines.append(f"> {summary}")
            lines.append("")
        lines.append(f"![{title}]({rel_img})")
        lines.append("")

    notes_path = curated_dir / "notes.md"
    notes_path.write_text("\n".join(lines), encoding="utf-8")
    return notes_path


def curate_slides_dir(
    slides_dir: Path,
    cfg: VLMConfig,
) -> dict[str, Any]:
    index_path = slides_dir / "slides_index.json"
    if not index_path.exists():
        raise FileNotFoundError(f"slides_index.json not found in {slides_dir}")

    meta = json.loads(index_path.read_text(encoding="utf-8"))
    slides: list[dict[str, Any]] = meta["slides"]
    by_page = {s["page"]: s for s in slides}

    batches = [slides[i : i + cfg.batch_size] for i in range(0, len(slides), cfg.batch_size)]
    kept_map: dict[int, dict[str, Any]] = {}
    dropped_list: list[dict[str, Any]] = []

    for b_idx, batch in enumerate(batches, 1):
        print(
            f"[VLM {b_idx}/{len(batches)}] Sending pages "
            f"#{batch[0]['page']}..#{batch[-1]['page']} ({len(batch)} slides) to {cfg.model}..."
        )
        grid_bytes = build_batch_grid_jpeg(batch, slides_dir)
        result = call_vlm_curate_batch(
            cfg,
            meta.get("title", ""),
            batch,
            grid_bytes,
            b_idx,
            len(batches),
        )
        for item in result.get("kept", []):
            pno = int(item["page"])
            if pno in by_page:
                merged = dict(by_page[pno])
                merged["section"] = item.get("section", "")
                merged["title"] = item.get("title", "")
                merged["summary"] = item.get("summary", "")
                kept_map[pno] = merged
        for d in result.get("dropped", []):
            dropped_list.append(d)

    kept_sorted = [kept_map[p] for p in sorted(kept_map.keys())]

    curated_dir = slides_dir / "curated"
    curated_slides_dir = curated_dir / "slides"
    if curated_slides_dir.exists():
        shutil.rmtree(curated_slides_dir)
    curated_slides_dir.mkdir(parents=True, exist_ok=True)

    for idx, item in enumerate(kept_sorted, 1):
        src = (slides_dir / "slides" / item["filename"]) if (slides_dir / "slides" / item["filename"]).exists() else (slides_dir / item["filename"])
        ext = src.suffix or ".png"
        cur_name = f"core_{idx:03d}_orig{item['page']:03d}_{_fmt_ts(item['rep_time']).replace(':', 'm')}s{ext}"
        item["curated_page"] = idx
        item["curated_filename"] = cur_name
        if src.exists():
            shutil.copy2(src, curated_slides_dir / cur_name)

    grid_path = build_curated_grid(kept_sorted, slides_dir, curated_dir / "curated_grid.jpg")
    notes_path = write_curated_notes(meta, kept_sorted, curated_dir)

    out_meta = {
        "video_id": meta.get("video_id"),
        "title": meta.get("title"),
        "model": cfg.model,
        "original_count": len(slides),
        "curated_count": len(kept_sorted),
        "kept": kept_sorted,
        "dropped": dropped_list,
    }
    json_path = curated_dir / "curated_index.json"
    json_path.write_text(json.dumps(out_meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"CURATION DONE: {len(slides)} -> {len(kept_sorted)} core slides!\n"
        f"  Curated slides: {curated_slides_dir}\n"
        f"  Curated grid:   {grid_path}\n"
        f"  Markdown notes: {notes_path}\n"
        f"  Curated JSON:   {json_path}"
    )
    return out_meta
