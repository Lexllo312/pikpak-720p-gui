# -*- coding: utf-8 -*-
"""核心逻辑单元测试（标准库 unittest，无第三方依赖）。

运行：python -m unittest discover -s tests -v
或：  python tests/test_core.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pikpak.media import (          # noqa: E402
    MediaError,
    format_size,
    media_height,
    media_label,
    parse_quality,
    pick_media,
    summarize_medias,
)
from pikpak.signing import (        # noqa: E402
    android_captcha_sign,
    device_sign,
    md5_chain,
    new_device_id,
    web_captcha_sign,
)

DEV = "0123456789abcdef0123456789abcdef"
TS = "1700000000000"


class TestSigning(unittest.TestCase):
    def test_device_id_shape(self):
        did = new_device_id()
        self.assertEqual(len(did), 32)
        int(did, 16)                       # 必须是合法十六进制

    def test_device_id_unique(self):
        self.assertNotEqual(new_device_id(), new_device_id())

    def test_md5_chain_known_value(self):
        # 单盐、空输入，等价于 md5("" + salt)
        import hashlib
        salt = "abc"
        self.assertEqual(md5_chain("", [salt]),
                         hashlib.md5(b"abc").hexdigest())

    def test_md5_chain_is_order_sensitive(self):
        self.assertNotEqual(md5_chain("x", ["a", "b"]),
                            md5_chain("x", ["b", "a"]))

    def test_web_sign_format(self):
        sign = web_captcha_sign(DEV, TS)
        self.assertTrue(sign.startswith("1."))
        self.assertEqual(len(sign), 34)     # "1." + 32 位 md5

    def test_android_sign_format(self):
        sign = android_captcha_sign(DEV, TS)
        self.assertTrue(sign.startswith("1."))
        self.assertEqual(len(sign), 34)

    def test_web_and_android_signs_differ(self):
        self.assertNotEqual(web_captcha_sign(DEV, TS),
                            android_captcha_sign(DEV, TS))

    def test_sign_changes_with_input(self):
        self.assertNotEqual(web_captcha_sign(DEV, TS),
                            web_captcha_sign(DEV, "1700000000001"))
        self.assertNotEqual(web_captcha_sign(DEV, TS),
                            web_captcha_sign("f" * 32, TS))

    def test_sign_is_deterministic(self):
        self.assertEqual(web_captcha_sign(DEV, TS), web_captcha_sign(DEV, TS))

    def test_device_sign_format(self):
        ds = device_sign(DEV, "com.pikcloud.pikpak")
        self.assertTrue(ds.startswith("div101."))
        self.assertEqual(len(ds), len("div101.") + 32 + 32)


class TestMediaHeight(unittest.TestCase):
    def test_normal(self):
        self.assertEqual(media_height({"video": {"height": 720}}), 720)

    def test_missing_video(self):
        self.assertEqual(media_height({}), 0)
        self.assertEqual(media_height({"video": None}), 0)

    def test_bad_value(self):
        self.assertEqual(media_height({"video": {"height": "abc"}}), 0)
        self.assertEqual(media_height({"video": {"height": None}}), 0)

    def test_string_number(self):
        self.assertEqual(media_height({"video": {"height": "1080"}}), 1080)


class TestMediaLabel(unittest.TestCase):
    def test_prefers_resolution_name(self):
        self.assertEqual(media_label({"resolution_name": "720p"}, 0), "720p")

    def test_falls_back_to_height(self):
        self.assertEqual(media_label({"video": {"height": 480}}, 0), "480p")

    def test_origin_marker(self):
        self.assertEqual(media_label({"is_origin": True}, 0), "原始")

    def test_last_resort_index(self):
        self.assertEqual(media_label({}, 3), "档位3")


class TestParseQuality(unittest.TestCase):
    def test_height_forms(self):
        for text in ("720", "720p", "720P", "  720p ", "720p60"):
            self.assertEqual(parse_quality(text), ("height", 720), text)

    def test_best_forms(self):
        for text in ("", "best", "auto", "BEST", None):
            self.assertEqual(parse_quality(text), ("best", 0), str(text))

    def test_origin_forms(self):
        for text in ("origin", "raw", "原画", "原始"):
            self.assertEqual(parse_quality(text), ("origin", 0), text)

    def test_invalid(self):
        with self.assertRaises(MediaError):
            parse_quality("超清")


def _mk(index, height, name, origin=False, url="u", visible=True, priority=None):
    return {"index": index, "label": name or (f"{height}p" if height else "原始"),
            "height": height, "is_origin": origin, "is_default": False,
            "is_visible": visible, "priority": priority, "size": None,
            "url": url, "expire": "", "video": {"height": height}}


class TestPickMedia(unittest.TestCase):
    def setUp(self):
        self.medias = [
            _mk(0, 2160, "原始", origin=True),
            _mk(1, 1080, "1080p"),
            _mk(2, 720, "720p"),
            _mk(3, 480, "480p"),
        ]

    def test_exact_720(self):
        self.assertEqual(pick_media(self.medias, "720")["height"], 720)

    def test_exact_1080(self):
        self.assertEqual(pick_media(self.medias, "1080p")["height"], 1080)

    def test_best_picks_highest(self):
        self.assertEqual(pick_media(self.medias, "best")["height"], 2160)

    def test_origin(self):
        self.assertTrue(pick_media(self.medias, "origin")["is_origin"])

    def test_downgrade_to_lower(self):
        """没有 720p 时，退到不超过目标的最大档（480p），而不是原始档"""
        medias = [_mk(0, 2160, "原始", origin=True), _mk(1, 1080, "1080p"),
                  _mk(2, 480, "480p")]
        picked = pick_media(medias, "720")
        self.assertEqual(picked["height"], 480)

    def test_upgrade_when_only_higher_available(self):
        """只有更高档时不该静默返回原始档，而是返回最小可用档"""
        medias = [_mk(0, 2160, "原始", origin=True), _mk(1, 1080, "1080p")]
        picked = pick_media(medias, "720")
        self.assertEqual(picked["height"], 1080)

    def test_skips_entries_without_url(self):
        medias = [_mk(0, 720, "720p", url=""), _mk(1, 480, "480p", url="ok")]
        picked = pick_media(medias, "720")
        self.assertEqual(picked["url"], "ok")

    def test_empty_raises(self):
        with self.assertRaises(MediaError):
            pick_media([], "720")

    def test_no_playable_raises(self):
        medias = [_mk(0, 720, "720p", url="")]
        with self.assertRaises(MediaError):
            pick_media(medias, "720")

    def test_never_returns_origin_for_height_request(self):
        """关键约束：请求具体高度时绝不返回原始档"""
        medias = [_mk(0, 2160, "原始", origin=True), _mk(1, 480, "480p")]
        for q in ("720", "1080"):
            self.assertFalse(pick_media(medias, q)["is_origin"], q)


class TestSummarize(unittest.TestCase):
    def test_extracts_fields(self):
        info = {"medias": [
            {"resolution_name": "720p", "video": {"height": 720},
             "link": {"url": "http://x", "expire": "2026-09-22T12:00:00Z"},
             "is_origin": False, "is_default": True},
            "not-a-dict",
        ]}
        out = summarize_medias(info)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["label"], "720p")
        self.assertEqual(out[0]["url"], "http://x")
        self.assertTrue(out[0]["is_default"])

    def test_empty(self):
        self.assertEqual(summarize_medias({}), [])
        self.assertEqual(summarize_medias({"medias": None}), [])


class TestFormatSize(unittest.TestCase):
    def test_units(self):
        self.assertEqual(format_size(0), "—")
        self.assertEqual(format_size(None), "—")
        self.assertEqual(format_size("abc"), "—")
        self.assertEqual(format_size(512), "512 B")
        self.assertEqual(format_size(1024), "1.0 KiB")
        self.assertEqual(format_size(1048576), "1.0 MiB")
        self.assertEqual(format_size(1073741824), "1.0 GiB")


class TestSummarizeRobustness(unittest.TestCase):
    """L3：summarize_medias 对非 dict 入参的防御"""
    def test_non_dict_returns_empty(self):
        for bad in (None, [], "x", 123, 3.14):
            self.assertEqual(summarize_medias(bad), [], repr(bad))


class TestPickMediaTieBreaks(unittest.TestCase):
    """L4：同分辨率多档与 best 平局的选择行为"""
    def test_same_resolution_prefers_default(self):
        medias = [_mk(0, 720, "720p"), _mk(1, 720, "720p")]
        medias[1]["is_default"] = True
        self.assertEqual(pick_media(medias, "720")["index"], 1)

    def test_same_resolution_no_default_keeps_first(self):
        medias = [_mk(0, 720, "720p"), _mk(1, 720, "720p")]
        self.assertEqual(pick_media(medias, "720")["index"], 0)

    def test_best_tiebreak_prefers_non_origin(self):
        # 同为 1080 高度：一个原始、一个转码 -> best 应选转码（更省空间）
        medias = [_mk(0, 1080, "原始", origin=True), _mk(1, 1080, "1080p")]
        picked = pick_media(medias, "best")
        self.assertFalse(picked["is_origin"])
        self.assertEqual(picked["index"], 1)

    def test_best_still_picks_unique_highest(self):
        # 高度不同时仍取最高（即使那是原始档）
        medias = [_mk(0, 2160, "原始", origin=True), _mk(1, 1080, "1080p")]
        self.assertEqual(pick_media(medias, "best")["height"], 2160)


class TestLoggingUtil(unittest.TestCase):
    """持久化脱敏运行日志：脱敏、落盘与按体积轮转"""

    def test_sanitize_redacts_tokens_and_passwords(self):
        from pikpak.logging_util import sanitize_log_text
        raw = ('Bearer eyJhbGci.123.xyz {"access_token":"AAA","refresh_token":"BBB"} '
               'password=mysecret\nnextline')
        out = sanitize_log_text(raw)
        for secret in ("eyJhbGci.123.xyz", "AAA", "BBB", "mysecret"):
            self.assertNotIn(secret, out, secret)
        self.assertNotIn("\n", out)
        self.assertIn("***", out)

    def test_append_and_rotate(self):
        import shutil
        import tempfile
        from pikpak.logging_util import append_log
        tmp = tempfile.mkdtemp(prefix="pp_log_")
        try:
            log_file = os.path.join(tmp, "app.log")
            append_log(log_file, "first entry Bearer TOK123", level="ok", max_bytes=80)
            self.assertTrue(os.path.exists(log_file))
            with open(log_file, encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("[OK]", content)
            self.assertNotIn("TOK123", content)
            # 再写入超限后触发轮转
            append_log(log_file, "second entry " + "x" * 100, level="warn", max_bytes=80)
            append_log(log_file, "third entry", level="err", max_bytes=80)
            self.assertTrue(os.path.exists(log_file + ".1"), "超限后应轮转生成 .1 备份")
            # 空串路径静默跳过
            append_log("", "ignored")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestExpiredLinkDetection(unittest.TestCase):
    """纯函数验证：不启 Tk 窗口也能校验过期链接特征"""

    def test_detects_expired_status_markers(self):
        from pikpak.ui_download import _looks_like_expired_link
        for msg in (
            "HTTP 403 Forbidden",
            "HTTP Error 403: Forbidden",
            "HTTP Error 410: Gone",
            "HTTP 401 Unauthorized",
            "链接已过期",
        ):
            self.assertTrue(_looks_like_expired_link(msg), msg)
        for msg in (
            "ConnectionResetError: [WinError 10054]",
            "URLError: timed out",
            "HTTP 503 Service Unavailable",
        ):
            self.assertFalse(_looks_like_expired_link(msg), msg)


if __name__ == "__main__":
    unittest.main(verbosity=2)