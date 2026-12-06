# 更新日志（Changelog）

本文件记录项目的主要功能变更、缺陷修复与工程化改进，遵循语义化版本号（`主.次.修订`）。

## [Unreleased]

### 新增
- **批量下载清晰度选择**：在「文件浏览」页「批量下载选中…」旁新增清晰度下拉框（默认 `best`，支持 `720 / 1080p / 480 / origin`），并随队列项持久化供重试复用。
- **HLS / m3u8 识别与保护**：新增 `is_hls_url()`；单文件取链命中 `.m3u8` 自动切换 `ffmpeg` 命令并拦截内置下载，批量模式优先选择非 HLS 直链，仅含 m3u8 时跳过并提示原因。
- **UX 反馈增强**：后台任务执行期间自动禁用异步触发按钮防重复点击；为「文件浏览 / 清晰度 / 下载队列」三处列表补齐空状态引导提示（含未登录一键跳转连接页按钮）。
- **脱敏持久化运行日志**：新增 `pikpak/logging_util.py`，运行日志按体积自动轮转并脱敏落盘至 `~/.pikpak/app.log`（支持 `PIKPAK_LOG_FILE` 覆盖），在「设置」页展示路径。
- **工程化与协作基础设施**：新增 `CLAUDE.md` 项目规则、`.gitattributes`（统一 LF）、`.pikpak_config.example.json` 配置模板、`run.bat` 英文入口、`LICENSE`、`.github/workflows/test.yml` CI 流水线及本地 `pre-commit` 校验脚本 `scripts/pre_commit_check.py`。

### 修复与优化
- **自适应线程续传复用**：新增 `ResumeState.saved_threads()`，修复 `auto_threads` 降级后重启下载丢弃已下分段的问题；修正 `_pick_threads` 探测日志文案。
- **消除代理通路无效多 IP 重复重试**：`Downloader.run()` 拆分为 `legs`，仅直连路由解析并轮换 IPv4，代理路由只按域名尝试一次。
- **批量自动第 2 轮刷新过期直链**：第 1 轮遇到 `401/403/404/410` 等疑似过期错误时自动第 2 轮重取链接，普通网络抖动仍保留原链接以支持断点续传。
- **批量取链请求数减半**：`_fetch_best_link()` 改为直接调用 `file_info(usage="CACHE")`，去掉无用的 `FETCH` 请求。
- **返回上级目录 O(1) 化**：引入 `_dir_stack` 目录导航栈，常规返回上级无需从根目录逐级 `resolve_path`。
- **URL 防注入补全**：`_URL_UNSAFE` 补全对 `$`、`` ` ``、`\` 的百分号编码。
- **UI 架构拆分与一致性**：将 `pikpak/ui.py` 拆分为 `ui.py`、`ui_tabs.py`、`ui_download.py`，消除 Tab 硬编码数字索引，统一从 `pikpak.__version__` 读取版本号；`PikPakClient.set_proxy()` / `clear_auth()` 持锁保护；`load_config()` 入口复位 `load_error`。

## [1.0.0]

- 初始完整可用版本：零第三方依赖纯 Python Tkinter 客户端，支持多平台 Token 自动探测刷新、DPAPI 加密存储、文件浏览与多选批量排队、4 种外部工具命令生成、多线程分段断点续传内置下载器。
