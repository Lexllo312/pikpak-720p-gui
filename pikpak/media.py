# -*- coding: utf-8 -*-
"""medias 解析：从文件详情里挑出指定清晰度（纯函数，便于单测）。"""


class MediaError(ValueError):
    """档位选择失败"""


def media_height(media: dict) -> int:
    """取出该档位视频高度；缺失或非法返回 0"""
    video = media.get("video") or {}
    if isinstance(video, dict):
        try:
            return int(video.get("height") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def media_label(media: dict, index: int) -> str:
    """档位显示名：优先 resolution_name，其次由 is_origin / height 推导"""
    name = (media.get("resolution_name") or "").strip()
    height = media_height(media)
    if not name:
        if media.get("is_origin"):
            name = "原始"
        elif height:
            name = f"{height}p"
        else:
            name = f"档位{index}"
    return name


def summarize_medias(info: dict) -> list:
    """把文件详情里的 medias 整理成规整列表（含是否带链接）"""
    if not isinstance(info, dict):
        return []                    # 防御：服务端返回非对象结构时不崩溃
    out = []
    for i, media in enumerate(info.get("medias") or []):
        if not isinstance(media, dict):
            continue
        link = media.get("link") or {}
        video = media.get("video") if isinstance(media.get("video"), dict) else {}
        out.append({
            "index": i,
            "label": media_label(media, i),
            "height": media_height(media),
            "is_origin": bool(media.get("is_origin")),
            "is_default": bool(media.get("is_default")),
            "is_visible": bool(media.get("is_visible")),
            "priority": media.get("priority"),
            "size": media.get("size"),
            "url": link.get("url") or "",
            "expire": link.get("expire") or "",
            "video": video,
        })
    return out


def parse_quality(quality: str):
    """把清晰度写法归一化。

    返回 (kind, value)：
      ("best", 0)           —— best / auto / 空
      ("origin", 0)         —— origin / raw / 原画 / 原始
      ("height", 720)       —— 带数字的高度
    无法识别时抛 MediaError。
    """
    want = (quality or "").strip().lower()
    if want in ("", "best", "auto"):
        return ("best", 0)
    if want in ("origin", "raw", "原画", "原始"):
        return ("origin", 0)
    # 只取开头连续的数字，避免把 "720p60" 误解析成 72060
    digits = ""
    for ch in want:
        if ch.isdigit():
            digits += ch
        else:
            break
    if not digits:
        raise MediaError(f"无法识别的清晰度：{quality}（示例：720 / 720p / 1080p / origin）")
    return ("height", int(digits))


def available_summary(medias: list) -> str:
    """把可用档位拼成一行文本，用于提示用户（如 "720p、480p、原始(1080p)"）"""
    parts = []
    for m in medias:
        if not m.get("url"):
            continue
        label = m["label"]
        if m["height"] and str(m["height"]) not in label:
            label = f"{label}({m['height']}p)"
        if m["is_origin"] and "原始" not in label:
            label = f"原始({label})"
        parts.append(label)
    return "、".join(parts) if parts else "（无任何可用档位）"


def pick_media(medias: list, quality: str, allow_origin_fallback: bool = False) -> dict:
    """按清晰度挑一档并返回。

    降级策略：精确匹配 → 不超过目标的最大档 → 最小可用档。
    绝不返回原始档来顶替请求的清晰度（除非请求的就是 origin/best）。
    """
    if not medias:
        raise MediaError("该文件没有任何可用档位（可能不是视频或未转码）")

    kind, target = parse_quality(quality)

    if kind == "best":
        candidates = [m for m in medias if m["url"]] or medias
        # 同高度平局时优先非原始档（转码版更省空间，符合本工具定位）
        return max(candidates, key=lambda m: (m["height"], 0 if m["is_origin"] else 1))

    if kind == "origin":
        origin = ([m for m in medias if m["is_origin"]]
                  or [m for m in medias if not m["height"]])
        if not origin:
            raise MediaError("该文件没有标记为原始档的 medias 条目")
        return origin[0]

    # 1) 精确档位：必须挑「带链接」的那一条
    exact = [m for m in medias
             if m["height"] == target or m["label"].lower().startswith(f"{target}p")]
    exact_playable = [m for m in exact if m["url"]]
    if exact_playable:
        # 同分辨率有多档时优先默认档（is_default），否则保持原始顺序取第一个
        return next((m for m in exact_playable if m["is_default"]),
                    exact_playable[0])

    # 2) 降级到「不超过目标的最大可用档」。
    #    优先非原始档：原始档体积大，不该在用户请求具体清晰度时顶替。
    below = [m for m in medias if 0 < m["height"] <= target and m["url"]]
    non_origin_below = [m for m in below if not m["is_origin"]]
    if non_origin_below:
        return max(non_origin_below, key=lambda m: m["height"])
    if below and allow_origin_fallback:
        return max(below, key=lambda m: m["height"])
    if below:
        # 只有原始档不超过目标：也不静默返回，交给后面的报错/询问流程
        pass

    # 3) 兜底：取最小可用档，但默认排除原始档 ——
    #    请求具体高度时，绝不静默返回原始档顶替（那会让用户莫名下到超大文件）
    playable = [m for m in medias if m["url"] and not m["is_origin"]]
    if playable:
        return min(playable, key=lambda m: m["height"] or 10 ** 6)

    # 4) 只剩原始档：仅在调用方显式允许时才回退（UI 会先征求用户同意）
    if allow_origin_fallback:
        origins = [m for m in medias if m["url"] and m["is_origin"]]
        if origins:
            return origins[0]

    avail = available_summary(medias)
    if exact:
        raise MediaError(f"档位 {target}p 存在但没有可用链接（可能需要会员权限）。\n"
                         f"可用档位：{avail}")
    raise MediaError(f"没有 {target}p 档位。\n"
                     f"该文件可用档位：{avail}\n"
                     f"（可在「清晰度」页查看全部档位，或把清晰度改为 origin / best）")


def format_size(num_bytes) -> str:
    """把字节数格式化成可读文本"""
    try:
        n = float(num_bytes or 0)
    except (TypeError, ValueError):
        return "—"
    if n <= 0:
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return "—"