# Vid2Slides

从包含 PPT 或演示文稿的视频（抖音、本地视频等）中，**零完整视频落盘**地自动提取幻灯片页面，支持渐进动画合并、VLM 核心页面精选、自动生成 Markdown 学习笔记，以及一键发布到 GitHub 在线阅读。

- 产品需求文档：[docs/prd.md](./docs/prd.md)
- 技术架构方案：[docs/proposal.md](./docs/proposal.md)
- 在线笔记仓库：[whaili/vid2slides-notes](https://github.com/whaili/vid2slides-notes)

## 目录结构

```text
Vid2Slides/
├── README.md                     # 项目总览与使用手册
├── pyproject.toml                # 包配置与 CLI 入口
├── .env.example                  # 抖音自动登录 / VLM 配置模板
├── .gitignore
├── docs/                         # 文档目录
│   ├── prd.md                    # 产品需求文档 (v0.2)
│   └── proposal.md               # 技术架构与实现方案 (v0.2)
├── src/                          # 源码目录（标准 src-layout）
│   └── vid2slides/
│       ├── __init__.py
│       ├── cli.py                # CLI 入口（vid2slides / vid2slides-curate / vid2slides-publish）
│       ├── models.py             # 核心数据模型
│       ├── pipeline.py           # 平台无关抽页流水线（抗字幕、动画合并、段尾细查、去重）
│       ├── exporters.py          # 图片（JPG/WebP/PNG）与缩略图总览导出
│       ├── curator.py            # VLM 核心页面精选（优先本地 agy 订阅，失败自动回退 API）与 Markdown 笔记生成
│       ├── publisher.py          # GitHub 笔记发布与总目录维护
│       └── adapters/             # 可插拔视频来源适配器层
│           ├── __init__.py       # SourceRegistry 路由器
│           ├── base.py           # VideoSourceAdapter 接口协议 + FFmpegStreamMixin
│           ├── douyin.py         # 抖音适配器（复用 Chrome 登录态 + .env 密码自动登录 + ffmpeg 流式读取）
│           └── local.py          # 本地视频文件适配器
└── output/                       # 运行产出目录（不入 Git）
    └── <video_id>/
        ├── slides/               # 原始抽取的全部页面
        ├── preview_grid.jpg      # 全部页面缩略图总览
        ├── slides_index.json     # 页面与时间戳索引
        └── curated/              # VLM 精选产出
            ├── slides/           # 精选核心页
            ├── curated_grid.jpg  # 精选页缩略图总览
            ├── curated_index.json
            └── notes.md          # 分章节 Markdown 学习笔记
```

## 安装

依赖：`Python >= 3.11`、`ffmpeg`、`uv`（发布功能需安装并登录 `gh` CLI）。

```bash
uv venv --python 3.12 .venv
uv pip install -e .
```

如需启用 `--curate`（VLM 精选）：
- 默认 `--vlm-provider auto`：**优先使用本机 `agy` 本地订阅（默认模型 `gemini-4-neon-medium`）**，失败时自动回退到 `.env` 中的 OpenAI 兼容视觉 API；
- 抖音登录过期时，如 `.env` 中配置了 `DOUYIN_PHONE` / `DOUYIN_PWD` 会自动尝试密码登录；如触发风控验证则会保留并前置 Chrome 标签页等待手动确认。

```bash
cp .env.example .env
```

## 快速使用

```bash
# 1. 基础抽帧（默认输出 1080p JPG 到 output/<video_id>/slides/ + preview_grid.jpg）
.venv/bin/vid2slides "你的抖音分享文案或链接"

# 2. 一步到位：抽帧 + VLM 精选核心页 + 发布到 GitHub（自动转 720p WebP）
.venv/bin/vid2slides "你的抖音分享文案或链接" --curate --publish

# 3. 可选参数：输出格式（jpg/webp/png）、裁掉底部字幕区、跳过段尾细查
.venv/bin/vid2slides "你的抖音分享文案" --format webp --crop-bottom 0.16 --no-tail-refine

# 4. 对已抽好的目录单独运行 VLM 精选或发布到 GitHub
.venv/bin/vid2slides-curate output/<video_id>
.venv/bin/vid2slides-curate output/<video_id> --vlm-provider api   # 强制走 .env API
.venv/bin/vid2slides-curate output/<video_id> --agy-model gemini-4-neon-medium
.venv/bin/vid2slides-publish output/<video_id>
```

## 单元测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```
