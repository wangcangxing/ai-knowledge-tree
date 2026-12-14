# ai-knowledge-tree

把 `D:\program` 下 13 个项目里的 `执行报告-已知坑点.md` 采集、分类、压成"超低 token 卡片"，给 AI 编码代理开工前查一句话——**同一条坑不踩第二次**。

> 实测基线（2026-12-09）：**652 张卡片 / 7 个领域 / 13 个技术栈 / 31 个分类**；61 条样例查询最大 **80 tokens**（默认文本模式硬上限 <100）。卡片数随源项目增长，精确数以 `python verify.py` 的输出为准。

---

## 1. 它解决什么问题

AI 编码代理的失败模式是固定的：遇到 `C100`、CUDA OOM、`adb` 被拦，从零开始猜、试、再猜，同一个错误在 13 个项目里被重复解决几十次，每次都要重新烧一遍上下文。

这个库把"已经解决过的问题"变成一次查询：

| 没有这个库 | 有这个库 |
|---|---|
| 读源码/日志/搜索引擎，几百到几千 tokens 换来一个猜测 | `python kb.py "C100"` → 78 tokens 拿到"触发 + 解法 + 验证" |
| 同一个坑在不同项目各修一遍 | 卡片按 7 域 / 13 技术栈 / 31 分类归档，跨项目复用 |
| 经验散落在 13 个 `执行报告-已知坑点.md` 里，没人读 | 一份索引 + 一份离线看板，人和代理查同一份数据 |

不是文档站，是**检索层**：输出短到可以直接塞进系统提示或工具返回。

---

## 2. 30 秒上手

```bash
cd /d/program/ai-knowledge-tree

python kb.py "C100"                     # 单参数即默认查询（最常用的写法）
python kb.py query "OOM" --top 3        # 显式指定条数（1/2/3）
python kb.py query "C100" --tech keil_c51_automation   # 限定技术栈（也接受技术栈名或源项目名）
python kb.py query "C100" --domain embedded_systems_simulation  # 限定领域
python kb.py query "C100" --json        # 单行机读 JSON；显式结构化 API，不受文本 <100 tokens 预算约束
python kb.py get KEIL-5                 # 按 ID 取卡片（紧凑版）
python kb.py get KEIL-5 --full          # 按 ID 取完整 JSON
python kb.py list                       # 列领域 → 技术栈 → 条数（加 --categories 显示 tech_id/category_id）
python kb.py delete KEIL-99             # 原子删除一条卡片并同步索引、分类树与看板
```

看面板，二选一：

- **离线**：在资源管理器里双击 `dashboard.html`（自包含单文件，零外部资源，断网也能开）。
- **实时**：本地服务，改完数据刷新页面就自动跟随。

```bash
python viz.py --serve --port 8765
# 浏览器打开 http://127.0.0.1:8765/
```

新增一条手工卡片（写进 records + index + taxonomy 三层，并自动重生成 `dashboard.html`）：

```bash
python kb.py add --title "xxx 报错" --trigger "..." --action "..." --verify "..." \
  --tech kicad_pcb_automation --category kicad_pcb_automation
# --tech 必须配 --category；漏了会直接报错并列出该 tech 下可用的分类
```

完整的使用示例见 [`examples/`](examples/)：[`query-in-agent.md`](examples/query-in-agent.md) 演示一次报错的完整检索流程（查 → 取全卡 → 照修 → 照验证），[`hook-example.md`](examples/hook-example.md) 演示把 `kb.py` / `verify.py` 挂进 agent loop、pre-commit 与 CI，[`mcp-and-cli.md`](examples/mcp-and-cli.md) 提供 **Claude Code / Codex / Cursor** 的 stdio 与 Streamable HTTP MCP 接入配置及 `--root` / `AITree.exe cli` 用法。

---

## 2.5 桌面版（空壳工具，不分发任何数据）

想给不用命令行的人用，可以打包桌面版：

```bash
python desktop.py --selftest
python packaging/build_desktop.py
```

产物在 `release/`：绿色目录版、单文件 exe、便携 zip，以及 `packaging/AITree.iss` 安装包脚本。

关键点：**exe 只含代码，不含任何知识库数据**。首次运行会在 `~/.pitfall-tree/` 建一个空库，支持自建分类、增删改查坑点、完整卡片预览与一键复制解法/验证命令，并自动生成个人 `dashboard.html`；打包脚本内置零数据泄露门禁校验。安装包脚本需要本机有 Inno Setup 6 才能编译；本机未安装时只产出 `.iss` 脚本。

---

## 3. 它长什么样

`python kb.py "C100"` 的真实输出（逐字节复制，未美化）：

```text
[KEIL-5] 源文件带 UTF-8 BOM
触发: C51 编译器把 BOM 的
解法: 源文件一律无 BOM 写入
验证: 核对前 3 字节不是 EF
```

四行固定结构：`[ID] 标题` / `触发` / `解法` / `验证`。各段为压进 token 预算而截断，**原文完整字段在 `database/records/KEIL-5.json`**（`trigger_conditions` / `solutions` / `verification_commands`）。

每条卡片存两种压缩形态：

| 字段 | 用途 | 预算 | 形态 |
|---|---|---|---|
| `compact_single` | 单条命中，`kb.py get` / 只搜到 1 条 | ≤ 85 tokens | 四行、带完整"验证"段 |
| `compact_multi` | 多条命中时的列表项 | ≤ 32 tokens | 一行 `[ID] 标题: 解法首句` |

多条命中时就是列表：

```text
1. [OPT-13] 视频 OOM 的根: 先降 --num-frames
2. [OPT-21] Windows WDDM 允许显: 别把「没报 OOM
3. [OPT-12] 16GB 卡上 frames: 16GB 上视频别
```

---

## 4. 数据从哪来

```text
D:\program\<13 个项目>\执行报告-已知坑点.md
        │  python harvest.py（解析 → 分类 → 压缩，全量重建）
        ├──> database/records/<ID>.json     每张卡的完整体
        ├──> database/index.json            检索索引（ID → 紧凑条目）
        └──> taxonomy.json ──派生──> taxonomy.yaml
                     │
                     └── python viz.py（只读 records/index/taxonomy）
                                   │
                                   └──> dashboard.html
```

源条目格式固定为 `- **<N> <标题>**: <触发> → **怎么做**：<解法>`；解析器对无编号格式（`drawio-bridge`）识别为 0 条，这是已知限制。

13 个源项目与 ID 前缀：

| 领域 | 技术栈 | 源项目目录 | ID 前缀 |
|---|---|---|---|
| AI/ML & LLM Optimization | Vision-Language & Edge LLM | `模型优化` | `OPT` |
| Embedded Systems & MCU Simulation | Keil C51 & Automation Bridge | `keil-ai-loop` | `KEIL` |
| Embedded Systems & MCU Simulation | Proteus Simulation & Virtual Bridge | `proteus-bridge` | `PROTEUS` |
| OCR & Computer Vision | Android Screen OCR & Accessibility | `screen-ocr-assistant` | `SCREEN` |
| OCR & Computer Vision | Desktop OCR & Window Capture | `desktop-ocr-assistant` | `DESKTOP` |
| OCR & Computer Vision | Browser Extension OCR | `browser-ocr-assistant` | `BROWSER` |
| Web Frontend & Userscript | Cloudflare Pages & Modern Frontend | `resume-site` | `RESUME` |
| Web Frontend & Userscript | Tampermonkey & DOM Automation | `tikuhai-ai-userscript` | `TIKU` |
| Web Frontend & Userscript | HTML5 Media & Chrome Extension | `globalSpeed-master` | `SPEED` |
| EDA & Hardware | KiCad PCB & Automation Workflow | `kicad-autoflow` | `KICAD` |
| Mobile & Android Reverse Engineering | Android Reverse & Static/Dynamic Analysis | `apk-analysis` | `APK` |
| Office & Docs Automation | python-pptx Presentation Automation | `marxism_social_practice_ppt` | `PPT` |
| Office & Docs Automation | Draw.io Diagramming & Bridge | `drawio-bridge` | `DRAWIO` |

`dual-ceo-sandbox`、`universal-flasher` 两个目录也有坑点表，但用的是 `- **#1 ...` 编号格式，解析器识别为 0 条，因此未进 `PROJECT_CONFIGS`——这是已知缺口（移植时可先转成 `- **1 ...` 格式再配 `PROJECT_CONFIGS`，见 `ARCHITECTURE.md` 第 6 节）。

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
| `harvest.py` | 采集器：解析 13 个源 md → 分类 → 压缩 → 写 records / index / taxonomy.json / taxonomy.yaml；含 `distill_*`、`natural_entry_key`、`sort_taxonomy_entries`、`write_taxonomy_yaml` 供别处复用 |
| `kb.py` | CLI：`query` / `get` / `list [--categories]` / `add` / `delete`；写操作均原子落盘并自动重生成面板 |
| `verify.py` | 一致性验收：源解析回归 + 四向自洽 + compact 预算 + 查询准确性 + token 上限 + 工作区隔离 |
| `viz.py` | 面板生成器：默认导出单文件 `dashboard.html`；`--serve` 起本地实时服务（同源轮询指纹自动刷新） |
| `repair.py` | 数据修复：孤儿 / 幽灵 / 重复挂载 / 元数据漂移 / 总数不符；默认 dry-run，`--apply` 才写；`--regen-compacts` 可重生成超预算 compact，正文不改 |
| `kbtokens.py` | 全工程唯一的 token 计量与裁剪实现（严格口径 / 保守口径 / 二分截断） |
| `dev.py` | 统一入口：`python dev.py <test｜verify｜dashboard｜repair｜selftest｜all>`（子命令见 `python dev.py help`） |
| `desktop.py` | 桌面工作台：建空库、自建分类、增删改查坑点、完整卡片查看与一键复制、生成个人看板；不随程序分发任何数据 |
| `packaging/` | 桌面版构建脚本与 Inno Setup 安装包脚本；产物写到被忽略的 `release/` |
| `taxonomy.json` | 分类树权威数据：7 域 → 13 技术栈 → 31 分类 → 挂载的 ID 列表；含 `total_entries` |
| `taxonomy.yaml` | `taxonomy.json` 的**派生**可读镜像；禁止手改，由 `write_taxonomy_yaml` 生成 |
| `database/index.json` | 检索索引：`ID → 12 字段紧凑条目`（含两个 compact 字段），启动即载入内存 |
| `database/records/<ID>.json` | 完整卡片：20 字段，含 `raw` 原文 |
| `dashboard.html` | `viz.py` 产物：内联 CSS/JS/数据，零外部资源，双击即用 |
| `baseline.json` | 回归基线：每项目源条目数 + 合计 + taxonomy 形状 + 容器根白名单；`python verify.py --update-baseline` 重建 |
| `tests/` | 单元/端到端测试：harvester 解析、kb 排名与 add、token 预算、e2e、viz |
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
| 4. 查询准确性 | 固定查询（`C100`、Keil、OCR…）必须命中预期 ID 或关键词 | 索引/别名/排名规则坏了 |
| 5. token 上限 | 批量查询逐条用**严格口径**量，必须 < 100 tokens | 预算截断失效 |
| 6. 工作区隔离 | 容器根 `D:\program\` 无本工程产物；基线报告存在 | 有人往根目录写了文件 |

---

## 7. 设计约束（以及为什么）

- **零第三方依赖**。只用标准库：目标机器上 `python` 可能没有 pip（本机 PATH 上的 `python` 指向 msys64），装了 pip 的环境也常常没网。`tiktoken` 只是可选加速器，缺失时自动降级为公式估算，结果只差几个 token，不影响契约。
- **单文件离线 HTML**。`dashboard.html` 内联全部 CSS/JS/数据（`window.KB_DATA`），没有任何 CDN、字体、图片外链。理由：要能拷给别人双击就开，不依赖能不能上网。`viz.py` 自带外部引用自检，`external_refs` 必须为 0。
- **token 预算是产品契约，不是优化**。默认文本输出要直接进模型上下文：单卡 ≤ 85、多卡每项 ≤ 32、整体 < 100。`--json` 是显式机读 API，输出合法单行 JSON，**豁免文本预算**；`get --full` 同样不受文本预算约束。预算写进测试与 `verify.py` 双重看守。
- **不再手写"期望条数"**。见 `ARCHITECTURE.md` 第 4 节：同一个总数曾在 4 个文件里各写一份，源文件一涨就要人工同步 4 处，最后全部失真、`verify.py` 长期红着。现在源侧用 `baseline.json` 做回归比对，库侧只查自洽性，条数不设上限。
- **非破坏性工具默认值**。`repair.py` 默认 dry-run；`viz.py` 只读数据；`harvest.py` 保留未解析到的记录、写盘前校验、JSON 原子替换。任何会自动改数据的动作都要显式开关。

---

## 8. 踩坑史精选

从本工程的 `执行报告-已知坑点.md` 与 `执行报告-变更记录-*.md` 里挑的 9 条，都是真实发生过的（最后一条是结构性教训，规则见 `ARCHITECTURE.md` 第 4 节）：

| 坑 | 后果 |
|---|---|
| **Form Feed 控制符拆行**：`str.splitlines()` 把 `\x0c` 当换行 | 条目在页分隔符处被拆成两条/半条，标题与正文错位；改用 `readlines()` / `split("\n")` |
| **UTF-8 BOM 触发 C100**：Keil C51 把 BOM 三个字节当不可打印字符 | 源文件一存就编不过，排查方向全错；必须无 BOM 写入并在构建前剥离 `EF BB BF` |
| **标题里的 `*` 打断正则**：`8*1024`、`*.pt`、`fa-*` | 用 `[^*]+` 抓标题会截断，该条直接丢失；必须非贪婪 `.+?` 并以 `[：:]` 锚定 |
| **compact 上限与测试契约不一致**：生成侧 90/90，测试断言 85/32 | 54 条卡片"生成时合规、验收时超限"，测试永远修不好；最后批量重生成 compact 才对齐 |
| **同一总数硬编码 4 处**：`harvest.expected_count`、`verify.EXPECTED_PROJECT_COUNTS`、`EXPECTED_DB_ENTRIES`、`tests` 同类常量 | 源文件涨了要人工同步 4 个地方，漏一个就红；`verify.py` 曾长期 exit 1，数字互相矛盾 |
| **并行测试污染真库**：测试进程把临时卡写进工程 `database/` | index 与挂载数不一致（496 vs 495），只能从备份逐字节还原；写库测试此后一律在 `%TEMP%` 沙箱 |
| **重跑 harvest 覆盖手工卡**：旧版全量重建只认源文件 | 手工卡从 index/taxonomy 里消失变成孤儿，`OPT-44` 这类源里已删但库里要留的条目直接丢；现改为 preserved 原样保留 + 增量回挂，harvest 后再跑 `repair.py --apply` 同步元数据 |
| **面板指纹只取最新 mtime**：`--serve` 用 `max(mtime)` 判断变更 | 改一张旧卡片不触发刷新，页面显示陈旧数据且没有任何报错；改为全文件 `mtime_ns` 之和 + 大小之和 |
| **孤儿条目没有归属分类**：`TIKU-35` 写进 records/index，却没挂到分类树上 | 查询能命中但分类浏览里永远找不到它；修复时新建 `tampermonkey_dom_automation/manual_additions`，分类数 30→31。结构数字是显式决策（要写理由），数据条数是演化产物（不许钉死） |

另有一条不算"坑"但值得记的：token 计量曾在 `harvest` / `kb` / `verify` 各抄一份、口径互不相同（保守 / 严格 / 另一套公式），同一张卡在三处量出三个数——这正是 `kbtokens.py` 被抽出来的原因。

---

> 卡片条数会随源项目增长而变，以 `python verify.py` 的实测输出为准（本文档的"652 张"是 2026-12-09 的快照）。**7 域 / 13 技术栈 / 31 分类是结构契约**，改动必须显式说明理由（见 `ARCHITECTURE.md` 第 4 节）。
