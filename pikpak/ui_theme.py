# -*- coding: utf-8 -*-
"""Tkinter 界面样式常量与通用控件工厂。

风格：Windows 经典控件风（系统原生外观），与系统主题一致。
"""

import tkinter as tk
from tkinter import ttk

FONT = "Microsoft YaHei UI"

# ---------------- 配色 ----------------
C_BG = "#f0f0f0"         # 窗口背景（经典灰）
C_CARD = "#ffffff"       # 内容区底色
C_HEADER = "#e8e8e8"     # 表头
C_BORDER = "#a0a4a8"     # 边框
C_TEXT = "#1a1a1a"
C_SUBTEXT = "#555555"
C_HINT = "#777777"
C_OK = "#2e7d32"         # 成功/正向
C_ERR = "#c62828"        # 失败/警示
C_WARN = "#e65100"
C_LINK = "#1565c0"       # 链接/强调
C_SELECT = "#cce8ff"     # 选中行

# ---------------- 字号 ----------------
F_H1 = (FONT, 16, "bold")
F_H2 = (FONT, 12, "bold")
F_BODY = (FONT, 10)
F_SMALL = (FONT, 9)
F_MONO = ("Consolas", 9)


def _drop_focus_ring(style, widget_style: str):
    """从布局中移除 *.focus 元素（选中项上的虚线焦点框）。

    不硬编码整套布局：先读当前主题的真实布局，只剔掉焦点环节点并
    保留其子节点，避免不同主题（vista/winnative/clam）下外观走样。
    """
    def walk(nodes):
        out = []
        for name, opts in nodes:
            opts = dict(opts or {})
            if name.endswith(".focus"):
                out.extend(walk(opts.get("children") or []))
                continue
            if opts.get("children"):
                opts["children"] = walk(opts["children"])
            out.append((name, opts))
        return out

    try:
        style.layout(widget_style, walk(style.layout(widget_style)))
    except tk.TclError:
        pass


def setup_style(root):
    """配置 ttk 全局样式，尽量贴近系统原生观感"""
    style = ttk.Style(root)
    for theme in ("vista", "winnative", "clam"):
        try:
            style.theme_use(theme)
            break
        except tk.TclError:
            continue
    style.configure("Treeview", font=F_BODY, rowheight=25,
                    background=C_CARD, fieldbackground=C_CARD)
    style.configure("Treeview.Heading", font=(FONT, 10, "bold"))
    style.map("Treeview", background=[("selected", C_SELECT)],
              foreground=[("selected", C_TEXT)])
    style.configure("TNotebook.Tab", font=F_BODY, padding=(16, 7))
    style.configure("TLabelframe.Label", font=F_BODY)
    style.configure("TLabel", background=C_BG, font=F_BODY)
    style.configure("TFrame", background=C_BG)
    style.configure("TCheckbutton", background=C_BG, font=F_BODY)
    style.configure("TButton", font=F_BODY)
    # 选中的标签页不画虚线焦点框（只读展示页尤其突兀）
    _drop_focus_ring(style, "TNotebook.Tab")
    return style


def make_tree(parent, columns, height=12, stretch_last=True,
              selectmode="browse"):
    """创建带标题的 Treeview + 垂直滚动条，返回 (容器, tree)

    columns: [(id, 标题, 宽度, 对齐), ...]
    selectmode: "browse" 单选 / "extended" 多选（Ctrl 加选、Shift 选段）
    """
    wrap = tk.Frame(parent, bg=C_BG)
    tree = ttk.Treeview(wrap, columns=[c[0] for c in columns],
                        show="headings", height=height, selectmode=selectmode)
    for cid, title, width, anchor in columns:
        tree.heading(cid, text=title)
        tree.column(cid, width=width, anchor=anchor,
                    stretch=(cid == columns[-1][0] and stretch_last))
    vsb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=vsb.set)
    tree.pack(side="left", fill="both", expand=True)
    vsb.pack(side="right", fill="y")
    return wrap, tree


def make_field(parent, row, col, label, width=16, show=None):
    """在网格里放一个「标签 + 输入框」，返回 Entry"""
    tk.Label(parent, text=label, bg=C_BG, font=F_BODY).grid(
        row=row, column=col, padx=(10, 2), pady=8, sticky="e")
    ent = ttk.Entry(parent, font=F_BODY, width=width, show=show)
    ent.grid(row=row, column=col + 1, padx=(0, 12), pady=8, sticky="w")
    return ent


def make_button(parent, text, command, width=10, bold=False):
    """统一样式的按钮"""
    return tk.Button(parent, text=text, command=command, width=width,
                     font=(FONT, 10, "bold") if bold else F_BODY,
                     relief="groove", cursor="hand2", pady=2)


def hline(parent, pady=4):
    """一条浅灰分隔线"""
    f = tk.Frame(parent, bg=C_BORDER, height=1)
    f.pack(fill="x", padx=12, pady=pady)
    return f