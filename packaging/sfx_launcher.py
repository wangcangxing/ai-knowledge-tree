#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-extracting launcher for the AI Knowledge Tree portable build.

The exe embeds ``payload.zip`` (application code only, never user data).
On launch it extracts to ``<exe dir>/AITree`` (falling back to
``%LOCALAPPDATA%\\AITree`` when that location is read-only) and starts
``AITree.exe``.  Repeated launches with the same build skip extraction.

Build-time / test flags:
  --extract-only --target <dir>   extract and exit (no launch)

注意：本文件会被 PyInstaller 单独冻结成 exe，必须保持自包含，
不要 import 仓库里的其他模块（包括 build_common）。
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import zipfile
from pathlib import Path

APP_TITLE = "AI 知识树"
APP_DIR = "AITree"
APP_EXE = "AITree.exe"
MARKER = ".sfx-build"


def _msg(text: str, error: bool = False) -> None:
    """Windows 下弹消息框，其他平台（或弹窗失败）退化为控制台输出。"""
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(0, text, APP_TITLE, 0x10 if error else 0x40)
            return
        except Exception:
            pass
    print(text, file=sys.stderr if error else sys.stdout)


def _bundle_base() -> Path:
    """冻结运行时返回 PyInstaller 解压目录，源码运行时返回脚本所在目录。"""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def _payload() -> Path:
    """内嵌 payload.zip 的路径。"""
    return _bundle_base() / "payload.zip"


def _build_id() -> str:
    """读取内嵌 payload.version 的构建标识，读取失败返回 unknown。"""
    version_file = _bundle_base() / "payload.version"
    try:
        return version_file.read_text(encoding="utf-8").strip()
    except Exception:
        return "unknown"


def _writable(path: Path) -> bool:
    """探测目录是否可写（会实际创建目录并写一个临时文件）。"""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


def _target(argv: list[str]) -> Path:
    """确定解压目标目录：--target 优先，其次 exe 同级目录，最后 %LOCALAPPDATA%。"""
    if "--target" in argv:
        idx = argv.index("--target")
        if idx + 1 < len(argv):
            return Path(argv[idx + 1]).expanduser().resolve()
    beside = Path(sys.executable).resolve().parent / APP_DIR
    if _writable(beside):
        return beside
    fallback = Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_DIR
    if _writable(fallback):
        return fallback
    raise RuntimeError("找不到可写的解压目录。")


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    """解压前校验每个条目，拒绝逃逸出目标目录的非法路径（zip slip 防护）。"""
    root = dest.resolve()
    for info in zf.infolist():
        member = (dest / info.filename).resolve()
        if member != root and root not in member.parents:
            raise RuntimeError(f"压缩包包含非法路径：{info.filename}")
    zf.extractall(dest)


def _needs_extract(target: Path, build_id: str) -> bool:
    """已解压过且构建标识一致时跳过解压。"""
    exe = target / APP_EXE
    marker = target / MARKER
    if exe.is_file() and (target / "_internal").is_dir() and marker.is_file():
        try:
            return marker.read_text(encoding="utf-8").strip() != build_id
        except Exception:
            return True
    return True


def _passthrough_args(argv: list[str]) -> list[str]:
    """剔除启动器自身的 --target/--extract-only，其余参数原样透传给 AITree.exe。"""
    passthrough: list[str] = []
    skip_next = False
    for arg in argv[1:]:
        if skip_next:
            skip_next = False
            continue
        if arg == "--target":
            skip_next = True
            continue
        if arg == "--extract-only":
            continue
        passthrough.append(arg)
    return passthrough


def main(argv: list[str]) -> int:
    """解压（如需）并启动 AITree.exe；退出码：0 正常，2 缺载荷，3 缺主程序，4 权限失败，1 其他异常。"""
    try:
        payload = _payload()
        if not payload.is_file():
            _msg("安装包损坏：缺少 payload.zip，请重新下载。", error=True)
            return 2

        target = _target(argv)
        build_id = _build_id()
        marker = target / MARKER
        exe = target / APP_EXE

        if _needs_extract(target, build_id):
            with zipfile.ZipFile(payload) as zf:
                _safe_extract(zf, target)
            marker.write_text(build_id, encoding="utf-8")

        if "--extract-only" in argv:
            return 0

        if not exe.is_file():
            _msg(f"解压完成，但未找到 {APP_EXE}。目录：{target}", error=True)
            return 3

        passthrough = _passthrough_args(argv)
        if "--selftest" in passthrough:
            # CI / packaging check: wait for the child and propagate its exit code.
            return subprocess.run([str(exe), *passthrough], cwd=str(target)).returncode
        subprocess.Popen([str(exe), *passthrough], cwd=str(target), close_fds=True)
        return 0
    except PermissionError:
        _msg("无法写入目标目录，可能程序正在运行或目录只读。\n请关闭正在运行的 AI 知识树后重试。", error=True)
        return 4
    except Exception as exc:  # noqa: BLE001 - surface a readable dialog to end users
        _msg(f"启动失败：{exc}", error=True)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
