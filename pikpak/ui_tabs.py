# -*- coding: utf-8 -*-
"""主窗口 6 个标签页的界面构建函数。

将纯布局/控件装配逻辑从 MainWindow 中拆出，便于维护和阅读；
各函数在 app（MainWindow 实例）上挂载对应控件引用并绑定事件回调。
"""

import tkinter as tk
import webbrowser
from tkinter import ttk

from . import ui_theme as T

QUALITY_VALUES = ["best", "720", "1080p", "480", "origin"]


def build_conn_tab(app):
    """1. 连接页"""
    t = app.tab_conn
    tk.Label(t, text="连接与登录", font=T.F_H1, bg=T.C_BG).pack(
        anchor="w", padx=16, pady=(14, 2))
    tk.Label(t, text="首次使用请先用「导入 Token」或「账号密码登录」。"
                     "导入 Token 可绕过登录验证码，更稳定。",
             bg=T.C_BG, fg=T.C_HINT, font=T.F_SMALL).pack(anchor="w", padx=16, pady=(0, 8))

    # --- 代理 ---
    box1 = ttk.LabelFrame(t, text=" 网络 / 代理（建议使用代理，推荐亚洲节点） ")
    box1.pack(fill="x", padx=16, pady=6)
    row = tk.Frame(box1, bg=T.C_BG)
    row.pack(fill="x", padx=10, pady=(10, 2))
    tk.Label(row, text="代理地址：", bg=T.C_BG, font=T.F_BODY).pack(side="left")
    app.ent_proxy = ttk.Entry(row, font=T.F_BODY, width=40)
    app.ent_proxy.pack(side="left", fill="x", expand=True)
    # 优先反映实际生效的代理（含 --proxy 命令行值），其次配置文件，
    # 避免“客户端在走代理、但输入框为空”导致用户点“应用代理”又改回直连。
    app.ent_proxy.insert(0, app.client.proxy or app.cfg.get("proxy") or "")
    T.make_button(row, "应用代理", app.apply_proxy, width=10).pack(
        side="left", padx=(6, 0))

    row_b = tk.Frame(box1, bg=T.C_BG)
    row_b.pack(fill="x", padx=10, pady=(0, 10))
    tk.Label(row_b, text="留空 = 直连；例：http://127.0.0.1:7897"
                         "（Clash Verge 默认代理地址）",
             bg=T.C_BG, fg=T.C_HINT, font=T.F_SMALL).pack(side="left")
    app.btn_test_connect = T.make_button(row_b, "测试连通", app.test_connect, width=10)
    app.btn_test_connect.pack(side="right")

    # --- 登录方式 A：导入 token ---
    box2 = ttk.LabelFrame(t, text=" 方式 A：导入 refresh_token（推荐，绕过验证码） ")
    box2.pack(fill="x", padx=16, pady=6)
    row2 = tk.Frame(box2, bg=T.C_BG)
    row2.pack(fill="x", padx=10, pady=10)
    app.ent_token = ttk.Entry(row2, font=T.F_BODY, width=70, show="•")
    app.ent_token.pack(side="left", fill="x", expand=True)
    T.make_button(row2, "显示", lambda: app._toggle_secret(app.ent_token), width=6).pack(side="left", padx=4)
    app.btn_import_token = T.make_button(row2, "导入并登录", app.import_token, width=12, bold=True)
    app.btn_import_token.pack(side="left", padx=4)

    # --- 登录方式 B：账号密码 ---
    box3 = ttk.LabelFrame(t, text=" 方式 B：账号密码登录（可能触发验证码） ")
    box3.pack(fill="x", padx=16, pady=6)
    row3 = tk.Frame(box3, bg=T.C_BG)
    row3.pack(fill="x", padx=10, pady=10)
    tk.Label(row3, text="账号：", bg=T.C_BG, font=T.F_BODY).pack(side="left")
    app.ent_user = ttk.Entry(row3, font=T.F_BODY, width=28)
    app.ent_user.pack(side="left")
    tk.Label(row3, text="密码：", bg=T.C_BG, font=T.F_BODY).pack(side="left", padx=(12, 0))
    app.ent_pass = ttk.Entry(row3, font=T.F_BODY, width=22, show="•")
    app.ent_pass.pack(side="left")
    app.btn_login = T.make_button(row3, "登录", app.do_login, width=10)
    app.btn_login.pack(side="left", padx=(12, 4))
    T.make_button(row3, "登出", app.do_logout, width=8).pack(side="left")

    # --- 状态与日志 ---
    box4 = ttk.LabelFrame(t, text=" 连接状态 ")
    box4.pack(fill="both", expand=True, padx=16, pady=(6, 14))
    app.txt_log = tk.Text(box4, height=9, font=T.F_MONO, bg="#fbfbfb",
                          relief="solid", bd=1, wrap="word")
    app.txt_log.pack(fill="both", expand=True, padx=10, pady=10)
    app.txt_log.configure(state="disabled")


def build_files_tab(app):
    """2. 文件浏览页"""
    t = app.tab_files
    tk.Label(t, text="文件浏览", font=T.F_H1, bg=T.C_BG).pack(
        anchor="w", padx=16, pady=(14, 2))

    bar = tk.Frame(t, bg=T.C_BG)
    bar.pack(fill="x", padx=16, pady=6)
    app.btn_parent = T.make_button(bar, "◀ 上级", app.go_parent, width=8)
    app.btn_parent.pack(side="left")
    app.btn_reload = T.make_button(bar, "刷新", app.reload_dir, width=8)
    app.btn_reload.pack(side="left", padx=4)
    app.btn_root = T.make_button(bar, "回到根目录", app.go_root, width=10)
    app.btn_root.pack(side="left", padx=4)
    app.lbl_path = tk.Label(bar, text="当前路径：/", bg=T.C_BG,
                            font=T.F_BODY, fg=T.C_LINK, anchor="w")
    app.lbl_path.pack(side="left", padx=12)

    wrap, app.tv_files = T.make_tree(t, [
        ("kind", "类型", 70, "center"),
        ("name", "名称", 420, "w"),
        ("size", "大小", 110, "e"),
    ], height=15, selectmode="extended")   # 支持 Ctrl / Shift 多选批量下载
    wrap.pack(fill="both", expand=True, padx=16, pady=6)
    app.tv_files.bind("<Double-1>", lambda _e: app.open_selected())
    app.tv_files.bind("<<TreeviewSelect>>", app._on_file_select)

    # 空状态浮层（独立于 Treeview 行，不污染 get_children()）
    app._files_empty_box = tk.Frame(wrap, bg=T.C_CARD)
    app.lbl_files_empty = tk.Label(
        app._files_empty_box, text="", bg=T.C_CARD, fg=T.C_HINT,
        font=T.F_BODY, justify="center")
    app.lbl_files_empty.pack(pady=(0, 8))
    app.btn_files_goto_conn = T.make_button(
        app._files_empty_box, "前往「连接」页登录",
        lambda: app.nb.select(app.tab_conn), width=18)

    foot = tk.Frame(t, bg=T.C_BG)
    foot.pack(fill="x", padx=16, pady=(2, 14))
    app.btn_open = T.make_button(foot, "打开 / 查看清晰度", app.open_selected, width=18,
                                 bold=True)
    app.btn_open.pack(side="left")
    app.btn_batch = T.make_button(foot, "批量下载选中…", app.batch_download, width=14,
                                  bold=True)
    app.btn_batch.pack(side="left", padx=(8, 4))
    tk.Label(foot, text="清晰度：", bg=T.C_BG, font=T.F_SMALL).pack(side="left", padx=(4, 2))
    app.cmb_batch_quality = ttk.Combobox(foot, state="readonly", width=8,
                                         values=QUALITY_VALUES)
    app.cmb_batch_quality.set("best")
    app.cmb_batch_quality.pack(side="left")
    tk.Label(foot, text="（Ctrl / Shift 多选）", bg=T.C_BG,
             fg=T.C_HINT, font=T.F_SMALL).pack(side="left", padx=(6, 0))
    app.lbl_count = tk.Label(foot, text="共 0 项", bg=T.C_BG,
                             fg=T.C_HINT, font=T.F_SMALL)
    app.lbl_count.pack(side="right")


def build_quality_tab(app):
    """3. 清晰度页"""
    t = app.tab_quality
    tk.Label(t, text="清晰度档位", font=T.F_H1, bg=T.C_BG).pack(
        anchor="w", padx=16, pady=(14, 2))
    app.lbl_q_file = tk.Label(t, text="未选择文件", bg=T.C_BG,
                              fg=T.C_SUBTEXT, font=T.F_BODY)
    app.lbl_q_file.pack(anchor="w", padx=16, pady=(0, 6))

    wrap, app.tv_quality = T.make_tree(t, [
        ("idx", "#", 40, "center"),
        ("label", "清晰度", 130, "w"),
        ("height", "高度", 70, "center"),
        ("origin", "原始", 60, "center"),
        ("default", "默认", 60, "center"),
        ("hasurl", "有链接", 70, "center"),
        ("expire", "过期时间", 190, "center"),
    ], height=12)
    wrap.pack(fill="both", expand=True, padx=16, pady=6)
    app.tv_quality.tag_configure("pick", background=T.C_SELECT)
    app.lbl_quality_empty = tk.Label(
        wrap, text="", bg=T.C_CARD, fg=T.C_HINT,
        font=T.F_BODY, justify="center")

    hint = tk.Label(t, text="提示：优先选 720p。若某档「有链接」为否，说明该档不可用"
                            "（可能需要会员或未转码）。",
                    bg=T.C_BG, fg=T.C_HINT, font=T.F_SMALL, justify="left")
    hint.pack(anchor="w", padx=16, pady=(0, 6))

    foot = tk.Frame(t, bg=T.C_BG)
    foot.pack(fill="x", padx=16, pady=(2, 14))
    app.lbl_origin = tk.Label(foot, text="", bg=T.C_BG, fg=T.C_SUBTEXT,
                              font=T.F_SMALL, anchor="w")
    app.lbl_origin.pack(side="left")


def build_download_tab(app):
    """4. 下载页"""
    t = app.tab_download
    tk.Label(t, text="下载", font=T.F_H1, bg=T.C_BG).pack(
        anchor="w", padx=16, pady=(10, 2))
    app.lbl_d_file = tk.Label(t, text="未选择文件", bg=T.C_BG,
                              fg=T.C_SUBTEXT, font=T.F_BODY)
    app.lbl_d_file.pack(anchor="w", padx=16, pady=(0, 6))

    # 清晰度选择
    box = ttk.LabelFrame(t, text=" 选择清晰度 ")
    box.pack(fill="x", padx=16, pady=6)
    row = tk.Frame(box, bg=T.C_BG)
    row.pack(fill="x", padx=10, pady=8)
    tk.Label(row, text="清晰度：", bg=T.C_BG, font=T.F_BODY).pack(side="left")
    app.cmb_quality = ttk.Combobox(row, state="readonly", width=16,
                                   values=QUALITY_VALUES)
    # 默认 best = 「有链接的最高清晰度」（pick_media 会跳过无链接的档位）
    app.cmb_quality.set("best")
    app.cmb_quality.pack(side="left")
    T.make_button(row, "取链接", app.fetch_link, width=10, bold=True).pack(side="left", padx=8)
    app.lbl_picked = tk.Label(row, text="尚未取链接", bg=T.C_BG,
                              fg=T.C_HINT, font=T.F_SMALL)
    app.lbl_picked.pack(side="left", padx=12)

    # 下载工具命令
    box2 = ttk.LabelFrame(t, text=" 下载命令（复制后到对应工具执行） ")
    box2.pack(fill="x", padx=16, pady=6)
    app.cmb_tool = ttk.Combobox(box2, state="readonly", width=14,
                                values=["IDM", "Gopeed", "aria2c", "ffmpeg"])
    app.cmb_tool.set("IDM")
    app.cmb_tool.pack(anchor="w", padx=10, pady=(8, 4))
    app.cmb_tool.bind("<<ComboboxSelected>>", lambda _e: app._refresh_cmd_text())
    app.txt_cmd = tk.Text(box2, height=4, font=T.F_MONO, wrap="word",
                          bg="#fbfbfb", relief="solid", bd=1)
    app.txt_cmd.pack(fill="both", expand=True, padx=10, pady=(0, 6))
    brow = tk.Frame(box2, bg=T.C_BG)
    brow.pack(fill="x", padx=10, pady=(0, 10))
    T.make_button(brow, "复制命令", app.copy_cmd, width=12).pack(side="left")

    # 内置下载
    box3 = ttk.LabelFrame(t, text=" 内置下载（带进度） ")
    box3.pack(fill="x", padx=16, pady=(6, 14))
    row3 = tk.Frame(box3, bg=T.C_BG)
    row3.pack(fill="x", padx=10, pady=8)
    app.chk_proxy = tk.BooleanVar(value=False)
    ttk.Checkbutton(row3, text="走代理下载", variable=app.chk_proxy).pack(side="left")
    app.chk_resume = tk.BooleanVar(value=True)
    ttk.Checkbutton(row3, text="断点续传", variable=app.chk_resume).pack(
        side="left", padx=(14, 0))
    tk.Label(row3, text="并发线程：", bg=T.C_BG, font=T.F_BODY).pack(side="left", padx=(10, 2))
    app.cmb_threads = ttk.Combobox(row3, state="readonly", width=4,
                                   values=["1", "2", "4"])
    # 实测默认 2 线程最优：1 线程偏慢，8 线程会被 CDN 以 503 限流
    app.cmb_threads.set("2")
    app.cmb_threads.pack(side="left")
    T.make_button(row3, "下载到…", app.start_download, width=12, bold=True).pack(side="left", padx=8)
    T.make_button(row3, "取消", app.cancel_download, width=8).pack(side="left")
    T.make_button(row3, "重试未完成项", app.retry_failed, width=13).pack(
        side="left", padx=(6, 0))
    app.prog = ttk.Progressbar(box3, mode="determinate", maximum=100)
    app.prog.pack(fill="x", padx=10, pady=(0, 4))
    app.lbl_prog = tk.Label(box3, text="", bg=T.C_BG, fg=T.C_SUBTEXT,
                            font=T.F_SMALL, anchor="w")
    app.lbl_prog.pack(fill="x", padx=10, pady=(0, 10))

    # 下载队列（文件浏览页多选视频后「批量下载选中…」）
    box4 = ttk.LabelFrame(t, text=" 下载队列（可在文件浏览页选择批量清晰度） ")
    box4.pack(fill="both", expand=True, padx=16, pady=(6, 14))
    wrap_q, app.tv_queue = T.make_tree(box4, [
        ("idx", "#", 40, "center"),
        ("name", "文件", 300, "w"),
        ("label", "清晰度", 90, "center"),
        ("status", "状态", 220, "w"),
    ], height=4)
    wrap_q.pack(fill="both", expand=True, padx=10, pady=(6, 8))
    app.lbl_queue_empty = tk.Label(
        wrap_q,
        text="下载队列为空\n可在「文件浏览」页按 Ctrl / Shift 多选视频后点击「批量下载选中…」",
        bg=T.C_CARD, fg=T.C_HINT, font=T.F_SMALL, justify="center")


def build_settings_tab(app, app_name: str, app_version: str):
    """5. 设置页"""
    t = app.tab_settings
    tk.Label(t, text="设置", font=T.F_H1, bg=T.C_BG).pack(
        anchor="w", padx=16, pady=(14, 2))

    box = ttk.LabelFrame(t, text=" 本地配置 ")
    box.pack(fill="x", padx=16, pady=6)
    app.lbl_cfg_path = tk.Label(box, text="", bg=T.C_BG, fg=T.C_SUBTEXT,
                                font=T.F_SMALL, anchor="w", justify="left")
    app.lbl_cfg_path.pack(fill="x", padx=10, pady=(10, 2))
    app.lbl_cfg_token = tk.Label(box, text="", bg=T.C_BG, fg=T.C_SUBTEXT,
                                 font=T.F_SMALL, anchor="w")
    app.lbl_cfg_token.pack(fill="x", padx=10, pady=2)
    app.lbl_cfg_proxy = tk.Label(box, text="", bg=T.C_BG, fg=T.C_SUBTEXT,
                                 font=T.F_SMALL, anchor="w")
    app.lbl_cfg_proxy.pack(fill="x", padx=10, pady=2)
    app.lbl_cfg_log = tk.Label(box, text="", bg=T.C_BG, fg=T.C_SUBTEXT,
                               font=T.F_SMALL, anchor="w")
    app.lbl_cfg_log.pack(fill="x", padx=10, pady=(2, 10))

    box2 = ttk.LabelFrame(t, text=" 操作 ")
    box2.pack(fill="x", padx=16, pady=6)
    row = tk.Frame(box2, bg=T.C_BG)
    row.pack(fill="x", padx=10, pady=10)
    T.make_button(row, "保存当前代理为默认", app.save_proxy_default, width=20).pack(side="left")
    T.make_button(row, "清除已保存的 Token", app.clear_token, width=20).pack(side="left", padx=8)
    T.make_button(row, "刷新配置显示", app.refresh_settings, width=14).pack(side="left")

    box3 = ttk.LabelFrame(t, text=" 关于 ")
    box3.pack(fill="both", expand=True, padx=16, pady=(6, 14))
    about = (
        f"{app_name} v{app_version}\n\n"
        "· 用途：取 PikPak「转码版」直链（默认有链接的最高清晰度，如 720p），"
        "体积远小于原始文件。\n"
        "· 支持多选批量排队下载、断点续传、失败自动重试；"
        "纯 Python 标准库实现，零第三方依赖。\n"
        "· 网络：建议使用代理（推荐亚洲节点）；直连受阻时程序会自动重试并轮换通路。\n"
        "· 转码链接带签名时效（约几十分钟），过期后重新「取链接」"
        "或点「重试未完成项」。\n"
        "· Token 加密保存在本机 ~/.pikpak/，请勿外传；首次使用见「登录指南」页。"
    )
    tk.Label(box3, text=about, bg=T.C_BG, fg=T.C_SUBTEXT, font=T.F_SMALL,
             justify="left", anchor="w").pack(fill="x", padx=12, pady=12)


def build_guide_tab(app):
    """6. 登录指南页（纯展示只读排版）"""
    t = app.tab_guide
    page_w = min(820, max(520, app.winfo_screenwidth() - 200))
    paper = tk.Frame(t, width=page_w, bg="#ffffff",
                     highlightbackground=T.C_BORDER, highlightthickness=1)
    paper.pack(side="top", anchor="n", fill="y", expand=True, pady=18)

    txt = tk.Text(paper, bg="#ffffff", relief="flat", bd=0, wrap="word",
                  font=T.F_BODY, padx=30, pady=22, cursor="arrow",
                  highlightthickness=0)
    txt.pack(side="left", fill="both", expand=True)
    app.txt_guide = txt

    # 页面固定不滚动：内容一屏放得下，滚轮误触反而让版面「跳走」
    txt.bind("<MouseWheel>", lambda _e: "break")
    txt.bind("<Shift-MouseWheel>", lambda _e: "break")

    txt.tag_configure("h1", font=(T.FONT, 16, "bold"),
                      foreground=T.C_TEXT, spacing3=10)
    txt.tag_configure("h2", font=(T.FONT, 12, "bold"),
                      foreground=T.C_LINK, spacing1=18, spacing3=6)
    txt.tag_configure("body", font=T.F_BODY, foreground="#333333",
                      spacing3=8)
    txt.tag_configure("step", font=T.F_BODY, foreground="#333333",
                      spacing3=7, lmargin1=30, lmargin2=30)
    txt.tag_configure("num", font=(T.FONT, 10, "bold"),
                      foreground=T.C_LINK)
    txt.tag_configure("b", font=(T.FONT, 10, "bold"), foreground=T.C_TEXT)
    txt.tag_configure("note", font=T.F_BODY, foreground=T.C_SUBTEXT,
                      spacing1=14, spacing3=8)
    txt.tag_configure("link", font=T.F_BODY, foreground=T.C_LINK,
                      underline=1)

    def line(segs, base="body"):
        """segs：字符串或 (文本, 附加标签) 的列表；行末自动换行"""
        for seg in segs:
            if isinstance(seg, tuple):
                txt.insert("end", seg[0], (base, seg[1]))
            else:
                txt.insert("end", seg, base)
        txt.insert("end", "\n", base)

    line(["第一次使用：登录（只需一次）"], "h1")
    hr = tk.Frame(txt, bg=T.C_BORDER, height=1, width=max(240, page_w - 80))
    txt.window_create("end", window=hr)
    txt.insert("end", "\n", "body")
    line(["打开 ", ("「连接」", "b"), " 页，有两种方式。"])
    line(["方式 A：导入 Token（推荐，绕过验证码）"], "h2")
    line([("1.", "num"), "  浏览器登录 ", ("mypikpak.com", "link")], "step")
    line([("2.", "num"), "  按 F12 → Application（应用）"], "step")
    line([("3.", "num"), "  左侧 Local Storage → 点开 https://mypikpak.com"],
         "step")
    line([("4.", "num"), "  找到 credentials 这一项，在里面搜 refresh_token，"
          "复制它的值"], "step")
    line([("5.", "num"), "  回到程序，粘贴到「方式 A」的输入框 → 点 ",
          ("「导入并登录」", "b")], "step")
    line(["成功后会提示 Token 导入成功，user_id=... 。"])
    line([("注意：", "b"), "导入前请关闭浏览器里已登录的 PikPak 页面"
          "和 PikPak 官方客户端，避免它们再次刷新把 token 抢走。"], "note")
    line(["方式 B：账号密码登录"], "h2")
    line(["在「方式 B」填账号（邮箱/手机号）和密码 → 点「登录」。"])
    line(["PikPak 目前对密码登录常要求", ("人工验证码", "b"),
          "，脚本没有验证码界面，遇到报错 "
          "captcha_invalid ... result:review 就改用",
          ("方式 A", "b"), "。"], "note")

    def _open_site(_e=None):
        try:
            webbrowser.open("https://mypikpak.com")
        except Exception:                    # noqa: BLE001
            pass

    txt.tag_bind("link", "<Button-1>", _open_site)
    txt.tag_bind("link", "<Enter>", lambda _e: txt.configure(cursor="hand2"))
    txt.tag_bind("link", "<Leave>", lambda _e: txt.configure(cursor="arrow"))
    txt.configure(state="disabled")
