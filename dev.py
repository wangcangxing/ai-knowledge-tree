#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一开发入口（零第三方依赖）。

用法:
    python dev.py test        # 运行单元测试
    python dev.py verify      # 运行 verify.py 一致性校验
    python dev.py dashboard   # 生成可视化看板 viz.py
    python dev.py repair      # 修复数据 repair.py
    python dev.py selftest    # 运行 desktop.py --selftest 空库自检
    python dev.py all         # 依次执行 verify + test + selftest，任一失败即停

所有子命令通过 subprocess 调用现有脚本，透传输出与退出码。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _setup_console():
    """Windows 控制台编码兜底，避免中文/特殊字符抛 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _run(args, label):
    """执行子命令，返回退出码。args 为 (可执行文件, 参数...) 元组。"""
    print(f"[..] {label}: {' '.join(args)}")
    try:
        proc = subprocess.run(args, cwd=str(ROOT))
    except KeyboardInterrupt:
        print(f"[FAIL] {label}: 被用户中断")
        return 130
    code = proc.returncode
    mark = "OK  " if code == 0 else "FAIL"
    print(f"[{mark}] {label} (exit={code})")
    return code


def _py(script, *extra):
    """以当前解释器执行根目录下的脚本。"""
    return (sys.executable, str(ROOT / script), *extra)


def _require(script):
    """检查脚本是否存在，缺失则友好提示并返回 False。"""
    path = ROOT / script
    if not path.is_file():
        print(f"[FAIL] 找不到脚本: {script}")
        print(f"       期望路径: {path}")
        print("       该脚本可能尚未创建，请稍后再试或联系维护者。")
        return False
    return True


def cmd_test():
    return _run(
        (sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"),
        "test",
    )


def cmd_verify():
    if not _require("verify.py"):
        return 1
    return _run(_py("verify.py"), "verify")


def cmd_dashboard():
    if not _require("viz.py"):
        return 1
    return _run(_py("viz.py"), "dashboard")


def cmd_repair():
    if not _require("repair.py"):
        return 1
    return _run(_py("repair.py"), "repair")


def cmd_selftest():
    if not _require("desktop.py"):
        return 1
    return _run(_py("desktop.py", "--selftest"), "selftest")


def cmd_all():
    print("=== 依次执行: verify -> test -> selftest ===")
    code = cmd_verify()
    if code != 0:
        print("[FAIL] verify 未通过，已中止后续步骤")
        return code
    code = cmd_test()
    if code != 0:
        print("[FAIL] test 未通过，已中止后续步骤")
        return code
    code = cmd_selftest()
    if code != 0:
        print("[FAIL] selftest 未通过")
        return code
    print("[OK  ] all 全部通过")
    return 0


HELP = """ai-knowledge-tree 统一开发入口

用法:
  python dev.py <子命令>

子命令:
  test       运行单元测试 (unittest discover -s tests)
  verify     运行 verify.py 一致性校验
  dashboard  生成可视化看板 (viz.py)
  repair     修复数据 (repair.py)
  selftest   运行桌面版空库自检 (desktop.py --selftest)
  all        依次执行 verify + test + selftest，任一失败即停
  help       显示本帮助

无参数时显示本帮助。
"""

COMMANDS = {
    "test": cmd_test,
    "verify": cmd_verify,
    "dashboard": cmd_dashboard,
    "repair": cmd_repair,
    "selftest": cmd_selftest,
    "all": cmd_all,
}


def main(argv):
    _setup_console()
    if len(argv) < 2 or argv[1] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    cmd = argv[1]
    fn = COMMANDS.get(cmd)
    if fn is None:
        print(f"[FAIL] 未知子命令: {cmd}\n")
        print(HELP)
        return 2
    return fn()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
