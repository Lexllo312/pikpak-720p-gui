# -*- coding: utf-8 -*-
"""Windows 高 DPI 感知。

Tkinter 默认不是 DPI 感知程序：在 125% / 150% 缩放下，
窗口会被系统位图拉伸，导致字体发虚、控件模糊。
在创建 Tk 根窗口之前调用 enable_dpi_awareness() 可解决。
"""

import sys

_ALREADY = False


def enable_dpi_awareness():
    """开启 DPI 感知；非 Windows 或已开启时静默返回。

    返回缩放因子（如 1.25 表示 125%）。
    """
    global _ALREADY
    if _ALREADY or not sys.platform.startswith("win"):
        return 1.0
    _ALREADY = True
    try:
        import ctypes
        # Process_Per_Monitor_DPI_Aware = 2（Win8.1+）
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
        return get_scaling()
    except Exception:
        return 1.0


def get_scaling() -> float:
    """读取系统 DPI 缩放因子（1.0 = 100%）"""
    try:
        import ctypes
        hdc = ctypes.windll.user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)   # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(0, hdc)
        return max(dpi / 96.0, 1.0)
    except Exception:
        return 1.0


def screen_size():
    """返回 (宽, 高) 的逻辑像素尺寸（已按缩放折算）"""
    try:
        import ctypes
        u = ctypes.windll.user32
        w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        s = get_scaling()
        return int(w / s), int(h / s)
    except Exception:
        return (1920, 1080)
