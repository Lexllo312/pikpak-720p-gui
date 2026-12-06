# -*- coding: utf-8 -*-
"""captcha 签名与设备标识（纯函数，便于单测）。"""

import hashlib
import time
import uuid

from .constants import (
    ANDROID_CLIENT_ID,
    ANDROID_CLIENT_VERSION,
    ANDROID_PACKAGE,
    ANDROID_SALTS,
    WEB_CLIENT_ID,
    WEB_CLIENT_VERSION,
    WEB_PACKAGE,
    WEB_SALTS,
)


def now_ms() -> str:
    """当前毫秒时间戳（字符串）"""
    return str(int(time.time() * 1000))


def new_device_id() -> str:
    """随机设备 ID（32 位十六进制）"""
    return uuid.uuid4().hex


def md5_chain(seed: str, salts) -> str:
    """把 seed 依次与每个 salt 拼接后取 MD5，前一轮结果作为下一轮输入"""
    value = seed
    for salt in salts:
        value = hashlib.md5((value + salt).encode("utf-8")).hexdigest()
    return value


def web_captcha_sign(device_id: str, ts: str) -> str:
    """Web 端 captcha 签名，返回形如 1.<md5>"""
    seed = WEB_CLIENT_ID + WEB_CLIENT_VERSION + WEB_PACKAGE + device_id + ts
    return "1." + md5_chain(seed, WEB_SALTS)


def android_captcha_sign(device_id: str, ts: str) -> str:
    """Android 端 captcha 签名"""
    seed = (ANDROID_CLIENT_ID + ANDROID_CLIENT_VERSION + ANDROID_PACKAGE
            + device_id + ts)
    return "1." + md5_chain(seed, ANDROID_SALTS)


def device_sign(device_id: str, package: str) -> str:
    """设备签名：SHA1(device+package+'1appkey') 再取 MD5，前缀 div101."""
    sha1 = hashlib.sha1(f"{device_id}{package}1appkey".encode("utf-8")).hexdigest()
    return "div101." + device_id + hashlib.md5(sha1.encode("utf-8")).hexdigest()


def build_android_ua(device_id: str, user_id: str, package: str) -> str:
    """构造 Android 客户端 UA 串（字段顺序与官方一致）"""
    from .constants import ANDROID_SDK_VERSION
    parts = [
        f"ANDROID-{package}/{ANDROID_CLIENT_VERSION}", "protocolVersion/200",
        "accesstype/", f"clientid/{ANDROID_CLIENT_ID}",
        f"clientversion/{ANDROID_CLIENT_VERSION}", "action_type/",
        "networktype/WIFI", "sessionid/", f"deviceid/{device_id}",
        "providername/NONE", f"devicesign/{device_sign(device_id, package)}",
        "refresh_token/", f"sdkversion/{ANDROID_SDK_VERSION}",
        f"datetime/{now_ms()}", f"usrno/{user_id or ''}",
        f"appname/{package}", "session_origin/", "grant_type/", "appid/",
        "clientip/", "devicename/Xiaomi_M2004j7ac", "osversion/13",
        "platformversion/10", "accessmode/", "devicemodel/M2004J7AC",
    ]
    return " ".join(parts)