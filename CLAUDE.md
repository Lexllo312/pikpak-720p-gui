# 项目规则：pikpak-720p-gui

## 技术栈与硬约束
- **Python 3.10+ 纯标准库**（`tkinter`/`ttk`、`urllib`、`http.client`、`ssl`、`ctypes`、`unittest`）
- **禁止引入任何第三方 `pip` 依赖**；若确需新增外部依赖，必须先询问用户并更新技术说明
- **核心定位**：提取 PikPak 转码版直链（省体积），支持单文件/批量下载与外部工具命令生成

## 常用验证命令
- 快速自检（无窗口）：`python main.py --selftest`
- 纯逻辑单测（毫秒级）：`python tests/test_core.py`
- 协议与下载器测试：`python tests/test_platform.py`
- 界面与批量队列测试：`python tests/test_ui.py`
- 全量测试：`python -m unittest discover -s tests -v`

## 模块边界（变更模块职责时务必同步更新本表与 README.md）
| 文件 | 职责 | 边界约定 |
|---|---|---|
| `main.py` | CLI 入口（`--selftest`/`--proxy`）、UTF-8 标准流、DPI 初始化 | 启动 Tk 前必须调用 `enable_dpi_awareness()` |
| `pikpak/constants.py` | API 主机、三端凭据、captcha 盐表 | 凭据与盐表须与上游（Alist/PikPak）核对一致；Web 端**严禁**携带 `client_secret` |
| `pikpak/signing.py` | captcha MD5 链签名、`device_sign`、Android UA | 纯函数，不发网络请求 |
| `pikpak/media.py` | `medias` 解析、清晰度归一化与选档 | 纯函数；请求具体高度（如 `720`）时**绝不静默返回原始档** |
| `pikpak/config.py` | 本地配置读写（CLI > 环境变量 > 文件 > 默认） | 原子写入（`.tmp` + `os.replace`），`load_config()` 入口复位 `load_error` |
| `pikpak/logging_util.py` | 持久化脱敏运行日志（`~/.pikpak/app.log`） | 自动打码 token/Bearer，按体积轮转，I/O 失败静默兜底不崩 UI |
| `pikpak/client.py` | PikPak HTTP 客户端、多平台刷新与 DPAPI 加密持久化 | `with_captcha`/`refresh`/`set_proxy`/`clear_auth` 持 `_lock`；取档位用 `usage=CACHE` |
| `pikpak/download.py` | 外部命令生成、HLS 识别、内置分段续传下载器 | 不可信 URL/文件名必须净化防注入；直连 IP 轮换保持真域名 TLS SNI；代理不重复跑 IP |
| `pikpak/ui_theme.py` | 样式常量与控件工厂 | 无业务逻辑 |
| `pikpak/ui_tabs.py` | 6 个标签页的纯布局装配 | 仅装配控件与空状态容器，不放网络/状态机逻辑 |
| `pikpak/ui_download.py` | `DownloadMixin`：单文件下载、HLS 拦截、批量队列与重试 | 全局单下载位 + `_dl_session` 过滤过期进度；批量取链仅调用 `usage=CACHE` |
| `pikpak/ui.py` | `MainWindow` 壳、`_queue` 后台框架、认证、目录栈与设置 | 所有 UI 读写仅在主线程；Tab 切换传 Frame 引用（禁写死数字索引） |

## 红线与规范
- **严禁提交敏感文件**：`.pikpak_token.json`、`.pikpak_config.json`、`.env`、`*.log` 不可入 Git；日志与报错输出不得回显 `access_token`/`refresh_token`
- **保留测试改桩兼容**：`pikpak.ui` 保留 `Downloader` 与 `_legacy_token_path` 导出，避免破坏 `tests/test_ui.py`
- **提交前必须验证**：完成独立功能或修复并跑通测试后，提交清晰的中文 commit message（`feat:` / `fix:` / `refactor:` / `docs:` / `chore:`）
- **跨平台卫生**：除 `.bat` 外一律使用 LF 换行符；代码内路径使用 `os.path` 或 `/`
