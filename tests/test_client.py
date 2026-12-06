# -*- coding: utf-8 -*-
"""Stage 1 单元测试：PikPakClient（httpx + tenacity）、三端平台探测、
CACHE/FETCH、list_files/resolve_path、keyring 凭据存储与 v1.0 自动迁移、
config 扩展与 logging_util 脱敏 Filter。
"""

import json
import logging
import os
import shutil
import tempfile
import unittest
from unittest import mock

import httpx
from keyring.errors import KeyringError, PasswordDeleteError

from pikpak import config as cfg_mod
from pikpak import constants as C
from pikpak import credentials as cred_mod
from pikpak.client import ApiError, PikPakClient, _redact_secrets
from pikpak.logging_util import SecretRedactingFilter, append_log, sanitize_log_text
from pikpak.media import MediaError, available_summary, pick_media


class _FakeKeyring:
    """内存版 keyring 替身，避免单测读写宿主机系统凭据管理器。"""

    def __init__(self, *, broken: bool = False):
        self.store: dict[tuple[str, str], str] = {}
        self.broken = broken

    def get_password(self, service: str, account: str) -> str | None:
        if self.broken:
            raise KeyringError("simulated no keyring backend")
        return self.store.get((service, account))

    def set_password(self, service: str, account: str, password: str) -> None:
        if self.broken:
            raise KeyringError("simulated no keyring backend")
        self.store[(service, account)] = password

    def delete_password(self, service: str, account: str) -> None:
        if self.broken:
            raise KeyringError("simulated no keyring backend")
        key = (service, account)
        if key not in self.store:
            raise PasswordDeleteError("not found")
        del self.store[key]


class TestPlatformCredentials(unittest.TestCase):
    def test_all_platforms_present(self):
        for mode in ("web", "android", "pc"):
            self.assertIn(mode, C.PLATFORM_CREDENTIALS, mode)

    def test_client_ids_are_distinct(self):
        ids = [C.PLATFORM_CREDENTIALS[m]["client_id"] for m in ("web", "android", "pc")]
        self.assertEqual(len(set(ids)), 3)

    def test_web_has_no_client_secret(self):
        """红线：Web 端严禁携带 client_secret"""
        self.assertFalse(C.PLATFORM_CREDENTIALS["web"]["client_secret"])
        body = PikPakClient._refresh_body("web", "R")
        self.assertNotIn("client_secret", body)

    def test_android_and_pc_carry_secret(self):
        for mode in ("android", "pc"):
            body = PikPakClient._refresh_body(mode, "R")
            self.assertTrue(body.get("client_secret"), mode)
            self.assertEqual(body["grant_type"], "refresh_token")

    def test_unknown_mode_falls_back_to_web(self):
        body = PikPakClient._refresh_body("unknown", "R")
        self.assertEqual(body["client_id"], C.PLATFORM_CREDENTIALS["web"]["client_id"])
        self.assertNotIn("client_secret", body)


class _FakeClient(PikPakClient):
    """替换 _request 模拟三端平台探测行为。"""

    def __init__(self, fail_modes, **kw):
        super().__init__(proxy=None, retries=1, **kw)
        self.fail_modes = set(fail_modes)
        self.calls = []

    def _request(
        self, method, url, *, body=None, params=None, auth=True, form=False, retries=None
    ):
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
        return {
            "access_token": "A-" + str(mode),
            "refresh_token": "R-" + str(mode),
            "sub": "10001",
        }


class TestRefreshAutoPlatform(unittest.TestCase):
    def test_probes_web_then_android(self):
        c = _FakeClient(fail_modes={"web"})
        c.mode = "web"
        c.refresh_token = "R0"
        self.assertEqual(c.refresh_auto_platform(), "android")
        self.assertEqual(c.calls, ["web", "android"])
        self.assertEqual(c.access_token, "A-android")
        self.assertEqual(c.mode, "android")

    def test_probes_up_to_pc(self):
        c = _FakeClient(fail_modes={"web", "android"})
        c.mode = "web"
        c.refresh_token = "R0"
        self.assertEqual(c.refresh_auto_platform(), "pc")
        self.assertEqual(c.calls, ["web", "android", "pc"])

    def test_all_fail_gives_actionable_message(self):
        c = _FakeClient(fail_modes={"web", "android", "pc"})
        c.mode = "web"
        c.refresh_token = "R0"
        with self.assertRaises(ApiError) as ctx:
            c.refresh_auto_platform()
        msg = str(ctx.exception)
        for kw in ("web", "android", "pc", "重新登录", "一次"):
            self.assertIn(kw, msg)

    def test_network_error_aborts_immediately(self):
        class NetFail(_FakeClient):
            def _request(self, *a, **k):
                self.calls.append("net")
                raise ApiError("网络错误：连接被重置")

        c = NetFail(fail_modes=set())
        c.refresh_token = "R0"
        with self.assertRaises(ApiError):
            c.refresh_auto_platform()
        self.assertEqual(c.calls, ["net"])


class TestFileInfoAndListing(unittest.TestCase):
    class _Recorder(PikPakClient):
        def __init__(self):
            super().__init__(proxy=None, retries=1)
            self.seen = []

        def with_captcha(self, action, fn, *a, **k):
            return fn(*a, **k)

        def _request(
            self, method, url, *, body=None, params=None, auth=True, form=False, retries=None
        ):
            self.seen.append(dict(params or {}))
            usage = (params or {}).get("usage")
            if usage == "CACHE":
                return {
                    "medias": [
                        {
                            "resolution_name": "720p",
                            "video": {"height": 720},
                            "link": {"url": "https://dl-a.mypikpak.com/720"},
                        }
                    ]
                }
            return {"web_content_link": "https://dl-a.mypikpak.com/original"}

    def test_file_info_default_uses_cache(self):
        c = self._Recorder()
        resp = c.file_info("fid")
        self.assertEqual(c.seen[-1]["usage"], "CACHE")
        self.assertEqual(len(resp["medias"]), 1)

    def test_file_info_with_origin_merges_cache_and_fetch(self):
        c = self._Recorder()
        info = c.file_info_with_origin("fid")
        fi = info.get("file_info") or info
        self.assertEqual(len(fi["medias"]), 1)
        self.assertEqual(fi["web_content_link"], "https://dl-a.mypikpak.com/original")
        self.assertEqual([p["usage"] for p in c.seen], ["CACHE", "FETCH"])

    def test_file_info_with_origin_survives_fetch_failure(self):
        class HalfFail(self._Recorder):
            def _request(
                self, method, url, *, body=None, params=None, auth=True, form=False, retries=None
            ):
                if (params or {}).get("usage") == "FETCH":
                    raise ApiError("网络错误：模拟失败")
                return super()._request(
                    method, url, body=body, params=params, auth=auth, form=form, retries=retries
                )

        c = HalfFail()
        info = c.file_info_with_origin("fid")
        fi = info.get("file_info") or info
        self.assertEqual(len(fi["medias"]), 1)

    def test_list_files_missing_files_field_raises(self):
        for bad in ({}, {"kind": "drive#fileList"}, {"files": None}):
            def handler(_req, payload=bad):
                return httpx.Response(200, json=payload)

            with PikPakClient(retries=1, transport=httpx.MockTransport(handler)) as c:
                c.with_captcha = lambda action, fn, *a, **k: fn(*a, **k)
                with self.assertRaises(ApiError) as ctx:
                    c.list_files("")
                self.assertIn("files 字段", str(ctx.exception))

    def test_list_files_paginates_and_empty_is_valid(self):
        pages = [
            {"files": [{"id": "1", "name": "a.mp4"}], "next_page_token": "p2"},
            {"files": [{"id": "2", "name": "b.mp4"}], "next_page_token": ""},
        ]
        idx = [0]

        def handler(_req):
            resp = pages[idx[0]]
            idx[0] += 1
            return httpx.Response(200, json=resp)

        with PikPakClient(retries=1, transport=httpx.MockTransport(handler)) as c:
            c.with_captcha = lambda action, fn, *a, **k: fn(*a, **k)
            items = c.list_files("")
        self.assertEqual([x["id"] for x in items], ["1", "2"])

    def test_resolve_path_distinguishes_api_error_from_missing(self):
        def fail_handler(_req):
            raise httpx.ConnectError("connection reset")

        with PikPakClient(retries=1, transport=httpx.MockTransport(fail_handler)) as c:
            c.with_captcha = lambda action, fn, *a, **k: fn(*a, **k)
            with self.assertRaises(ApiError) as ctx:
                c.resolve_path("/Movies")
            self.assertIn("无法读取目录内容", str(ctx.exception))
            self.assertNotIn("路径不存在", str(ctx.exception))


class TestHttpxAndTenacity(unittest.TestCase):
    def test_retries_on_503_and_connect_error_then_succeeds(self):
        attempts = [0]

        def handler(_req):
            attempts[0] += 1
            if attempts[0] == 1:
                raise httpx.ConnectError("handshake reset")
            if attempts[0] == 2:
                return httpx.Response(503, text="Service Unavailable")
            return httpx.Response(200, json={"ok": True})

        with mock.patch("time.sleep", return_value=None):
            with PikPakClient(retries=4, transport=httpx.MockTransport(handler)) as c:
                res = c._request("GET", "https://api-drive.mypikpak.com/ping", auth=False)
        self.assertEqual(res, {"ok": True})
        self.assertEqual(attempts[0], 3)

    def test_non_retryable_400_fails_immediately(self):
        attempts = [0]

        def handler(_req):
            attempts[0] += 1
            return httpx.Response(400, json={"error": "bad_request", "access_token": "SECRET123"})

        with PikPakClient(retries=4, transport=httpx.MockTransport(handler)) as c:
            with self.assertRaises(ApiError) as ctx:
                c._request("GET", "https://api-drive.mypikpak.com/bad", auth=False)
        self.assertEqual(attempts[0], 1)
        self.assertNotIn("SECRET123", str(ctx.exception))
        self.assertIn("***", str(ctx.exception))

    def test_401_triggers_refresh_and_single_replay(self):
        calls = []

        def handler(req: httpx.Request):
            calls.append((req.url.path, req.headers.get("Authorization")))
            if req.url.path == "/v1/auth/token":
                return httpx.Response(
                    200,
                    json={
                        "access_token": "NEW_ACCESS",
                        "refresh_token": "NEW_REFRESH",
                        "sub": "u1",
                    },
                )
            if req.headers.get("Authorization") == "Bearer OLD_ACCESS":
                return httpx.Response(401, json={"error": "unauthenticated", "error_code": 16})
            return httpx.Response(200, json={"files": []})

        tmp = tempfile.mkdtemp(prefix="pp_401_")
        try:
            tok_file = os.path.join(tmp, "tok.json")
            with PikPakClient(retries=2, transport=httpx.MockTransport(handler)) as c:
                c.access_token = "OLD_ACCESS"
                c.refresh_token = "OLD_REFRESH"
                c._token_path = tok_file
                res = c._request("GET", "https://api-drive.mypikpak.com/drive/v1/files")
                self.assertEqual(res, {"files": []})
                self.assertEqual(c.access_token, "NEW_ACCESS")
                self.assertEqual(c.refresh_token, "NEW_REFRESH")
                self.assertTrue(os.path.exists(tok_file), "刷新后应立即保存轮换后的 token")
            self.assertEqual(
                calls,
                [
                    ("/drive/v1/files", "Bearer OLD_ACCESS"),
                    ("/v1/auth/token", None),
                    ("/drive/v1/files", "Bearer NEW_ACCESS"),
                ],
            )
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_socks5_proxy_supported(self):
        with PikPakClient(proxy="socks5://127.0.0.1:7897") as c:
            self.assertEqual(c.proxy, "socks5://127.0.0.1:7897")
            c.set_proxy("http://127.0.0.1:7897")
            self.assertEqual(c.proxy, "http://127.0.0.1:7897")
            c.set_proxy("")
            self.assertIsNone(c.proxy)

    def test_clear_auth_resets_all_fields(self):
        with PikPakClient() as c:
            c.access_token = "A"
            c.refresh_token = "R"
            c.user_id = "U"
            c.captcha_token = "C"
            c.clear_auth()
            self.assertIsNone(c.access_token)
            self.assertIsNone(c.refresh_token)
            self.assertIsNone(c.user_id)
            self.assertIsNone(c.captcha_token)

    def test_redact_secrets_preserves_error_codes(self):
        raw = '{"access_token":"AAA","refresh_token":"BBB","error_code":4126}'
        out = _redact_secrets(raw)
        self.assertNotIn("AAA", out)
        self.assertNotIn("BBB", out)
        self.assertIn("4126", out)

    def test_close_is_nonblocking_while_lock_held_and_aborts_backoff(self):
        """回归：后台请求持 _lock 且处于 tenacity 退避时，主线程 close() 必须瞬时返回且唤醒退出。"""
        import threading
        import time

        entered = threading.Event()
        errors = []

        def slow_fail_handler(_req):
            entered.set()
            raise httpx.ConnectError("simulated stall")

        c = PikPakClient(retries=5, transport=httpx.MockTransport(slow_fail_handler))

        def bg():
            try:
                c.with_captcha("GET:/drive/v1/files", lambda: {})
            except ApiError as exc:
                errors.append(str(exc))

        t = threading.Thread(target=bg, daemon=True)
        t.start()
        self.assertTrue(entered.wait(timeout=2.0))
        # 等进入 tenacity 退避休眠且仍持有 c._lock
        time.sleep(0.05)

        t0 = time.monotonic()
        c.close()
        close_elapsed = time.monotonic() - t0
        self.assertLess(close_elapsed, 0.3, "close() 绝不可在 _lock 上阻塞主线程")

        t.join(timeout=1.0)
        self.assertFalse(t.is_alive(), "close() 应立即唤醒并中止 tenacity 退避重试")
        self.assertTrue(errors)


class TestCredentialsAndMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pp_cred_")
        self.fake_default = os.path.join(self.tmp, "home", ".pikpak", ".pikpak_token.json")
        self.fake_legacy = os.path.join(self.tmp, "repo", ".pikpak_token.json")
        self.kr = _FakeKeyring()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_keyring_save_load_delete_roundtrip(self):
        payload = {
            "device_id": "d1",
            "mode": "web",
            "access_token": "ACC_1",
            "refresh_token": "REF_1",
            "user_id": "u1",
        }
        with (
            mock.patch.object(cred_mod, "default_token_path", lambda: self.fake_default),
            mock.patch.object(cred_mod, "legacy_token_path", lambda: self.fake_legacy),
        ):
            loc = cred_mod.save_credentials(payload, kr=self.kr)
            self.assertTrue(loc.startswith("keyring:"))
            self.assertTrue(cred_mod.has_saved_credentials(kr=self.kr))
            self.assertFalse(os.path.exists(self.fake_default))

            loaded = cred_mod.load_credentials(kr=self.kr)
            self.assertEqual(loaded["refresh_token"], "REF_1")

            desc = cred_mod.storage_description(kr=self.kr)
            self.assertIn("keyring", desc)
            self.assertNotIn("REF_1", desc)

            self.assertTrue(cred_mod.delete_credentials(kr=self.kr))
            self.assertFalse(cred_mod.has_saved_credentials(kr=self.kr))

    def test_migrates_v1_dpapi_or_default_file_into_keyring(self):
        payload = {
            "device_id": "d_old",
            "mode": "android",
            "access_token": "OLD_A",
            "refresh_token": "OLD_R",
            "user_id": "u_old",
        }
        cred_mod.write_token_file(payload, self.fake_default)
        self.assertTrue(os.path.exists(self.fake_default))

        with (
            mock.patch.object(cred_mod, "default_token_path", lambda: self.fake_default),
            mock.patch.object(cred_mod, "legacy_token_path", lambda: self.fake_legacy),
        ):
            self.assertTrue(cred_mod.has_saved_credentials(kr=self.kr))
            loaded = cred_mod.load_credentials(kr=self.kr)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["refresh_token"], "OLD_R")
            # 迁移到 keyring 后应删除旧磁盘文件，并在 keyring 中可读
            self.assertFalse(os.path.exists(self.fake_default))
            self.assertIsNotNone(cred_mod._keyring_get(kr=self.kr))

    def test_migrates_legacy_plaintext_root_file_into_keyring(self):
        os.makedirs(os.path.dirname(self.fake_legacy), exist_ok=True)
        with open(self.fake_legacy, "w", encoding="utf-8") as fh:
            json.dump({"refresh_token": "PLAIN_R", "mode": "web", "user_id": "u2"}, fh)

        with (
            mock.patch.object(cred_mod, "default_token_path", lambda: self.fake_default),
            mock.patch.object(cred_mod, "legacy_token_path", lambda: self.fake_legacy),
        ):
            loaded = cred_mod.load_credentials(kr=self.kr)
            self.assertEqual(loaded["refresh_token"], "PLAIN_R")
            self.assertFalse(os.path.exists(self.fake_legacy))
            self.assertEqual(cred_mod._keyring_get(kr=self.kr)["refresh_token"], "PLAIN_R")

    def test_fallback_to_file_when_keyring_unavailable(self):
        broken_kr = _FakeKeyring(broken=True)
        payload = {"refresh_token": "FB_R", "mode": "web", "user_id": "u3"}
        with (
            mock.patch.object(cred_mod, "default_token_path", lambda: self.fake_default),
            mock.patch.object(cred_mod, "legacy_token_path", lambda: self.fake_legacy),
        ):
            loc = cred_mod.save_credentials(payload, kr=broken_kr)
            self.assertEqual(loc, self.fake_default)
            self.assertTrue(os.path.exists(self.fake_default))
            loaded = cred_mod.load_credentials(kr=broken_kr)
            self.assertEqual(loaded["refresh_token"], "FB_R")

    def test_non_keyring_exception_like_pywintypes_error_falls_back_safely(self):
        class _PyWinError(Exception):
            pass

        class _WinDeniedKeyring:
            def get_password(self, *_a):
                raise _PyWinError(5, "CredRead", "Access Denied")

            def set_password(self, *_a):
                raise _PyWinError(5, "CredWrite", "Access Denied")

            def delete_password(self, *_a):
                raise _PyWinError(5, "CredDelete", "Access Denied")

        kr = _WinDeniedKeyring()
        with (
            mock.patch.object(cred_mod, "default_token_path", lambda: self.fake_default),
            mock.patch.object(cred_mod, "legacy_token_path", lambda: self.fake_legacy),
        ):
            self.assertFalse(cred_mod.has_saved_credentials(kr=kr))
            self.assertIn("keyring", cred_mod.storage_description(kr=kr))
            loc = cred_mod.save_credentials({"refresh_token": "W_R"}, kr=kr)
            self.assertEqual(loc, self.fake_default)
            self.assertEqual(cred_mod.load_credentials(kr=kr)["refresh_token"], "W_R")

    def test_custom_explicit_path_does_not_touch_keyring(self):
        custom = os.path.join(self.tmp, "custom_tok.json")
        with (
            mock.patch.object(cred_mod, "default_token_path", lambda: self.fake_default),
            mock.patch.object(cred_mod, "legacy_token_path", lambda: self.fake_legacy),
        ):
            with PikPakClient() as c:
                c.access_token = "CA"
                c.refresh_token = "CR"
                c.user_id = "CU"
                saved = c.save_token(custom)
                self.assertEqual(saved, custom)
            self.assertEqual(self.kr.store, {})
            with PikPakClient() as c2:
                self.assertTrue(c2.load_token(custom))
                self.assertEqual(c2.refresh_token, "CR")
                self.assertEqual(c2.user_id, "CU")


class TestConfigAndLogging(unittest.TestCase):
    def test_config_supports_v2_engine_fields_and_resets_error(self):
        tmp = tempfile.mkdtemp(prefix="pp_cfg2_")
        cfg_file = os.path.join(tmp, ".pikpak_config.json")
        orig = cfg_mod.config_path
        cfg_mod.config_path = lambda: cfg_file
        try:
            with open(cfg_file, "w", encoding="utf-8") as fh:
                fh.write("{corrupt")
            cfg_mod.load_config()
            self.assertIsNotNone(cfg_mod.load_error)

            cfg_mod.save_config(
                {
                    "proxy": "socks5://127.0.0.1:7897",
                    "aria2c_path": "C:/tools/aria2c.exe",
                    "ffmpeg_path": "D:/tools/ffmpeg.exe",
                    "engine": "aria2c",
                }
            )
            loaded = cfg_mod.load_config()
            self.assertIsNone(cfg_mod.load_error)
            self.assertEqual(loaded["proxy"], "socks5://127.0.0.1:7897")
            self.assertEqual(loaded["aria2c_path"], "C:/tools/aria2c.exe")
            self.assertEqual(loaded["ffmpeg_path"], "D:/tools/ffmpeg.exe")
            self.assertEqual(loaded["engine"], "aria2c")

            # 非法 engine 自动复位为 auto
            with open(cfg_file, "w", encoding="utf-8") as fh:
                json.dump({"engine": "invalid_engine"}, fh)
            self.assertEqual(cfg_mod.load_config()["engine"], "auto")
        finally:
            cfg_mod.config_path = orig
            cfg_mod.load_error = None
            shutil.rmtree(tmp, ignore_errors=True)

    def test_secret_redacting_filter_with_stdlib_logger(self):
        rec = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="auth=%s token=%s",
            args=("Bearer MY_JWT_TOKEN", "refresh_token=SUPER_SECRET"),
            exc_info=None,
        )
        flt = SecretRedactingFilter()
        self.assertTrue(flt.filter(rec))
        self.assertNotIn("MY_JWT_TOKEN", rec.msg)
        self.assertNotIn("SUPER_SECRET", rec.msg)
        self.assertIn("***", rec.msg)
        self.assertEqual(rec.args, ())

    def test_media_fallback_invariant_preserved(self):
        medias = [
            {
                "index": 0,
                "label": "1080P",
                "height": 1080,
                "is_origin": True,
                "is_default": False,
                "is_visible": True,
                "priority": None,
                "size": None,
                "url": "https://dl/origin",
                "expire": "",
                "video": {"height": 1080},
            }
        ]
        with self.assertRaises(MediaError) as ctx:
            pick_media(medias, "720")
        self.assertIn("可用档位", str(ctx.exception))
        self.assertIn("1080", available_summary(medias))
        self.assertNotIn("SECRET", sanitize_log_text("password=SECRET"))

    def test_rotating_file_handler_creates_backup(self):
        tmp = tempfile.mkdtemp(prefix="pp_rot_")
        try:
            p = os.path.join(tmp, "app.log")
            append_log(p, "msg1 " + "a" * 60, level="info", max_bytes=70)
            append_log(p, "msg2 " + "b" * 60, level="ok", max_bytes=70)
            append_log(p, "msg3", level="warn", max_bytes=70)
            self.assertTrue(os.path.exists(p))
            self.assertTrue(os.path.exists(p + ".1"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
