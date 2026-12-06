# -*- coding: utf-8 -*-
"""PySide6 可复用 UI 控件：空状态容器、统一表格工厂、引擎状态徽章。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHeaderView,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)


def set_widget_property(widget: QWidget, name: str, value) -> None:
    """更新 Qt 动态属性并刷新样式。"""
    widget.setProperty(name, value)
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)


def make_table(
    columns: list[tuple[str, int, QHeaderView.ResizeMode]],
    *,
    multiselect: bool = False,
) -> QTableWidget:
    """构造统一样式的只读数据表。"""
    tbl = QTableWidget(0, len(columns))
    tbl.setHorizontalHeaderLabels([c[0] for c in columns])
    tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    tbl.setSelectionMode(
        QAbstractItemView.SelectionMode.ExtendedSelection
        if multiselect
        else QAbstractItemView.SelectionMode.SingleSelection
    )
    tbl.setAlternatingRowColors(True)
    tbl.setShowGrid(False)
    tbl.setWordWrap(False)
    tbl.verticalHeader().setVisible(False)
    tbl.verticalHeader().setDefaultSectionSize(30)

    header = tbl.horizontalHeader()
    header.setHighlightSections(False)
    for idx, (_title, width, mode) in enumerate(columns):
        header.setSectionResizeMode(idx, mode)
        if width > 0:
            tbl.setColumnWidth(idx, width)
    return tbl


class EmptyStateStack(QStackedWidget):
    """将主内容控件与居中空状态引导卡片组合在 QStackedWidget 中，绝不污染表格数据。"""

    def __init__(
        self,
        content: QWidget,
        empty_text: str = "",
        *,
        action_text: str | None = None,
        on_action=None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.content = content
        self.addWidget(content)

        empty_page = QFrame()
        empty_page.setStyleSheet(
            "QFrame { background-color: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 6px; }"
        )
        vbox = QVBoxLayout(empty_page)
        vbox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox.setSpacing(12)

        self.lbl_empty = QLabel(empty_text)
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        self.lbl_empty.setStyleSheet("color: #64748B; font-size: 13px; border: none;")
        vbox.addWidget(self.lbl_empty)

        self.btn_action: QPushButton | None = None
        if action_text:
            self.btn_action = QPushButton(action_text)
            self.btn_action.setProperty("primary", True)
            self.btn_action.setVisible(False)
            if on_action:
                self.btn_action.clicked.connect(on_action)
            vbox.addWidget(self.btn_action, alignment=Qt.AlignmentFlag.AlignCenter)

        self.addWidget(empty_page)
        self.setCurrentIndex(1)

    @property
    def is_showing_empty(self) -> bool:
        return self.currentIndex() == 1

    def show_content(self) -> None:
        self.setCurrentIndex(0)

    def show_empty(
        self, text: str | None = None, *, show_action: bool = False
    ) -> None:
        if text is not None:
            self.lbl_empty.setText(text)
        if self.btn_action is not None:
            self.btn_action.setVisible(show_action)
        self.setCurrentIndex(1)
