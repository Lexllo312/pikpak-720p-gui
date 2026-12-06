# -*- coding: utf-8 -*-
"""主窗口：标签页式 Tkinter 界面。

页面（布局装配见 ui_tabs.py，下载与队列控制见 ui_download.py）：
  1. 连接     —— 代理设置、登录 / 导入 token、连接状态
  2. 文件浏览 —— 目录导航 + 文件列表 + 多选批量下载
  3. 清晰度   —— 选中文件的所有档位一览
  4. 下载     —— 选择清晰度、生成命令、内置下载与队列
  5. 设置     —— 配置查看与保存
  6. 登录指南 —— 首次登录步骤说明

所有网络操作都放到后台线程，通过队列回传结果，避免界面卡死。
"""

import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from . import __version__ as APP_VERSION
from . import ui_tabs
from . import ui_theme as T
from .client import (
    ApiError,
    PikPakClient,
    _legacy_token_path,
    default_token_path,
    has_saved_token,
)
from .config import load_config, normalize_proxy, save_config
from .download import Downloader  # 保留导出供测试改桩（pikpak.ui.Downloader）
from .logging_util import append_log, default_log_path
from .media import format_size, summarize_medias
from .ui_download import DownloadMixin

APP_NAME = "PikPak 720p 下载器"

# 关窗兜底：若下载线程迟迟不退出（正卡在网络读上），把窗口对象挂在
# 模块级引用上，确保「最后一个引用」不会落在工作线程手里 ——
# 否则窗口及其 Tk 变量会在非主线程被释放（Variable.__del__ 会报
# "main thread is not in main loop"，严重时 Tcl_AsyncDelete 直接崩溃）。
_KEEPALIVE = []


class MainWindow(DownloadMixin, tk.Tk):
    """主窗口"""

    POLL_MS = 80             # 后台任务结果轮询间隔
    QUEUE_WAIT_MAX_S = 600   # 批量队列等待「下载位」空闲的上限（秒）

    def __init__(self, client=None, auto_load_token=True, log_path=None):
        super().__init__()
        self.title(f"{APP_NAME} v{APP_VERSION}")
        self.configure(bg=T.C_BG)
        # 下载页区块较多（含队列表），最小高度给足，避免底部区块被裁切
        self.minsize(900, 680)

        T.setup_style(self)
        self._center(980, 760)

        # ---- 运行时状态 ----
        self.cfg = load_config()
        self.client = client or PikPakClient(proxy=normalize_proxy(self.cfg.get("proxy")))
        self.token_path = self.cfg.get("token_file") or default_token_path()
        self.log_path = default_log_path() if log_path is None else log_path
        self.cwd_id = ""                 # 当前目录 id（空串 = 根）
        self.cwd_path = "/"
        self._dir_stack = []             # 目录导航栈：[(folder_id, path), ...]，支持 O(1) 返回上级
        self.cur_files = []              # 当前目录的文件条目
        self.cur_file = None             # 选中的文件（用于清晰度页）
        self.cur_selection = []          # 文件页多选中的条目（批量下载用）
        self.cur_medias = []             # 选中文件的所有档位
        self.cur_picked = None           # 下载页当前选中的档位
        self._queue = queue.Queue()      # 后台结果队列
        self._busy = False
        self._bg_buttons = []            # 后台任务在途期间需要置灰防重的按钮
        self._token_cleared = False      # 已清除 token：在途自动登录不得再落盘
        self._cancel_dl = False
        self._dl_thread = None
        self._dl_queue = []              # 批量下载队列（每项含 url/dest/status）
        self._cur_item_label = ""        # 进度栏前缀：当前队列项
        self._dl_seq = 0                 # 下载会话号发号器（仅主线程自增）
        self._dl_session = 0             # 当前认可的会话号：其余进度一律丢弃
        self._queue_wait_job = None      # 队列等待下载位的 after 句柄
        self._poll_job = None            # _poll_queue 的 after 句柄，关闭时取消

        self._build_ui()
        self._update_empty_states()
        self._poll_queue()
        self.log("欢迎使用。请先登录，然后到「文件浏览」页加载目录。")
        from . import config as _config_mod
        if _config_mod.load_error:
            self.log(_config_mod.load_error, level="warn")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if auto_load_token:
            self.after(120, self._try_auto_login)

    # ---------------- 窗口辅助 ----------------
    def _center(self, w, h):
        """居中并按屏幕可用尺寸收敛，避免小屏或高缩放下超出屏幕"""
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(w, max(int(sw * 0.92), 720))
        h = min(h, max(int(sh * 0.88), 560))
        x = max((sw - w) // 2, 0)
        y = max((sh - h) // 3, 0)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _build_ui(self):
        # takefocus=0：不让 Notebook 抢键盘焦点，否则选中的标签页上会出现虚线焦点框
        self.nb = ttk.Notebook(self, takefocus=0)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(8, 4))

        self.tab_conn = tk.Frame(self.nb, bg=T.C_BG)
        self.tab_files = tk.Frame(self.nb, bg=T.C_BG)
        self.tab_quality = tk.Frame(self.nb, bg=T.C_BG)
        self.tab_download = tk.Frame(self.nb, bg=T.C_BG)
        self.tab_settings = tk.Frame(self.nb, bg=T.C_BG)
        self.tab_guide = tk.Frame(self.nb, bg=T.C_BG)

        self.nb.add(self.tab_conn, text="连接")
        self.nb.add(self.tab_files, text="文件浏览")
        self.nb.add(self.tab_quality, text="清晰度")
        self.nb.add(self.tab_download, text="下载")
        self.nb.add(self.tab_settings, text="设置")
        self.nb.add(self.tab_guide, text="登录指南")

        ui_tabs.build_conn_tab(self)
        ui_tabs.build_files_tab(self)
        ui_tabs.build_quality_tab(self)
        ui_tabs.build_download_tab(self)
        ui_tabs.build_settings_tab(self, APP_NAME, APP_VERSION)
        ui_tabs.build_guide_tab(self)

        self._bg_buttons = [
            self.btn_test_connect,
            self.btn_import_token,
            self.btn_login,
            self.btn_parent,
            self.btn_reload,
            self.btn_root,
            self.btn_open,
            self.btn_batch,
        ]

        # 底部状态栏
        bar = tk.Frame(self, bg=T.C_BG)
        bar.pack(fill="x", padx=10, pady=(0, 8))
        self.lbl_status = tk.Label(bar, text="就绪", bg=T.C_BG, fg=T.C_SUBTEXT,
                                   font=T.F_SMALL, anchor="w")
        self.lbl_status.pack(side="left")
        self.lbl_account = tk.Label(bar, text="未登录", bg=T.C_BG, fg=T.C_HINT,
                                    font=T.F_SMALL, anchor="e")
        self.lbl_account.pack(side="right")

    # ============ 后台任务框架与 UX 状态 ============
    def _set_busy(self, busy: bool):
        """统一切换后台任务忙碌位并同步置灰/恢复异步按钮，防止重复点击。"""
        self._busy = bool(busy)
        state = "disabled" if self._busy else "normal"
        for btn in self._bg_buttons:
            try:
                btn.configure(state=state)
            except tk.TclError:
                pass

    def _update_files_empty(self, loading: bool = False):
        """更新「文件浏览」列表的空状态引导浮层。"""
        box = getattr(self, "_files_empty_box", None)
        if box is None:
            return
        if self.tv_files.get_children():
            box.place_forget()
            return
        if loading:
            self.lbl_files_empty.config(text="正在加载目录，请稍候…")
            self.btn_files_goto_conn.pack_forget()
        elif not self.client.access_token:
            self.lbl_files_empty.config(
                text="尚未登录\n请先前往「连接」页导入 Token 或登录账号")
            self.btn_files_goto_conn.pack()
        else:
            self.lbl_files_empty.config(
                text="当前目录为空\n可点击上方「刷新」「◀ 上级」或「回到根目录」")
            self.btn_files_goto_conn.pack_forget()
        box.place(relx=0.5, rely=0.52, anchor="center")

    def _update_quality_empty(self):
        """更新「清晰度」列表的空状态引导浮层。"""
        lbl = getattr(self, "lbl_quality_empty", None)
        if lbl is None:
            return
        if self.tv_quality.get_children():
            lbl.place_forget()
            return
        if self.cur_file:
            lbl.config(text="该文件暂无可用转码档位\n（可能不是视频、仍在转码或需要会员权限）")
        else:
            lbl.config(text="尚未选择视频\n请先在「文件浏览」页双击或选中视频并点击「打开 / 查看清晰度」")
        lbl.place(relx=0.5, rely=0.52, anchor="center")

    def _update_queue_empty(self):
        """更新「下载队列」的空状态引导浮层。"""
        lbl = getattr(self, "lbl_queue_empty", None)
        if lbl is None:
            return
        if self.tv_queue.get_children():
            lbl.place_forget()
        else:
            lbl.place(relx=0.5, rely=0.58, anchor="center")

    def _update_empty_states(self):
        """同步刷新三处列表的空状态引导。"""
        self._update_files_empty()
        self._update_quality_empty()
        self._update_queue_empty()

    def _poll_queue(self):
        """定时从队列取后台结果并处理（所有 UI 更新都在主线程）"""
        try:
            while True:
                msg = self._queue.get_nowait()
                if len(msg) == 3:
                    kind, payload, from_bg = msg
                else:
                    kind, payload = msg
                    from_bg = False
                # 只有 run_bg 任务的回包才解除忙碌位（放在派发前，允许 handler
                # 内再发起 run_bg）；下载进度类消息不复位 _busy
                if from_bg:
                    self._set_busy(False)
                handler = getattr(self, f"_on_{kind}", None)
                if handler:
                    try:
                        handler(payload)
                    except Exception as exc:               # noqa: BLE001
                        self.log(f"[界面处理异常] {exc}", level="err")
        except queue.Empty:
            pass
        self._poll_job = self.after(self.POLL_MS, self._poll_queue)

    def run_bg(self, kind: str, fn, *args, **kwargs):
        """把 fn 放到后台线程执行，结果以 (kind, payload, True) 投回队列。"""
        if self._busy:
            self.log("上一个操作还在进行中，请稍候…", level="warn")
            return
        self._set_busy(True)

        def worker():
            try:
                self._queue.put((kind, ("ok", fn(*args, **kwargs)), True))
            except Exception as exc:                        # noqa: BLE001
                self._queue.put((kind, ("err", exc), True))
        threading.Thread(target=worker, daemon=True).start()

    # 常见错误的友好指引（把服务端原始报错翻译成可操作步骤）
    _ERROR_HINTS = (
        (("invalid_grant", "4126", "invalid refresh token"),
         "refresh_token 已失效或被其它程序轮换\n\n"
         "PikPak 的 refresh_token 是**一次性**的：浏览器页面、官方客户端、\n"
         "其它下载器任意一方刷新后，旧值立刻作废。\n\n"
         "解决办法：\n"
         "  1. 在浏览器重新登录 mypikpak.com（或按 F5 刷新页面）\n"
         "  2. F12 → Application → Local Storage → credentials\n"
         "  3. 复制 refresh_token 的**最新值**\n"
         "  4. 回到本程序重新「导入并登录」\n\n"
         "注意：导入后请关闭浏览器里已登录的 PikPak 页面，\n"
         "避免它再次刷新把 token 抢走。"),
        (("permission_denied",),
         "PikPak 拒绝了本次请求（permission_denied）。\n\n"
         "若使用代理，请确认代理节点所在地区可用（HK/JP/SG 通常可以）。"),
        (("captcha_invalid", "4002"),
         "需要图形验证码，账号密码登录无法直接完成。\n\n"
         "请改用「方式 A：导入 refresh_token」。"),
        (("网络错误",),
         "网络连接被中断。\n\n"
         "在「网络 / 代理」里填入可用代理（如 http://127.0.0.1:7897），\n"
         "点「应用代理」后重试。"),
    )

    def _explain(self, value) -> str:
        """给原始错误附加可操作建议"""
        msg = str(value)
        for keys, hint in self._ERROR_HINTS:
            if any(k in msg for k in keys):
                return msg + "\n\n———— 建议 ————\n" + hint
        return msg

    def _unpack(self, payload):
        """拆开 (state, value)，失败时统一提示并返回 (None, None)"""
        state, value = payload
        if state == "err":
            full = self._explain(value)
            self.log(f"失败：{full.splitlines()[0]}", level="err")
            messagebox.showerror("操作失败", full)
            return None, None
        return state, value

    # ============ 连接与认证 ============
    def _clear_client_auth(self):
        """线程安全地清空客户端内存登录态（兼容不带 clear_auth 的测试替身）。"""
        clear_fn = getattr(self.client, "clear_auth", None)
        if callable(clear_fn):
            clear_fn()
        else:
            self.client.access_token = None
            self.client.refresh_token = None
            self.client.user_id = None

    def _toggle_secret(self, entry):
        entry.configure(show="" if entry.cget("show") else "•")

    def log(self, text, level="info"):
        """向连接页日志追加一行，并同步脱敏落盘到运行日志文件。"""
        color = {"info": T.C_TEXT, "ok": T.C_OK,
                 "err": T.C_ERR, "warn": T.C_WARN}.get(level, T.C_TEXT)
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", text + "\n")
        self.txt_log.tag_add(level, f"end-{len(text) + 1}c", "end-1c")
        self.txt_log.tag_config(level, foreground=color)
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")
        self.set_status(text)
        append_log(self.log_path, text, level=level)

    def set_status(self, text):
        lbl = getattr(self, "lbl_status", None)
        if lbl is not None:
            lbl.config(text=text)

    def apply_proxy(self):
        """把输入框里的代理应用到客户端"""
        proxy = normalize_proxy(self.ent_proxy.get())
        self.client.set_proxy(proxy)
        self.log(f"代理已设为：{proxy or '直连（不使用代理）'}", level="ok")

    def test_connect(self):
        """测试能否拿到 captcha_token（不需要登录）"""
        self.apply_proxy()
        self.log("正在测试连通性…")
        self.run_bg("connect", lambda: self.client.captcha_init("GET:/drive/v1/files"))

    def _on_connect(self, payload):
        _, value = self._unpack(payload)
        if value is None:
            return
        token = str(value.get("captcha_token") or "")
        if token.startswith("ck0."):
            self.log(f"连通正常，已获取 captcha_token（{len(token)} 字符）", level="ok")
        else:
            self.log(f"返回值异常：{str(value)[:120]}", level="warn")

    def _try_auto_login(self):
        """启动时尝试用已保存的 token 自动登录"""
        if not has_saved_token(self.token_path):
            self.log("未发现已保存的 token，请先登录或导入 token。", level="warn")
            self.refresh_settings()
            return
        self.log("发现已保存的 token，正在尝试自动登录…")
        self.run_bg("auto_login", self._do_ensure_login)

    def _do_ensure_login(self):
        self.client.load_token(self.token_path)
        if not self.client.refresh_token:
            raise ApiError("没有可用的 refresh_token，请重新登录")
        self.client.refresh_auto_platform()
        if not self._token_cleared:
            self.client.save_token(self.token_path)
        return self.client.user_id

    def _on_auto_login(self, payload):
        state, value = payload
        if state == "err":
            self.log(f"自动登录失败：{value}", level="err")
            self.refresh_settings()
            return
        if self._token_cleared:
            self._clear_client_auth()
            self._update_empty_states()
            self.log("token 已被清除，忽略本次自动登录结果", level="warn")
            return
        self.log(f"自动登录成功，user_id={value}", level="ok")
        self._update_account_label()
        self.refresh_settings()
        self.reload_dir()

    def import_token(self):
        """用 refresh_token 换取 access_token 并保存"""
        token = self.ent_token.get().strip()
        if not token:
            messagebox.showwarning("提示", "请先粘贴 refresh_token")
            return
        self.apply_proxy()
        self.log("正在用 refresh_token 换取 access_token…")
        self.run_bg("import_token", self._do_import_token, token)

    def _do_import_token(self, token):
        """导入 token：自动探测平台后刷新，并立即落盘（token 会轮换）"""
        client = self.client
        client.refresh_token = token
        self._token_cleared = False
        client.refresh_auto_platform()
        client.save_token(self.token_path)
        return f"{client.user_id}（平台 {client.mode}）"

    def _on_import_token(self, payload):
        _, value = self._unpack(payload)
        if value is None:
            return
        self.ent_token.delete(0, "end")
        self.log(f"Token 导入成功，user_id={value}", level="ok")
        self._update_account_label()
        self.refresh_settings()
        self.reload_dir()

    def do_login(self):
        """账号密码登录"""
        user = self.ent_user.get().strip()
        pwd = self.ent_pass.get()
        if not user or not pwd:
            messagebox.showwarning("提示", "请输入账号和密码")
            return
        self.apply_proxy()
        self.log("正在登录…")
        self.run_bg("login", self._do_login, user, pwd)

    def _do_login(self, user, pwd):
        self._token_cleared = False
        self.client.login(user, pwd)
        self.client.save_token(self.token_path)
        return self.client.user_id

    def _on_login(self, payload):
        _, value = self._unpack(payload)
        if value is None:
            return
        self.ent_pass.delete(0, "end")
        self.log(f"登录成功，user_id={value}", level="ok")
        self._update_account_label()
        self.refresh_settings()
        self.reload_dir()

    def do_logout(self):
        if not messagebox.askyesno("登出", "确定要清除内存中的登录状态吗？\n（已保存的 token 文件不受影响）"):
            return
        self._clear_client_auth()
        self.cwd_id, self.cwd_path = "", "/"
        self._dir_stack.clear()
        self.cur_files, self.cur_file, self.cur_medias = [], None, []
        self.cur_selection = []
        self.tv_files.delete(*self.tv_files.get_children())
        self.tv_quality.delete(*self.tv_quality.get_children())
        self.lbl_account.config(text="未登录", fg=T.C_HINT)
        self._update_empty_states()
        self.log("已登出（内存状态已清除）", level="warn")

    def _update_account_label(self):
        uid = self.client.user_id
        mode = self.client.mode
        self.lbl_account.config(
            text=f"已登录  user_id={uid}  模式={mode}" if uid else "未登录",
            fg=T.C_OK if uid else T.C_HINT)

    # ============ 文件浏览 ============
    def _require_login(self):
        if not self.client.access_token:
            messagebox.showinfo("提示", "请先在「连接」页登录。")
            self.nb.select(self.tab_conn)
            return False
        return True

    def reload_dir(self):
        if not self._require_login():
            return
        self.log(f"正在加载目录 {self.cwd_path} …")
        self.cur_files = []
        self.cur_file = None
        self.cur_selection = []
        self.tv_files.delete(*self.tv_files.get_children())
        self._update_files_empty(loading=True)
        self.lbl_path.config(text=f"当前路径：{self.cwd_path}")
        self.lbl_count.config(text="加载中…")
        self.set_status(f"正在加载 {self.cwd_path} …")
        self.run_bg("files", self.client.list_files, self.cwd_id)

    def go_root(self):
        self.cwd_id, self.cwd_path = "", "/"
        self._dir_stack.clear()
        self.reload_dir()

    def go_parent(self):
        if not self.cwd_id:
            return
        # 优先通过目录栈 O(1) 回退，避免从根目录逐级重查（慢且怕同名目录/含斜杠目录名）
        if self._dir_stack:
            parent_id, parent_path = self._dir_stack.pop()
            self.log(f"正在返回上级：{parent_path}")
            self.cwd_id, self.cwd_path = parent_id, parent_path
            self.reload_dir()
            return
        # 兜底：无导航栈记录时退回路径解析
        parts = [x for x in self.cwd_path.split("/") if x]
        if len(parts) <= 1:
            self.go_root()
            return
        parent_path = "/" + "/".join(parts[:-1])
        self.log(f"正在返回上级：{parent_path}")
        self.run_bg("goto", self._do_goto, parent_path)

    def _do_goto(self, path):
        fid = self.client.resolve_path(path)
        return fid, path

    def _on_goto(self, payload):
        _, value = self._unpack(payload)
        if value is None:
            return
        fid, path = value
        self.cwd_id, self.cwd_path = fid, path
        self.reload_dir()

    def _on_files(self, payload):
        _, value = self._unpack(payload)
        if value is None:
            self._update_files_empty(loading=False)
            return
        self.cur_files = value or []
        self.tv_files.delete(*self.tv_files.get_children())
        for f in self.cur_files:
            is_dir = f.get("kind") == "drive#folder"
            self.tv_files.insert(
                "", "end",
                values=("目录" if is_dir else "文件",
                        f.get("name") or "",
                        "—" if is_dir else format_size(f.get("size"))),
                tags=("dir",) if is_dir else ("file",))
        self.tv_files.tag_configure("dir", foreground=T.C_LINK)
        self._update_files_empty(loading=False)
        self.lbl_path.config(text=f"当前路径：{self.cwd_path}")
        self.lbl_count.config(text=f"共 {len(self.cur_files)} 项")
        self.log(f"已加载 {len(self.cur_files)} 项", level="ok")

    def _on_file_select(self, _e=None):
        """单选/多选统一处理（按树中顺序）"""
        sel = self.tv_files.selection()
        if not sel:
            self.cur_selection = []
            return
        idxs = sorted(self.tv_files.index(item) for item in sel)
        picked = [self.cur_files[i] for i in idxs
                  if 0 <= i < len(self.cur_files)]
        if not picked:
            return
        self.cur_selection = picked
        self.cur_file = picked[0]
        if len(picked) > 1:
            videos = sum(1 for f in picked if f.get("kind") != "drive#folder")
            self.set_status(f"已选中 {len(picked)} 项（其中视频 {videos} 个，可批量下载）")

    def open_selected(self):
        """双击/按钮：目录则进入，文件则查看清晰度"""
        if not self.cur_file:
            messagebox.showinfo("提示", "请先选择一个条目。")
            return
        if self.cur_file.get("kind") == "drive#folder":
            name = self.cur_file.get("name") or ""
            fid = self.cur_file.get("id") or ""
            path = ("/" + name) if self.cwd_path == "/" else (self.cwd_path + "/" + name)
            if fid:
                self.log(f"正在进入目录：{path}")
                self._dir_stack.append((self.cwd_id, self.cwd_path))
                self.cwd_id, self.cwd_path = fid, path
                self.reload_dir()
            else:
                self.log(f"正在进入目录：{path}")
                self._dir_stack.append((self.cwd_id, self.cwd_path))
                self.run_bg("goto", self._do_goto, path)
        else:
            self.load_quality()

    # ============ 清晰度 ============
    def load_quality(self):
        if not self.cur_file:
            messagebox.showinfo("提示", "请先在「文件浏览」页选择一个文件。")
            return
        self.lbl_q_file.config(text=f"文件：{self.cur_file.get('name')}")
        self.lbl_d_file.config(text=f"文件：{self.cur_file.get('name')}")
        self.log(f"正在获取「{self.cur_file.get('name')}」的档位信息…")
        self.run_bg("quality", self._do_load_quality, self.cur_file.get("id"))

    def _do_load_quality(self, file_id):
        # 用 CACHE 拿档位，再用 FETCH 补原始直链（服务端不会一次都给）
        info = self.client.file_info_with_origin(file_id)
        return info.get("file_info") or info

    def _on_quality(self, payload):
        _, fi = self._unpack(payload)
        if fi is None:
            return
        self.cur_medias = summarize_medias(fi)
        self.tv_quality.delete(*self.tv_quality.get_children())
        for m in self.cur_medias:
            self.tv_quality.insert("", "end", values=(
                m["index"], m["label"], m["height"] or "—",
                "是" if m["is_origin"] else "否",
                "是" if m["is_default"] else "否",
                "是" if m["url"] else "否",
                m["expire"] or "—"))
        has_origin = bool(fi.get("web_content_link"))
        self.lbl_origin.config(
            text=f"原文件直链（web_content_link）：{'有' if has_origin else '无'}　"
                 f"档位共 {len(self.cur_medias)} 个")
        self._update_quality_empty()
        self.nb.select(self.tab_quality)
        self.log(f"已获取 {len(self.cur_medias)} 个档位", level="ok")
        if not self.cur_medias:
            self.log("该文件没有下发改码档位（medias 为空）。", level="warn")
            self.log("常见原因：① 文件不是视频；② PikPak 还在转码中（稍后重试）；"
                     "③ 该文件为「分享/他人资源」未生成转码档；"
                     "④ 账号等级不足。可先点「刷新」再查看。", level="warn")

    # ============ 设置 ============
    def refresh_settings(self):
        from .config import config_path
        self.lbl_cfg_path.config(text=f"配置文件：{config_path()}")
        token_exists = os.path.exists(self.token_path)
        self.lbl_cfg_token.config(
            text=f"Token 文件：{self.token_path}"
                 f"（{'已存在' if token_exists else '尚不存在'}）")
        proxy = normalize_proxy(self.ent_proxy.get())
        self.lbl_cfg_proxy.config(text=f"当前代理：{proxy or '直连'}")
        lbl_log = getattr(self, "lbl_cfg_log", None)
        if lbl_log is not None:
            lbl_log.config(text=f"运行日志：{self.log_path or '（未落盘）'}")

    def save_proxy_default(self):
        """把当前代理写入配置文件"""
        proxy = normalize_proxy(self.ent_proxy.get())
        cfg = dict(self.cfg)
        cfg["proxy"] = proxy
        try:
            path = save_config(cfg)
        except OSError as exc:
            messagebox.showerror("保存失败", str(exc))
            return
        self.cfg = cfg
        self.client.set_proxy(proxy)
        self.refresh_settings()
        self.log(f"默认代理已保存到 {path}", level="ok")

    def clear_token(self):
        if not messagebox.askyesno("确认", "确定要删除已保存的 Token 文件吗？\n删除后需要重新登录。"):
            return
        self._token_cleared = True
        removed = False
        try:
            for path in (self.token_path, _legacy_token_path()):
                if os.path.exists(path):
                    os.remove(path)
                    self.log(f"已删除：{path}", level="warn")
                    removed = True
        except OSError as exc:
            messagebox.showerror("删除失败", str(exc))
            return
        if not removed:
            self.log("Token 文件不存在", level="warn")
        self._clear_client_auth()
        self.cwd_id, self.cwd_path = "", "/"
        self._dir_stack.clear()
        self.cur_files, self.cur_file, self.cur_medias = [], None, []
        self.cur_selection = []
        self.tv_files.delete(*self.tv_files.get_children())
        self.tv_quality.delete(*self.tv_quality.get_children())
        self._update_account_label()
        self._update_empty_states()
        self.log("内存登录状态已清除", level="warn")
        self.refresh_settings()

    # ============ 关闭 ============
    def _on_close(self):
        if self._dl_thread and self._dl_thread.is_alive():
            if not messagebox.askyesno("确认退出", "仍有下载进行中，确定要退出吗？"):
                return
            self._cancel_dl = True
            self.set_status("正在停止下载…")
            try:
                self.update_idletasks()
            except tk.TclError:
                pass
            self._dl_thread.join(timeout=5.0)
            if self._dl_thread.is_alive():
                _KEEPALIVE.append(self)
            self._dl_thread = None
        for attr in ("_poll_job", "_queue_wait_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except (tk.TclError, ValueError):
                    pass
                setattr(self, attr, None)
        self.destroy()


def main():
    from .dpi import enable_dpi_awareness
    enable_dpi_awareness()
    app = MainWindow()
    app.mainloop()


if __name__ == "__main__":
    main()
