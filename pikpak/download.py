# -*- coding: utf-8 -*-
"""下载命令生成、文件名防注入净化、HLS 识别与兼容 Downloader 包装。

v2.0 已移除 ~700 行手写多线程分段 / 自适应测速 / IP 固定代码，
实际下载能力交由 pikpak/engines.py（aria2c / ffmpeg / httpx 精简单流）承担。
"""

import os
import re
import urllib.parse

from .constants import DOWNLOAD_REFERER, WEB_UA

# 会破坏双引号包裹的命令行转义（" & | ; ` $ !）或非法于
# 文件系统的字符（\ / : * ? < > 以及控制字符），统一替换为下划线
_INVALID_FS_CHARS = re.compile(r'[\\/:*?"<>|&;`$!\x00-\x1f]')
# URL 中会破坏双引号命令上下文的字符（引号/感叹号/美元符/反引号/反斜杠/空白/控制符）——
# 百分号编码而非删除，既消除注入面（含 bash/PowerShell 的 $(...)、`...`、尾部 `\"` 逃逸）
# 又不破坏链接可用性（正常 URL 不会含这些裸字符）。
_URL_UNSAFE = re.compile(r'["!$`\\\x00-\x20\x7f]')
# 匹配 HLS 播放列表 URL（.m3u8 位于路径末尾或查询参数值里）
_HLS_URL_RE = re.compile(r'\.m3u8(?:$|[/?#&])', re.IGNORECASE)
# Windows 保留设备名（不区分大小写，任意扩展名均不可作为文件名）
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

# 单流兜底引擎的 .part 来源归属标记后缀
PART_SRC_SUFFIX = ".src"


def _sanitize_name_part(part: str, default: str) -> str:
    """净化文件名的一个组成部分：替换非法/危险字符，处理保留名与尾部点空格。

    label 来自服务端的 resolution_name，属不可信输入，必须与视频名一样过滤，
    否则含 " ; & / 等字符时会逃逸出下载命令的双引号或造成路径穿越。
    """
    cleaned = _INVALID_FS_CHARS.sub("_", part or "").strip(" .")
    if not cleaned:
        return default
    if cleaned.upper() in _WINDOWS_RESERVED:
        cleaned = f"_{cleaned}"
    return cleaned


def _sanitize_url(url: str) -> str:
    """把 URL 中会破坏双引号命令上下文的字符百分号编码（防命令注入）。"""
    return _URL_UNSAFE.sub(lambda m: urllib.parse.quote(m.group(0)), url or "")


def is_hls_url(url: str | None) -> bool:
    """判断链接是否为 HLS/m3u8 播放列表。"""
    if not url:
        return False
    parsed = urllib.parse.urlsplit(url)
    if (parsed.path or "").lower().endswith((".m3u8", ".m3u")):
        return True
    return bool(_HLS_URL_RE.search(url))


def build_commands(
    url: str,
    out_name: str,
    save_dir: str | None = None,
    referer: str = DOWNLOAD_REFERER,
    ua: str = WEB_UA,
) -> dict[str, str]:
    """生成四种外部下载工具的命令文本（自动净化防注入）。

    返回 {"IDM": ..., "Gopeed": ..., "aria2c": ..., "ffmpeg": ...}
    """
    save_dir = (save_dir or os.getcwd()).replace('"', "_")
    url = _sanitize_url(url)
    out_name = _sanitize_name_part(out_name, "output")
    return {
        "IDM": (
            f'IDMan.exe /d "{url}" /p "{save_dir}" /f "{out_name}" /a\n'
            f"  # 若报 403：IDM 选项 → 站点管理 给 *.mypikpak.com 补 Referer / User-Agent"
        ),
        "Gopeed": (
            f"URL        : {url}\n"
            f"Referer    : {referer}\n"
            f"User-Agent : {ua}"
        ),
        "aria2c": (
            f'aria2c -x 4 -s 4 -k 1M --referer="{referer}" '
            f'--user-agent="{ua}" -o "{out_name}" "{url}"'
        ),
        "ffmpeg": (
            f'ffmpeg -headers "Referer: {referer}\\r\\n" -user_agent "{ua}" '
            f'-i "{url}" -c copy "{out_name}"'
        ),
    }


def guess_out_name(video_name: str, label: str) -> str:
    """由视频名 + 档位标签推导输出文件名（防命令注入、路径穿越与保留名冲突）。"""
    base = os.path.splitext(os.path.basename(video_name or "output"))[0]
    base = _sanitize_name_part(base, "output")
    tag = _sanitize_name_part(label, "video")
    return f"{base}.{tag}.mp4"


class Downloader:
    """v1.0 兼容包装：委托给 pikpak.engines.DownloadDispatcher 执行。"""

    def __init__(
        self,
        url: str,
        dest: str,
        progress=None,
        is_cancelled=None,
        referer: str = DOWNLOAD_REFERER,
        ua: str = WEB_UA,
        proxy: str | None = None,
        timeout: int = 30,
        attempts: int = 3,
        fallback_proxy: str | None = None,
        on_retry=None,
        threads: int = 2,
        resume: bool = True,
        on_note=None,
        cfg: dict | None = None,
        dispatcher=None,
        **_compat_kwargs,
    ):
        self.url = url
        self.dest = dest
        self.progress = progress
        self.is_cancelled = is_cancelled
        self.referer = referer
        self.ua = ua
        self.proxy = proxy
        self.fallback_proxy = fallback_proxy
        self.timeout = timeout
        self.attempts = max(1, int(attempts))
        self.threads = max(1, int(threads))
        self.resume = bool(resume)
        self.on_note = on_note or (
            (lambda text: on_retry(0, 0, text)) if on_retry else None
        )
        self._cfg = cfg
        self._dispatcher = dispatcher

    def run(self) -> str:
        from .engines import DownloadDispatcher

        disp = self._dispatcher or DownloadDispatcher(
            cfg=self._cfg,
            timeout=self.timeout,
            attempts=self.attempts,
        )
        return disp.download(
            self.url,
            self.dest,
            referer=self.referer,
            ua=self.ua,
            proxy=self.proxy,
            fallback_proxy=self.fallback_proxy,
            threads=self.threads,
            resume=self.resume,
            on_progress=self.progress,
            on_note=self.on_note,
            is_cancelled=self.is_cancelled,
        )
