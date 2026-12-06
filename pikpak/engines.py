# -*- coding: utf-8 -*-
"""下载引擎抽象与调度器：aria2c / ffmpeg / httpx 精简单流兜底。

探测顺序：配置显式路径 > 环境变量（PIKPAK_ARIA2C / PIKPAK_FFMPEG） > ./bin/ > PATH。
所有引擎实现统一的 BaseEngine.download(...) 接口。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass

import httpx
from tenacity import (
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from .config import ENV_ARIA2C, ENV_FFMPEG
from .constants import DOWNLOAD_REFERER, WEB_UA
from .download import PART_SRC_SUFFIX, is_hls_url

# Windows 下隐藏外部工具的黑框控制台窗口
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 单连接流式兜底引擎可重试错误特征
_RETRYABLE_STREAM_MARKERS = (
    "HTTP 503",
    "HTTP 502",
    "HTTP 504",
    "HTTP 429",
    "网络错误",
    "ConnectionReset",
    "UNEXPECTED_EOF",
    "timed out",
    "RemoteProtocolError",
    "ReadError",
    "ConnectError",
)

# aria2c 控制台实时进度行：
#   [#1a2b3c 12MiB/100MiB(12%) CN:2 DL:2.5MiB ETA:35s]
#   [#1a2b3c 512KiB/10MiB(5%) CN:1 DL:128KiB/s]
_ARIA2_PROG_RE = re.compile(
    r"\[#[0-9a-fA-F]+\s+"
    r"(?P<done>[0-9.]+)(?P<done_u>[KMGT]?i?B)/"
    r"(?P<total>[0-9.]+)(?P<total_u>[KMGT]?i?B)"
    r"(?:\([^)]*\))?"
    r".*?DL:(?P<speed>[0-9.]+)(?P<speed_u>[KMGT]?i?B)(?:/s)?",
    re.IGNORECASE,
)

_SIZE_UNITS = {
    "b": 1,
    "kb": 1000,
    "kib": 1024,
    "mb": 1000 ** 2,
    "mib": 1024 ** 2,
    "gb": 1000 ** 3,
    "gib": 1024 ** 3,
    "tb": 1000 ** 4,
    "tib": 1024 ** 4,
}


class DownloadError(IOError):
    """下载失败（附带可读诊断或 HTTP 状态码）。"""


class MissingEngineError(DownloadError):
    """缺少必需外部引擎（例如下载 HLS/m3u8 流但本机未安装 ffmpeg）。"""


@dataclass(frozen=True)
class EngineInfo:
    """外部下载引擎的探测结果。"""

    name: str
    available: bool
    path: str | None = None
    version: str = ""
    source: str = "missing"  # "config" | "env" | "bin" | "path" | "missing"


def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _parse_size(value: str, unit: str) -> int:
    mult = _SIZE_UNITS.get((unit or "b").lower(), 1)
    try:
        return int(float(value) * mult)
    except (TypeError, ValueError):
        return 0


def _probe_version(name: str, exe_path: str, timeout: float = 5.0) -> str:
    """读取 aria2c / ffmpeg 的首行版本信息（失败返回空串）。"""
    flag = "--version" if name == "aria2c" else "-version"
    try:
        proc = subprocess.run(
            [exe_path, flag],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    output = (proc.stdout or proc.stderr or "").strip()
    if not output:
        return ""
    first_line = output.splitlines()[0].strip()
    # 提取更紧凑的版本号
    m = re.search(r"version\s+([^\s,]+)", first_line, re.IGNORECASE)
    return m.group(1) if m else first_line[:60]


def _resolve_candidate(path: str | None) -> str | None:
    if not path:
        return None
    p = os.path.expanduser(path.strip().strip('"'))
    if not p:
        return None
    if os.path.isfile(p):
        return os.path.abspath(p)
    found = shutil.which(p)
    return os.path.abspath(found) if found else None


def detect_engine(
    name: str,
    configured_path: str | None = None,
    project_root: str | None = None,
    *,
    probe_version: bool = True,
) -> EngineInfo:
    """按「配置路径 > 环境变量 > ./bin/ > PATH」顺序探测外部引擎。"""
    env_key = ENV_ARIA2C if name == "aria2c" else ENV_FFMPEG
    root = project_root or _project_root()
    bin_names = (f"{name}.exe", name) if os.name == "nt" else (name, f"{name}.exe")

    checks: list[tuple[str, str | None]] = [
        ("config", _resolve_candidate(configured_path)),
        ("env", _resolve_candidate(os.environ.get(env_key))),
    ]
    for bname in bin_names:
        cand = os.path.join(root, "bin", bname)
        if os.path.isfile(cand):
            checks.append(("bin", os.path.abspath(cand)))
            break
    which_path = shutil.which(name)
    checks.append(("path", os.path.abspath(which_path) if which_path else None))

    for source, exe in checks:
        if exe:
            ver = _probe_version(name, exe) if probe_version else ""
            return EngineInfo(
                name=name,
                available=True,
                path=exe,
                version=ver,
                source=source,
            )
    return EngineInfo(name=name, available=False, path=None, version="", source="missing")


def detect_engines(
    cfg: dict | None = None,
    project_root: str | None = None,
    *,
    probe_version: bool = True,
) -> dict[str, EngineInfo]:
    """同时探测 aria2c 与 ffmpeg 的可用状态。"""
    cfg = cfg or {}
    return {
        "aria2c": detect_engine(
            "aria2c",
            configured_path=cfg.get("aria2c_path"),
            project_root=project_root,
            probe_version=probe_version,
        ),
        "ffmpeg": detect_engine(
            "ffmpeg",
            configured_path=cfg.get("ffmpeg_path"),
            project_root=project_root,
            probe_version=probe_version,
        ),
    }


def _emit_note(on_note, message: str) -> None:
    if on_note:
        try:
            on_note(message)
        except Exception:  # noqa: BLE001
            pass


def _is_socks_proxy(proxy: str | None) -> bool:
    return bool(proxy and proxy.strip().lower().startswith("socks"))


def _terminate_process(proc: subprocess.Popen, *, send_q: bool = False) -> None:
    """优雅终止外部子进程，超时强杀。"""
    if proc.poll() is not None:
        return
    if send_q and proc.stdin is not None:
        try:
            proc.stdin.write("q\n")
            proc.stdin.flush()
            proc.wait(timeout=0.8)
            return
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    try:
        proc.terminate()
        proc.wait(timeout=1.0)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
            proc.wait(timeout=0.5)
        except (OSError, subprocess.SubprocessError):
            pass


class BaseEngine:
    """所有下载引擎实现的统一契约。"""

    name: str = "base"

    def download(
        self,
        url: str,
        dest: str,
        *,
        referer: str = DOWNLOAD_REFERER,
        ua: str = WEB_UA,
        proxy: str | None = None,
        threads: int = 2,
        resume: bool = True,
        on_progress=None,     # (done_bytes, total_bytes, speed_bps)
        on_note=None,         # (message: str)
        is_cancelled=None,    # () -> bool
    ) -> str:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# 1. Aria2Engine：直链首选外部多线程分段引擎
# ---------------------------------------------------------------------------

def parse_aria2_progress(line: str) -> tuple[int, int, float] | None:
    """解析 aria2c 进度行，返回 (done_bytes, total_bytes, speed_bps) 或 None。"""
    m = _ARIA2_PROG_RE.search(line or "")
    if not m:
        return None
    done = _parse_size(m.group("done"), m.group("done_u"))
    total = _parse_size(m.group("total"), m.group("total_u"))
    speed = float(_parse_size(m.group("speed"), m.group("speed_u")))
    return done, total, speed


class Aria2Engine(BaseEngine):
    """基于本机 aria2c 的直链下载引擎（原生分段并发 + .aria2 断点续传）。"""

    name = "aria2c"
    MAX_THREADS = 4  # 实测 PikPak CDN 超过 4 并发易触发 503 限流

    def __init__(self, executable: str):
        self.executable = executable

    def build_args(
        self,
        url: str,
        dest: str,
        *,
        referer: str = DOWNLOAD_REFERER,
        ua: str = WEB_UA,
        proxy: str | None = None,
        threads: int = 2,
        resume: bool = True,
    ) -> list[str]:
        capped = max(1, min(int(threads or 2), self.MAX_THREADS))
        abs_dest = os.path.abspath(dest)
        dest_dir = os.path.dirname(abs_dest) or os.getcwd()
        dest_name = os.path.basename(abs_dest)
        args = [
            self.executable,
            f"--continue={'true' if resume else 'false'}",
            "--allow-overwrite=true",
            "--auto-file-renaming=false",
            "--file-allocation=none",
            "-x", str(capped),
            "-s", str(capped),
            "-k", "1M",
            "--max-tries=5",
            "--retry-wait=2",
            "--connect-timeout=20",
            "--timeout=30",
            f"--referer={referer}",
            f"--user-agent={ua}",
            "--summary-interval=1",
            "--console-log-level=warn",
            "--download-result=hide",
            f"--dir={dest_dir}",
            f"--out={dest_name}",
        ]
        if proxy and not _is_socks_proxy(proxy):
            args.append(f"--all-proxy={proxy}")
        args.append(url)
        return args

    def download(
        self,
        url: str,
        dest: str,
        *,
        referer: str = DOWNLOAD_REFERER,
        ua: str = WEB_UA,
        proxy: str | None = None,
        threads: int = 2,
        resume: bool = True,
        on_progress=None,
        on_note=None,
        is_cancelled=None,
    ) -> str:
        if is_cancelled and is_cancelled():
            raise InterruptedError("下载已取消")

        abs_dest = os.path.abspath(dest)
        dest_dir = os.path.dirname(abs_dest)
        if dest_dir:
            os.makedirs(dest_dir, exist_ok=True)

        args = self.build_args(
            url,
            abs_dest,
            referer=referer,
            ua=ua,
            proxy=proxy,
            threads=threads,
            resume=resume,
        )
        capped = max(1, min(int(threads or 2), self.MAX_THREADS))
        _emit_note(on_note, f"使用 aria2c 引擎下载（{capped} 线程{'，断点续传' if resume else ''}）")

        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )

        tail_lines: list[str] = []

        def _reader():
            assert proc.stdout is not None
            buf = ""
            while True:
                ch = proc.stdout.read(1)
                if not ch:
                    break
                if ch in ("\r", "\n"):
                    line = buf.strip()
                    buf = ""
                    if not line:
                        continue
                    prog = parse_aria2_progress(line)
                    if prog and on_progress:
                        on_progress(*prog)
                    else:
                        tail_lines.append(line)
                        if len(tail_lines) > 20:
                            del tail_lines[0]
                else:
                    buf += ch
            if buf.strip():
                line = buf.strip()
                prog = parse_aria2_progress(line)
                if prog and on_progress:
                    on_progress(*prog)
                else:
                    tail_lines.append(line)

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        cancelled = False
        while proc.poll() is None:
            if is_cancelled and is_cancelled():
                cancelled = True
                _terminate_process(proc)
                break
            time.sleep(0.08)

        reader_thread.join(timeout=2.0)

        if cancelled or (is_cancelled and is_cancelled()):
            raise InterruptedError("下载已取消")

        rc = proc.returncode
        if rc != 0:
            detail = " | ".join(tail_lines[-5:]) or f"exit code {rc}"
            # 保留常见 HTTP 鉴权/过期状态码便于队列第 2 轮自动刷新链接
            if rc == 24 and "401" not in detail and "403" not in detail:
                detail = f"HTTP 403 鉴权失败（{detail}）"
            elif rc == 3 and "404" not in detail:
                detail = f"HTTP 404 资源不存在或链接已过期（{detail}）"
            raise DownloadError(f"aria2c 下载失败（退出码 {rc}）：{detail}")

        if not os.path.exists(abs_dest):
            raise DownloadError(f"aria2c 已退出但未找到输出文件：{abs_dest}")
        return dest


# ---------------------------------------------------------------------------
# 2. FfmpegEngine：HLS / .m3u8 原生流下载与解密合并
# ---------------------------------------------------------------------------

def parse_ffmpeg_progress(block: dict[str, str], elapsed: float) -> tuple[int, int, float] | None:
    """从 ffmpeg -progress pipe:1 的键值块解析 (done_bytes, total_bytes, speed_bps)。"""
    raw_size = block.get("total_size")
    if not raw_size or raw_size == "N/A":
        return None
    try:
        done = int(raw_size)
    except ValueError:
        return None
    if done < 0:
        return None
    speed = done / max(elapsed, 0.1)
    return done, 0, speed


class FfmpegEngine(BaseEngine):
    """基于本机 ffmpeg 的 HLS / m3u8 下载引擎（支持 AES-128 解密合并与原子落地）。"""

    name = "ffmpeg"

    def __init__(self, executable: str):
        self.executable = executable

    def build_args(
        self,
        url: str,
        part_dest: str,
        *,
        referer: str = DOWNLOAD_REFERER,
        ua: str = WEB_UA,
        proxy: str | None = None,
    ) -> list[str]:
        args = [
            self.executable,
            "-y",
            "-hide_banner",
            "-loglevel", "warning",
            "-headers", f"Referer: {referer}\r\n",
            "-user_agent", ua,
        ]
        if proxy and not _is_socks_proxy(proxy):
            args.extend(["-http_proxy", proxy])
        args.extend([
            "-i", url,
            "-c", "copy",
            "-progress", "pipe:1",
            "-nostats",
            part_dest,
        ])
        return args

    def download(
        self,
        url: str,
        dest: str,
        *,
        referer: str = DOWNLOAD_REFERER,
        ua: str = WEB_UA,
        proxy: str | None = None,
        threads: int = 2,
        resume: bool = True,
        on_progress=None,
        on_note=None,
        is_cancelled=None,
    ) -> str:
        if is_cancelled and is_cancelled():
            raise InterruptedError("下载已取消")

        abs_dest = os.path.abspath(dest)
        dest_dir = os.path.dirname(abs_dest)
        if dest_dir:
            os.makedirs(dest_dir, exist_ok=True)
        part_mp4 = abs_dest + ".part.mp4"

        args = self.build_args(
            url, part_mp4, referer=referer, ua=ua, proxy=proxy
        )
        env = os.environ.copy()
        if proxy:
            env["http_proxy"] = proxy
            env["https_proxy"] = proxy
            env["HTTP_PROXY"] = proxy
            env["HTTPS_PROXY"] = proxy

        _emit_note(on_note, "检测到 HLS/m3u8 流，使用 ffmpeg 引擎下载并合并")

        proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=_NO_WINDOW,
        )

        started = time.monotonic()
        stderr_lines: list[str] = []

        def _read_stdout():
            assert proc.stdout is not None
            block: dict[str, str] = {}
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                block[k.strip()] = v.strip()
                if k.strip() == "progress":
                    prog = parse_ffmpeg_progress(block, time.monotonic() - started)
                    if prog and on_progress:
                        on_progress(*prog)
                    block = {}

        def _read_stderr():
            assert proc.stderr is not None
            for raw_line in proc.stderr:
                line = raw_line.strip()
                if line:
                    stderr_lines.append(line)
                    if len(stderr_lines) > 20:
                        del stderr_lines[0]

        t_out = threading.Thread(target=_read_stdout, daemon=True)
        t_err = threading.Thread(target=_read_stderr, daemon=True)
        t_out.start()
        t_err.start()

        cancelled = False
        while proc.poll() is None:
            if is_cancelled and is_cancelled():
                cancelled = True
                _terminate_process(proc, send_q=True)
                break
            time.sleep(0.08)

        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)

        def _cleanup_part():
            try:
                if os.path.exists(part_mp4):
                    os.remove(part_mp4)
            except OSError:
                pass

        if cancelled or (is_cancelled and is_cancelled()):
            _cleanup_part()
            raise InterruptedError("下载已取消")

        if proc.returncode != 0:
            _cleanup_part()
            detail = " | ".join(stderr_lines[-5:]) or f"exit code {proc.returncode}"
            raise DownloadError(f"ffmpeg 下载失败（退出码 {proc.returncode}）：{detail}")

        if not os.path.exists(part_mp4) or os.path.getsize(part_mp4) == 0:
            _cleanup_part()
            raise DownloadError("ffmpeg 执行完成但未生成有效视频文件")

        try:
            os.replace(part_mp4, abs_dest)
        except OSError as exc:
            raise DownloadError(
                f"目标文件被占用，无法写入：{abs_dest}\n"
                f"完整数据已保留在 {part_mp4}，关闭占用程序后重试即可"
            ) from exc
        return dest


# ---------------------------------------------------------------------------
# 3. FallbackStreamEngine：基于 httpx.stream 的精简单连接兜底引擎
# ---------------------------------------------------------------------------

def _write_part_marker(part: str, url: str) -> None:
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


def _discard_part(part: str) -> None:
    for p in (part, part + PART_SRC_SUFFIX):
        try:
            os.remove(p)
        except OSError:
            pass


def _is_retryable_stream_error(exc: BaseException) -> bool:
    if isinstance(exc, InterruptedError):
        return False
    text = f"{type(exc).__name__}: {exc}"
    return any(m in text for m in _RETRYABLE_STREAM_MARKERS)


class FallbackStreamEngine(BaseEngine):
    """未装 aria2c 时的精简单连接流式兜底引擎（httpx.stream + .part.src + 416 重下 + 原子落地）。"""

    name = "fallback"
    REPORT_INTERVAL = 0.12
    CHUNK_SIZE = 131072

    def __init__(
        self,
        *,
        timeout: float = 30.0,
        attempts: int = 3,
        transport: httpx.BaseTransport | None = None,
    ):
        self.timeout = timeout
        self.attempts = max(1, int(attempts))
        self._transport = transport

    def _download_once(
        self,
        url: str,
        part: str,
        *,
        referer: str,
        ua: str,
        proxy: str | None,
        resume: bool,
        on_progress,
        on_note,
        is_cancelled,
    ) -> None:
        if is_cancelled and is_cancelled():
            raise InterruptedError("下载已取消")

        resume_from = 0
        if resume and os.path.exists(part):
            if _read_part_marker(part) == url:
                resume_from = os.path.getsize(part)
            else:
                _emit_note(on_note, "检测到不同来源的 .part 残留，丢弃后重新下载")
                _discard_part(part)
        elif not resume and os.path.exists(part):
            _discard_part(part)

        client_kwargs: dict = {
            "timeout": httpx.Timeout(self.timeout),
            "follow_redirects": True,
            "trust_env": False,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        elif proxy:
            client_kwargs["proxy"] = proxy

        base_headers = {"User-Agent": ua, "Referer": referer}

        with httpx.Client(**client_kwargs) as client:
            for tried_416 in (False, True):
                headers = dict(base_headers)
                if resume_from > 0:
                    headers["Range"] = f"bytes={resume_from}-"
                try:
                    with client.stream("GET", url, headers=headers) as resp:
                        if resp.status_code == 416 and resume_from > 0 and not tried_416:
                            _emit_note(on_note, "本地续传偏移越界（HTTP 416），自动从头重新下载")
                            _discard_part(part)
                            resume_from = 0
                            continue
                        if resp.status_code >= 400:
                            raise DownloadError(
                                f"HTTP {resp.status_code}: {resp.reason_phrase}"
                            )
                        # 续传时服务端若忽略 Range 返回 200，必须覆盖重下防文件损坏
                        if resume_from > 0 and resp.status_code != 206:
                            resume_from = 0

                        try:
                            body_len = int(resp.headers.get("Content-Length") or 0)
                        except (TypeError, ValueError):
                            body_len = 0
                        total = (resume_from + body_len) if body_len > 0 else 0

                        mode = "ab" if resume_from > 0 else "wb"
                        if mode == "wb":
                            _write_part_marker(part, url)

                        done = resume_from
                        started = time.monotonic()
                        last_report = 0.0
                        with open(part, mode) as out:
                            for chunk in resp.iter_bytes(self.CHUNK_SIZE):
                                if is_cancelled and is_cancelled():
                                    raise InterruptedError("下载已取消")
                                if not chunk:
                                    continue
                                out.write(chunk)
                                done += len(chunk)
                                if on_progress:
                                    now = time.monotonic()
                                    if (
                                        done >= total
                                        or now - last_report >= self.REPORT_INTERVAL
                                    ):
                                        last_report = now
                                        elapsed = max(now - started, 0.001)
                                        on_progress(done, total, (done - resume_from) / elapsed)
                        break
                except httpx.HTTPError as exc:
                    raise DownloadError(f"网络错误：{exc}") from None

        actual = os.path.getsize(part) if os.path.exists(part) else 0
        if total and actual != total:
            raise DownloadError(f"下载不完整：已接收 {actual}/{total} 字节")

    def download(
        self,
        url: str,
        dest: str,
        *,
        referer: str = DOWNLOAD_REFERER,
        ua: str = WEB_UA,
        proxy: str | None = None,
        threads: int = 2,
        resume: bool = True,
        on_progress=None,
        on_note=None,
        is_cancelled=None,
    ) -> str:
        abs_dest = os.path.abspath(dest)
        dest_dir = os.path.dirname(abs_dest)
        if dest_dir:
            os.makedirs(dest_dir, exist_ok=True)
        part = abs_dest + ".part"

        def _should_retry(exc: BaseException) -> bool:
            if is_cancelled and is_cancelled():
                return False
            return _is_retryable_stream_error(exc)

        def _cancel_aware_sleep(seconds: float) -> None:
            deadline = time.monotonic() + max(0.0, float(seconds))
            while time.monotonic() < deadline:
                if is_cancelled and is_cancelled():
                    return
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))

        retrying = Retrying(
            stop=stop_after_attempt(self.attempts),
            wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
            retry=retry_if_exception(_should_retry),
            sleep=_cancel_aware_sleep,
            reraise=True,
        )

        try:
            retrying(
                self._download_once,
                url,
                part,
                referer=referer,
                ua=ua,
                proxy=proxy,
                resume=resume,
                on_progress=on_progress,
                on_note=on_note,
                is_cancelled=is_cancelled,
            )
        except InterruptedError:
            if not resume:
                _discard_part(part)
            raise
        except BaseException:
            if not resume:
                _discard_part(part)
            raise

        try:
            os.replace(part, abs_dest)
        except OSError as exc:
            raise DownloadError(
                f"目标文件被占用，无法写入：{abs_dest}\n"
                f"完整数据已保留在 {part}，关闭占用程序后重试即可"
            ) from exc

        try:
            os.remove(part + PART_SRC_SUFFIX)
        except OSError:
            pass
        return dest


# ---------------------------------------------------------------------------
# 4. DownloadDispatcher：统一路由调度（HLS→ffmpeg / 直链→aria2c→精简单流）
# ---------------------------------------------------------------------------

class DownloadDispatcher:
    """根据链接类型、本机引擎探测状态与配置自动选择下载引擎并执行下载。"""

    def __init__(
        self,
        cfg: dict | None = None,
        *,
        engines: dict[str, EngineInfo] | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
        attempts: int = 3,
    ):
        self.cfg = dict(cfg or {})
        self._engines = engines
        self._transport = transport
        self.timeout = timeout
        self.attempts = max(1, int(attempts))

    def refresh_engines(self, cfg: dict | None = None) -> dict[str, EngineInfo]:
        if cfg is not None:
            self.cfg = dict(cfg)
        self._engines = detect_engines(self.cfg)
        return self._engines

    @property
    def engines(self) -> dict[str, EngineInfo]:
        if self._engines is None:
            self._engines = detect_engines(self.cfg)
        return self._engines

    @property
    def has_aria2c(self) -> bool:
        return bool(self.engines.get("aria2c") and self.engines["aria2c"].available)

    @property
    def has_ffmpeg(self) -> bool:
        return bool(self.engines.get("ffmpeg") and self.engines["ffmpeg"].available)

    def select_engine(
        self,
        url: str,
        *,
        proxy: str | None = None,
        prefer: str | None = None,
        on_note=None,
    ) -> BaseEngine:
        """选择实际执行引擎（HLS→ffmpeg，直链→aria2c 优先、否则降级精简单流）。"""
        if is_hls_url(url):
            ff = self.engines.get("ffmpeg")
            if ff and ff.available and ff.path:
                return FfmpegEngine(ff.path)
            raise MissingEngineError(
                "当前档位为 m3u8 / HLS 流，需要本机安装 ffmpeg 才能一键内置下载。\n"
                "请安装 ffmpeg（或将 ffmpeg.exe 放到项目 bin/ 目录，或在「设置」页配置路径），\n"
                "也可以直接复制上方 ffmpeg 命令在终端运行。"
            )

        mode = (prefer or self.cfg.get("engine") or "auto").strip().lower()
        aria = self.engines.get("aria2c")
        if mode != "fallback" and aria and aria.available and aria.path:
            if _is_socks_proxy(proxy):
                _emit_note(
                    on_note,
                    "检测到 SOCKS 代理（aria2c 不原生支持 SOCKS），自动切换至内置 httpx 流式引擎",
                )
            else:
                return Aria2Engine(aria.path)
        elif mode == "aria2c":
            _emit_note(on_note, "配置指定 aria2c 但本机未检测到，已自动降级为内置精简单流下载")
        elif mode != "fallback":
            _emit_note(
                on_note,
                "未检测到 aria2c，已自动降级为内置精简单流下载（安装 aria2c 可获得多线程与更强断点续传）",
            )

        return FallbackStreamEngine(
            timeout=self.timeout,
            attempts=self.attempts,
            transport=self._transport,
        )

    def download(
        self,
        url: str,
        dest: str,
        *,
        referer: str = DOWNLOAD_REFERER,
        ua: str = WEB_UA,
        proxy: str | None = None,
        fallback_proxy: str | None = None,
        threads: int = 2,
        resume: bool = True,
        prefer: str | None = None,
        on_progress=None,
        on_note=None,
        is_cancelled=None,
    ) -> str:
        """执行下载；若首路（直连）因网络错误失败且配置了 fallback_proxy，自动切换代理重试。"""
        routes = [proxy]
        if fallback_proxy and fallback_proxy != proxy:
            routes.append(fallback_proxy)

        last_exc: Exception | None = None
        for idx, route_proxy in enumerate(routes):
            engine = self.select_engine(
                url, proxy=route_proxy, prefer=prefer, on_note=on_note
            )
            try:
                return engine.download(
                    url,
                    dest,
                    referer=referer,
                    ua=ua,
                    proxy=route_proxy,
                    threads=threads,
                    resume=resume,
                    on_progress=on_progress,
                    on_note=on_note,
                    is_cancelled=is_cancelled,
                )
            except (InterruptedError, MissingEngineError):
                raise
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                has_next = idx + 1 < len(routes)
                if has_next and _is_retryable_stream_error(exc):
                    _emit_note(
                        on_note,
                        f"直连失败（{type(exc).__name__}），自动切换备用代理重试…",
                    )
                    continue
                raise

        assert last_exc is not None
        raise last_exc
