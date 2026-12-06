# -*- coding: utf-8 -*-
"""PikPak HTTP 客户端：登录 / 刷新 / 列目录 / 取文件详情。

只依赖标准库 urllib。内置重试与指数退避，用于对抗国内链路对
mypikpak.com 的握手重置。
"""

import base64
import ctypes
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .constants import (
    ANDROID_CLIENT_ID,
    ANDROID_CLIENT_SECRET,
    ANDROID_CLIENT_VERSION,
    ANDROID_PACKAGE,
    API_HOST,
    PLATFORM_CREDENTIALS,
    PLATFORM_PROBE_ORDER,
    TOKEN_FILE_NAME,
    USER_HOST,
    WEB_CLIENT_ID,
    WEB_CLIENT_VERSION,
    WEB_PACKAGE,
    WEB_UA,
)
from .signing import (
    android_captcha_sign,
    build_android_ua,
    new_device_id,
    now_ms,
    web_captcha_sign,
)


class ApiError(RuntimeError):
    """调用 PikPak 接口失败（网络或业务错误）"""


# 网络类错误才重试；业务错误（鉴权/参数）重试无意义
_RETRYABLE_MARKERS = ("网络错误", "HTTP 5", "HTTP 429")

# access_token 过期的特征（HTTP 401 或业务码 16）：刷新后重放一次
_AUTH_EXPIRED_MARKERS = ("HTTP 401", "error_code=16")

# 错误响应体理论上不含凭据，但做一次防御性脱敏：把任何 token 字段的值打码，
# 避免万一服务端/中间设备回显敏感值时泄露到日志或弹窗（不影响 error/error_code 等提示）。
_SECRET_FIELD = re.compile(
    r'("(?:access_token|refresh_token|id_token)"\s*:\s*")[^"]*(")')


def _redact_secrets(text: str) -> str:
    """把响应文本里的 token 字段值打码"""
    return _SECRET_FIELD.sub(r"\1***\2", text or "")


def default_token_path() -> str:
    """token 文件默认路径：用户主目录 ~/.pikpak/ 下（与项目目录隔离）"""
    return os.path.join(os.path.expanduser("~"), ".pikpak", TOKEN_FILE_NAME)


def _legacy_token_path() -> str:
    """旧版路径：项目根目录下的明文 token 文件（仅用于迁移读取）"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, TOKEN_FILE_NAME)


def has_saved_token(path: str | None = None) -> bool:
    """是否存在可加载的 token 文件（含待迁移的旧版明文文件）"""
    p = path or default_token_path()
    return os.path.exists(p) or os.path.exists(_legacy_token_path())


# ---------------- Windows DPAPI（当前用户级加密） ----------------
def _dpapi_call(func, data: bytes) -> bytes:
    """调用 CryptProtectData / CryptUnprotectData（仅 Windows）"""
    import ctypes.wintypes

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", ctypes.wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data)
    blob_in = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _BLOB()
    if not func(ctypes.byref(blob_in), None, None, None, None, 0,
                ctypes.byref(blob_out)):
        raise OSError("DPAPI 调用失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _dpapi_protect(data: bytes) -> bytes:
    """加密：仅当前 Windows 用户可解密"""
    return _dpapi_call(ctypes.windll.crypt32.CryptProtectData, data)


def _dpapi_unprotect(data: bytes) -> bytes:
    """解密：仅当前 Windows 用户可解密"""
    return _dpapi_call(ctypes.windll.crypt32.CryptUnprotectData, data)


class PikPakClient:
    """最小可用的 PikPak 客户端"""

    def __init__(self, device_id: str | None = None, mode: str = "web",
                 proxy: str | None = None, retries: int = 5,
                 timeout: int = 30):
        self.retries = max(1, int(retries))
        self.timeout = timeout
        self.device_id = device_id or new_device_id()
        self.mode = mode                    # "web" 或 "android"
        self.captcha_token = None
        self.access_token = None
        self.refresh_token = None
        self.user_id = None
        self.proxy = proxy
        self._lock = threading.RLock()   # 串行化 captcha/refresh 临界区
        self._token_path = None          # 最近一次读写的路径，自动刷新后落盘用
        self._set_opener()

    # ---------------- 底层 ----------------
    def _set_opener(self):
        if self.proxy:
            handler = urllib.request.ProxyHandler({"http": self.proxy,
                                                   "https": self.proxy})
        else:
            # 显式清空代理：行为可控，不受系统代理影响
            handler = urllib.request.ProxyHandler({})
        self._opener = urllib.request.build_opener(handler)

    def set_proxy(self, proxy: str | None):
        """切换代理（空值 = 直连）"""
        with self._lock:
            self.proxy = proxy or None
            self._set_opener()

    def clear_auth(self):
        """持锁清空内存中的登录态，避免与后台刷新的临界区竞态"""
        with self._lock:
            self.access_token = None
            self.refresh_token = None
            self.user_id = None
            self.captcha_token = None

    def _ua(self) -> str:
        if self.mode != "android" or not self.access_token:
            return WEB_UA
        return build_android_ua(self.device_id, self.user_id or "", ANDROID_PACKAGE)

    def _headers(self, auth: bool = True) -> dict:
        headers = {"User-Agent": self._ua(),
                   "Content-Type": "application/json; charset=utf-8"}
        if auth and self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if self.captcha_token:
            headers["X-Captcha-Token"] = self.captcha_token
        if self.device_id:
            headers["X-Device-Id"] = self.device_id
        return headers

    def _request(self, method: str, url: str, *, body=None, params=None,
                 auth: bool = True, form: bool = False,
                 retries: int | None = None,
                 _allow_refresh: bool = True) -> dict:
        """带重试的请求；access_token 过期时自动刷新并重放一次"""
        attempts = self.retries if retries is None else max(1, int(retries))
        last = None
        for i in range(attempts):
            try:
                return self._request_once(method, url, body=body, params=params,
                                          auth=auth, form=form)
            except ApiError as exc:
                last = exc
                if (auth and _allow_refresh and self.refresh_token
                        and any(m in str(exc) for m in _AUTH_EXPIRED_MARKERS)):
                    # token 过期：刷新并保存后重放一次（仅一次，防循环）
                    self._refresh_and_save()
                    return self._request(method, url, body=body, params=params,
                                         auth=auth, form=form, retries=retries,
                                         _allow_refresh=False)
                if not any(tag in str(exc) for tag in _RETRYABLE_MARKERS):
                    raise
                if i < attempts - 1:
                    time.sleep(min(0.6 * (2 ** i), 6.0))
        raise last if last else ApiError("请求失败")

    def _request_once(self, method: str, url: str, *, body=None, params=None,
                      auth: bool = True, form: bool = False) -> dict:
        if params:
            url = url + "?" + urllib.parse.urlencode(params)
        data = None
        headers = self._headers(auth=auth)
        if body is not None:
            if form:
                data = urllib.parse.urlencode(body).encode("utf-8")
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method=method.upper())
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            raise ApiError(f"HTTP {exc.code}: {_redact_secrets(raw[:300])}") from None
        except urllib.error.URLError as exc:
            raise ApiError(f"网络错误：{exc.reason}") from None
        except OSError as exc:
            raise ApiError(f"网络错误：{exc}") from None
        if not raw.strip():
            return {}
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            raise ApiError(f"返回非 JSON：{raw[:200]}") from None
        if isinstance(payload, dict):
            if payload.get("error"):
                desc = payload.get("error_description") or payload.get("error")
                code = payload.get("error_code")
                raise ApiError(f"{payload.get('error')}（error_code={code}）：{desc}")
            if payload.get("error_code") not in (None, 0):
                raise ApiError(f"error_code={payload.get('error_code')} "
                               f"{payload.get('error_description', '')}")
        else:
            # 防 dict 之外的 JSON 结构（list/str/数字）直达调用方，
            # 避免裸 AttributeError（'list' object has no attribute 'get'）
            raise ApiError(f"返回结构异常（非 JSON 对象）：{raw[:120]}")
        return payload

    # ---------------- 认证 ----------------
    def captcha_init(self, action: str, meta=None) -> dict:
        """获取 captcha_token；meta 为空时用签名算法构造"""
        if meta is None:
            ts = now_ms()
            if self.mode == "android":
                sign = android_captcha_sign(self.device_id, ts)
                version, package = ANDROID_CLIENT_VERSION, ANDROID_PACKAGE
                client_id = ANDROID_CLIENT_ID
            else:
                sign = web_captcha_sign(self.device_id, ts)
                version, package = WEB_CLIENT_VERSION, WEB_PACKAGE
                client_id = WEB_CLIENT_ID
            meta = {"captcha_sign": sign, "client_version": version,
                    "package_name": package, "user_id": self.user_id or "",
                    "timestamp": ts}
        else:
            client_id = ANDROID_CLIENT_ID if self.mode == "android" else WEB_CLIENT_ID
        return self._request(
            "POST", f"https://{USER_HOST}/v1/shield/captcha/init",
            body={"client_id": client_id, "action": action,
                  "device_id": self.device_id, "meta": meta},
            auth=False)

    def with_captcha(self, action: str, fn, *args, **kwargs):
        """执行需要 captcha_token 的接口，拿到后附加，用完即清。

        整个“取 captcha → 用 captcha”临界区持锁，避免并发调用
        互相覆盖/提前清空 captcha_token。
        """
        with self._lock:
            try:
                resp = self.captcha_init(action)
                self.captcha_token = resp.get("captcha_token") or None
                return fn(*args, **kwargs)
            finally:
                self.captcha_token = None

    def login(self, username: str, password: str):
        """账号密码登录（走 Android 端参数）"""
        self.mode = "android"
        meta = {}
        if "@" in username:
            meta["email"] = username
        elif (username.startswith("+") and username[1:].isdigit()
              and 11 <= len(username) <= 20) or \
                (username.startswith("86") and username[2:].isdigit()
                 and len(username) == 13):
            # 需带国家码前缀（+86…/86…）才判定为手机号；
            # 裸 11-18 位纯数字按用户名处理，避免误判
            meta["phone_number"] = username
        else:
            meta["username"] = username
        cap = self.captcha_init("POST:/v1/auth/signin", meta=meta)
        info = self._request(
            "POST", f"https://{USER_HOST}/v1/auth/signin", form=True, auth=False,
            body={"client_id": ANDROID_CLIENT_ID,
                  "client_secret": ANDROID_CLIENT_SECRET,
                  "username": username, "password": password,
                  "captcha_token": cap.get("captcha_token", "")})
        self._apply_auth(info)

    @staticmethod
    def _refresh_body(mode: str, refresh_token: str) -> dict:
        """按平台取凭据构造刷新请求体（token 与平台绑定）。

        client_secret 为空时不下发该字段 —— Web 端携带 secret 会被服务端拒绝。
        """
        cred = PLATFORM_CREDENTIALS.get(mode) or PLATFORM_CREDENTIALS["web"]
        body = {"client_id": cred["client_id"],
                "refresh_token": refresh_token,
                "grant_type": "refresh_token"}
        if cred.get("client_secret"):
            body["client_secret"] = cred["client_secret"]
        return body

    def refresh(self, mode: str | None = None):
        """用 refresh_token 换新的 access_token（refresh_token 会轮换）。

        持锁执行：并发刷新会用同一 refresh_token 轮换出冲突状态，
        可能使本地 token 永久失效。
        mode 为 None 时使用当前 self.mode。
        """
        with self._lock:
            if not self.refresh_token:
                raise ApiError("没有 refresh_token，请先登录或导入 token")
            use_mode = mode or self.mode
            info = self._request(
                "POST", f"https://{USER_HOST}/v1/auth/token", form=True, auth=False,
                body=self._refresh_body(use_mode, self.refresh_token))
            self.mode = use_mode
            self._apply_auth(info)

    def refresh_auto_platform(self):
        """自动探测 refresh_token 所属平台并刷新。

        多个程序（浏览器 / 安卓 / 桌面客户端）签发的 token 平台不同，
        用错 client_id 会得到 invalid_grant(error_code=4126)。
        这里按 web → android → pc 顺序尝试，成功即记录该平台。

        注意：每个 refresh_token 只能被消费一次。一旦某个平台尝试
        成功，token 已被轮换，后续不能再拿旧值重试其它平台。
        """
        if not self.refresh_token:
            raise ApiError("没有 refresh_token，请先登录或导入 token")

        order = [self.mode] + [m for m in PLATFORM_PROBE_ORDER if m != self.mode]
        tried, last = [], None
        for m in order:
            try:
                self.refresh(mode=m)
                return self.mode
            except ApiError as exc:
                msg = str(exc)
                tried.append(m)
                last = exc
                # 网络类错误说明链路有问题，继续换平台也没意义 —— 直接抛出；
                # 其余都是"业务错误"（平台不匹配 / secret 被拒 / token 失效），
                # 一律继续尝试下一个平台。
                if "网络错误" in msg:
                    raise
        raise ApiError(
            "该 refresh_token 在所有已知平台都无法刷新（已尝试：%s）。\n"
            "通常是因为它已被其它程序（浏览器页面、官方客户端、其它下载器）"
            "使用并轮换过 —— refresh_token 是一次性的，轮换后旧值立即失效。\n"
            "请在浏览器重新登录 mypikpak.com，复制**最新**的 refresh_token 再导入。"
            % ", ".join(tried))

    def _refresh_and_save(self, path: str | None = None):
        """刷新 token 并立即落盘（refresh_token 会轮换，不保存则旧值作废）"""
        self.refresh()
        path = path or self._token_path
        if path:
            try:
                self.save_token(path)
            except OSError:
                pass

    def _apply_auth(self, info: dict):
        self.access_token = info.get("access_token")
        self.refresh_token = info.get("refresh_token")
        self.user_id = info.get("sub") or self.user_id
        if not self.access_token:
            # 不回显响应体：其中可能含凭据字段，避免泄漏到日志/弹窗
            raise ApiError("登录响应缺少 access_token"
                           "（refresh_token 可能已轮换失效），请重新登录或导入")

    # ---------------- 业务 ----------------
    def list_files(self, parent_id: str = "", limit: int = 200) -> list:
        """列出一级目录内容（自动翻页，上限 500 页防异常死循环）"""
        files = []
        page_token = ""
        for _ in range(500):
            params = {
                "thumbnail_size": "SIZE_MEDIUM", "limit": str(limit),
                "parent_id": parent_id, "with_audit": "false",
                "filters": json.dumps({"trashed": {"eq": False}}),
            }
            if page_token:
                params["page_token"] = page_token

            def call(p=params):
                return self._request("GET", f"https://{API_HOST}/drive/v1/files",
                                     params=p)

            resp = self.with_captcha("GET:/drive/v1/files", call)
            if not isinstance(resp.get("files"), list):
                # files 缺失或不是列表，说明响应不完整（鉴权异常、字段改名、
                # 被中间设备改写等），必须报错而不是当成"空目录"——
                # 否则会被上层误报成"路径不存在"，把真实故障藏起来。
                # 注意：合法的空目录会返回 []，不会走到这里。
                raise ApiError(
                    "列目录返回异常：files 字段缺失或格式不对。\n"
                    f"原始响应：{json.dumps(resp, ensure_ascii=False)[:200]}")
            files.extend(resp["files"])
            page_token = resp.get("next_page_token") or ""
            if not page_token:
                break
        else:
            raise ApiError("目录文件数超出分页上限（500 页），请缩小目录范围")
        return files

    def file_info(self, file_id: str, usage: str = "CACHE") -> dict:
        """取文件详情（medias 就在这里）。

        usage 必须用 CACHE 才会下发转码档位：
          FETCH -> medias 为空，仅返回 web_content_link（原始文件直链）
          CACHE -> 返回 medias[]，含 720p 等各档清晰度
        这与 Alist pikpak 驱动的做法一致（不禁用 media link 时用 CACHE）。
        """
        def call():
            return self._request(
                "GET", f"https://{API_HOST}/drive/v1/files/{file_id}",
                params={"thumbnail_size": "SIZE_LARGE",
                        "_magic": "2021", "usage": usage})

        return self.with_captcha(f"GET:/drive/v1/files/{file_id}", call)

    def file_info_with_origin(self, file_id: str) -> dict:
        """同时取回「档位列表」与「原始文件直链」。

        CACHE 模式下服务端不返回 web_content_link，因此需要两次请求：
          1) usage=CACHE -> 拿 medias（各清晰度）
          2) usage=FETCH -> 拿 web_content_link（原始文件）
        """
        cached = self.file_info(file_id, usage="CACHE")
        base = dict(cached)
        fi = dict(base.get("file_info") or base)
        if not fi.get("web_content_link"):
            try:
                fetched = self.file_info(file_id, usage="FETCH")
                other = fetched.get("file_info") or fetched
                if other.get("web_content_link"):
                    fi["web_content_link"] = other["web_content_link"]
            except ApiError:
                pass          # 原始直链拿不到不影响选档
        if "file_info" in base:
            base["file_info"] = fi
        else:
            base = fi
        return base

    def resolve_path(self, path: str) -> str:
        """把 /a/b 解析成 file_id；空串代表根目录。

        失败时区分两种情况，避免把接口故障伪装成"路径不存在"：
          - 列表本身失败 -> 原样抛出（含真实原因）
          - 列表成功但没这个名字 -> 列出该层的实际条目，便于核对
        """
        current = ""
        for part in [x for x in (path or "").split("/") if x]:
            try:
                entries = self.list_files(current)
            except ApiError as exc:
                raise ApiError(
                    f"无法读取目录内容（{current or '根目录'}）：{exc}") from None

            match = None
            for f in entries:
                if f.get("name") == part:
                    match = f
                    break
            if not match:
                names = [f.get("name") or "" for f in entries][:12]
                detail = ("、".join(names) if names else "（该目录为空）")
                raise ApiError(
                    f"路径不存在：{part}\n"
                    f"当前位置：{current or '根目录'}\n"
                    f"实际包含：{detail}")
            if match.get("kind") == "drive#folder":
                current = match.get("id", "")
            else:
                return match.get("id", "")
        return current

    # ---------------- token 持久化 ----------------
    def save_token(self, path: str | None = None) -> str:
        """保存 token；Windows 下经 DPAPI（仅当前用户可解）加密后落盘"""
        path = path or default_token_path()
        self._token_path = path
        payload = {"device_id": self.device_id, "mode": self.mode,
                   "access_token": self.access_token,
                   "refresh_token": self.refresh_token,
                   "user_id": self.user_id, "saved_at": int(time.time())}
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        if os.name == "nt":
            doc = {"v": 1, "enc": "dpapi",
                   "data": base64.b64encode(_dpapi_protect(raw)).decode("ascii")}
        else:
            doc = payload      # 非 Windows 无 DPAPI，退化为明文 + chmod 0o600
        directory = os.path.dirname(path)
        if directory:
            # 目录也收紧到 0o700（仅当前用户可进入），非 Windows 尤其重要
            os.makedirs(directory, mode=0o700, exist_ok=True)
            if os.name != "nt":
                try:
                    os.chmod(directory, 0o700)
                except OSError:
                    pass
        tmp = path + ".tmp"
        # 用 os.open 以 0o600 创建，避免临时文件在写入瞬间是可读的明文
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path

    @staticmethod
    def _read_token_payload(path: str) -> dict | None:
        """读取 token 文件；兼容 DPAPI 加密格式与旧版明文格式"""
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
            try:
                raw = _dpapi_unprotect(base64.b64decode(doc.get("data") or ""))
                payload = json.loads(raw.decode("utf-8"))
            except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
                return None
            return payload if isinstance(payload, dict) else None
        return doc

    def load_token(self, path: str | None = None) -> bool:
        path = path or default_token_path()
        self._token_path = path
        payload = self._read_token_payload(path)
        migrated = False
        if payload is None and os.path.abspath(path) == os.path.abspath(default_token_path()):
            # 旧版把明文 token 存在项目根目录：读出后迁移到新位置
            # （加密落盘）并删除明文残留
            payload = self._read_token_payload(_legacy_token_path())
            migrated = payload is not None
        if payload is None:
            return False
        self.device_id = payload.get("device_id") or self.device_id
        self.mode = payload.get("mode") or "android"
        self.access_token = payload.get("access_token")
        self.refresh_token = payload.get("refresh_token")
        self.user_id = payload.get("user_id")
        if migrated:
            try:
                self.save_token(path)
                os.remove(_legacy_token_path())
            except OSError:
                pass
        return bool(self.refresh_token)