# 架构与不变量

本文只回答三件事：数据长什么样、谁写谁读、**哪些性质一旦破坏就会静默出错**。

---

## 1. 数据模型：三层，各管一件事

同一张卡片有三份表示，粒度递增、用途不同。**任何一层缺失或与其它两层不一致，都是 bug，不是"缓存未更新"**。

### 1.1 `database/records/<ID>.json` —— 全量卡（20 字段，权威来源）

一张卡的全部信息。文件名就是 ID（`KEIL-5.json`），跨层引用靠文件名，不靠字段。

| 分组 | 字段 | 说明 |
|---|---|---|
| 身份 | `id` / `slug` / `original_id` | `original_id` 保留源文件里的原编号（含 `138b` 这类去重后缀） |
| 分类 | `project` / `domain` / `domain_id` / `tech` / `tech_id` / `category` / `category_id` | 展示名 + 稳定 ID 各存一份，避免改名破坏挂载 |
| 内容 | `title` / `trigger_conditions` / `anti_patterns` / `solutions` / `verification_commands` | 人读的原始语义，长 |
| 检索 | `tags` / `aliases` | 别名含错误码、API 名、大小写变体 |
| 输出 | `compact_single` / `compact_multi` | 预算内压缩形态，**直接决定用户看到什么** |
| 溯源 | `raw` | 源文件原始行，排查解析问题时唯一的证据 |

### 1.2 `database/index.json` —— 检索索引（12 字段，启动即载入）

`{ "<ID>": {...} }` 的扁平字典。存在只为**快**：`kb.py` 每次查询只读这一个文件，不扫 `records/`。

字段：`title` / `project` / `domain` / `category` / `trigger_summary`（触发前 50 字）/ `action_summary`（解法前 60 字）/ `verification`（验证前 40 字）/ `tags` / `aliases` / `compact_single` / `compact_multi` / `record_file`。

前三个 `*_summary` 是**摘要字段**，只用于召回打分；用户看到的是 `compact_*`。

### 1.3 `taxonomy.json` —— 分类树 + 挂载（结构权威）

```json
{ "version": "1.0", "total_entries": 652,
  "domains": { "<domain_id>": { "name": "...",
    "tech_stacks": { "<tech_id>": { "name": "...", "project_source": "模型优化",
      "slug": "opt", "prefix": "OPT",
      "categories": { "<category_id>": { "name": "...", "keywords": [...],
                                         "entries": ["OPT-13", "OPT-20"] } } } } } } }
```

- `entries` 只存 **ID 字符串**，不存卡片副本——避免同一张卡在两处各存一份正文。
- `keywords` 供面板侧的关键词命中与人工查看。
- `total_entries` 是一份**冗余的独立声明**，必须等于所有分类 `entries` 长度之和。冗余是故意的：正因为两处各存一份，"挂载漏写一条"才会被四向比对抓出来。

### 1.4 `taxonomy.yaml` —— 派生镜像（禁止手改）

由 `harvest.write_taxonomy_yaml(taxonomy.json)` 生成，纯人类可读。**任何代码路径都不得直接写它**；`kb.py add`、`repair.py` 都是复用同一个函数重派生，所以"yaml 与 json 不一致"永远只能是 bug。

### 1.5 `dashboard.html` —— 派生视图（只读产物）

`viz.py` 读取 index + taxonomy + records，把数据序列化成 `window.KB_DATA` 内联进单文件 HTML。浏览器是唯一读者，没有任何 Python 代码回读它。

---

## 2. 派生关系图

```text
  D:\program\<13 个项目>\执行报告-已知坑点.md        （只读输入，绝不改写）
                  │
                  │  harvest.py :: parse_project_file()
                  ▼
        ┌─────────────────────────────┐
        │  内存中的 all_entries[]      │  ← 解析 + 分类 + distill_* 压缩
        └─────────────┬───────────────┘
                      │ 写
      ┌───────────────┼────────────────────┬──────────────────┐
      ▼               ▼                    ▼                  ▼
database/records/  database/          taxonomy.json      taxonomy.yaml
   <ID>.json       index.json             │                  ▲
   （全量卡）      （检索索引）            │                  │ write_taxonomy_yaml()
      │               │                   └──────────────────┘   （唯一派生路径）
      │               │                   │
      └───────┬───────┴───────────────────┘
              │ 只读
              ▼
         viz.py ──────────────► dashboard.html   （单文件、零外链）
              ▲
              │
      kb.py add ──写──► records + index + taxonomy.json ──派生──► taxonomy.yaml
                     （复用 harvest 的 distill_* / sort_taxonomy_entries / write_taxonomy_yaml）

      repair.py ──对账──► 上述四层（默认只补挂载/索引/元数据/总数/yaml；
                          --regen-compacts 可重生成超预算 compact，正文不改）
```

一句话：**只有源 md 和 `kb.py add` 的输入是"人写的"，其余全是派生**。派生层之间不允许出现第二套真值。

---

## 3. 不变量清单

这是本工程真正的核心。每一条都对应一次真实事故，违反后**不会报错，只会给出错误答案**。

| # | 不变量 | 检查点 | 违反会怎样 |
|---|---|---|---|
| 1 | `len(records/*.json)` == `len(index)` == `taxonomy` 挂载总数 == `total_entries`（四向相等） | `verify.py` Stage 2、`repair.py` | 索引里有卡片点开是 404；面板统计数与实际节点数对不上；`kb.py get` 成功但 `query` 搜不到（或反之） |
| 2 | 每条 record 在 taxonomy 中**恰好挂载一次** | `repair.py` 的 orphans / phantoms / duplicates | 0 次＝孤儿：面板上看不见、按分类浏览永远找不到；2 次＝重复：同一张卡在树上出现两遍，`total_entries` 被虚增 |
| 3 | `compact_single` ≤ 85 tokens、`compact_multi` ≤ 32 tokens（**保守口径**） | `verify.py` Stage 3、`tests/test_token_budget.py` | 单条查询撑爆上下文，`enforce_token_ceiling` 现场截断，用户拿到半句话 |
| 4 | 任一 `kb.py query` **默认文本输出** < 100 tokens（**严格口径**） | `verify.py` Stage 5 | 对外承诺失效；下游把它塞进提示词时会挤掉真正的任务内容。`--json` 与 `get --full` 是显式机读/完整 API，豁免文本预算 |
| 5 | `dashboard.html` 外部资源引用 == 0 | `viz.py` 生成时自检、`tests/test_viz.py` | 断网/内网机器上打开是白屏或裸 HTML；"拷给别人双击就能看"这个前提直接破产 |
| 6 | `taxonomy.yaml` 由 `taxonomy.json` 唯一派生，禁止手改 | `repair.py --apply`（幂等）、`harvest.py` | 有人照着 yaml 手工改分类，改完被下一次派生静默覆盖，白干 |
| 7 | index 里的 `compact_*` 与 record 逐字节一致 | `repair.py`（复制不重算）、`tests` | 查询显示旧措辞、`get` 显示新措辞；排查时以为数据没入库 |
| 8 | 每张 record 必含 `id/project/title/trigger_conditions/solutions/verification_commands/tags/aliases/compact_single/compact_multi` | `verify.py` Stage 2 `REQUIRED_RECORD_FIELDS` | 面板详情弹窗缺段；`kb.py add` 生成的卡少了字段，直到渲染时才炸 |
| 9 | record 声明的 `(domain_id, tech_id, category_id)` 与显示名，必须等于它在 taxonomy 里的**实际唯一挂载位置** | `verify.py` Stage 2 强元数据校验 | 条数全对但指向错域/错分类；按分类浏览与领域统计失真，旧版"只查存在"会假绿 |

补充约定：

- **ID 一经分配不再改**。`kb.py add` 按前缀取下一个空闲号；后缀（`OPT-138b`）是采集器对同编号重复条目的去重手段，不重命名。
- **挂载排序是自然序**（`OPT-9 < OPT-138 < OPT-138b`），由 `harvest.natural_entry_key` 统一实现，任何写 taxonomy 的路径都要先 `sort_taxonomy_entries`。
- **record 正文只读**。`repair.py` 默认只补挂载、索引、元数据、总数和 yaml，绝不改写 `title` / `trigger_conditions` / `solutions`；只有显式 `--compacts` / `--regen-compacts` 才改 `compact_*`。

---

## 4. 为什么删掉"手写死期望条数"

### 事故形态

同一个"总数"曾经同时存在于四个地方，各自独立维护：

| 位置 | 曾经的值 | 语义 |
|---|---|---|
| `harvest.py :: PROJECT_CONFIGS[*].expected_count` | 514 | 每个源项目应有几条（写死 N 份 + 求和） |
| `verify.py :: EXPECTED_PROJECT_COUNTS` | 514 | 同上，另一份副本 |
| `verify.py :: EXPECTED_DB_ENTRIES` | 564 | 库里应有几条 |
| `tests/test_e2e.py` 同类常量 | 564 | 再一份 |

源项目新增一条坑点，就要人工改 4 个地方。历史记录里这 4 个数字长期互相矛盾：`2026-11-30` 那天源侧已是 514、库里 554，而 `EXPECTED_DB_ENTRIES` 还停在 500 —— `verify.py` 连续多天 `exit 1`，谁都不敢信它。更糟的是"修绿"的方式变成了**改常量**：数字跟着代码走，而不是跟着数据走，守卫就失去了意义。

### 新方案：按职责拆开，各自只守一件事

| 关注点 | 做法 | 为什么这样对 |
|---|---|---|
| 源解析有没有退化 | 源侧 `baseline.json`（每项目条数 + 合计 + `generated_at`），`verify.py` 逐项目比 delta | 比的是"上一次认可的解析结果"，而不是某个魔数。源真的变了 → `--update-baseline` 显式确认；解析器退化 → delta 为负且不是源改动，直接判红 |
| 库内是否自洽 | 只查 records / index / taxonomy / `total_entries` 四向相等 + 无孤儿/重复 | 这是内禀性质，**与绝对条数无关**，永远不需要跟着数据改 |
| 库应该有多大 | **不设上限** | 手工卡（`kb.py add`）合法地让库大于源；把上限定死只会制造假红 |

结果：新增源项目、补一条手工卡、合并重复卡，都不需要碰任何断言。`verify.py` 从"需要定期校准的计数器"变回"不变量检查器"。

### 结构数字可以显式改，数据条数不能钉死

分类数从 **30 变成 31** 是本轮的真实变更，正好是这条原则的对照案例：

- 起因：`TIKU-35` 已经写进 `records/` 和 `index.json`，却没挂到分类树上——一条孤儿。
- 处理：给它在 `web_frontend_userscript / tampermonkey_dom_automation` 下新建 `manual_additions` 分类并挂入，分类数因此 30 → 31。
- 为什么这**不是**"又改常量"：结构是**显式设计决策**——新增一个分类要说明它装什么、为什么不能塞进现有分类；改完同步写进 `baseline.json :: taxonomy_shape` 与 `verify.py :: DEFAULT_TAXONOMY_SHAPE`，两处都带着"31"这个意图，而不是随手凑数。数据条数则相反：源项目天天在长，钉死只会制造假红。

判断标准一句话：**这个数字变了需不需要向人解释？** 需要（域/技术栈/分类/预算上限）→ 写进契约并留下理由；不需要（总条数/每项目条数）→ 交给 `baseline.json` 只做 delta 比对。

---

## 5. 模块依赖方向

```text
              kbtokens.py            （叶子：只 import re，不 import 任何业务模块）
                   ▲
     ┌─────────────┼──────────────┐
   harvest.py    kb.py        verify.py
        ▲           │
        │           └── 懒加载（函数体内 import harvest，复用 distill_* /
        │               sort_taxonomy_entries / write_taxonomy_yaml）
        │
    repair.py ── import harvest（复用排序与 yaml 派生）
    viz.py    ── 只读数据文件，不 import 任何业务模块
    dev.py    ── subprocess 调用以上脚本，不 import
```

硬规则：

- **`kbtokens` 不许 import 任何业务模块**，否则立即成环；它是叶子。
- **`harvest` 不许 import `kb`**；`kb` 可以 lazy import `harvest`（函数体内 import），这样 `harvest` 改动中也不会让 `kb` 起不来。
- **`viz` 不许写任何数据文件**（除了它自己的 `dashboard.html`），也不许被别的模块 import。
- 裁剪与计量只有一套：`trim_to_tokens` / `enforce_token_ceiling` **内部一律用保守口径**度量，这样"用保守口径生成的产物"必然通过"严格口径的验收"，方向单向安全。反向（用严格口径生成、用保守口径验收）会随机翻车。

---

## 6. 扩展点：加一个新源项目

改一处代码 + 放一个文件 + 跑三步命令：

1. **放源文件**：`D:\program\<新项目>\执行报告-已知坑点.md`，条目格式 `- **<N> <标题>**: <触发> → **怎么做**：<解法>`。无编号格式不会被识别（`drawio-bridge` 目前 0 条即因此）。
2. **加配置**：`harvest.py :: PROJECT_CONFIGS` 增加一条，填全 `domain_id` / `domain_name` / `tech_id` / `tech_name` / `project` / `slug` / `prefix` / `categories`（含 `keywords`）。`expected_count` 只是历史提示，可填当前实测值；源侧回归由 `baseline.json` 守，不要求人工校准常量。若新领域，`domain_id` 用新的即可，骨架会自动创建。
3. **重采 + 对账 + 验收**：

```bash
python harvest.py
python repair.py --apply
python viz.py
python verify.py --update-baseline   # 仅当源条目确实新增：把新基线写入 baseline.json
python verify.py                     # 应全绿
```

要点：

- `prefix` 必须全局唯一，且与已有 ID 不冲突（会直接成为 `<PREFIX>-<N>`）。
- **`tech_id` 与项目一一对应**。骨架只在 `tech_id` 首次出现时创建分类；两个项目共用同一个 `tech_id` 时，第二个项目的 `categories` 不会并入骨架，挂载阶段会 `KeyError`。要共用技术栈就得合并两条 `PROJECT_CONFIGS`（现状是 13 项目 ↔ 13 技术栈，一对一）。
- 加完先跑一次 `python verify.py --stage 2`，比跑全量快得多，能立刻发现挂载问题。
