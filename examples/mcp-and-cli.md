# CLI 与 MCP 接入指南（Claude Code / Codex / Cursor / Antigravity）

`ai-knowledge-tree` 同时提供 **低 token CLI** 与 **零第三方依赖 MCP（Model Context Protocol `2025-03-26`）** 两种接入方式，支持 **stdio** 与 **Streamable HTTP** 两种传输协议。

---

## 1. 暴露的 MCP 工具（6 个）

| 工具名 | 用途 | 关键参数 |
|---|---|---|
| `kb_query` | 检索坑点（默认文本 `<100` tokens） | `query`（必填）, `top`, `tech`, `domain`, `json_mode` |
| `kb_get` | 按 ID 或别名取完整卡片 | `id`（必填）, `full` |
| `kb_list` | 列出领域、技术栈与 `category_id` | `categories` |
| `kb_add` | 原子新增/更新坑点并同步三层 | `title`（必填）, `trigger`, `action`, `verify`, `tech`, `category`, `tags`, `aliases`, `force` |
| `kb_delete` | 原子删除一条坑点 | `id`（必填） |
| `kb_create_category` | 在已有 `tech_id` 下新建分类 | `tech_id`, `category_id`, `category_name` |

> 知识库路径优先级：`--root <目录>` > 环境变量 `AITREE_ROOT` > 默认库（源码模式为仓库根，桌面 exe 模式为 `~/.pitfall-tree`）。

---

## 2. Claude Code 接入

### 方式 A：stdio（推荐，随用随起，零常驻端口）

```bash
# 源码运行（接入仓库知识库或指定 --root）
claude mcp add ai-knowledge-tree -- python D:/program/ai-knowledge-tree/mcp_server.py --root D:/program/ai-knowledge-tree

# 或直接接入打包后的桌面 exe（自动使用 ~/.pitfall-tree）
claude mcp add ai-knowledge-tree -- "D:/program/ai-knowledge-tree/release/AITreeStandalone/AITree.exe" mcp --stdio
```

或在项目根 `.mcp.json` 中写入：

```json
{
  "mcpServers": {
    "ai-knowledge-tree": {
      "command": "python",
      "args": ["D:/program/ai-knowledge-tree/mcp_server.py", "--root", "D:/program/ai-knowledge-tree"]
    }
  }
}
```

### 方式 B：Streamable HTTP（桌面端启动时自动开启，或独立启动）

打开桌面端 `AITree.exe`（默认同时监听 `http://127.0.0.1:8766/mcp`），或手动运行：

```bash
python D:/program/ai-knowledge-tree/mcp_server.py --http --port 8766
```

然后注册到 Claude Code：

```bash
claude mcp add --transport http ai-knowledge-tree http://127.0.0.1:8766/mcp
```

---

## 3. OpenAI Codex CLI 接入

编辑 `~/.codex/config.toml`：

### 方式 A：stdio（推荐）

```toml
[mcp_servers.ai_knowledge_tree]
command = "python"
args = ["D:/program/ai-knowledge-tree/mcp_server.py", "--root", "D:/program/ai-knowledge-tree"]
```

如果使用桌面 exe：

```toml
[mcp_servers.ai_knowledge_tree]
command = "D:/program/ai-knowledge-tree/release/AITreeStandalone/AITree.exe"
args = ["mcp", "--stdio"]
```

### 方式 B：Streamable HTTP

```toml
[mcp_servers.ai_knowledge_tree]
url = "http://127.0.0.1:8766/mcp"
```

---

## 4. Cursor / Windsurf / Antigravity 通用 JSON 配置

```json
{
  "mcpServers": {
    "ai-knowledge-tree": {
      "command": "python",
      "args": ["D:/program/ai-knowledge-tree/mcp_server.py"],
      "env": {
        "AITREE_ROOT": "D:/program/ai-knowledge-tree"
      }
    }
  }
}
```

---

## 5. CLI 端口（任意目录直接调用）

```bash
# 源码 CLI（--root 可指定任意知识库，不写则默认当前仓库或 AITREE_ROOT）
python D:/program/ai-knowledge-tree/kb.py --root ~/.pitfall-tree "C100"
python D:/program/ai-knowledge-tree/kb.py --root ~/.pitfall-tree list --categories
python D:/program/ai-knowledge-tree/kb.py --root ~/.pitfall-tree get KB-1 --full

# 桌面 exe 内置 CLI 转发（默认操作 ~/.pitfall-tree）
AITree.exe cli "C100"
AITree.exe cli list --categories
AITree.exe cli add --title "..." --trigger "..." --action "..." --verify "..." --tech general --category general
```
