# Vid2Slides

从包含 PPT 或演示文稿的视频（抖音、本地视频等）中，**零完整视频落盘**地自动提取幻灯片页面，支持渐进动画合并、VLM 核心页面精选、自动生成 Markdown 学习笔记，以及一键发布到 GitHub 在线阅读。

- 产品需求文档：[prd.md](./prd.md)
- 技术架构方案：[proposal.md](./proposal.md)
- 在线笔记示例仓库：[whaili/vid2slides-notes](https://github.com/whaili/vid2slides-notes)

## 核心特性

- **平台适配器架构（`VideoSourceAdapter`）**：外层抽帧、动画合并、去重与导出流程完全平台无关，平台差异隔离在 `vid2slides/adapters/` 下：
  - `DouyinChromeAdapter`：复用本机已登录 Chrome 解析签名流地址 + `ffmpeg` HTTP 流式分析与 Range Seek 抽帧（无需下载完整视频）
  - `LocalFileAdapter`：本地 MP4/MOV/MKV 视频直接分析
  - 后续可平滑扩展 B 站、YouTube 等适配器
- **抗字幕 & 渐进动画合并**：换页检测自动屏蔽底部字幕区；自动合并同一页累加型动画的中间状态，配合段尾 `0.25s` 局部细查，只保留信息最完整的最终帧。
- **VLM 精选核心页面 + 自动笔记**：将候选页分批拼成网格大图发送给 OpenAI 兼容视觉大模型（Qwen-VL / Gemini / GPT-4o / DeepSeek / Ollama），自动剔除过场页与过渡帧，生成按章节组织的 `notes.md`。
- **一键发布 GitHub**：自动清洗视频标题、维护总目录 `README.md` 与文章双向导航，发布时默认转为 **720p WebP（q=82）** 兼顾外网加载速度与公式清晰度。

## 安装

依赖：`Python >= 3.11`、`ffmpeg`、`uv`（发布功能需安装并登录 `gh` CLI）。

```bash
uv venv --python 3.12 .venv
uv pip install -e .
```

如需启用 `--curate`（VLM 精选），复制 `.env.example` 为 `.env` 并填写视觉模型配置：

```bash
cp .env.example .env
```

## 快速使用

```bash
# 1. 基础抽帧（默认输出 1080p JPG + 缩略图总览 preview_grid.jpg + slides_index.json）
.venv/bin/vid2slides "你的抖音分享文案或链接"

# 2. 一步到位：抽帧 + VLM 精选核心页 + 发布到 GitHub（自动转 720p WebP）
.venv/bin/vid2slides "你的抖音分享文案或链接" --curate --publish

# 3. 可选参数：输出格式（jpg/webp/png）、裁掉底部字幕区、跳过段尾细查
.venv/bin/vid2slides "你的抖音分享文案" --format webp --crop-bottom 0.16 --no-tail-refine

# 4. 对已抽好的目录单独运行 VLM 精选或发布到 GitHub
.venv/bin/vid2slides-curate output/<video_id>
.venv/bin/vid2slides-publish output/<video_id>
```
