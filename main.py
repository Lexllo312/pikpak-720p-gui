#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PikPak 720p 下载器 —— 程序入口（PySide6 图形界面）。

用法：
    python main.py            启动 PySide6 图形界面
    python main.py --selftest 仅做导入与签名自检，不打开窗口（供 CI / 冒烟测试用）
    python main.py --proxy http://127.0.0.1:7897
"""

import argparse
import sys


def _ensure_utf8_output():
    """把 stdout/stderr 切到 UTF-8，避免 Windows 控制台/重定向下崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def build_parser():
    parser = argparse.ArgumentParser(
        description="PikPak 720p 下载器（PySide6 图形界面）"
    )
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="只做模块导入、引擎探测与签名自检，不启动界面",
    )
    parser.add_argument(
        "--proxy",
        help="启动时使用的代理，如 http://127.0.0.1:7897 或 socks5://127.0.0.1:7897",
    )
    return parser


def selftest() -> int:
    """导入自检：验证各核心模块可加载、签名算法与引擎探测可运行。"""
    from pikpak import __version__
    from pikpak.client import PikPakClient
    from pikpak.engines import detect_engines
    from pikpak.media import parse_quality, pick_media, summarize_medias
    from pikpak.queue_manager import QueueManager
    from pikpak.signing import android_captcha_sign, web_captcha_sign

    print(f"pikpak 包版本：{__version__}")
    dev, ts = "0123456789abcdef0123456789abcdef", "1700000000000"
    ws, as_ = web_captcha_sign(dev, ts), android_captcha_sign(dev, ts)
    assert ws.startswith("1.") and len(ws) == 34, ws
    assert as_.startswith("1.") and len(as_) == 34, as_
    print(f"web 签名     ：{ws[:18]}…")
    print(f"android 签名 ：{as_[:18]}…")

    assert parse_quality("720") == ("height", 720)
    assert parse_quality("720p") == ("height", 720)
    assert parse_quality("best") == ("best", 0)
    assert parse_quality("origin") == ("origin", 0)
    print("清晰度解析   ：OK")

    demo = {
        "medias": [
            {
                "resolution_name": "原始",
                "video": {"height": 2160},
                "link": {"url": "u0"},
                "is_origin": True,
            },
            {"resolution_name": "1080p", "video": {"height": 1080}, "link": {"url": "u1"}},
            {"resolution_name": "720p", "video": {"height": 720}, "link": {"url": "u2"}},
        ]
    }
    medias = summarize_medias(demo)
    picked = pick_media(medias, "720")
    assert picked["height"] == 720, picked
    print(f"选档（720p） ：{picked['label']}")

    with PikPakClient(proxy=None) as client:
        print(f"客户端       ：{type(client).__name__}（httpx 直连）")

    engines = detect_engines(probe_version=False)
    print(
        "外部引擎     ："
        f"aria2c={'已检测' if engines['aria2c'].available else '未安装'} / "
        f"ffmpeg={'已检测' if engines['ffmpeg'].available else '未安装'}"
    )
    assert QueueManager is not None
    print("自检通过 ✅")
    return 0


def main(argv=None) -> int:
    _ensure_utf8_output()
    args = build_parser().parse_args(argv)
    if args.selftest:
        return selftest()

    from pikpak.qt_ui import run_app

    return run_app(proxy=args.proxy)


if __name__ == "__main__":
    sys.exit(main())
