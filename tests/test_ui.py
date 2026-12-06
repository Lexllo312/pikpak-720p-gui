# -*- coding: utf-8 -*-
"""界面冒烟测试：真实创建 Tk 窗口，遍历所有标签页并校验控件。

不发起任何网络请求（用假客户端替换），可在无网络环境下运行。
运行：python tests/test_ui.py
"""

import errno
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import tkinter as tk
    _HAS_TK = True
except ImportError:
    _HAS_TK = False


class FakeClient:
    """替身客户端：不发网络请求，返回可控数据。"""

    def __init__(self):
        self.access_token = "fake-token"
        self.refresh_token = "fake-refresh"
        self.user_id = "10001"
        self.mode = "web"
        self.proxy = None

    def set_proxy(self, proxy):
        # 与真实客户端保持一致：空值表示直连
        self.proxy = proxy or None

    def captcha_init(self, action, meta=None):
        return {"captcha_token": "ck0." + "x" * 40}

    def list_files(self, parent_id="", limit=200):
        return [
            {"kind": "drive#folder", "id": "f1", "name": "电影"},
            {"kind": "drive#file", "id": "v1", "name": "示例影片.mkv",
             "size": 4294967296},
        ]

    def resolve_path(self, path):
        return "f1" if path.strip("/") else ""

    def file_info(self, file_id, usage="CACHE"):
        return self.file_info_with_origin(file_id)

    def file_info_with_origin(self, file_id):
        """与真实客户端一致：CACHE 拿档位，FETCH 补原始直链"""
        return {"file_info": {
            "name": "示例影片.mkv",
            "size": 4294967296,
            "web_content_link": "https://dl-a.mypikpak.com/original",
            "medias": [
                {"resolution_name": "原始", "video": {"height": 2160},
                 "link": {"url": "https://dl-a.mypikpak.com/o", "expire": "2026-09-22T12:00:00Z"},
                 "is_origin": True},
                {"resolution_name": "1080p", "video": {"height": 1080},
                 "link": {"url": "https://dl-a.mypikpak.com/1080", "expire": "2026-09-22T12:00:00Z"}},
                {"resolution_name": "720p", "video": {"height": 720},
                 "link": {"url": "https://dl-a.mypikpak.com/720", "expire": "2026-09-22T12:00:00Z"},
                 "is_default": True},
                {"resolution_name": "480p", "video": {"height": 480},
                 "link": {"url": "https://dl-a.mypikpak.com/480", "expire": "2026-09-22T12:00:00Z"}},
            ],
        }}

    # ---- 登录 / token 相关（供动作类用例调用）----
    def login(self, user, pwd):
        self.user_id = "10002"
        self.access_token = "fake-token"
        self.refresh_token = "fake-refresh"
        return self.user_id

    def load_token(self, path=None):
        return True

    def save_token(self, path=None):
        # 模拟落盘：写到调用方给的（临时）路径
        if path:
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write('{"user_id": "%s"}' % self.user_id)
            except OSError:
                pass
        return path

    def refresh_auto_platform(self):
        return self.mode

    def refresh(self, mode=None):
        return self.mode


@unittest.skipUnless(_HAS_TK, "环境缺少 tkinter")
class TestUiSmoke(unittest.TestCase):
    """创建一次窗口，供所有用例复用（Tk 多实例易冲突）"""

    app = None

    @classmethod
    def setUpClass(cls):
        # 无显示环境直接跳过
        try:
            probe = tk.Tk()
            probe.withdraw()
            probe.destroy()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"无可用显示环境：{exc}")

        # 屏蔽模态弹窗：测试环境下无人点击，弹窗会永久阻塞
        from tkinter import messagebox
        cls._dialogs = []
        for name in ("showinfo", "showwarning", "showerror", "askyesno"):
            def _stub(*a, _n=name, **k):
                cls._dialogs.append((_n, a))
                return True          # askyesno 一律返回"是"
            setattr(messagebox, name, _stub)

        from pikpak.ui import MainWindow
        cls.app = MainWindow(client=FakeClient(), auto_load_token=False, log_path="")
        cls.app.update()

    @classmethod
    def tearDownClass(cls):
        if cls.app is not None:
            try:
                if getattr(cls.app, "_poll_job", None):
                    cls.app.after_cancel(cls.app._poll_job)
                cls.app.destroy()
            except tk.TclError:
                pass

    def pump(self, seconds=0.35):
        """跑一会儿事件循环，让 after/队列回调执行"""
        end = time.time() + seconds
        while time.time() < end:
            self.app.update()
            time.sleep(0.01)

    # ---- 基础结构 ----
    def test_window_title(self):
        self.assertIn("PikPak", self.app.title())

    def test_has_six_tabs(self):
        self.assertEqual(self.app.nb.index("end"), 6)

    def test_tab_names(self):
        names = [self.app.nb.tab(i, "text") for i in range(6)]
        self.assertEqual(names, ["连接", "文件浏览", "清晰度", "下载", "设置",
                                 "登录指南"])

    def test_all_tabs_render_without_error(self):
        """逐页切换，确认不会抛异常"""
        for i in range(self.app.nb.index("end")):
            self.app.nb.select(i)
            self.pump(0.1)
            self.assertEqual(self.app.nb.index(self.app.nb.select()), i)

    def test_guide_tab_contains_login_steps(self):
        """登录指南页应包含两种登录方式的关键步骤且只读"""
        txt = self.app.txt_guide
        content = txt.get("1.0", "end")
        for kw in ("方式 A：导入 Token", "方式 B：账号密码登录",
                   "refresh_token", "credentials", "F12",
                   "captcha_invalid", "人工验证码",
                   "和 PikPak 官方客户端", "再次刷新把 token 抢走"):
            self.assertIn(kw, content, kw)
        self.assertEqual(str(txt.cget("state")), "disabled", "指南应为只读")
        self.assertNotIn("二、", content, "标题不应带章节序号")
        self.assertNotIn("⚠", content, "不应使用警告符号")
        # F12 / credentials / 报错码等一律纯文本，不做代码块或色块渲染
        self.assertEqual(txt.tag_ranges("code"), ())
        self.assertEqual(txt.tag_ranges("warn"), ())
        # 链接保留且可点（tag 有实际范围 + 绑定了点击事件）
        self.assertTrue(txt.tag_ranges("link"), "应保留可点链接")
        self.assertIn("mypikpak.com", content)

    def test_guide_page_is_scroll_locked(self):
        """指南页应固定不滚动：滚轮绑定存在且视图位置不变"""
        txt = self.app.txt_guide
        self.app.nb.select(5)
        self.app.update()
        self.assertTrue(txt.bind("<MouseWheel>"), "应绑定滚轮事件以阻断滚动")
        before = txt.yview()
        txt.event_generate("<MouseWheel>", delta=120)
        txt.event_generate("<MouseWheel>", delta=-120)
        self.app.update()
        self.assertEqual(txt.yview(), before, "滚轮不应滚动指南页")

    # ---- 连接页 ----
    def test_proxy_entry_prefilled(self):
        self.assertIsInstance(self.app.ent_proxy.get(), str)

    def test_apply_proxy(self):
        self.app.ent_proxy.delete(0, "end")
        self.app.ent_proxy.insert(0, "http://127.0.0.1:7897")
        self.app.apply_proxy()
        self.assertEqual(self.app.client.proxy, "http://127.0.0.1:7897")
        # 清空 -> 直连
        self.app.ent_proxy.delete(0, "end")
        self.app.apply_proxy()
        self.assertIsNone(self.app.client.proxy)

    def test_status_and_account_labels(self):
        self.app._update_account_label()
        self.assertIn("10001", self.app.lbl_account.cget("text"))

    # ---- 文件浏览 ----
    def test_load_files_populates_tree(self):
        self.app.reload_dir()
        self.pump()
        rows = self.app.tv_files.get_children()
        self.assertEqual(len(rows), 2)
        values = self.app.tv_files.item(rows[0], "values")
        self.assertEqual(values[0], "目录")

    def test_file_size_is_formatted(self):
        self.app.reload_dir()
        self.pump()
        rows = self.app.tv_files.get_children()
        vals = self.app.tv_files.item(rows[1], "values")
        self.assertIn("GiB", vals[2])

    def test_click_loads_quality(self):
        """选中文件 -> 加载档位 -> 自动切到清晰度页"""
        self.app.reload_dir()
        self.pump()
        rows = self.app.tv_files.get_children()
        self.app.tv_files.selection_set(rows[1])
        self.app._on_file_select()
        self.app.load_quality()
        self.pump()
        self.assertEqual(len(self.app.cur_medias), 4)
        self.assertEqual(self.app.nb.index(self.app.nb.select()), 2)

    def test_quality_tree_rows(self):
        rows = self.app.tv_quality.get_children()
        self.assertEqual(len(rows), 4)
        labels = [self.app.tv_quality.item(r, "values")[1] for r in rows]
        self.assertIn("720p", labels)

    # ---- 下载页 ----
    def test_fetch_link_720(self):
        self.app.cmb_quality.set("720")
        self.app.fetch_link()
        self.assertIsNotNone(self.app.cur_picked)
        self.assertEqual(self.app.cur_picked["height"], 720)

    def test_command_text_generated(self):
        self.app.cmb_quality.set("720")
        self.app.fetch_link()
        self.app.cmb_tool.set("aria2c")
        self.app._refresh_cmd_text()
        text = self.app.txt_cmd.get("1.0", "end")
        self.assertIn("aria2c", text)
        self.assertIn("mypikpak.com/720", text)

    def test_tool_switch_changes_command(self):
        self.app.cmb_quality.set("720")
        self.app.fetch_link()
        self.app.cmb_tool.set("ffmpeg")
        self.app._refresh_cmd_text()
        ff = self.app.txt_cmd.get("1.0", "end")
        self.app.cmb_tool.set("IDM")
        self.app._refresh_cmd_text()
        idm = self.app.txt_cmd.get("1.0", "end")
        self.assertNotEqual(ff.strip(), idm.strip())

    def test_out_name_contains_quality(self):
        self.app.cmb_quality.set("720")
        self.app.fetch_link()
        self.assertIn("720p", getattr(self.app, "_out_name", ""))

    # ---- 设置页 ----
    def test_settings_labels_filled(self):
        self.app.refresh_settings()
        self.assertIn("Token", self.app.lbl_cfg_token.cget("text"))
        self.assertTrue(self.app.lbl_cfg_path.cget("text"))

    def test_progress_handler(self):
        self.app._on_progress(("ok", (524288, 1048576, 262144)))
        self.assertGreater(self.app.prog["value"], 0)
        self.assertIn("MiB", self.app.lbl_prog.cget("text"))

    def test_background_error_is_reported(self):
        """后台任务抛错时应写入日志、弹错误提示，而不是崩溃"""
        before = len(self.__class__._dialogs)
        def boom():
            raise ValueError("模拟失败")
        self.app.run_bg("connect", boom)
        self.pump()
        log = self.app.txt_log.get("1.0", "end")
        self.assertIn("模拟失败", log)
        self.assertGreater(len(self.__class__._dialogs), before)


class _FakeDownloader:
    """替身下载器：记录收到的参数，模拟分段进度，可被取消。"""
    last = {}

    def __init__(self, url, dest, progress=None, is_cancelled=None, **kw):
        # 只记录非回调参数：本对象在「下载工作线程」里构造，类属性重绑
        # 会在该线程丢弃上一轮的闭包（闭包引用主窗口），不应长期持有
        _FakeDownloader.last = {k: v for k, v in kw.items() if not callable(v)}
        _FakeDownloader.last["url"] = url
        _FakeDownloader.last["dest"] = dest
        self.progress = progress
        self.is_cancelled = is_cancelled
        self.dest = dest

    def run(self):
        total = 1048576
        for i in range(1, 6):
            if self.is_cancelled and self.is_cancelled():
                raise InterruptedError("下载已取消")
            time.sleep(0.04)
            if self.progress:
                self.progress(total * i // 5, total, 524288.0)
        with open(self.dest, "wb") as fh:
            fh.write(b"x" * 1024)
        return self.dest


class _FakeThread:
    """只用于模拟“下载线程是否存活”的轻量替身。"""
    def __init__(self, alive):
        self._alive = alive
        self.joined = False

    def is_alive(self):
        return self._alive

    def join(self, timeout=None):
        # _on_close 会在销毁窗口前 join 下载线程，替身也需提供该接口
        self.joined = True


@unittest.skipUnless(_HAS_TK, "环境缺少 tkinter")
class TestUiActions(unittest.TestCase):
    """覆盖用户可接触、但冒烟测试未触及的动作：
    登录/登出、目录导航、取链接异常、下载/取消、清除 Token、
    保存默认代理、关闭窗口等。

    所有会写盘的操作（配置/Token/下载文件/保存对话框）均重定向到
    临时目录，绝不污染用户真实环境。
    """

    app = None

    @classmethod
    def setUpClass(cls):
        try:
            probe = tk.Tk()
            probe.withdraw()
            probe.destroy()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"无可用显示环境：{exc}")

        from tkinter import messagebox, filedialog
        # 弹窗改桩：记录调用，askyesno 一律返回“是”
        cls._dialogs = []
        cls._orig_msgbox = {}
        for name in ("showinfo", "showwarning", "showerror", "askyesno"):
            cls._orig_msgbox[name] = getattr(messagebox, name)

            def _stub(*a, _n=name, **k):
                cls._dialogs.append((_n, a))
                return True
            setattr(messagebox, name, _stub)

        # 临时目录 + 保存路径对话框改桩
        cls._tmpdir = tempfile.mkdtemp(prefix="pikpak_ui_act_")
        cls._orig_asksave = filedialog.asksaveasfilename
        filedialog.asksaveasfilename = lambda **k: os.path.join(
            cls._tmpdir, k.get("initialfile") or "out.mp4")

        # 配置文件重定向到临时路径，避免写坏用户真实 .pikpak_config.json
        import pikpak.config as _cfg
        cls._orig_config_path = _cfg.config_path
        cls._test_config_path = os.path.join(cls._tmpdir, ".pikpak_config.json")
        _cfg.config_path = lambda: cls._test_config_path

        # 下载器改桩
        import pikpak.ui as _ui
        cls._orig_downloader = _ui.Downloader
        _ui.Downloader = _FakeDownloader

        from pikpak.ui import MainWindow
        cls._test_log_path = os.path.join(cls._tmpdir, "app.log")
        cls.app = MainWindow(client=FakeClient(), auto_load_token=False,
                             log_path=cls._test_log_path)
        cls.app.token_path = os.path.join(cls._tmpdir, "token.json")
        cls.app.update()

    @classmethod
    def tearDownClass(cls):
        from tkinter import messagebox, filedialog
        if cls.app is not None:
            try:
                if getattr(cls.app, "_poll_job", None):
                    cls.app.after_cancel(cls.app._poll_job)
                cls.app.destroy()
            except tk.TclError:
                pass
        for name, orig in getattr(cls, "_orig_msgbox", {}).items():
            setattr(messagebox, name, orig)
        filedialog.asksaveasfilename = cls._orig_asksave
        import pikpak.config as _cfg
        _cfg.config_path = cls._orig_config_path
        import pikpak.ui as _ui
        _ui.Downloader = cls._orig_downloader
        shutil.rmtree(cls._tmpdir, ignore_errors=True)

    def setUp(self):
        """每个用例前复位到“已登录、在根目录、无选中”的干净状态。"""
        app = self.app
        app.client.access_token = "fake-token"
        app.client.refresh_token = "fake-refresh"
        app.client.user_id = "10001"
        app.client.mode = "web"
        app.client.proxy = None
        app.cwd_id, app.cwd_path = "", "/"
        app._dir_stack = []
        app.cur_files, app.cur_file = [], None
        app.cur_medias, app.cur_picked = [], None
        app.cur_selection = []
        app._dl_queue, app._cur_item_label = [], ""
        app._cancel_dl, app._dl_thread = False, None
        app._token_cleared = False
        app.cmb_batch_quality.set("best")
        # 批量用例会改桩 client.file_info_with_origin / file_info（实例属性）；本类共享同一
        # 个 app，必须在每个用例前删掉实例属性回落类方法，否则会污染后续用例
        for attr in ("file_info_with_origin", "file_info", "resolve_path"):
            try:
                delattr(app.client, attr)
            except AttributeError:
                pass
        app.tv_files.delete(*app.tv_files.get_children())
        app.tv_quality.delete(*app.tv_quality.get_children())
        app.tv_queue.delete(*app.tv_queue.get_children())
        app.prog["value"] = 0
        app.lbl_prog.config(text="")
        app.cmb_threads.set("2")
        app.chk_resume.set(True)
        app.chk_proxy.set(False)
        app._set_busy(False)
        app._update_empty_states()
        # _on_close 用例会取消轮询 after（但用间谍拦住了 destroy），
        # 这里保证每个用例开始前轮询循环都是活的，否则异步回调不会触发。
        if app._poll_job is None:
            app._poll_job = app.after(app.POLL_MS, app._poll_queue)
        self.__class__._dialogs.clear()
        app.update()

    def tearDown(self):
        """收尾：确保下载工作线程已退出再进入下一个用例。

        遗留的工作线程会在后续用例期间触发 GC；若在非主线程释放已销毁
        窗口的 Tk 对象（Variable.__del__）会报 RuntimeError，严重时
        Tcl_AsyncDelete 直接崩溃（已实际复现过）。
        """
        app = self.app
        th = getattr(app, "_dl_thread", None)
        if th is not None:
            app._cancel_dl = True
            try:
                if th.is_alive():
                    th.join(timeout=10)
            except (RuntimeError, AttributeError):
                pass
        app._dl_thread = None
        import gc
        gc.collect()          # 在主线程回收，避免留给工作线程

    def pump(self, seconds=0.35):
        end = time.time() + seconds
        while time.time() < end:
            self.app.update()
            time.sleep(0.01)

    def _dialogs_count(self):
        return len(self.__class__._dialogs)

    def _last_dialog(self):
        return self.__class__._dialogs[-1][0] if self.__class__._dialogs else ""

    def _load_quality_and_fetch(self, quality="720"):
        """加载目录 -> 选中文件 -> 看清晰度 -> 取链接，为下载类用例铺路。"""
        self.app.reload_dir()
        self.pump()
        rows = self.app.tv_files.get_children()
        self.app.tv_files.selection_set(rows[1])   # 索引 1 = 文件
        self.app._on_file_select()
        self.app.load_quality()
        self.pump()
        self.app.cmb_quality.set(quality)
        self.app.fetch_link()
        self.pump(0.2)

    # ---- 连接页：密码显示/隐藏、测试连通、登录/登出 ----
    def test_toggle_secret_shows_and_hides(self):
        ent = self.app.ent_pass
        ent.configure(show="•")
        self.app._toggle_secret(ent)
        self.assertEqual(ent.cget("show"), "")
        self.app._toggle_secret(ent)
        self.assertEqual(ent.cget("show"), "•")

    def test_test_connect_reports_ok(self):
        self.app.test_connect()
        self.pump()
        self.assertIn("连通正常", self.app.txt_log.get("1.0", "end"))

    def test_do_login_success(self):
        self.app.ent_user.delete(0, "end")
        self.app.ent_user.insert(0, "user@example.com")
        self.app.ent_pass.delete(0, "end")
        self.app.ent_pass.insert(0, "secret")
        self.app.do_login()
        self.pump()
        self.assertIn("10002", self.app.lbl_account.cget("text"))
        self.assertEqual(self.app.ent_pass.get(), "")   # 登录后清空密码

    def test_do_login_requires_fields(self):
        self.app.ent_user.delete(0, "end")
        self.app.ent_pass.delete(0, "end")
        n = self._dialogs_count()
        self.app.do_login()
        self.assertGreater(self._dialogs_count(), n)
        self.assertEqual(self._last_dialog(), "showwarning")

    def test_do_logout_clears_state(self):
        self.app.reload_dir()
        self.pump()
        self.assertTrue(self.app.tv_files.get_children())
        self.app.do_logout()
        self.assertEqual(self.app.lbl_account.cget("text"), "未登录")
        self.assertIsNone(self.app.client.access_token)
        self.assertEqual(len(self.app.tv_files.get_children()), 0)

    # ---- 文件导航：进入目录、回根、上级 ----
    def test_open_selected_folder_enters(self):
        self.app.reload_dir()
        self.pump()
        rows = self.app.tv_files.get_children()
        self.app.tv_files.selection_set(rows[0])       # 索引 0 = 目录
        self.app._on_file_select()
        self.app.open_selected()
        self.pump()
        self.assertEqual(self.app.cwd_path, "/电影")

    def test_open_selected_no_selection_prompts(self):
        self.app.cur_file = None
        n = self._dialogs_count()
        self.app.open_selected()
        self.assertGreater(self._dialogs_count(), n)

    def test_go_root_returns_to_root(self):
        self.app.cwd_id, self.app.cwd_path = "f1", "/电影"
        self.app.go_root()
        self.pump()
        self.assertEqual(self.app.cwd_path, "/")
        self.assertEqual(self.app.cwd_id, "")

    def test_go_parent_multilevel(self):
        self.app.cwd_id, self.app.cwd_path = "f2", "/电影/动作"
        self.app.go_parent()
        self.pump()
        self.assertEqual(self.app.cwd_path, "/电影")

    # ---- 下载页：复制命令、完整下载、取消 ----
    def test_copy_cmd_populates_clipboard(self):
        self._load_quality_and_fetch()
        self.app.copy_cmd()
        self.assertIn("mypikpak.com/720", self.app.clipboard_get())

    def test_copy_cmd_empty_prompts(self):
        self.app.txt_cmd.delete("1.0", "end")
        n = self._dialogs_count()
        self.app.copy_cmd()
        self.assertGreater(self._dialogs_count(), n)

    def test_fetch_link_no_medias_prompts(self):
        self.app.cur_medias = []
        n = self._dialogs_count()
        self.app.fetch_link()
        self.assertGreater(self._dialogs_count(), n)

    def test_start_download_full_flow(self):
        self._load_quality_and_fetch()
        self.app.start_download()
        self.pump(1.5)
        self.assertEqual(_FakeDownloader.last.get("threads"), 2)
        self.assertIs(_FakeDownloader.last.get("resume"), True)
        self.assertIs(_FakeDownloader.last.get("auto_threads"), True)
        self.assertEqual(self.app.prog["value"], 100)
        self.assertIn("完成", self.app.lbl_prog.cget("text"))
        # 成功不弹模态框（与批量一致），只在进度栏/日志体现
        self.assertEqual(self.__class__._dialogs, [], "单文件完成不应弹模态框")

    def test_start_download_respects_ui_options(self):
        self._load_quality_and_fetch()
        self.app.cmb_threads.set("4")
        self.app.chk_resume.set(False)
        self.app.start_download()
        self.pump(1.5)
        self.assertEqual(_FakeDownloader.last.get("threads"), 4)
        self.assertIs(_FakeDownloader.last.get("resume"), False)

    def test_start_download_no_link_prompts(self):
        self.app.cur_picked = None
        n = self._dialogs_count()
        self.app.start_download()
        self.assertGreater(self._dialogs_count(), n)

    def test_cancel_download_stops(self):
        self._load_quality_and_fetch()
        self.app.start_download()
        self.app.cancel_download()
        self.pump(1.5)
        self.assertIn("已取消", self.app.lbl_prog.cget("text"))

    def test_cancel_download_idle_message(self):
        self.app._dl_thread = None
        self.app.cancel_download()
        self.assertIn("没有进行中", self.app.lbl_prog.cget("text"))

    # ---- 设置页：保存默认代理、清除 Token ----
    def test_save_proxy_default_writes_config(self):
        self.app.ent_proxy.delete(0, "end")
        self.app.ent_proxy.insert(0, "http://127.0.0.1:7897")
        self.app.save_proxy_default()
        with open(self._test_config_path, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data.get("proxy"), "http://127.0.0.1:7897")
        self.assertEqual(self.app.client.proxy, "http://127.0.0.1:7897")

    def test_clear_token_removes_file(self):
        with open(self.app.token_path, "w", encoding="utf-8") as fh:
            fh.write("{}")
        self.assertTrue(os.path.exists(self.app.token_path))
        self.app.clear_token()
        self.assertFalse(os.path.exists(self.app.token_path))
        self.assertIsNone(self.app.client.access_token)
        self.assertEqual(self.app.lbl_account.cget("text"), "未登录")

    # ---- 未登录拦截 ----
    def test_require_login_redirects_when_logged_out(self):
        self.app.client.access_token = None
        n = self._dialogs_count()
        self.app.reload_dir()
        self.assertGreater(self._dialogs_count(), n)
        self.assertEqual(self.app.nb.index(self.app.nb.select()), 0)

    # ---- 关闭窗口 ----
    def test_on_close_idle_destroys(self):
        destroyed = []
        orig = self.app.destroy
        self.app.destroy = lambda: destroyed.append(True)
        try:
            self.app._dl_thread = None
            self.app._on_close()
        finally:
            self.app.destroy = orig
        self.assertTrue(destroyed)

    def test_on_close_cancels_running_download(self):
        destroyed = []
        orig = self.app.destroy
        self.app.destroy = lambda: destroyed.append(True)
        try:
            self.app._dl_thread = _FakeThread(True)
            self.app._cancel_dl = False
            self.app._on_close()
            self.assertTrue(self.app._cancel_dl)
        finally:
            self.app.destroy = orig
            self.app._dl_thread = None
        self.assertTrue(destroyed)

    # ---- 并发门控（L1）----
    def test_run_bg_gates_concurrent(self):
        ran = []
        self.app._busy = False
        self.app.run_bg("noop_a", lambda: ran.append("first"))
        self.assertTrue(self.app._busy)          # 第一个任务占用忙碌位
        # 在途时再发一个：应被忽略，其函数不会执行
        self.app.run_bg("noop_b", lambda: ran.append("second"))
        self.pump()
        self.assertFalse(self.app._busy)         # 结果交付后复位
        self.assertEqual(ran, ["first"])         # 第二个被门控，未执行

    def test_busy_reset_allows_next(self):
        self.app._busy = False
        self.app.run_bg("noop_a", lambda: "a")
        self.pump()
        self.assertFalse(self.app._busy)
        self.app.run_bg("noop_b", lambda: "b")   # 复位后应能再次发起
        self.assertTrue(self.app._busy)
        self.pump()
        self.assertFalse(self.app._busy)

    def test_busy_survives_download_progress_messages(self):
        """下载进度消息不得复位 _busy 门控（否则下载期间可并发发起后台任务）"""
        import threading as _t
        gate = _t.Event()
        self.app.run_bg("slow", lambda: gate.wait(2))
        self.assertTrue(self.app._busy)
        # 下载线程投递的进度消息（二元组）高频到达，不应解除门控
        self.app._queue.put(("progress", ("ok", (1, 2, 3))))
        self.pump(0.15)
        self.assertTrue(self.app._busy, "进度消息不应复位门控")
        ran = []
        self.app.run_bg("next", lambda: ran.append(1))
        self.assertEqual(ran, [], "门控仍应拦下并发任务")
        gate.set()
        self.pump(0.3)
        self.assertFalse(self.app._busy, "后台任务回包后才复位")

    def test_start_download_blocked_while_running(self):
        """下载进行中再点「下载到…」应被拦截，不得并发第二个下载"""
        before = dict(_FakeDownloader.last)
        self._load_quality_and_fetch()
        self.app._dl_thread = _FakeThread(True)
        try:
            self.app.start_download()
        finally:
            self.app._dl_thread = None
        self.assertEqual(self._last_dialog(), "showwarning")
        self.assertEqual(_FakeDownloader.last, before, "不应启动第二个下载")

    def test_clear_token_blocks_inflight_autologin_save(self):
        """清除 token 后，在途自动登录不得把（已轮换的）token 再写回磁盘"""
        self.app._token_cleared = True
        uid = self.app._do_ensure_login()
        self.assertEqual(uid, "10001")
        self.assertFalse(os.path.exists(self.app.token_path),
                         "已清除状态下不应落盘")
        # 显式重新登录 = 结束「已清除」状态，恢复正常落盘
        self.app._do_login("u", "p")
        self.assertTrue(os.path.exists(self.app.token_path))

    def test_clear_token_also_removes_legacy_plaintext(self):
        """清除 token 应一并清理旧版项目根目录的明文残留"""
        import pikpak.ui as _ui
        legacy = os.path.join(self._tmpdir, "legacy_token.json")
        with open(legacy, "w", encoding="utf-8") as fh:
            fh.write("{}")
        orig = _ui._legacy_token_path
        _ui._legacy_token_path = lambda: legacy
        try:
            self.app.clear_token()
        finally:
            _ui._legacy_token_path = orig
        self.assertFalse(os.path.exists(legacy), "旧版明文残留应被删除")

    def test_on_auto_login_result_discarded_after_clear(self):
        """自动登录在途时清除 token：结果应被丢弃，不恢复内存登录状态"""
        self.app._token_cleared = True
        self.app._on_auto_login(("ok", "10001"))
        self.assertIsNone(self.app.client.access_token)
        self.assertIsNone(self.app.client.user_id)
        self.assertIn("忽略本次自动登录", self.app.txt_log.get("1.0", "end"))

    # ---- 批量下载（多选排队）工具 ----
    @staticmethod
    def _media(label, height, url, origin=False):
        m = {"resolution_name": label, "video": {"height": height},
             "link": {"url": url, "expire": "2026-09-22T12:00:00Z"}}
        if origin:
            m["is_origin"] = True
        return m

    def _stub_batch_client(self, medias_by_id):
        """把 file_info_with_origin 改桩：按 file_id 返回不同档位"""
        from pikpak.client import ApiError

        def fake(file_id):
            spec = medias_by_id.get(file_id)
            if spec is None:
                raise ApiError("网络错误：模拟失败")
            return {"file_info": {"name": spec["name"],
                                  "medias": spec["medias"]}}
        self.app.client.file_info_with_origin = fake

    def _wait_dl(self, timeout=15):
        """等下载线程结束（含收尾的队列消息渲染）；超时返回 False"""
        end = time.time() + timeout
        while time.time() < end:
            self.app.update()
            th = self.app._dl_thread
            if th is not None and not th.is_alive():
                self.pump(0.4)
                return True
            time.sleep(0.01)
        return False

    def _queue_rows(self):
        return [self.app.tv_queue.item(r, "values")
                for r in self.app.tv_queue.get_children()]

    def _run_batch(self, save_dir, selection):
        """桩掉保存目录对话框后跑一轮批量下载，返回是否正常结束"""
        from tkinter import filedialog
        os.makedirs(save_dir, exist_ok=True)
        self.app.cur_selection = selection
        orig = filedialog.askdirectory
        filedialog.askdirectory = lambda **k: save_dir
        try:
            self.app.batch_download()
            return self._wait_dl()
        finally:
            filedialog.askdirectory = orig

    def test_files_tree_supports_multiselect(self):
        # cget 返回 Tk index 对象，需转 str 再比较
        self.assertEqual(str(self.app.tv_files.cget("selectmode")), "extended")

    def test_multiselect_updates_cur_selection(self):
        self.app.reload_dir()
        self.pump()
        rows = self.app.tv_files.get_children()
        self.app.tv_files.selection_set(rows)      # 全选（目录 + 文件）
        self.app._on_file_select()
        self.assertEqual(len(self.app.cur_selection), 2)
        # cur_file 按树中顺序取首项，继续驱动清晰度页
        self.assertEqual(self.app.cur_file["name"], "电影")

    def test_cleared_selection_resets_cur_selection(self):
        """选择被清空后不得沿用旧选择去批量下载"""
        self.app.reload_dir()
        self.pump()
        rows = self.app.tv_files.get_children()
        self.app.tv_files.selection_set(rows)
        self.app._on_file_select()
        self.assertEqual(len(self.app.cur_selection), 2)
        self.app.tv_files.selection_remove(rows)
        self.app._on_file_select()
        self.assertEqual(self.app.cur_selection, [], "旧选择应被清空")
        # cur_file 刻意保留：清晰度页不应因选择丢失而失效
        self.assertIsNotNone(self.app.cur_file)

    def test_batch_requires_selection(self):
        self.app.cur_selection = []
        self.app.batch_download()
        self.assertEqual(self._last_dialog(), "showinfo")

    def test_batch_ignores_folder_only_selection(self):
        self.app.cur_selection = [
            {"kind": "drive#folder", "id": "f1", "name": "电影"}]
        self.app.batch_download()
        self.assertEqual(self._last_dialog(), "showinfo")

    def test_batch_blocked_while_downloading(self):
        self.app.cur_selection = [
            {"kind": "drive#file", "id": "v1", "name": "a.mkv"}]
        self.app._dl_thread = _FakeThread(True)
        try:
            self.app.batch_download()
        finally:
            self.app._dl_thread = None
        self.assertEqual(self._last_dialog(), "showwarning")

    def test_batch_download_queues_and_completes(self):
        """多选排队：默认取「有链接的最高清晰度」，无链接项跳过不中断"""
        save_dir = os.path.join(self._tmpdir, "batch1")
        self._stub_batch_client({
            "v1": {"name": "影片A.mkv", "medias": [
                self._media("原始", 2160, "", origin=True),      # 无链接应被跳过
                self._media("1080p", 1080, "https://dl/1080"),
                self._media("720p", 720, "https://dl/720")]},
            "v2": {"name": "影片B.mp4", "medias": [
                self._media("720p", 720, "https://dl/720b")]},
            "v3": {"name": "无链接.mkv", "medias": [
                self._media("1080p", 1080, "", origin=True)]},
        })
        selection = [
            {"kind": "drive#file", "id": "v1", "name": "影片A.mkv"},
            {"kind": "drive#file", "id": "v2", "name": "影片B.mp4"},
            {"kind": "drive#file", "id": "v3", "name": "无链接.mkv"},
        ]
        self.assertTrue(self._run_batch(save_dir, selection), "下载线程应正常结束")
        rows = self._queue_rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][2], "1080p", "应选有链接的最高档（原始档无链接）")
        self.assertEqual(rows[0][3], "完成")
        self.assertEqual(rows[1][3], "完成")
        self.assertTrue(str(rows[2][3]).startswith("跳过"))
        self.assertTrue(os.path.exists(os.path.join(save_dir, "影片A.1080p.mp4")))
        self.assertTrue(os.path.exists(os.path.join(save_dir, "影片B.720p.mp4")))
        self.assertEqual(len(os.listdir(save_dir)), 2, "跳过项不应产生文件")
        # 汇总只写进度栏/队列表/日志，不得再弹模态框打断操作
        self.assertEqual(self.__class__._dialogs, [],
                         "批量结束不应弹模态框")
        self.assertIn("批量结束", self.app.lbl_prog.cget("text"))

    def test_batch_dedups_same_output_name(self):
        """同名同档位不得互相覆盖（第二项自动加 (2) 后缀）"""
        save_dir = os.path.join(self._tmpdir, "batch2")
        self._stub_batch_client({
            "v1": {"name": "同名.mkv", "medias": [
                self._media("720p", 720, "https://dl/a")]},
            "v2": {"name": "同名.mkv", "medias": [
                self._media("720p", 720, "https://dl/b")]},
        })
        selection = [
            {"kind": "drive#file", "id": "v1", "name": "同名.mkv"},
            {"kind": "drive#file", "id": "v2", "name": "同名.mkv"},
        ]
        self.assertTrue(self._run_batch(save_dir, selection))
        self.assertEqual(set(os.listdir(save_dir)),
                         {"同名.720p.mp4", "同名.720p(2).mp4"})
        self.assertEqual([r[3] for r in self._queue_rows()], ["完成", "完成"])

    def test_batch_single_item_failure_does_not_stop_queue(self):
        """中间一项下载失败，后续项仍应照常下载"""
        import pikpak.ui as _ui
        save_dir = os.path.join(self._tmpdir, "batch3")
        self._stub_batch_client({
            "v1": {"name": "好片1.mkv", "medias": [
                self._media("720p", 720, "https://dl/1")]},
            "v2": {"name": "坏片.mkv", "medias": [
                self._media("720p", 720, "https://dl/bad")]},
            "v3": {"name": "好片2.mkv", "medias": [
                self._media("720p", 720, "https://dl/3")]},
        })

        class HalfBad(_FakeDownloader):
            def run(self):
                # 按目标文件名判定（不依赖类级全局状态）：「坏片」那一项报错
                if "坏" in self.dest:
                    raise OSError("ConnectionResetError: [WinError 10054]")
                return _FakeDownloader.run(self)

        orig = _ui.Downloader
        _ui.Downloader = HalfBad
        try:
            selection = [
                {"kind": "drive#file", "id": "v1", "name": "好片1.mkv"},
                {"kind": "drive#file", "id": "v2", "name": "坏片.mkv"},
                {"kind": "drive#file", "id": "v3", "name": "好片2.mkv"},
            ]
            self.assertTrue(self._run_batch(save_dir, selection))
        finally:
            _ui.Downloader = orig
        rows = self._queue_rows()
        self.assertEqual(rows[0][3], "完成")
        self.assertTrue(str(rows[1][3]).startswith("失败"))
        self.assertEqual(rows[2][3], "完成", "失败项不应中断后续下载")
        self.assertEqual(len(os.listdir(save_dir)), 2)

    def test_batch_cancel_marks_remaining_cancelled(self):
        """取消：当前项中断，后续项全部标记已取消且不产生文件"""
        import pikpak.ui as _ui
        from tkinter import filedialog
        save_dir = os.path.join(self._tmpdir, "batch4")
        self._stub_batch_client({
            f"v{i}": {"name": f"片{i}.mkv", "medias": [
                self._media("720p", 720, f"https://dl/{i}")]}
            for i in (1, 2, 3)
        })

        class BlockingFake:
            def __init__(self, url, dest, progress=None, is_cancelled=None, **kw):
                self.is_cancelled = is_cancelled
                self.dest = dest

            def run(self):
                while not (self.is_cancelled and self.is_cancelled()):
                    time.sleep(0.02)
                raise InterruptedError("下载已取消")

        orig = _ui.Downloader
        _ui.Downloader = BlockingFake
        os.makedirs(save_dir, exist_ok=True)
        orig_ask = filedialog.askdirectory
        filedialog.askdirectory = lambda **k: save_dir
        try:
            self.app.cur_selection = [
                {"kind": "drive#file", "id": f"v{i}", "name": f"片{i}.mkv"}
                for i in (1, 2, 3)]
            self.app.batch_download()
            # 等第一项进入「下载中…」再取消
            end = time.time() + 10
            while time.time() < end:
                self.app.update()
                if self.app._dl_queue and \
                        self.app._dl_queue[0].get("status") == "下载中…":
                    break
                time.sleep(0.01)
            self.app.cancel_download()
            self.assertTrue(self._wait_dl())
        finally:
            _ui.Downloader = orig
            filedialog.askdirectory = orig_ask
        self.assertEqual([r[3] for r in self._queue_rows()],
                         ["已取消", "已取消", "已取消"])
        self.assertEqual(os.listdir(save_dir), [], "取消后不应残留文件")

    def test_batch_link_fetch_failure_reported_per_item(self):
        """取链接阶段就失败的项：应在队列里给出原因，其余项照常下载"""
        save_dir = os.path.join(self._tmpdir, "batch5")
        self._stub_batch_client({
            "v1": {"name": "好片.mkv", "medias": [
                self._media("720p", 720, "https://dl/ok")]},
            # v2 未登记 -> 桩招抛 ApiError
        })
        selection = [
            {"kind": "drive#file", "id": "v1", "name": "好片.mkv"},
            {"kind": "drive#file", "id": "v2", "name": "坏片.mkv"},
        ]
        self.assertTrue(self._run_batch(save_dir, selection))
        rows = self._queue_rows()
        self.assertEqual(rows[0][3], "完成")
        self.assertTrue(str(rows[1][3]).startswith("跳过"))
        self.assertEqual(str(rows[1][2]), "—", "无档位时清晰度列占位")

    def test_batch_all_unavailable_warns_and_no_thread(self):
        """全部取不到链接：弹警告，不启动下载线程"""
        from tkinter import filedialog
        save_dir = os.path.join(self._tmpdir, "batch6")
        self._stub_batch_client({
            "v1": {"name": "无链接.mkv", "medias": [
                self._media("1080p", 1080, "", origin=True)]},
        })
        os.makedirs(save_dir, exist_ok=True)
        orig = filedialog.askdirectory
        filedialog.askdirectory = lambda **k: save_dir
        self.app.cur_selection = [
            {"kind": "drive#file", "id": "v1", "name": "无链接.mkv"}]
        before = self.app._dl_thread
        try:
            self.app.batch_download()
            self.pump(0.6)
        finally:
            filedialog.askdirectory = orig
        self.assertEqual(self._last_dialog(), "showwarning")
        self.assertEqual(self.app._dl_thread, before, "不应启动下载线程")

    def test_batch_waits_instead_of_concurrent_download(self):
        """下载位被占用时：批量队列必须等待，绝不并发第二个下载。

        并发下载会：进度条来回跳、共用取消标志、被 CDN 以 503 限流，
        并让先结束的一边弹出汇总而另一边仍在下（实测复现过的现象）。
        """
        import pikpak.ui as _ui
        from tkinter import filedialog
        save_dir = os.path.join(self._tmpdir, "batch_wait")
        os.makedirs(save_dir, exist_ok=True)
        self._stub_batch_client({
            "v1": {"name": "等待片.mkv", "medias": [
                self._media("720p", 720, "https://dl/w")]},
        })
        started = []

        class Spy(_FakeDownloader):
            def __init__(self, url, dest, **kw):
                started.append(dest)
                _FakeDownloader.__init__(self, url, dest, **kw)

        orig_dl = _ui.Downloader
        orig_ask = filedialog.askdirectory
        _ui.Downloader = Spy
        filedialog.askdirectory = lambda **k: save_dir
        try:
            self.app.cur_selection = [
                {"kind": "drive#file", "id": "v1", "name": "等待片.mkv"}]
            self.app.batch_download()          # 入口守卫通过，后台开始取链接
            # 真实竞态：取链接的十几秒里用户又发起了单文件下载，占住下载位
            self.app._dl_thread = _FakeThread(True)
            self.pump(1.2)
            self.assertEqual(started, [], "下载位被占时不得并发启动队列")
            self.assertIsNotNone(self.app._queue_wait_job, "应挂起等待任务")
            self.assertIn("等待当前下载", self.app.lbl_prog.cget("text"))
            # 让出下载位 -> 队列应自动开始
            self.app._dl_thread = None
            self.assertTrue(self._wait_dl())
            self.assertEqual(len(started), 1, "下载位空闲后应自动开始")
            self.assertEqual([r[3] for r in self._queue_rows()], ["完成"])
        finally:
            _ui.Downloader = orig_dl
            filedialog.askdirectory = orig_ask

    def test_stale_progress_session_ignored(self):
        """非当前会话的进度消息不得推动进度条（防两个下载交错乱跳）"""
        self.app._dl_session = 5
        self.app._cur_item_label = ""
        self.app.prog["value"] = 0
        self.app._on_progress(("ok", (524288, 1048576, 1.0, 5)))
        self.assertGreater(self.app.prog["value"], 0)
        self.app.prog["value"] = 0
        self.app._on_progress(("ok", (524288, 1048576, 1.0, 4)))   # 过期会话
        self.assertEqual(self.app.prog["value"], 0, "过期会话的进度应被丢弃")
        self.app._on_progress(("ok", (524288, 1048576, 1.0)))     # 旧式三元组
        self.assertGreater(self.app.prog["value"], 0, "应兼容不带会话号的进度")

    def test_failed_item_auto_retried_once(self):
        """首轮失败项应自动再试一轮；第二轮成功则最终状态为完成"""
        import pikpak.ui as _ui
        save_dir = os.path.join(self._tmpdir, "batch_auto_retry")
        self._stub_batch_client({
            "v1": {"name": "甲.mkv", "medias": [
                self._media("720p", 720, "https://dl/a")]},
            "v2": {"name": "乙.mkv", "medias": [
                self._media("720p", 720, "https://dl/b")]},
        })
        calls = {}

        class FlakyOnce(_FakeDownloader):
            def __init__(self, url, dest, **kw):
                _FakeDownloader.__init__(self, url, dest, **kw)
                self.round = calls.get(dest, 0)
                calls[dest] = self.round + 1

            def run(self):
                if self.round == 0 and "甲" in self.dest:
                    raise OSError("ConnectionResetError: [WinError 10054]")
                return _FakeDownloader.run(self)

        orig = _ui.Downloader
        _ui.Downloader = FlakyOnce
        try:
            selection = [
                {"kind": "drive#file", "id": "v1", "name": "甲.mkv"},
                {"kind": "drive#file", "id": "v2", "name": "乙.mkv"},
            ]
            self.assertTrue(self._run_batch(save_dir, selection))
        finally:
            _ui.Downloader = orig
        rows = self._queue_rows()
        self.assertEqual([r[3] for r in rows], ["完成", "完成"],
                         "首轮失败应被第二轮自动重试救回")
        self.assertEqual(calls[os.path.join(save_dir, "甲.720p.mp4")], 2,
                         "失败项应恰好重试一次")
        self.assertEqual(calls[os.path.join(save_dir, "乙.720p.mp4")], 1,
                         "成功项不应被重复下载")

    def test_retry_failed_refetches_skipped_items(self):
        """手动重试：跳过项重新取链接后应能下下来"""
        import pikpak.ui as _ui
        save_dir = os.path.join(self._tmpdir, "batch_manual_retry")
        # 第一轮：v2 无可用链接 -> 跳过
        self._stub_batch_client({
            "v1": {"name": "丙.mkv", "medias": [
                self._media("720p", 720, "https://dl/c")]},
            "v2": {"name": "丁.mkv", "medias": [
                self._media("1080p", 1080, "", origin=True)]},
        })
        selection = [
            {"kind": "drive#file", "id": "v1", "name": "丙.mkv"},
            {"kind": "drive#file", "id": "v2", "name": "丁.mkv"},
        ]
        self.assertTrue(self._run_batch(save_dir, selection))
        self.assertEqual([r[3] for r in self._queue_rows()][1].startswith("跳过"), True)
        # 转码完成/权限开通后：v2 现在有链接了
        self._stub_batch_client({
            "v2": {"name": "丁.mkv", "medias": [
                self._media("1080p", 1080, "https://dl/d")]},
        })
        orig = _ui.Downloader
        _ui.Downloader = _FakeDownloader
        try:
            self.app.retry_failed()
            self.assertTrue(self._wait_dl())
        finally:
            _ui.Downloader = orig
        rows = self._queue_rows()
        self.assertEqual([r[3] for r in rows], ["完成", "完成"])
        self.assertEqual(rows[1][2], "1080p", "重取链接后应拿到新档位")
        self.assertTrue(os.path.exists(os.path.join(save_dir, "丁.1080p.mp4")))

    def test_retry_failed_nothing_to_do(self):
        """队列空 / 无待重试项时应提示而不是报错"""
        self.app._dl_queue = []
        self.app.retry_failed()
        self.assertEqual(self._last_dialog(), "showinfo")
        self.app._dl_queue = [{"name": "a", "label": "720p", "status": "完成"}]
        self.app.retry_failed()
        self.assertEqual(self._last_dialog(), "showinfo")

    def test_cancel_download_cancels_pending_queue(self):
        """队列还在等下载位时点取消：应取消排队而不是报「没有下载」"""
        self.app._dl_queue = [{"name": "a", "label": "720p", "status": "排队中"}]
        self.app._queue_wait_job = self.app.after(60000, lambda: None)
        self.app.cancel_download()
        self.assertIsNone(self.app._queue_wait_job)
        self.assertIn("已取消排队", self.app.lbl_prog.cget("text"))
        self.assertEqual([r[3] for r in self._queue_rows()], ["已取消"])

    # ---- 磁盘空间不足友好提示（L7）----
    def test_friendly_disk_full_error(self):
        exc = OSError(errno.ENOSPC, "No space left on device")
        self.assertIn("磁盘空间不足", self.app._friendly_dl_error(exc))

    def test_friendly_error_passthrough(self):
        self.assertEqual(self.app._friendly_dl_error(ValueError("普通错误")),
                         "普通错误")

    # ---- 重构与缺陷修复回归用例 ----
    def test_version_matches_package(self):
        import pikpak
        import pikpak.ui as _ui
        self.assertEqual(_ui.APP_VERSION, pikpak.__version__)

    def test_go_parent_uses_dir_stack_without_resolve_path(self):
        """进入子目录后返回上级应使用目录栈 O(1) 回退，不调用 resolve_path"""
        self.app.reload_dir()
        self.pump()
        rows = self.app.tv_files.get_children()
        self.app.tv_files.selection_set(rows[0])     # 进入「电影」f1
        self.app._on_file_select()
        self.app.open_selected()
        self.pump()
        self.assertEqual(self.app.cwd_path, "/电影")
        self.assertEqual(self.app.cwd_id, "f1")

        # 再模拟进一层，然后禁掉 resolve_path 验证回退走栈
        self.app._dir_stack.append(("f1", "/电影"))
        self.app.cwd_id, self.app.cwd_path = "f2", "/电影/动作"

        def no_resolve(_path):
            raise AssertionError("有目录栈时不应再从根目录 resolve_path")

        self.app.client.resolve_path = no_resolve
        self.app.go_parent()
        self.pump()
        self.assertEqual(self.app.cwd_path, "/电影")
        self.assertEqual(self.app.cwd_id, "f1")

    def test_fetch_link_hls_switches_to_ffmpeg_and_blocks_builtin(self):
        """m3u8 流链接应自动切换 ffmpeg 命令，并拦截内置单文件下载"""
        self.app.cur_file = {"id": "v_hls", "name": "加密流.mkv"}
        self.app.cur_medias = [{
            "index": 0, "label": "720p", "height": 720, "is_origin": False,
            "is_default": True, "is_visible": True, "priority": None,
            "size": None, "url": "https://dl-a.mypikpak.com/stream/index.m3u8?sign=1",
            "expire": "2026-09-22T12:00:00Z", "video": {"height": 720},
        }]
        self.app.cmb_tool.set("IDM")
        self.app.cmb_quality.set("720")
        self.app.fetch_link()
        self.assertEqual(self.app.cmb_tool.get(), "ffmpeg", "m3u8 应自动切换到 ffmpeg")
        self.assertIn("ffmpeg", self.app.txt_cmd.get("1.0", "end"))
        self.assertIn("m3u8", self.app.lbl_picked.cget("text"))

        before_dl = dict(_FakeDownloader.last)
        n = self._dialogs_count()
        self.app.start_download()
        self.assertGreater(self._dialogs_count(), n)
        self.assertEqual(self._last_dialog(), "showwarning")
        self.assertEqual(_FakeDownloader.last, before_dl, "不应启动内置下载器")

    def test_batch_skips_hls_only_and_prefers_direct(self):
        """批量下载：仅含 m3u8 的文件应跳过并给出提示，同时含直链时改选直链"""
        save_dir = os.path.join(self._tmpdir, "batch_hls")
        self._stub_batch_client({
            "v1": {"name": "纯流.mkv", "medias": [
                self._media("720p", 720, "https://dl/a/index.m3u8?k=1")]},
            "v2": {"name": "混合.mkv", "medias": [
                self._media("1080p", 1080, "https://dl/b/index.m3u8"),
                self._media("720p", 720, "https://dl/b/720.mp4")]},
        })
        selection = [
            {"kind": "drive#file", "id": "v1", "name": "纯流.mkv"},
            {"kind": "drive#file", "id": "v2", "name": "混合.mkv"},
        ]
        self.assertTrue(self._run_batch(save_dir, selection))
        rows = self._queue_rows()
        self.assertTrue(str(rows[0][3]).startswith("跳过"))
        self.assertIn("m3u8", str(rows[0][3]))
        self.assertEqual(rows[1][2], "720p")
        self.assertEqual(rows[1][3], "完成")

    def test_batch_respects_selected_batch_quality(self):
        """批量下载应遵循文件浏览页选定的清晰度，而非强制 best"""
        save_dir = os.path.join(self._tmpdir, "batch_q720")
        self._stub_batch_client({
            "v1": {"name": "大片.mkv", "medias": [
                self._media("原始", 2160, "https://dl/origin", origin=True),
                self._media("720p", 720, "https://dl/720")]},
        })
        self.app.cmb_batch_quality.set("720")
        selection = [{"kind": "drive#file", "id": "v1", "name": "大片.mkv"}]
        self.assertTrue(self._run_batch(save_dir, selection))
        rows = self._queue_rows()
        self.assertEqual(rows[0][2], "720p", "选定 720 时不应下载 2160 原始档")
        self.assertEqual(rows[0][3], "完成")

    def test_batch_uses_cache_only_not_fetch_origin(self):
        """批量取链应仅调用 file_info(usage='CACHE')，不触发 file_info_with_origin"""
        called = []

        def fake_file_info(fid, usage="CACHE"):
            called.append((fid, usage))
            return {"file_info": {"name": "片.mkv", "medias": [
                self._media("720p", 720, "https://dl/720")]}}

        def forbid_with_origin(_fid):
            raise AssertionError("批量取链不应调用 file_info_with_origin")

        self.app.client.file_info = fake_file_info
        self.app.client.file_info_with_origin = forbid_with_origin
        item = self.app._fetch_best_link("v1", "片.mkv", self._tmpdir, set())
        self.assertEqual(called, [("v1", "CACHE")])
        self.assertEqual(item["url"], "https://dl/720")

    def test_batch_auto_retry_refetches_expired_link(self):
        """批量第 1 轮遇 403/过期失败时，自动第 2 轮应刷新直链并成功完成"""
        import pikpak.ui as _ui
        save_dir = os.path.join(self._tmpdir, "batch_expired")
        fetch_count = [0]

        def fake_file_info(fid, usage="CACHE"):
            fetch_count[0] += 1
            url = (f"https://dl/expired_{fetch_count[0]}"
                   if fetch_count[0] == 1 else "https://dl/fresh_2")
            return {"file_info": {"name": "限时片.mkv", "medias": [
                self._media("720p", 720, url)]}}

        self.app.client.file_info = fake_file_info
        seen_urls = []

        class ExpireFirst(_FakeDownloader):
            def __init__(self, url, dest, **kw):
                self.url = url
                seen_urls.append(url)
                _FakeDownloader.__init__(self, url, dest, **kw)

            def run(self):
                if self.url.endswith("expired_1"):
                    raise OSError("HTTP Error 403: Forbidden")
                return _FakeDownloader.run(self)

        orig = _ui.Downloader
        _ui.Downloader = ExpireFirst
        try:
            selection = [{"kind": "drive#file", "id": "v1", "name": "限时片.mkv"}]
            self.assertTrue(self._run_batch(save_dir, selection))
        finally:
            _ui.Downloader = orig
        rows = self._queue_rows()
        self.assertEqual(rows[0][3], "完成", "自动第 2 轮应刷新过期直链并成功")
        self.assertEqual(fetch_count[0], 2, "应在自动第 2 轮重新取一次链接")
        self.assertEqual(seen_urls, ["https://dl/expired_1", "https://dl/fresh_2"])

    def test_bg_buttons_disabled_while_busy_and_restored(self):
        """后台任务在途时异步按钮应置灰防重，结束后恢复可点"""
        import threading as _t
        gate = _t.Event()
        self.app.run_bg("slow_ux", lambda: gate.wait(2))
        self.assertEqual(str(self.app.btn_reload.cget("state")), "disabled")
        self.assertEqual(str(self.app.btn_login.cget("state")), "disabled")
        self.assertEqual(str(self.app.btn_batch.cget("state")), "disabled")
        gate.set()
        self.pump(0.35)
        self.assertEqual(str(self.app.btn_reload.cget("state")), "normal")
        self.assertEqual(str(self.app.btn_login.cget("state")), "normal")
        self.assertEqual(str(self.app.btn_batch.cget("state")), "normal")

    def test_empty_states_toggle_with_data(self):
        """列表空状态浮层随登录/数据加载显示与隐藏，且不污染 Treeview 行"""
        # 初始队列为空 -> 显示队列空状态
        self.assertTrue(self.app.lbl_queue_empty.place_info())
        self.assertEqual(len(self.app.tv_queue.get_children()), 0)

        # 未登录时文件空状态提示登录并展示跳转按钮
        self.app.client.access_token = None
        self.app._update_files_empty()
        self.assertTrue(self.app._files_empty_box.place_info())
        self.assertIn("尚未登录", self.app.lbl_files_empty.cget("text"))
        self.assertTrue(self.app.btn_files_goto_conn.winfo_manager())

        # 登录后加载目录 -> 文件空状态隐藏
        self.app.client.access_token = "fake-token"
        self.app.reload_dir()
        self.pump()
        self.assertEqual(self.app._files_empty_box.place_info(), {})
        self.assertEqual(len(self.app.tv_files.get_children()), 2)

        # 渲染队列 -> 队列空状态隐藏
        self.app._render_queue([{"name": "a.mp4", "label": "720p", "status": "完成"}])
        self.assertEqual(self.app.lbl_queue_empty.place_info(), {})

    def test_log_persists_redacted_to_disk(self):
        """UI 日志应同步脱敏落盘到指定日志文件"""
        self.app.log("调试日志 Bearer SECRET_TOK_99 refresh_token=TOPSECRET", level="warn")
        self.assertTrue(os.path.exists(self._test_log_path))
        with open(self._test_log_path, encoding="utf-8") as fh:
            content = fh.read()
        self.assertIn("调试日志", content)
        self.assertNotIn("SECRET_TOK_99", content)
        self.assertNotIn("TOPSECRET", content)
        self.assertIn("***", content)


@unittest.skipUnless(_HAS_TK, "环境缺少 tkinter")
class TestProxyPrefill(unittest.TestCase):
    """M3：--proxy（体现为 client.proxy）应回显到界面代理输入框"""

    def test_ent_proxy_reflects_client_proxy(self):
        from pikpak.ui import MainWindow
        c = FakeClient()
        c.proxy = "http://127.0.0.1:7897"
        app = MainWindow(client=c, auto_load_token=False, log_path="")
        try:
            app.update()
            self.assertEqual(app.ent_proxy.get(), "http://127.0.0.1:7897")
        finally:
            try:
                if getattr(app, "_poll_job", None):
                    app.after_cancel(app._poll_job)
            except tk.TclError:
                pass
            app.destroy()
            # 已销毁窗口的循环引用必须在主线程回收：若留给后续的
            # 工作线程 GC，Tk 变量会在非主线程释放而崩溃
            import gc
            gc.collect()


if __name__ == "__main__":
    unittest.main(verbosity=2)