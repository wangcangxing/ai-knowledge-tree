# 示例：代理在一次报错里的完整检索流程

场景：你在修 Keil C51 工程，编译报 `error C100: unprintable character 0xEF`，后面还跟了一串 `C141` / `C129`。
全程 Windows Git Bash，工作目录 = 本工程根目录。

每一步都给了注释和**期望输出形态**。ID 与条数会随库更新变化，形态不会。

---

## 步骤 1 — 用报错里最独特的串去查

```bash
# 裸调用可直接带 flag（如 --top 1）。占位用报错原文，别翻译成中文
python kb.py "unprintable character"
```

期望输出（3 行，整体 < 100 tokens）：

```
1. [KEIL-5] 源文件带 UTF: 源文件一律
2. [KEIL-52] 改名与"黑: 验收脚本读"
3. [KEIL-6] C51 诊断行: 解析 C51 日志
```

要点：每一行都在 `:` 之后被截断（`compact_multi ≤ 32 tokens`），**这里唯一可信的信息是 ID**。
第 1 条的标题对得上你的现象（UTF / 源文件），第 2、3 条明显是别的问题。

要机器判断而不是肉眼看，加 `--json`：

```bash
python kb.py query "unprintable character" --top 2 --json \
  | python -c "import json,sys;d=json.load(sys.stdin);print(len(d), d[0]['id'], d[0]['score'] if d else '-')"
# 期望：2 KEIL-5 1250
```

判据：`len(d) == 0` 或 `score < 80` → 视为未命中，跳到步骤 6。

---

## 步骤 2 — 命中后取完整卡（只看你要的两段）

```bash
# 先看完整卡长什么样（这是原始 JSON，几百 tokens，别整段贴给用户）
python kb.py get KEIL-5 --full | head -20
```

更好的做法是只抽你要的字段，把上下文成本压到最低：

```bash
python kb.py get KEIL-5 --full \
  | python -c "import json,sys;r=json.load(sys.stdin);print(r['solutions']);print('---');print(r['verification_commands'])"
```

期望输出形态：

```
源文件一律无 BOM 写入；注意 PowerShell 5.1 的 `Set-Content -Encoding UTF8` **会加 BOM**，改用
`[System.IO.File]::WriteAllText($p,$t,[System.Text.UTF8Encoding]::new($false))`，改完用
`[System.IO.File]::ReadAllBytes($p)[0..2]` 核对前 3 字节不是 `EF BB BF`。
---
核对前 3 字节不是 EF BB BF
```

到这里你已经拿到了：**根因（BOM 被当成 3 个不可打印字符）+ 修法 + 验证判据**。不要再自己从零推理一遍——库存在的意义就是这一步。

---

## 步骤 3 — 照做修复

按 `solutions` 的结论，用不产生 BOM 的方式重写源文件（Python 标准库即可，跨 shell 通用）：

```bash
# 读时用 utf-8-sig 自动吞掉已有 BOM，写时用 utf-8 且不写 BOM
python -c "
import pathlib
p = pathlib.Path('Core/main.c')          # 换成你的源文件
t = p.read_text(encoding='utf-8-sig')
p.write_text(t, encoding='utf-8', newline='\n')
print('rewritten:', p)
"
```

如果你必须在 PowerShell 里改文件，**不要**用 `Set-Content -Encoding UTF8`（5.1 会加 BOM），改用：

```bash
powershell -NoProfile -Command "\$p='Core\main.c'; \$t=[System.IO.File]::ReadAllText(\$p); [System.IO.File]::WriteAllText(\$p,\$t,[System.Text.UTF8Encoding]::new(\$false))"
```

---

## 步骤 4 — 用 record 里的 verification 验证（别自创标准）

`verification_commands` 说的是"读前 3 字节，不是 `EF BB BF` 即通过"，那就照它验：

```bash
python -c "print('BOM' if open('Core/main.c','rb').read(3)==b'\xef\xbb\xbf' else 'clean')"
# 期望：clean
```

再跑一次编译：

```bash
# 期望：C100 / C141 / C129 全部消失，露出真正的错误（如果有）
# PowerShell 里跑 keil 构建，或你的构建脚本
```

修好了 → 结束，**不要再回写**。这个问题库里已经有 `KEIL-5`，你的重复条目只会稀释命中率。

---

## 步骤 5 — 顺手校准：关键字对不对

同一轮里无成本地确认一下"下次还能不能搜到"：

```bash
python kb.py query "C100" --top 1
# 期望第一行是 [KEIL-5] ...
```

如果 `C100` 搜不到 `KEIL-5`，说明 trigger/aliases 缺这个关键字——这属于**修原条目**（需要有人改 `database/records/KEIL-5.json` 的 aliases），先记下来汇报，不要自己手改 JSON。

---

## 步骤 6 — 只有"真是新问题"才回写

假设你遇到的是另一个报错：`error C202: 'xxx': undefined identifier`，查库无命中，最后发现是 `#include` 路径里用了反斜杠导致头文件没被找到。

先确认三条同时成立：**① 首次遇到 ② 已解决 ③ 有可复现的验证方法。** 成立才写：

```bash
python kb.py add \
  --title "C51 头文件路径用反斜杠导致 undefined identifier" \
  --trigger "编译报 error C202: 'lcd_init': undefined identifier，源文件与头文件都在，只是 #include \"..\\inc\\lcd.h\" 用了反斜杠" \
  --action "所有 #include 路径改为正斜杠：#include \"../inc/lcd.h\"；C51 的 include 搜索不认 Windows 反斜杠转义" \
  --verify "python -c \"import pathlib;print([l for l in pathlib.Path('Core/main.c').read_text(encoding='utf-8').splitlines() if '#include' in l and chr(92) in l] == [])\"  # 必须打印 True" \
  --tech keil_c51_automation --category keil_c51_compiler
```

期望输出（成功且真挂载）：

```
[KB] 已新增 KEIL-87 -> ...\database\records\KEIL-87.json
[KB] 索引与分类已更新（挂载点 keil_c51_automation/keil_c51_compiler），当前总数 653（挂载前 652）。
[KB] taxonomy.yaml 已由 taxonomy.json 同步派生：taxonomy.yaml
[KB] dashboard.html 已自动重生成（双击网页即可看到最新数据）。
```

**验收：绝对不能出现这两行**（出现 = 你造了孤儿，见 `AGENTS.md` 第 6 节）：

```
[KB] 索引已更新，但本条【未挂载】到 taxonomy（未指定 --tech/--category）；...
[KB Warn] taxonomy 挂载数 ... 与 index 条目数 ... 不一致（... 条记录未挂载）。
```

最后做一次三方一致自查（三个数必须相等）：

```bash
python -c "import json,os;t=json.load(open('taxonomy.json',encoding='utf-8'));m=sum(len(c.get('entries',[])) for d in t['domains'].values() for s in d['tech_stacks'].values() for c in s['categories'].values());i=len(json.load(open('database/index.json',encoding='utf-8')));r=len([f for f in os.listdir('database/records') if f.endswith('.json')]);print('records=%d index=%d mounted=%d'%(r,i,m))"
# 期望：records=653 index=653 mounted=653
```

---

## 一句话总结这个流程

**查（< 100 tokens）→ 命中就 `get --full` 看两段 → 照修 → 照验证 → 不重复查、不重复写。**
未命中才走回写，且必须带 `--tech` + `--category`。
