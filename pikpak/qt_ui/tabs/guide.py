# -*- coding: utf-8 -*-
"""6. 登录指南页（现代排版只读文档 + 可点击外链）。"""

from PySide6.QtWidgets import QTextBrowser, QVBoxLayout, QWidget

_GUIDE_HTML = """
<div style="font-family: 'Microsoft YaHei UI', 'PingFang SC', 'Segoe UI', sans-serif;
            color: #1F2937; line-height: 1.75; padding: 14px 20px;">
  <h2 style="margin: 0 0 10px 0; color: #0F172A; border-bottom: 1px solid #E2E8F0; padding-bottom: 8px;">
    第一次使用：登录（只需一次）
  </h2>
  <p>打开 <b>「连接」</b> 页，有两种登录方式。</p>

  <h3 style="color: #1D4ED8; margin-top: 18px;">方式 A：导入 Token（推荐，绕过验证码）</h3>
  <ol style="padding-left: 22px;">
    <li>浏览器登录 <a href="https://mypikpak.com" style="color: #2563EB;">mypikpak.com</a></li>
    <li>按 F12 → Application（应用）</li>
    <li>左侧 Local Storage → 点开 https://mypikpak.com</li>
    <li>找到 credentials 这一项，在里面搜 refresh_token，复制它的值</li>
    <li>回到程序，粘贴到「方式 A」的输入框 → 点 <b>「导入并登录」</b></li>
  </ol>
  <p>成功后会提示 Token 导入成功，user_id=... 。</p>
  <p style="color: #64748B;">
    <b>注意：</b>导入前请关闭浏览器里已登录的 PikPak 页面和 PikPak 官方客户端，避免它们再次刷新把 token 抢走。
  </p>

  <h3 style="color: #1D4ED8; margin-top: 18px;">方式 B：账号密码登录</h3>
  <p>在「方式 B」填账号（邮箱/手机号）和密码 → 点「登录」。</p>
  <p style="color: #64748B;">
    PikPak 目前对密码登录常要求 <b>人工验证码</b>，本程序没有验证码界面；
    遇到报错 captcha_invalid ... result:review 就改用 <b>方式 A</b>。
  </p>

  <h3 style="color: #1D4ED8; margin-top: 18px;">可选：安装外部下载引擎（aria2c / ffmpeg）</h3>
  <p style="color: #64748B;">
    未安装时直链仍可使用内置单流引擎下载；如需多线程加速或一键内置下载 m3u8/HLS 视频，
    可将 aria2c / ffmpeg 加入系统 PATH、放到项目
    <span style="background:#F1F5F9; padding:1px 6px; border-radius:4px;
                 font-family: Consolas, monospace; color:#0F172A;">bin/</span>
    目录，或在 <b>「设置」</b> 页手动指定路径。
  </p>
</div>
"""


def build_guide_tab(app) -> QWidget:
    tab = QWidget()
    root = QVBoxLayout(tab)
    root.setContentsMargins(16, 14, 16, 14)

    app.txt_guide = QTextBrowser()
    app.txt_guide.setOpenExternalLinks(True)
    app.txt_guide.setReadOnly(True)
    app.txt_guide.setHtml(_GUIDE_HTML)
    root.addWidget(app.txt_guide, 1)

    return tab
