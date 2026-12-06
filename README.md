# PikPak 720p 下载器 v2.0（PySide6 图形界面）

从 PikPak 网盘精准提取**转码版直链**（默认「有链接的最高清晰度」，通常是 720p），体积远小于原始文件。
v2.0 全面升级为 **PySide6 (Qt6) 现代桌面客户端** + **`aria2c` / `ffmpeg` 外置下载引擎** + **`httpx` / `tenacity` / `keyring`** 标准化基础设施（v1.0 纯标准库版本保留在初始提交中可随时回溯）。

---

## 快速开始

### 1. 安装依赖（推荐使用 `uv` 或 `pip` 创建 `.venv`）

```powershell
# 方式一：使用 uv（推荐，更快）
uv venv .venv --python 3.13
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"

# 方式二：使用标准 venv + pip
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. 启动程序

```bat
run.bat           :: 或 运行.bat（自动优先使用 .venv\Scripts\python.exe）
:: 或手动：
.venv\Scripts\python.exe main.py
```

### 3. 基本使用流程

1. 打开「**登录指南**」页，按步骤完成首次登录（推荐导入 `refresh_token`，绕过验证码）
2. 在「**文件浏览**」页加载目录，选中视频查看清晰度，或 `Ctrl` / `Shift` 多选后点「批量下载选中…」
3. 在「**下载**」页取链接后使用内置一键下载（直链自动调 `aria2c`，无则降级内置精简单流；m3u8/HLS 自动调 `ffmpeg`），或复制 IDM / Gopeed / aria2c / ffmpeg 命令
4. 在「**设置**」页查看 `aria2c` / `ffmpeg` 检测状态、版本号并可指定自定义可执行路径

---

## 界面一览

| 页 | 功能 |
|---|---|
| **连接** | HTTP / SOCKS5 代理设置、连通测试、导入 Token / 账号密码登录、脱敏实时日志 |
| **文件浏览** | O(1) 目录栈导航、文件列表、空状态引导、**多选 + 批量清晰度下载** |
| **清晰度** | 全部档位：清晰度 / 高度 / 是否原始 / 是否有链接 / 过期时间，双击可用档位直达下载页 |
| **下载** | 选档取链、引擎状态徽章、四种外部命令、内置下载（进度 / 取消 / 续传）、**下载队列**、「重试未完成项」 |
| **设置** | **引擎检测与路径配置面板**（`aria2c` / `ffmpeg`）、keyring 凭据状态、默认代理、日志路径、关于 |
| **登录指南** | 首次登录图文步骤（方式 A 导入 Token / 方式 B 账号密码）与外部引擎配置说明 |

---

## 下载引擎调度机制

程序按 `配置显式路径 > 环境变量（PIKPAK_ARIA2C / PIKPAK_FFMPEG） > ./bin/ > 系统 PATH` 自动探测本机引擎：

| 链接类型 | 引擎状态 | 实际行为 |
|---|---|---|
| **HLS / `.m3u8` 流** | 已检测到 `ffmpeg` | 自动走 **`FfmpegEngine`**（支持 AES-128 解密合并、`-progress pipe:1` 实时进度、先写 `.part.mp4` 再原子 `os.replace`） |
| **HLS / `.m3u8` 流** | 未安装 `ffmpeg` | 弹窗给出清晰安装指引，并自动切换命令区为 `ffmpeg` 命令供复制；批量模式优先选同文件直链，仅含 m3u8 则跳过 |
| **普通直链** | 已检测到 `aria2c` | 自动走 **`Aria2Engine`**（并发封顶 ≤4 线程防 CDN 503、原生 `.aria2` 断点续传、HTTP 代理支持；SOCKS5 代理时自动让位于内置 `httpx` 流式引擎） |
| **普通直链** | 未安装 `aria2c` | 自动降级 **`FallbackStreamEngine`**（`httpx.stream` 单连接 + `.part.src` 来源校验 + HTTP 416 自动重下 + 原子落地） |

> 可将便携版 `aria2c.exe` / `ffmpeg.exe` 直接放入项目根目录下的 `bin/` 文件夹（已加入 `.gitignore`），无需配置系统环境变量即可识别。

---

## 核心特性与业务铁律

- **选档防误下**：请求具体高度（如 `720`）时**绝不静默返回原始档**；`best` = 有链接的最高档（同高度平局优先转码版）
- **协议安全**：Web 端刷新绝不发送 `client_secret`；取转码档位必须使用 `usage=CACHE`；`list_files` 缺失 `files` 字段必须报错
- **批量队列状态机**：抽离为无 UI 依赖的 `pikpak/queue_manager.py`；全局单下载位防 503 限流；同名同档自动追加 `(2)` 后缀；批量第 2 轮遇 `401/403/404/410` 自动重取链接，链路抖动保留原链接断点续传
- **安全凭据与脱敏日志**：
  - 默认存入系统密钥环 **`keyring`**（Windows 凭据管理器 / macOS Keychain / Linux SecretService），首次运行自动迁移 v1.0 的 `~/.pikpak/.pikpak_token.json` 与根目录明文文件并清理旧残留
  - 运行日志基于标准库 `logging.handlers.RotatingFileHandler` + 脱敏 `SecretRedactingFilter` 落盘至 `~/.pikpak/app.log`

---

## 配置与环境变量

优先级：`命令行参数 > 环境变量 > .pikpak_config.json > 内置默认值`（配置模板见 `.pikpak_config.example.json`；外部引擎以配置显式路径为第一优先级）。

| 环境变量 | 说明 |
|---|---|
| `PIKPAK_PROXY` | 启动代理（如 `http://127.0.0.1:7897` 或 `socks5://127.0.0.1:7897`） |
| `PIKPAK_TOKEN_FILE` | 自定义凭据文件路径（不触碰系统 keyring） |
| `PIKPAK_LOG_FILE` | 自定义运行日志路径（默认 `~/.pikpak/app.log`） |
| `PIKPAK_ARIA2C` / `PIKPAK_FFMPEG` | 指定外部下载引擎可执行路径 |
| `PIKPAK_PY` | 指定启动脚本（`run.bat` / `运行.bat`）使用的 Python 解释器路径 |

---

## 测试

```powershell
.venv\Scripts\python.exe main.py --selftest      # 导入、签名与引擎探测自检
$env:QT_QPA_PLATFORM="offscreen"
.venv\Scripts\python.exe -m pytest               # 全量单测（含 pytest-qt 界面测试）
```

---

## 项目结构

```text
pikpak-720p-gui/
├── pyproject.toml               依赖、打包与 pytest 配置
├── main.py                      程序入口（--selftest / --proxy / 启动 PySide6）
├── run.bat / 运行.bat           Windows 启动脚本（优先使用 .venv）
├── bin/                         （可选）放置便携版 aria2c.exe / ffmpeg.exe（不入 Git）
├── docs/v2-architecture.md      v2.0 架构重构技术方案
├── CLAUDE.md                    AI 协作规则与模块边界说明
├── CHANGELOG.md                 版本更新日志
├── .pikpak_config.example.json  本地配置模板
├── .github/workflows/test.yml   GitHub Actions CI（Ubuntu offscreen + Windows）
├── scripts/pre_commit_check.py  本地 Git pre-commit 门禁
├── pikpak/
│   ├── constants.py             API 主机 / 三端凭据 / 签名盐表
│   ├── signing.py               captcha 签名与设备标识（纯函数）
│   ├── media.py                 medias 解析与选档（纯函数）
│   ├── config.py                本地配置读写（代理 / token / 引擎路径与策略）
│   ├── credentials.py           keyring 跨平台凭据管理 + v1.0 自动迁移
│   ├── logging_util.py          RotatingFileHandler + SecretRedactingFilter 脱敏日志
│   ├── client.py                httpx.Client + tenacity 协议客户端
│   ├── engines.py               引擎探测 + Aria2 / Ffmpeg / FallbackStream / Dispatcher
│   ├── download.py              防注入命令生成 + HLS 识别 + 兼容 Downloader 包装
│   ├── queue_manager.py         无 UI 纯逻辑批量队列调度器
│   └── qt_ui/                   PySide6 现代桌面界面（主窗、信号槽 Worker、6 个业务页）
└── tests/
    ├── test_core.py             签名、选档、日志脱敏、过期链接识别
    ├── test_client.py           三端探测、CACHE/FETCH、httpx/tenacity、keyring 迁移
    ├── test_engines.py          引擎探测、aria2c/ffmpeg 命令与进度解析、单流断点续传
    ├── test_queue.py            不依赖 Qt 的批量队列全场景纯单测
    └── test_qt_ui.py            pytest-qt 界面冒烟、忙碌禁用态、空状态与引擎面板测试
```
