# 通用软件工程避坑示例卡（Demo Pitfalls）

> 本文件仅包含 6 条通用软件工程避坑示例，不含任何个人路径、项目名或私有业务信息。
> 可通过 `python kb.py demo` 或 `python kb.py --root <dir> demo` 一键初始化可检索的示例知识库。

- **1 UTF-8 BOM 编码导致编译或解析失败**: 文本文件以 `utf-8-sig` 或带 BOM 头（`EF BB BF`）保存，导致编译器报错（如 `unprintable character`）、JSON/YAML 解析失败或 Shell 脚本首行 shebang 失效 → **怎么做**：统一使用无 BOM 的 `encoding="utf-8"` 读写源码与配置文件；检查前 3 字节是否为 `0xEF 0xBB 0xBF` 并剥离
- **2 Windows 控制台 GBK 编码导致 stdout 乱码或崩溃**: 在 Windows 终端默认代码页（cp936/GBK）下输出 emoji 或生僻 Unicode 字符，触发 `UnicodeEncodeError: 'gbk' codec can't encode character` → **怎么做**：入口处对 `sys.stdout`/`sys.stderr` 调用 `reconfigure(encoding="utf-8")`（带 `try/except` 兜底），CLI 关键状态标记优先使用纯 ASCII（`OK` / `FAIL`）
- **3 subprocess 调用命令时报 FileNotFoundError 或命中错误版本**: `subprocess.run(["tool", ...])` 在未激活虚拟环境、Windows `.cmd`/`.bat` 包装器或子进程 `PATH` 差异下找不到可执行文件或调用到系统旧版本 → **怎么做**：优先使用 `sys.executable` 调用 Python 模块（`[sys.executable, "-m", ...]`），外部命令先用 `shutil.which` 解析完整路径并显式传入 `env`
- **4 本地服务端口绑定失败或重启报端口被占用**: 服务监听 `0.0.0.0` 意外暴露到局域网，或进程异常退出后端口处于 `TIME_WAIT` 状态导致重启报 `Address already in use` → **怎么做**：本地开发/工具服务默认绑定 `127.0.0.1`，开启 `allow_reuse_address = True`（`SO_REUSEADDR`），并使用标准库 `socket` 探测可用端口或给出明确占用提示
- **5 Git 跨平台 LF/CRLF 换行符混用导致脚本执行失败**: Windows 下 `core.autocrlf=true` 将 Shell 脚本或配置转换为 `CRLF`，在 Linux 容器或 WSL 中运行报 `/bin/bash^M: bad interpreter` → **怎么做**：在仓库根目录配置 `.gitattributes`（如 `*.sh text eol=lf`、`*.py text eol=lf`），并在编辑器与 CI 中统一行尾检查
- **6 直接写文件导致异常中断后配置或索引被截断**: 使用 `open(path, "w")` 原地覆盖关键 JSON/YAML 时，若进程崩溃或磁盘异常会留下半截损坏文件 → **怎么做**：先将全部内容序列化到同目录临时文件并 `flush`/`fsync`，再用 `os.replace(tmp, target)` 原子替换，多文件更新配合写前快照回滚
