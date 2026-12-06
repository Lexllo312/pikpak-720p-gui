# -*- coding: utf-8 -*-
"""平台凭据与 refresh 探测的单元测试（不联网）。

覆盖本次修复的 invalid_grant(error_code=4126) 问题：
  - token 按平台绑定，刷新必须用匹配的 client_id
  - Web 平台不得携带 client_secret（服务端会 403）
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pikpak import constants as C           # noqa: E402
from pikpak.media import (                    # noqa: E402
    MediaError,
    available_summary,
    pick_media,
)
from pikpak.client import ApiError, PikPakClient   # noqa: E402


def conn_error(msg):
    """构造一个带指定消息的异常，供重试判定测试使用"""
    return OSError(msg)


class TestPlatformCredentials(unittest.TestCase):
    def test_all_platforms_present(self):
        for mode in ("web", "android", "pc"):
            self.assertIn(mode, C.PLATFORM_CREDENTIALS, mode)

    def test_client_ids_are_distinct(self):
        ids = [C.PLATFORM_CREDENTIALS[m]["client_id"]
               for m in ("web", "android", "pc")]
        self.assertEqual(len(set(ids)), 3, "三个平台的 client_id 必须互不相同")

    def test_known_client_ids(self):
        self.assertEqual(C.PLATFORM_CREDENTIALS["web"]["client_id"],
                         "YUMx5nI8ZU8Ap8pm")
        self.assertEqual(C.PLATFORM_CREDENTIALS["android"]["client_id"],
                         "YNxT9w7GMdWvEOKa")
        self.assertEqual(C.PLATFORM_CREDENTIALS["pc"]["client_id"],
                         "YvtoWO6GNHiuCl7x")

    def test_web_has_no_client_secret(self):
        """Web 端带 secret 会被服务端拒绝，必须为空"""
        self.assertFalse(C.PLATFORM_CREDENTIALS["web"]["client_secret"],
                         "web 平台不应携带 client_secret")

    def test_probe_order_starts_with_web(self):
        self.assertEqual(C.PLATFORM_PROBE_ORDER[0], "web")
        self.assertEqual(set(C.PLATFORM_PROBE_ORDER), {"web", "android", "pc"})


class TestRefreshBody(unittest.TestCase):
    def test_android_body_has_secret(self):
        body = PikPakClient._refresh_body("android", "R")
        self.assertEqual(body["client_id"], "YNxT9w7GMdWvEOKa")
        self.assertTrue(body["client_secret"])
        self.assertEqual(body["grant_type"], "refresh_token")
        self.assertEqual(body["refresh_token"], "R")

    def test_web_body_omits_secret(self):
        body = PikPakClient._refresh_body("web", "R")
        self.assertEqual(body["client_id"], "YUMx5nI8ZU8Ap8pm")
        self.assertNotIn("client_secret", body, "web 请求体不应含 client_secret")

    def test_pc_body_has_secret(self):
        body = PikPakClient._refresh_body("pc", "R")
        self.assertTrue(body["client_secret"])

    def test_unknown_mode_falls_back_to_web(self):
        body = PikPakClient._refresh_body("nope", "R")
        self.assertEqual(body["client_id"], C.PLATFORM_CREDENTIALS["web"]["client_id"])


class _FakeClient(PikPakClient):
    """替换 _request，模拟各平台返回不同结果，验证探测顺序。"""

    def __init__(self, fail_modes, **kw):
        super().__init__(proxy=None, retries=1, **kw)
        self.fail_modes = set(fail_modes)
        self.calls = []

    def _request(self, method, url, *, body=None, params=None,
                 auth=True, form=False, retries=None):
        mode = None
        for m, cred in C.PLATFORM_CREDENTIALS.items():
            if body and body.get("client_id") == cred["client_id"]:
                mode = m
                break
        self.calls.append(mode)
        if mode in self.fail_modes:
            if mode == "web":
                raise ApiError('HTTP 403: {"error":"permission_denied"}')
            raise ApiError('HTTP 400: {"error":"invalid_grant", "error_code":4126}')
        return {"access_token": "A-" + str(mode), "refresh_token": "R-" + str(mode),
                "sub": "10001"}


class TestRefreshAutoPlatform(unittest.TestCase):
    def test_succeeds_on_android_when_web_and_android_both_tried(self):
        c = _FakeClient(fail_modes={"web"})
        c.mode = "web"
        c.refresh_token = "R0"
        mode = c.refresh_auto_platform()
        self.assertEqual(mode, "android")
        self.assertEqual(c.calls, ["web", "android"])
        self.assertEqual(c.access_token, "A-android")

    def test_succeeds_on_pc_after_two_failures(self):
        c = _FakeClient(fail_modes={"web", "android"})
        c.mode = "web"
        c.refresh_token = "R0"
        self.assertEqual(c.refresh_auto_platform(), "pc")
        self.assertEqual(c.calls, ["web", "android", "pc"])

    def test_succeeds_on_first_try(self):
        c = _FakeClient(fail_modes=set())
        c.mode = "web"
        c.refresh_token = "R0"
        self.assertEqual(c.refresh_auto_platform(), "web")
        self.assertEqual(c.calls, ["web"])

    def test_all_fail_gives_actionable_message(self):
        c = _FakeClient(fail_modes={"web", "android", "pc"})
        c.mode = "web"
        c.refresh_token = "R0"
        with self.assertRaises(ApiError) as ctx:
            c.refresh_auto_platform()
        msg = str(ctx.exception)
        for m in ("web", "android", "pc"):
            self.assertIn(m, msg)
        self.assertIn("重新登录", msg)
        self.assertIn("一次", msg)          # 说明 token 是一次性的

    def test_network_error_aborts_immediately(self):
        """网络错误应立刻抛出，不该盲目换平台重试"""
        class NetFail(_FakeClient):
            def _request(self, *a, **k):
                self.calls.append("net")
                raise ApiError("网络错误：连接被重置")
        c = NetFail(fail_modes=set())
        c.mode = "web"
        c.refresh_token = "R0"
        with self.assertRaises(ApiError):
            c.refresh_auto_platform()
        self.assertEqual(c.calls, ["net"])

    def test_no_refresh_token_raises(self):
        c = _FakeClient(fail_modes=set())
        c.refresh_token = None
        with self.assertRaises(ApiError):
            c.refresh_auto_platform()

    def test_mode_is_updated_after_success(self):
        c = _FakeClient(fail_modes={"web"})
        c.mode = "web"
        c.refresh_token = "R0"
        c.refresh_auto_platform()
        self.assertEqual(c.mode, "android")


class TestFileInfoUsage(unittest.TestCase):
    """回归：file_info 必须用 usage=CACHE，否则 medias 为空（取不到清晰度档位）。

    实测证据（同一文件）：
      usage=FETCH -> medias 0 个，只有 web_content_link
      usage=CACHE -> medias 1~N 个，含 720p 等档位
    Alist pikpak 驱动同样是 "不禁用 media link 时改用 CACHE"。
    """

    class _Recorder(PikPakClient):
        def __init__(self):
            super().__init__(proxy=None, retries=1)
            self.seen = []

        def with_captcha(self, action, fn, *a, **k):
            return fn(*a, **k)

        def _request(self, method, url, *, body=None, params=None,
                     auth=True, form=False, retries=None):
            self.seen.append(dict(params or {}))
            usage = (params or {}).get("usage")
            if usage == "CACHE":
                return {"medias": [
                    {"resolution_name": "720p", "video": {"height": 720},
                     "link": {"url": "https://dl-a.mypikpak.com/720"}},
                ]}
            return {"web_content_link": "https://dl-a.mypikpak.com/original"}

    def test_default_uses_cache(self):
        c = self._Recorder()
        resp = c.file_info("fid")
        self.assertEqual(c.seen[-1]["usage"], "CACHE")
        self.assertEqual(len(resp.get("medias") or []), 1)

    def test_explicit_fetch_still_available(self):
        c = self._Recorder()
        resp = c.file_info("fid", usage="FETCH")
        self.assertEqual(c.seen[-1]["usage"], "FETCH")
        self.assertIn("web_content_link", resp)

    def test_with_origin_merges_both(self):
        """file_info_with_origin 应同时给出档位与原始直链"""
        c = self._Recorder()
        info = c.file_info_with_origin("fid")
        fi = info.get("file_info") or info
        self.assertEqual(len(fi.get("medias") or []), 1)
        self.assertTrue(fi.get("web_content_link"),
                        "应额外用 FETCH 取回原始直链")
        usages = [p.get("usage") for p in c.seen]
        self.assertIn("CACHE", usages)
        self.assertIn("FETCH", usages)

    def test_with_origin_survives_fetch_failure(self):
        """原始直链取失败不应影响档位返回"""
        class HalfFail(self._Recorder):
            def _request(self, method, url, *, body=None, params=None,
                         auth=True, form=False, retries=None):
                if (params or {}).get("usage") == "FETCH":
                    raise ApiError("网络错误：模拟失败")
                return super()._request(method, url, body=body, params=params,
                                        auth=auth, form=form, retries=retries)
        c = HalfFail()
        info = c.file_info_with_origin("fid")
        fi = info.get("file_info") or info
        self.assertEqual(len(fi.get("medias") or []), 1, "档位应仍然可用")


class TestMediaFallback(unittest.TestCase):
    """回归：请求 720p 但只有原始档时，不应静默返回原始档"""

    @staticmethod
    def _m(label, height, origin, url):
        return {"index": 0, "label": label, "height": height, "is_origin": origin,
                "is_default": False, "is_visible": True, "priority": None,
                "size": None, "url": url, "expire": "", "video": {"height": height}}

    def test_origin_not_silently_returned(self):
        medias = [self._m("1080P", 1080, True, "u-origin")]
        with self.assertRaises(MediaError) as ctx:
            pick_media(medias, "720")
        self.assertIn("可用档位", str(ctx.exception))

    def test_origin_returned_only_when_allowed(self):
        medias = [self._m("1080P", 1080, True, "u-origin")]
        picked = pick_media(medias, "720", allow_origin_fallback=True)
        self.assertTrue(picked["is_origin"])

    def test_below_target_prefers_non_origin(self):
        """请求 2160，档位为 [1080原始, 480转码] -> 应给 480，而非 1080 原始档"""
        medias = [self._m("1080P", 1080, True, "u-o"),
                  self._m("480P", 480, False, "u-480")]
        picked = pick_media(medias, "2160")
        self.assertEqual(picked["height"], 480)
        self.assertFalse(picked["is_origin"])

    def test_below_target_origin_only_raises(self):
        """选档兜底只有原始档时，应报错并列出可用档位（不静默返回原始档）"""
        medias = [self._m("1080P", 1080, True, "u-o")]
        with self.assertRaises(MediaError) as ctx:
            pick_media(medias, "2160")
        self.assertIn("可用档位", str(ctx.exception))

    def test_below_target_origin_only_allowed_when_opted_in(self):
        medias = [self._m("1080P", 1080, True, "u-o")]
        picked = pick_media(medias, "2160", allow_origin_fallback=True)
        self.assertTrue(picked["is_origin"])

    def test_available_summary_labels(self):
        medias = [self._m("720p", 720, False, "u1"),
                  self._m("1080P", 1080, True, "u2"),
                  self._m("480p", 480, False, "")]     # 无链接应被排除
        txt = available_summary(medias)
        self.assertIn("720p", txt)
        self.assertIn("1080", txt)
        self.assertNotIn("480", txt)

    def test_available_summary_empty(self):
        self.assertIn("无任何可用档位", available_summary([]))


class TestListAndResolveErrors(unittest.TestCase):
    """回归：接口异常不得伪装成「路径不存在」。

    原缺陷：list_files 用 resp.get("files") or []，
    任何异常响应（空字典/缺字段/files=null）都被当成"空目录"，
    于是 resolve_path 报「路径不存在：My Pack」，把真实故障藏了起来。
    """

    class _Stub(PikPakClient):
        def __init__(self, payload=None, failing=None):
            super().__init__(proxy=None, retries=1)
            self.payload = payload
            self.failing = failing
            self.calls = []

        def with_captcha(self, action, fn, *a, **k):
            return fn(*a, **k)

        def _request(self, method, url, *, body=None, params=None,
                     auth=True, form=False, retries=None):
            pid = (params or {}).get("parent_id", "")
            self.calls.append(pid)
            if self.failing and pid in self.failing:
                raise ApiError("网络错误：模拟失败")
            return self.payload

    # ---- list_files 结构校验 ----
    def test_missing_files_field_raises(self):
        for bad in ({}, {"kind": "drive#fileList"}, {"files": None}):
            c = self._Stub(payload=bad)
            with self.assertRaises(ApiError) as ctx:
                c.list_files("")
            self.assertIn("files 字段", str(ctx.exception), bad)

    def test_empty_files_list_is_legit(self):
        """真正空的目录应正常返回空列表，不报错"""
        c = self._Stub(payload={"files": [], "next_page_token": ""})
        self.assertEqual(c.list_files(""), [])

    def test_normal_list_works(self):
        c = self._Stub(payload={"files": [{"name": "A", "id": "1",
                                           "kind": "drive#folder"}]})
        self.assertEqual(len(c.list_files("")), 1)

    # ---- resolve_path 错误区分 ----
    def test_list_failure_is_not_reported_as_missing_path(self):
        """根目录读取失败 -> 应报『无法读取目录内容』，而不是『路径不存在』"""
        c = self._Stub(payload={"files": []}, failing={""})
        with self.assertRaises(ApiError) as ctx:
            c.resolve_path("/My Pack")
        msg = str(ctx.exception)
        self.assertIn("无法读取目录内容", msg)
        self.assertNotIn("路径不存在", msg)

    def test_genuine_missing_lists_actual_entries(self):
        """目标确实不在目录里 -> 报路径不存在，并列出实际条目"""
        c = self._Stub(payload={"files": [
            {"name": "My Pack", "id": "1", "kind": "drive#folder"},
            {"name": "Other", "id": "2", "kind": "drive#folder"},
        ]})
        with self.assertRaises(ApiError) as ctx:
            c.resolve_path("/Nope")
        msg = str(ctx.exception)
        self.assertIn("路径不存在", msg)
        self.assertIn("My Pack", msg)      # 列出实际条目便于核对
        self.assertIn("实际包含", msg)

    def test_resolve_existing_folder(self):
        c = self._Stub(payload={"files": [
            {"name": "My Pack", "id": "fid-1", "kind": "drive#folder"},
        ]})
        self.assertEqual(c.resolve_path("/My Pack"), "fid-1")

    def test_resolve_root_returns_empty(self):
        c = self._Stub(payload={"files": []})
        self.assertEqual(c.resolve_path("/"), "")


class TestDownloaderResilience(unittest.TestCase):
    """下载器健壮性：链路对 dl-*.mypikpak.com 有干扰，必须能重试与换路。"""

    def test_retryable_classification(self):
        from pikpak.download import Downloader
        retryable = [
            conn_error("ConnectionResetError: [WinError 10054] 远程主机强迫关闭"),
            conn_error("SSLEOFError: [SSL: UNEXPECTED_EOF_WHILE_READING] EOF"),
            conn_error("URLError: <urlopen error timed out>"),
            conn_error("ConnectionAbortedError: 连接中止"),
        ]
        for exc in retryable:
            self.assertTrue(Downloader._is_retryable(exc), exc)
        # 非链路错误不该重试（例如 403 权限）
        self.assertFalse(Downloader._is_retryable(
            conn_error("HTTPError: HTTP 403 Forbidden")))

    def test_resolve_ipv4_returns_unique(self):
        from pikpak.download import Downloader
        ips = Downloader.resolve_ipv4("localhost", limit=4)
        # localhost 可能解析为 127.0.0.1（也可能失败，取决于 hosts）
        for ip in ips:
            self.assertEqual(ips.count(ip), 1, "IP 不应重复")

    def test_build_commands_contains_headers(self):
        from pikpak.download import build_commands
        cmds = build_commands("https://dl-a.mypikpak.com/x", "out.mp4")
        for tool in ("IDM", "Gopeed", "aria2c", "ffmpeg"):
            self.assertIn(tool, cmds)
        self.assertIn("referer", cmds["aria2c"].lower())
        self.assertIn("dl-a.mypikpak.com", cmds["IDM"])

    def test_out_name_sanitized(self):
        from pikpak.download import guess_out_name
        self.assertNotIn("/", guess_out_name("a/b:c.mp4", "720p"))
        self.assertNotIn("|", guess_out_name("a|b.mp4", "720p"))
        self.assertTrue(guess_out_name("CON.mp4", "720p").startswith("_"))

    def test_failure_message_has_guidance(self):
        """全部失败时的报错应包含可操作建议，而非只有原始异常"""
        import inspect
        from pikpak import download as dl
        src = inspect.getsource(dl.Downloader.run)
        for kw in ("诊断", "建议", "代理节点", "手机热点", "dl-*.mypikpak.com"):
            self.assertIn(kw, src, kw)


class TestSegmentedDownload(unittest.TestCase):
    """并发分段下载：分段规划、Range 合并、降级、取消。

    用本地 http.server 提供支持 Range 的文件，验证真实字节正确性。
    """

    @classmethod
    def setUpClass(cls):
        import http.server
        import os as _os
        import socketserver
        import tempfile
        import threading as _t

        cls.tmpdir = tempfile.mkdtemp(prefix="pp_seg_")
        # 造一个 4 MiB 的确定性内容文件
        cls.payload = bytes((i * 7 + 13) % 256 for i in range(4 * 1024 * 1024))
        cls.src = _os.path.join(cls.tmpdir, "src.bin")
        with open(cls.src, "wb") as fh:
            fh.write(cls.payload)

        directory = cls.tmpdir

        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=directory, **k)

            def log_message(self, *a):
                pass

            def do_GET(self):
                # SimpleHTTPRequestHandler 已支持 Range（Python 3.7+）
                return super().do_GET()

        cls.httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        cls.httpd.daemon_threads = True
        cls.port = cls.httpd.server_address[1]
        cls.thread = _t.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.httpd.shutdown()
            cls.httpd.server_close()
        except Exception:
            pass
        import shutil
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def url(self):
        return f"http://127.0.0.1:{self.port}/src.bin"

    def test_plan_segments_covers_whole_file(self):
        from pikpak.download import Downloader
        d = Downloader("http://x/y", "z", threads=8, min_segment=1024)
        segs = d._plan_segments(1000)
        self.assertTrue(segs)
        # 首尾必须严丝合缝覆盖 [0, size-1]
        self.assertEqual(segs[0][0], 0)
        self.assertEqual(segs[-1][1], 999)
        for a, b in zip(segs, segs[1:]):
            self.assertEqual(a[1] + 1, b[0], "段之间不应有空隙或重叠")

    def test_plan_respects_thread_limit(self):
        from pikpak.download import Downloader
        d = Downloader("http://x/y", "z", threads=4, min_segment=1024)
        self.assertLessEqual(len(d._plan_segments(10 * 1024 * 1024)), 4)

    def test_plan_shrinks_for_small_file(self):
        """小文件不应硬开满线程（每段太短反而更慢）"""
        from pikpak.download import Downloader
        d = Downloader("http://x/y", "z", threads=16,
                       min_segment=1024 * 1024)
        segs = d._plan_segments(2 * 1024 * 1024)
        self.assertLessEqual(len(segs), 2)

    def test_parallel_download_matches_source(self):
        """8 线程分块下载后，内容必须与源文件逐字节一致"""
        import os as _os
        from pikpak.download import Downloader
        dest = _os.path.join(self.tmpdir, "out_parallel.bin")
        d = Downloader(self.url(), dest, threads=8,
                       min_segment=64 * 1024, timeout=20)
        d.run()
        with open(dest, "rb") as fh:
            got = fh.read()
        self.assertEqual(len(got), len(self.payload))
        self.assertEqual(got, self.payload, "分段合并后内容不一致")

    def test_single_thread_also_correct(self):
        import os as _os
        from pikpak.download import Downloader
        dest = _os.path.join(self.tmpdir, "out_single.bin")
        Downloader(self.url(), dest, threads=1, timeout=20).run()
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload)

    def test_progress_reports_total(self):
        import os as _os
        from pikpak.download import Downloader
        dest = _os.path.join(self.tmpdir, "out_prog.bin")
        seen = []
        Downloader(self.url(), dest, threads=8, min_segment=64 * 1024,
                   timeout=20,
                   progress=lambda dn, tt, sp: seen.append((dn, tt))).run()
        self.assertTrue(seen, "应有进度回调")
        self.assertEqual(seen[-1][1], len(self.payload), "总量应为文件大小")
        self.assertGreaterEqual(seen[-1][0], len(self.payload) - 262144)

    def test_no_part_files_left(self):
        """成功下载后不应残留任何 .part / .part.N 文件"""
        import glob
        import os as _os
        from pikpak.download import Downloader
        dest = _os.path.join(self.tmpdir, "out_clean.bin")
        Downloader(self.url(), dest, threads=8, min_segment=64 * 1024,
                   timeout=20).run()
        leftovers = glob.glob(dest + ".part*")
        self.assertEqual(leftovers, [], f"残留文件：{leftovers}")

    def test_cancel_raises_and_cleans(self):
        import glob
        import os as _os
        from pikpak.download import Downloader
        dest = _os.path.join(self.tmpdir, "out_cancel.bin")
        d = Downloader(self.url(), dest, threads=8, min_segment=64 * 1024,
                       timeout=20, is_cancelled=lambda: True)
        with self.assertRaises(InterruptedError):
            d.run()
        self.assertEqual(glob.glob(dest + ".part*"), [])
        self.assertFalse(_os.path.exists(dest))

    # ---- 单线程续传的归属校验与失败数据保留 ----

    def test_single_thread_foreign_part_discarded(self):
        """单线程续传前必须校验 .part 归属：不同来源的残留直接丢弃重下。

        否则会拼出「A 的前缀 + B 的后缀」的损坏文件，且总大小可能
        恰好通过完整性校验（H1）。
        """
        import os as _os
        from pikpak.download import Downloader
        dest = _os.path.join(self.tmpdir, "out_foreign.bin")
        part = dest + ".part"
        # 场景一：无 .src 标记（旧版本遗留 / 外部产生）
        with open(part, "wb") as fh:
            fh.write(b"FOREIGN-DATA" * 512)
        Downloader(self.url(), dest, threads=1, timeout=20).run()
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload, "残留被盲续传会拼出损坏文件")
        self.assertFalse(_os.path.exists(part), "落地后 .part 应清理")
        self.assertFalse(_os.path.exists(part + ".src"), "归属标记应一并清理")

        # 场景二：.src 标记指向其它链接（同名不同内容）
        _os.remove(dest)
        with open(part, "wb") as fh:
            fh.write(b"FOREIGN-DATA" * 512)
        with open(part + ".src", "w", encoding="utf-8") as fh:
            fh.write("https://dl-a.mypikpak.com/other?sign=XXX")
        Downloader(self.url(), dest, threads=1, timeout=20).run()
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload)

    def test_single_thread_cancel_keeps_part_and_marker(self):
        """单线程取消应保留 .part 与 .src 标记，重跑可续传且内容正确"""
        import os as _os
        from pikpak.download import Downloader
        dest = _os.path.join(self.tmpdir, "out_st.bin")
        flag = {"stop": False}

        def cb(done, total, speed):
            # 进度回调有 0.12s 节流，首个 chunk（128KiB）就会触发一次，
            # 阈值取小于一个 chunk 才能确定性取消
            if done > 65536:
                flag["stop"] = True
        try:
            Downloader(self.url(), dest, threads=1, min_segment=64 * 1024,
                       timeout=15, progress=cb,
                       is_cancelled=lambda: flag["stop"]).run()
        except InterruptedError:
            pass
        part = dest + ".part"
        self.assertTrue(_os.path.exists(part), "取消后应保留 .part")
        self.assertTrue(_os.path.exists(part + ".src"), "取消后应保留归属标记")
        Downloader(self.url(), dest, threads=1, timeout=20).run()
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload, "续传后内容必须一致")
        self.assertFalse(_os.path.exists(part + ".src"), "完成后标记应清理")

    def test_replace_failure_keeps_complete_part(self):
        """目标文件被占用时：报错并保留完整的 .part，而不是删掉重下（L4）"""
        import os as _os
        from pikpak import download as dl
        from pikpak.download import Downloader
        dest = _os.path.join(self.tmpdir, "out_locked.bin")
        orig_replace = _os.replace

        def locked_replace(src, dst):
            raise PermissionError(13, "另一个程序正在使用此文件")
        dl.os.replace = locked_replace
        try:
            with self.assertRaises(IOError) as ctx:
                Downloader(self.url(), dest, threads=1, timeout=20).run()
            self.assertIn("保留", str(ctx.exception))
        finally:
            dl.os.replace = orig_replace
        self.assertTrue(_os.path.exists(dest + ".part"), "完整数据应保留在 .part")
        self.assertFalse(_os.path.exists(dest), "目标不应被写入")

    def test_retryable_failure_keeps_part_when_resume_on(self):
        """开启续传时，链路类失败应保留 .part 供下次接着下；关闭则不留残留（M2）"""
        import os as _os
        from pikpak.download import Downloader
        dest = _os.path.join(self.tmpdir, "out_keep.bin")
        part = dest + ".part"
        with open(part, "wb") as fh:
            fh.write(b"x" * 4096)
        with open(part + ".src", "w", encoding="utf-8") as fh:
            fh.write(self.url())

        def boom(*a, **k):
            raise OSError("ConnectionResetError: [WinError 10054] 远程主机强迫关闭")

        d = Downloader(self.url(), dest, threads=1, timeout=5, attempts=1)
        d._attempt = boom
        with self.assertRaises(OSError):
            d.run()
        self.assertTrue(_os.path.exists(part), "可续传数据不应被清理")
        self.assertTrue(_os.path.exists(part + ".src"))

        dest2 = _os.path.join(self.tmpdir, "out_drop.bin")
        part2 = dest2 + ".part"
        with open(part2, "wb") as fh:
            fh.write(b"x" * 4096)
        d2 = Downloader(self.url(), dest2, threads=1, timeout=5,
                        attempts=1, resume=False)
        d2._attempt = boom
        with self.assertRaises(OSError):
            d2.run()
        self.assertFalse(_os.path.exists(part2), "关闭续传则清理干净")
        self.assertFalse(_os.path.exists(part2 + ".src"))


class TestResumeState(unittest.TestCase):
    """断点续传元数据：有效性判据与读写"""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="pp_rs_")
        self.dest = os.path.join(self.dir, "f.bin")
        self.url = "https://dl-a.mypikpak.com/x?sign=AAA"
        self.size = 1000
        self.segs = [(0, 499, 0), (500, 999, 1)]

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_save_then_load(self):
        """load 以磁盘实际大小为准（防止元数据与文件不一致时写坏文件）"""
        from pikpak.download import ResumeState
        st = ResumeState(self.dest)
        st.save(self.url, self.size, self.segs, 8, {0: 500, 1: 250})
        # 造出与声明的 done 一致的分段文件
        for i, n in ((0, 500), (1, 250)):
            with open(f"{self.dest}.part.{i}", "wb") as fh:
                fh.write(b"x" * n)
        got = st.load(self.url, self.size, self.segs)
        self.assertIsNotNone(got)
        self.assertEqual(int(got[0]["done"]), 500)
        self.assertEqual(int(got[1]["done"]), 250)

    def test_reject_different_url(self):
        """链接不同（签名/时效变了）不能续传"""
        from pikpak.download import ResumeState
        st = ResumeState(self.dest)
        st.save(self.url, self.size, self.segs, 8, {0: 500})
        self.assertIsNone(
            st.load("https://dl-a.mypikpak.com/x?sign=BBB", self.size, self.segs))

    def test_reject_different_size(self):
        from pikpak.download import ResumeState
        st = ResumeState(self.dest)
        st.save(self.url, self.size, self.segs, 8, {0: 500})
        self.assertIsNone(st.load(self.url, 2000, self.segs))

    def test_reject_different_segments(self):
        from pikpak.download import ResumeState
        st = ResumeState(self.dest)
        st.save(self.url, self.size, self.segs, 8, {0: 500})
        self.assertIsNone(st.load(self.url, self.size, [(0, 333, 0), (334, 999, 1)]))

    def test_reload_recomputes_done_from_disk(self):
        """以磁盘上分段文件的实际大小为准，不轻信元数据里的 done"""
        from pikpak.download import ResumeState
        st = ResumeState(self.dest)
        st.save(self.url, self.size, self.segs, 8, {0: 500, 1: 500})
        # 磁盘上只写了 100 字节
        with open(self.dest + ".part.0", "wb") as fh:
            fh.write(b"x" * 100)
        got = st.load(self.url, self.size, self.segs)
        self.assertEqual(int(got[0]["done"]), 100, "应以实际文件大小为准")
        self.assertEqual(int(got[1]["done"]), 0, "缺失的分段视为 0")

    def test_oversized_segment_file_rejected(self):
        """分段文件比该段应得长度还大 -> 状态不可信，丢弃"""
        from pikpak.download import ResumeState
        st = ResumeState(self.dest)
        st.save(self.url, self.size, self.segs, 8, {0: 500, 1: 500})
        with open(self.dest + ".part.0", "wb") as fh:
            fh.write(b"x" * 900)          # 段 0 只需 500
        self.assertIsNone(st.load(self.url, self.size, self.segs))

    def test_missing_file_returns_none(self):
        from pikpak.download import ResumeState
        self.assertIsNone(ResumeState(self.dest).load(self.url, self.size, self.segs))

    def test_remove(self):
        from pikpak.download import ResumeState
        st = ResumeState(self.dest)
        st.save(self.url, self.size, self.segs, 8, {0: 1})
        st.remove()
        self.assertFalse(os.path.exists(st.path))

    def test_report_text(self):
        from pikpak.download import ResumeState
        st = ResumeState(self.dest)
        st.save(self.url, self.size, self.segs, 8, {0: 500, 1: 0})
        self.assertIn("50.0%", st.report())

    def test_report_empty_when_no_state(self):
        from pikpak.download import ResumeState
        self.assertEqual(ResumeState(self.dest).report(), "")


class TestSegmentPlanning(unittest.TestCase):
    def test_plan_with_explicit_threads(self):
        from pikpak.download import Downloader
        d = Downloader("http://x/y", "z", threads=8, min_segment=1024)
        self.assertEqual(len(d._plan_segments(8 * 1024 * 1024, threads=4)), 4)
        self.assertEqual(len(d._plan_segments(8 * 1024 * 1024, threads=2)), 2)

    def test_plan_covers_range(self):
        from pikpak.download import Downloader
        d = Downloader("http://x/y", "z", min_segment=64 * 1024)
        for n in (1, 2, 4, 8):
            segs = d._plan_segments(4 * 1024 * 1024, threads=n)
            self.assertEqual(segs[0][0], 0)
            self.assertEqual(segs[-1][1], 4 * 1024 * 1024 - 1)
            for a, b in zip(segs, segs[1:]):
                self.assertEqual(a[1] + 1, b[0])


class TestResumeIntegration(unittest.TestCase):
    """真实续传：下到一半中断 -> 再跑一次应接着下，且内容正确"""

    @classmethod
    def setUpClass(cls):
        import http.server
        import socketserver
        import tempfile
        import threading as _t

        cls.tmpdir = tempfile.mkdtemp(prefix="pp_res_")
        cls.payload = bytes((i * 11 + 5) % 256 for i in range(3 * 1024 * 1024))
        with open(os.path.join(cls.tmpdir, "s.bin"), "wb") as fh:
            fh.write(cls.payload)

        directory = cls.tmpdir

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=directory, **k)

            def log_message(self, *a):
                pass

        cls.httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
        cls.httpd.daemon_threads = True
        cls.port = cls.httpd.server_address[1]
        _t.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.httpd.shutdown()
            cls.httpd.server_close()
        except Exception:
            pass
        import shutil
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def url(self):
        return f"http://127.0.0.1:{self.port}/s.bin"

    def test_resume_after_cancel_produces_correct_file(self):
        """先下一点就取消，再续传，最终内容必须与源一致"""
        from pikpak.download import Downloader, ResumeState
        dest = os.path.join(self.tmpdir, "out_resume.bin")

        # 第一阶段：下很短时间就取消
        flag = {"stop": False}
        def cb(dn, tt, sp):
            if dn > 256 * 1024:
                flag["stop"] = True
        try:
            Downloader(self.url(), dest, threads=4, min_segment=128 * 1024,
                       timeout=15, progress=cb,
                       is_cancelled=lambda: flag["stop"]).run()
        except InterruptedError:
            pass

        # 应残留分段与续传元数据
        self.assertTrue(os.path.exists(dest + ".pikpak.resume.json"),
                        "取消后应保留续传状态")

        # 第二阶段：正常续传
        Downloader(self.url(), dest, threads=4, min_segment=128 * 1024,
                   timeout=20).run()
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), self.payload, "续传后内容必须一致")
        # 续传完成后元数据应被清理
        self.assertFalse(os.path.exists(dest + ".pikpak.resume.json"))

    def test_auto_threads_flag_off_uses_fixed(self):
        """关闭自适应时应直接使用指定线程数"""
        from pikpak.download import Downloader
        dest = os.path.join(self.tmpdir, "out_fixed.bin")
        seen = []
        d = Downloader(self.url(), dest, threads=4, min_segment=64 * 1024,
                       timeout=20, auto_threads=False,
                       on_retry=lambda a, b, msg: seen.append(msg))
        d.run()
        self.assertFalse(any("自适应" in m for m in seen))


class TestOutputNameInjection(unittest.TestCase):
    """S1：不可信的 label（源自服务端 resolution_name）必须被净化"""

    def test_label_shell_metachars_sanitized(self):
        from pikpak.download import guess_out_name
        out = guess_out_name("movie.mkv", '720p"; rm -rf ~ ;"')
        for ch in ('"', ";", "&", "|", "`", "$"):
            self.assertNotIn(ch, out, ch)
        self.assertTrue(out.endswith(".mp4"))

    def test_label_path_traversal_blocked(self):
        from pikpak.download import guess_out_name
        out = guess_out_name("movie.mkv", "../../../etc/passwd")
        # 关键：不含任何路径分隔符，无法穿越目录（残留的 ".." 无分隔符时无害）
        self.assertNotIn("/", out)
        self.assertNotIn("\\", out)
        self.assertTrue(out.endswith(".mp4"))

    def test_label_reserved_name_guarded(self):
        from pikpak.download import guess_out_name
        # label "CON" 是 Windows 保留名，应被前缀下划线消除
        self.assertIn("_CON", guess_out_name("movie.mkv", "CON"))

    def test_empty_label_falls_back(self):
        from pikpak.download import guess_out_name
        out = guess_out_name("movie.mkv", "///")
        self.assertTrue(out.endswith(".mp4"))
        self.assertNotIn("//", out)


class TestBuildCommandsSanitization(unittest.TestCase):
    """S1：生成命令时对不可信 url 的防注入编码"""

    def test_url_quote_is_encoded(self):
        from pikpak.download import build_commands
        evil = 'https://x/y?a=1" ; touch /tmp/pwn ; "'
        cmds = build_commands(evil, "safe.720p.mp4")
        for tool in ("IDM", "aria2c", "ffmpeg"):
            self.assertIn("%22", cmds[tool], tool)      # 裸引号已编码
            self.assertNotIn('" ;', cmds[tool], tool)    # 无逃逸序列
            self.assertNotIn('"; ', cmds[tool], tool)

    def test_normal_url_unaffected(self):
        from pikpak.download import build_commands
        ok = build_commands("https://dl-a.mypikpak.com/720?sign=ABC", "m.720p.mp4")
        self.assertIn("dl-a.mypikpak.com/720?sign=ABC", ok["aria2c"])
        self.assertIn("dl-a.mypikpak.com/720?sign=ABC", ok["IDM"])

    def test_url_bang_encoded(self):
        """`!` 在交互式 bash 双引号内会触发历史展开，须与文件名规则一致地编码"""
        from pikpak.download import build_commands
        cmds = build_commands("https://x/y?a=b!c", "m.720p.mp4")
        self.assertIn("a=b%21c", cmds["aria2c"])
        self.assertIn("a=b%21c", cmds["IDM"])

    def test_url_shell_expansion_chars_encoded(self):
        """$、`、\\ 在 bash/PowerShell 双引号内会触发命令替换或引号逃逸，须编码"""
        from pikpak.download import build_commands
        evil = 'https://x/y?a=$(id)&b=`whoami`&c=tail\\'
        cmds = build_commands(evil, "m.720p.mp4")
        for tool in ("IDM", "aria2c", "ffmpeg"):
            self.assertNotIn("$(id)", cmds[tool], tool)
            self.assertNotIn("`whoami`", cmds[tool], tool)
            self.assertIn("%24", cmds[tool], tool)
            self.assertIn("%60", cmds[tool], tool)
            self.assertIn("%5C", cmds[tool], tool)


class TestHlsDetection(unittest.TestCase):
    """HLS / m3u8 链接识别"""

    def test_is_hls_url(self):
        from pikpak.download import is_hls_url
        for u in (
            "https://dl-a.mypikpak.com/stream/index.m3u8",
            "https://dl-a.mypikpak.com/stream/index.M3U8?sign=AAA&exp=123",
            "https://dl-a.mypikpak.com/play?src=foo.m3u8&token=1",
            "https://dl-a.mypikpak.com/list.m3u",
        ):
            self.assertTrue(is_hls_url(u), u)
        for u in (
            "",
            None,
            "https://dl-a.mypikpak.com/720?sign=ABC",
            "https://dl-a.mypikpak.com/video.mp4?sign=1",
        ):
            self.assertFalse(is_hls_url(u), repr(u))


class TestAdaptiveResumeAndProxyLegs(unittest.TestCase):
    """自适应降级后的续传复用与代理路由去重（无需套接字）"""

    def test_saved_threads_matches_and_rejects(self):
        import shutil
        import tempfile
        from pikpak.download import ResumeState
        tmp = tempfile.mkdtemp(prefix="pp_st_")
        try:
            dest = os.path.join(tmp, "v.mp4")
            st = ResumeState(dest)
            url = "https://dl-a.mypikpak.com/v?s=1"
            segs = [(0, 499, 0), (500, 999, 1)]
            st.save(url, 1000, segs, 2, {0: 200, 1: 100})
            self.assertEqual(st.saved_threads(url, 1000), 2)
            self.assertIsNone(st.saved_threads("https://other", 1000))
            self.assertIsNone(st.saved_threads(url, 2000))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_attempt_reuses_adaptive_downgraded_resume_state(self):
        """上次自适应降级为 2 线程保存的续传状态，下次 4 线程续传应直接复用"""
        import shutil
        import tempfile
        from pikpak.download import Downloader, ResumeState
        tmp = tempfile.mkdtemp(prefix="pp_ar_")
        try:
            dest = os.path.join(tmp, "movie.mp4")
            url = "https://dl-a.mypikpak.com/m?sign=OK"
            size = 4 * 1024 * 1024
            d = Downloader(url, dest, threads=4, min_segment=64 * 1024,
                           auto_threads=True, resume=True)
            segs2 = d._plan_segments(size, threads=2)
            ResumeState(dest).save(url, size, segs2, 2, {0: 1024, 1: 2048})
            with open(dest + ".part.0", "wb") as fh:
                fh.write(b"a" * 1024)
            with open(dest + ".part.1", "wb") as fh:
                fh.write(b"b" * 2048)

            seen = {}
            d._probe = lambda p, ip: (size, True)

            def no_probe(*a, **k):
                raise AssertionError("已有可复用续传状态时不应重新测速")

            def fake_parallel(sz, proxy, ip, resume_segs=None):
                seen["threads"] = d.threads
                seen["resume_segs"] = resume_segs
                return dest + ".part"

            d._pick_threads = no_probe
            d._download_parallel = fake_parallel
            d._attempt(dest + ".part", None, None, allow_parallel=True)
            self.assertEqual(seen["threads"], 2, "应沿用已保存的 2 线程分段")
            self.assertEqual(len(seen["resume_segs"]), 2)
            self.assertEqual(seen["resume_segs"][0]["done"], 1024)
            self.assertEqual(d.threads, 4, "执行完后应恢复原线程配置")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_proxy_route_skips_ip_pinning_repeats(self):
        """纯代理通路不应做本地 IP 轮换或重复相同代理请求"""
        import shutil
        import tempfile
        from pikpak import download as dl
        from pikpak.download import Downloader
        tmp = tempfile.mkdtemp(prefix="pp_px_")
        try:
            dest = os.path.join(tmp, "a.mp4")
            d = Downloader("https://dl-a.mypikpak.com/x", dest,
                           proxy="http://127.0.0.1:7897", attempts=2)
            dns_called = []
            d.resolve_ipv4 = lambda h: dns_called.append(h) or ["1.1.1.1", "2.2.2.2"]
            calls = []

            def fail_attempt(part, proxy, force_ip, allow_parallel):
                calls.append((proxy, force_ip))
                raise OSError("ConnectionResetError: [WinError 10054]")

            d._attempt = fail_attempt
            orig_sleep = dl.time.sleep
            dl.time.sleep = lambda _s: None
            try:
                with self.assertRaises(IOError):
                    d.run()
            finally:
                dl.time.sleep = orig_sleep
            self.assertEqual(dns_called, [], "纯代理模式下不应执行本地 DNS 解析")
            self.assertEqual(len(calls), 2, "代理模式仅应尝试 attempts 次，而非乘以 IP 数")
            self.assertTrue(all(ip is None for _, ip in calls))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_direct_plus_fallback_proxy_leg_count(self):
        """直连+代理后备：直连轮换 [域名+多IP]，代理只走域名一次"""
        import shutil
        import tempfile
        from pikpak import download as dl
        from pikpak.download import Downloader
        tmp = tempfile.mkdtemp(prefix="pp_fb_")
        try:
            dest = os.path.join(tmp, "b.mp4")
            d = Downloader("https://dl-a.mypikpak.com/x", dest,
                           proxy=None, fallback_proxy="http://127.0.0.1:7897",
                           attempts=1)
            d.resolve_ipv4 = lambda h: ["1.1.1.1", "2.2.2.2"]
            calls = []

            def fail_attempt(part, proxy, force_ip, allow_parallel):
                calls.append((proxy, force_ip))
                raise OSError("ConnectionResetError: [WinError 10054]")

            d._attempt = fail_attempt
            orig_sleep = dl.time.sleep
            dl.time.sleep = lambda _s: None
            try:
                with self.assertRaises(IOError):
                    d.run()
            finally:
                dl.time.sleep = orig_sleep
            self.assertEqual(calls, [
                (None, None),
                (None, "1.1.1.1"),
                (None, "2.2.2.2"),
                ("http://127.0.0.1:7897", None),
            ])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestClientAuthAndConfigReset(unittest.TestCase):
    """客户端线程安全清理与配置加载错误复位"""

    def test_client_clear_auth_resets_all_fields(self):
        c = PikPakClient(proxy=None)
        c.access_token = "A"
        c.refresh_token = "R"
        c.user_id = "U"
        c.captcha_token = "C"
        c.clear_auth()
        self.assertIsNone(c.access_token)
        self.assertIsNone(c.refresh_token)
        self.assertIsNone(c.user_id)
        self.assertIsNone(c.captcha_token)

    def test_config_load_resets_previous_load_error(self):
        import shutil
        import tempfile
        from pikpak import config as cfg_mod
        tmp = tempfile.mkdtemp(prefix="pp_cfg_")
        bad_path = os.path.join(tmp, "cfg.json")
        orig_path = cfg_mod.config_path
        cfg_mod.config_path = lambda: bad_path
        try:
            with open(bad_path, "w", encoding="utf-8") as fh:
                fh.write("{bad json")
            cfg_mod.load_config()
            self.assertIsNotNone(cfg_mod.load_error)
            with open(bad_path, "w", encoding="utf-8") as fh:
                fh.write('{"proxy": "http://127.0.0.1:7897"}')
            loaded = cfg_mod.load_config()
            self.assertIsNone(cfg_mod.load_error, "正常加载后应复位上次的 load_error")
            self.assertEqual(loaded["proxy"], "http://127.0.0.1:7897")
        finally:
            cfg_mod.config_path = orig_path
            cfg_mod.load_error = None
            shutil.rmtree(tmp, ignore_errors=True)


class TestIpPinningTls(unittest.TestCase):
    """M2：固定 IP 不再破坏 TLS 证书校验"""

    def test_url_for_keeps_real_host(self):
        from pikpak.download import Downloader
        d = Downloader("https://dl-a.mypikpak.com/x?sign=A", "z")
        self.assertEqual(d._url_for("1.2.3.4"), d.url)

    def test_headers_no_manual_host(self):
        from pikpak.download import Downloader
        d = Downloader("https://dl-a.mypikpak.com/x", "z")
        self.assertNotIn("Host", d._headers("1.2.3.4"))

    def test_opener_pins_only_for_direct_https(self):
        from pikpak.download import Downloader
        d = Downloader("https://dl-a.mypikpak.com/x", "z")

        def has_pinned(op):
            return any(type(h).__name__ == "_PinnedHTTPSHandler"
                       for h in op.handlers)

        self.assertTrue(has_pinned(d._opener(None, "1.2.3.4")))       # 直连+https
        self.assertFalse(has_pinned(d._opener(None, None)))           # 不固定
        self.assertFalse(has_pinned(d._opener("http://127.0.0.1:7897", "1.2.3.4")))  # 走代理
        d2 = Downloader("http://dl-a.mypikpak.com/x", "z")
        self.assertFalse(has_pinned(d2._opener(None, "1.2.3.4")))     # 非 https


class TestSecretRedaction(unittest.TestCase):
    """L2：错误响应体防御性脱敏，但不破坏错误提示"""

    def test_redacts_token_fields(self):
        from pikpak.client import _redact_secrets
        raw = '{"access_token":"AAA","refresh_token":"BBB","error":"x"}'
        out = _redact_secrets(raw)
        self.assertNotIn("AAA", out)
        self.assertNotIn("BBB", out)
        self.assertIn("***", out)
        self.assertIn('"error":"x"', out)         # 非敏感字段保留

    def test_preserves_error_codes_for_hints(self):
        from pikpak.client import _redact_secrets
        raw = '{"error":"invalid_grant","error_code":4126}'
        self.assertEqual(_redact_secrets(raw), raw)   # 无 token 字段，原样保留


if __name__ == "__main__":
    # 注意：必须位于文件末尾 —— 此前放在文件中部时，其后定义的 12 个测试类
    # 在直接运行（python tests/test_platform.py）时会被静默跳过
    unittest.main(verbosity=2)
