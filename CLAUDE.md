# 项目规则：pikpak-720p-gui (v2.0)

## 技术栈与架构约定
- **Python 3.10+**，依赖通过 `pyproject.toml` 规范管理：
  - `PySide6>=6.7`（Qt6 现代桌面 UI，原生高 DPI、信号槽、`QThreadPool`）
  - `httpx[socks]>=0.27`（HTTP/HTTPS/SOCKS5 客户端与连接池）
  - `tenacity>=9.0`（声明式指数退避重试）
  - `keyring>=25.0`（跨平台系统密钥环安全存储 + 自动迁移 v1.0 Token 文件）
  - 开发测试：`pytest>=8.0`、`pytest-qt>=4.4`
- **外部引擎（可选）**：本机 `aria2c`（直链多线程分段续传）与 `ffmpeg`（HLS/m3u8 一键解密合并），按 `配置路径 > 环境变量 > ./bin/ > PATH` 自动探测；未装 `aria2c` 时直链自动降级至 `FallbackStreamEngine`（`httpx.stream`）。
- **核心定位**：提取 PikPak 转码版直链（省体积），支持单文件/批量队列下载、内置引擎调度与外部工具命令生成。

## 常用验证命令
- 快速自检（无窗口）：`python main.py --selftest`
- 核心领域纯单测（毫秒级）：`pytest tests/test_core.py`
- 客户端与凭据迁移测试：`pytest tests/test_client.py`
- 引擎与纯逻辑队列测试：`pytest tests/test_engines.py tests/test_queue.py`
- PySide6 界面测试（支持无头）：`QT_QPA_PLATFORM=offscreen pytest tests/test_qt_ui.py`
- 全量测试：`QT_QPA_PLATFORM=offscreen pytest`

## 模块边界（变更模块职责时务必同步更新本表与 README.md）
| 文件 | 职责 | 边界约定 |
|---|---|---|
| `pyproject.toml` | 运行/开发依赖与 pytest 配置 | 单一依赖事实来源 |
| `main.py` | CLI 入口（`--selftest`/`--proxy`）、UTF-8 标准流、启动 PySide6 | 不在 `--selftest` 中初始化 `QApplication` |
| `pikpak/constants.py` | API 主机、三端凭据、captcha 盐表 | 凭据与盐表须与上游（Alist/PikPak）核对一致；Web 端**严禁**携带 `client_secret` |
| `pikpak/signing.py` | captcha MD5 链签名、`device_sign`、Android UA | 纯函数，不发网络请求 |
| `pikpak/media.py` | `medias` 解析、清晰度归一化与选档 | 纯函数；请求具体高度（如 `720`）时**绝不静默返回原始档** |
| `pikpak/config.py` | 本地配置读写（含 `aria2c_path`/`ffmpeg_path`/`engine`） | 原子写入（`.tmp` + `os.replace`），`load_config()` 入口复位 `load_error` |
| `pikpak/credentials.py` | `keyring` 跨平台凭据存取 + v1.0 DPAPI/明文迁移 | 默认路径优先 `keyring`；非 `KeyringError`（如 `pywintypes.error`）也安全降级不崩 UI |
| `pikpak/logging_util.py` | 脱敏持久化运行日志（`~/.pikpak/app.log`） | 基于标准库 `RotatingFileHandler` + `SecretRedactingFilter`，I/O 异常静默兜底 |
| `pikpak/client.py` | PikPak HTTP 客户端（`httpx.Client` + `tenacity`） | `trust_env=False`；`with_captcha`/`refresh`/`set_proxy`/`clear_auth` 持 `_lock`；取档位默认 `usage=CACHE`；`list_files` 缺 `files` 字段必须报错 |
| `pikpak/engines.py` | 引擎探测、`Aria2Engine`/`FfmpegEngine`/`FallbackStreamEngine`/`DownloadDispatcher` | `aria2c` 并发封顶 ≤4 防 CDN 503；SOCKS5 代理自动让位于 `FallbackStreamEngine`；`ffmpeg` 先写 `.part.mp4` 再原子 `os.replace` |
| `pikpak/download.py` | 防注入命令生成、`guess_out_name`、`is_hls_url` 与兼容 `Downloader` 包装 | 不可信 URL / `resolution_name` 必须净化防注入与 Windows 保留名过滤 |
| `pikpak/queue_manager.py` | 纯逻辑批量队列调度器与全局单下载位 | 零 UI 依赖；仅调用 `file_info(usage="CACHE")`；第 2 轮遇 `401/403/404/410` 自动重取链，链路抖动保留原链续传 |
| `pikpak/qt_ui/` | PySide6 桌面界面层（`main_window`、`workers`、`widgets`、`theme`、`tabs/*`） | 异步字节数信号使用 `object` 防 >2GiB 32 位溢出；守护线程 + `QueuedConnection` 信号，`closeEvent` 无锁快速退出不触发未响应 |

## 红线与规范
- **严禁提交敏感文件**：`.pikpak_token.json`、`.pikpak_config.json`、`.env`、`*.log`、`bin/` 不可入 Git；日志与报错输出不得回显 `access_token`/`refresh_token`
- **提交前必须验证**：完成独立功能或修复并跑通测试后，提交清晰的中文 commit message（`feat:` / `fix:` / `refactor:` / `docs:` / `chore:`）
- **跨平台卫生**：除 `.bat` 外一律使用 LF 换行符；代码内路径使用 `os.path` 或 `/`
