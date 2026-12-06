# -*- coding: utf-8 -*-
"""下载控制器混入：单文件下载、命令生成、批量排队与重试调度。

所有下载与批量取链工作都在后台线程执行，通过 MainWindow._queue
回传主线程渲染，保证 Tkinter 线程安全。
"""

import errno
import os
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from . import ui_theme as T
from .client import ApiError
from .config import normalize_proxy
from .download import build_commands, guess_out_name, is_hls_url
from .media import MediaError, pick_media, summarize_medias

# 判定为直链过期/鉴权失效的特征：自动第 2 轮重试时刷新链接
_EXPIRED_LINK_MARKERS = (
    "HTTP 401", "HTTP 403", "HTTP 404", "HTTP 410",
    "HTTP Error 401", "HTTP Error 403", "HTTP Error 404", "HTTP Error 410",
    "Forbidden", "Gone", "Unauthorized", "过期",
)


def _looks_like_expired_link(text: str) -> bool:
    """判断下载失败原因是否疑似签名直链过期或被拒（需重新取链）"""
    s = text or ""
    return any(m in s for m in _EXPIRED_LINK_MARKERS)


class DownloadMixin:
    """挂接到 MainWindow 上的下载与批量队列能力。"""

    @staticmethod
    def _downloader_cls():
        """从 pikpak.ui 读取 Downloader 类，保持测试改桩 pikpak.ui.Downloader 兼容。"""
        ui_mod = sys.modules.get("pikpak.ui")
        if ui_mod is not None and hasattr(ui_mod, "Downloader"):
            return ui_mod.Downloader
        from .download import Downloader
        return Downloader

    # ============ 取链接与命令生成 ============
    def fetch_link(self):
        """按所选清晰度取直链，并生成命令"""
        if not self.cur_medias:
            messagebox.showinfo("提示", "请先在「文件浏览」页选中一个视频并查看清晰度。")
            return
        want = self.cmb_quality.get()
        try:
            picked = pick_media(self.cur_medias, want)
        except MediaError as exc:
            # 若只剩原始档，询问用户是否接受（避免莫名下到超大文件）
            if self._has_origin_only():
                origin = next(m for m in self.cur_medias
                              if m["url"] and m["is_origin"])
                if messagebox.askyesno(
                        "没有该清晰度",
                        f"{exc}\n\n该文件只有原始档（{origin['label']}"
                        f"{'，' + str(origin['height']) + 'p' if origin['height'] else ''}）。\n"
                        "原始档体积可能大很多，是否改用原始档？"):
                    picked = origin
                else:
                    return
            else:
                messagebox.showwarning("无法取链接", str(exc))
                self.log(f"取链接失败：{str(exc).splitlines()[0]}", level="warn")
                return
        if not picked.get("url"):
            messagebox.showwarning("无法取链接",
                                   f"档位「{picked['label']}」没有可用链接"
                                   "（可能需要会员权限）。")
            return
        self.cur_picked = picked
        name = self.cur_file.get("name") if self.cur_file else "output"
        out_name = guess_out_name(name, picked["label"])
        self._out_name = out_name
        hls = is_hls_url(picked["url"])
        if hls:
            # HLS/m3u8 必须用 ffmpeg 合并与解密，自动切到 ffmpeg 命令
            self.cmb_tool.set("ffmpeg")
        self.lbl_picked.config(
            text=f"已取：{picked['label']}"
                 f"{'（原始）' if picked['is_origin'] else ''}"
                 f"{'（m3u8 流，请用 ffmpeg）' if hls else ''}　"
                 f"过期：{picked['expire'] or '未知'}",
            fg=T.C_WARN if hls else T.C_OK)
        self._refresh_cmd_text()
        if hls:
            self.log("检测到 m3u8/HLS 流链接，已自动切换为 ffmpeg 命令"
                     "（内置下载器不支持 HLS 分片流）", level="warn")
        else:
            self.log(f"已生成 {picked['label']} 的下载命令：{out_name}", level="ok")

    def _has_origin_only(self) -> bool:
        """判断是否「只有原始档带链接」（没有可用的转码档）"""
        playable = [m for m in self.cur_medias if m["url"]]
        return bool(playable) and all(m["is_origin"] for m in playable)

    def _refresh_cmd_text(self):
        if not self.cur_picked:
            return
        name = self.cur_file.get("name") if self.cur_file else "output"
        out_name = getattr(self, "_out_name",
                           guess_out_name(name, self.cur_picked["label"]))
        cmds = build_commands(self.cur_picked["url"], out_name)
        tool = self.cmb_tool.get() or "IDM"
        self.txt_cmd.delete("1.0", "end")
        self.txt_cmd.insert("1.0", cmds.get(tool, ""))

    def copy_cmd(self):
        text = self.txt_cmd.get("1.0", "end").strip()
        if not text:
            messagebox.showinfo("提示", "还没有可复制的命令，请先取链接。")
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.log("命令已复制到剪贴板", level="ok")

    # ============ 单文件内置下载 ============
    def _dl_busy(self) -> bool:
        """下载位是否被占用（单文件下载与批量队列共用同一个位）。"""
        return bool(self._dl_thread and self._dl_thread.is_alive())

    def _next_session(self) -> int:
        """发一个下载会话号（仅主线程调用）"""
        self._dl_seq += 1
        return self._dl_seq

    def _dl_options(self):
        """读取界面上的下载选项：(proxy, fallback, threads, resume)。"""
        proxy_cfg = normalize_proxy(self.ent_proxy.get())
        # 勾选「走代理」则以代理为首选；否则直连优先，仍把代理留作后备
        if self.chk_proxy.get():
            proxy, fallback = proxy_cfg, None
        else:
            proxy, fallback = None, proxy_cfg
        try:
            threads = int(self.cmb_threads.get())
        except (TypeError, ValueError, tk.TclError):
            threads = 2
        return proxy, fallback, threads, bool(self.chk_resume.get())

    def start_download(self):
        """选保存路径并启动内置下载"""
        if self._dl_busy():
            messagebox.showwarning("提示", "已有下载进行中，请先取消或等待完成。")
            return
        if not self.cur_picked or not self.cur_picked.get("url"):
            messagebox.showinfo("提示", "请先取链接。")
            return
        url = self.cur_picked["url"]
        if is_hls_url(url):
            self.cmb_tool.set("ffmpeg")
            self._refresh_cmd_text()
            messagebox.showwarning(
                "不支持内置下载",
                "当前档位为 m3u8 / HLS 分片流（可能带 AES-128 加密），\n"
                "内置单文件下载器无法合并与解密此类视频。\n\n"
                "已自动切换上方命令为 ffmpeg，请点击「复制命令」并在终端运行。")
            self.log("已拦截对 m3u8 链接的内置下载，请改用上方 ffmpeg 命令", level="warn")
            return
        name = self.cur_file.get("name") if self.cur_file else "output"
        default = getattr(self, "_out_name",
                          guess_out_name(name, self.cur_picked["label"]))
        dest = filedialog.asksaveasfilename(
            title="保存到", initialfile=default,
            defaultextension=".mp4",
            filetypes=[("MP4 视频", "*.mp4"), ("所有文件", "*.*")])
        if not dest:
            return
        proxy, fallback, threads, resume = self._dl_options()
        self._cancel_dl = False
        self._cur_item_label = ""        # 单文件下载不带队列前缀
        self.prog["value"] = 0
        self.lbl_prog.config(text="开始下载…")

        route = "代理优先" if proxy else ("直连优先，代理后备" if fallback else "直连")
        self.log(f"开始下载：{dest}（{route}，{threads} 线程分段"
                 f"{'，断点续传开' if resume else ''}）")
        session = self._next_session()
        self._dl_session = session       # 只认本次下载的进度
        self._dl_thread = threading.Thread(
            target=self._download_worker,
            args=(url, dest, proxy, fallback, threads, resume, session),
            daemon=True)
        self._dl_thread.start()

    def _download_worker(self, url, dest, proxy, fallback=None, threads=8,
                         resume=True, session=0):
        def on_progress(done, total, speed):
            self._queue.put(("progress", ("ok", (done, total, speed, session))))

        def on_retry(attempt, total, reason):
            self._queue.put(("dl_retry", ("ok", (attempt, total, reason))))

        def on_note(text):
            self._queue.put(("dl_note", ("ok", text)))

        dl_cls = self._downloader_cls()
        try:
            d = dl_cls(url, dest, progress=on_progress,
                       is_cancelled=lambda: self._cancel_dl, proxy=proxy,
                       fallback_proxy=fallback, attempts=3, timeout=30,
                       on_retry=on_retry, threads=threads,
                       resume=resume, auto_threads=True,
                       on_note=on_note)
            d.run()
            self._queue.put(("dl_done", ("ok", dest)))
        except InterruptedError:
            self._queue.put(("dl_done", ("err", "已取消")))
        except Exception as exc:                            # noqa: BLE001
            self._queue.put(("dl_done", ("err", exc)))

    # ============ 批量下载（多选排队） ============
    def _batch_quality(self) -> str:
        """读取文件浏览页的批量清晰度设置，缺失时回落 best。"""
        cmb = getattr(self, "cmb_batch_quality", None)
        if cmb is not None:
            try:
                val = (cmb.get() or "").strip()
                if val:
                    return val
            except tk.TclError:
                pass
        return "best"

    def batch_download(self):
        """多选视频 → 选保存目录 → 按设定清晰度取链接 → 排队顺序下载"""
        if not self._require_login():
            return
        videos = [f for f in self.cur_selection
                  if f.get("kind") != "drive#folder"]
        if not videos:
            messagebox.showinfo(
                "提示", "请先在「文件浏览」页选中一个或多个视频文件。\n"
                        "（按住 Ctrl 加选，或 Shift 选一段）")
            return
        if self._dl_busy():
            messagebox.showwarning("提示", "已有下载进行中，请先取消或等待完成。")
            return
        save_dir = filedialog.askdirectory(title="选择保存目录")
        if not save_dir:
            return
        quality = self._batch_quality()
        files = [{"id": f.get("id") or "", "name": f.get("name") or ""}
                 for f in videos]
        self.log(f"正在获取 {len(files)} 个文件的「{quality}」档位链接…")
        self.run_bg("batch_links", self._do_fetch_batch_links,
                    files, save_dir, quality)

    @staticmethod
    def _unique_dest(dest: str, used: set) -> str:
        """同名同档位时追加 (2)/(3)… 后缀，避免后一项覆盖前一项"""
        if dest not in used:
            return dest
        root, ext = os.path.splitext(dest)
        n = 2
        while f"{root}({n}){ext}" in used:
            n += 1
        return f"{root}({n}){ext}"

    def _fetch_best_link(self, file_id, name, save_dir, used, index=0,
                         quality: str = "best"):
        """取单个文件指定清晰度的直链并算出目标路径。

        只调用 file_info(usage="CACHE")（不发多余的 FETCH 请求），
        将批量准备阶段的接口请求数减半。
        在后台线程执行，不得触碰 Tk 对象；失败时写入 error 字段。
        """
        item = {"index": index, "id": file_id, "name": name, "label": "",
                "url": "", "dest": "", "save_dir": save_dir,
                "quality": quality, "status": "排队中", "error": None}
        try:
            info = self.client.file_info(file_id, usage="CACHE")
            fi = info.get("file_info") or info
            name = fi.get("name") or name
            medias = summarize_medias(fi)
            picked = pick_media(medias, quality)
            if not picked.get("url"):
                raise MediaError("没有任何带链接的档位（可能需要会员或仍在转码）")
            if is_hls_url(picked["url"]):
                # 若选中档位是 m3u8 流，优先尝试非 HLS 的其它可用档位；均无则跳过
                direct_only = [m for m in medias if m.get("url") and not is_hls_url(m["url"])]
                if direct_only:
                    picked = pick_media(direct_only, quality)
                else:
                    raise MediaError("仅含 m3u8/HLS 流，内置下载器不支持（请单选后用 ffmpeg）")
            dest = self._unique_dest(
                os.path.join(save_dir, guess_out_name(name, picked["label"])),
                used)
            used.add(dest)
            item.update({"name": name, "label": picked["label"],
                         "url": picked["url"], "dest": dest})
        except (MediaError, ApiError) as exc:
            item["error"] = str(exc).splitlines()[0]
        except Exception as exc:                            # noqa: BLE001
            item["error"] = f"{type(exc).__name__}: {exc}"
        return item

    def _do_fetch_batch_links(self, files, save_dir, quality: str = "best"):
        """后台：逐个取链接。单项失败不中断整批，记录错误并跳过。"""
        items, used = [], set()
        for i, f in enumerate(files):
            items.append(self._fetch_best_link(
                f.get("id") or "", f.get("name") or f"video_{i + 1}",
                save_dir, used, i, quality=quality))
        return items

    def _on_batch_links(self, payload):
        _, items = self._unpack(payload)
        if items is None:
            return
        items = items or []
        playable = [it for it in items if it.get("url")]
        if not playable:
            detail = "\n".join(
                f"· {it['name']}：{it['error'] or '无可用链接'}" for it in items[:10])
            messagebox.showwarning("无法下载", "所选文件都取不到可用链接：\n" + detail)
            return
        self._dl_queue = items
        self._render_queue(items)
        skipped = len(items) - len(playable)
        self.log(f"已排入 {len(items)} 项，其中 {len(playable)} 项可下载"
                 + (f"，{skipped} 项取链接失败将跳过" if skipped else ""),
                 level="ok")
        self.nb.select(self.tab_download)
        self._start_queue_download()

    def _start_queue_download(self, only=None, refetch=False, waited=0):
        """启动队列下载线程；下载位被占用时等待，绝不并发第二个下载。"""
        if self._dl_busy():
            if waited == 0:
                self.log("已有下载进行中，批量队列将等它结束后自动开始…",
                         level="warn")
                self.lbl_prog.config(text="等待当前下载结束…")
            if waited >= self.QUEUE_WAIT_MAX_S:
                self.log("等待下载位超时，批量队列未启动。", level="err")
                messagebox.showwarning(
                    "未能开始", "等待当前下载结束超时，批量队列未启动。\n"
                                "请等下载完成后点「重试未完成项」。")
                return
            self._queue_wait_job = self.after(
                1000, self._start_queue_download, only, refetch, waited + 1)
            return
        self._queue_wait_job = None
        proxy, fallback, threads, resume = self._dl_options()
        self._cancel_dl = False
        self._cur_item_label = ""
        self.prog["value"] = 0
        self.lbl_prog.config(text="开始批量下载…")
        base = self._dl_seq
        self._dl_seq += len(self._dl_queue) + 1
        self._dl_session = 0             # 首项的 dl_item 到达前不认任何进度
        self._dl_thread = threading.Thread(
            target=self._dl_queue_worker,
            args=(proxy, fallback, threads, resume, base, only, refetch),
            daemon=True)
        self._dl_thread.start()

    def _dl_queue_worker(self, proxy, fallback, threads, resume,
                         base_session=0, only=None, refetch=False):
        """顺序下载队列：单项失败/跳过不影响其余项；取消则终止后续项。

        首轮跑完仍有失败项时会自动再跑一轮：
          · 链路抖动类失败保留原链接（可断点续传接着下）
          · 401/403/404/410 等疑似直链过期失败自动重新取链
        """
        queue = self._dl_queue
        idxs = (list(range(len(queue))) if only is None
                else [i for i in only if 0 <= i < len(queue)])
        total = len(queue)
        dl_cls = self._downloader_cls()

        def snapshot():
            return [dict(it) for it in queue]

        def push():
            self._queue.put(("dl_queue", ("ok", snapshot())))

        for rnd in (1, 2):
            if self._cancel_dl:
                break
            if rnd == 1:
                pending = idxs
            else:
                pending = [i for i in idxs
                           if str(queue[i].get("status") or "").startswith("失败")]
                if not pending:
                    break
                for i in pending:
                    queue[i]["status"] = "待重试"
                push()
                self._queue.put(("dl_note", ("ok",
                    f"第 2 轮：自动重试 {len(pending)} 个失败项"
                    f"（链路失败断点续传，过期链接自动刷新）")))
            for i in pending:
                item = queue[i]
                session = base_session + i + 1
                if self._cancel_dl:
                    item["status"] = "已取消"
                    push()
                    continue
                expired = _looks_like_expired_link(
                    item.get("last_error") or item.get("status") or "")
                need_refetch = bool(item.get("id")) and (
                    (refetch and (not item.get("url") or rnd > 1 or expired))
                    or (rnd > 1 and expired)
                )
                if need_refetch:
                    used = {q.get("dest") for q in queue
                            if q.get("dest") and q is not item}
                    fresh = self._fetch_best_link(
                        item["id"], item["name"], item.get("save_dir") or "",
                        used, item.get("index", i),
                        quality=item.get("quality") or "best")
                    if fresh.get("url"):
                        item.update({k: fresh[k] for k in
                                     ("label", "url", "dest", "error")})
                        item["last_error"] = ""
                    elif not item.get("url"):
                        item["error"] = fresh.get("error") or item.get("error")
                if not item.get("url"):
                    item["status"] = f"跳过：{item.get('error') or '无可用链接'}"
                    push()
                    continue
                item["status"] = ("下载中…" if rnd == 1
                                  else f"重试中…（第 {rnd} 轮）")
                push()
                self._queue.put(("dl_item", ("ok", (
                    i, total, item["name"], item["label"], session))))

                def on_progress(done, tt, speed, _s=session):
                    self._queue.put(("progress", ("ok", (done, tt, speed, _s))))

                def on_retry(attempt, tot, reason):
                    self._queue.put(("dl_retry", ("ok", (attempt, tot, reason))))

                def on_note(text):
                    self._queue.put(("dl_note", ("ok", text)))

                try:
                    d = dl_cls(item["url"], item["dest"],
                               progress=on_progress,
                               is_cancelled=lambda: self._cancel_dl,
                               proxy=proxy, fallback_proxy=fallback,
                               attempts=3, timeout=30, on_retry=on_retry,
                               threads=threads, resume=resume,
                               auto_threads=True, on_note=on_note)
                    d.run()
                    item["status"] = "完成"
                    item["last_error"] = ""
                except InterruptedError:
                    item["status"] = "已取消"
                except Exception as exc:                    # noqa: BLE001
                    msg = self._friendly_dl_error(exc)
                    item["last_error"] = msg
                    item["status"] = "失败：" + msg.splitlines()[0]
                push()
        self._queue.put(("dl_batch_done", ("ok", snapshot())))

    def retry_failed(self):
        """重下队列里的失败/跳过项。"""
        if not self._dl_queue:
            messagebox.showinfo("提示", "队列为空，请先批量下载。")
            return
        if self._dl_busy():
            messagebox.showwarning("提示", "已有下载进行中，请先取消或等待完成。")
            return
        idxs = [i for i, it in enumerate(self._dl_queue)
                if str(it.get("status") or "").startswith(("失败", "跳过"))]
        if not idxs:
            messagebox.showinfo("提示", "队列里没有需要重试的项。")
            return
        for i in idxs:
            self._dl_queue[i]["status"] = "待重试"
        self._render_queue(self._dl_queue)
        self.log(f"重试 {len(idxs)} 个未完成项（跳过项与过期链接会重新取链接）…")
        self._start_queue_download(only=idxs, refetch=True)

    # ============ 队列与进度渲染回调（主线程） ============
    def _render_queue(self, snapshot):
        """把队列快照渲染到「下载队列」表格（仅主线程调用）"""
        self.tv_queue.delete(*self.tv_queue.get_children())
        for i, it in enumerate(snapshot, 1):
            self.tv_queue.insert("", "end", values=(
                i, it.get("name") or "", it.get("label") or "—",
                it.get("status") or ""))
        if hasattr(self, "_update_queue_empty"):
            self._update_queue_empty()

    def _on_dl_queue(self, payload):
        _, snapshot = self._unpack(payload)
        if snapshot is None:
            return
        self._render_queue(snapshot)

    def _on_dl_item(self, payload):
        """队列切到下一项：进度条归零，进度栏显示「第 i/N 项 文件名」"""
        _, value = self._unpack(payload)
        if value is None:
            return
        if len(value) == 5:
            i, total, name, label, session = value
            self._dl_session = session   # 只认本项进度，其余下载的消息一律丢弃
        else:
            i, total, name, label = value
        self._cur_item_label = f"[{i + 1}/{total}] {name}"
        self.prog["value"] = 0
        self.lbl_prog.config(text=f"{self._cur_item_label}（{label}）")

    def _on_dl_batch_done(self, payload):
        """整批结束：汇总写进进度栏 / 队列表 / 日志，不弹模态框。"""
        _, snapshot = self._unpack(payload)
        if snapshot is None:
            return
        statuses = [str(it.get("status") or "") for it in snapshot]
        ok = sum(1 for s in statuses if s == "完成")
        fail = sum(1 for s in statuses if s.startswith("失败"))
        skip = sum(1 for s in statuses if s.startswith("跳过"))
        cancel = sum(1 for s in statuses if s == "已取消")
        self._cur_item_label = ""
        if ok and not (fail or skip or cancel):
            self.prog["value"] = 100
        self.log(f"批量下载结束：完成 {ok}，失败 {fail}，跳过 {skip}，取消 {cancel}",
                 level="ok" if not fail else "warn")
        self.lbl_prog.config(
            text=f"批量结束：完成 {ok}，失败 {fail}，跳过 {skip}，取消 {cancel}"
                 + ("　可点「重试未完成项」" if (fail or skip) else ""))

    def _on_dl_note(self, payload):
        """过程提示：自适应决策、断点续传等，写日志并显示在进度栏"""
        _, value = self._unpack(payload)
        if value is None:
            return
        self.lbl_prog.config(text=str(value))
        self.log(str(value), level="info")

    def _on_dl_retry(self, payload):
        """下载重试提示：写日志并更新进度文字"""
        _, value = self._unpack(payload)
        if value is None:
            return
        attempt, total, reason = value
        self.lbl_prog.config(text=f"重试 {attempt}/{total}：{reason}")
        self.log(f"[下载重试 {attempt}/{total}] {reason}", level="warn")

    def _on_progress(self, payload):
        _, value = self._unpack(payload)
        if value is None:
            return
        if len(value) == 4:
            done, total, speed, session = value
            if session != self._dl_session:
                return
        else:
            done, total, speed = value
        if total:
            self.prog["value"] = done * 100 / total
            text = (f"{done / 1048576:.1f} / {total / 1048576:.1f} MiB　"
                    f"{speed / 1048576:.2f} MiB/s")
        else:
            self.prog["value"] = 0
            text = f"{done / 1048576:.1f} MiB　{speed / 1048576:.2f} MiB/s"
        prefix = self._cur_item_label
        self.lbl_prog.config(text=f"{prefix}　{text}" if prefix else text)

    @staticmethod
    def _friendly_dl_error(exc) -> str:
        """把底层 OSError 翻译成更易懂的提示（如磁盘空间不足）"""
        text = str(exc)
        is_nospace = ((isinstance(exc, OSError) and exc.errno == errno.ENOSPC)
                      or "no space left" in text.lower()
                      or "磁盘空间不足" in text)
        if is_nospace:
            return ("磁盘空间不足，无法写入下载文件。\n"
                    "请清理磁盘或改到空间充足的目录后重试。\n\n"
                    f"（原始错误）{text}")
        return text

    def _on_dl_done(self, payload):
        state, value = payload
        if state == "err":
            if str(value) == "已取消":
                self.lbl_prog.config(text="已取消")
                self.log("下载已取消", level="warn")
            else:
                self.lbl_prog.config(text="下载失败")
                msg = self._friendly_dl_error(value)
                first = msg.splitlines()[0]
                self.log(f"下载失败：{first}", level="err")
                for line in msg.splitlines()[1:]:
                    if line.strip():
                        self.log("    " + line, level="warn")
                messagebox.showerror("下载失败", msg)
            return
        self.prog["value"] = 100
        self.lbl_prog.config(text=f"完成：{value}")
        self.log(f"下载完成：{value}", level="ok")

    def cancel_download(self):
        if self._queue_wait_job is not None:
            try:
                self.after_cancel(self._queue_wait_job)
            except (tk.TclError, ValueError):
                pass
            self._queue_wait_job = None
            self._cancel_dl = True
            for it in self._dl_queue:
                if str(it.get("status") or "") in ("排队中", "待重试"):
                    it["status"] = "已取消"
            self._render_queue(self._dl_queue)
            self.lbl_prog.config(text="已取消排队")
            self.log("已取消批量队列（尚未开始下载）", level="warn")
            return
        if self._dl_busy():
            self._cancel_dl = True
            self.log("正在取消…", level="warn")
        else:
            self.lbl_prog.config(text="当前没有进行中的下载")
