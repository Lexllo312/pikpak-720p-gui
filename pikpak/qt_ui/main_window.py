# -*- coding: utf-8 -*-
"""PySide6 主窗口：6 页业务导航、信号槽异步任务、引擎面板、退出安全收尾。"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__ as APP_VERSION
from ..client import ApiError, PikPakClient, has_saved_token
from ..config import config_path, load_config, normalize_proxy, save_config
from ..credentials import default_token_path, delete_credentials, storage_description
from ..download import build_commands, guess_out_name, is_hls_url
from ..engines import DownloadDispatcher, EngineInfo, detect_engines
from ..logging_util import append_log, default_log_path
from ..media import MediaError, format_size, pick_media, summarize_medias
from ..queue_manager import BatchSummary, QueueManager, friendly_download_error
from .tabs.conn import build_conn_tab
from .tabs.download import build_download_tab
from .tabs.files import build_files_tab
from .tabs.guide import build_guide_tab
from .tabs.quality import build_quality_tab
from .tabs.settings import build_settings_tab
from .theme import APP_QSS, LOG_COLORS
from .widgets import set_widget_property
from .workers import BgWorker, DownloadWorker

APP_NAME = "PikPak 720p 下载器"

_SOURCE_LABELS = {
    "config": "配置路径",
    "env": "环境变量",
    "bin": "./bin/",
    "path": "系统 PATH",
    "missing": "未检测到",
}


class MainWindow(QMainWindow):
    """PikPak 720p 下载器 v2.0 主窗口（PySide6 / Qt6）。"""

    QUEUE_WAIT_MAX_TICKS = 1200  # 500ms * 1200 = 600s

    _ERROR_HINTS = (
        (
            ("invalid_grant", "4126", "invalid refresh token"),
            "refresh_token 已失效或被其它程序轮换\n\n"
            "PikPak 的 refresh_token 是一次性的：浏览器页面、官方客户端、\n"
            "其它下载器任意一方刷新后，旧值立刻作废。\n\n"
            "解决办法：\n"
            "  1. 在浏览器重新登录 mypikpak.com（或按 F5 刷新页面）\n"
            "  2. F12 → Application → Local Storage → credentials\n"
            "  3. 复制 refresh_token 的最新值\n"
            "  4. 回到本程序重新「导入并登录」\n\n"
            "注意：导入后请关闭浏览器里已登录的 PikPak 页面，\n"
            "避免它再次刷新把 token 抢走。",
        ),
        (
            ("permission_denied",),
            "PikPak 拒绝了本次请求（permission_denied）。\n\n"
            "若使用代理，请确认代理节点所在地区可用（HK/JP/SG 通常可以）。",
        ),
        (
            ("captcha_invalid", "4002"),
            "需要图形验证码，账号密码登录无法直接完成。\n\n"
            "请改用「方式 A：导入 refresh_token」。",
        ),
        (
            ("网络错误",),
            "网络连接被中断。\n\n"
            "在「网络 / 代理」里填入可用代理（如 http://127.0.0.1:7897 或 socks5://127.0.0.1:7897），\n"
            "点「应用代理」后重试。",
        ),
    )

    def __init__(
        self,
        client=None,
        *,
        dispatcher: DownloadDispatcher | None = None,
        auto_load_token: bool = True,
        log_path: str | None = None,
        cfg: dict | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.setMinimumSize(940, 700)
        self.resize(1040, 780)
        self.setStyleSheet(APP_QSS)

        # ---- 运行时配置与服务对象 ----
        self.cfg = dict(cfg) if cfg is not None else load_config()
        self.client = client or PikPakClient(
            proxy=normalize_proxy(self.cfg.get("proxy"))
        )
        self.dispatcher = dispatcher or DownloadDispatcher(cfg=self.cfg)
        self.queue_manager = QueueManager(self.client, self.dispatcher)
        self.token_path = self.cfg.get("token_file") or default_token_path()
        self.log_path = default_log_path() if log_path is None else log_path

        # ---- 目录、选档与任务状态 ----
        self.cwd_id = ""
        self.cwd_path = "/"
        self._dir_stack: list[tuple[str, str]] = []
        self.cur_files: list[dict] = []
        self.cur_file: dict | None = None
        self.cur_selection: list[dict] = []
        self.cur_medias: list[dict] = []
        self.cur_picked: dict | None = None
        self._out_name = ""
        self._cur_item_label = ""
        self._token_cleared = False
        self._busy = False
        self._closing = False
        self._bg_buttons: list = []

        # ---- 活跃工作线程强引用池（防止信号对象被提前 GC） ----
        self._active_workers: set = set()
        self._dl_worker: DownloadWorker | None = None

        # ---- 定时器 ----
        self._auto_login_timer: QTimer | None = None
        self._queue_wait_timer = QTimer(self)
        self._queue_wait_timer.setInterval(500)
        self._queue_wait_timer.timeout.connect(self._on_queue_wait_tick)
        self._queue_wait_args: tuple | None = None
        self._queue_wait_ticks = 0

        # ---- 构建界面 ----
        self._build_ui()
        self._update_engine_ui()
        self._update_empty_states()
        self._update_account_label()
        self.refresh_settings()
        self.log("欢迎使用 v2.0。请先登录，然后到「文件浏览」页加载目录。")

        from .. import config as _cfg_mod

        if cfg is None and _cfg_mod.load_error:
            self.log(_cfg_mod.load_error, level="warn")

        if auto_load_token:
            self._auto_login_timer = QTimer(self)
            self._auto_login_timer.setSingleShot(True)
            self._auto_login_timer.timeout.connect(self._try_auto_login)
            self._auto_login_timer.start(120)

    # ---------------- 界面装配 ----------------
    def _build_ui(self) -> None:
        shell = QWidget()
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(10, 8, 10, 4)
        shell_layout.setSpacing(0)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(False)
        shell_layout.addWidget(self.tabs)
        self.setCentralWidget(shell)

        self.tab_conn = build_conn_tab(self)
        self.tab_files = build_files_tab(self)
        self.tab_quality = build_quality_tab(self)
        self.tab_download = build_download_tab(self)
        self.tab_settings = build_settings_tab(self, APP_NAME, APP_VERSION)
        self.tab_guide = build_guide_tab(self)

        self.tabs.addTab(self.tab_conn, "连接")
        self.tabs.addTab(self.tab_files, "文件浏览")
        self.tabs.addTab(self.tab_quality, "清晰度")
        self.tabs.addTab(self.tab_download, "下载")
        self.tabs.addTab(self.tab_settings, "设置")
        self.tabs.addTab(self.tab_guide, "登录指南")

        self._bg_buttons = [
            self.btn_test_connect,
            self.btn_import_token,
            self.btn_login,
            self.btn_parent,
            self.btn_reload,
            self.btn_root,
            self.btn_open,
            self.btn_batch,
        ]

        # 底部状态栏
        sb = self.statusBar()
        self.lbl_status = QLabel("就绪")
        self.lbl_status.setStyleSheet("padding-left: 8px; color: #475569;")
        self.lbl_status.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        sb.addWidget(self.lbl_status, 1)
        self.lbl_account = QLabel("未登录")
        self.lbl_account.setStyleSheet("color: #64748B; padding-right: 10px;")
        sb.addPermanentWidget(self.lbl_account)

    # ---------------- 对话框抽象（便于 pytest-qt 无头改桩） ----------------
    def _show_info(self, title: str, text: str) -> None:
        QMessageBox.information(self, title, text)

    def _show_warning(self, title: str, text: str) -> None:
        QMessageBox.warning(self, title, text)

    def _show_error(self, title: str, text: str) -> None:
        QMessageBox.critical(self, title, text)

    def _ask_yes_no(self, title: str, text: str) -> bool:
        btn = QMessageBox.question(
            self,
            title,
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        return btn == QMessageBox.StandardButton.Yes

    def _ask_save_file(self, title: str, default_name: str) -> str:
        path, _ = QFileDialog.getSaveFileName(
            self, title, default_name, "MP4 视频 (*.mp4);;所有文件 (*.*)"
        )
        return path

    def _ask_directory(self, title: str) -> str:
        return QFileDialog.getExistingDirectory(self, title)

    def _ask_open_file(self, title: str) -> str:
        filt = "可执行文件 (*.exe);;所有文件 (*.*)" if os.name == "nt" else "所有文件 (*)"
        path, _ = QFileDialog.getOpenFileName(self, title, "", filt)
        return path

    # ---------------- 日志与错误解释 ----------------
    def _explain(self, value) -> str:
        msg = str(value)
        for keys, hint in self._ERROR_HINTS:
            if any(k in msg for k in keys):
                return msg + "\n\n———— 建议 ————\n" + hint
        return msg

    def set_status(self, text: str) -> None:
        self.lbl_status.setText(text)

    def log(self, text: str, level: str = "info") -> None:
        color = LOG_COLORS.get(level, LOG_COLORS["info"])
        msg = str(text)
        cursor = self.txt_log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if self.txt_log.document().characterCount() > 1:
            cursor.insertText("\n")
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        cursor.insertText(msg, fmt)
        self.txt_log.setTextCursor(cursor)
        self.txt_log.ensureCursorVisible()
        self.set_status(msg)
        append_log(self.log_path, msg, level=level)

    # ---------------- 异步任务门控 ----------------
    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        for btn in self._bg_buttons:
            btn.setEnabled(not self._busy)

    def run_bg(self, fn, on_ok=None, *, on_err=None, args=(), kwargs=None) -> bool:
        """在后台线程池执行 fn；并发触发时门控忽略；通过信号安全回调主线程。"""
        if self._busy:
            self.log("上一个操作还在进行中，请稍候…", level="warn")
            return False
        self._set_busy(True)
        worker = BgWorker(fn, *args, **(kwargs or {}))
        self._active_workers.add(worker)

        def _handle_ok(res):
            if self._closing:
                return
            self._set_busy(False)
            if on_ok:
                try:
                    on_ok(res)
                except Exception as exc:  # noqa: BLE001
                    self.log(f"[界面处理异常] {exc}", level="err")

        def _handle_err(exc):
            if self._closing:
                return
            self._set_busy(False)
            if on_err:
                on_err(exc)
            else:
                full = self._explain(exc)
                self.log(f"失败：{full.splitlines()[0]}", level="err")
                self._show_error("操作失败", full)

        def _handle_fin():
            self._active_workers.discard(worker)

        worker.signals.succeeded.connect(_handle_ok, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(_handle_err, Qt.ConnectionType.QueuedConnection)
        worker.signals.finished.connect(_handle_fin, Qt.ConnectionType.QueuedConnection)
        worker.start()
        return True

    # ---------------- 空状态更新 ----------------
    def _update_files_empty(self, *, loading: bool = False) -> None:
        if self.tbl_files.rowCount() > 0:
            self.files_stack.show_content()
            return
        if loading:
            self.files_stack.show_empty("正在加载目录，请稍候…", show_action=False)
        elif not self.client.access_token:
            self.files_stack.show_empty(
                "尚未登录\n请先前往「连接」页导入 Token 或登录账号",
                show_action=True,
            )
        else:
            self.files_stack.show_empty(
                "当前目录为空\n可点击上方「刷新」「◀ 上级」或「回到根目录」",
                show_action=False,
            )

    def _update_quality_empty(self) -> None:
        if self.tbl_quality.rowCount() > 0:
            self.quality_stack.show_content()
            return
        if self.cur_file:
            self.quality_stack.show_empty(
                "该文件暂无可用转码档位\n（可能不是视频、仍在转码或需要会员权限）"
            )
        else:
            self.quality_stack.show_empty(
                "尚未选择视频\n请先在「文件浏览」页双击或选中视频并点击「打开 / 查看清晰度」"
            )

    def _update_queue_empty(self) -> None:
        if self.tbl_queue.rowCount() > 0:
            self.queue_stack.show_content()
        else:
            self.queue_stack.show_empty()

    def _update_empty_states(self) -> None:
        self._update_files_empty()
        self._update_quality_empty()
        self._update_queue_empty()

    # ---------------- 1. 连接与认证 ----------------
    def _clear_client_auth(self) -> None:
        clear_fn = getattr(self.client, "clear_auth", None)
        if callable(clear_fn):
            clear_fn()
        else:
            self.client.access_token = None
            self.client.refresh_token = None
            self.client.user_id = None

    @staticmethod
    def _toggle_secret(line_edit: QLineEdit, button=None) -> None:
        is_hidden = line_edit.echoMode() == QLineEdit.EchoMode.Password
        line_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if is_hidden else QLineEdit.EchoMode.Password
        )
        if button is not None:
            button.setText("隐藏" if is_hidden else "显示")

    def apply_proxy(self) -> None:
        proxy = normalize_proxy(self.ent_proxy.text())
        self.client.set_proxy(proxy)
        self.log(f"代理已设为：{proxy or '直连（不使用代理）'}", level="ok")

    def test_connect(self) -> None:
        self.apply_proxy()
        self.log("正在测试连通性…")
        self.run_bg(
            lambda: self.client.captcha_init("GET:/drive/v1/files"),
            on_ok=self._on_connect_ok,
        )

    def _on_connect_ok(self, value: dict) -> None:
        token = str((value or {}).get("captcha_token") or "")
        if token.startswith("ck0."):
            self.log(f"连通正常，已获取 captcha_token（{len(token)} 字符）", level="ok")
        else:
            self.log(f"返回值异常：{str(value)[:120]}", level="warn")

    def _try_auto_login(self) -> None:
        if not has_saved_token(self.token_path):
            self.log("未发现已保存的 token，请先登录或导入 token。", level="warn")
            self.refresh_settings()
            return
        self.log("发现已保存的凭据，正在尝试自动登录…")
        self.run_bg(
            self._do_ensure_login,
            on_ok=self._on_auto_login_ok,
            on_err=self._on_auto_login_err,
        )

    def _do_ensure_login(self):
        self.client.load_token(self.token_path)
        if not self.client.refresh_token:
            raise ApiError("没有可用的 refresh_token，请重新登录")
        self.client.refresh_auto_platform()
        if not self._token_cleared:
            self.client.save_token(self.token_path)
        return self.client.user_id

    def _on_auto_login_ok(self, uid) -> None:
        if self._token_cleared:
            self._clear_client_auth()
            self._update_empty_states()
            self.log("token 已被清除，忽略本次自动登录结果", level="warn")
            return
        self.log(f"自动登录成功，user_id={uid}", level="ok")
        self._update_account_label()
        self.refresh_settings()
        self.reload_dir()

    def _on_auto_login_err(self, exc) -> None:
        self.log(f"自动登录失败：{exc}", level="err")
        self.refresh_settings()

    def import_token(self) -> None:
        token = self.ent_token.text().strip()
        if not token:
            self._show_warning("提示", "请先粘贴 refresh_token")
            return
        self.apply_proxy()
        self.log("正在用 refresh_token 换取 access_token…")
        self.run_bg(
            self._do_import_token,
            on_ok=self._on_import_token_ok,
            args=(token,),
        )

    def _do_import_token(self, token: str) -> str:
        self.client.refresh_token = token
        self._token_cleared = False
        self.client.refresh_auto_platform()
        self.client.save_token(self.token_path)
        return f"{self.client.user_id}（平台 {self.client.mode}）"

    def _on_import_token_ok(self, summary: str) -> None:
        self.ent_token.clear()
        self.log(f"Token 导入成功，user_id={summary}", level="ok")
        self._update_account_label()
        self.refresh_settings()
        self.reload_dir()

    def do_login(self) -> None:
        user = self.ent_user.text().strip()
        pwd = self.ent_pass.text()
        if not user or not pwd:
            self._show_warning("提示", "请输入账号和密码")
            return
        self.apply_proxy()
        self.log("正在登录…")
        self.run_bg(self._do_login, on_ok=self._on_login_ok, args=(user, pwd))

    def _do_login(self, user: str, pwd: str):
        self._token_cleared = False
        self.client.login(user, pwd)
        self.client.save_token(self.token_path)
        return self.client.user_id

    def _on_login_ok(self, uid) -> None:
        self.ent_pass.clear()
        self.log(f"登录成功，user_id={uid}", level="ok")
        self._update_account_label()
        self.refresh_settings()
        self.reload_dir()

    def _reset_signed_out_views(self) -> None:
        """登出或清除凭据后彻底复位目录/清晰度/下载页的旧显示状态。"""
        self.cwd_id, self.cwd_path = "", "/"
        self._dir_stack.clear()
        self.cur_files, self.cur_file, self.cur_medias = [], None, []
        self.cur_selection = []
        self.cur_picked = None
        self._out_name = ""
        self.tbl_files.setRowCount(0)
        self.tbl_quality.setRowCount(0)
        self.lbl_path.setText("当前路径：/")
        self.lbl_count.setText("共 0 项")
        self.lbl_q_file.setText("未选择文件")
        self.lbl_d_file.setText("未选择文件")
        self.lbl_origin.setText("")
        self.lbl_picked.setText("尚未取链接")
        self.lbl_picked.setStyleSheet("")
        self.txt_cmd.clear()
        self._update_account_label()
        self._update_empty_states()

    def do_logout(self) -> None:
        if not self._ask_yes_no(
            "登出", "确定要清除内存中的登录状态吗？\n（已保存的凭据不受影响）"
        ):
            return
        self._clear_client_auth()
        self._reset_signed_out_views()
        self.log("已登出（内存状态已清除）", level="warn")

    def _update_account_label(self) -> None:
        uid = getattr(self.client, "user_id", None)
        mode = getattr(self.client, "mode", "")
        if uid and getattr(self.client, "access_token", None):
            self.lbl_account.setText(f"已登录  user_id={uid}  模式={mode}")
            self.lbl_account.setStyleSheet(
                "color: #15803D; font-weight: 600; padding-right: 8px;"
            )
        else:
            self.lbl_account.setText("未登录")
            self.lbl_account.setStyleSheet("color: #64748B; padding-right: 8px;")

    # ---------------- 2. 文件浏览 ----------------
    def _require_login(self) -> bool:
        if not getattr(self.client, "access_token", None):
            self._show_info("提示", "请先在「连接」页登录。")
            self.tabs.setCurrentWidget(self.tab_conn)
            return False
        return True

    def reload_dir(self) -> None:
        if not self._require_login():
            return
        self.log(f"正在加载目录 {self.cwd_path} …")
        self.cur_files = []
        self.cur_file = None
        self.cur_selection = []
        self.tbl_files.setRowCount(0)
        self._update_files_empty(loading=True)
        self.lbl_path.setText(f"当前路径：{self.cwd_path}")
        self.lbl_count.setText("加载中…")
        self.set_status(f"正在加载 {self.cwd_path} …")
        self.run_bg(
            self.client.list_files,
            on_ok=self._on_files_ok,
            on_err=self._on_files_err,
            args=(self.cwd_id,),
        )

    def _on_files_err(self, exc) -> None:
        self._update_files_empty(loading=False)
        full = self._explain(exc)
        self.log(f"失败：{full.splitlines()[0]}", level="err")
        self._show_error("操作失败", full)

    def _on_files_ok(self, files: list) -> None:
        self.cur_files = files or []
        self.tbl_files.setRowCount(len(self.cur_files))
        dir_color = QColor("#1D4ED8")
        for row, f in enumerate(self.cur_files):
            is_dir = f.get("kind") == "drive#folder"
            name = f.get("name") or ""
            size_txt = "—" if is_dir else format_size(f.get("size"))
            it_kind = QTableWidgetItem("目录" if is_dir else "文件")
            it_kind.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_name = QTableWidgetItem(name)
            it_name.setToolTip(name)
            it_size = QTableWidgetItem(size_txt)
            it_size.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            if is_dir:
                it_kind.setForeground(dir_color)
                it_name.setForeground(dir_color)
            self.tbl_files.setItem(row, 0, it_kind)
            self.tbl_files.setItem(row, 1, it_name)
            self.tbl_files.setItem(row, 2, it_size)
        self._update_files_empty(loading=False)
        self.lbl_path.setText(f"当前路径：{self.cwd_path}")
        self.lbl_count.setText(f"共 {len(self.cur_files)} 项")
        self.log(f"已加载 {len(self.cur_files)} 项", level="ok")

    def go_root(self) -> None:
        self.cwd_id, self.cwd_path = "", "/"
        self._dir_stack.clear()
        self.reload_dir()

    def go_parent(self) -> None:
        if not self.cwd_id:
            return
        if self._dir_stack:
            parent_id, parent_path = self._dir_stack.pop()
            self.log(f"正在返回上级：{parent_path}")
            self.cwd_id, self.cwd_path = parent_id, parent_path
            self.reload_dir()
            return
        parts = [x for x in self.cwd_path.split("/") if x]
        if len(parts) <= 1:
            self.go_root()
            return
        parent_path = "/" + "/".join(parts[:-1])
        self.log(f"正在返回上级：{parent_path}")
        self.run_bg(
            lambda p=parent_path: (self.client.resolve_path(p), p),
            on_ok=self._on_goto_ok,
        )

    def _on_goto_ok(self, value: tuple[str, str]) -> None:
        fid, path = value
        self.cwd_id, self.cwd_path = fid, path
        self.reload_dir()

    def _on_file_select(self) -> None:
        selected_rows = sorted(
            {idx.row() for idx in self.tbl_files.selectedIndexes()}
        )
        if not selected_rows:
            self.cur_selection = []
            return
        picked = [
            self.cur_files[r]
            for r in selected_rows
            if 0 <= r < len(self.cur_files)
        ]
        if not picked:
            return
        self.cur_selection = picked
        self.cur_file = picked[0]
        if len(picked) > 1:
            videos = sum(1 for f in picked if f.get("kind") != "drive#folder")
            self.set_status(
                f"已选中 {len(picked)} 项（其中视频 {videos} 个，可批量下载）"
            )

    def open_selected(self) -> None:
        if not self.cur_file:
            self._show_info("提示", "请先选择一个条目。")
            return
        if self.cur_file.get("kind") == "drive#folder":
            name = self.cur_file.get("name") or ""
            fid = self.cur_file.get("id") or ""
            path = (
                ("/" + name) if self.cwd_path == "/" else (self.cwd_path + "/" + name)
            )
            self.log(f"正在进入目录：{path}")
            self._dir_stack.append((self.cwd_id, self.cwd_path))
            if fid:
                self.cwd_id, self.cwd_path = fid, path
                self.reload_dir()
            else:
                self.run_bg(
                    lambda p=path: (self.client.resolve_path(p), p),
                    on_ok=self._on_goto_ok,
                )
        else:
            self.load_quality()

    # ---------------- 3. 清晰度 ----------------
    def load_quality(self) -> None:
        if not self.cur_file:
            self._show_info("提示", "请先在「文件浏览」页选择一个文件。")
            return
        fname = self.cur_file.get("name") or ""
        self.lbl_q_file.setText(f"文件：{fname}")
        self.lbl_d_file.setText(f"文件：{fname}")
        self.log(f"正在获取「{fname}」的档位信息…")
        self.run_bg(
            self._do_load_quality,
            on_ok=self._on_quality_ok,
            args=(self.cur_file.get("id"),),
        )

    def _do_load_quality(self, file_id: str) -> dict:
        info = self.client.file_info_with_origin(file_id)
        return info.get("file_info") or info

    def _on_quality_ok(self, fi: dict) -> None:
        self.cur_medias = summarize_medias(fi)
        self.tbl_quality.setRowCount(len(self.cur_medias))
        disabled_color = QColor("#94A3B8")
        ok_color = QColor("#15803D")
        for row, m in enumerate(self.cur_medias):
            has_url = bool(m["url"])
            vals = [
                str(m["index"]),
                m["label"],
                str(m["height"] or "—"),
                "是" if m["is_origin"] else "否",
                "是" if m["is_default"] else "否",
                "是" if has_url else "否",
                m["expire"] or "—",
            ]
            for col, text in enumerate(vals):
                it = QTableWidgetItem(text)
                it.setToolTip(text)
                if col in (0, 2, 3, 4, 5):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not has_url:
                    it.setForeground(disabled_color)
                elif col == 5:
                    it.setForeground(ok_color)
                self.tbl_quality.setItem(row, col, it)
        has_origin = bool(fi.get("web_content_link"))
        self.lbl_origin.setText(
            f"原文件直链（web_content_link）：{'有' if has_origin else '无'}　"
            f"档位共 {len(self.cur_medias)} 个"
        )
        self._update_quality_empty()
        self.tabs.setCurrentWidget(self.tab_quality)
        self.log(f"已获取 {len(self.cur_medias)} 个档位", level="ok")
        if not self.cur_medias:
            self.log("该文件没有下发转码档位（medias 为空）。", level="warn")

    def pick_quality_row_and_go(self) -> None:
        row = self.tbl_quality.currentRow()
        if not (0 <= row < len(self.cur_medias)):
            return
        media = self.cur_medias[row]
        if not media.get("url"):
            self._show_warning("不可用", f"档位「{media['label']}」没有可用链接。")
            return
        self._apply_picked_media(media)
        self.tabs.setCurrentWidget(self.tab_download)

    # ---------------- 4. 下载与批量队列 ----------------
    def _has_origin_only(self) -> bool:
        playable = [m for m in self.cur_medias if m.get("url")]
        return bool(playable) and all(m.get("is_origin") for m in playable)

    def _apply_picked_media(self, picked: dict) -> None:
        self.cur_picked = picked
        name = self.cur_file.get("name") if self.cur_file else "output"
        self._out_name = guess_out_name(name, picked["label"])
        hls = is_hls_url(picked["url"])
        if hls:
            self.cmb_tool.setCurrentText("ffmpeg")
        if hls:
            hls_tag = (
                "（m3u8 流，支持内置 ffmpeg 下载）"
                if self.dispatcher.has_ffmpeg
                else "（m3u8 流，未装 ffmpeg，请安装或复制命令）"
            )
        else:
            hls_tag = ""
        self.lbl_picked.setText(
            f"已取：{picked['label']}"
            f"{'（原始）' if picked.get('is_origin') else ''}"
            f"{hls_tag}　过期：{picked.get('expire') or '未知'}"
        )
        self.lbl_picked.setStyleSheet(
            f"color: {'#B45309' if (hls and not self.dispatcher.has_ffmpeg) else '#15803D'};"
            "font-weight: 600;"
        )
        self._refresh_cmd_text()
        if hls and not self.dispatcher.has_ffmpeg:
            self.log(
                "检测到 m3u8/HLS 流且未检测到 ffmpeg，已切换上方为 ffmpeg 命令供复制",
                level="warn",
            )
        else:
            self.log(f"已生成 {picked['label']} 的下载信息：{self._out_name}", level="ok")

    def fetch_link(self) -> None:
        if not self.cur_medias:
            self._show_info("提示", "请先在「文件浏览」页选中一个视频并查看清晰度。")
            return
        want = self.cmb_quality.currentText()
        try:
            picked = pick_media(self.cur_medias, want)
        except MediaError as exc:
            if self._has_origin_only():
                origin = next(
                    m for m in self.cur_medias if m.get("url") and m.get("is_origin")
                )
                if self._ask_yes_no(
                    "没有该清晰度",
                    f"{exc}\n\n该文件只有原始档（{origin['label']}"
                    f"{'，' + str(origin['height']) + 'p' if origin['height'] else ''}）。\n"
                    "原始档体积可能大很多，是否改用原始档？",
                ):
                    picked = origin
                else:
                    return
            else:
                self._show_warning("无法取链接", str(exc))
                self.log(f"取链接失败：{str(exc).splitlines()[0]}", level="warn")
                return
        if not picked.get("url"):
            self._show_warning(
                "无法取链接",
                f"档位「{picked['label']}」没有可用链接（可能需要会员权限）。",
            )
            return
        self._apply_picked_media(picked)

    def _refresh_cmd_text(self) -> None:
        if not self.cur_picked:
            return
        name = self.cur_file.get("name") if self.cur_file else "output"
        out_name = self._out_name or guess_out_name(name, self.cur_picked["label"])
        cmds = build_commands(self.cur_picked["url"], out_name)
        tool = self.cmb_tool.currentText() or "IDM"
        self.txt_cmd.setPlainText(cmds.get(tool, ""))

    def copy_cmd(self) -> None:
        text = self.txt_cmd.toPlainText().strip()
        if not text:
            self._show_info("提示", "还没有可复制的命令，请先取链接。")
            return
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.log("命令已复制到剪贴板", level="ok")

    def _dl_options(self) -> tuple[str | None, str | None, int, bool]:
        proxy_cfg = normalize_proxy(self.ent_proxy.text()) or None
        if self.chk_proxy.isChecked():
            proxy, fallback = proxy_cfg, None
        else:
            proxy, fallback = None, proxy_cfg
        try:
            threads = int(self.cmb_threads.currentText())
        except (TypeError, ValueError):
            threads = 2
        return proxy, fallback, threads, self.chk_resume.isChecked()

    def start_download(self) -> None:
        if self.queue_manager.is_busy:
            self._show_warning("提示", "已有下载进行中，请先取消或等待完成。")
            return
        if not self.cur_picked or not self.cur_picked.get("url"):
            self._show_info("提示", "请先取链接。")
            return
        url = self.cur_picked["url"]
        if is_hls_url(url) and not self.dispatcher.has_ffmpeg:
            self.cmb_tool.setCurrentText("ffmpeg")
            self._refresh_cmd_text()
            self._show_warning(
                "未检测到 ffmpeg",
                "当前档位为 m3u8 / HLS 分片流（可能带 AES-128 加密），\n"
                "内置下载需要本机已安装 ffmpeg 才能解密与合并。\n\n"
                "请安装 ffmpeg（加入 PATH、放到项目 bin/ 目录或在「设置」页配置路径），\n"
                "也可以直接复制上方 ffmpeg 命令在终端执行。",
            )
            self.log("未检测到 ffmpeg，已切换上方为 ffmpeg 命令供复制", level="warn")
            return

        name = self.cur_file.get("name") if self.cur_file else "output"
        default_name = self._out_name or guess_out_name(name, self.cur_picked["label"])
        dest = self._ask_save_file("保存到", default_name)
        if not dest:
            return

        proxy, fallback, threads, resume = self._dl_options()
        self._cur_item_label = ""
        self.prog.setRange(0, 100)
        self.prog.setValue(0)
        self.lbl_prog.setText("开始下载…")

        route = "代理优先" if proxy else ("直连优先，代理后备" if fallback else "直连")
        self.log(
            f"开始下载：{dest}（{route}，{threads} 线程"
            f"{'，断点续传开' if resume else ''}）"
        )

        def _task(signals):
            return self.queue_manager.run_single(
                url,
                dest,
                proxy=proxy,
                fallback_proxy=fallback,
                threads=threads,
                resume=resume,
                on_progress=lambda d, t, sp, s: signals.progress.emit(d, t, sp, s),
                on_note=lambda m: signals.note.emit(m),
            )

        worker = DownloadWorker(_task)
        self._active_workers.add(worker)
        self._dl_worker = worker

        def _on_fin():
            self._active_workers.discard(worker)
            if self._dl_worker is worker:
                self._dl_worker = None

        worker.signals.progress.connect(
            self._on_dl_progress, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.note.connect(
            self._on_dl_note, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.succeeded.connect(
            self._on_single_done, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.cancelled.connect(
            self._on_single_cancelled, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.failed.connect(
            self._on_single_failed, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.finished.connect(
            _on_fin, Qt.ConnectionType.QueuedConnection
        )
        worker.start()

    def batch_download(self) -> None:
        if not self._require_login():
            return
        videos = [
            f for f in self.cur_selection if f.get("kind") != "drive#folder"
        ]
        if not videos:
            self._show_info(
                "提示",
                "请先在「文件浏览」页选中一个或多个视频文件。\n"
                "（按住 Ctrl 加选，或 Shift 选一段）",
            )
            return
        if self.queue_manager.is_busy:
            self._show_warning("提示", "已有下载进行中，请先取消或等待完成。")
            return
        save_dir = self._ask_directory("选择保存目录")
        if not save_dir:
            return
        quality = self.cmb_batch_quality.currentText().strip() or "best"
        files = [
            {"id": f.get("id") or "", "name": f.get("name") or ""} for f in videos
        ]
        self.log(f"正在获取 {len(files)} 个文件的「{quality}」档位链接…")
        self.run_bg(
            self.queue_manager.prepare_batch,
            on_ok=self._on_batch_prepared,
            args=(files, save_dir, quality),
        )

    def _on_batch_prepared(self, items) -> None:
        snapshot = self.queue_manager.snapshot()
        playable = [it for it in snapshot if it.get("url")]
        if not playable:
            detail = "\n".join(
                f"· {it['name']}：{it['error'] or '无可用链接'}" for it in snapshot[:10]
            )
            self._show_warning("无法下载", "所选文件都取不到可用链接：\n" + detail)
            return
        self._render_queue(snapshot)
        skipped = len(snapshot) - len(playable)
        self.log(
            f"已排入 {len(snapshot)} 项，其中 {len(playable)} 项可下载"
            + (f"，{skipped} 项取链接失败将跳过" if skipped else ""),
            level="ok",
        )
        self.tabs.setCurrentWidget(self.tab_download)
        self._start_queue_download()

    def _start_queue_download(
        self, *, only: list[int] | None = None, refetch: bool = False
    ) -> None:
        if self.queue_manager.is_busy:
            self._queue_wait_args = (only, refetch)
            self._queue_wait_ticks = 0
            self.log("已有下载进行中，批量队列将等它结束后自动开始…", level="warn")
            self.lbl_prog.setText("等待当前下载结束…")
            self._queue_wait_timer.start()
            return

        self._queue_wait_timer.stop()
        self._queue_wait_args = None
        proxy, fallback, threads, resume = self._dl_options()
        self._cur_item_label = ""
        self.prog.setRange(0, 100)
        self.prog.setValue(0)
        self.lbl_prog.setText("开始批量下载…")

        def _task(signals):
            return self.queue_manager.run_queue(
                only=only,
                refetch=refetch,
                proxy=proxy,
                fallback_proxy=fallback,
                threads=threads,
                resume=resume,
                on_queue_change=lambda snap: signals.queue_changed.emit(snap),
                on_item_start=lambda i, t, n, lbl, s: signals.item_started.emit(
                    i, t, n, lbl, s
                ),
                on_progress=lambda d, t, sp, s: signals.progress.emit(d, t, sp, s),
                on_note=lambda m: signals.note.emit(m),
            )

        worker = DownloadWorker(_task)
        self._active_workers.add(worker)
        self._dl_worker = worker

        def _on_fin():
            self._active_workers.discard(worker)
            if self._dl_worker is worker:
                self._dl_worker = None

        worker.signals.queue_changed.connect(
            self._render_queue, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.item_started.connect(
            self._on_dl_item_started, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.progress.connect(
            self._on_dl_progress, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.note.connect(
            self._on_dl_note, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.succeeded.connect(
            self._on_batch_done, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.failed.connect(
            self._on_single_failed, Qt.ConnectionType.QueuedConnection
        )
        worker.signals.finished.connect(
            _on_fin, Qt.ConnectionType.QueuedConnection
        )
        worker.start()

    def _on_queue_wait_tick(self) -> None:
        if not self.queue_manager.is_busy:
            args = self._queue_wait_args
            self._queue_wait_timer.stop()
            self._queue_wait_args = None
            if args is not None:
                only, refetch = args
                self._start_queue_download(only=only, refetch=refetch)
            return
        self._queue_wait_ticks += 1
        if self._queue_wait_ticks >= self.QUEUE_WAIT_MAX_TICKS:
            self._queue_wait_timer.stop()
            self._queue_wait_args = None
            self.log("等待下载位超时，批量队列未启动。", level="err")
            self._show_warning(
                "未能开始",
                "等待当前下载结束超时，批量队列未启动。\n请等下载完成后点「重试未完成项」。",
            )

    def retry_failed(self) -> None:
        if not self.queue_manager.items:
            self._show_info("提示", "队列为空，请先批量下载。")
            return
        if self.queue_manager.is_busy:
            self._show_warning("提示", "已有下载进行中，请先取消或等待完成。")
            return
        idxs = self.queue_manager.retryable_indices()
        if not idxs:
            self._show_info("提示", "队列里没有需要重试的项。")
            return
        self.queue_manager.mark_pending_for_retry(idxs)
        self._render_queue(self.queue_manager.snapshot())
        self.log(f"重试 {len(idxs)} 个未完成项（跳过项与过期链接会重新取链接）…")
        self._start_queue_download(only=idxs, refetch=True)

    def cancel_download(self) -> None:
        if self._queue_wait_timer.isActive():
            self._queue_wait_timer.stop()
            self._queue_wait_args = None
            for it in self.queue_manager.items:
                if (it.status or "") in ("排队中", "待重试"):
                    it.status = "已取消"
            self._render_queue(self.queue_manager.snapshot())
            self.lbl_prog.setText("已取消排队")
            self.log("已取消批量队列（尚未开始下载）", level="warn")
            return
        if self.queue_manager.is_busy:
            self.queue_manager.cancel()
            self.log("正在取消…", level="warn")
        else:
            self.lbl_prog.setText("当前没有进行中的下载")

    # ---------------- 下载信号槽 ----------------
    def _render_queue(self, snapshot: list[dict]) -> None:
        if self._closing:
            return
        self.tbl_queue.setRowCount(len(snapshot))
        for row, it in enumerate(snapshot):
            status = str(it.get("status") or "")
            vals = [
                str(row + 1),
                it.get("name") or "",
                it.get("label") or "—",
                status,
            ]
            for col, text in enumerate(vals):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                if col in (0, 2):
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 3:
                    if status == "完成":
                        cell.setForeground(QColor("#15803D"))
                    elif status.startswith("失败"):
                        cell.setForeground(QColor("#B91C1C"))
                    elif status.startswith(("跳过", "已取消")):
                        cell.setForeground(QColor("#B45309"))
                self.tbl_queue.setItem(row, col, cell)
        self._update_queue_empty()

    def _on_dl_item_started(
        self, idx: int, total: int, name: str, label: str, _session: int
    ) -> None:
        if self._closing:
            return
        self._cur_item_label = f"[{idx + 1}/{total}] {name}"
        self.prog.setRange(0, 100)
        self.prog.setValue(0)
        self.lbl_prog.setText(f"{self._cur_item_label}（{label}）")

    def _on_dl_progress(
        self, done: int, total: int, speed: float, session: int
    ) -> None:
        if self._closing:
            return
        if session and not self.queue_manager.is_current_session(session):
            return
        if total and total > 0:
            if self.prog.maximum() == 0:
                self.prog.setRange(0, 100)
            pct_f = min(100.0, done * 100.0 / total)
            self.prog.setValue(int(pct_f))
            text = (
                f"{pct_f:.1f}%　{done / 1048576:.1f} / {total / 1048576:.1f} MiB　"
                f"{speed / 1048576:.2f} MiB/s"
            )
        else:
            # 未知总大小的流（如 HLS/ffmpeg）：切为不确定脉动进度条
            if self.prog.maximum() != 0:
                self.prog.setRange(0, 0)
            text = f"{done / 1048576:.1f} MiB　{speed / 1048576:.2f} MiB/s"
        prefix = self._cur_item_label
        self.lbl_prog.setText(f"{prefix}　{text}" if prefix else text)

    def _on_dl_note(self, text: str) -> None:
        if self._closing:
            return
        self.lbl_prog.setText(text)
        self.log(text, level="info")

    def _on_single_done(self, dest: str) -> None:
        if self._closing:
            return
        self.prog.setRange(0, 100)
        self.prog.setValue(100)
        self.lbl_prog.setText(f"完成：{dest}")
        self.log(f"下载完成：{dest}", level="ok")

    def _on_single_cancelled(self) -> None:
        if self._closing:
            return
        self.prog.setRange(0, 100)
        self.prog.setValue(0)
        self.lbl_prog.setText("已取消")
        self.log("下载已取消", level="warn")

    def _on_single_failed(self, exc: Exception) -> None:
        if self._closing:
            return
        self.prog.setRange(0, 100)
        self.lbl_prog.setText("下载失败")
        msg = friendly_download_error(exc)
        first = msg.splitlines()[0]
        self.log(f"下载失败：{first}", level="err")
        self._show_error("下载失败", msg)

    def _on_batch_done(self, summary: BatchSummary) -> None:
        if self._closing:
            return
        self._cur_item_label = ""
        self.prog.setRange(0, 100)
        if summary.ok and not (summary.failed or summary.skipped or summary.cancelled):
            self.prog.setValue(100)
        msg = (
            f"批量结束：完成 {summary.ok}，失败 {summary.failed}，"
            f"跳过 {summary.skipped}，取消 {summary.cancelled}"
        )
        self.log(msg, level="ok" if not summary.failed else "warn")
        self.lbl_prog.setText(
            msg + ("　可点「重试未完成项」" if (summary.failed or summary.skipped) else "")
        )

    # ---------------- 5. 设置与引擎面板 ----------------
    def _browse_engine_path(self, name: str) -> None:
        chosen = self._ask_open_file(f"选择 {name} 可执行文件")
        if not chosen:
            return
        if name == "aria2c":
            self.ent_aria2c_path.setText(chosen)
        else:
            self.ent_ffmpeg_path.setText(chosen)
        self.redetect_engines()

    def _update_engine_ui(self) -> None:
        engines: dict[str, EngineInfo] = self.dispatcher.engines
        aria = engines.get("aria2c") or EngineInfo("aria2c", False)
        ff = engines.get("ffmpeg") or EngineInfo("ffmpeg", False)

        if aria.available:
            ver = f" v{aria.version}" if aria.version else ""
            self.lbl_aria2_status.setText(f"已检测{ver}")
            set_widget_property(self.lbl_aria2_status, "badge", "ok")
        else:
            self.lbl_aria2_status.setText("未安装（降级单流）")
            set_widget_property(self.lbl_aria2_status, "badge", "warn")

        if ff.available:
            ver = f" {ff.version}" if ff.version else ""
            self.lbl_ffmpeg_status.setText(f"已检测{ver}")
            set_widget_property(self.lbl_ffmpeg_status, "badge", "ok")
        else:
            self.lbl_ffmpeg_status.setText("未安装（HLS 仅复制命令）")
            set_widget_property(self.lbl_ffmpeg_status, "badge", "warn")

        # 设置页详情
        aria_src = _SOURCE_LABELS.get(aria.source, aria.source)
        ff_src = _SOURCE_LABELS.get(ff.source, ff.source)
        detail_lines = [
            f"aria2c：{aria.path or '未检测到（建议安装以启用多线程分段与 .aria2 续传）'}（来源：{aria_src}）",
            f"ffmpeg：{ff.path or '未检测到（安装后可一键内置下载 m3u8/HLS 视频）'}（来源：{ff_src}）",
        ]
        self.lbl_engine_detail.setText("\n".join(detail_lines))

        # 下载页顶部紧凑状态徽章
        eff_mode = (self.dispatcher.cfg or self.cfg).get("engine") or "auto"
        direct_label = (
            "内置精简单流"
            if (eff_mode == "fallback" or not aria.available)
            else f"aria2c{' ' + aria.version if aria.version else ''}"
        )
        hls_label = "ffmpeg 就绪" if ff.available else "无 ffmpeg"
        self.lbl_engine_banner.setText(f"直链：{direct_label}  |  HLS：{hls_label}")
        badge = "ok" if (aria.available and ff.available) else ("info" if (aria.available or ff.available) else "warn")
        set_widget_property(self.lbl_engine_banner, "badge", badge)

    def redetect_engines(self) -> None:
        probe_cfg = dict(self.cfg)
        probe_cfg["aria2c_path"] = self.ent_aria2c_path.text().strip()
        probe_cfg["ffmpeg_path"] = self.ent_ffmpeg_path.text().strip()
        probe_cfg["engine"] = self.cmb_engine_mode.currentData() or "auto"
        self.dispatcher.refresh_engines(probe_cfg)
        self._update_engine_ui()
        self.log(
            f"引擎检测完成：aria2c={'可用' if self.dispatcher.has_aria2c else '未安装'}，"
            f"ffmpeg={'可用' if self.dispatcher.has_ffmpeg else '未安装'}",
            level="ok",
        )

    def save_engine_settings(self) -> None:
        cfg = dict(self.cfg)
        cfg["aria2c_path"] = self.ent_aria2c_path.text().strip()
        cfg["ffmpeg_path"] = self.ent_ffmpeg_path.text().strip()
        cfg["engine"] = self.cmb_engine_mode.currentData() or "auto"
        try:
            path = save_config(cfg)
        except OSError as exc:
            self._show_error("保存失败", str(exc))
            return
        self.cfg = cfg
        self.dispatcher.refresh_engines(cfg)
        self._update_engine_ui()
        self.refresh_settings()
        self.log(f"引擎配置已保存到 {path}", level="ok")

    def refresh_settings(self) -> None:
        self.lbl_cfg_path.setText(f"配置文件：{config_path()}")
        self.lbl_cfg_token.setText(f"Token 存储：{storage_description(self.token_path)}")
        proxy = normalize_proxy(self.ent_proxy.text())
        self.lbl_cfg_proxy.setText(f"当前代理：{proxy or '直连'}")
        self.lbl_cfg_log.setText(f"运行日志：{self.log_path or '（未落盘）'}")

    def save_proxy_default(self) -> None:
        proxy = normalize_proxy(self.ent_proxy.text())
        cfg = dict(self.cfg)
        cfg["proxy"] = proxy
        try:
            path = save_config(cfg)
        except OSError as exc:
            self._show_error("保存失败", str(exc))
            return
        self.cfg = cfg
        self.client.set_proxy(proxy)
        self.refresh_settings()
        self.log(f"默认代理已保存到 {path}", level="ok")

    def clear_token(self) -> None:
        if not self._ask_yes_no(
            "确认", "确定要清除已保存的凭据（keyring 及旧版 Token 文件）吗？\n清除后需要重新登录。"
        ):
            return
        self._token_cleared = True
        try:
            removed = delete_credentials(self.token_path)
        except OSError as exc:
            self._show_error("删除失败", str(exc))
            return
        if removed:
            self.log("已清除已保存的凭据与旧版残留文件", level="warn")
        else:
            self.log("未找到已保存的凭据", level="warn")
        self._clear_client_auth()
        self._reset_signed_out_views()
        self.log("内存登录状态已清除", level="warn")
        self.refresh_settings()

    # ---------------- 退出安全收尾 ----------------
    def closeEvent(self, event) -> None:  # noqa: N802
        if self.queue_manager.is_busy:
            if not self._ask_yes_no("确认退出", "仍有下载进行中，确定要退出吗？"):
                event.ignore()
                return
            self._closing = True
            self.queue_manager.cancel()
            self.set_status("正在停止下载…")
            if self._dl_worker is not None:
                # 仅短暂等待子进程（aria2c/ffmpeg）收到终止信号，绝不长时间卡死主线程
                self._dl_worker.join(timeout=0.5)
        else:
            self._closing = True

        if self._auto_login_timer is not None:
            self._auto_login_timer.stop()
        self._queue_wait_timer.stop()

        # 无锁立即中断所有在途 HTTP 请求与 tenacity 退避，不等待后台守护线程
        close_fn = getattr(self.client, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:  # noqa: BLE001
                pass
        event.accept()


def run_app(proxy: str | None = None) -> int:
    """创建 QApplication 并启动 PySide6 主窗口。"""
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    cfg = load_config()
    eff_proxy = normalize_proxy(proxy or cfg.get("proxy"))
    client = PikPakClient(proxy=eff_proxy or None)
    win = MainWindow(client=client, cfg=cfg)
    win.show()
    return app.exec()
