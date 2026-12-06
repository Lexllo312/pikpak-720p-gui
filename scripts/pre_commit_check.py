#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地 Git pre-commit 快速门禁脚本（纯标准库，秒级完成）。

检查项：
  1. 拦截误暂存的敏感文件（token / 本地配置 / .env / 日志）
  2. 运行 python main.py --selftest 导入与签名自检
  3. 运行 python tests/test_core.py 核心逻辑单元测试
"""

import os
import subprocess
import sys

FORBIDDEN_NAMES = {
    ".pikpak_token.json",
    ".pikpak_config.json",
    ".env",
}
FORBIDDEN_SUFFIXES = (".log", ".tmp", ".part", ".pikpak.resume.json")


def _check_staged_secrets() -> bool:
    try:
        out = subprocess.check_output(
            ["git", "diff", "--cached", "--name-only"],
            text=True, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return True
    bad = []
    for rel in out.splitlines():
        name = os.path.basename(rel.strip())
        if not name:
            continue
        if (name in FORBIDDEN_NAMES
                or name.startswith(".env.")
                or name.endswith(FORBIDDEN_SUFFIXES)):
            bad.append(rel.strip())
    if bad:
        print("[pre-commit] 拦截：检测到敏感/临时文件被暂存，请移出暂存区：")
        for item in bad:
            print(f"  - {item}")
        return False
    return True


def _run(cmd: list[str]) -> bool:
    print(f"[pre-commit] 运行：{' '.join(cmd)}")
    res = subprocess.run(cmd, check=False)
    return res.returncode == 0


def _preferred_python() -> str:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for rel in (os.path.join(".venv", "Scripts", "python.exe"),
                os.path.join(".venv", "bin", "python")):
        cand = os.path.join(root, rel)
        if os.path.exists(cand):
            return cand
    return sys.executable


def main() -> int:
    if not _check_staged_secrets():
        return 1
    py = _preferred_python()
    if not _run([py, "main.py", "--selftest"]):
        return 1
    if not _run([py, "tests/test_core.py"]):
        return 1
    print("[pre-commit] 全部检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
