# AGENTS.md — AI 代理接入契约

本文件写给 **AI 编码代理**。接手任何一个项目、撞到报错，先查这里再动手。

- 规模：支持按域 / 技术栈 / 分类组织跨项目坑点卡（默认空库/示例库起步，随 `kb.py add` 或 `harvest.py` 扩展）。
- 检索成本：默认文本查询 **< 100 tokens**；`--json` 与 `get --full` 是显式机读/完整 API，不受文本预算约束。
- 命令在 **Windows Git Bash** 可直接复制，工作目录为工程根。零第三方依赖。

---

## 1. 三步接入

```bash
# 1. 用报错里最独特的原文串查
python kb.py "error C100"

# 2. 命中后取完整卡片（压缩卡会截断，照着修必须 get --full）
python kb.py get DEMO-1 --full

# 3. 未命中 → 自己排查 → 解决后回写
python kb.py add --title "..." --trigger "..." --action "..." --verify "..." \
                 --tech sample_stack --category general
```

规矩：**命中就用它给的解法；未命中且已解决，就写回去。**

---

## 2. 查询决策表

| 场景 | 命令 | 说明 |
|---|---|---|
| 不知道库里有没有 | `python kb.py "<关键字>"` | 默认 top-3 压缩列表 |
| 裸查询带参数 | `python kb.py "C100" --top 1` | 可以省略 `query`，flag 照样生效 |
| 显式子命令 | `python kb.py query "C100" --top 1` | 与上一行等价 |
| 限定技术栈 | `python kb.py query "C100" --tech sample_stack` | 接受 tech_id、技术栈显示名、源项目名 |
| 限定领域 | `python kb.py query "C100" --domain general_engineering` | 接受 domain_id 或显示名 |
| 要完整解法 | `python kb.py get DEMO-1 --full` | 完整 JSON，含 raw |
| 机器可读 | `python kb.py query "C100" --json` | 单行 JSON；无命中为 `[]` |
| 看覆盖范围 | `python kb.py list`（加 `--categories` 列 `tech_id/category_id`） | 领域 → 技术栈 → 条数 |
| 删除条目 | `python kb.py delete DEMO-99` | 原子删除 records/index/taxonomy 并重建看板 |
| 挂卡片到分类 | `python kb.py mount DEMO-1 --tech X --category Y` | 补孤儿/改归类；同步元数据、摘除旧挂载、重建看板 |
| 新建分类 | `python kb.py mount --new-category cat_id --name "名" --tech X` | 在 tech 下建 category；tech/domain 缺则自动建 |

过滤按 `taxonomy.json` 的 **ID 成员资格**，不是 index 的字段子串。未知 tech/domain 会 **exit 2** 并列出少量可选项，不会静默返回 0 条。

```bash
python kb.py query "encoding" --tech sample_stack --top 1
python kb.py query "encoding" --tech sample-app --top 1   # 项目名也可
python kb.py query "encoding" --domain general_engineering --top 1
```

`query` 有置信度门槛：`zzz`、`unknown`、`nonexistent_query_xyz_999` 等无意义串返回未找到，不再拿低分噪声冒充命中。返回非空仍要核对 `title` 是否对得上现象。

---

## 3. token 预算为什么存在

| 输出 | 预算 | 用途 |
|---|---|---|
| `compact_single` | ≤ 85 tokens（保守口径） | `--top 1`、`get` 不带 `--full` |
| `compact_multi` | ≤ 32 tokens（保守口径） | top-2/3 的每行 |
| 默认文本查询整体 | < 100 tokens（严格口径） | 所有不加 `--json` 的 query |
| `--json` | 豁免文本预算 | 合法单行 JSON，供程序解析 |
| `get --full` | 豁免文本预算 | 完整卡片，确认命中后才用 |

- 不要把 `--full` 当默认；完整卡是压缩卡的数倍。
- 不要同一条在一轮会话里反复查；查一次、`--full` 一次，留在上下文。
- 不要查完再把卡片翻译成十行总结，省下的 token 又还回去了。

---

## 4. 何时必须回写 `kb.py add`

三条**同时**成立才写：

> **① 第一次遇到 ② 已经解决 ③ 有别人（或未来的你）能照着复现的验证方法。**

不写：一次性拼写错误、只在本机成立的怪状态、没有验证手段的猜测、库里已有同类条目、纯配置值。

宁缺勿滥：**库的价值 = 命中率 ÷ 条目数。**

---

## 5. 回写字段怎么写

```bash
python kb.py add \
  --title "源文件带 UTF-8 BOM 会误报一串假错" \
  --trigger "C51 编译报 error C100: unprintable character 0xEF，并级联 C141/C129" \
  --action "源文件一律无 BOM 写入；改用 [System.IO.File]::WriteAllText(...UTF8Encoding::new($false))" \
  --verify "读取前 3 字节，不等于 EF BB BF 即通过" \
  --tech keil_c51_automation --category keil_c51_compiler
```

| 字段 | 要求 | 好例子 | 坏例子 |
|---|---|---|---|
| `--title` | 现象 + 后果，可检索 | `源文件带 UTF-8 BOM 会误报一串假错` | `编码问题` |
| `--trigger` | 原始报错串 + 触发输入 | `error C100: unprintable character 0xEF` | `有时候编译会报错` |
| `--action` | 可直接执行的命令/代码/参数 | `WriteAllText(...UTF8Encoding::new($false))` | `注意一下编码格式` |
| `--verify` | 能判断修好没有的命令或判据 | `前 3 字节不等于 EF BB BF 即通过` | `看看还报不报错` |
| `--tech` | taxonomy 的 tech_id；必须配 `--category` | `keil_c51_automation` | `Keil` |
| `--category` | 该 tech 下已存在的 category_id | `keil_c51_compiler` | `nope` |

找 ID：

```bash
python kb.py list --categories
```

`--id` 一般省略，自动取该 prefix 下最小空闲号。写盘是原子替换 + 失败回滚；成功会自动重生成 `dashboard.html`。

---

## 6. 造孤儿的代价

`kb.py add` 写 records / index / taxonomy 三层。孤儿 = record 和 index 里有、taxonomy 没挂载：query 能命中，但分类浏览和面板看不见。

CLI 已挡住两条路：`--tech` 缺 `--category`、category 不存在，都会 exit 2 且不写盘。

**但完全不给 `--tech` 仍会写出未挂载记录**，命令会打印 `【未挂载】` 与计数差。看到它就说明你造了孤儿。

补救：

```bash
python repair.py            # dry-run，先看计划
python repair.py --apply    # 确认后落地
python verify.py --stage 2
```

不要手改 JSON。`repair.py` 会同步 record/index 的声明元数据到实际挂载位置。

**单条精确补救用 `mount`（不必全库 repair）**：

```bash
# ① 把一条已有卡片挂到指定分类（补孤儿 / 改归类）：自动摘除旧挂载、同步 6 个元数据字段与 index 镜像
python kb.py mount KB-88 --tech keil_c51_automation --category keil_c51_compiler

# ② 在某个 tech 下新建分类（tech/domain 不存在时自动创建，prefix/project 可指定）
python kb.py mount --new-category my_new_cat --name "新分类" \
                   --tech keil_c51_automation --keywords "关键字1,关键字2"
```

两种模式都是原子写（失败逐字节回滚），写完自动重建看板。`--domain` 可省略（按 tech 自动推断）；给了但和 tech 实际归属不符会 exit 2。ID 支持别名。新建分类时若 category 已存在需加 `--force` 才覆盖。

---

## 7. 反模式清单

1. **不要手改 `database/index.json` 或 `taxonomy.json`。** 加卡用 `kb.py add`，修数据用 `repair.py`。
2. **不要为了"刷新"随便重跑 harvest。** 它现在是非破坏性重建，会吸收源文件新增条目；正确流程是 `harvest.py → repair.py --apply → viz.py → verify.py`。`--help` 只会打印帮助。
3. **不要塞垃圾条目。** 每条噪音都会让后面的代理多花 token 排除。
4. **不要把本库当搜索订阅源。** 同一会话别重复查同一条。
5. **不要在 query 结果后再贴一大段解释。**
6. **不要把 `--full` 整段转给用户。** 只挑 `solutions` 和 `verification_commands`。
7. **不要把 top-3 的截断行当答案。** 要么 `--top 1`，要么 `get --full`。
8. **不要用退出码判断是否命中。** 无结果文本和 `--json` 的 `[]` 都是 exit 0；`get` 找不到 ID 才 exit 1；参数/过滤错误 exit 2。
9. **不要假设返回非空就一定相关。** 核对 title；对不上就当未命中。

---

## 8. 故障排查三步

### A. query 没结果

1. 换报错里最独特的短串（`C100`、`0xEF`、`EADDRINUSE`）。
2. 去掉 `--tech` / `--domain` 再查；未知过滤值会明确 exit 2，不会静默。
3. `python kb.py list` 看覆盖范围。确实没有且已解决 → 按第 5 节回写。

### B. `python verify.py` 红了

它会跑完六段并汇总问题，不会只停在第一个失败：

1. **Stage 1**：源解析数 vs baseline。源文件真的新增/删除了条目 → `--update-baseline`；解析器退化 → 修 harvest。
2. **Stage 2**：四向计数、唯一挂载、双向差集、**声明位置 == 实际挂载**。先 `repair.py` 看计划。
3. **Stage 3**：compact 超预算。用 `repair.py --regen-compacts` 重生成，别放宽 85/32。
4. **Stage 4/5**：地标查询与默认文本 token 上限。
5. **Stage 6**：容器根目录出现白名单外文件。

### C. `dashboard.html` 打不开 / 数据旧

单文件自包含 HTML，双击即可。数据不对：

```bash
python viz.py                      # 重生成
python viz.py --serve --port 8765  # 可选：本地实时服务
```

`kb.py add` 成功会自动重生成。`--serve` 只绑定 127.0.0.1，并校验 Host。
