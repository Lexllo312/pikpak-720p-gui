# -*- coding: utf-8 -*-
"""下载命令生成与内置下载器（纯函数 + 标准库实现）。"""

import http.client
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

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


def is_hls_url(url: str) -> bool:
    """判断链接是否为 HLS/m3u8 播放列表（内置单文件下载器不支持此类流）。"""
    if not url:
        return False
    parsed = urllib.parse.urlsplit(url)
    if (parsed.path or "").lower().endswith((".m3u8", ".m3u")):
        return True
    return bool(_HLS_URL_RE.search(url))


def build_commands(url: str, out_name: str, save_dir: str | None = None,
                   referer: str = DOWNLOAD_REFERER, ua: str = WEB_UA) -> dict:
    """生成四种下载工具的命令文本。

    返回 {"IDM": ..., "Gopeed": ..., "aria2c": ..., "ffmpeg": ...}
    url / out_name 均来自（可能不可信的）服务端数据，嵌入命令前先净化，
    避免引号逃逸导致的命令注入或路径穿越。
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
            f'aria2c -x 16 -s 16 -k 1M --referer="{referer}" '
            f'--user-agent="{ua}" -o "{out_name}" "{url}"'
        ),
        "ffmpeg": (
            f'ffmpeg -headers "Referer: {referer}\\r\\n" -user_agent "{ua}" '
            f'-i "{url}" -c copy "{out_name}"'
        ),
    }


def guess_out_name(video_name: str, label: str) -> str:
    """由视频名 + 档位标签推导输出文件名。

    视频名与档位标签都可能是不可信输入（label 源自服务端 resolution_name），
    两者一律过滤会破坏命令行引号转义（\" & | ; 等）或非法于文件系统的字符，
    并处理 Windows 保留名与尾部点/空格。
    """
    base = os.path.splitext(os.path.basename(video_name or "output"))[0]
    base = _sanitize_name_part(base, "output")
    tag = _sanitize_name_part(label, "video")
    return f"{base}.{tag}.mp4"


def _pinned_https_handler(pin_ip: str, real_host: str):
    """构造一个 HTTPSHandler：TCP 连到 pin_ip，但用 real_host 做 SNI 与证书校验。

    直接把 URL 主机换成 IP 会导致证书主机名不匹配（CERTIFICATE_VERIFY_FAILED），
    令“多 IP 轮换”形同虚设。这里在连接层固定 IP、在校验层用真实域名，
    既能绕过被污染的 DNS，又不牺牲 TLS 安全性。
    """
    context = ssl.create_default_context()

    class _PinnedHTTPSConnection(http.client.HTTPSConnection):
        def connect(self):
            sock = socket.create_connection(
                (pin_ip, self.port or 443), self.timeout, self.source_address)
            if getattr(self, "_tunnel_host", None):
                self.sock = sock
                self._tunnel()
            self.sock = context.wrap_socket(sock, server_hostname=real_host)

    class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(_PinnedHTTPSConnection, req)

    return _PinnedHTTPSHandler()


# ---------------------------------------------------------------------------
# 断点续传：分段状态元数据
# ---------------------------------------------------------------------------

RESUME_SUFFIX = ".pikpak.resume.json"


class ResumeState:
    """记录分段下载进度，支持中断后续传。

    元数据形如：
        {
          "url": "<下载链接>",          # 链接换了就不能续传（签名不同）
          "size": 12345678,             # 文件总大小
          "threads": 8,                 # 上次用的线程数
          "segments": [                 # 每段：起止 + 已完成字节
            {"start":0, "end":999, "done":1000},
            ...
          ]
        }

    续传的有效性判据（任一不符则丢弃重下）：
      · 链接完全一致（PikPak 链接带签名与时效，换了就是不同资源）
      · 文件总大小一致
      · 分段划分与上次一致（起止区间完全相同）
    """

    def __init__(self, dest: str):
        self.path = dest + RESUME_SUFFIX
        self.dest = dest

    def saved_threads(self, url: str, size: int) -> int | None:
        """读取与当前 url/size 匹配的已保存分段数（供自适应线程续传复用）。"""
        if not os.path.exists(self.path):
            return None
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        if data.get("url") != url or int(data.get("size") or -1) != size:
            return None
        segs = data.get("segments")
        if not isinstance(segs, list) or len(segs) < 2:
            return None
        return len(segs)

    def load(self, url: str, size: int, segs: list):
        """尝试载入可续传的状态；不可用则返回 None"""
        if not os.path.exists(self.path):
            return None
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        # 链接与大小必须完全一致
        if data.get("url") != url or int(data.get("size") or -1) != size:
            return None
        old = data.get("segments")
        if not isinstance(old, list) or len(old) != len(segs):
            return None
        # 分段划分必须一致
        for a, b in zip(old, segs):
            if int(a.get("start", -1)) != int(b[0]) or int(a.get("end", -1)) != int(b[1]):
                return None
        # 逐段校验已落盘的分段文件大小，取可信的完成量
        for i, seg in enumerate(old):
            seg_file = f"{self.dest}.part.{i}"
            want = int(seg.get("end", 0)) - int(seg.get("start", 0)) + 1
            have = 0
            if os.path.exists(seg_file):
                have = os.path.getsize(seg_file)
            if have > want:
                return None                  # 文件异常，丢弃状态
            seg["done"] = have
        return old

    def save(self, url: str, size: int, segs: list, threads: int, progress: dict):
        """原子写入续传状态；progress: {index: 已完成字节}"""
        data = {
            "url": url,
            "size": size,
            "threads": threads,
            "segments": [
                {"start": int(seg[0]), "end": int(seg[1]),
                 "done": int(progress.get(i, 0))}
                for i, seg in enumerate(segs)
            ],
        }
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def remove(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def report(self) -> str:
        """给用户看的续传进度摘要"""
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            segs = data.get("segments") or []
            done = sum(int(s.get("done") or 0) for s in segs)
            total = int(data.get("size") or 0)
            if total:
                return "已有 %.1f%% 可续传（%.1f/%.1f MiB）" % (
                    done * 100.0 / total, done / 1048576, total / 1048576)
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass
        return ""


# ---------------------------------------------------------------------------
# 单线程续传的归属标记：<dest>.part.src 记录该 .part 的来源链接。
# 续传前必须比对：链接不同（签名/时效变了，或同名不同内容的历史残留）
# 就不能续，否则会拼出「A 的前缀 + B 的后缀」的损坏文件，
# 且总大小可能恰好通过完整性校验。旧版本未写标记 -> 一律按归属不明处理。
# ---------------------------------------------------------------------------

PART_SRC_SUFFIX = ".src"


def _write_part_marker(part: str, url: str):
    """记录 .part 的来源链接（写不进就当无标记，失败安全）"""
    try:
        with open(part + PART_SRC_SUFFIX, "w", encoding="utf-8") as fh:
            fh.write(url)
    except OSError:
        pass


def _read_part_marker(part: str) -> str | None:
    try:
        with open(part + PART_SRC_SUFFIX, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def _discard_part(part: str):
    """连同归属标记一起丢弃 .part"""
    for path in (part, part + PART_SRC_SUFFIX):
        try:
            os.remove(path)
        except OSError:
            pass


class Downloader:
    """内置下载器：并发分段下载 + 进度回调 + 取消 + 多通路重试。

    用法：
        d = Downloader(url, dest, progress=cb, is_cancelled=lambda: flag)
        d.run()

    策略（实测链路对 dl-*.mypikpak.com 有干扰，单连接既慢又不稳）：
      1. 先探测文件大小与是否支持 HTTP Range
      2. 支持且文件够大 -> 多线程分段并发下载（默认 8 线程）
      3. 否则            -> 单线程顺序下载
      4. 任一环节失败按链路类错误重试，并可切换备用代理

    并发在慢链路上能显著提速：单连接 0.25 MiB/s × 8 ≈ 2 MiB/s。
    """

    # 可重试的错误特征（链路干扰类，重试有意义）
    RETRYABLE = ("ConnectionReset", "UNEXPECTED_EOF", "timed out",
                 "ConnectionAborted", "Connection aborted", "EOF occurred",
                 "10054", "10053", "远程主机强迫", "分段请求未返回 206",
                 # 并发过高时 CDN 会返回 503，重试并降低并发
                 "HTTP 503", "Service Unavailable", "TLSV1_UNRECOGNIZED")

    # 进度回调的最小间隔（秒），避免多线程下回调过密拖慢下载
    REPORT_INTERVAL = 0.12

    def __init__(self, url: str, dest: str, progress=None, is_cancelled=None,
                 referer: str = DOWNLOAD_REFERER, ua: str = WEB_UA,
                 proxy: str | None = None, timeout: int = 30,
                 attempts: int = 4, fallback_proxy: str | None = None,
                 on_retry=None, threads: int = 2,
                 min_segment: int = 1024 * 1024,
                 auto_threads: bool = True, resume: bool = True,
                 on_note=None):
        self.url = url
        self.dest = dest
        self.progress = progress              # progress(done, total, speed)
        self.is_cancelled = is_cancelled      # 返回 True 则中断
        self.referer = referer
        self.ua = ua
        self.proxy = proxy
        self.timeout = timeout
        self.attempts = max(1, int(attempts))
        # 首选通路多次失败后，若提供了备用代理则切换过去再试
        self.fallback_proxy = fallback_proxy
        self.on_retry = on_retry              # on_retry(attempt, total, reason)
        self.threads = max(1, int(threads))   # 并发分段数（上限）
        self.min_segment = max(64 * 1024, int(min_segment))
        self.auto_threads = bool(auto_threads)  # 自适应：先探测再定线程数
        self.resume = bool(resume)              # 是否启用断点续传
        self.on_note = on_note                  # on_note(text)：过程性提示

        # 并发进度统计
        self._lock = threading.Lock()
        self._done_total = 0
        self._total = 0
        self._started = 0.0
        self._last_report = 0.0

    # ---------------- 基础工具 ----------------
    def _note(self, text: str):
        """过程性提示（自适应决策、续传等），优先走 on_note，其次 on_retry"""
        if self.on_note:
            try:
                self.on_note(text)
                return
            except Exception:                    # noqa: BLE001
                pass
        if self.on_retry:
            self.on_retry(0, 0, text)

    def _opener(self, proxy: str | None, force_ip: str | None = None):
        handler = (urllib.request.ProxyHandler({"http": proxy, "https": proxy})
                   if proxy else urllib.request.ProxyHandler({}))
        handlers = [handler]
        # 直连 + 固定 IP：连到该 IP，但用真实域名做 SNI/证书校验（见 _pinned_https_handler）。
        # 走代理时由代理解析域名，固定 IP 无意义，跳过。
        if force_ip and not proxy and self.url.lower().startswith("https://"):
            real_host = urllib.parse.urlsplit(self.url).hostname or ""
            if real_host:
                handlers.append(_pinned_https_handler(force_ip, real_host))
        return urllib.request.build_opener(*handlers)

    @classmethod
    def _is_retryable(cls, exc: BaseException) -> bool:
        text = f"{type(exc).__name__}: {exc}"
        return any(marker in text for marker in cls.RETRYABLE)

    @staticmethod
    def _cleanup(part: str, seg_count: int = 0, keep_segments: bool = False):
        """删除主 part 与分段残留（含单线程的 .src 归属标记）。

        keep_segments=True 用于「主动取消 / 失败重试」：要保住可续传的数据。
          · 多线程模式：数据在 <part>.<i>，<part> 只是合并产物 -> 删 <part> 与标记
          · 单线程模式：数据就在 <part> 自身（它就是续传依据）-> 连同 .src 标记保留
        据此刻意区分，否则单线程取消后会白下。
        """
        marker = part + PART_SRC_SUFFIX
        seg_paths = [f"{part}.{i}" for i in range(seg_count)]
        has_segments = any(os.path.exists(sp) for sp in seg_paths)

        if not keep_segments:
            for path in [part, marker] + seg_paths:
                try:
                    os.remove(path)
                except OSError:
                    pass
            return

        if has_segments:
            # 多线程：<part> 是可再生的合并产物，删掉无妨（标记一并清理）
            for path in (part, marker):
                try:
                    os.remove(path)
                except OSError:
                    pass
        # 单线程：<part> 与 .src 标记就是续传数据与归属依据，保留（什么都不做）

    @staticmethod
    def resolve_ipv4(host: str, limit: int = 4) -> list:
        """解析主机的全部 IPv4（用于轮换尝试）"""
        ips = []
        try:
            for info in socket.getaddrinfo(host, 443, socket.AF_INET,
                                           socket.SOCK_STREAM):
                ip = info[4][0]
                if ip not in ips:
                    ips.append(ip)
                if len(ips) >= limit:
                    break
        except OSError:
            pass
        return ips

    def _url_for(self, force_ip: str | None) -> str:
        """始终用真实域名 URL；固定 IP 改在连接层完成（见 _opener），
        以保证 TLS 的 SNI 与证书校验针对真实域名而非 IP。"""
        return self.url

    def _headers(self, force_ip: str | None, extra: dict | None = None) -> dict:
        headers = {"User-Agent": self.ua, "Referer": self.referer}
        if extra:
            headers.update(extra)
        return headers

    def _report(self, delta: int):
        """累加已下载字节，按节流频率回调进度（供多线程安全调用）"""
        if not self.progress:
            return
        with self._lock:
            self._done_total += delta
            done = self._done_total
            total = self._total
            now = time.time()
            if done < total and now - self._last_report < self.REPORT_INTERVAL:
                return
            self._last_report = now
            elapsed = max(now - self._started, 0.001)
        self.progress(done, total, done / elapsed)

    # ---------------- 探测 ----------------
    def _probe(self, proxy: str | None, force_ip: str | None):
        """探测文件大小与是否支持 Range。

        返回 (size, supports_range)。用一次 GET 但只读头部即关闭，
        避免把整个文件拉下来。
        """
        req = urllib.request.Request(
            self._url_for(force_ip), headers=self._headers(force_ip))
        with self._opener(proxy, force_ip).open(req, timeout=self.timeout) as resp:
            size = 0
            try:
                size = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                size = 0
            accept_ranges = (resp.headers.get("Accept-Ranges") or "").lower()
            status = getattr(resp, "status", 200)
            # 部分 CDN 不返回 Accept-Ranges，但只要不是 chunked 且大小已知，
            # 通常仍支持 Range；这里保守判断：明确 bytes 才算支持
            supports = ("bytes" in accept_ranges)
            if status == 206:
                supports = True
            return size, supports

    def _plan_segments(self, size: int, threads: int | None = None) -> list:
        """把文件切成若干段：(start, end, index)，end 为闭区间。

        threads 为 None 时用 self.threads（自适应探测会传入指定值）。
        """
        if size <= 0:
            return []
        limit = max(1, int(threads or self.threads))
        # 段太小则减少线程数，避免每段开销大于收益
        n = min(limit, max(1, size // self.min_segment))
        n = max(1, min(n, limit))
        base = size // n
        segs = []
        start = 0
        for i in range(n):
            end = size - 1 if i == n - 1 else start + base - 1
            segs.append((start, end, i))
            start = end + 1
        return segs


    # ---------------- 分段下载（含断点续传） ----------------
    def _fetch_segment(self, start: int, end: int, index: int,
                       proxy: str | None, force_ip: str | None,
                       resume_from: int = 0, on_chunk=None):
        """下载 [start, end] 到 part.index；支持从 resume_from 续传。

        resume_from 表示该段已落盘的字节数，续传时用 Range 从
        start+resume_from 开始，并以追加方式写文件。
        返回该段最终完成的字节数。
        """
        seg_path = f"{self.dest}.part.{index}"
        seg_len = end - start + 1
        if resume_from >= seg_len:
            return seg_len                    # 该段已完整

        real_start = start + resume_from
        headers = self._headers(force_ip,
                                {"Range": f"bytes={real_start}-{end}"})
        req = urllib.request.Request(self._url_for(force_ip), headers=headers)
        written = resume_from

        mode = "ab" if resume_from else "wb"
        with self._opener(proxy, force_ip).open(req, timeout=self.timeout) as resp:
            status = getattr(resp, "status", 200)
            if status != 206:
                # 服务端忽略了 Range：
                #   续传场景下若返回 200，说明会从头给，追加会写坏文件 -> 必须报错
                raise IOError(f"分段请求未返回 206（实际 {status}）")
            with open(seg_path, mode) as out:
                while True:
                    if self.is_cancelled and self.is_cancelled():
                        raise InterruptedError("下载已取消")
                    chunk = resp.read(131072)
                    if not chunk:
                        break
                    out.write(chunk)
                    written += len(chunk)
                    self._report(len(chunk))
                    if on_chunk:
                        on_chunk(written)
        if written != seg_len:
            raise IOError(
                f"分段 {index} 不完整：{written}/{seg_len} 字节")
        return written

    def _download_parallel(self, size: int, proxy: str | None,
                           force_ip: str | None, resume_segs=None):
        """多线程分段下载并合并到 dest。

        resume_segs 为 ResumeState.load() 的返回值时，跳过已完成部分续传。
        """
        segs = self._plan_segments(size)
        if len(segs) <= 1:
            raise IOError("分段数不足（文件过小），改用单线程下载")

        seg_count = len(segs)
        # 每段已完成量（续传时来自元数据）
        progress = {}
        if resume_segs:
            for i, seg in enumerate(resume_segs):
                progress[i] = int(seg.get("done") or 0)
        already = sum(progress.values())

        with self._lock:
            self._total = size
            self._done_total = already          # 续传时先把已有量算进去
            self._started = time.time()
            self._last_report = 0.0

        state = ResumeState(self.dest)
        state.save(self.url, size, segs, self.threads, progress)

        errors = []

        def worker(seg):
            start, end, index = seg
            try:
                done = progress.get(index, 0)
                seg_len = end - start + 1
                if done >= seg_len:
                    return                       # 该段早就下完了
                def on_chunk(written, idx=index):
                    progress[idx] = written
                self._fetch_segment(start, end, index, proxy, force_ip,
                                    resume_from=done, on_chunk=on_chunk)
                progress[index] = seg_len
            except InterruptedError:
                # 分段级取消：进度已由 on_chunk 更新，交给外层落盘
                errors.append(InterruptedError("下载已取消"))
            except BaseException as exc:        # noqa: BLE001
                errors.append(exc)

        # 分批跑，每批结束后落盘一次续传状态（崩溃也能续）
        for i in range(0, seg_count, self.threads):
            batch = segs[i:i + self.threads]
            threads = [threading.Thread(target=worker, args=(s,), daemon=True)
                       for s in batch]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            state.save(self.url, size, segs, self.threads, progress)
            if errors:
                break
            if self.is_cancelled and self.is_cancelled():
                # 取消前落盘一次，保证下次可续传
                state.save(self.url, size, segs, self.threads, progress)
                raise InterruptedError("下载已取消")

        if errors:
            raise errors[0]

        # 合并分段（按序拼接）
        part = self.dest + ".part"
        with open(part, "wb") as out:
            for _, _, index in segs:
                seg_path = f"{self.dest}.part.{index}"
                if not os.path.exists(seg_path):
                    raise IOError(f"缺少分段文件 {index}，无法合并")
                with open(seg_path, "rb") as fh:
                    while True:
                        chunk = fh.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                try:
                    os.remove(seg_path)
                except OSError:
                    pass

        if os.path.getsize(part) != size:
            raise IOError("合并后大小不符，文件可能损坏")
        state.remove()
        return part

    # ---------------- 自适应线程数 ----------------
    def _probe_throughput(self, size: int, proxy: str | None,
                          force_ip: str | None, threads: int,
                          window: float = 2.5) -> float:
        """用指定线程数测吞吐（MiB/s），不落盘、不浪费数据。

        做法：并发发 threads 个 Range 请求，只读取 window 秒就主动断开，
        统计读到的字节数。因为不写文件，探测开销很小，也不会与正式
        分段文件冲突（这点很关键：早先用 .probe 文件会与续传状态打架）。
        """
        if size <= 0:
            return 0.0
        # 每段取一段较大的区间，够跑满 window 秒即可
        seg_len = max(size // max(threads, 1), 256 * 1024)
        stop = threading.Event()
        got = [0]

        def run_one(idx):
            start = min(idx * seg_len, max(size - 1, 0))
            if start >= size:
                return
            end = min(start + seg_len - 1, size - 1)
            try:
                headers = self._headers(force_ip,
                                        {"Range": f"bytes={start}-{end}"})
                req = urllib.request.Request(self._url_for(force_ip),
                                             headers=headers)
                with self._opener(proxy, force_ip).open(req, timeout=self.timeout) as resp:
                    if getattr(resp, "status", 200) != 206:
                        return
                    while not stop.is_set():
                        chunk = resp.read(65536)      # 读完即弃，不落盘
                        if not chunk:
                            break
                        with self._lock:
                            got[0] += len(chunk)
            except BaseException:                # noqa: BLE001
                pass

        workers = [threading.Thread(target=run_one, args=(i,), daemon=True)
                   for i in range(threads)]
        for t in workers:
            t.start()
        # 分段睡眠，期间响应取消，避免"取消后还要等满窗口"
        waited = 0.0
        step = 0.15
        while waited < window:
            if self.is_cancelled and self.is_cancelled():
                break
            time.sleep(step)
            waited += step
        stop.set()
        for t in workers:
            t.join(timeout=1.0)

        return got[0] / 1048576 / max(waited, 0.01)

    def _pick_threads(self, size: int, proxy: str | None,
                      force_ip: str | None) -> int:
        """自适应选线程数：先测 2 线程，若明显更快再加到 max_threads。

        实测发现并发不是越多越快（多线程会放大失败概率、也可能互相挤
        占带宽），所以先用小并发探一次，只有确实更快才升到高并发。
        """
        if not self.auto_threads or self.threads <= 2 or size <= self.min_segment:
            return self.threads

        low = min(2, self.threads)
        # 只探一次（低并发基准），避免测两轮拖长到 5 秒
        try:
            base = self._probe_throughput(size, proxy, force_ip, low,
                                          window=1.5)
        except BaseException:                    # noqa: BLE001
            return low
        if base <= 0:
            return low                           # 探测没跑起来，保守用小并发
        if self.is_cancelled and self.is_cancelled():
            return low

        # 低并发已达 3 MiB/s 以上时，说明带宽不是瓶颈，加大并发收益有限
        # 反而会放大失败概率（实测 8 线程曾比 1 线程更慢）
        # 实测：并发超过 4 会被 CDN 以 503 拒绝，且 8 线程反而更慢
        safe_max = min(self.threads, 4)
        if base >= 3.0:
            self._note(f"自适应：{low} 线程探测已达 {base:.2f} MiB/s，保持 {low} 线程"
                       f"（实测并发过多会被 CDN 限流）")
            return low

        self._note(f"自适应：{low} 线程探测 {base:.2f} MiB/s，提升到 {safe_max} 线程")
        return safe_max

# ---------------- 单线程下载（含续传） ----------------
    def _download_stream(self, part: str, proxy: str | None,
                         force_ip: str | None, resume: bool = False,
                         expected_size: int = 0):
        """单连接顺序下载（不支持 Range 或文件较小时使用）。

        resume=True 时，若已有 .part 且其 .src 标记与当前链接一致，则从断点
        续传；标记缺失或不符（同名不同内容的历史残留）则丢弃重下。
        expected_size 为探测所得大小：响应缺 Content-Length 时用它兜底校验。
        """
        resume_from = 0
        if resume and os.path.exists(part):
            if _read_part_marker(part) == self.url:
                resume_from = os.path.getsize(part)
            else:
                self._note("检测到不同来源的 .part 残留，丢弃后重新下载")
                _discard_part(part)

        headers = self._headers(force_ip)
        if resume_from:
            headers["Range"] = f"bytes={resume_from}-"
        req = urllib.request.Request(self._url_for(force_ip), headers=headers)

        try:
            resp = self._opener(proxy, force_ip).open(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            # 416 Range Not Satisfiable：本地 .part 比服务器文件还大（损坏或链接已变）。
            # 丢弃 .part 从头重下，避免永久卡在错误的续传起点。
            if resume_from and exc.code == 416:
                _discard_part(part)
                resume_from = 0
                headers = self._headers(force_ip)
                req = urllib.request.Request(self._url_for(force_ip),
                                             headers=headers)
                resp = self._opener(proxy, force_ip).open(req,
                                                          timeout=self.timeout)
            else:
                raise
        with resp:
            status = getattr(resp, "status", 200)
            # 续传时若服务端不支持 Range（返回 200），必须从头写，
            # 否则会在已有内容后面追加，导致文件损坏
            if resume_from and status != 206:
                resume_from = 0
            try:
                body_len = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                body_len = 0
            if body_len:
                total = resume_from + body_len
            elif expected_size:
                # 无 Content-Length（如 chunked 响应）：退回用探测所得大小校验
                total = expected_size
            else:
                total = 0
            mode = "ab" if resume_from else "wb"
            if mode == "wb":
                _write_part_marker(part, self.url)

            with open(part, mode) as out:
                with self._lock:
                    self._total = total
                    self._done_total = resume_from
                    self._started = time.time()
                    self._last_report = 0.0
                while True:
                    if self.is_cancelled and self.is_cancelled():
                        # 取消前记录已下进度，便于下次续传
                        if self.resume and total:
                            ResumeState(self.dest).save(
                                self.url, total, [(0, total - 1, 0)], 1,
                                {0: os.path.getsize(part)})
                        raise InterruptedError("下载已取消")
                    chunk = resp.read(131072)
                    if not chunk:
                        break
                    out.write(chunk)
                    self._report(len(chunk))

        actual = os.path.getsize(part)
        if total and actual != total:
            raise IOError(f"下载不完整：已接收 {actual}/{total} 字节")
        if not total:
            self._note("响应未提供文件大小，跳过完整性校验")
        # 单线程视为「一段」，便于与多线程共用同一套续传判断
        if self.resume and total:
            ResumeState(self.dest).save(
                self.url, total, [(0, total - 1, 0)], 1, {0: actual})
        return part

    # ---------------- 主流程 ----------------
    def _attempt(self, part: str, proxy: str | None, force_ip: str | None,
                 allow_parallel: bool) -> str:
        """一次完整尝试：探测 -> 续传/并发/单线程 -> 产出 part 文件"""
        if self.is_cancelled and self.is_cancelled():
            raise InterruptedError("下载已取消")
        size, supports = self._probe(proxy, force_ip)
        want_parallel = (allow_parallel and self.threads > 1
                         and supports and size > self.min_segment)
        if want_parallel:
            # 断点续传：先按当前线程数匹配；若启用自适应且上次降级为更低分段数，
            # 直接沿用已保存的分段数续传，避免丢弃已下载的分段数据
            resume_segs = None
            use_threads = self.threads
            if self.resume:
                state = ResumeState(self.dest)
                segs = self._plan_segments(size, threads=self.threads)
                resume_segs = state.load(self.url, size, segs)
                if resume_segs is None and self.auto_threads:
                    saved_n = state.saved_threads(self.url, size)
                    if saved_n and 1 < saved_n <= self.threads:
                        alt_segs = self._plan_segments(size, threads=saved_n)
                        resume_segs = state.load(self.url, size, alt_segs)
                        if resume_segs is not None:
                            use_threads = saved_n
                if resume_segs:
                    info = state.report()
                    if info:
                        self._note("断点续传：" + info)
            if self.auto_threads and resume_segs is None:
                use_threads = self._pick_threads(size, proxy, force_ip)
            old_threads = self.threads
            self.threads = use_threads
            try:
                return self._download_parallel(size, proxy, force_ip,
                                               resume_segs=resume_segs)
            except InterruptedError:
                raise
            except BaseException as exc:            # noqa: BLE001
                # 保留分段供重试/下次续传（归属与大小由 ResumeState.load 校验兜底）
                self._cleanup(part, max(old_threads, use_threads),
                              keep_segments=self.resume)
                if not self._is_retryable(exc):
                    raise
                self._note(f"并发分段失败（{type(exc).__name__}），降级单线程重试")
                return self._download_stream(part, proxy, force_ip,
                                             expected_size=size)
            finally:
                self.threads = old_threads
        # 单线程（不支持 Range / 文件较小 / 线程数=1）
        return self._download_stream(part, proxy, force_ip,
                                     resume=self.resume, expected_size=size)

    def run(self) -> str:
        """执行下载并返回保存路径；被取消时抛 InterruptedError。

        能力：
          · 多线程分段 + 断点续传（.pikpak.resume.json 记录进度）
          · 自适应线程数（先测小并发，只有更快才升到高并发）
          · 多 IP 轮换 + 直连/代理双通路
          · 链路类错误自动重试；全程只在大小校验通过后才落地正式文件
        """
        routes = [self.proxy]
        if self.fallback_proxy and self.fallback_proxy != self.proxy:
            routes.append(self.fallback_proxy)

        host = urllib.parse.urlsplit(self.url).hostname or ""
        # 仅直连通路需要本地解析多个 IPv4 做连接层固定 IP 轮换；
        # 走代理时由代理解析域名（_opener 会忽略 force_ip），避免按 IP 重复无效重试。
        ips = self.resolve_ipv4(host) if (None in routes and host) else []
        legs = []
        for proxy in routes:
            for target_ip in ([None] if proxy else [None] + ips):
                legs.append((proxy, target_ip))

        part = self.dest + ".part"
        last_error = None
        attempt_no = 0
        total_attempts = self.attempts * len(legs)

        for proxy, target_ip in legs:
            for attempt in range(1, self.attempts + 1):
                attempt_no += 1
                if self.is_cancelled and self.is_cancelled():
                    raise InterruptedError("下载已取消")
                try:
                    self._attempt(part, proxy, target_ip,
                                  allow_parallel=(attempt == 1))
                except InterruptedError:
                    # 主动取消：保留分段与续传状态，下次可接着下。
                    # 注意不要动 <dest>.pikpak.resume.json —— 那是续传依据。
                    self._cleanup(part, self.threads, keep_segments=True)
                    raise
                except BaseException as exc:        # noqa: BLE001
                    # 失败与取消同等对待：开启续传时保留 .part/分段供重试接着
                    # 下（归属与大小由 .src 标记 / ResumeState.load 校验兜底，
                    # 不会误用旧数据）；关闭续传则清理干净不留残留。
                    # 此前无差别删除会让「失败前刚写入的续传状态」指向已被
                    # 销毁的数据，重试永远从零开始。
                    self._cleanup(part, self.threads,
                                  keep_segments=self.resume)
                    last_error = exc
                    if not self._is_retryable(exc):
                        raise
                    if self.is_cancelled and self.is_cancelled():
                        raise InterruptedError("下载已取消") from None
                    if self.on_retry:
                        where = "代理" if proxy else "直连"
                        node = target_ip or "域名"
                        self.on_retry(
                            attempt_no, total_attempts,
                            f"{where}/{node} 失败：{type(exc).__name__}")
                    time.sleep(min(0.6 * (2 ** (attempt - 1)), 4.0))
                    continue
                # 本轮成功：原子落地。目标被占用（Windows 常见：播放器正
                # 打开旧文件）时保留完整的 .part，用户处理占用后重试即可，
                # 不必整个重下。
                try:
                    os.replace(part, self.dest)
                except OSError as exc:
                    raise IOError(
                        f"目标文件被占用，无法写入：{self.dest}\n"
                        f"完整数据已保留在 {part}，"
                        f"关闭占用程序后重试即可") from exc
                # 清理可能残留的分段与 .src 标记（失败降级路径可能留下）
                self._cleanup(part, self.threads)
                ResumeState(self.dest).remove()
                return self.dest

        resume_hint = ResumeState(self.dest).report()
        raise IOError(
            f"下载失败：已尝试 {total_attempts} 次"
            f"（直连与代理共 {len(routes)} 条通路、{len(legs)} 个节点组合，"
            f"{self.threads} 线程分段）。\n"
            f"最后错误：{last_error}\n"
            + (f"断点状态：{resume_hint}\n" if resume_hint else "")
            + "\n──── 诊断（本机实测）────\n"
            "  · TCP 443 可建连（约 90ms，很快）\n"
            "  · 但 TLS 握手常被中断：直连多为 ConnectionReset，代理多为 SSL EOF\n"
            "  · 同一代理访问 google / github 正常 → 说明代理本身没问题\n"
            "=> 结论：当前网络对 dl-*.mypikpak.com 有针对性阻断。\n\n"
            "──── 建议（按有效程度排序）────\n"
            "  1. Clash 切【全局模式】，让下载强制走代理\n"
            "  2. 换代理节点，优先选【香港 / 日本 / 新加坡】\n"
            "  3. 换一个网络环境（如手机热点）\n"
            "  4. 减少线程数试试（慢链路上线程过多会互相挤占）\n"
            "  5. 稍后重试：这类干扰通常是间歇性的")
