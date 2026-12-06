# -*- coding: utf-8 -*-
"""PySide6 现代亮色桌面主题与 QSS 样式定义（原生高 DPI 缩放）。"""

from pathlib import Path

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def _asset_url(filename: str) -> str:
    return (_ASSETS_DIR / filename).as_posix()


def build_qss() -> str:
    check_svg = _asset_url("check.svg")
    chevron_svg = _asset_url("chevron_down.svg")
    return f"""
QMainWindow, QWidget {{
    background-color: #F5F7FA;
    color: #1F2937;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}}

QTabWidget::pane {{
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    background-color: #F5F7FA;
    top: -1px;
}}

QTabBar::tab {{
    background-color: #E8EEF5;
    color: #475569;
    padding: 8px 18px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 500;
}}

QTabBar::tab:selected {{
    background-color: #FFFFFF;
    color: #1D4ED8;
    border: 1px solid #E2E8F0;
    border-bottom-color: #FFFFFF;
    font-weight: 600;
}}

QTabBar::tab:hover:!selected {{
    background-color: #DDE7F3;
}}

QGroupBox {{
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    margin-top: 11px;
    padding: 12px 12px 10px 12px;
    font-weight: 600;
    color: #334155;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    background-color: #F5F7FA;
    border-radius: 4px;
}}

QLabel {{
    background-color: transparent;
}}

QLabel[role="h1"] {{
    font-size: 18px;
    font-weight: 700;
    color: #0F172A;
}}

QLabel[role="subtitle"] {{
    color: #64748B;
    font-size: 12px;
}}

QLabel[role="path"] {{
    color: #1D4ED8;
    font-weight: 600;
}}

QLabel[badge="ok"] {{
    background-color: #DCFCE7;
    color: #166534;
    border: 1px solid #86EFAC;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel[badge="warn"] {{
    background-color: #FEF3C7;
    color: #92400E;
    border: 1px solid #FCD34D;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel[badge="info"] {{
    background-color: #DBEAFE;
    color: #1E40AF;
    border: 1px solid #93C5FD;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QLineEdit {{
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 5px 9px;
    min-height: 22px;
}}

QLineEdit:focus {{
    border: 1px solid #2563EB;
}}

QLineEdit:disabled {{
    background-color: #F1F5F9;
    color: #94A3B8;
}}

QComboBox {{
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 5px 28px 5px 10px;
    min-height: 22px;
}}

QComboBox:hover {{
    border-color: #94A3B8;
}}

QComboBox:focus, QComboBox:on {{
    border: 1px solid #2563EB;
}}

QComboBox:disabled {{
    background-color: #F1F5F9;
    color: #94A3B8;
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    background: transparent;
}}

QComboBox::down-arrow {{
    image: url("{chevron_svg}");
    width: 12px;
    height: 12px;
}}

QComboBox QAbstractItemView {{
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 4px;
    selection-background-color: #DBEAFE;
    selection-color: #0F172A;
    outline: 0;
}}

QCheckBox {{
    background-color: transparent;
    spacing: 7px;
    color: #1F2937;
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1.5px solid #94A3B8;
    border-radius: 4px;
    background-color: #FFFFFF;
}}

QCheckBox::indicator:hover {{
    border-color: #2563EB;
}}

QCheckBox::indicator:checked {{
    background-color: #2563EB;
    border-color: #2563EB;
    image: url("{check_svg}");
}}

QCheckBox::indicator:disabled {{
    background-color: #F1F5F9;
    border-color: #CBD5E1;
}}

QPushButton {{
    background-color: #FFFFFF;
    color: #1E293B;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 6px 14px;
    min-height: 20px;
}}

QPushButton:hover {{
    background-color: #F8FAFC;
    border-color: #94A3B8;
}}

QPushButton:pressed {{
    background-color: #E2E8F0;
}}

QPushButton:disabled {{
    background-color: #F1F5F9;
    color: #94A3B8;
    border-color: #E2E8F0;
}}

QPushButton[primary="true"] {{
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #1D4ED8;
    font-weight: 600;
}}

QPushButton[primary="true"]:hover {{
    background-color: #1D4ED8;
}}

QPushButton[primary="true"]:disabled {{
    background-color: #93C5FD;
    border-color: #93C5FD;
    color: #EFF6FF;
}}

QPushButton[danger="true"] {{
    background-color: #FEF2F2;
    color: #B91C1C;
    border: 1px solid #FECACA;
}}

QPushButton[danger="true"]:hover {{
    background-color: #FEE2E2;
    border-color: #FCA5A5;
}}

QTableWidget {{
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    gridline-color: #F1F5F9;
    selection-background-color: #DBEAFE;
    selection-color: #0F172A;
    outline: 0;
}}

QTableWidget::item {{
    padding: 0 8px;
}}

QHeaderView::section {{
    background-color: #F1F5F9;
    color: #334155;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid #E2E8F0;
    border-right: 1px solid #E2E8F0;
    font-weight: 600;
}}

QTextEdit, QPlainTextEdit, QTextBrowser {{
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 6px;
    padding: 6px 8px;
}}

QTextEdit[mono="true"], QPlainTextEdit[mono="true"] {{
    font-family: "Cascadia Mono", "Consolas", "SFMono-Regular", monospace;
    font-size: 12px;
    background-color: #FAFBFC;
}}

QProgressBar {{
    background-color: #E2E8F0;
    border: none;
    border-radius: 5px;
    min-height: 10px;
    max-height: 10px;
}}

QProgressBar::chunk {{
    background-color: #2563EB;
    border-radius: 5px;
}}

QStatusBar {{
    background-color: #FFFFFF;
    border-top: 1px solid #E2E8F0;
    color: #475569;
    font-size: 12px;
}}

QStatusBar::item {{
    border: none;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px 0;
}}

QScrollBar::handle:vertical {{
    background: #CBD5E1;
    border-radius: 4px;
    min-height: 24px;
    margin: 0 2px;
}}

QScrollBar::handle:vertical:hover {{
    background: #94A3B8;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}
"""


APP_QSS = build_qss()

LOG_COLORS = {
    "info": "#1F2937",
    "ok": "#15803D",
    "warn": "#B45309",
    "err": "#B91C1C",
}
