# PikPak 720p 下载器（Tkinter 图形界面）

从 PikPak 网盘取**转码版直链**（默认「有链接的最高清晰度」，通常是 720p），
体积远小于原始文件。纯 Python 标准库实现，**零第三方依赖**。

---

## 快速开始

```bat
run.bat           :: 或 运行.bat / python main.py
```

1. 打开「**登录指南**」页，按步骤完成首次登录（推荐导入 refresh_token，绕过验证码）
2. 「文件浏览」页加载目录，选中视频
3. 「下载」页取链接后用内置下载，或复制 IDM / Gopeed / aria2c / ffmpeg 命令
4. 多个视频：文件浏览页 `Ctrl` / `Shift` 多选 → 「批量下载选中…」→ 选保存目录

---

## 界面一览

| 页 | 功能 |
|---|---|
| **连接** | 代理设置（建议使用代理，推荐亚洲节点）、连通测试、导入 Token / 账号密码登录、日志 |
| **文件浏览** | 目录导航、文件列表、**多选 + 批量下载** |
| **清晰度** | 全部档位：清晰度 / 高度 / 是否原始 / 是否有链接 / 过期时间 |
| **下载** | 选档取链接、四种外部工具命令、内置下载（进度 / 取消 / 续传 / 自适应线程）、**下载队列**、「重试未完成项」 |
| **设置** | 配置与 Token 路径、保存默认代理、清除 Token、关于 |
| **登录指南** | 首次登录的图文步骤（方式 A 导入 Token / 方式 B 账号密码） |

---

## 核心特性

- **选档精确**：按 `resolution_name` / `video.height` 匹配；请求 720p 绝不会拿到原始档；
  `best` = **有链接的最高档**（同高度平局优先转码版，更省空间）
- **批量排队**：顺序下载；单项失败自动重试一轮；无链接项跳过不中断整批；
  同名同档自动追加 `(2)`、`(3)` 后缀，互不覆盖
- **全局单下载位**：任何时刻只有一个下载在跑——并发会把 CDN 并发数推高被 503 限流，
  还会让进度条串位；队列遇到下载位被占用时显示「等待当前下载结束…」并自动排队
- **断点续传**：并行路径用 `.pikpak.resume.json`，单线程路径用 `.part.src` 归属标记；
  取消 / 失败保留进度；链接或大小不符自动丢弃重下（宁可重下，不出损坏文件）
- **完整性校验**：字节数校验通过后才原子落地；目标文件被占用时保留完整 `.part` 并给出指引
- **提示非打断**：成功 / 取消不弹模态框（进度栏 + 队列表 + 日志呈现）；仅失败诊断弹窗
- **其它**：高 DPI 适配、网络全后台线程界面不卡、Token 经 DPAPI 加密（Windows）

---

## 内置下载器机制

| 机制 | 说明 |
|---|---|
| 分段并发 | 界面可选 1 / 2 / 4 线程（默认 2）。实测 2 线程最优；8 线程更慢且频繁被 CDN 以 503 拒绝 |
| 自适应线程 | 先测单连接速度：≥ 3 MiB/s 保持低并发，否则升到设定值（上限 4）；探测可被取消打断 |
| 多通路重试 | 链路类错误指数退避重试；直连 / 代理双通路 + 多 IP 轮换（TLS 始终按真实域名校验证书） |
| 自动降级 | 不支持 Range 或并发失败 → 单线程顺序下载 |
| 续传判据 | 链接一致 + 总大小一致 + 分段划分一致；以磁盘实际大小为准，不轻信元数据 |
| 失败保留 | 开启续传时，失败 / 取消均保留 `.part` 与分段，重试接着下而非从零开始 |

---

## 外部下载工具命令

「下载」页的下拉框只影响生成的命令文本（需本机已安装对应工具）：

| 工具 | 生成内容 | 适用场景 |
|---|---|---|
| **IDM** | `IDMan.exe /d "链接" /p "目录" /f "文件名" /a` | Windows 图形界面多线程；报 403 时去「站点管理」补 Referer / UA |
| **Gopeed** | URL / Referer / User-Agent 三行字段 | 免费开源跨平台，新建任务时粘贴 |
| **aria2c** | 命令行（16 连接、可续传） | 服务器 / 脚本化批量下载 |
| **ffmpeg** | `-headers "Referer: …" -user_agent … -c copy` | **m3u8 + AES-128 加密分片的唯一正确选择**（其它工具只会得到碎片或"有画没声"） |

所有命令均自动注入 Referer 与 User-Agent——PikPak CDN 缺失这两个请求头会返回 403。

---

## 网络与代理

- 连接页提示：**建议使用代理，推荐亚洲节点**（Clash Verge 默认地址 `http://127.0.0.1:7897`）
- 下载默认**直连优先、代理后备**；勾选「走代理下载」则代理优先
- 直连受阻时程序自动重试并轮换通路；仍失败时弹窗附带诊断与可操作建议

---

## Token 与安全

- 保存于 `~/.pikpak/.pikpak_token.json`：Windows 经 **DPAPI** 加密（仅当前用户可解），
  其它系统为明文 + 0600 权限；目录 0700
- 旧版存于项目根目录的明文文件，首次启动自动加密迁移并删除；
  「设置 → 清除已保存的 Token」会连同旧残留一并清理
- refresh_token 是**一次性**的：导入**前**请关闭浏览器里已登录的 PikPak 页面与官方客户端，
  避免它们再次刷新把 token 抢走

---

## 配置、环境变量与日志

优先级：`命令行参数 > 环境变量 > .pikpak_config.json > 内置默认值`（配置模板见 `.pikpak_config.example.json`）。

| 环境变量 | 说明 |
|---|---|
| `PIKPAK_PROXY` | 启动代理（如 `http://127.0.0.1:7897`），覆盖配置文件 |
| `PIKPAK_TOKEN_FILE` | 自定义 Token 存储路径（默认 `~/.pikpak/.pikpak_token.json`） |
| `PIKPAK_LOG_FILE` | 自定义运行日志路径（默认 `~/.pikpak/app.log`，自动脱敏且超 1 MiB 轮转） |
| `PIKPAK_PY` | 指定启动脚本（`run.bat` / `运行.bat`）使用的 `python.exe` 路径 |

---

## 排错

| 现象 | 处理 |
|---|---|
| `invalid_grant / error_code 4126` | token 已被其它程序轮换：关闭浏览器页面 / 官方客户端 → 重新登录并复制**最新** refresh_token → 导入 |
| `captcha_invalid … result:review` | 密码登录需人工验证码 → 改用「导入 Token」 |
| `HTTP 403` | 缺 Referer / UA：使用程序生成的命令或内置下载 |
| 「档位共 0 个」 | 文件不是视频 / 仍在转码 / 需会员 / 分享资源未生成转码档 |
| 「档位存在但没有可用链接」 | 该档需会员或未转码：换档，或直接用 `best` |
| 下载报 ConnectionReset / SSL EOF | 域名被针对性阻断：换亚洲节点、Clash 切全局、或换网络环境 |
| 「目标文件被占用」 | 关闭占用程序后点「重试未完成项」（完整 `.part` 已保留，不会重下） |

---

## 测试

```bat
python -m unittest discover -s tests     :: 全部测试
python tests/test_ui.py                  :: 仅界面（含批量队列）
python main.py --selftest                :: 导入自检（不开窗口）
```

---

## 项目结构

```text
pikpak-720p-gui/
├── main.py                      程序入口（含 --selftest）
├── run.bat / 运行.bat           Windows 启动脚本（英文 / 中文入口）
├── CLAUDE.md                    AI 协作规则与模块边界说明
├── CHANGELOG.md                 版本更新日志
├── .pikpak_config.example.json  本地配置模板
├── .github/workflows/test.yml   GitHub Actions 自动测试流水线
├── scripts/pre_commit_check.py  本地 Git pre-commit 快速门禁
├── pikpak/
│   ├── constants.py             API 主机 / 平台凭据 / 签名盐表
│   ├── signing.py               captcha 签名与设备标识（纯函数）
│   ├── media.py                 medias 解析与选档（纯函数）
│   ├── client.py                HTTP 客户端（登录 / 刷新 / 列目录 / 详情、DPAPI 落盘）
│   ├── config.py                本地配置读写
│   ├── logging_util.py          脱敏持久化运行日志（按体积轮转）
│   ├── download.py              命令生成 + HLS 识别 + 内置分段续传下载器
│   ├── dpi.py                   Windows 高 DPI 感知
│   ├── ui_theme.py              样式常量与控件工厂
│   ├── ui_tabs.py               6 个标签页的布局与空状态装配
│   ├── ui_download.py           下载与批量队列控制器（HLS 拦截 / 过期链接自动刷新）
│   └── ui.py                    主窗口壳、后台队列、忙碌态与目录导航栈
└── tests/                       test_core / test_ui / test_platform
```

---

## 环境要求

- **Python 3.10+**（实测 3.14）
- **tkinter**（Python 官方安装包自带；Linux 需 `apt install python3-tk`）
- 无需 pip 安装任何包
