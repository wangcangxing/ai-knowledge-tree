# 示例：把 `kb.py` 挂进你自己的流程

三个接入点，按侵入性从低到高：**agent loop 里"出错就查一次"** → **git pre-commit 门禁** → **CI**。
全部只用 Python 标准库 + bash，不引入任何第三方依赖。

统一前提：`KB_DIR` 指向本工程根目录（`kb.py` 用 `__file__` 定位数据，所以从任何 cwd 调用都行）。

```bash
export KB_DIR="D:/program/ai-knowledge-tree"
```

---

## 一、agent loop：出错 → 查 → 命中就注入提示

### 1. 最省事的形态（伪代码）

```
loop:
    result = run_command(step)

    if result.failed:
        hint = kb_lookup(result.stderr)        # 见下方 kb_lookup
        if hint:
            context += hint                     # 只注入一行提示，不注入整张卡
            # 代理自己去 get --full，只有它真的要修时才付那几百 token
        else:
            context += "（库内无此坑，自行排查；解决后按 AGENTS.md 第 5 节回写）"
        retry_or_escalate()
```

三条硬规则：

1. **每次失败最多查一次**：同一类报错在同一个 loop 里查第二遍是纯浪费，缓存 `key → id`。
2. **命中只注入一行**（`命中 KEIL-5，先 `get --full``），不要注入整张卡——否则省下的 token 又还回去了。
3. **查库失败不能阻断主流程**：`kb.py` 挂了就走"自行排查"分支，永远不要让知识库成为单点故障。

### 2. 可以直接照抄的 shell 版（已实测，单次约 0.5s）

保存为 `kb_hint.sh`，用 `bash kb_hint.sh "<报错文本>"` 调用：

```bash
#!/usr/bin/env bash
# kb_hint.sh "<报错文本>" —— 命中打印一行提示，未命中静默退出 0（可安全挂在任何失败分支上）
set -u
KB_DIR="${KB_DIR:-.}"
err="${1:-}"

# 1) 取最独特的检索串：优先「字母+2位以上数字」的错误码，退化为长英文词
key=$(printf '%s' "$err" | grep -oE '[A-Za-z]+[0-9]{2,}' | head -1 || true)
[ -z "${key:-}" ] && key=$(printf '%s' "$err" | grep -oE '[A-Za-z_]{5,}' | head -1 || true)
[ -z "${key:-}" ] && exit 0

# 2) 用 --json 查，且要求关键字真的出现在 title/trigger/solution 里（过滤模糊匹配的假阳性）
id=$(python "$KB_DIR/kb.py" query "$key" --top 1 --json 2>/dev/null | KEY="$key" python -c "
import json,sys,os
k=os.environ.get('KEY','').lower()
try: d=json.load(sys.stdin)
except Exception: d=[]
if not d: print(''); raise SystemExit
r=d[0]
hay=(r.get('title','')+r.get('trigger','')+r.get('solution','')).lower()
print(r['id'] if k and k in hay else '')
" 2>/dev/null || true)

[ -z "${id:-}" ] && exit 0
echo "[KB HINT] 命中 $id —— 先执行: python kb.py get $id --full"
```

实测行为：

```
$ bash kb_hint.sh 'error C100: unprintable character 0xEF'
[KB HINT] 命中 KEIL-5 —— 先执行: python kb.py get KEIL-5 --full

$ bash kb_hint.sh 'zzzz unknown thing'
（无输出，exit 0）
```

**为什么不能只靠 `score` 阈值**：`query` 的评分里 alias 命中一次给 500 分，任何"通用词"都可能拿到 2000+ 分（实测 `unknown` → 2750 分命中一条无关的 KEIL 卡）。所以脚本里必须再校验**关键字真的出现在卡片正文里**——上面那段 `k in hay` 就是干这个的。

### 3. 挂在构建脚本里（最省心的落地方式）

```bash
# 你的 build.sh / 任何可能失败的步骤
if ! make all 2> build.err; then
    bash kb_hint.sh "$(cat build.err)"     # 只打一行，失败不改变退出码
    exit 1
fi
```

---

## 二、pre-commit：把 `verify.py` 当门禁

`verify.py` 是**只读**的验收脚本，全绿时 exit 0，红了 exit 1，正好当 hook。

```bash
#!/usr/bin/env bash
# .git/hooks/pre-commit  （chmod +x）
set -e
cd "$(git rev-parse --show-toplevel)"

# 1) 数据三方一致（records / index / taxonomy 挂载数必须相等）
python - <<'PY'
import json, os, sys
t = json.load(open('taxonomy.json', encoding='utf-8'))
m = sum(len(c.get('entries', [])) for d in t['domains'].values()
        for s in d['tech_stacks'].values() for c in s['categories'].values())
i = len(json.load(open('database/index.json', encoding='utf-8')))
r = len([f for f in os.listdir('database/records') if f.endswith('.json')])
print(f'records={r} index={i} mounted={m}')
if not (r == i == m):
    print('[gate] 三方不一致 = 有孤儿或有幽灵条目，先跑 python repair.py 看计划', file=sys.stderr)
    sys.exit(1)
PY

# 2) 全套验收（覆盖率 / schema / CLI 命中 / token 预算 / 工作区隔离）
python verify.py || { echo "[gate] verify.py 未通过，禁止提交"; exit 1; }
```

要点：

- hook 里**只跑只读命令**。绝不在这里跑 `harvest.py`（会吸收源变更并重建索引）或 `add`（会写库）。
- 想提交但确定与库无关时用 `git commit --no-verify` 绕过——**但绕过一次就要有人补修一次库**，别养成习惯。
- 每次 commit 跑一遍 verify 大约几秒，比在 CI 上发现"库烂了"便宜得多。

---

## 三、CI：同样的门禁，换个地方

```yaml
# .github/workflows/kb-gate.yml（示意，未在本仓库启用）
name: kb-gate
on: [push, pull_request]
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      # 零第三方依赖，不需要 pip install
      - name: 数据一致性 + 验收
        run: python verify.py
      - name: 单测（含 token 预算契约 single<=85 / multi<=32）
        run: python -m unittest discover -s tests -v
```

CI 上唯一要注意的：**`verify.py` 依赖 `database/records/` 与 `taxonomy.json` 都在仓库里**，别把 `database/` 加进 `.gitignore`。

---

## 四、四个通用注意点

| 注意点 | 说明 |
|---|---|
| **不要在网络不通的地方调** | 本工程 **零网络请求**、零第三方包，离线可用；`tiktoken` 只是可选加速器，缺了自动降级为估算 |
| **不要缓存错的东西** | 缓存 `key → id` 或 `key → (未命中)`，不要缓存 `--full` 的整张卡（token 大户） |
| **不要把 `--full` 放进 hook** | hook 只要"有没有这条"和 ID；完整卡留给真正要修的那一刻 |
| **命中不等于相关** | 模糊匹配会给出低质量命中，示例 A.2 的 `k in hay` 校验是最低成本的必要手段 |

最后一条：**hook 的存在目的是让"库烂了"立刻可见，不是让提交变难。** 如果门禁经常误报，先修 `verify.py` 的判定口径，别在 hook 里加例外。
