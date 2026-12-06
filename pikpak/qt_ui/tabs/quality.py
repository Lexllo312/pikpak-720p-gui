# -*- coding: utf-8 -*-
"""3. 清晰度档位页。"""

from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..widgets import EmptyStateStack, make_table


def build_quality_tab(app) -> QWidget:
    tab = QWidget()
    root = QVBoxLayout(tab)
    root.setContentsMargins(16, 14, 16, 14)
    root.setSpacing(10)

    title = QLabel("清晰度档位")
    title.setProperty("role", "h1")
    root.addWidget(title)

    app.lbl_q_file = QLabel("未选择文件")
    app.lbl_q_file.setProperty("role", "subtitle")
    app.lbl_q_file.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    root.addWidget(app.lbl_q_file)

    app.tbl_quality = make_table(
        [
            ("#", 44, QHeaderView.ResizeMode.Fixed),
            ("清晰度", 140, QHeaderView.ResizeMode.Interactive),
            ("高度", 74, QHeaderView.ResizeMode.Fixed),
            ("原始", 64, QHeaderView.ResizeMode.Fixed),
            ("默认", 64, QHeaderView.ResizeMode.Fixed),
            ("有链接", 74, QHeaderView.ResizeMode.Fixed),
            ("过期时间", 0, QHeaderView.ResizeMode.Stretch),
        ],
        multiselect=False,
    )
    app.tbl_quality.itemDoubleClicked.connect(lambda _item: app.pick_quality_row_and_go())

    app.quality_stack = EmptyStateStack(
        app.tbl_quality,
        empty_text="尚未选择视频\n请先在「文件浏览」页双击或选中视频并点击「打开 / 查看清晰度」",
    )
    root.addWidget(app.quality_stack, 1)

    hint = QLabel(
        "提示：优先选 720p。若某档「有链接」为否，说明该档不可用（可能需要会员或未转码）。双击可用档位可直接跳转下载。"
    )
    hint.setProperty("role", "subtitle")
    hint.setWordWrap(True)
    root.addWidget(hint)

    foot = QHBoxLayout()
    app.lbl_origin = QLabel("")
    app.lbl_origin.setProperty("role", "subtitle")
    foot.addWidget(app.lbl_origin, 1)

    app.btn_goto_download = QPushButton("前往「下载」页 →")
    app.btn_goto_download.setProperty("primary", True)
    app.btn_goto_download.clicked.connect(
        lambda: app.tabs.setCurrentWidget(app.tab_download)
    )
    foot.addWidget(app.btn_goto_download)
    root.addLayout(foot)

    return tab
