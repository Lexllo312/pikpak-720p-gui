# -*- coding: utf-8 -*-
"""QRunnable + Qt Signal 异步任务封装（彻底取代 Tkinter 轮询队列）。"""

from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, Signal


class WorkerSignals(QObject):
    """通用后台任务信号。"""

    succeeded = Signal(object)
    failed = Signal(object)
    finished = Signal()


class BgWorker(QRunnable):
    """在 QThreadPool 工作线程中执行任意同步函数，通过信号安全回传主线程。"""

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.setAutoDelete(False)
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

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


class DownloadWorker(QRunnable):
    """封装单文件或批量队列下载，经 Qt 信号向主线程汇报实时状态。"""

    def __init__(self, task_fn):
        super().__init__()
        self.setAutoDelete(False)
        self.task_fn = task_fn
        self.signals = DownloadSignals()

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
