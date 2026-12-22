中文 | [English](README_EN.md)

# ai-knowledge-tree

把跨项目坑点记录采集、分类、压成"超低 token 卡片"，给 AI 编码代理开工前查一句话——**同一条坑不踩第二次**。

> 默认文本查询硬上限 **< 100 tokens**（`compact_single <= 85`、`compact_multi <= 32`）；支持 CLI、`stdio / Streamable HTTP MCP`、离线交互图谱看板（含 Graph HUD）与桌面端工作台。核心运行**零第三方依赖**（纯 Python 标准库）。

---

## 界面预览

### 桌面端工作台 & 交互看板

![Workbench](docs/screenshots/workbench.png)

### 力导向图谱视图（Graph HUD）

![Graph HUD](docs/screenshots/graph-hud.png)

---

## 1. 它解决什么问题

AI 编码代理的失败模式是固定的：遇到编码报错、依赖冲突、构建失败，从零开始猜、试、再猜，同一个错误在不同项目里被重复解决多次，每次都要重新烧一遍上下文。

这个库把"已经解决过的问题"变成一次查询：

| 没有这个库 | 有这个库 |
|---|---|
| 读源码/日志/搜索引擎，几百到几千 tokens 换来一个猜测 | `python kb.py "BOM"` → < 100 tokens 拿到"触发 + 解法 + 验证" |
| 同一个坑在不同项目各修一遍 | 卡片按 领域 / 技术栈 / 分类 归档，跨项目复用 |
| 经验散落在各项目文档里，没人读 | 一份索引 + 一份离线看板，人和代理查同一份数据 |

不是文档站，是**检索层**：输出短到可以直接塞进系统提示或工具返回。

---

## 2. 10 秒初始化演示数据 & 30 秒上手

克隆仓库后，无需任何个人数据即可用 `demo` 子命令在 10 秒内初始化一套示例知识库（`DEMO-1` ~ `DEMO-6`），立刻体验检索、看板与 Graph HUD：

```bash
cd /path/to/ai-knowledge-tree

# 10 秒初始化演示库（写入 database/、taxonomy.json/.yaml 并生成 dashboard.html）
python kb.py demo
# 如需写入指定目录，可配合 --root：
# python kb.py --root ~/.pitfall-tree demo
```

常用 CLI 查询与维护命令：

```bash
python kb.py "BOM"                                   # 单参数即默认查询（最常用的写法）
python kb.py query "OOM" --top 3                     # 显式指定条数（1/2/3）
python kb.py query "BOM" --tech sample_stack         # 限定技术栈（也接受技术栈名或源项目名）
python kb.py query "BOM" --domain general_engineering  # 限定领域
python kb.py query "BOM" --json                      # 单行机读 JSON；显式结构化 API，不受文本 <100 tokens 预算约束
python kb.py get DEMO-1                              # 按 ID 取卡片（紧凑版）
python kb.py get DEMO-1 --full                       # 按 ID 取完整 JSON
python kb.py list                                    # 列领域 → 技术栈 → 条数（加 --categories 显示 tech_id/category_id）
python kb.py update DEMO-1 --add-aliases "EFBBBF"    # 细粒度更新字段或追加别名，重算 compact
python kb.py export -o bundle.json                   # 导出便携 JSON Bundle（或 --format md）
python kb.py import bundle.json --on-conflict skip   # 导入并合并（skip / overwrite / rename）
python kb.py delete DEMO-99                          # 原子删除一条卡片并同步索引、分类树与看板
```

> 英文代理接入契约见 [`AGENTS_EN.md`](AGENTS_EN.md)；下载便携包 `AITree-Portable-SFX.exe` 时如遇 Windows SmartScreen 提示，可对照 Release 附件 `SHA256SUMS.txt`（参见 [`SECURITY.md`](SECURITY.md)）校验哈希。

看面板（含分类浏览与 Graph HUD 力导向图谱），二选一：

- **离线**：在资源管理器里双击 `dashboard.html`（自包含单文件，零外部资源，断网也能开）。
- **实时**：本地服务，改完数据刷新页面就自动跟随。

```bash
python viz.py --serve --port 8765
# 浏览器打开 http://127.0.0.1:8765/
```

新增一条手工卡片（写进 records + index + taxonomy 三层，并自动重生成 `dashboard.html`）：

```bash
python kb.py add --title "xxx 报错" --trigger "..." --action "..." --verify "..." \
  --tech sample_stack --category general
# --tech 必须配 --category；漏了会直接报错并列出该 tech 下可用的分类
```

### MCP 接入（Claude Code / Codex / Cursor / Antigravity）

内置零第三方依赖的 MCP 服务端（`mcp_server.py`，支持 `stdio` 与 `Streamable HTTP` 两种传输模式，暴露 `kb_query`、`kb_get`、`kb_list`、`kb_add`、`kb_delete`、`kb_create_category` 6 个工具）：

```bash
# stdio 模式（推荐，随用随起）
python mcp_server.py --root /path/to/ai-knowledge-tree

# Streamable HTTP 模式（默认端点 http://127.0.0.1:8766/mcp）
python mcp_server.py --http --port 8766
```

完整的使用示例见 [`examples/`](examples/)：[`query-in-agent.md`](examples/query-in-agent.md) 演示一次报错的完整检索流程（查 → 取全卡 → 照修 → 照验证），[`hook-example.md`](examples/hook-example.md) 演示把 `kb.py` / `verify.py` 挂进 agent loop、pre-commit 与 CI，[`mcp-and-cli.md`](examples/mcp-and-cli.md) 提供 **Claude Code / Codex / Cursor / Antigravity** 的 stdio 与 Streamable HTTP MCP 接入配置及 `--root` / `AITree.exe cli` 用法。

---

## 2.5 跨平台源码运行与桌面端安装

### 环境要求

- **Python >= 3.10**（macOS / Linux / Windows 通用）
- **核心 CLI / MCP / 离线看板 / 采集与校验**：**零第三方依赖**，仅用 Python 标准库即可直接运行。
- **桌面工作台（可选）**：依赖 `pywebview`、`PyQt5`、`PyQtWebEngine`（打包还需要 `pyinstaller`），定义在 [`pyproject.toml`](pyproject.toml) 与 [`requirements-desktop.txt`](requirements-desktop.txt)。

### 源码安装（macOS / Linux / Windows）

```bash
git clone https://github.com/<your-org>/ai-knowledge-tree.git
cd ai-knowledge-tree

# 方式 A：零依赖直接运行 CLI / MCP / 看板（推荐）
python3 kb.py demo          # macOS / Linux
# python kb.py demo         # Windows

# 方式 B：以可编辑模式安装（注册 aitree-kb / aitree-mcp / aitree-viz 命令）
pip install -e .

# 方式 C：安装含桌面端工作台的完整可选依赖
pip install -e ".[desktop]"
# 或直接安装桌面端依赖清单：
# pip install -r requirements-desktop.txt
```

> **Windows 提示**：若系统同时装有多个 Python 或 MSYS2，请确认 `python` 指向官方 Python 3.10+（或显式使用 `py -3`）。桌面端在 Windows 上优先调用 Edge WebView2，在 macOS / Linux 上通过 `pywebview` + QtWebEngine 渲染，缺省时自动回退到系统默认浏览器。

### 桌面版与打包（空壳工具，不分发任何数据）

```bash
python desktop.py              # 启动桌面工作台
python desktop.py --selftest   # 无界面自检
python packaging/build_desktop.py
```

打包产物位于 `release/`：绿色目录版、单文件可执行程序、便携 zip，以及 `packaging/AITree.iss` 安装包脚本。

关键点：**打包产物只含代码，不含任何知识库数据**。首次运行会在 `~/.pitfall-tree/` 建一个空库，支持自建分类、增删改查坑点、完整卡片预览、Graph HUD 交互图谱与一键复制解法/验证命令，并自动生成个人 `dashboard.html`；打包脚本内置零数据泄露门禁校验。安装包脚本需要本机有 Inno Setup 6 才能编译；本机未安装时只产出 `.iss` 脚本。

---

## 3. 它长什么样

`python kb.py "BOM"` 的示例输出形态：

```text
[DEMO-1] 源文件带 UTF-8 BOM
触发: 编译器把 BOM 前三字节当成不可打印字符
解法: 源文件一律无 BOM 写入
验证: 核对前 3 字节不是 EF BB BF
```

四行固定结构：`[ID] 标题` / `触发` / `解法` / `验证`。各段为压进 token 预算而截断，**原文完整字段在 `database/records/DEMO-1.json`**（`trigger_conditions` / `solutions` / `verification_commands`）。

每条卡片存两种压缩形态：

| 字段 | 用途 | 预算 | 形态 |
|---|---|---|---|
| `compact_single` | 单条命中，`kb.py get` / 只搜到 1 条 | ≤ 85 tokens | 四行、带完整"验证"段 |
| `compact_multi` | 多条命中时的列表项 | ≤ 32 tokens | 一行 `[ID] 标题: 解法首句` |

多条命中时就是列表：

```text
1. [DEMO-13] 显存 OOM 排查: 先降 batch size
2. [DEMO-21] 共享显存阈值: 关注实际占用上限
3. [DEMO-12] 帧采样内存控制: 限制并发解码数
```

---

## 4. 数据从哪来（多项目采集配置）

```text
<workspace>/<project>/执行报告-已知坑点.md
        │  python harvest.py（解析 → 分类 → 压缩，非破坏性重建）
        ├──> database/records/<ID>.json     每张卡的完整体
        ├──> database/index.json            检索索引（ID → 紧凑条目）
        └──> taxonomy.json ──派生──> taxonomy.yaml
                     │
                     └── python viz.py（只读 records/index/taxonomy）
                                   │
                                   └──> dashboard.html
```

源条目格式固定为 `- **<N> <标题>**: <触发> → **怎么做**：<解法>`。

### 多项目采集配置（`local_projects.example.json`）

仓库内置模板 [`local_projects.example.json`](local_projects.example.json)。如需采集本机多个项目的坑点文档，将其复制为 `local_projects.json`（已加入 `.gitignore`，不会入库）并填入你自己的本地项目目录、ID 前缀与默认分类映射：

```bash
cp local_projects.example.json local_projects.json   # macOS / Linux
# copy local_projects.example.json local_projects.json  # Windows
```

`harvest.py` 会优先读取 `local_projects.json`，也可在 `harvest.py :: PROJECT_CONFIGS` 中配置默认项目映射。

库内条数 ≠ 源条目数：源文件里有多少条，只决定"从源里采到多少"；`kb.py add` 的手工卡、被合并归档的卡只存在于库里。所以两边对不上是**正常业务状态**，不是 bug。

### 重跑 `harvest.py` 会发生什么

`harvest.py` 是**非破坏性全量重建**，不是"从零删库重写"：

1. 只覆盖本次从源文件解析到的 record；已存在但本次没解析到的记录标记为 `preserved`，**文件原样保留、绝不删除**；
2. taxonomy 以现有 `taxonomy.json` 为底增量重建：先挂解析结果，再按 record 自带锚点或原挂载位置回挂 preserved；
3. index 统一从 record 重建；`expected_count` 只是历史提示，默认不一致只 WARN，`--strict` 才硬失败；
4. 写盘前校验 ID 唯一性与四向计数，JSON 采用临时文件 + `os.replace` 原子替换。

推荐重跑顺序（harvest 后 repair 会把 preserved 的声明元数据同步到实际挂载位置）：

```bash
python harvest.py
python repair.py --apply    # 挂载对账 + 元数据同步 + 重派生 taxonomy.yaml
python viz.py               # 重生成 dashboard.html
python verify.py            # 六段全绿才算完成
```

只想改一条卡片时用 `kb.py add`，不必重跑 harvest。`python harvest.py --check` 可只读查看「源有库没有 / 库有源没有」。

---

## 5. 目录结构

| 路径 | 职责 |
|---|---|
| `harvest.py` | 采集器：解析已配置项目的源 md → 分类 → 压缩 → 写 records / index / taxonomy.json / taxonomy.yaml；含 `distill_*`、`natural_entry_key`、`sort_taxonomy_entries`、`write_taxonomy_yaml` 供别处复用 |
| `kb.py` | CLI：`demo` / `query` / `get` / `list [--categories]` / `add` / `delete` / `mount`；写操作均原子落盘并自动重生成面板 |
| `mcp_server.py` | 零依赖 MCP 服务端：支持 `stdio` 与 `Streamable HTTP`，暴露 6 个工具供 AI 编码代理调用 |
| `verify.py` | 一致性验收：源解析回归 + 四向自洽 + compact 预算 + 查询准确性 + token 上限 + 工作区隔离 |
| `viz.py` | 面板生成器：默认导出单文件 `dashboard.html`（含 Graph HUD）；`--serve` 起本地实时服务（同源轮询指纹自动刷新） |
| `repair.py` | 数据修复：孤儿 / 幽灵 / 重复挂载 / 元数据漂移 / 总数不符；默认 dry-run，`--apply` 才写；`--regen-compacts` 可重生成超预算 compact，正文不改 |
| `kbtokens.py` | 全工程唯一的 token 计量与裁剪实现（严格口径 / 保守口径 / 二分截断） |
| `dev.py` | 统一入口：`python dev.py <test｜verify｜dashboard｜repair｜selftest｜all>`（子命令见 `python dev.py help`） |
| `desktop.py` | 桌面工作台：建空库、自建分类、增删改查坑点、完整卡片查看与一键复制、生成个人看板；不随程序分发任何数据 |
| `pyproject.toml` | PEP 621 项目元数据、可选桌面依赖 `[desktop]` 与 `aitree-*` CLI 入口点 |
| `requirements-desktop.txt` | 桌面端运行与打包所需的可选依赖清单 |
| `local_projects.example.json` | 多项目采集配置模板（复制为 `local_projects.json` 使用，不入库） |
| `packaging/` | 桌面版构建脚本与 Inno Setup 安装包脚本；产物写到被忽略的 `release/` |
| `taxonomy.json` | 分类树权威数据：领域 → 技术栈 → 分类 → 挂载的 ID 列表；含 `total_entries` |
| `taxonomy.yaml` | `taxonomy.json` 的**派生**可读镜像；禁止手改，由 `write_taxonomy_yaml` 生成 |
| `database/index.json` | 检索索引：`ID → 12 字段紧凑条目`（含两个 compact 字段），启动即载入内存 |
| `database/records/<ID>.json` | 完整卡片：20 字段，含 `raw` 原文 |
| `dashboard.html` | `viz.py` 产物：内联 CSS/JS/数据，零外部资源，双击即用 |
| `baseline.json` | 回归基线：每项目源条目数 + 合计 + taxonomy 形状 + 容器根白名单；`python verify.py --update-baseline` 重建 |
| `tests/` | 单元/端到端测试：harvester 解析、kb 排名与 add、demo、token 预算、e2e、viz |
| `docs/screenshots/` | README 界面预览截图（`workbench.png` 与 `graph-hud.png`） |
| `执行报告-*.md` | 工程自身的踩坑表与变更流水（仅本地留痕，已由 `.gitignore` 忽略，不入库） |
| `_archive/` | 历史备份与旧版本归档（已忽略，不进入 git） |

---

## 6. 验证怎么跑

```bash
python verify.py                     # 全量
python verify.py --stage 2           # 只跑某一段
python verify.py --update-baseline   # 源文件真的新增了条目后，重建 baseline.json
python dev.py all                    # verify → test → selftest，任一失败即停
```

| 阶段 | 查什么 | 失败通常意味着 |
|---|---|---|
| 1. 源解析回归 | 用 `harvest` 的解析器现算每个源项目条目数，与 `baseline.json` 逐项比对 | 源文件真的变了（重建基线）或解析器退化（修 `harvest.py`） |
| 2. 数据自洽 | records 文件数 == index 键数 == taxonomy 挂载数 == `total_entries`；无孤儿/幽灵/重复挂载；record 声明位置 == 实际唯一挂载；必需字段齐全 | `harvest` 与 `kb.py add` 谁漏写了某一层，跑 `repair.py` |
| 3. compact 预算 | 全库 `compact_single` ≤ 85、`compact_multi` ≤ 32（保守口径） | 压缩规则或某条数据超限 |
| 4. 查询准确性 | 固定查询必须命中预期 ID 或关键词 | 索引/别名/排名规则坏了 |
| 5. token 上限 | 批量查询逐条用**严格口径**量，必须 < 100 tokens | 预算截断失效 |
| 6. 工作区隔离 | 容器根目录无本工程产物 | 有人往父目录写了文件 |

---

## 7. 设计约束（以及为什么）

- **核心零第三方依赖**。只用标准库：目标机器上 `python` 可能没有 pip，装了 pip 的环境也常常没网。`tiktoken` 只是可选加速器，缺失时自动降级为公式估算，结果只差几个 token，不影响契约。
- **单文件离线 HTML**。`dashboard.html` 内联全部 CSS/JS/数据（`window.KB_DATA`），没有任何 CDN、字体、图片外链。理由：要能拷给别人双击就开，不依赖能不能上网。`viz.py` 自带外部引用自检，`external_refs` 必须为 0。
- **token 预算是产品契约，不是优化**。默认文本输出要直接进模型上下文：单卡 ≤ 85、多卡每项 ≤ 32、整体 < 100。`--json` 是显式机读 API，输出合法单行 JSON，**豁免文本预算**；`get --full` 同样不受文本预算约束。预算写进测试与 `verify.py` 双重看守。
- **不再手写"期望条数"**。见 `ARCHITECTURE.md` 第 4 节：同一个总数曾在 4 个文件里各写一份，源文件一涨就要人工同步 4 处，最后全部失真、`verify.py` 长期红着。现在源侧用 `baseline.json` 做回归比对，库侧只查自洽性，条数不设上限。
- **非破坏性工具默认值**。`repair.py` 默认 dry-run；`viz.py` 只读数据；`harvest.py` 保留未解析到的记录、写盘前校验、JSON 原子替换。任何会自动改数据的动作都要显式开关。

---

## 8. 踩坑史精选

从真实工程实践里挑的 9 条，都是实际发生过的（最后一条是结构性教训，规则见 `ARCHITECTURE.md` 第 4 节）：

| 坑 | 后果 |
|---|---|
| **Form Feed 控制符拆行**：`str.splitlines()` 把 `\x0c` 当换行 | 条目在页分隔符处被拆成两条/半条，标题与正文错位；改用 `readlines()` / `split("\n")` |
| **UTF-8 BOM 触发编译误报**：部分编译器把 BOM 三字节当不可打印字符 | 源文件一存就编不过，排查方向全错；必须无 BOM 写入并在构建前剥离 `EF BB BF` |
| **标题里的 `*` 打断正则**：`8*1024`、`*.pt`、`fa-*` | 用 `[^*]+` 抓标题会截断，该条直接丢失；必须非贪婪 `.+?` 并以 `[：:]` 锚定 |
| **compact 上限与测试契约不一致**：生成侧 90/90，测试断言 85/32 | 54 条卡片"生成时合规、验收时超限"，测试永远修不好；最后批量重生成 compact 才对齐 |
| **同一总数硬编码 4 处**：`harvest.expected_count`、`verify.EXPECTED_PROJECT_COUNTS`、`EXPECTED_DB_ENTRIES`、`tests` 同类常量 | 源文件涨了要人工同步 4 个地方，漏一个就红；`verify.py` 曾长期 exit 1，数字互相矛盾 |
| **并行测试污染真库**：测试进程把临时卡写进工程 `database/` | index 与挂载数不一致，只能从备份还原；写库测试此后一律在系统临时目录沙箱运行 |
| **重跑 harvest 覆盖手工卡**：旧版全量重建只认源文件 | 手工卡从 index/taxonomy 里消失变成孤儿，源里已删但库里要留的条目直接丢；现改为 preserved 原样保留 + 增量回挂，harvest 后再跑 `repair.py --apply` 同步元数据 |
| **面板指纹只取最新 mtime**：`--serve` 用 `max(mtime)` 判断变更 | 改一张旧卡片不触发刷新，页面显示陈旧数据且没有任何报错；改为全文件 `mtime_ns` 之和 + 大小之和 |
| **孤儿条目没有归属分类**：条目写进 records/index，却没挂到分类树上 | 查询能命中但分类浏览里永远找不到它；修复时需挂入对应分类。结构数字是显式决策（要写理由），数据条数是演化产物（不许钉死） |

另有一条不算"坑"但值得记的：token 计量曾在 `harvest` / `kb` / `verify` 各抄一份、口径互不相同（保守 / 严格 / 另一套公式），同一张卡在三处量出三个数——这正是 `kbtokens.py` 被抽出来的原因。

---

## 9. 开源协议

本项目基于 **[PolyForm Noncommercial License 1.0.0](LICENSE)** 发布（仅限非商业用途）。

> 卡片条数会随项目增长而变，以 `python verify.py` 的实测输出为准。
