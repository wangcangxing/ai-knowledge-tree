#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build a self-extracting portable EXE for the AI Knowledge Tree tool.

Guarantees:
  * the payload contains application code only (no database/, taxonomy,
    dashboard.html, baseline.json or any record file);
  * a data-isolation gate scans both the payload and the final EXE for
    sample user titles before anything is published;
  * the result is a single double-clickable EXE that extracts the portable
    app next to itself and launches it.

Output (release/dist-<date>/):
  AITree-Portable-SFX.exe
  README.txt
  LICENSE.txt
  SHA256SUMS.txt

用法:
  python packaging/build_sfx.py          完整构建
  python packaging/build_sfx.py --check  只打印依赖检测报告
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from build_common import (
    EXCLUDE_MODULES,
    ROOT,
    dependency_report,
    ensure_pyinstaller,
    is_data_path,
    is_forbidden_name,
    pyinstaller_cmd,
    run,
)

RELEASE = ROOT / "release"
STAMP = datetime.now().strftime("%Y%m%d-%H%M%S")
BUILD = RELEASE / "sfx-build" / STAMP
SRC_STAGE = BUILD / "src"
APP_DIR = BUILD / "app" / "AITree"
PAYLOAD = BUILD / "payload.zip"
LAUNCHER = ROOT / "packaging" / "sfx_launcher.py"
DIST = RELEASE / f"dist-{datetime.now().strftime('%Y%m%d')}"

#: 打进 exe 的纯代码文件（白名单，绝不包含数据文件）。
CODE_FILES = ["desktop.py", "desktop_ui.html", "kb.py", "mcp_server.py", "viz.py", "harvest.py", "kbtokens.py"]

USAGE = __doc__


def git_rev() -> str:
    """返回当前 git 短哈希（脏工作区追加 -dirty）；非 git 环境返回 unknown。"""
    try:
        rev = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
        dirty = subprocess.run(["git", "diff", "--quiet"], cwd=ROOT).returncode != 0
        return rev + ("-dirty" if dirty else "")
    except Exception:
        return "unknown"


def build_id() -> str:
    """生成形如 1.0.0-<时间戳>-<git 哈希> 的构建标识。"""
    return f"1.0.0-{STAMP}-{git_rev()}"


def stage_sources() -> None:
    """把 CODE_FILES 白名单复制到临时目录，物理上隔离数据目录。"""
    if SRC_STAGE.exists():
        shutil.rmtree(SRC_STAGE)
    SRC_STAGE.mkdir(parents=True)
    for name in CODE_FILES:
        src = ROOT / name
        if not src.is_file():
            raise SystemExit(f"missing source file: {src}")
        shutil.copy2(src, SRC_STAGE / name)


def pyinstaller_inner(version: str) -> None:
    """先把应用本体打成目录版 AITree/（作为 SFX 的载荷）。"""
    cmd = pyinstaller_cmd(
        name="AITree",
        entry=SRC_STAGE / "desktop.py",
        distpath=APP_DIR.parent,
        workpath=BUILD / "work-inner",
        specpath=BUILD / "spec-inner",
        onefile=False,
        extra_data=[(SRC_STAGE / "desktop_ui.html", ".")],
        excludes=EXCLUDE_MODULES,
        clean=True,
    )
    run(cmd, cwd=SRC_STAGE)


def pyinstaller_sfx(version: str, out_dir: Path) -> Path:
    """再把 sfx_launcher + payload.zip 打成单文件自解压 exe，返回 exe 路径。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = pyinstaller_cmd(
        name="AITree-Portable-SFX",
        entry=LAUNCHER,
        distpath=out_dir,
        workpath=BUILD / "work-sfx",
        specpath=BUILD / "spec-sfx",
        onefile=True,
        extra_data=[(PAYLOAD, "."), (BUILD / "payload.version", ".")],
        excludes=("tkinter", "pytest", "unittest"),
        clean=True,
    )
    run(cmd, cwd=ROOT)
    exe = out_dir / "AITree-Portable-SFX.exe"
    if not exe.is_file():
        raise SystemExit("SFX exe was not produced")
    return exe


def write_docs(version: str) -> None:
    """在应用目录内写 VERSION/README/LICENSE 三个随包文档。"""
    (APP_DIR / "VERSION.txt").write_text(
        f"AI 知识树 portable build\nbuild: {version}\nbuilt: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        "contains: application code only, no knowledge-base data\n",
        encoding="utf-8",
    )
    (APP_DIR / "README.txt").write_text(
        """AI 知识树（便携版）

这是一个本地知识库工具：记录、检索、可视化你自己的“踩坑/解法”卡片。
程序本身不包含任何人的知识库数据。

第一次运行
  1. 双击本目录的 AITree.exe。
  2. 程序会在你的用户目录创建空库：~/.pitfall-tree/
  3. 在界面里新建分类、添加自己的条目即可；看板会自动生成。

数据在哪
  ~/.pitfall-tree/database/index.json
  ~/.pitfall-tree/database/records/<ID>.json
  ~/.pitfall-tree/dashboard.html
  删除这个目录就等于清空数据；卸载程序不会自动删除它。

只想要单文件版
  分发目录里的 AITree-Portable-SFX.exe 会自动解压并启动，不需要安装。
  也可以把本目录整体拷到 U 盘，双击 AITree.exe 直接运行。

系统要求
  Windows 10/11 x64；使用系统自带的 Edge WebView2（Win11 默认已装）。
  若 WebView2 不可用，程序会回退到系统浏览器打开本地页面。

注意
  本程序未做代码签名，Windows SmartScreen 可能提示“未知发布者”。
  选择“更多信息 -> 仍要运行”即可。程序只监听 127.0.0.1。
""",
        encoding="utf-8",
    )
    license_src = ROOT / "LICENSE"
    if not license_src.is_file():
        raise SystemExit(f"missing LICENSE file: {license_src}")
    shutil.copy2(license_src, APP_DIR / "LICENSE.txt")


def make_payload() -> None:
    """把应用目录打成 payload.zip（posix 路径，最高压缩级别）。"""
    if PAYLOAD.exists():
        PAYLOAD.unlink()
    with zipfile.ZipFile(PAYLOAD, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(APP_DIR.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(APP_DIR).as_posix())


# ---------------------------------------------------------------------------
# 零数据泄露门禁（三层）：
#   1. check_tree_no_data      按文件名/路径扫描应用目录；
#   2. payload 条目白名单校验  zip 内不得出现数据文件；
#   3. 内容扫描                用真实库标题的字节序列扫应用目录与最终 exe。
# ---------------------------------------------------------------------------


def check_tree_no_data(root: Path) -> list[str]:
    """门禁第 1 层：按文件名与路径扫描目录树，返回违规的相对路径列表。

    判定规则见 build_common.is_forbidden_name / is_data_path。
    """
    problems: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if is_forbidden_name(path.name) or is_data_path(rel):
            problems.append(rel)
    return problems


def check_payload_entries(names: list[str]) -> list[str]:
    """门禁第 2 层：检查 payload.zip 条目名，返回违规条目列表。"""
    return [n for n in names if is_forbidden_name(Path(n).name) or is_data_path(n)]


def sample_titles(n: int = 12) -> list[str]:
    """从真实知识库取 n 条足够长的标题，作为内容扫描的探针。"""
    index_file = ROOT / "database" / "index.json"
    if not index_file.is_file():
        return []
    data = json.loads(index_file.read_text(encoding="utf-8"))
    titles: list[str] = []
    for entry in data.values():
        title = str(entry.get("title", "")).strip()
        if len(title) >= 8 and title not in titles:
            titles.append(title)
        if len(titles) >= n:
            break
    return titles


def scan_bytes_for(path: Path, needles: list[str]) -> list[str]:
    """在单个文件的字节流里查找探针文本（utf-8 / utf-16-le 两种编码）。"""
    data = path.read_bytes()
    hits: list[str] = []
    for needle in needles:
        for encoding in ("utf-8", "utf-16-le"):
            if needle.encode(encoding) in data:
                hits.append(needle)
                break
    return hits


def scan_tree_for_text(root: Path, needles: list[str]) -> list[tuple[str, str]]:
    """门禁第 3 层：在整个目录树里查找探针文本，返回 (相对路径, 命中探针) 列表。"""
    hits: list[tuple[str, str]] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        for needle in needles:
            if needle.encode("utf-8") in data or needle.encode("utf-16-le") in data:
                hits.append((path.relative_to(root).as_posix(), needle))
    return hits


def sha256(path: Path) -> str:
    """流式计算文件的 SHA-256 十六进制摘要。"""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str]) -> int:
    if any(a in ("-h", "--help") for a in argv[1:]):
        print(USAGE)
        return 0
    if "--check" in argv[1:]:
        print(dependency_report())
        return 0

    ensure_pyinstaller()
    version = build_id()
    print(f"[..] build id: {version}", flush=True)

    stage_sources()
    pyinstaller_inner(version)
    if not (APP_DIR / "AITree.exe").is_file():
        raise SystemExit("inner AITree.exe missing")
    write_docs(version)

    problems = check_tree_no_data(APP_DIR)
    if problems:
        raise SystemExit(f"[FAIL] forbidden data files in app dir: {problems[:10]}")
    print("[OK] app dir contains no database/taxonomy/dashboard files", flush=True)

    make_payload()
    with zipfile.ZipFile(PAYLOAD) as zf:
        names = zf.namelist()
    bad = check_payload_entries(names)
    if bad:
        raise SystemExit(f"[FAIL] payload contains forbidden entries: {bad[:10]}")
    print(f"[OK] payload.zip: {len(names)} files, {PAYLOAD.stat().st_size:,} bytes, no data files", flush=True)

    (BUILD / "payload.version").write_text(version, encoding="utf-8")
    DIST.mkdir(parents=True, exist_ok=True)
    exe = pyinstaller_sfx(version, DIST)

    # 数据泄露门禁第 3 层：用真实库里的标题做内容扫描
    needles = sample_titles()
    tree_hits = scan_tree_for_text(APP_DIR, needles)
    if tree_hits:
        raise SystemExit(f"[FAIL] user content found in app tree: {tree_hits[:5]}")
    exe_hits = scan_bytes_for(exe, needles)
    if exe_hits:
        raise SystemExit(f"[FAIL] user content found in SFX exe: {exe_hits[:5]}")
    print(f"[OK] content scan: {len(needles)} real titles absent from app tree and SFX exe", flush=True)

    shutil.copy2(APP_DIR / "README.txt", DIST / "README.txt")
    shutil.copy2(APP_DIR / "LICENSE.txt", DIST / "LICENSE.txt")
    dist_files = [exe, DIST / "README.txt", DIST / "LICENSE.txt"]
    (DIST / "SHA256SUMS.txt").write_text(
        "".join(f"{sha256(p)}  {p.name}\n" for p in dist_files), encoding="utf-8"
    )
    print(f"[OK] dist ready: {DIST}", flush=True)
    print(f"     {exe.name}: {exe.stat().st_size:,} bytes", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
