# -*- coding: utf-8 -*-
"""2. 文件浏览页。"""

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..widgets import EmptyStateStack, make_table

QUALITY_VALUES = ["best", "720", "1080p", "480", "origin"]


def build_files_tab(app) -> QWidget:
    tab = QWidget()
    root = QVBoxLayout(tab)
    root.setContentsMargins(16, 14, 16, 14)
    root.setSpacing(10)

    title = QLabel("文件浏览")
    title.setProperty("role", "h1")
    root.addWidget(title)

    # 导航工具栏
    bar = QHBoxLayout()
    app.btn_parent = QPushButton("◀ 上级")
    app.btn_parent.clicked.connect(app.go_parent)
    bar.addWidget(app.btn_parent)

    app.btn_reload = QPushButton("刷新")
    app.btn_reload.clicked.connect(app.reload_dir)
    bar.addWidget(app.btn_reload)

    app.btn_root = QPushButton("回到根目录")
    app.btn_root.clicked.connect(app.go_root)
    bar.addWidget(app.btn_root)

    app.lbl_path = QLabel("当前路径：/")
    app.lbl_path.setProperty("role", "path")
    app.lbl_path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    bar.addWidget(app.lbl_path, 1)
    root.addLayout(bar)

    # 文件表格 + 空状态容器
    app.tbl_files = make_table(
        [
            ("类型", 80, QHeaderView.ResizeMode.Fixed),
            ("名称", 0, QHeaderView.ResizeMode.Stretch),
            ("大小", 120, QHeaderView.ResizeMode.Fixed),
        ],
        multiselect=True,
    )
    app.tbl_files.itemDoubleClicked.connect(lambda _item: app.open_selected())
    app.tbl_files.itemSelectionChanged.connect(app._on_file_select)

    app.files_stack = EmptyStateStack(
        app.tbl_files,
        empty_text="尚未登录\n请先前往「连接」页导入 Token 或登录账号",
        action_text="前往「连接」页登录",
        on_action=lambda: app.tabs.setCurrentWidget(app.tab_conn),
    )
    root.addWidget(app.files_stack, 1)

    # 底部操作栏
    foot = QHBoxLayout()
    app.btn_open = QPushButton("打开 / 查看清晰度")
    app.btn_open.setProperty("primary", True)
    app.btn_open.clicked.connect(app.open_selected)
    foot.addWidget(app.btn_open)

    app.btn_batch = QPushButton("批量下载选中…")
    app.btn_batch.setProperty("primary", True)
    app.btn_batch.clicked.connect(app.batch_download)
    foot.addWidget(app.btn_batch)

    foot.addWidget(QLabel("批量清晰度："))
    app.cmb_batch_quality = QComboBox()
    app.cmb_batch_quality.addItems(QUALITY_VALUES)
    app.cmb_batch_quality.setCurrentText("best")
    foot.addWidget(app.cmb_batch_quality)

    hint = QLabel("（支持 Ctrl / Shift 多选）")
    hint.setProperty("role", "subtitle")
    foot.addWidget(hint)
    foot.addStretch(1)

    app.lbl_count = QLabel("共 0 项")
    app.lbl_count.setProperty("role", "subtitle")
    foot.addWidget(app.lbl_count)
    root.addLayout(foot)

    return tab
