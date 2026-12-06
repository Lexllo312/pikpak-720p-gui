# -*- coding: utf-8 -*-
"""Stage 2 纯单测：不依赖任何 GUI（Qt/Tk）的批量队列状态机全场景测试。"""

import errno
import os
import shutil
import tempfile
import threading
import time
import unittest

from pikpak.client import ApiError
from pikpak.queue_manager import (
    BatchSummary,
    QueueManager,
    friendly_download_error,
    looks_like_expired_link,
    unique_dest,
)


def _media(label: str, height: int, url: str, origin: bool = False) -> dict:
    m = {
        "resolution_name": label,
        "video": {"height": height},
        "link": {"url": url, "expire": "2026-12-31T00:00:00Z"},
    }
    if origin:
        m["is_origin"] = True
    return m


class _StubClient:
    def __init__(self, table: dict):
        self.table = table
        self.file_info_calls: list[tuple[str, str]] = []

    def file_info(self, file_id: str, usage: str = "CACHE") -> dict:
        self.file_info_calls.append((file_id, usage))
        spec = self.table.get(file_id)
        if spec is None:
            raise ApiError("网络错误：模拟失败")
        if callable(spec):
            return spec(file_id)
        return {"file_info": {"name": spec["name"], "medias": spec["medias"]}}

    def file_info_with_origin(self, file_id: str) -> dict:
        raise AssertionError("批量队列绝不允许调用 file_info_with_origin（禁止额外 FETCH）")


class _StubDispatcher:
    def __init__(self, *, has_ffmpeg: bool = False, handler=None):
        self.has_ffmpeg = has_ffmpeg
        self._handler = handler
        self.calls: list[tuple[str, str]] = []

    def download(
        self,
        url: str,
        dest: str,
        *,
        on_progress=None,
        on_note=None,
        is_cancelled=None,
        **kw,
    ) -> str:
        self.calls.append((url, dest))
        if self._handler:
            return self._handler(
                url,
                dest,
                on_progress=on_progress,
                on_note=on_note,
                is_cancelled=is_cancelled,
                **kw,
            )
        if is_cancelled and is_cancelled():
            raise InterruptedError("下载已取消")
        if on_progress:
            on_progress(50, 100, 100.0)
            on_progress(100, 100, 100.0)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(b"ok")
        return dest


class TestQueueHelpers(unittest.TestCase):
    def test_expired_link_detection(self):
        for s in (
            "HTTP 401 Unauthorized",
            "HTTP 403 Forbidden",
            "HTTP Error 404: Not Found",
            "HTTP 410 Gone",
            "status=403",
            "链接已过期",
        ):
            self.assertTrue(looks_like_expired_link(s), s)
        for s in ("ConnectionResetError", "HTTP 503 Service Unavailable", "timed out"):
            self.assertFalse(looks_like_expired_link(s), s)

    def test_friendly_download_error_enospc(self):
        msg = friendly_download_error(OSError(errno.ENOSPC, "No space left on device"))
        self.assertIn("磁盘空间不足", msg)
        self.assertEqual(friendly_download_error(ValueError("普通错误")), "普通错误")

    def test_unique_dest_dedup(self):
        used = {"/d/a.720p.mp4", "/d/a.720p(2).mp4"}
        self.assertEqual(unique_dest("/d/a.720p.mp4", used), "/d/a.720p(3).mp4")
        self.assertEqual(unique_dest("/d/b.720p.mp4", used), "/d/b.720p.mp4")


class TestQueueManager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pp_qm_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_prepare_uses_cache_only_respects_quality_and_dedups(self):
        client = _StubClient(
            {
                "v1": {
                    "name": "同名.mkv",
                    "medias": [
                        _media("原始", 2160, "https://dl/origin", origin=True),
                        _media("720p", 720, "https://dl/a720"),
                    ],
                },
                "v2": {
                    "name": "同名.mkv",
                    "medias": [_media("720p", 720, "https://dl/b720")],
                },
                "v3": {
                    "name": "无链.mkv",
                    "medias": [_media("1080p", 1080, "", origin=True)],
                },
            }
        )
        disp = _StubDispatcher()
        qm = QueueManager(client, disp)
        items = qm.prepare_batch(
            [
                {"id": "v1", "name": "同名.mkv"},
                {"id": "v2", "name": "同名.mkv"},
                {"id": "v3", "name": "无链.mkv"},
            ],
            self.tmp,
            quality="720",
        )
        # 严格只调 usage=CACHE
        self.assertEqual(client.file_info_calls, [("v1", "CACHE"), ("v2", "CACHE"), ("v3", "CACHE")])
        self.assertEqual(items[0].label, "720p")
        self.assertTrue(items[0].dest.endswith("同名.720p.mp4"))
        self.assertTrue(items[1].dest.endswith("同名.720p(2).mp4"))
        self.assertEqual(items[2].url, "")
        self.assertIsNotNone(items[2].error)

        summary = qm.run_queue()
        self.assertEqual(summary, BatchSummary(total=3, ok=2, failed=0, skipped=1, cancelled=0))
        self.assertEqual(set(os.listdir(self.tmp)), {"同名.720p.mp4", "同名.720p(2).mp4"})

    def test_hls_handling_depends_on_ffmpeg_availability(self):
        table = {
            "v_hls": {
                "name": "纯流.mkv",
                "medias": [_media("720p", 720, "https://dl/a/index.m3u8?k=1")],
            },
            "v_mix": {
                "name": "混合.mkv",
                "medias": [
                    _media("1080p", 1080, "https://dl/b/index.m3u8"),
                    _media("720p", 720, "https://dl/b/720.mp4"),
                ],
            },
        }
        # 无 ffmpeg：纯流跳过，混合退选直链
        qm_no_ff = QueueManager(_StubClient(table), _StubDispatcher(has_ffmpeg=False))
        qm_no_ff.prepare_batch(
            [{"id": "v_hls", "name": "纯流.mkv"}, {"id": "v_mix", "name": "混合.mkv"}],
            self.tmp,
            quality="best",
        )
        s1 = qm_no_ff.run_queue()
        self.assertEqual(s1.skipped, 1)
        self.assertEqual(s1.ok, 1)
        self.assertIn("m3u8", qm_no_ff.items[0].status)
        self.assertEqual(qm_no_ff.items[1].label, "720p")

        # 有 ffmpeg：纯流与混合最高档都直接内置下载
        dir2 = os.path.join(self.tmp, "with_ff")
        qm_ff = QueueManager(_StubClient(table), _StubDispatcher(has_ffmpeg=True))
        qm_ff.prepare_batch(
            [{"id": "v_hls", "name": "纯流.mkv"}, {"id": "v_mix", "name": "混合.mkv"}],
            dir2,
            quality="best",
        )
        s2 = qm_ff.run_queue()
        self.assertEqual(s2.ok, 2)
        self.assertEqual(qm_ff.items[0].url, "https://dl/a/index.m3u8?k=1")
        self.assertEqual(qm_ff.items[1].label, "1080p")

    def test_round2_keeps_url_on_transient_error_and_refreshes_on_expired(self):
        fetch_counts = {"v_net": 0, "v_exp": 0}

        def net_spec(_fid):
            fetch_counts["v_net"] += 1
            return {
                "file_info": {
                    "name": "抖动片.mkv",
                    "medias": [_media("720p", 720, f"https://dl/net_{fetch_counts['v_net']}")],
                }
            }

        def exp_spec(_fid):
            fetch_counts["v_exp"] += 1
            return {
                "file_info": {
                    "name": "过期片.mkv",
                    "medias": [_media("720p", 720, f"https://dl/exp_{fetch_counts['v_exp']}")],
                }
            }

        seen_dl_urls: list[str] = []
        net_attempts = [0]

        def dl_handler(url, dest, **kw):
            seen_dl_urls.append(url)
            if url.startswith("https://dl/net_"):
                net_attempts[0] += 1
                if net_attempts[0] == 1:
                    raise OSError("ConnectionResetError: [WinError 10054]")
            if url == "https://dl/exp_1":
                raise OSError("HTTP 403 Forbidden")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(b"ok")
            return dest

        client = _StubClient({"v_net": net_spec, "v_exp": exp_spec})
        disp = _StubDispatcher(handler=dl_handler)
        qm = QueueManager(client, disp)
        qm.prepare_batch(
            [{"id": "v_net", "name": "抖动片.mkv"}, {"id": "v_exp", "name": "过期片.mkv"}],
            self.tmp,
            quality="720",
        )
        summary = qm.run_queue()
        self.assertEqual(summary, BatchSummary(total=2, ok=2, failed=0, skipped=0, cancelled=0))
        # 抖动片：第 2 轮不重取链接，复用原链接续传
        self.assertEqual(fetch_counts["v_net"], 1)
        # 过期片：第 2 轮自动重取链接
        self.assertEqual(fetch_counts["v_exp"], 2)
        self.assertEqual(
            seen_dl_urls,
            [
                "https://dl/net_1",
                "https://dl/exp_1",
                "https://dl/net_1",
                "https://dl/exp_2",
            ],
        )

    def test_manual_retry_refetches_skipped_items(self):
        table = {
            "v1": {"name": "甲.mkv", "medias": [_media("720p", 720, "https://dl/1")]},
            "v2": {"name": "乙.mkv", "medias": [_media("1080p", 1080, "", origin=True)]},
        }
        client = _StubClient(table)
        disp = _StubDispatcher()
        qm = QueueManager(client, disp)
        qm.prepare_batch(
            [{"id": "v1", "name": "甲.mkv"}, {"id": "v2", "name": "乙.mkv"}],
            self.tmp,
            quality="best",
        )
        s1 = qm.run_queue()
        self.assertEqual(s1.ok, 1)
        self.assertEqual(s1.skipped, 1)

        # 转码完成，手动重试未完成项
        table["v2"] = {"name": "乙.mkv", "medias": [_media("1080p", 1080, "https://dl/2")]}
        idxs = qm.retryable_indices()
        self.assertEqual(idxs, [1])
        qm.mark_pending_for_retry(idxs)
        s2 = qm.run_queue(only=idxs, refetch=True)
        self.assertEqual(s2.ok, 2)
        self.assertEqual(qm.items[1].label, "1080p")

    def test_cancel_marks_all_remaining_cancelled_and_skips_round2(self):
        client = _StubClient(
            {
                f"v{i}": {"name": f"片{i}.mkv", "medias": [_media("720p", 720, f"https://dl/{i}")]}
                for i in (1, 2, 3)
            }
        )
        qm_holder = {}

        def cancel_on_first(url, dest, *, is_cancelled=None, **kw):
            qm_holder["qm"].cancel()
            raise InterruptedError("下载已取消")

        qm = QueueManager(client, _StubDispatcher(handler=cancel_on_first))
        qm_holder["qm"] = qm
        qm.prepare_batch(
            [{"id": f"v{i}", "name": f"片{i}.mkv"} for i in (1, 2, 3)],
            self.tmp,
        )
        summary = qm.run_queue()
        self.assertEqual(summary.cancelled, 3)
        self.assertEqual([it.status for it in qm.items], ["已取消", "已取消", "已取消"])

    def test_single_download_slot_blocks_concurrent_downloads(self):
        entered = threading.Event()
        release = threading.Event()

        def slow_dl(url, dest, **kw):
            entered.set()
            release.wait(timeout=3.0)
            return dest

        qm = QueueManager(_StubClient({}), _StubDispatcher(handler=slow_dl))
        t = threading.Thread(
            target=qm.run_single,
            args=("https://dl/1", os.path.join(self.tmp, "1.mp4")),
            daemon=True,
        )
        t.start()
        self.assertTrue(entered.wait(timeout=2.0))
        self.assertTrue(qm.is_busy)

        # 全局单下载位：并发调用 run_single 与 run_queue 均被拒
        with self.assertRaises(RuntimeError):
            qm.run_single("https://dl/2", os.path.join(self.tmp, "2.mp4"))
        with self.assertRaises(RuntimeError):
            qm.run_queue()

        release.set()
        t.join(timeout=2.0)
        self.assertFalse(qm.is_busy)

    def test_session_filtering_ignores_stale_progress(self):
        qm = QueueManager(_StubClient({}), _StubDispatcher())
        s1 = qm.try_acquire_slot()
        self.assertIsNotNone(s1)
        self.assertTrue(qm.is_current_session(s1))
        self.assertFalse(qm.is_current_session(s1 - 1))
        qm.release_slot()
        s2 = qm.try_acquire_slot()
        self.assertGreater(s2, s1)
        self.assertFalse(qm.is_current_session(s1))
        self.assertTrue(qm.is_current_session(s2))
        qm.release_slot()


if __name__ == "__main__":
    unittest.main(verbosity=2)
