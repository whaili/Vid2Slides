from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image

from vid2slides.curator import load_dotenv
from vid2slides.models import format_section_heading

GH_BIN = shutil.which("gh") or "/opt/homebrew/bin/gh"
GIT_BIN = shutil.which("git") or "/usr/bin/git"


def clean_video_title(raw_title: str, fallback: str = "未命名视频笔记") -> str:
    if not raw_title:
        return fallback
    t = raw_title.strip()
    # Remove platform suffixes
    t = re.sub(r"\s*[-–—|_]\s*(抖音|Douyin|哔哩哔哩|bilibili|YouTube).*$", "", t, flags=re.I)
    # Remove hashtags like "# 大模型训练" or "#大模型"
    t = re.sub(r"#\s*[^\s#]+", "", t)
    # Clean trailing punctuation and whitespace
    t = re.sub(r"\s+", " ", t).strip(" 。，、；：.,;:|/-—")
    return t or fallback


def _fmt_ts(sec: float) -> str:
    m, s = divmod(int(round(sec)), 60)
    return f"{m:02d}:{s:02d}"


def _gh_anchor(heading: str) -> str:
    # GitHub heading anchor approximation (keeps CJK, letters, digits, hyphens)
    s = heading.strip().lower()
    s = re.sub(r"[^\w\u4e00-\u9fff\s-]", "", s)
    s = re.sub(r"\s+", "-", s)
    return s


def _run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + env.get("PATH", "")
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, check=check)


def resolve_github_repo(repo_arg: str | None = None) -> str:
    if repo_arg:
        return repo_arg.strip()
    dotenv = load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    return os.environ.get("GITHUB_NOTES_REPO") or dotenv.get("GITHUB_NOTES_REPO") or "whaili/vid2slides-notes"


def _ensure_local_repo(repo: str, cache_root: Path) -> Path:
    cache_root.mkdir(parents=True, exist_ok=True)
    local_dir = cache_root / repo.replace("/", "__")

    # Ensure remote repo exists (create public if missing)
    view = _run([GH_BIN, "repo", "view", repo], check=False)
    if view.returncode != 0:
        print(f"[Publish] Creating public GitHub repo {repo}...")
        _run(
            [
                GH_BIN,
                "repo",
                "create",
                repo,
                "--public",
                "--description",
                "Vid2Slides 自动生成的视频 PPT 精选笔记",
            ]
        )

    if not (local_dir / ".git").exists():
        if local_dir.exists():
            shutil.rmtree(local_dir)
        clone = _run([GH_BIN, "repo", "clone", repo, str(local_dir)], check=False)
        if clone.returncode != 0:
            # Empty repo fallback
            local_dir.mkdir(parents=True, exist_ok=True)
            _run([GIT_BIN, "init", "-b", "main"], cwd=local_dir)
            _run([GIT_BIN, "remote", "add", "origin", f"https://github.com/{repo}.git"], cwd=local_dir)
    else:
        _run([GIT_BIN, "pull", "--rebase", "origin", "main"], cwd=local_dir, check=False)

    # Ensure git identity in local repo
    name = _run([GIT_BIN, "config", "user.name"], cwd=local_dir, check=False).stdout.strip()
    if not name:
        _run([GIT_BIN, "config", "user.name", "whaili"], cwd=local_dir)
    email = _run([GIT_BIN, "config", "user.email"], cwd=local_dir, check=False).stdout.strip()
    if not email:
        _run([GIT_BIN, "config", "user.email", "whaili@users.noreply.github.com"], cwd=local_dir)

    # Ensure branch is main
    branch = _run([GIT_BIN, "rev-parse", "--abbrev-ref", "HEAD"], cwd=local_dir, check=False).stdout.strip()
    if branch and branch not in ("main", "HEAD"):
        _run([GIT_BIN, "branch", "-M", "main"], cwd=local_dir, check=False)
    elif not branch or branch == "HEAD":
        _run([GIT_BIN, "checkout", "-B", "main"], cwd=local_dir, check=False)

    return local_dir


def _convert_slide_image(src: Path, dst: Path, img_format: str, max_width: int = 1280) -> None:
    fmt = img_format.lower()
    with Image.open(src) as im:
        rgb = im.convert("RGB")
        if max_width > 0 and rgb.width > max_width:
            new_h = max(1, int(round(rgb.height * max_width / rgb.width)))
            rgb = rgb.resize((max_width, new_h), Image.Resampling.LANCZOS)
        if fmt == "webp":
            rgb.save(dst, format="WEBP", quality=82, method=4)
        elif fmt == "png":
            rgb.save(dst, format="PNG", optimize=True)
        else:
            rgb.save(dst, format="JPEG", quality=85, optimize=True)


def _render_article_readme(
    title: str,
    canonical_url: str,
    platform: str,
    original_count: int,
    items: list[dict[str, Any]],
    published_date: str,
) -> str:
    raw_sections: list[str] = []
    for item in items:
        sec = (item.get("section") or "").strip()
        if sec and sec not in raw_sections:
            raw_sections.append(sec)
    formatted_sections = {
        sec: format_section_heading(i, sec) for i, sec in enumerate(raw_sections, 1)
    }

    lines = [
        "[← 返回总目录](../../README.md)",
        "",
        f"# {title}",
        "",
        f"- **来源平台**：{platform}",
        f"- **原视频链接**：{canonical_url}",
        f"- **页面统计**：原始识别 {original_count} 页 → 精选核心 **{len(items)} 页**",
        f"- **发布日期**：{published_date}",
        "",
    ]

    if raw_sections:
        lines.append("## 📑 本篇目录")
        lines.append("")
        for sec in raw_sections:
            heading = formatted_sections[sec]
            lines.append(f"- [{heading}](#{_gh_anchor(heading)})")
        lines.append("")

    lines.append("---")
    lines.append("")

    current_sec = ""
    sec_idx = 0
    item_in_sec = 0
    for idx, item in enumerate(items, 1):
        sec = (item.get("section") or "").strip()
        if sec and sec != current_sec:
            sec_idx += 1
            item_in_sec = 0
            heading = formatted_sections.get(sec) or format_section_heading(sec_idx, sec)
            lines.append(f"## {heading}")
            lines.append("")
            current_sec = sec
        item_in_sec += 1
        num_label = f"{sec_idx}.{item_in_sec}" if sec_idx > 0 else f"{idx}"
        ts_str = _fmt_ts(item["rep_time"])
        slide_title = (item.get("title") or "").strip() or f"第 {item['page']} 页"
        summary = (item.get("summary") or "").strip()
        lines.append(f"### {num_label} {slide_title}（`{ts_str}`，原第 {item['page']} 页）")
        lines.append("")
        if summary:
            lines.append(f"> {summary}")
            lines.append("")
        lines.append(f"![{slide_title}](slides/{item['pub_filename']})")
        lines.append("")

    lines += [
        "---",
        "",
        "[← 返回总目录](../../README.md)",
        "",
    ]
    return "\n".join(lines)


def _render_root_readme(catalog: list[dict[str, Any]]) -> str:
    lines = [
        "# 📚 Vid2Slides 视频 PPT 精选笔记总目录",
        "",
        "本仓库由 [Vid2Slides](https://github.com/whaili/vid2slides-notes) 自动提取视频 PPT 并经 VLM 精选生成。",
        "",
        f"共收录 **{len(catalog)}** 篇笔记：",
        "",
        "| 日期 | 标题 | 精选页数 | 来源 | 阅读链接 |",
        "| --- | --- | :---: | :---: | :---: |",
    ]
    for entry in catalog:
        vid = entry["video_id"]
        title = entry["title"].replace("|", "\\|")
        pages = f"{entry['curated_count']} / {entry['original_count']}"
        platform = entry.get("platform", "douyin")
        link = f"[阅读笔记](notes/{vid}/README.md)"
        lines.append(f"| {entry['updated_at']} | **{title}** | {pages} | {platform} | {link} |")
    lines.append("")
    return "\n".join(lines)


def publish_to_github(
    slides_dir: Path,
    repo: str | None = None,
    img_format: str = "webp",
    title_override: str | None = None,
    max_width: int = 1280,
) -> dict[str, str]:
    target_repo = resolve_github_repo(repo)
    slides_dir = slides_dir.expanduser().resolve()

    curated_json = slides_dir / "curated" / "curated_index.json"
    base_json = slides_dir / "slides_index.json"
    if not base_json.exists():
        raise FileNotFoundError(f"slides_index.json not found in {slides_dir}")

    base_meta = json.loads(base_json.read_text(encoding="utf-8"))
    video_id = str(base_meta["video_id"])
    platform = base_meta.get("platform", "douyin")
    canonical_url = base_meta.get("canonical_url", "")
    original_count = int(base_meta.get("slide_count", len(base_meta.get("slides", []))))

    if curated_json.exists():
        cur_meta = json.loads(curated_json.read_text(encoding="utf-8"))
        raw_items = cur_meta.get("kept", [])
        src_img_root = slides_dir / "curated" / "slides"
        use_curated = True
    else:
        raw_items = base_meta.get("slides", [])
        src_img_root = (slides_dir / "slides") if (slides_dir / "slides").exists() else slides_dir
        use_curated = False

    clean_title = title_override or clean_video_title(base_meta.get("title", ""), fallback=f"视频笔记 {video_id}")
    published_date = datetime.now().strftime("%Y-%m-%d")

    cache_root = Path(__file__).resolve().parents[2] / ".publish_cache"
    local_repo = _ensure_local_repo(target_repo, cache_root)

    note_dir = local_repo / "notes" / video_id
    pub_slides_dir = note_dir / "slides"
    if pub_slides_dir.exists():
        shutil.rmtree(pub_slides_dir)
    pub_slides_dir.mkdir(parents=True, exist_ok=True)

    ext = "webp" if img_format.lower() == "webp" else ("png" if img_format.lower() == "png" else "jpg")
    prepared_items: list[dict[str, Any]] = []

    for idx, item in enumerate(raw_items, 1):
        src_name = item.get("curated_filename") if use_curated else item.get("filename")
        src_path = src_img_root / src_name if src_name else (slides_dir / item["filename"])
        if not src_path.exists():
            alt = slides_dir / "slides" / item["filename"]
            src_path = alt if alt.exists() else (slides_dir / item["filename"])
        if not src_path.exists():
            continue
        ts_slug = _fmt_ts(item["rep_time"]).replace(":", "m") + "s"
        pub_name = f"slide_{idx:03d}_{ts_slug}.{ext}"
        _convert_slide_image(src_path, pub_slides_dir / pub_name, ext, max_width=max_width)
        rec = dict(item)
        rec["pub_filename"] = pub_name
        prepared_items.append(rec)

    article_md = _render_article_readme(
        title=clean_title,
        canonical_url=canonical_url,
        platform=platform,
        original_count=original_count,
        items=prepared_items,
        published_date=published_date,
    )
    (note_dir / "README.md").write_text(article_md, encoding="utf-8")

    # Update catalog.json and root README.md
    catalog_path = local_repo / "catalog.json"
    catalog: list[dict[str, Any]] = []
    if catalog_path.exists():
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    catalog = [e for e in catalog if e.get("video_id") != video_id]
    catalog.insert(
        0,
        {
            "video_id": video_id,
            "title": clean_title,
            "platform": platform,
            "canonical_url": canonical_url,
            "original_count": original_count,
            "curated_count": len(prepared_items),
            "updated_at": published_date,
        },
    )
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    (local_repo / "README.md").write_text(_render_root_readme(catalog), encoding="utf-8")

    # Commit & push
    _run([GIT_BIN, "add", "."], cwd=local_repo)
    diff = _run([GIT_BIN, "diff", "--cached", "--quiet"], cwd=local_repo, check=False)
    if diff.returncode != 0:
        _run([GIT_BIN, "commit", "-m", f"publish: {clean_title} ({video_id})"], cwd=local_repo)
        _run([GIT_BIN, "push", "-u", "origin", "main"], cwd=local_repo)
    else:
        print("[Publish] No changes to commit.")

    article_url = f"https://github.com/{target_repo}/tree/main/notes/{video_id}"
    catalog_url = f"https://github.com/{target_repo}"
    print(
        f"PUBLISHED TO GITHUB!\n"
        f"  Title:       {clean_title}\n"
        f"  Article URL: {article_url}\n"
        f"  Catalog URL: {catalog_url}"
    )
    return {
        "title": clean_title,
        "article_url": article_url,
        "catalog_url": catalog_url,
        "repo": target_repo,
    }
