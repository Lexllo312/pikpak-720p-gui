# -*- coding: utf-8 -*-
"""4. 下载与批量队列页。"""

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..widgets import EmptyStateStack, make_table
from .files import QUALITY_VALUES


def build_download_tab(app) -> QWidget:
    tab = QWidget()
    root = QVBoxLayout(tab)
    root.setContentsMargins(16, 10, 16, 10)
    root.setSpacing(6)

    head_row = QHBoxLayout()
    title = QLabel("下载")
    title.setProperty("role", "h1")
    head_row.addWidget(title)
    head_row.addStretch(1)
    app.lbl_engine_banner = QLabel("正在检测下载引擎…")
    app.lbl_engine_banner.setProperty("badge", "info")
    head_row.addWidget(app.lbl_engine_banner)
    root.addLayout(head_row)

    app.lbl_d_file = QLabel("未选择文件")
    app.lbl_d_file.setProperty("role", "subtitle")
    app.lbl_d_file.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    root.addWidget(app.lbl_d_file)

    # --- 选择清晰度 ---
    box_q = QGroupBox("选择清晰度")
    rq = QHBoxLayout(box_q)
    rq.setContentsMargins(10, 8, 10, 8)
    rq.addWidget(QLabel("清晰度："))
    app.cmb_quality = QComboBox()
    app.cmb_quality.addItems(QUALITY_VALUES)
    app.cmb_quality.setCurrentText("best")
    rq.addWidget(app.cmb_quality)

    app.btn_fetch_link = QPushButton("取链接")
    app.btn_fetch_link.setProperty("primary", True)
    app.btn_fetch_link.clicked.connect(app.fetch_link)
    rq.addWidget(app.btn_fetch_link)

    app.lbl_picked = QLabel("尚未取链接")
    app.lbl_picked.setProperty("role", "subtitle")
    app.lbl_picked.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    rq.addWidget(app.lbl_picked, 1)
    root.addWidget(box_q)

    # --- 外部工具命令 ---
    box_cmd = QGroupBox("下载命令（可复制到外部工具执行）")
    lc = QVBoxLayout(box_cmd)
    lc.setContentsMargins(10, 8, 10, 8)
    lc.setSpacing(6)
    rc_top = QHBoxLayout()
    rc_top.addWidget(QLabel("工具："))
    app.cmb_tool = QComboBox()
    app.cmb_tool.addItems(["IDM", "Gopeed", "aria2c", "ffmpeg"])
    app.cmb_tool.setCurrentText("IDM")
    app.cmb_tool.currentTextChanged.connect(lambda _t: app._refresh_cmd_text())
    rc_top.addWidget(app.cmb_tool)
    app.btn_copy_cmd = QPushButton("复制命令")
    app.btn_copy_cmd.clicked.connect(app.copy_cmd)
    rc_top.addWidget(app.btn_copy_cmd)
    rc_top.addStretch(1)
    lc.addLayout(rc_top)

    app.txt_cmd = QPlainTextEdit()
    app.txt_cmd.setProperty("mono", True)
    app.txt_cmd.setFixedHeight(74)
    lc.addWidget(app.txt_cmd)
    root.addWidget(box_cmd)

    # --- 内置一键下载 ---
    box_dl = QGroupBox("内置下载（直链优先 aria2c / 缺失降级精简单流；HLS 自动调用 ffmpeg）")
    ld = QVBoxLayout(box_dl)
    ld.setContentsMargins(10, 8, 10, 8)
    ld.setSpacing(8)

    rd = QHBoxLayout()
    rd.setSpacing(10)
    app.chk_proxy = QCheckBox("走代理下载")
    app.chk_proxy.setChecked(False)
    rd.addWidget(app.chk_proxy)

    app.chk_resume = QCheckBox("断点续传")
    app.chk_resume.setChecked(True)
    rd.addWidget(app.chk_resume)

    rd.addWidget(QLabel("并发线程："))
    app.cmb_threads = QComboBox()
    app.cmb_threads.addItems(["1", "2", "4"])
    app.cmb_threads.setCurrentText("2")
    rd.addWidget(app.cmb_threads)

    app.btn_start_dl = QPushButton("下载到…")
    app.btn_start_dl.setProperty("primary", True)
    app.btn_start_dl.clicked.connect(app.start_download)
    rd.addWidget(app.btn_start_dl)

    app.btn_cancel_dl = QPushButton("取消")
    app.btn_cancel_dl.clicked.connect(app.cancel_download)
    rd.addWidget(app.btn_cancel_dl)

    app.btn_retry_failed = QPushButton("重试未完成项")
    app.btn_retry_failed.clicked.connect(app.retry_failed)
    rd.addWidget(app.btn_retry_failed)
    rd.addStretch(1)
    ld.addLayout(rd)

    app.prog = QProgressBar()
    app.prog.setRange(0, 100)
    app.prog.setValue(0)
    app.prog.setTextVisible(False)
    ld.addWidget(app.prog)

    app.lbl_prog = QLabel("")
    app.lbl_prog.setProperty("role", "subtitle")
    app.lbl_prog.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    ld.addWidget(app.lbl_prog)
    root.addWidget(box_dl)

    # --- 批量下载队列 ---
    box_queue = QGroupBox("下载队列（文件浏览页多选后点击「批量下载选中…」）")
    lq = QVBoxLayout(box_queue)
    lq.setContentsMargins(10, 8, 10, 8)
    app.tbl_queue = make_table(
        [
            ("#", 42, QHeaderView.ResizeMode.Fixed),
            ("文件", 280, QHeaderView.ResizeMode.Stretch),
            ("清晰度", 90, QHeaderView.ResizeMode.Fixed),
            ("状态", 250, QHeaderView.ResizeMode.Interactive),
        ],
        multiselect=False,
    )
    app.queue_stack = EmptyStateStack(
        app.tbl_queue,
        empty_text="下载队列为空\n可在「文件浏览」页按 Ctrl / Shift 多选视频后点击「批量下载选中…」",
    )
    lq.addWidget(app.queue_stack)
    root.addWidget(box_queue, 1)

    return tab
