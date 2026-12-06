# -*- coding: utf-8 -*-
"""PySide6 现代亮色桌面主题与 QSS 样式定义（原生高 DPI 缩放）。"""

APP_QSS = """
QMainWindow, QWidget {
    background-color: #F5F7FA;
    color: #1F2937;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}

QTabWidget::pane {
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    background-color: #F5F7FA;
    top: -1px;
}

QTabBar::tab {
    background-color: #E8EEF5;
    color: #475569;
    padding: 8px 18px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 500;
}

QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #1D4ED8;
    border: 1px solid #E2E8F0;
    border-bottom-color: #FFFFFF;
    font-weight: 600;
}

QTabBar::tab:hover:!selected {
    background-color: #DDE7F3;
}

QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    margin-top: 12px;
    padding: 14px 12px 10px 12px;
    font-weight: 600;
    color: #334155;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    background-color: #F5F7FA;
    border-radius: 4px;
}

QLabel {
    background-color: transparent;
}

QLabel[role="h1"] {
    font-size: 18px;
    font-weight: 700;
    color: #0F172A;
}

QLabel[role="subtitle"] {
    color: #64748B;
    font-size: 12px;
}

QLabel[role="path"] {
    color: #1D4ED8;
    font-weight: 600;
}

QLabel[badge="ok"] {
    background-color: #DCFCE7;
    color: #166534;
    border: 1px solid #86EFAC;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLabel[badge="warn"] {
    background-color: #FEF3C7;
    color: #92400E;
    border: 1px solid #FCD34D;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLabel[badge="info"] {
    background-color: #DBEAFE;
    color: #1E40AF;
    border: 1px solid #93C5FD;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLineEdit, QComboBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 5px 9px;
    min-height: 22px;
}

QLineEdit:focus, QComboBox:focus {
    border: 1px solid #2563EB;
}

QLineEdit:disabled, QComboBox:disabled {
    background-color: #F1F5F9;
    color: #94A3B8;
}

QPushButton {
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 6px 14px;
    min-height: 20px;
}

QPushButton:hover {
    background-color: #F8FAFC;
    border-color: #94A3B8;
}

QPushButton:pressed {
    background-color: #E2E8F0;
}

QPushButton:disabled {
    background-color: #F1F5F9;
    color: #94A3B8;
    border-color: #E2E8F0;
}

QPushButton[primary="true"] {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #1D4ED8;
    font-weight: 600;
}

QPushButton[primary="true"]:hover {
    background-color: #1D4ED8;
}

QPushButton[primary="true"]:disabled {
    background-color: #93C5FD;
    border-color: #93C5FD;
    color: #EFF6FF;
}

QPushButton[danger="true"] {
    background-color: #FEF2F2;
    color: #B91C1C;
    border: 1px solid #FECACA;
}

QPushButton[danger="true"]:hover {
    background-color: #FEE2E2;
    border-color: #FCA5A5;
}

QTableWidget {
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    gridline-color: #F1F5F9;
    selection-background-color: #DBEAFE;
    selection-color: #0F172A;
}

QHeaderView::section {
    background-color: #F1F5F9;
    color: #334155;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid #E2E8F0;
    border-right: 1px solid #E2E8F0;
    font-weight: 600;
}

QTextEdit, QPlainTextEdit, QTextBrowser {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    padding: 6px;
}

QTextEdit[mono="true"], QPlainTextEdit[mono="true"] {
    font-family: "Cascadia Mono", "Consolas", "SFMono-Regular", monospace;
    font-size: 12px;
    background-color: #FAFBFC;
}

QProgressBar {
    background-color: #E2E8F0;
    border: none;
    border-radius: 6px;
    height: 14px;
    text-align: center;
    font-size: 11px;
    color: #0F172A;
}

QProgressBar::chunk {
    background-color: #2563EB;
    border-radius: 6px;
}

QStatusBar {
    background-color: #FFFFFF;
    border-top: 1px solid #E2E8F0;
    color: #475569;
    font-size: 12px;
}

QCheckBox {
    background-color: transparent;
    spacing: 6px;
}
"""

LOG_COLORS = {
    "info": "#1F2937",
    "ok": "#15803D",
    "warn": "#B45309",
    "err": "#B91C1C",
}
