# -*- coding: utf-8 -*-
"""持久化运行日志：基于标准库 logging.handlers.RotatingFileHandler + 脱敏 Filter。

默认写入 ~/.pikpak/app.log，支持环境变量 PIKPAK_LOG_FILE 覆盖。
任何磁盘 I/O 异常都会静默吞掉，绝不中断主界面流程。
"""

import logging
import os
import re
import threading
from logging.handlers import RotatingFileHandler

ENV_LOG_FILE = "PIKPAK_LOG_FILE"
LOG_FILE_NAME = "app.log"
MAX_LOG_BYTES = 1024 * 1024   # 单文件上限 1 MiB，超限轮转至 app.log.1
BACKUP_COUNT = 3

# JSON 字段中的敏感令牌脱敏（也供 client.py 错误响应脱敏复用）
_SECRET_FIELD_RE = re.compile(
    r'("(?:access_token|refresh_token|id_token)"\s*:\s*")[^"]*(")'
)
# 额外脱敏：拦截 Authorization Bearer 令牌与 URL/文本中的凭据参数
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE)
_KV_SECRET_RE = re.compile(
    r"((?:access_token|refresh_token|id_token|password)\s*[=:]\s*)([^\s,&;\"']+)",
    re.IGNORECASE,
)

_LOG_LOCK = threading.Lock()
_LEVEL_MAP = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "ok": logging.INFO,
    "warn": logging.WARNING,
    "warning": logging.WARNING,
    "err": logging.ERROR,
    "error": logging.ERROR,
}


def redact_secrets(text: str) -> str:
    """把文本里的 JSON token 字段值打码（不影响 error/error_code 等提示）。"""
    return _SECRET_FIELD_RE.sub(r"\1***\2", text or "")


def default_log_path() -> str:
    """返回默认运行日志路径（环境变量优先）。"""
    env = (os.environ.get(ENV_LOG_FILE) or "").strip()
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".pikpak", LOG_FILE_NAME)


def sanitize_log_text(text: str) -> str:
    """对日志文本做凭据脱敏并折叠换行。"""
    s = redact_secrets(str(text or ""))
    s = _BEARER_RE.sub(r"\1***", s)
    s = _KV_SECRET_RE.sub(r"\1***", s)
    return s.replace("\r", " ").replace("\n", " | ")


class SecretRedactingFilter(logging.Filter):
    """标准库 logging Filter：在写入 Handler 前强制对消息做凭据脱敏。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:  # noqa: BLE001
            rendered = str(record.msg)
        record.msg = sanitize_log_text(rendered)
        record.args = ()
        if not hasattr(record, "tag"):
            record.tag = record.levelname
        return True


def _build_formatter() -> logging.Formatter:
    return logging.Formatter(
        "[%(asctime)s] [%(tag)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def append_log(
    path: str | None,
    text: str,
    level: str = "info",
    max_bytes: int = MAX_LOG_BYTES,
) -> None:
    """通过 RotatingFileHandler + SecretRedactingFilter 追加脱敏日志。

    path 为空串则跳过写入；磁盘 I/O 异常静默兜底。
    每次写入后立即关闭文件句柄，避免 Windows 下占用日志文件影响清理/测试。
    """
    if path == "":
        return
    target = path or default_log_path()
    tag = (level or "info").upper()
    py_level = _LEVEL_MAP.get((level or "info").lower(), logging.INFO)

    with _LOG_LOCK:
        handler = None
        try:
            directory = os.path.dirname(target)
            if directory:
                os.makedirs(directory, mode=0o700, exist_ok=True)
            existed = os.path.exists(target)
            handler = RotatingFileHandler(
                target,
                maxBytes=max(1, int(max_bytes)),
                backupCount=BACKUP_COUNT,
                encoding="utf-8",
                delay=True,
            )
            handler.setFormatter(_build_formatter())
            handler.addFilter(SecretRedactingFilter())

            record = logging.LogRecord(
                name="pikpak",
                level=py_level,
                pathname=__file__,
                lineno=0,
                msg=str(text or ""),
                args=(),
                exc_info=None,
            )
            record.tag = tag
            handler.handle(record)
            handler.flush()

            if not existed and os.name != "nt" and os.path.exists(target):
                try:
                    os.chmod(target, 0o600)
                except OSError:
                    pass
        except OSError:
            pass
        finally:
            if handler is not None:
                try:
                    handler.close()
                except OSError:
                    pass
