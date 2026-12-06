# -*- coding: utf-8 -*-
"""PikPak HTTP 客户端：登录 / 刷新 / 列目录 / 取文件详情。

底层使用 httpx.Client（连接池 + HTTP/SOCKS5 代理支持）与 tenacity 声明式指数退避重试，
凭据持久化交由 credentials.py（keyring + 自动迁移 v1.0 文件）。
"""

import json
import threading
import time

import httpx
from tenacity import (
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from .constants import (
    ANDROID_CLIENT_ID,
    ANDROID_CLIENT_SECRET,
    ANDROID_CLIENT_VERSION,
    ANDROID_PACKAGE,
    API_HOST,
    PLATFORM_CREDENTIALS,
    PLATFORM_PROBE_ORDER,
    USER_HOST,
    WEB_CLIENT_ID,
    WEB_CLIENT_VERSION,
    WEB_PACKAGE,
    WEB_UA,
)
from .credentials import (
    default_token_path,
    delete_credentials,
    has_saved_credentials as has_saved_token,
    legacy_token_path as _legacy_token_path,
    load_credentials,
    read_token_file,
    save_credentials,
)
from .logging_util import redact_secrets as _redact_secrets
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


def _is_retryable_api_error(exc: BaseException) -> bool:
    return isinstance(exc, ApiError) and any(
        tag in str(exc) for tag in _RETRYABLE_MARKERS
    )


def _is_auth_expired_error(exc: BaseException) -> bool:
    return isinstance(exc, ApiError) and any(
        tag in str(exc) for tag in _AUTH_EXPIRED_MARKERS
    )


class PikPakClient:
    """PikPak API 客户端（基于 httpx.Client + tenacity）"""

    def __init__(
        self,
        device_id: str | None = None,
        mode: str = "web",
        proxy: str | None = None,
        retries: int = 5,
        timeout: int = 30,
        transport: httpx.BaseTransport | None = None,
    ):
        self.retries = max(1, int(retries))
        self.timeout = timeout
        self.device_id = device_id or new_device_id()
        self.mode = mode                    # "web" 或 "android" 或 "pc"
        self.captcha_token = None
        self.access_token = None
        self.refresh_token = None
        self.user_id = None
        self.proxy = proxy or None
        self._transport = transport         # 仅供测试注入 httpx.MockTransport
        self._lock = threading.RLock()      # 串行化 captcha/refresh/proxy 临界区
        self._closed = threading.Event()    # 关闭信号：无需抢锁即可唤醒退避与中止重试
        self._token_path = None             # 最近一次读写的路径，自动刷新后落盘用
        self._http: httpx.Client | None = None
        self._build_http_client()

    # ---------------- 底层 HTTP 会话 ----------------
    def _build_http_client(self):
        old = self._http
        kwargs = {
            "timeout": httpx.Timeout(self.timeout),
            "follow_redirects": True,
            # 显式忽略系统环境代理：与 v1.0 保持一致，代理行为完全由 UI/配置可控
            "trust_env": False,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        elif self.proxy:
            kwargs["proxy"] = self.proxy
        self._http = httpx.Client(**kwargs)
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass

    def close(self):
        """无锁快速关闭底层 httpx 连接池并中止一切重试退避（绝不阻塞 GUI 主线程）。"""
        self._closed.set()
        http = self._http
        self._http = None
        if http is not None:
            try:
                http.close()
            except Exception:  # noqa: BLE001
                pass

    def _interruptible_sleep(self, seconds: float) -> None:
        """可被 close() 立即唤醒的退避等待。"""
        self._closed.wait(max(0.0, float(seconds)))

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def set_proxy(self, proxy: str | None):
        """切换代理（空值 = 直连；支持 http:// / https:// / socks5://）"""
        with self._lock:
            self.proxy = proxy or None
            self._build_http_client()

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
        headers = {
            "User-Agent": self._ua(),
            "Content-Type": "application/json; charset=utf-8",
        }
        if auth and self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if self.captcha_token:
            headers["X-Captcha-Token"] = self.captcha_token
        if self.device_id:
            headers["X-Device-Id"] = self.device_id
        return headers

    def _request(
        self,
        method: str,
        url: str,
        *,
        body=None,
        params=None,
        auth: bool = True,
        form: bool = False,
        retries: int | None = None,
        _allow_refresh: bool = True,
    ) -> dict:
        """带 tenacity 指数退避重试的请求；access_token 过期时自动刷新并重放一次。"""
        attempts = self.retries if retries is None else max(1, int(retries))

        def _should_retry(exc: BaseException) -> bool:
            return (not self._closed.is_set()) and _is_retryable_api_error(exc)

        retrying = Retrying(
            stop=stop_after_attempt(attempts),
            wait=wait_exponential(multiplier=0.6, min=0.6, max=6.0),
            retry=retry_if_exception(_should_retry),
            sleep=self._interruptible_sleep,
            reraise=True,
        )

        try:
            return retrying(
                self._request_once,
                method,
                url,
                body=body,
                params=params,
                auth=auth,
                form=form,
            )
        except ApiError as exc:
            if (
                auth
                and _allow_refresh
                and self.refresh_token
                and _is_auth_expired_error(exc)
            ):
                # token 过期：刷新并保存后重放一次（仅一次，防循环）
                self._refresh_and_save()
                return self._request(
                    method,
                    url,
                    body=body,
                    params=params,
                    auth=auth,
                    form=form,
                    retries=retries,
                    _allow_refresh=False,
                )
            raise

    def _request_once(
        self,
        method: str,
        url: str,
        *,
        body=None,
        params=None,
        auth: bool = True,
        form: bool = False,
    ) -> dict:
        if self._closed.is_set():
            raise ApiError("客户端已关闭")
        headers = self._headers(auth=auth)
        req_kwargs: dict = {"headers": headers}
        if params:
            req_kwargs["params"] = params
        if body is not None:
            if form:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
                req_kwargs["data"] = body
            else:
                req_kwargs["content"] = json.dumps(body).encode("utf-8")

        http = self._http
        if http is None:
            if self._closed.is_set():
                raise ApiError("客户端已关闭")
            with self._lock:
                if self._closed.is_set():
                    raise ApiError("客户端已关闭")
                if self._http is None:
                    self._build_http_client()
                http = self._http

        try:
            resp = http.request(method.upper(), url, **req_kwargs)
        except (httpx.HTTPError, OSError, RuntimeError) as exc:
            if self._closed.is_set():
                raise ApiError("客户端已关闭") from None
            raise ApiError(f"网络错误：{exc}") from None

        raw = resp.text
        if resp.status_code >= 400:
            raise ApiError(
                f"HTTP {resp.status_code}: {_redact_secrets(raw[:300])}"
            )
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
                raise ApiError(
                    f"error_code={payload.get('error_code')} "
                    f"{payload.get('error_description', '')}"
                )
        else:
            # 防 dict 之外的 JSON 结构（list/str/数字）直达调用方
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
            meta = {
                "captcha_sign": sign,
                "client_version": version,
                "package_name": package,
                "user_id": self.user_id or "",
                "timestamp": ts,
            }
        else:
            client_id = (
                ANDROID_CLIENT_ID if self.mode == "android" else WEB_CLIENT_ID
            )
        return self._request(
            "POST",
            f"https://{USER_HOST}/v1/shield/captcha/init",
            body={
                "client_id": client_id,
                "action": action,
                "device_id": self.device_id,
                "meta": meta,
            },
            auth=False,
        )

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
        elif (
            username.startswith("+")
            and username[1:].isdigit()
            and 11 <= len(username) <= 20
        ) or (
            username.startswith("86")
            and username[2:].isdigit()
            and len(username) == 13
        ):
            meta["phone_number"] = username
        else:
            meta["username"] = username
        cap = self.captcha_init("POST:/v1/auth/signin", meta=meta)
        info = self._request(
            "POST",
            f"https://{USER_HOST}/v1/auth/signin",
            form=True,
            auth=False,
            body={
                "client_id": ANDROID_CLIENT_ID,
                "client_secret": ANDROID_CLIENT_SECRET,
                "username": username,
                "password": password,
                "captcha_token": cap.get("captcha_token", ""),
            },
        )
        self._apply_auth(info)

    @staticmethod
    def _refresh_body(mode: str, refresh_token: str) -> dict:
        """按平台取凭据构造刷新请求体（token 与平台绑定）。

        client_secret 为空时不下发该字段 —— Web 端携带 secret 会被服务端拒绝。
        """
        cred = PLATFORM_CREDENTIALS.get(mode) or PLATFORM_CREDENTIALS["web"]
        body = {
            "client_id": cred["client_id"],
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        if cred.get("client_secret"):
            body["client_secret"] = cred["client_secret"]
        return body

    def refresh(self, mode: str | None = None):
        """用 refresh_token 换新的 access_token（refresh_token 会轮换）。

        持锁执行：并发刷新会用同一 refresh_token 轮换出冲突状态，
        可能使本地 token 永久失效。
        """
        with self._lock:
            if not self.refresh_token:
                raise ApiError("没有 refresh_token，请先登录或导入 token")
            use_mode = mode or self.mode
            info = self._request(
                "POST",
                f"https://{USER_HOST}/v1/auth/token",
                form=True,
                auth=False,
                body=self._refresh_body(use_mode, self.refresh_token),
            )
            self.mode = use_mode
            self._apply_auth(info)

    def refresh_auto_platform(self):
        """自动探测 refresh_token 所属平台并刷新（web → android → pc）。"""
        if not self.refresh_token:
            raise ApiError("没有 refresh_token，请先登录或导入 token")

        order = [self.mode] + [m for m in PLATFORM_PROBE_ORDER if m != self.mode]
        tried, last = [], None
        for m in order:
            if self._closed.is_set():
                raise ApiError("客户端已关闭")
            try:
                self.refresh(mode=m)
                return self.mode
            except ApiError as exc:
                msg = str(exc)
                tried.append(m)
                last = exc
                if "网络错误" in msg or self._closed.is_set():
                    raise
        raise ApiError(
            "该 refresh_token 在所有已知平台都无法刷新（已尝试：%s）。\n"
            "通常是因为它已被其它程序（浏览器页面、官方客户端、其它下载器）"
            "使用并轮换过 —— refresh_token 是一次性的，轮换后旧值立即失效。\n"
            "请在浏览器重新登录 mypikpak.com，复制**最新**的 refresh_token 再导入。"
            % ", ".join(tried)
        )

    def _refresh_and_save(self, path: str | None = None):
        """刷新 token 并立即落盘（refresh_token 会轮换，不保存则旧值作废）"""
        self.refresh()
        target = path or self._token_path
        if target is not None:
            try:
                self.save_token(target)
            except OSError:
                pass

    def _apply_auth(self, info: dict):
        self.access_token = info.get("access_token")
        self.refresh_token = info.get("refresh_token")
        self.user_id = info.get("sub") or self.user_id
        if not self.access_token:
            raise ApiError(
                "登录响应缺少 access_token"
                "（refresh_token 可能已轮换失效），请重新登录或导入"
            )

    # ---------------- 业务 ----------------
    def list_files(self, parent_id: str = "", limit: int = 200) -> list:
        """列出一级目录内容（自动翻页，上限 500 页防异常死循环）"""
        files = []
        page_token = ""
        for _ in range(500):
            params = {
                "thumbnail_size": "SIZE_MEDIUM",
                "limit": str(limit),
                "parent_id": parent_id,
                "with_audit": "false",
                "filters": json.dumps({"trashed": {"eq": False}}),
            }
            if page_token:
                params["page_token"] = page_token

            def call(p=params):
                return self._request(
                    "GET", f"https://{API_HOST}/drive/v1/files", params=p
                )

            resp = self.with_captcha("GET:/drive/v1/files", call)
            if not isinstance(resp.get("files"), list):
                raise ApiError(
                    "列目录返回异常：files 字段缺失或格式不对。\n"
                    f"原始响应：{json.dumps(resp, ensure_ascii=False)[:200]}"
                )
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
        """
        def call():
            return self._request(
                "GET",
                f"https://{API_HOST}/drive/v1/files/{file_id}",
                params={
                    "thumbnail_size": "SIZE_LARGE",
                    "_magic": "2021",
                    "usage": usage,
                },
            )

        return self.with_captcha(f"GET:/drive/v1/files/{file_id}", call)

    def file_info_with_origin(self, file_id: str) -> dict:
        """同时取回「档位列表」与「原始文件直链」。"""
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
                pass
        if "file_info" in base:
            base["file_info"] = fi
        else:
            base = fi
        return base

    def resolve_path(self, path: str) -> str:
        """把 /a/b 解析成 file_id；空串代表根目录。"""
        current = ""
        for part in [x for x in (path or "").split("/") if x]:
            try:
                entries = self.list_files(current)
            except ApiError as exc:
                raise ApiError(
                    f"无法读取目录内容（{current or '根目录'}）：{exc}"
                ) from None

            match = None
            for f in entries:
                if f.get("name") == part:
                    match = f
                    break
            if not match:
                names = [f.get("name") or "" for f in entries][:12]
                detail = "、".join(names) if names else "（该目录为空）"
                raise ApiError(
                    f"路径不存在：{part}\n"
                    f"当前位置：{current or '根目录'}\n"
                    f"实际包含：{detail}"
                )
            if match.get("kind") == "drive#folder":
                current = match.get("id", "")
            else:
                return match.get("id", "")
        return current

    # ---------------- token 持久化（委托给 credentials.py） ----------------
    @staticmethod
    def _read_token_payload(path: str) -> dict | None:
        return read_token_file(path)

    def save_token(self, path: str | None = None) -> str:
        """保存凭据（默认使用系统 keyring；显式自定义路径写加密/受限文件）。"""
        self._token_path = path or default_token_path()
        payload = {
            "device_id": self.device_id,
            "mode": self.mode,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "user_id": self.user_id,
            "saved_at": int(time.time()),
        }
        return save_credentials(payload, path=path)

    def load_token(self, path: str | None = None) -> bool:
        """读取凭据（默认优先 keyring，并自动迁移 v1.0 DPAPI/明文文件）。"""
        self._token_path = path or default_token_path()
        payload = load_credentials(path=path)
        if payload is None:
            return False
        self.device_id = payload.get("device_id") or self.device_id
        self.mode = payload.get("mode") or "android"
        self.access_token = payload.get("access_token")
        self.refresh_token = payload.get("refresh_token")
        self.user_id = payload.get("user_id")
        return bool(self.refresh_token)

    def delete_token(self, path: str | None = None) -> bool:
        """清除已保存凭据（keyring + 本地残留文件）。"""
        return delete_credentials(path=path)
