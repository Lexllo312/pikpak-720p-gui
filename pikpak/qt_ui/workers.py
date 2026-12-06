# -*- coding: utf-8 -*-
"""守护线程 + Qt Signal 异步任务封装。

使用 Python daemon Thread 承载网络 / 下载阻塞操作，通过 Qt.QueuedConnection
信号线程安全地回传主线程：
  · 避免 QThreadPool 析构时隐式调用无限期 waitForDone() 导致关窗卡死未响应；
  · 配合 MainWindow._closing 守卫，关窗时可立即返回且不向已销毁控件投递回调。
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal


class WorkerSignals(QObject):
    """通用后台任务信号。"""

    succeeded = Signal(object)
    failed = Signal(object)
    finished = Signal()


class BgWorker:
    """在守护线程中执行同步函数，通过 Qt 信号安全回传主线程。"""

    def __init__(self, fn, *args, **kwargs):
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def run(self) -> None:
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:  # noqa: BLE001
            self.signals.failed.emit(exc)
        else:
            self.signals.succeeded.emit(result)
        finally:
            self.signals.finished.emit()


class DownloadSignals(QObject):
    """下载任务专用信号（字节数用 object 避免 32 位 int 在 >2 GiB 文件上溢出）。"""

    progress = Signal(object, object, float, int)  # (done, total, speed_bps, session)
    note = Signal(str)
    queue_changed = Signal(object)                  # list[dict]
    item_started = Signal(int, int, str, str, int)  # (idx, total, name, label, session)
    succeeded = Signal(object)
    cancelled = Signal()
    failed = Signal(object)
    finished = Signal()


class DownloadWorker:
    """封装单文件或批量队列下载，在守护线程运行并经 Qt 信号汇报状态。"""

    def __init__(self, task_fn):
        self.task_fn = task_fn
        self.signals = DownloadSignals()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def run(self) -> None:
        try:
            res = self.task_fn(self.signals)
        except InterruptedError:
            self.signals.cancelled.emit()
        except Exception as exc:  # noqa: BLE001
            self.signals.failed.emit(exc)
        else:
            self.signals.succeeded.emit(res)
        finally:
            self.signals.finished.emit()
