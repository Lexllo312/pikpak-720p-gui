# -*- coding: utf-8 -*-
"""纯逻辑批量下载队列状态机（零 UI 依赖，可毫秒级单测）。

核心职责与铁律：
  1. 批量取链仅调用 client.file_info(file_id, usage="CACHE")，请求数减半；
  2. 同名同档位自动追加 (2)/(3)… 去重，绝不互相覆盖；
  3. 全局单下载位（DownloadSlotLock）+ 会话号过滤过期进度；
  4. 批量第 2 轮自动重试失败项：
     - 遇到 401/403/404/410 等疑似过期错误时自动重新取链；
     - 普通网络抖动保留原链接以支持断点续传；
  5. 手动重试未完成项（失败 / 跳过 / 已取消），跳过项与过期项自动刷新链接；
  6. 若本机已安装 ffmpeg，队列原生支持 HLS/m3u8；未安装时优先挑直链，否则跳过并提示。
"""

from __future__ import annotations

import errno
import os
import threading
from dataclasses import dataclass

from .client import ApiError
from .download import guess_out_name, is_hls_url
from .media import MediaError, pick_media, summarize_medias

# 判定为直链过期/鉴权失效的特征：自动第 2 轮重试时刷新链接
_EXPIRED_LINK_MARKERS = (
    "HTTP 401",
    "HTTP 403",
    "HTTP 404",
    "HTTP 410",
    "HTTP Error 401",
    "HTTP Error 403",
    "HTTP Error 404",
    "HTTP Error 410",
    "status=401",
    "status=403",
    "status=404",
    "status=410",
    "Forbidden",
    "Gone",
    "Unauthorized",
    "过期",
)


def looks_like_expired_link(text: str | None) -> bool:
    """判断下载失败原因是否疑似签名直链过期或被拒（需重新取链）。"""
    s = text or ""
    return any(m in s for m in _EXPIRED_LINK_MARKERS)


# 兼容旧符号名
_looks_like_expired_link = looks_like_expired_link


def friendly_download_error(exc: BaseException | str) -> str:
    """把底层 OSError 等异常翻译成更易懂的提示（如磁盘空间不足）。"""
    text = str(exc)
    is_nospace = (
        (isinstance(exc, OSError) and getattr(exc, "errno", None) == errno.ENOSPC)
        or "no space left" in text.lower()
        or "磁盘空间不足" in text
    )
    if is_nospace:
        return (
            "磁盘空间不足，无法写入下载文件。\n"
            "请清理磁盘或改到空间充足的目录后重试。\n\n"
            f"（原始错误）{text}"
        )
    return text


def unique_dest(dest: str, used: set[str]) -> str:
    """同名同档位时追加 (2)/(3)… 后缀，避免后一项覆盖前一项。"""
    if dest not in used:
        return dest
    root, ext = os.path.splitext(dest)
    n = 2
    while f"{root}({n}){ext}" in used:
        n += 1
    return f"{root}({n}){ext}"


@dataclass
class QueueItem:
    """队列中的单条下载任务。"""

    index: int
    file_id: str
    name: str
    label: str = ""
    url: str = ""
    dest: str = ""
    save_dir: str = ""
    quality: str = "best"
    status: str = "排队中"
    error: str | None = None
    last_error: str = ""

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "id": self.file_id,
            "name": self.name,
            "label": self.label,
            "url": self.url,
            "dest": self.dest,
            "save_dir": self.save_dir,
            "quality": self.quality,
            "status": self.status,
            "error": self.error,
            "last_error": self.last_error,
        }


@dataclass(frozen=True)
class BatchSummary:
    """整批下载结束后的统计摘要。"""

    total: int
    ok: int
    failed: int
    skipped: int
    cancelled: int


class QueueManager:
    """不依赖任何 GUI 的纯 Python 下载队列与单下载位调度器。"""

    def __init__(self, client, dispatcher):
        self.client = client
        self.dispatcher = dispatcher
        self.items: list[QueueItem] = []

        self._slot_lock = threading.Lock()
        self._busy = False
        self._session_seq = 0
        self._active_session = 0
        self._cancel_event = threading.Event()

    # ---------------- 单下载位与会话门控 ----------------
    @property
    def is_busy(self) -> bool:
        with self._slot_lock:
            return self._busy

    @property
    def active_session(self) -> int:
        with self._slot_lock:
            return self._active_session

    def is_current_session(self, session: int) -> bool:
        with self._slot_lock:
            return session == self._active_session

    def try_acquire_slot(self) -> int | None:
        """尝试占用全局唯一下载位；成功返回新会话号，忙碌返回 None。"""
        with self._slot_lock:
            if self._busy:
                return None
            self._busy = True
            self._session_seq += 1
            self._active_session = self._session_seq
            self._cancel_event.clear()
            return self._active_session

    def _advance_session(self) -> int:
        with self._slot_lock:
            self._session_seq += 1
            self._active_session = self._session_seq
            return self._active_session

    def release_slot(self) -> None:
        with self._slot_lock:
            self._busy = False

    def cancel(self) -> None:
        """请求取消当前进行中的单文件或批量队列下载。"""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    # ---------------- 队列状态查询 ----------------
    def snapshot(self) -> list[dict]:
        """返回线程安全快照，供 UI 层渲染表格。"""
        return [it.to_dict() for it in self.items]

    def can_download_hls(self) -> bool:
        return bool(getattr(self.dispatcher, "has_ffmpeg", False))

    def retryable_indices(self) -> list[int]:
        """返回所有未完成项（失败 / 跳过 / 已取消）的下标。"""
        return [
            i
            for i, it in enumerate(self.items)
            if (it.status or "").startswith(("失败", "跳过", "已取消"))
        ]

    def mark_pending_for_retry(self, indices: list[int]) -> None:
        for i in indices:
            if 0 <= i < len(self.items):
                self.items[i].status = "待重试"

    # ---------------- 取链与建队 ----------------
    def fetch_item_link(
        self,
        file_id: str,
        name: str,
        save_dir: str,
        used: set[str],
        *,
        index: int = 0,
        quality: str = "best",
    ) -> QueueItem:
        """取单个文件指定清晰度的链接并计算去重后的输出路径。

        铁律：仅调用 client.file_info(file_id, usage="CACHE")，绝不触发多余 FETCH。
        """
        item = QueueItem(
            index=index,
            file_id=file_id,
            name=name,
            save_dir=save_dir,
            quality=quality,
            status="排队中",
        )
        try:
            info = self.client.file_info(file_id, usage="CACHE")
            fi = info.get("file_info") or info
            resolved_name = fi.get("name") or name
            medias = summarize_medias(fi)
            picked = pick_media(medias, quality)
            if not picked.get("url"):
                raise MediaError("没有任何带链接的档位（可能需要会员或仍在转码）")
            if is_hls_url(picked["url"]) and not self.can_download_hls():
                direct_only = [
                    m for m in medias if m.get("url") and not is_hls_url(m["url"])
                ]
                if direct_only:
                    picked = pick_media(direct_only, quality)
                else:
                    raise MediaError(
                        "仅含 m3u8/HLS 流且未检测到 ffmpeg（请安装 ffmpeg 或单选复制命令）"
                    )
            dest = unique_dest(
                os.path.join(save_dir, guess_out_name(resolved_name, picked["label"])),
                used,
            )
            used.add(dest)
            item.name = resolved_name
            item.label = picked["label"]
            item.url = picked["url"]
            item.dest = dest
            item.error = None
        except (MediaError, ApiError) as exc:
            item.error = str(exc).splitlines()[0]
        except Exception as exc:  # noqa: BLE001
            item.error = f"{type(exc).__name__}: {exc}"
        return item

    def prepare_batch(
        self,
        files: list[dict],
        save_dir: str,
        quality: str = "best",
    ) -> list[QueueItem]:
        """批量准备下载队列：逐个取链接并去重输出名；单项失败不中断整批。"""
        items: list[QueueItem] = []
        used: set[str] = set()
        for i, f in enumerate(files):
            items.append(
                self.fetch_item_link(
                    f.get("id") or "",
                    f.get("name") or f"video_{i + 1}",
                    save_dir,
                    used,
                    index=i,
                    quality=quality,
                )
            )
        self.items = items
        return items

    # ---------------- 单文件执行（受全局单下载位保护） ----------------
    def run_single(
        self,
        url: str,
        dest: str,
        *,
        proxy: str | None = None,
        fallback_proxy: str | None = None,
        threads: int = 2,
        resume: bool = True,
        on_progress=None,     # (done, total, speed, session)
        on_note=None,
        is_cancelled=None,
    ) -> str:
        session = self.try_acquire_slot()
        if session is None:
            raise RuntimeError("已有下载进行中，请先取消或等待完成。")

        def _cancelled() -> bool:
            return self.is_cancelled() or bool(is_cancelled and is_cancelled())

        def _progress(done, total, speed):
            if on_progress and self.is_current_session(session):
                on_progress(done, total, speed, session)

        try:
            return self.dispatcher.download(
                url,
                dest,
                proxy=proxy,
                fallback_proxy=fallback_proxy,
                threads=threads,
                resume=resume,
                on_progress=_progress,
                on_note=on_note,
                is_cancelled=_cancelled,
            )
        finally:
            self.release_slot()

    # ---------------- 批量队列执行（含第 2 轮自动重试与过期链刷新） ----------------
    def run_queue(
        self,
        *,
        only: list[int] | None = None,
        refetch: bool = False,
        proxy: str | None = None,
        fallback_proxy: str | None = None,
        threads: int = 2,
        resume: bool = True,
        on_queue_change=None,  # (snapshot: list[dict])
        on_item_start=None,    # (index, total, name, label, session)
        on_progress=None,      # (done, total, speed, session)
        on_note=None,          # (message: str)
        is_cancelled=None,     # () -> bool
    ) -> BatchSummary:
        if self.try_acquire_slot() is None:
            raise RuntimeError("已有下载进行中，请先取消或等待完成。")

        def _cancelled() -> bool:
            return self.is_cancelled() or bool(is_cancelled and is_cancelled())

        def _push():
            if on_queue_change:
                on_queue_change(self.snapshot())

        def _note(text: str):
            if on_note:
                on_note(text)

        try:
            total = len(self.items)
            idxs = (
                list(range(total))
                if only is None
                else [i for i in only if 0 <= i < total]
            )

            for rnd in (1, 2):
                if _cancelled():
                    break
                if rnd == 1:
                    pending = list(idxs)
                else:
                    pending = [
                        i
                        for i in idxs
                        if (self.items[i].status or "").startswith("失败")
                    ]
                    if not pending:
                        break
                    for i in pending:
                        self.items[i].status = "待重试"
                    _push()
                    _note(
                        f"第 2 轮：自动重试 {len(pending)} 个失败项"
                        "（链路失败断点续传，过期链接自动刷新）"
                    )

                for i in pending:
                    item = self.items[i]
                    session = self._advance_session()
                    if _cancelled():
                        item.status = "已取消"
                        _push()
                        continue

                    expired = looks_like_expired_link(item.last_error or item.status)
                    need_refetch = bool(item.file_id) and (
                        (refetch and (not item.url or rnd > 1 or expired))
                        or (rnd > 1 and expired)
                    )
                    if need_refetch:
                        used = {
                            q.dest
                            for q in self.items
                            if q.dest and q is not item
                        }
                        fresh = self.fetch_item_link(
                            item.file_id,
                            item.name,
                            item.save_dir,
                            used,
                            index=item.index,
                            quality=item.quality or "best",
                        )
                        if fresh.url:
                            item.label = fresh.label
                            item.url = fresh.url
                            item.dest = fresh.dest
                            item.error = fresh.error
                            item.last_error = ""
                        elif not item.url:
                            item.error = fresh.error or item.error

                    if not item.url:
                        item.status = f"跳过：{item.error or '无可用链接'}"
                        _push()
                        continue

                    item.status = "下载中…" if rnd == 1 else f"重试中…（第 {rnd} 轮）"
                    _push()
                    if on_item_start:
                        on_item_start(i, total, item.name, item.label, session)

                    def _progress(done, tt, speed, _s=session):
                        if on_progress and self.is_current_session(_s):
                            on_progress(done, tt, speed, _s)

                    try:
                        self.dispatcher.download(
                            item.url,
                            item.dest,
                            proxy=proxy,
                            fallback_proxy=fallback_proxy,
                            threads=threads,
                            resume=resume,
                            on_progress=_progress,
                            on_note=_note,
                            is_cancelled=_cancelled,
                        )
                        item.status = "完成"
                        item.last_error = ""
                    except InterruptedError:
                        item.status = "已取消"
                    except Exception as exc:  # noqa: BLE001
                        msg = friendly_download_error(exc)
                        item.last_error = msg
                        item.status = "失败：" + msg.splitlines()[0]
                    _push()

            statuses = [it.status or "" for it in self.items]
            return BatchSummary(
                total=len(self.items),
                ok=sum(1 for s in statuses if s == "完成"),
                failed=sum(1 for s in statuses if s.startswith("失败")),
                skipped=sum(1 for s in statuses if s.startswith("跳过")),
                cancelled=sum(1 for s in statuses if s == "已取消"),
            )
        finally:
            self.release_slot()
