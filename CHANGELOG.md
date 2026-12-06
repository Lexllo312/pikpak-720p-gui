# 更新日志（Changelog）

本文件记录项目的主要功能变更、缺陷修复与工程化改进，遵循语义化版本号（`主.次.修订`）。

## [2.0.0] - 2026-12-06

### 架构升级与新增
- **PySide6 (Qt6) 现代桌面 UI**：全面替换旧版 Tkinter 界面（移除 `ui.py` / `ui_tabs.py` / `ui_download.py` / `ui_theme.py` / `dpi.py`），原生支持高 DPI 缩放、现代亮色卡片 QSS 主题、守护线程 + Qt 信号槽异步通信（彻底消除轮询队列与 `Tcl_AsyncDelete` 隐患，字节进度信号防 >2 GiB 32 位溢出，关窗无锁瞬时退出不卡死）。
- **下载引擎外置化与统一调度（`pikpak/engines.py`）**：
  - 按 `配置路径 > 环境变量（PIKPAK_ARIA2C / PIKPAK_FFMPEG） > ./bin/ > PATH` 自动探测外部引擎与版本；
  - 直链优先调用本机 **`aria2c`**（原生多线程分段、`.aria2` 断点续传，并发上限封顶 4 线程防 CDN 503；SOCKS5 代理自动让位于 `httpx` 流式引擎）；
  - HLS / `.m3u8` 流原生调用本机 **`ffmpeg`** 实现一键内置下载（含 AES-128 解密合并、`-progress pipe:1` 进度解析与 `.part.mp4` 原子落地）；
  - 未装 `aria2c` 时直链自动降级为基于 `httpx.stream` 的 **`FallbackStreamEngine`**（保留 `.part.src` 来源校验、HTTP 416 自动重下与原子落地）；
  - 精简 `pikpak/download.py`，砍掉 ~800 行手写多线程分段/自适应测速/IP 固定代码，保留防注入命令生成与 HLS 识别。
- **无 UI 批量队列状态机（`pikpak/queue_manager.py`）**：抽离纯 Python 批量调度器，完整保留全局单下载位、会话号防进度串位、同名 `(2)` 去重、`usage=CACHE` 减半请求以及第 2 轮 `401/403/404/410` 过期链接自动刷新。
- **基础设施标准化**：
  - 引入 `pyproject.toml` 统一管理依赖与 `pytest` / `pytest-qt` 配置；
  - HTTP 客户端迁移至 `httpx[socks]` + `tenacity` 声明式指数退避重试，原生支持 HTTP / HTTPS / SOCKS5 代理；
  - 凭据持久化迁移至 `keyring`（`pikpak/credentials.py`），自动兼容迁移 v1.0 DPAPI/明文 Token 文件并清理残留，任何后端异常（含 Windows `pywintypes.error`）均安全降级；
  - 运行日志改用标准库 `logging.handlers.RotatingFileHandler` + `SecretRedactingFilter` 脱敏过滤器。
- **设置页引擎面板与全平台 CI**：设置页新增 `aria2c` / `ffmpeg` 实时状态、版本号与自定义路径配置；GitHub Actions CI 在 Ubuntu (`QT_QPA_PLATFORM=offscreen`) 与 Windows 上运行全量 `pytest`（含 `pytest-qt` UI 测试）；`run.bat` 优先使用 `.venv`（移除重复的中文批处理入口）。

## [1.0.0]

- 初始完整可用版本：零第三方依赖纯 Python Tkinter 客户端，支持多平台 Token 自动探测刷新、DPAPI 加密存储、文件浏览与多选批量排队、4 种外部工具命令生成、多线程分段断点续传内置下载器、脱敏日志、批量清晰度选择与 HLS 识别保护。
