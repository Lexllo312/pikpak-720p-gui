# -*- coding: utf-8 -*-
"""常量：API 主机、客户端凭据、签名盐表、默认 UA。

数值全部来自 Web/Android 端公开实现（Alist、pikpakcli、PikPakAPI 三方一致）。
改动此处前请先核对上游，否则 captcha 签名会失效。
"""

# ---------------- API 主机 ----------------
API_HOST = "api-drive.mypikpak.com"
USER_HOST = "user.mypikpak.com"

# ---------------- Web 端凭据 ----------------
WEB_CLIENT_ID = "YUMx5nI8ZU8Ap8pm"
WEB_CLIENT_VERSION = "2.0.0"
WEB_PACKAGE = "mypikpak.com"

# ---------------- Android 端凭据（账号密码登录必须用这套） ----------------
ANDROID_CLIENT_ID = "YNxT9w7GMdWvEOKa"
ANDROID_CLIENT_SECRET = "dbw2OtmVEeuUvIptb1Coyg"
ANDROID_CLIENT_VERSION = "1.47.1"
ANDROID_PACKAGE = "com.pikcloud.pikpak"
ANDROID_SDK_VERSION = "2.0.4.204000 "

# ---------------- PC 端凭据（桌面客户端，token 按平台绑定） ----------------
PC_CLIENT_ID = "YvtoWO6GNHiuCl7x"
PC_CLIENT_SECRET = "1NIH5R1IEe2pAxZE3hv3uA"
PC_CLIENT_VERSION = "2.6.11.4955"
PC_PACKAGE = "mypikpak.com"

WEB_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

# ---------------- captcha 签名盐表（顺序敏感） ----------------
WEB_SALTS = [
    "C9qPpZLN8ucRTaTiUMWYS9cQvWOE", "+r6CQVxjzJV6LCV", "F", "pFJRC",
    "9WXYIDGrwTCz2OiVlgZa90qpECPD6olt", "/750aCr4lm/Sly/c", "RB+DT/gZCrbV", "",
    "CyLsf7hdkIRxRm215hl", "7xHvLi2tOYP0Y92b", "ZGTXXxu8E/MIWaEDB+Sm/", "1UI3",
    "E7fP5Pfijd+7K+t6Tg/NhuLq0eEUVChpJSkrKxpO", "ihtqpG6FMt65+Xk+tWUH2",
    "NhXXU9rg4XXdzo7u5o",
]

ANDROID_SALTS = [
    "Gez0T9ijiI9WCeTsKSg3SMlx", "zQdbalsolyb1R/", "ftOjr52zt51JD68C3s",
    "yeOBMH0JkbQdEFNNwQ0RI9T3wU/v", "BRJrQZiTQ65WtMvwO", "je8fqxKPdQVJiy1DM6Bc9Nb1",
    "niV", "9hFCW2R1", "sHKHpe2i96", "p7c5E6AcXQ/IJUuAEC9W6", "",
    "aRv9hjc9P+Pbn+u3krN6", "BzStcgE8qVdqjEH16l4", "SqgeZvL5j9zoHP95xWHt",
    "zVof5yaJkPe3VFpadPof",
]

# ---------------- 本地文件名 ----------------
TOKEN_FILE_NAME = ".pikpak_token.json"
CONFIG_FILE_NAME = ".pikpak_config.json"

# ---------------- 下载请求头 ----------------
DOWNLOAD_REFERER = "https://mypikpak.com/"

# ---------------- 已确认支持的清晰度写法 ----------------
QUALITY_PRESETS = ["720", "1080p", "480", "origin", "best"]

# ---------------- 平台凭据表 ----------------
# PikPak 的 refresh_token 按平台绑定：Web 端发的 token 只能用 Web 凭据刷新，
# 用错平台会返回 invalid_grant / error_code 4126。
PLATFORM_CREDENTIALS = {
    "web": {
        "client_id": WEB_CLIENT_ID,
        # Web 端不得携带 client_secret：服务端会直接拒绝
        # （403 permission_denied: Do Not Save Your client_secret in browser）
        "client_secret": "",
        "package": WEB_PACKAGE,
        "version": WEB_CLIENT_VERSION,
    },
    "android": {
        "client_id": ANDROID_CLIENT_ID,
        "client_secret": ANDROID_CLIENT_SECRET,
        "package": ANDROID_PACKAGE,
        "version": ANDROID_CLIENT_VERSION,
    },
    "pc": {
        "client_id": PC_CLIENT_ID,
        "client_secret": PC_CLIENT_SECRET,
        "package": PC_PACKAGE,
        "version": PC_CLIENT_VERSION,
    },
}

# 探测顺序：token 最可能来自浏览器（web），其次安卓，最后 PC
PLATFORM_PROBE_ORDER = ("web", "android", "pc")
