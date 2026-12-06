# -*- coding: utf-8 -*-
"""本地配置读写：默认代理、token 路径。

优先级：命令行参数 > 环境变量 > 配置文件 > 内置默认值。
"""

import json
import os

from .constants import CONFIG_FILE_NAME

ENV_PROXY = "PIKPAK_PROXY"
ENV_TOKEN_FILE = "PIKPAK_TOKEN_FILE"

DEFAULT_CONFIG = {"proxy": "", "token_file": ""}

# load_config 遇到存在但读不了/内容损坏的配置文件时记录于此，
# 供 UI 初始化后向用户提示（配置模块自身不引入 UI 依赖）
load_error: str | None = None


def config_path() -> str:
    """配置文件路径（项目根目录）"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, CONFIG_FILE_NAME)


def load_config() -> dict:
    """读取配置；环境变量覆盖文件值"""
    global load_error
    load_error = None
    cfg = dict(DEFAULT_CONFIG)
    path = config_path()
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                for key in DEFAULT_CONFIG:
                    if data.get(key):
                        cfg[key] = str(data[key])
            else:
                raise ValueError("配置内容不是 JSON 对象")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            load_error = f"配置文件 {path} 读取失败（{exc}），已使用默认配置"
    if os.environ.get(ENV_PROXY):
        cfg["proxy"] = os.environ[ENV_PROXY]
    if os.environ.get(ENV_TOKEN_FILE):
        cfg["token_file"] = os.environ[ENV_TOKEN_FILE]
    return cfg


def save_config(cfg: dict) -> str:
    """原子写入配置"""
    path = config_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def normalize_proxy(value: str) -> str:
    """把表示"直连"的各种写法归一成空串"""
    v = (value or "").strip()
    if v.lower() in ("none", "off", "direct", "直连"):
        return ""
    return v