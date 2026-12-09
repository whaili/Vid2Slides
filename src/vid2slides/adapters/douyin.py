from __future__ import annotations

import json
import re
import subprocess
import time

from vid2slides.adapters.base import FFmpegStreamMixin
from vid2slides.models import VideoSourceMeta


class DouyinChromeAdapter(FFmpegStreamMixin):
    """Douyin adapter reusing the user's already-logged-in local Chrome + ffmpeg HTTP stream."""

    name = "douyin"

    def __init__(self, keep_tab: bool = False) -> None:
        self.keep_tab = keep_tab

    @staticmethod
    def _extract_url(raw_input: str) -> str | None:
        m = re.search(r"https?://[^\s\"'<>]+", raw_input)
        if not m:
            return None
        return m.group(0).rstrip(".,!?;:，。！？；：")

    def can_handle(self, raw_input: str) -> bool:
        url = self._extract_url(raw_input)
        if not url:
            return False
        return "douyin.com" in url or "iesdouyin.com" in url

    @staticmethod
    def _resolve_video_id(url: str) -> tuple[str, str]:
        m = re.search(r"/video/(\d+)", url)
        if m:
            vid = m.group(1)
            return vid, f"https://www.douyin.com/video/{vid}"

        r = subprocess.run(
            ["curl", "-sIL", "-m", "15", "-A", "Mozilla/5.0", url],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in r.stdout.splitlines():
            if line.lower().startswith("location:"):
                loc = line.split(":", 1)[1].strip()
                m2 = re.search(r"/video/(\d+)", loc)
                if m2:
                    vid = m2.group(1)
                    return vid, f"https://www.douyin.com/video/{vid}"
        raise RuntimeError(f"Could not resolve Douyin video ID from {url}")

    @staticmethod
    def _osascript(script: str, timeout: int = 10) -> str:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if r.returncode != 0:
            raise RuntimeError(f"osascript failed: {r.stderr.strip()}")
        return r.stdout.strip()

    def _exec_js_in_tab(self, url_substr: str, js: str) -> str:
        script = f"""
tell application "Google Chrome"
    repeat with w in windows
        repeat with t in tabs of w
            if URL of t contains {json.dumps(url_substr)} then
                return execute t javascript {json.dumps(js)}
            end if
        end repeat
    end repeat
    return "__TAB_NOT_FOUND__"
end tell
"""
        return self._osascript(script)

    def _open_or_find_tab(self, video_id: str, canonical_url: str) -> bool:
        if self._exec_js_in_tab(video_id, "location.href") != "__TAB_NOT_FOUND__":
            return False
        script = f"""
tell application "Google Chrome"
    repeat with w in windows
        repeat with t in tabs of w
            if URL of t contains "douyin.com" then
                make new tab at end of tabs of w with properties {{URL:{json.dumps(canonical_url)}}}
                return "OPENED_IN_DOUYIN_WIN"
            end if
        end repeat
    end repeat
    make new tab at end of tabs of front window with properties {{URL:{json.dumps(canonical_url)}}}
    return "OPENED_IN_FRONT_WIN"
end tell
"""
        self._osascript(script)
        return True

    def _close_tab(self, video_id: str) -> None:
        script = f"""
tell application "Google Chrome"
    repeat with w in windows
        repeat with t in tabs of w
            if URL of t contains {json.dumps(video_id)} then
                close t
                return "CLOSED"
            end if
        end repeat
    end repeat
end tell
"""
        try:
            self._osascript(script)
        except Exception:
            pass

    def resolve(self, raw_input: str) -> VideoSourceMeta:
        url = self._extract_url(raw_input)
        if not url:
            raise ValueError(f"No URL found in input: {raw_input!r}")
        video_id, canonical_url = self._resolve_video_id(url)
        opened_new = self._open_or_find_tab(video_id, canonical_url)

        js = """(function(){
  const v = Array.from(document.querySelectorAll("video")).find(x => x.videoWidth > 0);
  if (v && !v.paused) { v.pause(); v.muted = true; }
  const allRes = performance.getEntriesByType("resource");
  const primary = allRes.filter(e => e.name.includes("media-video") && !e.name.includes("preview"));
  const fallback = allRes.filter(e => e.name.includes("douyinvod.com") && !e.name.includes("media-audio") && !e.name.includes("preview"));
  const picked = primary.length ? primary : fallback;
  const best = picked.length ? picked[picked.length - 1].name : "";
  return JSON.stringify({
    title: document.title,
    stream_url: best,
    duration: v ? v.duration : 0,
    width: v ? v.videoWidth : 0,
    height: v ? v.videoHeight : 0
  });
})()"""
        t0 = time.time()
        info = None
        try:
            while time.time() - t0 < 20:
                out = self._exec_js_in_tab(video_id, js)
                if out and out != "__TAB_NOT_FOUND__":
                    parsed = json.loads(out)
                    if parsed.get("stream_url") and parsed.get("duration", 0) > 0:
                        info = parsed
                        break
                time.sleep(0.8)
        except Exception:
            if opened_new and not self.keep_tab:
                self._close_tab(video_id)
            raise

        if opened_new and not self.keep_tab:
            self._close_tab(video_id)
            opened_new = False

        if not info:
            raise RuntimeError(
                "Timed out waiting for Douyin video stream in Chrome. "
                "Please ensure Chrome is logged into douyin.com and retry."
            )

        return VideoSourceMeta(
            platform=self.name,
            video_id=video_id,
            canonical_url=canonical_url,
            title=info["title"],
            width=int(info["width"]),
            height=int(info["height"]),
            duration=float(info["duration"]),
            stream_url=info["stream_url"],
            headers={
                "Referer": "https://www.douyin.com/",
                "User-Agent": "Mozilla/5.0",
            },
            extra={"opened_new_tab": opened_new},
        )

    def cleanup(self, meta: VideoSourceMeta) -> None:
        if meta.extra.get("opened_new_tab") and not self.keep_tab:
            self._close_tab(meta.video_id)
