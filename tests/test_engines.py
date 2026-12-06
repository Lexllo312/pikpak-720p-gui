# -*- coding: utf-8 -*-
"""Stage 2 单元测试：下载引擎探测、aria2c / ffmpeg 命令构造与进度解析、
FallbackStreamEngine 断点续传/416/原子落地（含 MockTransport 与本地 HTTP 集成）、
DownloadDispatcher 路由调度、防注入命令生成与 HLS 识别。
"""

import io
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import httpx

from pikpak import engines as eng
from pikpak.download import Downloader, build_commands, guess_out_name, is_hls_url
from pikpak.engines import (
    Aria2Engine,
    DownloadDispatcher,
    DownloadError,
    EngineInfo,
    FallbackStreamEngine,
    FfmpegEngine,
    MissingEngineError,
    detect_engine,
    parse_aria2_progress,
    parse_ffmpeg_progress,
)


def _range_transport(payload: bytes, *, ignore_range: bool = False, fail_times: int = 0):
    """构造支持 HTTP Range 与 416 的内存 MockTransport。"""
    state = {"calls": 0, "ranges": []}

    def handler(req: httpx.Request) -> httpx.Response:
        state["calls"] += 1
        if state["calls"] <= fail_times:
            raise httpx.ConnectError("simulated transient network error")

        rng = req.headers.get("Range")
        state["ranges"].append(rng)
        total = len(payload)
        if rng and not ignore_range and rng.startswith("bytes="):
            start_s = rng[len("bytes="):].split("-", 1)[0]
            start = int(start_s)
            if start >= total:
                return httpx.Response(416, headers={"Content-Range": f"bytes */{total}"})
            body = payload[start:]
            return httpx.Response(
                206,
                content=body,
                headers={
                    "Content-Length": str(len(body)),
                    "Content-Range": f"bytes {start}-{total - 1}/{total}",
                },
            )
        return httpx.Response(
            200,
            content=payload,
            headers={"Content-Length": str(total)},
        )

    return httpx.MockTransport(handler), state


class _FakePopen:
    """轻量 subprocess.Popen 替身，模拟外部进程实时输出、退出码与取消。"""

    def __init__(
        self,
        *,
        stdout_text: str = "",
        stderr_text: str = "",
        returncode: int = 0,
        block_until_terminated: bool = False,
        on_start=None,
    ):
        self._stdout_text = stdout_text
        self._stderr_text = stderr_text
        self._final_rc = returncode
        self._block = block_until_terminated
        self._done = not block_until_terminated
        self.returncode = None if block_until_terminated else returncode
        self.terminated = False
        self.killed = False
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(stdout_text)
        self.stderr = io.StringIO(stderr_text)
        if on_start:
            on_start()

    def poll(self):
        return self.returncode if self._done else None

    def terminate(self):
        self.terminated = True
        self._done = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self._done = True
        self.returncode = -9

    def wait(self, timeout=None):
        self._done = True
        if self.returncode is None:
            self.returncode = self._final_rc
        return self.returncode


class TestCommandSanitizationAndHls(unittest.TestCase):
    def test_build_commands_contains_headers_and_sanitizes_url(self):
        evil = 'https://x/y?a=1" ; $(id)&b=`whoami`&c=b!c\\tail'
        cmds = build_commands(evil, "safe.720p.mp4")
        for tool in ("IDM", "Gopeed", "aria2c", "ffmpeg"):
            self.assertIn(tool, cmds)
        for tool in ("IDM", "aria2c", "ffmpeg"):
            self.assertIn("%22", cmds[tool], tool)
            self.assertIn("%21", cmds[tool], tool)
            self.assertIn("%24", cmds[tool], tool)
            self.assertIn("%60", cmds[tool], tool)
            self.assertIn("%5C", cmds[tool], tool)
            self.assertNotIn("$(id)", cmds[tool], tool)
            self.assertNotIn("`whoami`", cmds[tool], tool)

    def test_guess_out_name_blocks_injection_traversal_and_reserved(self):
        out = guess_out_name("movie.mkv", '720p"; rm -rf ~ ;"')
        for ch in ('"', ";", "&", "|", "`", "$"):
            self.assertNotIn(ch, out)
        self.assertTrue(out.endswith(".mp4"))

        trav = guess_out_name("a/b:c.mp4", "../../../etc/passwd")
        self.assertNotIn("/", trav)
        self.assertNotIn("\\", trav)
        self.assertTrue(guess_out_name("CON.mp4", "720p").startswith("_"))
        self.assertIn("_CON", guess_out_name("movie.mkv", "CON"))

    def test_is_hls_url(self):
        for u in (
            "https://dl-a.mypikpak.com/stream/index.m3u8",
            "https://dl-a.mypikpak.com/stream/index.M3U8?sign=AAA&exp=123",
            "https://dl-a.mypikpak.com/play?src=foo.m3u8&token=1",
            "https://dl-a.mypikpak.com/list.m3u",
        ):
            self.assertTrue(is_hls_url(u), u)
        for u in ("", None, "https://dl-a.mypikpak.com/video.mp4?sign=1"):
            self.assertFalse(is_hls_url(u), repr(u))


class TestEngineDetection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pp_det_")
        self.bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin_dir, exist_ok=True)
        exe = "aria2c.exe" if os.name == "nt" else "aria2c"
        self.cfg_exe = os.path.join(self.tmp, "cfg_" + exe)
        self.env_exe = os.path.join(self.tmp, "env_" + exe)
        self.bin_exe = os.path.join(self.bin_dir, exe)
        self.path_exe = os.path.join(self.tmp, "path_" + exe)
        for p in (self.cfg_exe, self.env_exe, self.bin_exe, self.path_exe):
            with open(p, "wb") as fh:
                fh.write(b"stub")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_detection_priority_order(self):
        # 1. 配置路径优先于环境变量 / bin / PATH
        with (
            mock.patch.dict(os.environ, {"PIKPAK_ARIA2C": self.env_exe}),
            mock.patch("shutil.which", return_value=self.path_exe),
        ):
            info = detect_engine(
                "aria2c",
                configured_path=self.cfg_exe,
                project_root=self.tmp,
                probe_version=False,
            )
            self.assertTrue(info.available)
            self.assertEqual(info.source, "config")
            self.assertEqual(info.path, os.path.abspath(self.cfg_exe))

            # 2. 无配置路径 -> 环境变量优先于 bin / PATH
            info2 = detect_engine(
                "aria2c",
                configured_path="",
                project_root=self.tmp,
                probe_version=False,
            )
            self.assertEqual(info2.source, "env")
            self.assertEqual(info2.path, os.path.abspath(self.env_exe))

        # 3. 无配置与环境变量 -> ./bin/ 优先于 PATH
        with (
            mock.patch.dict(os.environ, {"PIKPAK_ARIA2C": ""}),
            mock.patch("shutil.which", return_value=self.path_exe),
        ):
            info3 = detect_engine(
                "aria2c",
                configured_path="",
                project_root=self.tmp,
                probe_version=False,
            )
            self.assertEqual(info3.source, "bin")
            self.assertEqual(info3.path, os.path.abspath(self.bin_exe))

        # 4. 仅 PATH 存在
        os.remove(self.bin_exe)
        with (
            mock.patch.dict(os.environ, {"PIKPAK_ARIA2C": ""}),
            mock.patch("shutil.which", return_value=self.path_exe),
        ):
            info4 = detect_engine(
                "aria2c",
                configured_path="",
                project_root=self.tmp,
                probe_version=False,
            )
            self.assertEqual(info4.source, "path")
            self.assertEqual(info4.path, os.path.abspath(self.path_exe))

        # 5. 全部缺失
        with (
            mock.patch.dict(os.environ, {"PIKPAK_ARIA2C": ""}),
            mock.patch("shutil.which", return_value=None),
        ):
            info5 = detect_engine(
                "aria2c",
                configured_path="",
                project_root=self.tmp,
                probe_version=False,
            )
            self.assertFalse(info5.available)
            self.assertEqual(info5.source, "missing")


class TestAria2AndFfmpegEngines(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pp_eng_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_aria2_build_args_caps_threads_and_sets_headers(self):
        engine = Aria2Engine("/usr/bin/aria2c")
        dest = os.path.join(self.tmp, "video.720p.mp4")
        args = engine.build_args(
            "https://dl.mypikpak.com/v?s=1",
            dest,
            referer="https://mypikpak.com/",
            ua="TestUA",
            proxy="http://127.0.0.1:7897",
            threads=16,  # 超过 4 应强制封顶为 4，防 CDN 503
            resume=True,
        )
        self.assertIn("--continue=true", args)
        self.assertEqual(args[args.index("-x") + 1], "4")
        self.assertEqual(args[args.index("-s") + 1], "4")
        self.assertIn("--referer=https://mypikpak.com/", args)
        self.assertIn("--user-agent=TestUA", args)
        self.assertIn("--all-proxy=http://127.0.0.1:7897", args)
        self.assertIn("--summary-interval=1", args)
        self.assertEqual(args[-1], "https://dl.mypikpak.com/v?s=1")

    def test_parse_aria2_progress_lines(self):
        p1 = parse_aria2_progress("[#1a2b3c 12MiB/100MiB(12%) CN:2 DL:2.5MiB ETA:35s]")
        self.assertIsNotNone(p1)
        self.assertEqual(p1[0], 12 * 1024 * 1024)
        self.assertEqual(p1[1], 100 * 1024 * 1024)
        self.assertAlmostEqual(p1[2], 2.5 * 1024 * 1024, delta=16)

        p2 = parse_aria2_progress("[#abc123 512KiB/2GiB(0%) CN:1 DL:128KiB/s]")
        self.assertIsNotNone(p2)
        self.assertEqual(p2[0], 512 * 1024)
        self.assertEqual(p2[1], 2 * 1024 ** 3)
        self.assertEqual(p2[2], 128 * 1024)

        self.assertIsNone(parse_aria2_progress("Download Results:"))

    def test_aria2_download_parses_progress_and_handles_errors(self):
        dest = os.path.join(self.tmp, "out.mp4")
        engine = Aria2Engine("aria2c")
        progress_events = []

        def fake_popen(args, **kw):
            def create_out():
                with open(dest, "wb") as fh:
                    fh.write(b"video-data")

            return _FakePopen(
                stdout_text=(
                    "[#1a2b3c 5MiB/10MiB(50%) CN:2 DL:2MiB ETA:2s]\r"
                    "[#1a2b3c 10MiB/10MiB(100%) CN:2 DL:2MiB]\n"
                ),
                returncode=0,
                on_start=create_out,
            )

        with mock.patch("subprocess.Popen", side_effect=fake_popen):
            out = engine.download(
                "https://dl/v",
                dest,
                on_progress=lambda d, t, s: progress_events.append((d, t, s)),
            )
        self.assertEqual(out, dest)
        self.assertEqual(len(progress_events), 2)
        self.assertEqual(progress_events[-1][0], 10 * 1024 * 1024)

        # 退出码 24（鉴权失败）应包含 HTTP 403 便于队列自动刷新过期链
        with mock.patch(
            "subprocess.Popen",
            return_value=_FakePopen(stdout_text="Authorization failed\n", returncode=24),
        ):
            with self.assertRaises(DownloadError) as ctx:
                engine.download("https://dl/v", dest)
            self.assertIn("403", str(ctx.exception))

    def test_aria2_cancel_terminates_process(self):
        dest = os.path.join(self.tmp, "cancel.mp4")
        engine = Aria2Engine("aria2c")
        proc = _FakePopen(block_until_terminated=True)
        cancel_flag = [False]

        def is_cancelled():
            val = cancel_flag[0]
            cancel_flag[0] = True
            return val

        with mock.patch("subprocess.Popen", return_value=proc):
            with self.assertRaises(InterruptedError):
                engine.download("https://dl/v", dest, is_cancelled=is_cancelled)
        self.assertTrue(proc.terminated)

    def test_ffmpeg_build_args_and_progress_parser(self):
        engine = FfmpegEngine("/usr/bin/ffmpeg")
        args = engine.build_args(
            "https://dl/stream/index.m3u8",
            "/tmp/out.mp4.part.mp4",
            referer="https://mypikpak.com/",
            ua="UA",
            proxy="http://127.0.0.1:7897",
        )
        self.assertIn("-headers", args)
        self.assertIn("Referer: https://mypikpak.com/\r\n", args)
        self.assertIn("-user_agent", args)
        self.assertIn("-http_proxy", args)
        self.assertIn("-c", args)
        self.assertIn("copy", args)
        self.assertIn("pipe:1", args)
        self.assertEqual(args[-1], "/tmp/out.mp4.part.mp4")

        p = parse_ffmpeg_progress({"total_size": "2097152", "progress": "continue"}, 2.0)
        self.assertEqual(p, (2097152, 0, 1048576.0))
        self.assertIsNone(parse_ffmpeg_progress({"total_size": "N/A"}, 1.0))

    def test_ffmpeg_download_atomic_replace_and_cancel_cleanup(self):
        dest = os.path.join(self.tmp, "hls.mp4")
        part = dest + ".part.mp4"
        engine = FfmpegEngine("ffmpeg")
        prog = []

        def ok_popen(args, **kw):
            def write_part():
                with open(part, "wb") as fh:
                    fh.write(b"MP4DATA")

            return _FakePopen(
                stdout_text="total_size=1024\nprogress=continue\ntotal_size=2048\nprogress=end\n",
                returncode=0,
                on_start=write_part,
            )

        with mock.patch("subprocess.Popen", side_effect=ok_popen):
            res = engine.download(
                "https://dl/index.m3u8",
                dest,
                on_progress=lambda d, t, s: prog.append((d, t)),
            )
        self.assertEqual(res, dest)
        self.assertTrue(os.path.exists(dest))
        self.assertFalse(os.path.exists(part))
        self.assertEqual(prog[-1][0], 2048)

        # 取消应清理 .part.mp4 残留
        dest2 = os.path.join(self.tmp, "hls_cancel.mp4")
        part2 = dest2 + ".part.mp4"
        with open(part2, "wb") as fh:
            fh.write(b"partial")
        proc = _FakePopen(block_until_terminated=True)
        calls = [0]

        def cancel_after_one():
            calls[0] += 1
            return calls[0] >= 2

        with mock.patch("subprocess.Popen", return_value=proc):
            with self.assertRaises(InterruptedError):
                engine.download(
                    "https://dl/index.m3u8", dest2, is_cancelled=cancel_after_one
                )
        self.assertFalse(os.path.exists(part2))
        self.assertFalse(os.path.exists(dest2))


class TestFallbackStreamEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pp_fb_")
        self.payload = bytes((i * 13 + 7) % 256 for i in range(512 * 1024))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_full_download_and_progress(self):
        transport, _ = _range_transport(self.payload)
        dest = os.path.join(self.tmp, "ok.bin")
        seen = []
        eng_fb = FallbackStreamEngine(attempts=1, transport=transport)
        eng_fb.download(
            "https://dl/ok",
            dest,
            on_progress=lambda d, t, s: seen.append((d, t)),
        )
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload)
        self.assertFalse(os.path.exists(dest + ".part"))
        self.assertFalse(os.path.exists(dest + ".part.src"))
        self.assertTrue(seen)
        self.assertEqual(seen[-1], (len(self.payload), len(self.payload)))

    def test_resume_same_url_and_discard_foreign_part(self):
        transport, state = _range_transport(self.payload)
        dest = os.path.join(self.tmp, "resume.bin")
        part = dest + ".part"
        url = "https://dl/file?sign=AAA"

        # 同源 .part 应走 Range 断点续传
        prefix_len = 128 * 1024
        with open(part, "wb") as fh:
            fh.write(self.payload[:prefix_len])
        with open(part + ".src", "w", encoding="utf-8") as fh:
            fh.write(url)

        FallbackStreamEngine(attempts=1, transport=transport).download(url, dest, resume=True)
        self.assertEqual(state["ranges"], [f"bytes={prefix_len}-"])
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload)

        # 不同来源（或无 .src 标记）的 .part 必须丢弃重下，绝不拼接损坏文件
        os.remove(dest)
        with open(part, "wb") as fh:
            fh.write(b"FOREIGN" * 1024)
        with open(part + ".src", "w", encoding="utf-8") as fh:
            fh.write("https://dl/other?sign=BBB")
        notes = []
        transport2, state2 = _range_transport(self.payload)
        FallbackStreamEngine(attempts=1, transport=transport2).download(
            url, dest, resume=True, on_note=notes.append
        )
        self.assertEqual(state2["ranges"], [None])
        self.assertTrue(any("不同来源" in n for n in notes))
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload)

    def test_416_range_not_satisfiable_restarts_cleanly(self):
        transport, state = _range_transport(self.payload)
        dest = os.path.join(self.tmp, "r416.bin")
        part = dest + ".part"
        url = "https://dl/r416"
        # 本地 .part 比服务端文件还大 -> 触发 416 -> 自动从头重下
        with open(part, "wb") as fh:
            fh.write(b"X" * (len(self.payload) + 1024))
        with open(part + ".src", "w", encoding="utf-8") as fh:
            fh.write(url)

        FallbackStreamEngine(attempts=1, transport=transport).download(url, dest, resume=True)
        self.assertEqual(len(state["ranges"]), 2)
        self.assertIsNone(state["ranges"][1])
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload)

    def test_server_ignores_range_200_overwrites_not_appends(self):
        transport, _ = _range_transport(self.payload, ignore_range=True)
        dest = os.path.join(self.tmp, "no206.bin")
        part = dest + ".part"
        url = "https://dl/no206"
        with open(part, "wb") as fh:
            fh.write(self.payload[:4096])
        with open(part + ".src", "w", encoding="utf-8") as fh:
            fh.write(url)

        FallbackStreamEngine(attempts=1, transport=transport).download(url, dest, resume=True)
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload)

    def test_cancel_keeps_part_when_resume_true_and_cleans_when_false(self):
        transport, _ = _range_transport(self.payload)
        dest = os.path.join(self.tmp, "cancel_keep.bin")
        flag = {"stop": False}

        def on_prog(done, _tot, _sp):
            if done > 0:
                flag["stop"] = True

        with self.assertRaises(InterruptedError):
            FallbackStreamEngine(attempts=1, transport=transport).download(
                "https://dl/c1",
                dest,
                resume=True,
                on_progress=on_prog,
                is_cancelled=lambda: flag["stop"],
            )
        self.assertTrue(os.path.exists(dest + ".part"))
        self.assertTrue(os.path.exists(dest + ".part.src"))

        dest2 = os.path.join(self.tmp, "cancel_drop.bin")
        flag2 = {"stop": False}

        def on_prog2(done, _tot, _sp):
            if done > 0:
                flag2["stop"] = True

        with self.assertRaises(InterruptedError):
            FallbackStreamEngine(attempts=1, transport=transport).download(
                "https://dl/c2",
                dest2,
                resume=False,
                on_progress=on_prog2,
                is_cancelled=lambda: flag2["stop"],
            )
        self.assertFalse(os.path.exists(dest2 + ".part"))
        self.assertFalse(os.path.exists(dest2 + ".part.src"))

    def test_retries_transient_error_and_preserves_locked_part(self):
        transport, state = _range_transport(self.payload, fail_times=1)
        dest = os.path.join(self.tmp, "retry_ok.bin")
        with mock.patch("time.sleep", return_value=None):
            FallbackStreamEngine(attempts=3, transport=transport).download("https://dl/r", dest)
        self.assertEqual(state["calls"], 2)
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload)

        # 目标文件被占用时保留完整 .part
        dest_locked = os.path.join(self.tmp, "locked.bin")
        transport2, _ = _range_transport(self.payload)
        with mock.patch.object(
            eng.os, "replace", side_effect=PermissionError(13, "busy")
        ):
            with self.assertRaises(DownloadError) as ctx:
                FallbackStreamEngine(attempts=1, transport=transport2).download(
                    "https://dl/locked", dest_locked
                )
            self.assertIn("保留", str(ctx.exception))
        self.assertTrue(os.path.exists(dest_locked + ".part"))

    def test_local_http_server_integration_if_sockets_allowed(self):
        """本地真实 HTTP 服务集成测试（若受限沙箱禁止回环套接字则自动跳过）。"""
        import http.server
        import socketserver
        import threading

        src = os.path.join(self.tmp, "src.bin")
        with open(src, "wb") as fh:
            fh.write(self.payload)
        directory = self.tmp

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=directory, **k)

            def log_message(self, *a):
                pass

        try:
            httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
        except PermissionError:
            self.skipTest("当前环境不允许绑定本地回环端口")
            return
        httpd.daemon_threads = True
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            dest = os.path.join(self.tmp, "http_out.bin")
            url = f"http://127.0.0.1:{port}/src.bin"
            try:
                FallbackStreamEngine(attempts=1, timeout=10).download(url, dest)
            except DownloadError as exc:
                if "10013" in str(exc) or "Permission" in str(exc):
                    self.skipTest(f"沙箱禁止回环套接字连接：{exc}")
                raise
            with open(dest, "rb") as fh:
                self.assertEqual(fh.read(), self.payload)
        finally:
            httpd.shutdown()
            httpd.server_close()


class TestDownloadDispatcher(unittest.TestCase):
    def test_routing_rules(self):
        have_both = {
            "aria2c": EngineInfo("aria2c", True, "/bin/aria2c", "1.37", "path"),
            "ffmpeg": EngineInfo("ffmpeg", True, "/bin/ffmpeg", "7.0", "path"),
        }
        have_none = {
            "aria2c": EngineInfo("aria2c", False),
            "ffmpeg": EngineInfo("ffmpeg", False),
        }

        d_both = DownloadDispatcher(engines=have_both)
        self.assertIsInstance(
            d_both.select_engine("https://dl/stream/index.m3u8"), FfmpegEngine
        )
        self.assertIsInstance(
            d_both.select_engine("https://dl/video.mp4"), Aria2Engine
        )
        # SOCKS5 代理下 aria2c 自动让位于 httpx 精简单流引擎
        notes = []
        e_socks = d_both.select_engine(
            "https://dl/video.mp4",
            proxy="socks5://127.0.0.1:7897",
            on_note=notes.append,
        )
        self.assertIsInstance(e_socks, FallbackStreamEngine)
        self.assertTrue(any("SOCKS" in n for n in notes))

        # 显式指定 fallback 引擎
        self.assertIsInstance(
            d_both.select_engine("https://dl/video.mp4", prefer="fallback"),
            FallbackStreamEngine,
        )

        # 未装 aria2c / ffmpeg
        d_none = DownloadDispatcher(engines=have_none)
        with self.assertRaises(MissingEngineError):
            d_none.select_engine("https://dl/index.m3u8")
        notes2 = []
        self.assertIsInstance(
            d_none.select_engine("https://dl/video.mp4", on_note=notes2.append),
            FallbackStreamEngine,
        )
        self.assertTrue(any("安装 aria2c" in n for n in notes2))

    def test_dispatcher_fallback_proxy_and_compat_downloader(self):
        tmp = tempfile.mkdtemp(prefix="pp_disp_")
        try:
            dest = os.path.join(tmp, "v.mp4")
            seen_proxies = []

            class _FakeEng:
                def download(self, url, dst, *, proxy=None, **kw):
                    seen_proxies.append(proxy)
                    if proxy is None:
                        raise DownloadError("网络错误：直连被重置")
                    with open(dst, "wb") as fh:
                        fh.write(b"OK")
                    return dst

            disp = DownloadDispatcher(
                engines={
                    "aria2c": EngineInfo("aria2c", False),
                    "ffmpeg": EngineInfo("ffmpeg", False),
                }
            )
            disp.select_engine = lambda *a, **k: _FakeEng()
            out = Downloader(
                "https://dl/v.mp4",
                dest,
                proxy=None,
                fallback_proxy="http://127.0.0.1:7897",
                dispatcher=disp,
            ).run()
            self.assertEqual(out, dest)
            self.assertEqual(seen_proxies, [None, "http://127.0.0.1:7897"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
