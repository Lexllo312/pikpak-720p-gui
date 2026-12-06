# -*- coding: utf-8 -*-
"""Stage 3 pytest-qt 界面测试：6 页冒烟、按钮禁用态、空状态与导航、
引擎检测与设置面板、单文件与批量下载交互、>2GiB 信号安全与脱敏日志落盘。

可在 Windows 桌面与 Linux 无头环境（QT_QPA_PLATFORM=offscreen）直接运行。
"""

from __future__ import annotations

import json
import os
import threading
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLineEdit

import pikpak
from pikpak import config as cfg_mod
from pikpak.engines import DownloadDispatcher, EngineInfo
from pikpak.qt_ui import APP_VERSION, MainWindow


class FakeClient:
    """无网络替身客户端。"""

    def __init__(self, proxy=None):
        self.access_token = "fake-token"
        self.refresh_token = "fake-refresh"
        self.user_id = "10001"
        self.mode = "web"
        self.proxy = proxy

    def set_proxy(self, proxy):
        self.proxy = proxy or None

    def clear_auth(self):
        self.access_token = None
        self.refresh_token = None
        self.user_id = None

    def close(self):
        pass

    def captcha_init(self, action, meta=None):
        return {"captcha_token": "ck0." + "x" * 40}

    def list_files(self, parent_id="", limit=200):
        return [
            {"kind": "drive#folder", "id": "f1", "name": "电影"},
            {
                "kind": "drive#file",
                "id": "v1",
                "name": "示例影片.mkv",
                "size": 4294967296,
            },
        ]

    def resolve_path(self, path):
        return "f1" if path.strip("/") else ""

    def file_info(self, file_id, usage="CACHE"):
        return self.file_info_with_origin(file_id)

    def file_info_with_origin(self, file_id):
        return {
            "file_info": {
                "name": "示例影片.mkv",
                "size": 4294967296,
                "web_content_link": "https://dl-a.mypikpak.com/original",
                "medias": [
                    {
                        "resolution_name": "原始",
                        "video": {"height": 2160},
                        "link": {
                            "url": "https://dl-a.mypikpak.com/o",
                            "expire": "2026-12-31T12:00:00Z",
                        },
                        "is_origin": True,
                    },
                    {
                        "resolution_name": "1080p",
                        "video": {"height": 1080},
                        "link": {
                            "url": "https://dl-a.mypikpak.com/1080",
                            "expire": "2026-12-31T12:00:00Z",
                        },
                    },
                    {
                        "resolution_name": "720p",
                        "video": {"height": 720},
                        "link": {
                            "url": "https://dl-a.mypikpak.com/720",
                            "expire": "2026-12-31T12:00:00Z",
                        },
                        "is_default": True,
                    },
                    {
                        "resolution_name": "480p",
                        "video": {"height": 480},
                        "link": {
                            "url": "https://dl-a.mypikpak.com/480",
                            "expire": "2026-12-31T12:00:00Z",
                        },
                    },
                ],
            }
        }

    def login(self, user, pwd):
        self.user_id = "10002"
        self.access_token = "fake-token"
        self.refresh_token = "fake-refresh"
        return self.user_id

    def load_token(self, path=None):
        return True

    def save_token(self, path=None):
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('{"user_id": "%s"}' % self.user_id)
        return path

    def refresh_auto_platform(self):
        return self.mode


class StubDispatcher(DownloadDispatcher):
    """不启动外部子进程、不发真实网络的替身调度器。"""

    def __init__(self, *, has_aria2c=True, has_ffmpeg=True, delay=0.0):
        super().__init__(
            engines={
                "aria2c": EngineInfo(
                    "aria2c",
                    has_aria2c,
                    "/bin/aria2c" if has_aria2c else None,
                    "1.37.0" if has_aria2c else "",
                    "path" if has_aria2c else "missing",
                ),
                "ffmpeg": EngineInfo(
                    "ffmpeg",
                    has_ffmpeg,
                    "/bin/ffmpeg" if has_ffmpeg else None,
                    "7.1" if has_ffmpeg else "",
                    "path" if has_ffmpeg else "missing",
                ),
            }
        )
        self.delay = delay
        self.last_call: dict = {}

    def download(
        self,
        url,
        dest,
        *,
        on_progress=None,
        on_note=None,
        is_cancelled=None,
        **kw,
    ):
        self.last_call = {"url": url, "dest": dest, **kw}
        if on_note:
            on_note("模拟引擎开始下载")
        total = 1048576
        for i in range(1, 5):
            if is_cancelled and is_cancelled():
                raise InterruptedError("下载已取消")
            if self.delay:
                time.sleep(self.delay)
            if on_progress:
                on_progress(total * i // 4, total, 524288.0)
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(b"fake-mp4")
        return dest


@pytest.fixture
def make_window(qtbot, tmp_path, monkeypatch):
    """工厂 fixture：返回隔离配置/日志/弹窗桩的 MainWindow。"""
    cfg_file = str(tmp_path / ".pikpak_config.json")
    monkeypatch.setattr(cfg_mod, "config_path", lambda: cfg_file)
    monkeypatch.setattr("pikpak.qt_ui.main_window.config_path", lambda: cfg_file)

    created = []

    def _factory(
        *,
        client=None,
        dispatcher=None,
        has_aria2c=True,
        has_ffmpeg=True,
        delay=0.0,
        log_path=None,
        cfg=None,
    ):
        cli = client or FakeClient()
        disp = dispatcher or StubDispatcher(
            has_aria2c=has_aria2c, has_ffmpeg=has_ffmpeg, delay=delay
        )
        tok_path = str(tmp_path / "custom_token.json")
        base_cfg = {
            "proxy": "",
            "token_file": tok_path,
            "aria2c_path": "",
            "ffmpeg_path": "",
            "engine": "auto",
        }
        if cfg:
            base_cfg.update(cfg)
        lp = str(tmp_path / "app.log") if log_path is None else log_path
        win = MainWindow(
            client=cli,
            dispatcher=disp,
            auto_load_token=False,
            log_path=lp,
            cfg=base_cfg,
        )
        win._dialogs = []
        win._show_info = lambda title, text: win._dialogs.append(("info", title, text))
        win._show_warning = lambda title, text: win._dialogs.append(("warn", title, text))
        win._show_error = lambda title, text: win._dialogs.append(("err", title, text))
        win._ask_yes_no = lambda title, text: (
            win._dialogs.append(("yesno", title, text)) or True
        )
        win._ask_save_file = lambda title, default: str(tmp_path / (default or "out.mp4"))
        win._ask_directory = lambda title: str(tmp_path / "batch_out")
        qtbot.addWidget(win)
        win.show()
        created.append(win)
        return win

    yield _factory

    for w in created:
        w.close()


# ---------------- 1. 基础结构与 6 页导航 ----------------
def test_window_title_version_and_six_tabs(make_window):
    win = make_window()
    assert "PikPak" in win.windowTitle()
    assert APP_VERSION == pikpak.__version__ == "2.0.0"
    assert win.tabs.count() == 6
    names = [win.tabs.tabText(i) for i in range(6)]
    assert names == ["连接", "文件浏览", "清晰度", "下载", "设置", "登录指南"]

    for i in range(6):
        win.tabs.setCurrentIndex(i)
        assert win.tabs.currentIndex() == i


def test_guide_tab_content_and_readonly(make_window):
    win = make_window()
    html = win.txt_guide.toPlainText()
    for kw in (
        "方式 A：导入 Token",
        "方式 B：账号密码登录",
        "refresh_token",
        "credentials",
        "F12",
        "captcha_invalid",
        "人工验证码",
        "mypikpak.com",
    ):
        assert kw in html
    assert win.txt_guide.isReadOnly()
    assert win.txt_guide.openExternalLinks()


# ---------------- 2. 连接、代理与认证 ----------------
def test_proxy_prefill_and_apply_supports_socks5(make_window):
    cli = FakeClient(proxy="socks5://127.0.0.1:7897")
    win = make_window(client=cli)
    assert win.ent_proxy.text() == "socks5://127.0.0.1:7897"

    win.ent_proxy.setText("http://127.0.0.1:7897")
    win.ent_proxy.returnPressed.emit()
    assert cli.proxy == "http://127.0.0.1:7897"

    win.ent_proxy.clear()
    win.apply_proxy()
    assert cli.proxy is None


def test_toggle_secret_and_test_connect(make_window, qtbot):
    win = make_window()
    assert win.ent_pass.echoMode() == QLineEdit.EchoMode.Password
    win._toggle_secret(win.ent_pass, win.btn_toggle_pass)
    assert win.ent_pass.echoMode() == QLineEdit.EchoMode.Normal
    assert win.btn_toggle_pass.text() == "隐藏"

    win.test_connect()
    qtbot.waitUntil(lambda: "连通正常" in win.txt_log.toPlainText(), timeout=3000)


def test_login_logout_and_clear_token_race(make_window, qtbot):
    win = make_window()
    win.ent_user.setText("user@example.com")
    win.ent_pass.setText("secret")
    win.do_login()
    qtbot.waitUntil(lambda: "10002" in win.lbl_account.text(), timeout=3000)
    assert win.ent_pass.text() == ""
    assert os.path.exists(win.token_path)

    # 清除 token 后，所有视图与统计标签复位，在途自动登录结果应被忽略
    win.lbl_count.setText("共 9 项")
    win.lbl_path.setText("当前路径：/电影")
    win.clear_token()
    assert not os.path.exists(win.token_path)
    assert win.client.access_token is None
    assert win.lbl_account.text() == "未登录"
    assert win.lbl_count.text() == "共 0 项"
    assert win.lbl_path.text() == "当前路径：/"
    assert win.lbl_q_file.text() == "未选择文件"
    assert win.lbl_d_file.text() == "未选择文件"
    assert win.txt_cmd.toPlainText() == ""

    win._on_auto_login_ok("10001")
    assert win.client.access_token is None
    assert "忽略本次自动登录" in win.txt_log.toPlainText()


# ---------------- 3. 忙碌态禁用按钮防重复点击 ----------------
def test_bg_buttons_disabled_while_busy_and_restored(make_window, qtbot):
    win = make_window()
    gate = threading.Event()
    ran = []

    started = win.run_bg(lambda: (gate.wait(2.0), ran.append("first")))
    assert started is True
    assert win._busy is True
    assert not win.btn_reload.isEnabled()
    assert not win.btn_login.isEnabled()
    assert not win.btn_batch.isEnabled()

    # 并发门控应拒掉第二个任务
    second = win.run_bg(lambda: ran.append("second"))
    assert second is False

    gate.set()
    qtbot.waitUntil(lambda: not win._busy, timeout=3000)
    assert win.btn_reload.isEnabled()
    assert win.btn_login.isEnabled()
    assert win.btn_batch.isEnabled()
    assert ran == ["first"]


# ---------------- 4. 空状态与 O(1) 目录导航栈 ----------------
def test_empty_states_and_o1_directory_navigation(make_window, qtbot):
    win = make_window()
    # 未登录时文件页显示空状态与跳转按钮
    win.client.access_token = None
    win._update_files_empty()
    assert win.files_stack.is_showing_empty
    assert win.files_stack.btn_action.isVisibleTo(win.files_stack)
    assert win.tbl_files.rowCount() == 0

    # 点击空状态按钮跳转「连接」页
    win.tabs.setCurrentWidget(win.tab_files)
    win.files_stack.btn_action.click()
    assert win.tabs.currentWidget() is win.tab_conn

    # 登录后加载目录 -> 切回表格视图
    win.client.access_token = "fake-token"
    win.reload_dir()
    qtbot.waitUntil(lambda: win.tbl_files.rowCount() == 2, timeout=3000)
    assert not win.files_stack.is_showing_empty
    assert "GiB" in win.tbl_files.item(1, 2).text()

    # 进入目录「电影」并验证 O(1) 栈回退不调用 resolve_path
    win.tbl_files.selectRow(0)
    win._on_file_select()
    win.open_selected()
    qtbot.waitUntil(lambda: win.cwd_path == "/电影" and not win._busy, timeout=3000)
    assert win.cwd_id == "f1"

    win.client.resolve_path = lambda _p: (_ for _ in ()).throw(
        AssertionError("有目录栈时不应调用 resolve_path")
    )
    win.go_parent()
    qtbot.waitUntil(lambda: win.cwd_path == "/" and not win._busy, timeout=3000)
    assert win.cwd_id == ""


# ---------------- 5. 清晰度选档、命令生成、单文件与 HLS 下载 ----------------
def test_quality_fetch_command_and_single_download(make_window, qtbot, monkeypatch):
    win = make_window()
    win.reload_dir()
    qtbot.waitUntil(lambda: win.tbl_files.rowCount() == 2 and not win._busy, timeout=3000)

    win.tbl_files.selectRow(1)
    win._on_file_select()
    win.load_quality()
    qtbot.waitUntil(lambda: win.tbl_quality.rowCount() == 4 and not win._busy, timeout=3000)
    assert win.tabs.currentWidget() is win.tab_quality

    # 选 720p 取链与切换命令
    win.cmb_quality.setCurrentText("720")
    win.fetch_link()
    assert win.cur_picked["height"] == 720
    win.cmb_tool.setCurrentText("aria2c")
    assert "aria2c" in win.txt_cmd.toPlainText()
    assert "mypikpak.com/720" in win.txt_cmd.toPlainText()

    copied = []

    class _FakeClipboard:
        def setText(self, txt):
            copied.append(txt)

    monkeypatch.setattr(QGuiApplication, "clipboard", staticmethod(lambda: _FakeClipboard()))
    win.copy_cmd()
    assert copied and "mypikpak.com/720" in copied[0]
    assert "剪贴板" in win.txt_log.toPlainText()

    # 单文件内置下载：完成不弹模态框
    win._dialogs.clear()
    win.cmb_threads.setCurrentText("4")
    win.chk_resume.setChecked(False)
    win.start_download()
    qtbot.waitUntil(lambda: "完成" in win.lbl_prog.text(), timeout=3000)
    assert win.prog.value() == 100
    assert win.dispatcher.last_call["threads"] == 4
    assert win.dispatcher.last_call["resume"] is False
    assert win._dialogs == []


def test_hls_download_blocked_without_ffmpeg_and_enabled_with_ffmpeg(make_window, qtbot):
    hls_media = [
        {
            "index": 0,
            "label": "720p",
            "height": 720,
            "is_origin": False,
            "is_default": True,
            "is_visible": True,
            "priority": None,
            "size": None,
            "url": "https://dl-a.mypikpak.com/stream/index.m3u8?sign=1",
            "expire": "2026-12-31T12:00:00Z",
            "video": {"height": 720},
        }
    ]

    # 无 ffmpeg：警告提示并切到 ffmpeg 命令
    w_no_ff = make_window(has_ffmpeg=False)
    w_no_ff.cur_file = {"id": "v_hls", "name": "加密流.mkv"}
    w_no_ff.cur_medias = hls_media
    w_no_ff.cmb_tool.setCurrentText("IDM")
    w_no_ff.cmb_quality.setCurrentText("720")
    w_no_ff.fetch_link()
    assert w_no_ff.cmb_tool.currentText() == "ffmpeg"

    w_no_ff._dialogs.clear()
    w_no_ff.start_download()
    assert any(d[0] == "warn" and "ffmpeg" in d[1] for d in w_no_ff._dialogs)
    assert w_no_ff.dispatcher.last_call == {}

    # 有 ffmpeg：一键内置下载成功
    w_ff = make_window(has_ffmpeg=True)
    w_ff.cur_file = {"id": "v_hls", "name": "加密流.mkv"}
    w_ff.cur_medias = hls_media
    w_ff.cmb_quality.setCurrentText("720")
    w_ff.fetch_link()
    w_ff.start_download()
    qtbot.waitUntil(lambda: "完成" in w_ff.lbl_prog.text(), timeout=3000)
    assert w_ff.dispatcher.last_call["url"].endswith("sign=1")


def test_progress_handles_large_64bit_sizes_and_unknown_total(make_window):
    """回归：>2 GiB 文件进度绝不触发 Qt 32-bit int 溢出，HLS 未知总量切换脉动进度条。"""
    win = make_window()
    big_total = 5 * 1024 * 1024 * 1024  # 5 GiB
    big_done = 3 * 1024 * 1024 * 1024   # 3 GiB
    win._on_dl_progress(big_done, big_total, 10 * 1024 * 1024.0, 0)
    assert win.prog.value() == 60
    assert "60.0%" in win.lbl_prog.text()
    assert "MiB" in win.lbl_prog.text()

    # total == 0 -> 不确定脉动模式 (0, 0)
    win._on_dl_progress(2 * 1024 * 1024, 0, 1024 * 1024.0, 0)
    assert win.prog.minimum() == 0
    assert win.prog.maximum() == 0


# ---------------- 6. 批量下载与队列渲染 ----------------
def test_batch_download_renders_queue_and_completes_without_modal(make_window, qtbot):
    win = make_window()
    assert win.queue_stack.is_showing_empty
    win.cur_selection = [
        {"kind": "drive#file", "id": "v1", "name": "示例影片.mkv"},
    ]
    win.cmb_batch_quality.setCurrentText("720")
    win._dialogs.clear()
    win.batch_download()
    qtbot.waitUntil(lambda: "批量结束" in win.lbl_prog.text(), timeout=5000)

    assert not win.queue_stack.is_showing_empty
    assert win.tbl_queue.rowCount() == 1
    assert win.tbl_queue.item(0, 2).text() == "720p"
    assert win.tbl_queue.item(0, 3).text() == "完成"
    assert win._dialogs == []


# ---------------- 7. 设置页引擎面板、配置保存与脱敏落盘 ----------------
def test_engine_settings_panel_and_redacted_log(make_window, tmp_path):
    win = make_window(has_aria2c=False, has_ffmpeg=True)
    assert "未安装" in win.lbl_aria2_status.text()
    assert "已检测" in win.lbl_ffmpeg_status.text()
    assert "内置精简单流" in win.lbl_engine_banner.text()
    assert "ffmpeg 就绪" in win.lbl_engine_banner.text()

    # 保存引擎配置与默认代理
    win.ent_proxy.setText("socks5://127.0.0.1:7897")
    win.save_proxy_default()
    idx_fb = win.cmb_engine_mode.findData("fallback")
    win.cmb_engine_mode.setCurrentIndex(idx_fb)
    win.save_engine_settings()

    with open(cfg_mod.config_path(), encoding="utf-8") as fh:
        saved = json.load(fh)
    assert saved["proxy"] == "socks5://127.0.0.1:7897"
    assert saved["engine"] == "fallback"

    # 运行日志同步脱敏落盘
    win.log("调试 Bearer SECRET_TOKEN_XYZ refresh_token=TOP_SECRET", level="warn")
    with open(win.log_path, encoding="utf-8") as fh:
        content = fh.read()
    assert "SECRET_TOKEN_XYZ" not in content
    assert "TOP_SECRET" not in content
    assert "***" in content


def test_cancel_and_close_event_safety(make_window, qtbot):
    """取消进行中的下载以及退出时确认取消，不得抛出异常或残留活跃线程。"""
    win = make_window(delay=0.05)
    win.cur_file = {"id": "v1", "name": "slow.mkv"}
    win.cur_picked = {"label": "720p", "url": "https://dl/slow.mp4", "is_origin": False, "expire": ""}
    win.start_download()
    qtbot.waitUntil(lambda: win.queue_manager.is_busy, timeout=2000)
    win.cancel_download()
    qtbot.waitUntil(lambda: not win.queue_manager.is_busy and "已取消" in win.lbl_prog.text(), timeout=3000)

    # 模拟关闭窗口时下载位仍忙且用户选“否” -> 阻止关闭
    win._ask_yes_no = lambda _t, _m: False
    slot = win.queue_manager.try_acquire_slot()
    assert slot is not None
    try:
        win.close()
        assert win.isVisible()
        # 用户选“是” -> 取消并关闭
        win._ask_yes_no = lambda _t, _m: True
        win.close()
        assert win.queue_manager.is_cancelled()
    finally:
        win.queue_manager.release_slot()


def test_close_returns_immediately_when_bg_task_is_stalled(make_window, qtbot):
    """回归：后台网络请求卡住时关窗必须立即返回，不得触发 Windows 未响应。"""
    win = make_window()
    gate = threading.Event()
    started = threading.Event()

    def stalled():
        started.set()
        gate.wait(timeout=5.0)
        raise RuntimeError("late error after close")

    win.run_bg(stalled)
    assert started.wait(timeout=2.0)

    win._dialogs.clear()
    t0 = time.monotonic()
    win.close()
    elapsed = time.monotonic() - t0
    assert elapsed < 0.5, f"关窗耗时过长（{elapsed:.2f}s），易导致未响应"
    assert win._closing is True

    # 释放滞后后台任务，不应在关窗后弹窗或崩溃
    gate.set()
    qtbot.wait(80)
    assert win._dialogs == []


