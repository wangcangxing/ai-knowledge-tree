#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build desktop distributions for the AI Knowledge Tree tool.

IMPORTANT: no user data is ever bundled. The exe contains only Python code.
On first run the app creates an empty library at ~/.pitfall-tree/ and lets the
user add their own pitfalls, then generates their own dashboard.html.

Outputs (under <repo>/release/):
  AITreePortable/AITree/       green portable folder, code only
  AITreeStandalone/AITree.exe  one-file exe, code only
  AITreePortable.zip           zip of the portable folder
  README.txt                   short usage notes

Requires: PyInstaller (缺失时会给出 pip 安装指引).
Inno Setup 6 is optional; 本脚本只产出 packaging/AITree.iss 所需的便携目录，
安装包编译需另行运行 iscc（脚本会检测并给出指引）。

用法:
  python packaging/build_desktop.py              完整构建
  python packaging/build_desktop.py --check      只打印依赖检测报告
  python packaging/build_desktop.py --gate-only  只对现有 release/ 跑零数据泄露门禁
"""
from __future__ import annotations

import sys
import zipfile
from datetime import datetime
from pathlib import Path

from build_common import (
    EXCLUDE_MODULES,
    RELEASE,
    ROOT,
    dependency_report,
    ensure_pyinstaller,
    find_inno_setup,
    inno_setup_hint,
    is_forbidden_name,
    pyinstaller_cmd,
    run,
)

PORTABLE = RELEASE / "AITreePortable"
STANDALONE = RELEASE / "AITreeStandalone"
BUILD = RELEASE / "build"
SPEC = RELEASE / "spec"
ENTRY = ROOT / "desktop.py"
UI_HTML = ROOT / "desktop_ui.html"

USAGE = __doc__


def run_pyinstaller(name: str, onefile: bool, distpath: Path) -> None:
    """调用 PyInstaller 打目录版/单文件版（公共参数见 build_common.pyinstaller_cmd）。"""
    distpath.mkdir(parents=True, exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    SPEC.mkdir(parents=True, exist_ok=True)
    cmd = pyinstaller_cmd(
        name=name,
        entry=ENTRY,
        distpath=distpath,
        workpath=BUILD,
        specpath=SPEC,
        onefile=onefile,
        extra_data=[(UI_HTML, ".")],
        excludes=EXCLUDE_MODULES,
    )
    run(cmd, cwd=ROOT)


def make_zip(source: Path, target: Path) -> None:
    """把 source 目录打成 zip（含顶层目录名），已存在则先删除。"""
    if target.exists():
        target.unlink()
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(source.parent))


def _inno_note() -> str:
    """README.txt 中关于安装包编译的说明（按本机 Inno Setup 检测结果生成）。"""
    iscc = find_inno_setup()
    if iscc:
        return (
            f"   已检测到 Inno Setup: {iscc}\n"
            "   编译安装包: iscc ..\\packaging\\AITree.iss\n"
            "   （输入源为 AITreePortable/AITree/，即上面的绿色便携版）"
        )
    return (
        "   本机未检测到 Inno Setup 6，因此未编译安装包。\n"
        "   下载安装: https://jrsoftware.org/isdl.php\n"
        "   安装后编译: iscc ..\\packaging\\AITree.iss（输入源 AITreePortable/AITree/）"
    )


def write_readme() -> None:
    """在 release/ 下写使用说明 README.txt。"""
    text = f"""AI 知识树桌面工具
生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

重要：程序内不包含任何知识库数据。
首次运行会在用户目录创建空库：~/.pitfall-tree/
用户自己添加坑点，程序自动生成自己的 dashboard.html。

1. 绿色便携版
   目录：AITreePortable/AITree/
   双击 AITree.exe 即可运行，程序文件不携带数据。

2. 单文件版
   文件：AITreeStandalone/AITree.exe
   只有一个 exe，同样不含数据。

3. 安装包脚本
   文件：../packaging/AITree.iss
{_inno_note()}

自检：
   AITree.exe --selftest
   （在临时目录创建空库 → 添加一条 → 查询 → 生成看板，不碰现有数据）
"""
    (RELEASE / "README.txt").write_text(text, encoding="utf-8")


def find_data_leaks() -> list[str]:
    """扫描 release/，返回违反零数据泄露门禁的相对路径列表。

    判定规则见 build_common.is_forbidden_name：
    索引/分类/看板文件名，以及任何形如 KB-*/OPT-*/KEIL-*.json 的记录文件。
    """
    leaks: list[str] = []
    if not RELEASE.is_dir():
        return leaks
    for path in RELEASE.rglob("*"):
        if path.is_file() and is_forbidden_name(path.name):
            leaks.append(path.relative_to(RELEASE).as_posix())
    return leaks


def verify_no_user_data() -> None:
    """构建后数据隔离门禁：release/ 中不得出现任何个人知识库文件。"""
    leaks = find_data_leaks()
    if leaks:
        raise SystemExit(f"[FAIL] data leak detected in release/: {', '.join(leaks[:10])}")
    print("[OK] data-isolation check passed: 0 user data files in release/", flush=True)


def main(argv: list[str]) -> int:
    if any(a in ("-h", "--help") for a in argv[1:]):
        print(USAGE)
        return 0
    if "--check" in argv[1:]:
        print(dependency_report())
        return 0
    if "--gate-only" in argv[1:]:
        verify_no_user_data()
        return 0

    ensure_pyinstaller()
    RELEASE.mkdir(parents=True, exist_ok=True)
    print("[..] building portable folder (code only)", flush=True)
    run_pyinstaller("AITree", False, PORTABLE)
    print("[..] building one-file exe (code only)", flush=True)
    run_pyinstaller("AITree", True, STANDALONE)
    print("[..] packaging portable zip", flush=True)
    make_zip(PORTABLE, RELEASE / "AITreePortable.zip")
    write_readme()
    verify_no_user_data()
    print("[OK] release artifacts ready under " + str(RELEASE), flush=True)
    if find_inno_setup() is None:
        print(inno_setup_hint(), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
