# -*- coding: utf-8 -*-
"""跨平台凭据持久化：优先 keyring，自动兼容迁移 v1.0 DPAPI/明文 Token 文件。

存储策略：
  1. 使用默认存储位置（未指定自定义 token_file）时：
     - 优先读写系统密钥环（Windows 凭据管理器 / macOS Keychain / Linux SecretService）；
     - 首次读取若 keyring 为空，自动检测并迁移 v1.0 的 `~/.pikpak/.pikpak_token.json`
       （支持 Windows DPAPI 加密格式）以及更早项目根目录的 `.pikpak_token.json` 明文文件，
       迁移成功后清理旧文件；
     - 若系统环境无可用 keyring 后端（如无桌面环境的 Linux CI），优雅降级至本地受限文件
       （Windows 下经 DPAPI 加密，类 Unix 下 chmod 0600）。
  2. 指定了自定义 `token_file` 路径（如 `PIKPAK_TOKEN_FILE` 或测试隔离路径）时：
     - 仅读写该显式文件路径，不触碰系统密钥环，避免污染宿主机真实凭据。
"""

import base64
import ctypes
import json
import os

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from .constants import TOKEN_FILE_NAME

KEYRING_SERVICE = "pikpak-720p-gui"
KEYRING_ACCOUNT = "default"


def default_token_path() -> str:
    """v1.0 token 文件默认路径：用户主目录 ~/.pikpak/ 下（与项目目录隔离）。"""
    return os.path.join(os.path.expanduser("~"), ".pikpak", TOKEN_FILE_NAME)


def legacy_token_path() -> str:
    """更早旧版路径：项目根目录下的明文 token 文件（仅用于迁移读取与清理）。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, TOKEN_FILE_NAME)


def _is_default_target(path: str | None) -> bool:
    if not path:
        return True
    return os.path.abspath(path) == os.path.abspath(default_token_path())


# ---------------- Windows DPAPI（用于兼容读取 v1.0 加密文件与无 keyring 兜底） ----------------
def _dpapi_call(func, data: bytes) -> bytes:
    """调用 CryptProtectData / CryptUnprotectData（仅 Windows）。"""
    import ctypes.wintypes

    class _BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    buf = ctypes.create_string_buffer(data)
    blob_in = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _BLOB()
    if not func(
        ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
    ):
        raise OSError("DPAPI 调用失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _dpapi_protect(data: bytes) -> bytes:
    """加密：仅当前 Windows 用户可解密。"""
    return _dpapi_call(ctypes.windll.crypt32.CryptProtectData, data)


def _dpapi_unprotect(data: bytes) -> bytes:
    """解密：仅当前 Windows 用户可解密。"""
    return _dpapi_call(ctypes.windll.crypt32.CryptUnprotectData, data)


# ---------------- 文件读写（兼容旧版与自定义路径） ----------------
def read_token_file(path: str) -> dict | None:
    """读取磁盘上的 token 文件；兼容 Windows DPAPI 加密格式与旧版明文格式。"""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(doc, dict):
        return None
    if doc.get("enc") == "dpapi":
        if os.name != "nt":
            return None
        try:
            raw = _dpapi_unprotect(base64.b64decode(doc.get("data") or ""))
            payload = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None
    return doc


def write_token_file(payload: dict, path: str) -> str:
    """安全写入 token 文件（Windows 用 DPAPI 加密，类 Unix 用 0o600 原子写入）。"""
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    if os.name == "nt":
        doc = {
            "v": 1,
            "enc": "dpapi",
            "data": base64.b64encode(_dpapi_protect(raw)).decode("ascii"),
        }
    else:
        doc = payload
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(directory, 0o700)
            except OSError:
                pass
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


# ---------------- keyring 读写封装 ----------------
def _keyring_get(
    service: str = KEYRING_SERVICE,
    account: str = KEYRING_ACCOUNT,
    kr=None,
) -> dict | None:
    backend = kr or keyring
    try:
        raw = backend.get_password(service, account)
    except Exception:  # noqa: BLE001 — Windows win32ctypes/pywintypes.error 不继承 OSError/KeyringError
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _keyring_set(
    payload: dict,
    service: str = KEYRING_SERVICE,
    account: str = KEYRING_ACCOUNT,
    kr=None,
) -> bool:
    backend = kr or keyring
    # 紧凑 JSON，避免超出 Windows Credential Manager 2560 字节凭据上限
    compact = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    try:
        backend.set_password(service, account, compact)
        return True
    except Exception:  # noqa: BLE001
        return False


def _keyring_delete(
    service: str = KEYRING_SERVICE,
    account: str = KEYRING_ACCOUNT,
    kr=None,
) -> bool:
    backend = kr or keyring
    try:
        backend.delete_password(service, account)
        return True
    except PasswordDeleteError:
        return False
    except Exception:  # noqa: BLE001
        return False


# ---------------- 统一对外 API ----------------
def save_credentials(
    payload: dict,
    path: str | None = None,
    *,
    kr=None,
    service: str = KEYRING_SERVICE,
    account: str = KEYRING_ACCOUNT,
) -> str:
    """保存凭据。

    默认目标优先写入 keyring（返回 "keyring:<service>"）；若系统 keyring 不可用，
    自动降级为受限文件落盘。显式自定义路径直接写文件，不触碰系统 keyring。
    """
    if _is_default_target(path):
        if _keyring_set(payload, service=service, account=account, kr=kr):
            return f"keyring:{service}"
        return write_token_file(payload, default_token_path())
    return write_token_file(payload, path)


def load_credentials(
    path: str | None = None,
    *,
    kr=None,
    service: str = KEYRING_SERVICE,
    account: str = KEYRING_ACCOUNT,
) -> dict | None:
    """读取凭据；默认目标优先从 keyring 读取，缺失时自动迁移 v1.0 旧文件。"""
    if not _is_default_target(path):
        return read_token_file(path)

    # 1. 首选系统 keyring
    payload = _keyring_get(service=service, account=account, kr=kr)
    if payload is not None:
        return payload

    # 2. 依次探测旧版文件：~/.pikpak/.pikpak_token.json → 项目根目录 .pikpak_token.json
    candidates = [default_token_path(), legacy_token_path()]
    migrated_from = None
    for cand in candidates:
        data = read_token_file(cand)
        if data is not None:
            payload = data
            migrated_from = cand
            break

    if payload is None:
        return None

    # 3. 尝试迁移到 keyring；迁移成功后删除旧文件残留（含根目明文文件）
    if _keyring_set(payload, service=service, account=account, kr=kr):
        for old_path in candidates:
            if old_path and os.path.exists(old_path):
                try:
                    os.remove(old_path)
                except OSError:
                    pass
    elif migrated_from and os.path.abspath(migrated_from) == os.path.abspath(legacy_token_path()):
        # keyring 不可用时，仍把旧根目录明文迁移到 ~/.pikpak/ 加密文件
        try:
            write_token_file(payload, default_token_path())
            os.remove(migrated_from)
        except OSError:
            pass

    return payload


def has_saved_credentials(
    path: str | None = None,
    *,
    kr=None,
    service: str = KEYRING_SERVICE,
    account: str = KEYRING_ACCOUNT,
) -> bool:
    """是否存在可加载的凭据（含 keyring 及待迁移的旧版文件）。"""
    if not _is_default_target(path):
        return bool(path and os.path.exists(path))
    if _keyring_get(service=service, account=account, kr=kr) is not None:
        return True
    return os.path.exists(default_token_path()) or os.path.exists(legacy_token_path())


def delete_credentials(
    path: str | None = None,
    *,
    kr=None,
    service: str = KEYRING_SERVICE,
    account: str = KEYRING_ACCOUNT,
) -> bool:
    """彻底清除凭据（keyring 条目 + 默认/自定义/旧版明文文件）。"""
    removed = False
    if _is_default_target(path):
        if _keyring_delete(service=service, account=account, kr=kr):
            removed = True
    targets = []
    if path:
        targets.append(path)
    if _is_default_target(path):
        targets.extend([default_token_path(), legacy_token_path()])
    else:
        targets.append(legacy_token_path())

    seen = set()
    for p in targets:
        if not p:
            continue
        ap = os.path.abspath(p)
        if ap in seen:
            continue
        seen.add(ap)
        if os.path.exists(p):
            os.remove(p)
            removed = True
    return removed


def storage_description(
    path: str | None = None,
    *,
    kr=None,
    service: str = KEYRING_SERVICE,
    account: str = KEYRING_ACCOUNT,
) -> str:
    """生成用于「设置」页展示的凭据存储状态文案（不含任何敏感值）。"""
    if not _is_default_target(path):
        exists = bool(path and os.path.exists(path))
        return f"自定义文件：{path}（{'已存在' if exists else '尚不存在'}）"
    in_kr = _keyring_get(service=service, account=account, kr=kr) is not None
    if in_kr:
        return f"系统密钥环 keyring（{service}，已保存）"
    if os.path.exists(default_token_path()):
        return f"旧版文件：{default_token_path()}（已存在，登录时自动迁移至 keyring）"
    if os.path.exists(legacy_token_path()):
        return f"旧版明文文件：{legacy_token_path()}（登录时自动迁移至 keyring）"
    return f"系统密钥环 keyring（{service}，尚未保存）"
