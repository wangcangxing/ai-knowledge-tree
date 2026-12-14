#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包脚本共享工具（零第三方依赖）。

build_desktop.py 与 build_sfx.py 共用：

  * PyInstaller 命令拼装与依赖检查（缺失时给出安装指引）；
  * Inno Setup 6 检测（缺失时给出下载/编译指引，仅编译安装包需要）；
  * 零数据泄露门禁的统一判定规则 —— 发布产物只含代码，
    绝不含 database/、taxonomy、dashboard 或任何知识库记录文件。

注意：本模块被 ``python packaging/build_xxx.py`` 以脚本方式导入，
依赖「脚本所在目录自动加入 sys.path」的行为，请勿改成包内相对导入。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RELEASE = ROOT / "release"
PACKAGING = Path(__file__).resolve().parent
ICON = PACKAGING / "aitree.ico"

#: 体积与隔离优化：这些第三方/测试模块不会被打进 exe。
EXCLUDE_MODULES: tuple[str, ...] = (
    "pytest",
    "unittest",
    "PyQt5",
    "PyQt6",
    "PySide6",
    "numpy",
    "pygame",
    "matplotlib",
    "scipy",
)

#: 零数据泄露门禁：禁止出现在任何发布产物中的文件名。
#: 取历史上各打包脚本规则的并集（含 baseline.json），只严不松。
FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "index.json",
        "taxonomy.json",
        "taxonomy.yaml",
        "dashboard.html",
        "baseline.json",
    }
)

#: 知识库记录文件命名前缀：database/records/<ID>.json。
RECORD_PREFIXES: tuple[str, ...] = ("KB-", "OPT-", "KEIL-")


def is_record_file(name: str) -> bool:
    """判断文件名是否形如知识库记录文件（如 ``DEMO-13.json``）。"""
    return name.lower().endswith(".json") and name.startswith(RECORD_PREFIXES)


def is_forbidden_name(name: str) -> bool:
    """零数据泄露门禁：该文件名是否禁止出现在发布产物中。"""
    return name in FORBIDDEN_NAMES or is_record_file(name)


def is_data_path(rel: str) -> bool:
    """相对路径（posix 风格）是否位于知识库数据目录内。"""
    return rel.startswith(("database/", "records/")) or "/records/" in rel


def has_webview() -> bool:
    """pywebview 是否可用（可用时 PyInstaller 需 --collect-all webview）。"""
    try:
        import webview  # noqa: F401

        return True
    except Exception:
        return False


def ensure_pyinstaller() -> None:
    """确认 PyInstaller 可用；缺失时给出安装指引并以 SystemExit 退出。"""
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        raise SystemExit(
            "[FAIL] 缺少构建依赖 PyInstaller。\n"
            "  安装: python -m pip install pyinstaller\n"
            "  安装完成后重新运行本脚本。"
        ) from None


def find_inno_setup() -> Path | None:
    """定位 Inno Setup 6 编译器 iscc.exe；未安装返回 None。"""
    which = shutil.which("iscc")
    if which:
        return Path(which)
    for env_var in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(env_var)
        if not base:
            continue
        candidate = Path(base) / "Inno Setup 6" / "iscc.exe"
        if candidate.is_file():
            return candidate
    return None


def inno_setup_hint() -> str:
    """Inno Setup 缺失时的安装/编译指引文案。"""
    return (
        "[--] 未检测到 Inno Setup 6（iscc.exe），跳过安装包编译。\n"
        "     下载地址: https://jrsoftware.org/isdl.php\n"
        "     安装后编译: iscc packaging\\AITree.iss\n"
        "     （脚本输入源为 release\\AITreePortable\\AITree\\，先运行 build_desktop.py）"
    )


def pyinstaller_cmd(
    name: str,
    entry: Path,
    distpath: Path,
    workpath: Path,
    specpath: Path,
    onefile: bool,
    extra_data: list[tuple[Path, str]],
    excludes: tuple[str, ...] = EXCLUDE_MODULES,
    clean: bool = False,
) -> list[str]:
    """拼装 PyInstaller 命令行（公共部分：图标、数据文件、排除模块、webview）。

    :param name: 产物名称（--name）。
    :param entry: 入口脚本路径。
    :param distpath: --distpath 输出目录。
    :param workpath: --workpath 中间目录。
    :param specpath: --specpath spec 文件目录。
    :param onefile: True 打单文件 exe，False 打目录版。
    :param extra_data: (源文件, 包内目标) 列表，拼成 --add-data。
    :param excludes: --exclude-module 列表，默认 EXCLUDE_MODULES。
    :param clean: 是否加 --clean（构建前清理缓存）。
    """
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--name",
        name,
        "--distpath",
        str(distpath),
        "--workpath",
        str(workpath),
        "--specpath",
        str(specpath),
    ]
    if clean:
        cmd.append("--clean")
    sep = os.pathsep
    for src, dest in extra_data:
        cmd.extend(["--add-data", f"{src}{sep}{dest}"])
    for mod in excludes:
        cmd.extend(["--exclude-module", mod])
    cmd.append("--onefile" if onefile else "--onedir")
    if ICON.is_file():
        cmd.extend(["--icon", str(ICON)])
    if has_webview():
        cmd.extend(["--collect-all", "webview"])
    cmd.append(str(entry))
    return cmd


def run(cmd: list[str], cwd: Path | None = None) -> None:
    """执行命令并透传输出；非零退出码即抛 SystemExit。"""
    print("[..] " + " ".join(str(c) for c in cmd), flush=True)
    proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd or ROOT))
    if proc.returncode != 0:
        raise SystemExit(f"command failed ({proc.returncode}): {cmd[0]}")


def dependency_report() -> str:
    """返回构建依赖检测报告（供 --check 选项使用，不触发实际构建）。"""
    lines = ["依赖检测:"]
    try:
        import PyInstaller

        lines.append(f"  [OK] PyInstaller {PyInstaller.__version__}")
    except ImportError:
        lines.append("  [--] PyInstaller 缺失 -> python -m pip install pyinstaller")
    iscc = find_inno_setup()
    if iscc:
        lines.append(f"  [OK] Inno Setup 6: {iscc}")
    else:
        lines.append("  [--] Inno Setup 6 未安装（可选，仅编译安装包需要）-> https://jrsoftware.org/isdl.php")
    lines.append(f"  [{'OK' if ICON.is_file() else '--'}] 图标文件: {ICON}")
    lines.append(f"  [{'OK' if has_webview() else '--'}] pywebview（可选，缺失时桌面版回退系统浏览器）")
    return "\n".join(lines)
