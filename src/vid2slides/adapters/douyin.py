from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from vid2slides.adapters.base import FFmpegStreamMixin
from vid2slides.curator import load_dotenv
from vid2slides.models import VideoSourceMeta


def _resolve_douyin_credentials() -> tuple[str, str]:
    project_env = Path(__file__).resolve().parents[3] / ".env"
    dotenv = load_dotenv(project_env)
    if not dotenv and (Path.cwd() / ".env").exists():
        dotenv = load_dotenv(Path.cwd() / ".env")
    phone = (os.environ.get("DOUYIN_PHONE") or dotenv.get("DOUYIN_PHONE") or "").strip()
    pwd = (os.environ.get("DOUYIN_PWD") or dotenv.get("DOUYIN_PWD") or "").strip()
    return phone, pwd


class DouyinChromeAdapter(FFmpegStreamMixin):
    """Douyin adapter reusing the user's local Chrome + optional .env password login + ffmpeg HTTP stream."""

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
    def _osascript(script: str, args: list[str] | None = None, timeout: int = 15) -> str:
        cmd = ["osascript", "-e", script]
        if args:
            cmd.extend(args)
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if r.returncode != 0:
            raise RuntimeError(f"osascript failed: {r.stderr.strip()}")
        return r.stdout.strip()

    def _exec_js_in_tab(self, url_substr: str, js: str) -> str:
        script = """
on run argv
    set urlSubstr to item 1 of argv
    set jsCode to item 2 of argv
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if URL of t contains urlSubstr then
                    return execute t javascript jsCode
                end if
            end repeat
        end repeat
        return "__TAB_NOT_FOUND__"
    end tell
end run
"""
        return self._osascript(script, [url_substr, js])

    def _activate_tab(self, url_substr: str) -> None:
        script = """
on run argv
    set urlSubstr to item 1 of argv
    tell application "Google Chrome"
        activate
        repeat with w in windows
            set idx to 0
            repeat with t in tabs of w
                set idx to idx + 1
                if URL of t contains urlSubstr then
                    set active tab index of w to idx
                    set index of w to 1
                    return "ACTIVATED"
                end if
            end repeat
        end repeat
    end tell
end run
"""
        try:
            self._osascript(script, [url_substr])
        except Exception:
            pass

    def _open_or_find_tab(self, video_id: str, canonical_url: str) -> bool:
        if self._exec_js_in_tab(video_id, "location.href") != "__TAB_NOT_FOUND__":
            return False
        script = """
on run argv
    set targetUrl to item 1 of argv
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if URL of t contains "douyin.com" then
                    make new tab at end of tabs of w with properties {URL:targetUrl}
                    return "OPENED_IN_DOUYIN_WIN"
                end if
            end repeat
        end repeat
        if (count of windows) = 0 then
            make new window
        end if
        make new tab at end of tabs of front window with properties {URL:targetUrl}
        return "OPENED_IN_FRONT_WIN"
    end tell
end run
"""
        self._osascript(script, [canonical_url])
        return True

    def _close_tab(self, video_id: str) -> None:
        script = """
on run argv
    set urlSubstr to item 1 of argv
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if URL of t contains urlSubstr then
                    close t
                    return "CLOSED"
                end if
            end repeat
        end repeat
    end tell
end run
"""
        try:
            self._osascript(script, [video_id])
        except Exception:
            pass

    def _attempt_password_login(self, video_id: str, phone: str, pwd: str) -> str:
        """Click '密码登录', fill DOUYIN_PHONE / DOUYIN_PWD, and submit. Never attempts CAPTCHA bypass."""
        switch_js = """(function(){
  const vis = el => el && el.offsetParent !== null && getComputedStyle(el).visibility !== 'hidden';
  if (document.querySelector('input[type="password"]')) return 'ALREADY_PWD_TAB';
  const tab = Array.from(document.querySelectorAll('span,div,li,button')).find(
    el => el.children.length === 0 && vis(el) && (el.innerText || '').trim() === '密码登录'
  );
  if (tab) { tab.click(); return 'CLICKED_PWD_TAB'; }
  const openBtn = Array.from(document.querySelectorAll('button,div,span,a')).find(
    el => el.children.length === 0 && vis(el) && /^(登录|立即登录)$/.test((el.innerText || '').trim())
  );
  if (openBtn) { openBtn.click(); return 'CLICKED_OPEN_LOGIN'; }
  return 'NO_LOGIN_UI';
})()"""
        step1 = self._exec_js_in_tab(video_id, switch_js)
        if step1 == "CLICKED_OPEN_LOGIN":
            time.sleep(1.0)
            step1 = self._exec_js_in_tab(video_id, switch_js)
        if step1 == "CLICKED_PWD_TAB":
            time.sleep(0.8)
        elif step1 != "ALREADY_PWD_TAB":
            return step1

        fill_js = f"""(function(){{
  const vis = el => el && el.offsetParent !== null && getComputedStyle(el).visibility !== 'hidden';
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  const phoneInput = Array.from(document.querySelectorAll('input[placeholder*="手机号"]')).find(vis);
  const pwdInput = Array.from(document.querySelectorAll('input[type="password"]')).find(vis);
  if (!phoneInput || !pwdInput) return 'INPUTS_NOT_FOUND';
  phoneInput.focus();
  setter.call(phoneInput, {json.dumps(phone)});
  phoneInput.dispatchEvent(new Event('input', {{bubbles: true}}));
  phoneInput.dispatchEvent(new Event('change', {{bubbles: true}}));

  pwdInput.focus();
  setter.call(pwdInput, {json.dumps(pwd)});
  pwdInput.dispatchEvent(new Event('input', {{bubbles: true}}));
  pwdInput.dispatchEvent(new Event('change', {{bubbles: true}}));

  const btn = Array.from(document.querySelectorAll('button,div')).find(
    el => el.children.length === 0 && vis(el) && /^(登录|同意并登录)$/.test((el.innerText || '').trim())
  );
  if (!btn) return 'SUBMIT_NOT_FOUND';
  btn.click();
  return 'SUBMITTED';
}})()"""
        return self._exec_js_in_tab(video_id, fill_js)

    def resolve(self, raw_input: str) -> VideoSourceMeta:
        url = self._extract_url(raw_input)
        if not url:
            raise ValueError(f"No URL found in input: {raw_input!r}")
        video_id, canonical_url = self._resolve_video_id(url)
        opened_new = self._open_or_find_tab(video_id, canonical_url)
        phone, pwd = _resolve_douyin_credentials()

        js = """(function(){
  const vis = el => el && el.offsetParent !== null && getComputedStyle(el).visibility !== 'hidden';
  const v = Array.from(document.querySelectorAll("video")).find(x => x.videoWidth > 0);
  if (v && !v.paused) { v.pause(); v.muted = true; }
  const allRes = performance.getEntriesByType("resource");
  const primary = allRes.filter(e => e.name.includes("media-video") && !e.name.includes("preview"));
  const fallback = allRes.filter(e => e.name.includes("douyinvod.com") && !e.name.includes("media-audio") && !e.name.includes("preview"));
  const picked = primary.length ? primary : fallback;
  const best = picked.length ? picked[picked.length - 1].name : "";
  const hasLoginModal = !!Array.from(document.querySelectorAll('input[placeholder*="手机号"], input[type="password"]')).find(vis)
    || !!Array.from(document.querySelectorAll('span,div')).find(el => el.children.length === 0 && vis(el) && (el.innerText || '').trim() === '密码登录');
  const hasCaptcha = !!Array.from(document.querySelectorAll('[class*="captcha"], [id*="captcha"], iframe[src*="verify"], iframe[src*="captcha"]')).find(vis);
  return JSON.stringify({
    title: document.title,
    stream_url: best,
    duration: v ? v.duration : 0,
    width: v ? v.videoWidth : 0,
    height: v ? v.videoHeight : 0,
    has_login_modal: hasLoginModal,
    has_captcha: hasCaptcha
  });
})()"""
        t0 = time.time()
        deadline = t0 + 22.0
        info = None
        login_attempted = False
        captcha_seen = False

        try:
            while time.time() < deadline:
                out = self._exec_js_in_tab(video_id, js)
                if out and out != "__TAB_NOT_FOUND__":
                    parsed = json.loads(out)
                    if parsed.get("stream_url") and parsed.get("duration", 0) > 0:
                        info = parsed
                        break
                    if parsed.get("has_captcha"):
                        captcha_seen = True
                        break
                    if parsed.get("has_login_modal") and not login_attempted and phone and pwd:
                        login_attempted = True
                        print("[Douyin] Login modal detected; attempting password login via .env...")
                        status = self._attempt_password_login(video_id, phone, pwd)
                        print(f"[Douyin] Password login status: {status}")
                        if status == "SUBMITTED":
                            deadline = max(deadline, time.time() + 18.0)
                            time.sleep(2.5)
                            continue
                time.sleep(0.8)
        except Exception:
            if opened_new and not self.keep_tab:
                self._close_tab(video_id)
            raise

        if not info:
            # Keep the tab open and bring Chrome to the foreground so the user can complete verification/login.
            self._activate_tab(video_id)
            if captcha_seen:
                raise RuntimeError(
                    "DOUYIN_VERIFICATION_REQUIRED: Douyin triggered a security verification/CAPTCHA in Chrome. "
                    "The Chrome tab has been brought to the foreground—please complete verification and retry."
                )
            raise RuntimeError(
                "DOUYIN_LOGIN_REQUIRED: Timed out waiting for Douyin video stream in Chrome. "
                "The Chrome tab has been left open in the foreground—please log in to douyin.com and retry."
            )

        if opened_new and not self.keep_tab:
            self._close_tab(video_id)
            opened_new = False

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
