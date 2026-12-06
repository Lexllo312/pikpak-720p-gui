# -*- coding: utf-8 -*-
"""持久化运行日志（纯标准库、自动脱敏、按体积轮转）。

默认写入 ~/.pikpak/app.log，支持环境变量 PIKPAK_LOG_FILE 覆盖。
任何磁盘 I/O 异常都会静默吞掉，绝不中断主界面流程。
"""

import os
import re
import threading
import time

from .client import _redact_secrets

ENV_LOG_FILE = "PIKPAK_LOG_FILE"
LOG_FILE_NAME = "app.log"
MAX_LOG_BYTES = 1024 * 1024   # 单文件上限 1 MiB，超限轮转至 app.log.1

# 额外脱敏：拦截 Authorization Bearer 令牌与 URL 中的 token/refresh_token 参数
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE)
_KV_SECRET_RE = re.compile(
    r"((?:access_token|refresh_token|id_token|password)\s*[=:]\s*)([^\s,&;\"']+)",
    re.IGNORECASE,
)

_LOG_LOCK = threading.Lock()


def default_log_path() -> str:
    """返回默认运行日志路径（环境变量优先）。"""
    env = (os.environ.get(ENV_LOG_FILE) or "").strip()
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".pikpak", LOG_FILE_NAME)


def sanitize_log_text(text: str) -> str:
    """对日志文本做凭据脱敏并折叠换行。"""
    s = _redact_secrets(str(text or ""))
    s = _BEARER_RE.sub(r"\1***", s)
    s = _KV_SECRET_RE.sub(r"\1***", s)
    return s.replace("\r", " ").replace("\n", " | ")


def append_log(path: str | None, text: str, level: str = "info",
               max_bytes: int = MAX_LOG_BYTES) -> None:
    """向日志文件追加一条带时间戳的脱敏记录；path 为空串则跳过写入。"""
    if path == "":
        return
    target = path or default_log_path()
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    tag = (level or "info").upper()
    line = f"[{ts}] [{tag}] {sanitize_log_text(text)}\n"

    with _LOG_LOCK:
        try:
            directory = os.path.dirname(target)
            if directory:
                os.makedirs(directory, mode=0o700, exist_ok=True)
            if os.path.exists(target) and os.path.getsize(target) >= max_bytes:
                backup = target + ".1"
                try:
                    os.replace(target, backup)
                except OSError:
                    pass
            existed = os.path.exists(target)
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(line)
            if not existed and os.name != "nt":
                try:
                    os.chmod(target, 0o600)
                except OSError:
                    pass
        except OSError:
            pass
