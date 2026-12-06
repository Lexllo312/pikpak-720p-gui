# PikPak 720p 下载器 v2.0 升级技术方案（方案一：全面升级版）

> 本文档为 v2.0 架构重构的单一事实来源。按「自底向上、分阶段小步提交」推进；每完成一个阶段跑通测试并 `git commit`，全程在 `feat/v2-pyside6` 分支开发，确保 `main` 上的 v1.0 纯标准库版本随时可用、可回滚。

---

## 1. 升级目标与范围边界

### In-Scope（v2.0 要做）
1. **下载引擎外置化 + 精简兜底**：
   - 直链优先调用本机 **`aria2c`**（原生多线程分段、断点续传、稳定重试、代理支持），砍掉 ~700 行手写分段/测速/IP 固定代码；
   - HLS / `.m3u8` 流原生调用本机 **`ffmpeg`** 实现**一键内置下载**（含 AES-128 解密合并）；
   - 未安装 `aria2c` 时，直链自动降级到基于 `httpx.stream` 的**精简单流兜底引擎**（~100 行，保留 `.part.src` 归属校验与原子落地），保证开箱仍可用。
2. **Python 基础设施去自研**：
   - 使用 **`pyproject.toml`** 规范依赖管理与测试配置；
   - HTTP 客户端迁移至 **`httpx`（含 SOCKS 代理支持）+ `tenacity`**（声明式指数退避重试）；
   - 凭据持久化迁移至 **`keyring`**（Windows 凭据管理器 / macOS Keychain / Linux SecretService），并自动兼容迁移 v1.0 的 DPAPI / 明文 Token 文件；
   - 日志轮转改用 Python 标准库 **`logging.handlers.RotatingFileHandler`** + 脱敏 `Filter`。
3. **现代桌面 UI（PySide6 替换 Tkinter）**：
   - 使用 **PySide6 (Qt6)** 重建 6 个核心页面，天然支持高 DPI 缩放、现代控件外观、`QThreadPool` + 信号槽线程安全通信（彻底根除 `Tcl_AsyncDelete` 与轮询队列）；
   - 将批量下载队列抽离为**不依赖 UI 的纯 Python 状态机**（`pikpak/queue_manager.py`），使核心调度可毫秒级单测；
   - 设置页新增引擎检测面板（实时展示 `aria2c` / `ffmpeg` 检测状态、版本号与自定义可执行路径配置）。

### Out-of-Scope（v2.0 不做）
- 不做账号密码人工验证码破解/内置浏览器登录（仍以「导入 `refresh_token`」为主）；
- 不引入关系型数据库（配置与队列仍为轻量本地状态）；
- 不做 Web 服务端 / 远程部署（专注本地桌面客户端体验）。

---

## 2. 技术栈与依赖清单（`pyproject.toml`）

| 分类 | 包 / 工具 | 职责 |
|---|---|---|
| 运行依赖 | `PySide6>=6.7` | 跨平台现代桌面 GUI（原生高 DPI、信号槽、TreeView/ProgressBar） |
| 运行依赖 | `httpx[socks]>=0.27` | 现代 HTTP 客户端（连接池、HTTP/2、HTTP/SOCKS5 代理） |
| 运行依赖 | `tenacity>=9.0` | 声明式网络重试与指数退避 |
| 运行依赖 | `keyring>=25.0` | 跨平台系统级密钥安全存储 |
| 开发依赖 | `pytest>=8.0`, `pytest-qt>=4.4` | 单元测试与 Qt 界面自动化测试 |
| 外部引擎（可选） | `aria2c`, `ffmpeg` | 自动按 `配置路径 > 环境变量 > ./bin/ > PATH` 探测 |

---

## 3. 目标模块架构与职责划分

保持 `pikpak/` 包名不变，**零改动复用**经过验证的核心领域纯函数模块：

```text
pikpak-720p-gui/
├── pyproject.toml               依赖、工具与 pytest 配置
├── main.py                      入口（保留 --selftest / --proxy，启动 PySide6 主窗）
├── run.bat / 运行.bat           自动优先使用 .venv\Scripts\python.exe 启动
├── bin/                         （可选）放置便携版 aria2c.exe / ffmpeg.exe（不入 Git）
├── docs/
│   └── v2-architecture.md       本技术方案文档
├── pikpak/
│   ├── constants.py             [复用] API 主机、三端凭据、captcha 盐表
│   ├── signing.py               [复用] captcha MD5 链签名、device_sign、Android UA
│   ├── media.py                 [复用] medias 解析与 720p 精准防误下选档算法
│   ├── config.py                [扩展] 新增 aria2c_path / ffmpeg_path / engine 配置项
│   ├── credentials.py           [新增] keyring 跨平台存取 + v1.0 DPAPI/明文自动迁移
│   ├── logging_util.py          [精简] 标准库 RotatingFileHandler + 脱敏 Filter
│   ├── client.py                [升级] httpx.Client + tenacity，保留全部业务语义与锁保护
│   ├── engines.py               [新增] 引擎探测 + Aria2Engine / FfmpegEngine / FallbackStreamEngine / Dispatcher
│   ├── download.py              [精简] 保留 build_commands / guess_out_name / is_hls_url 与兼容包装
│   ├── queue_manager.py         [新增] 纯逻辑批量队列调度器（去重、单下载位、第 2 轮过期链刷新）
│   └── qt_ui/                   [新增] PySide6 界面层
│       ├── main_window.py       主窗口壳、导航、状态栏、退出安全收尾
│       ├── workers.py           QRunnable + Signal 异步任务封装
│       ├── widgets.py           空状态组件、统一表格/提示条控件
│       └── tabs/                conn / files / quality / download / settings / guide
└── tests/
    ├── test_core.py             签名、选档、日志脱敏、过期链接识别（毫秒级）
    ├── test_client.py           三端平台探测、CACHE/FETCH、keyring 迁移
    ├── test_engines.py          aria2c/ffmpeg 命令构造与进度解析、精简单流本地 HTTP 集成测试
    ├── test_queue.py            不依赖 Qt 的批量队列全场景纯单测
    └── test_qt_ui.py            pytest-qt 界面冒烟、按钮禁用、空状态与导航测试
```

---

## 4. 下载引擎核心契约设计（`pikpak/engines.py`）

所有下载引擎实现统一接口：

```python
class BaseEngine:
    def download(
        self,
        url: str,
        dest: str,
        *,
        referer: str,
        ua: str,
        proxy: str | None = None,
        threads: int = 2,
        resume: bool = True,
        on_progress=None,     # (done_bytes, total_bytes, speed_bps)
        on_note=None,         # (message: str)
        is_cancelled=None,    # () -> bool
    ) -> str: ...
```

### 调度规则（`DownloadDispatcher`）
1. **探测顺序**：`配置显式路径` → `环境变量（PIKPAK_ARIA2C / PIKPAK_FFMPEG）` → `项目 ./bin/` → `shutil.which(...)`。
2. **HLS / `.m3u8` 链接**：
   - 若已检测到 `ffmpeg` → 自动走 **`FfmpegEngine`**（`-headers "Referer: ...\r\n" -user_agent "..." -i <url> -c copy -progress pipe:1`，先写 `.part.mp4` 再原子 `os.replace`，取消时优雅终止子进程并清理残留）；
   - 若未装 `ffmpeg` → 弹窗给出清晰安装指引，并自动切换命令区为 `ffmpeg` 命令供复制。
3. **普通直链**：
   - 若已检测到 `aria2c` → 自动走 **`Aria2Engine`**（`--continue=true/false`、`-x`/`-s` 限 ≤4 线程防 PikPak CDN 503、`--referer`、`--user-agent`、`--all-proxy`、`--summary-interval=1`，实时解析进度并在取消时终止子进程保留 `.aria2` 断点）；
   - 若未装 `aria2c` → 自动降级至 **`FallbackStreamEngine`**（`httpx.stream` 精简单连接 + `.part.src` 来源归属校验 + 416 自动重下 + 原子落地），同时在日志与设置页提示「安装 aria2c 可获得多线程与更强断点续传」。

---

## 5. 自底向上 5 阶段实施路线

### Stage 0 · 分支与开发环境准备
- `git checkout -b feat/v2-pyside6`
- 创建 `pyproject.toml`，在本地建 `.venv` 并安装依赖；探测本机是否已装 `aria2c` / `ffmpeg`。
- **产出检查**：`python -c "import PySide6, httpx, tenacity, keyring"` 成功。

### Stage 1 · 基础设施与协议层升级
- `logging_util.py` 改用标准库 `RotatingFileHandler` + 脱敏 `Filter`；
- 新增 `credentials.py`（`keyring` 存储 + 读取迁移旧版 `~/.pikpak/.pikpak_token.json`）；
- `client.py` 底层切换至 `httpx.Client` + `tenacity` 重试，保持全部业务接口签名与安全红线不变；
- **验证 & 提交**：`python main.py --selftest` + `pytest tests/test_core.py tests/test_client.py` 全绿后 `git commit`。

### Stage 2 · 下载引擎与纯逻辑队列状态机
- 新增 `pikpak/engines.py`（`detect_engines`、`Aria2Engine`、`FfmpegEngine`、`FallbackStreamEngine`、`DownloadDispatcher`）；
- 精简 `pikpak/download.py`（砍掉 ~700 行手写多线程/自适应探测/IP 固定代码，保留防注入命令生成与 HLS 识别）；
- 新增 `pikpak/queue_manager.py`（抽离不依赖 UI 的批量队列状态机）；
- **验证 & 提交**：`pytest tests/test_engines.py tests/test_queue.py`（含本地 HTTP 断点续传与 mock subprocess 进度解析测试）全绿后 `git commit`。

### Stage 3 · PySide6 现代桌面 UI
- 实现 `pikpak/qt_ui/`（主窗口、信号槽 Worker、6 个业务页、空状态组件、异步操作按钮禁用态、引擎检测与路径配置面板）；
- 移除旧 `pikpak/ui.py` / `ui_tabs.py` / `ui_download.py` / `ui_theme.py` / `dpi.py`（Qt6 原生接管高 DPI）；
- **验证 & 提交**：`pytest tests/test_qt_ui.py`（`pytest-qt`）全绿 + 手工启动验证全流程后 `git commit`。

### Stage 4 · 交付收尾、CI 更新与合并发布
- 更新 `run.bat` / `运行.bat`（优先激活 `.venv` 运行）；
- 更新 `.github/workflows/test.yml`（安装依赖跑 `pytest`，Ubuntu 用 `QT_QPA_PLATFORM=offscreen` 连 Qt UI 测试一起跑！）；
- 同步更新 `CLAUDE.md`、`README.md`、`CHANGELOG.md`；
- 全量测试通过后合并 `feat/v2-pyside6` → `main`，推送 GitHub 并打 `v2.0.0` Tag。

---

## 6. 不可破坏的核心业务铁律（回归底线）

1. **选档防误下**：请求具体分辨率（如 `720`）时绝不静默返回原始档；同高度平局优先转码版。
2. **协议凭据红线**：Web 端刷新绝不发送 `client_secret`；取转码档位必须用 `usage=CACHE`；`list_files` 缺 `files` 字段必须报错不伪装空目录。
3. **凭据与命令安全**：Token 绝不明文入库或入日志；不可信 URL / `resolution_name` 经防注入编码与 Windows 保留名过滤。
4. **单下载位与过期刷新**：全局同一时刻仅运行一个下载任务；批量自动第 2 轮遇到 `401/403/404/410` 自动重取链接，链路抖动保留原链接续传。
