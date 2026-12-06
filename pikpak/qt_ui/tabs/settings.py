# -*- coding: utf-8 -*-
"""5. 设置页：引擎检测与路径配置面板、本地配置与凭据管理、关于。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


def build_settings_tab(app, app_name: str, app_version: str) -> QWidget:
    tab = QWidget()
    root = QVBoxLayout(tab)
    root.setContentsMargins(16, 14, 16, 14)
    root.setSpacing(10)

    title = QLabel("设置")
    title.setProperty("role", "h1")
    root.addWidget(title)

    # --- v2.0 外部下载引擎检测与配置面板 ---
    box_eng = QGroupBox("下载引擎检测与自定义路径（优先级：配置路径 > 环境变量 > ./bin/ > PATH）")
    ge = QGridLayout(box_eng)
    ge.setHorizontalSpacing(8)
    ge.setVerticalSpacing(8)

    # aria2c 行
    ge.addWidget(QLabel("aria2c（直链多线程）："), 0, 0)
    app.lbl_aria2_status = QLabel("检测中…")
    app.lbl_aria2_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
    app.lbl_aria2_status.setProperty("badge", "info")
    ge.addWidget(app.lbl_aria2_status, 0, 1)
    app.ent_aria2c_path = QLineEdit(app.cfg.get("aria2c_path") or "")
    app.ent_aria2c_path.setPlaceholderText("留空自动探测；可指定 aria2c 可执行文件完整路径")
    app.ent_aria2c_path.returnPressed.connect(app.redetect_engines)
    ge.addWidget(app.ent_aria2c_path, 0, 2)
    app.btn_browse_aria2c = QPushButton("浏览…")
    app.btn_browse_aria2c.clicked.connect(lambda: app._browse_engine_path("aria2c"))
    ge.addWidget(app.btn_browse_aria2c, 0, 3)

    # ffmpeg 行
    ge.addWidget(QLabel("ffmpeg（HLS / m3u8）："), 1, 0)
    app.lbl_ffmpeg_status = QLabel("检测中…")
    app.lbl_ffmpeg_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
    app.lbl_ffmpeg_status.setProperty("badge", "info")
    ge.addWidget(app.lbl_ffmpeg_status, 1, 1)
    app.ent_ffmpeg_path = QLineEdit(app.cfg.get("ffmpeg_path") or "")
    app.ent_ffmpeg_path.setPlaceholderText("留空自动探测；可指定 ffmpeg 可执行文件完整路径")
    app.ent_ffmpeg_path.returnPressed.connect(app.redetect_engines)
    ge.addWidget(app.ent_ffmpeg_path, 1, 2)
    app.btn_browse_ffmpeg = QPushButton("浏览…")
    app.btn_browse_ffmpeg.clicked.connect(lambda: app._browse_engine_path("ffmpeg"))
    ge.addWidget(app.btn_browse_ffmpeg, 1, 3)

    # 引擎策略与操作按钮行
    row_eng_ctrl = QHBoxLayout()
    row_eng_ctrl.addWidget(QLabel("直链下载策略："))
    app.cmb_engine_mode = QComboBox()
    app.cmb_engine_mode.addItem("自动（优先 aria2c，缺失降级内置单流）", "auto")
    app.cmb_engine_mode.addItem("仅使用内置精简单流（httpx）", "fallback")
    app.cmb_engine_mode.addItem("优先 aria2c", "aria2c")
    cur_mode = app.cfg.get("engine") or "auto"
    idx = app.cmb_engine_mode.findData(cur_mode)
    app.cmb_engine_mode.setCurrentIndex(idx if idx >= 0 else 0)
    row_eng_ctrl.addWidget(app.cmb_engine_mode)

    app.btn_redetect_engines = QPushButton("重新检测")
    app.btn_redetect_engines.clicked.connect(app.redetect_engines)
    row_eng_ctrl.addWidget(app.btn_redetect_engines)

    app.btn_save_engines = QPushButton("保存引擎配置")
    app.btn_save_engines.setProperty("primary", True)
    app.btn_save_engines.clicked.connect(app.save_engine_settings)
    row_eng_ctrl.addWidget(app.btn_save_engines)
    row_eng_ctrl.addStretch(1)
    ge.addLayout(row_eng_ctrl, 2, 0, 1, 4)

    app.lbl_engine_detail = QLabel("")
    app.lbl_engine_detail.setProperty("role", "subtitle")
    app.lbl_engine_detail.setWordWrap(True)
    ge.addWidget(app.lbl_engine_detail, 3, 0, 1, 4)
    ge.setColumnStretch(2, 1)
    root.addWidget(box_eng)

    # --- 本地配置与凭据 ---
    box_cfg = QGroupBox("本地配置与安全凭据")
    lc = QVBoxLayout(box_cfg)
    lc.setSpacing(4)
    app.lbl_cfg_path = QLabel("")
    app.lbl_cfg_path.setProperty("role", "subtitle")
    lc.addWidget(app.lbl_cfg_path)
    app.lbl_cfg_token = QLabel("")
    app.lbl_cfg_token.setProperty("role", "subtitle")
    lc.addWidget(app.lbl_cfg_token)
    app.lbl_cfg_proxy = QLabel("")
    app.lbl_cfg_proxy.setProperty("role", "subtitle")
    lc.addWidget(app.lbl_cfg_proxy)
    app.lbl_cfg_log = QLabel("")
    app.lbl_cfg_log.setProperty("role", "subtitle")
    lc.addWidget(app.lbl_cfg_log)

    row_act = QHBoxLayout()
    app.btn_save_proxy = QPushButton("保存当前代理为默认")
    app.btn_save_proxy.clicked.connect(app.save_proxy_default)
    row_act.addWidget(app.btn_save_proxy)

    app.btn_clear_token = QPushButton("清除已保存的 Token")
    app.btn_clear_token.setProperty("danger", True)
    app.btn_clear_token.clicked.connect(app.clear_token)
    row_act.addWidget(app.btn_clear_token)

    app.btn_refresh_settings = QPushButton("刷新配置显示")
    app.btn_refresh_settings.clicked.connect(app.refresh_settings)
    row_act.addWidget(app.btn_refresh_settings)
    row_act.addStretch(1)
    lc.addLayout(row_act)
    root.addWidget(box_cfg)

    # --- 关于 ---
    box_about = QGroupBox("关于")
    la = QVBoxLayout(box_about)
    about = QLabel(
        f"<b>{app_name} v{app_version}</b><br><br>"
        "· 用途：提取 PikPak「转码版」直链（默认有链接的最高清晰度，如 720p），体积远小于原始文件。<br>"
        "· 引擎：直链优先调用本机 aria2c（原生多线程续传），HLS/m3u8 原生调用 ffmpeg 一键解密合并；未装 aria2c 时自动降级内置 httpx 精简单流引擎。<br>"
        "· 架构：PySide6 (Qt6) 高 DPI 界面 + httpx (HTTP/SOCKS5) + tenacity 重试 + keyring 系统密钥环存储（自动迁移 v1.0 Token）。<br>"
        "· 队列：全局单下载位防 503 限流；批量自动第 2 轮遇 401/403/404/410 自动刷新过期链，链路抖动保留原链续传。"
    )
    about.setWordWrap(True)
    about.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
    about.setProperty("role", "subtitle")
    la.addWidget(about, 1)
    root.addWidget(box_about, 1)

    return tab
