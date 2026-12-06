# -*- coding: utf-8 -*-
"""1. 连接与登录页。"""

from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


def build_conn_tab(app) -> QWidget:
    tab = QWidget()
    root = QVBoxLayout(tab)
    root.setContentsMargins(16, 14, 16, 14)
    root.setSpacing(10)

    title = QLabel("连接与登录")
    title.setProperty("role", "h1")
    root.addWidget(title)

    sub = QLabel(
        "首次使用请先用「导入 Token」或「账号密码登录」。导入 Token 可绕过登录验证码，更稳定。"
    )
    sub.setProperty("role", "subtitle")
    root.addWidget(sub)

    # --- 网络 / 代理 ---
    box_proxy = QGroupBox("网络 / 代理（建议使用代理，推荐亚洲节点，支持 HTTP 与 SOCKS5）")
    lp = QVBoxLayout(box_proxy)
    lp.setSpacing(8)
    row_p1 = QHBoxLayout()
    row_p1.addWidget(QLabel("代理地址："))
    app.ent_proxy = QLineEdit()
    app.ent_proxy.setPlaceholderText("留空 = 直连；如 http://127.0.0.1:7897 或 socks5://127.0.0.1:7897")
    app.ent_proxy.setText(app.client.proxy or app.cfg.get("proxy") or "")
    app.ent_proxy.returnPressed.connect(app.apply_proxy)
    row_p1.addWidget(app.ent_proxy, 1)

    app.btn_apply_proxy = QPushButton("应用代理")
    app.btn_apply_proxy.clicked.connect(app.apply_proxy)
    row_p1.addWidget(app.btn_apply_proxy)
    lp.addLayout(row_p1)

    row_p2 = QHBoxLayout()
    hint_p = QLabel("留空 = 直连；支持 http:// / https:// / socks5://（Clash Verge 默认 127.0.0.1:7897）")
    hint_p.setProperty("role", "subtitle")
    row_p2.addWidget(hint_p, 1)
    app.btn_test_connect = QPushButton("测试连通")
    app.btn_test_connect.clicked.connect(app.test_connect)
    row_p2.addWidget(app.btn_test_connect)
    lp.addLayout(row_p2)
    root.addWidget(box_proxy)

    # --- 方式 A：导入 refresh_token ---
    box_tok = QGroupBox("方式 A：导入 refresh_token（推荐，绕过验证码）")
    lt = QHBoxLayout(box_tok)
    app.ent_token = QLineEdit()
    app.ent_token.setEchoMode(QLineEdit.EchoMode.Password)
    app.ent_token.setPlaceholderText("粘贴从浏览器 mypikpak.com Local Storage → credentials 复制的 refresh_token")
    app.ent_token.returnPressed.connect(app.import_token)
    lt.addWidget(app.ent_token, 1)

    app.btn_toggle_token = QPushButton("显示")
    app.btn_toggle_token.clicked.connect(
        lambda: app._toggle_secret(app.ent_token, app.btn_toggle_token)
    )
    lt.addWidget(app.btn_toggle_token)

    app.btn_import_token = QPushButton("导入并登录")
    app.btn_import_token.setProperty("primary", True)
    app.btn_import_token.clicked.connect(app.import_token)
    lt.addWidget(app.btn_import_token)
    root.addWidget(box_tok)

    # --- 方式 B：账号密码 ---
    box_pwd = QGroupBox("方式 B：账号密码登录（可能触发人工验证码）")
    lw = QHBoxLayout(box_pwd)
    lw.addWidget(QLabel("账号："))
    app.ent_user = QLineEdit()
    app.ent_user.setPlaceholderText("邮箱或带国家码手机号")
    app.ent_user.returnPressed.connect(app.do_login)
    lw.addWidget(app.ent_user, 2)

    lw.addWidget(QLabel("密码："))
    app.ent_pass = QLineEdit()
    app.ent_pass.setEchoMode(QLineEdit.EchoMode.Password)
    app.ent_pass.returnPressed.connect(app.do_login)
    lw.addWidget(app.ent_pass, 2)

    app.btn_toggle_pass = QPushButton("显示")
    app.btn_toggle_pass.clicked.connect(
        lambda: app._toggle_secret(app.ent_pass, app.btn_toggle_pass)
    )
    lw.addWidget(app.btn_toggle_pass)

    app.btn_login = QPushButton("登录")
    app.btn_login.clicked.connect(app.do_login)
    lw.addWidget(app.btn_login)

    app.btn_logout = QPushButton("登出")
    app.btn_logout.clicked.connect(app.do_logout)
    lw.addWidget(app.btn_logout)
    root.addWidget(box_pwd)

    # --- 连接状态与运行日志 ---
    box_log = QGroupBox("连接状态与日志")
    ll = QVBoxLayout(box_log)
    app.txt_log = QTextEdit()
    app.txt_log.setReadOnly(True)
    app.txt_log.setProperty("mono", True)
    ll.addWidget(app.txt_log)
    root.addWidget(box_log, 1)

    return tab
