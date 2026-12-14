#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
harvest.py - 跨项目 AI 坑点收割机（Cross-Project AI Pitfall Harvester）

从源项目根目录（默认 D:\\program）下各项目的 执行报告-已知坑点.md 解析坑点卡片，
挂载到 7 域 / 13 技术栈 / 30 分类的 taxonomy，并写出
database/records/<id>.json、database/index.json、taxonomy.json 与 taxonomy.yaml。

改动前必须读的三条设计约束
--------------------------
1. token 计量与裁剪只有一份实现：kbtokens.py。本文件不再自带副本——
   历史上的口径分裂（harvest 保守 / kb 严格 / verify 第三套）就是"同一件事各写一份"
   的直接后果，产物按一种口径生成、按另一种口径验收，测试永远修不好。
2. 写入是**非破坏性**的：只覆盖本次解析到的 record 文件，其余已存在的 record 原样
   保留（preserved），永不删除任何记录文件；taxonomy 以现有 taxonomy.json 为底做
   增量更新，而不是从 PROJECT_CONFIGS 从零重建骨架（从零重建会把 kb.py add 的手工
   卡片、源文件已删条目、以及非标准分类节点一起抹掉）。
3. expected_count 是历史基线，允许滞后于源文件。默认只 WARN，--strict 才硬失败。
   不要把常量"校准"到刚好相等——那正是过去反复手改常量、越改越错的根源。

零第三方依赖：只用标准库（tiktoken 由 kbtokens 内部可选使用）。
"""

import argparse
import collections
import copy
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path

# token 计量唯一实现。裁剪函数内部一律保守口径，与 harvest 历史行为一致；
# 需要"对外严格口径"的地方（如 verify）自己去 import kbtokens.count_tokens。
from kbtokens import (
    TIKTOKEN_AVAILABLE,
    count_tokens_conservative,
    enforce_token_ceiling,
    estimate_tokens,
    trim_to_tokens,
)

# 兼容旧名字：本工程历史上把 harvest.count_tokens 当作「保守口径」调用。
# 保留这个别名，老代码（以及任何 import harvest 的脚本）语义不变。
count_tokens = count_tokens_conservative

# Ensure UTF-8 output on Windows console
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


# 7 Domains, 13 Tech Stacks, EXACTLY 30 Categories
PROJECT_CONFIGS = [
    {
        "project": "模型优化",
        "source_subdir": "模型优化/跌倒检测主工程",  # 相对 D:\program；2026-12-11 重整后的实际位置
        "expected_count": 190,
        "prefix": "OPT",
        "slug": "opt",
        "domain_id": "ai_ml_optimization",
        "domain_name": "AI/ML & LLM Optimization",
        "tech_id": "vision_language_edge_llm",
        "tech_name": "Vision-Language & Edge LLM",
        "categories": {
            "vram_memory_optimization": {
                "name": "vRAM & Memory Optimization",
                "keywords": ["显存", "vram", "oom", "logits", "hidden", "lm_head", "batch", "token", "kv-cache", "贴顶", "内存", "溢出"]
            },
            "quantization_model_export": {
                "name": "Quantization & Model Export",
                "keywords": ["gguf", "qat", "ncnn", "pnnx", "onnx", "export", "量化", "int8", "int4", "fp16", "导出"]
            },
            "dataset_sampling": {
                "name": "Dataset & Sampling",
                "keywords": ["dataset", "数据集", "coco", "val2017", "抽帧", "采样", "fps", "跌倒", "正例", "反例", "标注", "视频"]
            },
            "environment_dependencies": {
                "name": "Environment & Dependencies",
                "keywords": ["torch", "cuda", "cu128", "pip", "transformers", "numpy", "mamba", "codec", "ffmpeg", "venv", "wheel", "dll", "安装", "环境", "版本", "powershell", "pwsh", "curl", "web_fetch", "harness", "ansi", "ascii", "path", "c盘", "脚本", "自动化", "编码"]
            },
            "model_architecture_inference": {
                "name": "Model Architecture & Inference",
                "keywords": ["mage-vl", "gemma", "qwen", "yolo", "pose", "keypoints", "weights", "checkpoint", "pipeline_tag", "权重", "推理", "模型", "架构"]
            },
            # Archive bucket for manual entries created by `kb.py add` (they are not
            # present in any project's 执行报告-已知坑点.md, so the parser yields 0 hits
            # here and the category stays empty on a re-harvest; it is declared anyway so
            # the node survives taxonomy rebuilds instead of orphaning those IDs again).
            "superseded_archives": {
                "name": "Superseded & Merged Archives",
                "keywords": ["superseded", "archive", "merged", "并入"]
            },
            # Bucket for manual/add-created entries whose own tech_id is "manual"
            # (KB manual-add cards and OPT source-only additions that are not
            # reproducible by the parser from any project file). Declared so a
            # taxonomy rebuild keeps the node instead of orphaning those IDs again.
            "manual_additions": {
                "name": "Manual Additions",
                "keywords": ["manual", "add", "manual-add", "手工", "补录"]
            }
        }
    },
    {
        "project": "keil-ai-loop",
        "expected_count": 100,
        "prefix": "KEIL",
        "slug": "keil",
        "domain_id": "embedded_systems_simulation",
        "domain_name": "Embedded Systems & MCU Simulation",
        "tech_id": "keil_c51_automation",
        "tech_name": "Keil C51 & Automation Bridge",
        "categories": {
            "keil_c51_compiler": {
                "name": "Keil C51 & Compiler Toolchain",
                "keywords": ["c51", "c100", "uvision", "µvision", "uv4", "bom", "utf-8", "列号", "诊断", "编译器", "hex", "报错", "编译", "头文件", "c141", "c129"]
            },
            "automation_bridge_ipc": {
                "name": "Automation Bridge & IPC",
                "keywords": ["electron", "node", "ipc", "server.mjs", "handleapi", "settings", "profile", "package.mjs", "服务", "通信", "api", "http", "json"]
            },
            "testing_mocks": {
                "name": "Testing & Mocks",
                "keywords": ["mock", "断言", "contains", "-like", "charset", "latin-1", "单测", "测试替身", "缓存", "测试", "判据", "用例"]
            },
            "ui_window_layout": {
                "name": "UI & Window Layout",
                "keywords": ["flex", "min-width", "monaco", "工具栏", "setwindowbounds", "setdevicemetrics", "视口", "布局", "窗口", "css", "dom"]
            }
        }
    },
    {
        "project": "proteus-bridge",
        "expected_count": 6,
        "prefix": "PROTEUS",
        "slug": "proteus",
        "domain_id": "embedded_systems_simulation",
        "domain_name": "Embedded Systems & MCU Simulation",
        "tech_id": "proteus_simulation_bridge",
        "tech_name": "Proteus Simulation & Virtual Bridge",
        "categories": {
            "proteus_simulation_com": {
                "name": "Proteus Simulation & COM",
                "keywords": ["proteus", "clsid", "注册表", ".pdsprj", "zip", "hh.exe", "com", "仿真", "powershell", "emptypipeelement", "get-content", "乱码", "编码", "管道"]
            }
        }
    },
    {
        "project": "screen-ocr-assistant",
        "expected_count": 73,
        "prefix": "SCREEN",
        "slug": "screen",
        "domain_id": "ocr_computer_vision",
        "domain_name": "OCR & Computer Vision",
        "tech_id": "android_screen_ocr",
        "tech_name": "Android Screen OCR & Accessibility",
        "categories": {
            "accessibility_service": {
                "name": "Android Accessibility & Service",
                "keywords": ["accessibilityservice", "无障碍", "coloros", "am force-stop", "action_click", "叶子节点", "无障碍服务", "节点", "点击", "服务"]
            },
            "emulator_display": {
                "name": "Emulator & Multi-Display",
                "keywords": ["mumu", "雷电", "displayid", "is_remote", "displaymetrics", "多标签", "shell.log", "模拟器", "屏幕", "分辨率", "显示"]
            },
            "ocr_engine_recognition": {
                "name": "OCR Engine & Text Recognition",
                "keywords": ["ml kit", "ocr", "paddleocr", "rapidocr", "逐字", "识别", "坐标", "引擎", "文字"]
            },
            "build_tooling": {
                "name": "Android Build & Tooling",
                "keywords": ["gradle", "jdk", "sdk", "minsdk", "run-as", "构建", "打包", "apk", "adb"]
            }
        }
    },
    {
        "project": "desktop-ocr-assistant",
        "expected_count": 23,
        "prefix": "DESKTOP",
        "slug": "desktop",
        "domain_id": "ocr_computer_vision",
        "domain_name": "OCR & Computer Vision",
        "tech_id": "desktop_window_ocr",
        "tech_name": "Desktop OCR & Window Capture",
        "categories": {
            "window_capture_dpi": {
                "name": "Window Capture & DPI",
                "keywords": ["dpi", "showwindow", "屏幕", "黑屏", "截图", "最大化", "窗口", "缩放", "捕获"]
            },
            "text_matching_flow": {
                "name": "OCR Text Matching & Flow",
                "keywords": ["ocr", "数字选项", "判断题", "相似度", "选项", "识别", "题目", "文本", "变化触发", "视频", "第一帧", "点击", "播放", "流程", "事件", "触发"]
            }
        }
    },
    {
        "project": "browser-ocr-assistant",
        "expected_count": 16,
        "prefix": "BROWSER",
        "slug": "browser",
        "domain_id": "ocr_computer_vision",
        "domain_name": "OCR & Computer Vision",
        "tech_id": "browser_extension_ocr",
        "tech_name": "Browser Extension OCR",
        "categories": {
            "tesseract_recognition": {
                "name": "Tesseract OCR & Recognition",
                "keywords": ["tesseract", "空格", "噪声", "高亮", "相似度", "判断题", "ocr", "识别"]
            },
            "webextension_browser_api": {
                "name": "WebExtension & Browser API",
                "keywords": ["getdisplaymedia", "csp", "worker", "cdp", "content script", "chrome", "扩展", "manifest"]
            }
        }
    },
    {
        "project": "resume-site",
        "expected_count": 46,
        "prefix": "RESUME",
        "slug": "resume",
        "domain_id": "web_frontend_userscript",
        "domain_name": "Web Frontend & Userscript",
        "tech_id": "cloudflare_pages_frontend",
        "tech_name": "Cloudflare Pages & Modern Frontend",
        "categories": {
            "cloudflare_pages_routing": {
                "name": "Cloudflare Pages & Routing",
                "keywords": ["pages", "wrangler", "turnstile", "cors", "access-control", "_headers", "hostname", "404", "路由", "部署", "cloudflare"]
            },
            "frontend_css_javascript": {
                "name": "CSS UI & Frontend JavaScript",
                "keywords": ["fa-", "fontawesome", "icons.css", "variables.css", "animations.css", "background", "flex", "样式", "图标", "css", "背景", "颜色", "form.js", "选择器", "联系表单", "dom", "event", "表单", "交互", "js", "javascript", "git", "powershell", "转码", "乱码", "build-icons", "编码", "构建", "npm"]
            }
        }
    },
    {
        "project": "tikuhai-ai-userscript",
        "expected_count": 35,
        "prefix": "TIKU",
        "slug": "tiku",
        "domain_id": "web_frontend_userscript",
        "domain_name": "Web Frontend & Userscript",
        "tech_id": "tampermonkey_dom_automation",
        "tech_name": "Tampermonkey & DOM Automation",
        "categories": {
            "dom_selectors": {
                "name": "DOM & Selectors",
                "keywords": ["dom", "选择器", "extractrawtext", "action_click", "iframe", "mutationobserver", "节点", "元素"]
            },
            "regex_parsing": {
                "name": "Regex & Parsing",
                "keywords": ["正则", "exec", "循环", "match", "split", "贪婪", "匹配"]
            },
            "userscript_runtime_sandbox": {
                "name": "Userscript Runtime & Sandbox",
                "keywords": ["vm", "沙箱", "pinia", "倍速", "播放器", "tampermonkey", "油猴", "脚本", "unsafewindow", "测试桩", "乱码", "powershell", "编码", "换源", "测试", "mock"]
            }
        }
    },
    {
        "project": "globalSpeed-master",
        "expected_count": 9,
        "prefix": "SPEED",
        "slug": "speed",
        "domain_id": "web_frontend_userscript",
        "domain_name": "Web Frontend & Userscript",
        "tech_id": "html5_media_extension",
        "tech_name": "HTML5 Media & Chrome Extension",
        "categories": {
            "media_extension_controls": {
                "name": "HTML5 Media Extension Controls",
                "keywords": ["localetools", "ispinned", "速度", "标签页", "文案", "chrome", "扩展", "倍速", "npm", "unix shell", "powershell", "乱码", "build", "node_modules", "构建", "脚本"]
            }
        }
    },
    {
        "project": "kicad-autoflow",
        "expected_count": 7,
        "prefix": "KICAD",
        "slug": "kicad",
        "domain_id": "eda_hardware",
        "domain_name": "EDA & Hardware",
        "tech_id": "kicad_pcb_automation",
        "tech_name": "KiCad PCB & Automation Workflow",
        "categories": {
            "kicad_pcb_automation": {
                "name": "KiCad PCB & Automation Workflow",
                "keywords": ["kicad", "静默安装", "/allusers", "github", "tuna", "cern", "镜像", "安装", "666660", "kicad-cli", "path", "向导", "配置", "gui", "命令行", "环境变量"]
            }
        }
    },
    {
        "project": "apk-analysis",
        "expected_count": 6,
        "prefix": "APK",
        "slug": "apk",
        "domain_id": "mobile_reverse_engineering",
        "domain_name": "Mobile & Android Reverse Engineering",
        "tech_id": "android_reverse_analysis",
        "tech_name": "Android Reverse & Static/Dynamic Analysis",
        "categories": {
            "android_reverse_analysis": {
                "name": "Android Reverse & Static/Dynamic Analysis",
                "keywords": ["decompile", "jadx", "r8", "retrofit", "manifest", "package", "注解", "反编译", "混淆", "path", "phase 6", "设备", "快照", "环境", "真机", "模拟器"]
            }
        }
    },
    {
        "project": "marxism_social_practice_ppt",
        "expected_count": 3,
        "prefix": "PPT",
        "slug": "ppt",
        "domain_id": "office_docs_automation",
        "domain_name": "Office & Docs Automation",
        "tech_id": "pptx_presentation_automation",
        "tech_name": "python-pptx Presentation Automation",
        "categories": {
            "pptx_presentation_automation": {
                "name": "python-pptx Presentation Automation",
                "keywords": ["pptx", "排版", "重叠", "形状", "文字", "幻灯片", "母版", "powershell", "变量名", "path", "venv", "脚本", "环境"]
            }
        }
    },
    {
        "project": "drawio-bridge",
        "expected_count": 0,
        "prefix": "DRAWIO",
        "slug": "drawio",
        "domain_id": "office_docs_automation",
        "domain_name": "Office & Docs Automation",
        "tech_id": "drawio_diagramming_bridge",
        "tech_name": "Draw.io Diagramming & Bridge",
        "categories": {
            "diagramming_bridge": {
                "name": "Diagramming Bridge",
                "keywords": ["drawio", "diagram", "xml", "svg", "流程图", "cdp", "editorui"]
            }
        }
    }
]

# Parsing Regular Expressions
HEAD_REGEX = re.compile(
    r"^\s*-\s*\*\*(?P<head>.+?)\*\*(?:\s*（(?P<note>[^）]+)）)?\s*[:：]\s*(?P<rest>.*)$"
)
HOW_TO_REGEX = re.compile(
    r"(?:(?:→|->)\s*)?\*\*(?:怎么做|做法|解决方案|解法|处理办法|修复办法)\*\*[：:]?\s*"
)
VERIF_REGEX = re.compile(
    r"\*\*(?:判据|验证|验收|检查)\*\*[：:]\s*(.*)$"
)

# Entry-ID token shape: "<PREFIX>-<digits><optional letter suffix>", e.g. OPT-138 / OPT-138b.
# The trailing letter is the de-duplication suffix harvest itself emits when one local_id
# appears twice in a project's pitfall file, so natural order must keep "138" before "138b".
ENTRY_ID_REGEX = re.compile(r"^(?P<prefix>[A-Za-z]+)-(?P<num>\d+)(?P<suffix>[A-Za-z]*)$")

def natural_entry_key(entry_id: str):
    """Sort key for taxonomy entry IDs: (letter prefix, numeric part, letter suffix).

    Non-conforming IDs sort after conforming ones, ordered by their raw string, so the
    sort is total and never raises on unexpected input.
    """
    m = ENTRY_ID_REGEX.match(entry_id)
    if not m:
        return (1, entry_id, 0, "")
    return (0, m.group("prefix"), int(m.group("num")), m.group("suffix"))

def sort_taxonomy_entries(taxonomy_data: dict) -> dict:
    """Sort every category's `entries` array into natural order, in place.

    Pure permutation: the element multiset of each array is guaranteed unchanged, so no
    ID is ever added, dropped or rewritten by this function.
    """
    for dom in taxonomy_data["domains"].values():
        for tech in dom["tech_stacks"].values():
            for cat in tech["categories"].values():
                ents = cat["entries"]
                cat["entries"] = sorted(ents, key=natural_entry_key)
                assert sorted(ents) == sorted(cat["entries"]) and len(ents) == len(cat["entries"]), \
                    f"sorting changed the element multiset of a category: {cat.get('name')}"
    return taxonomy_data

def clean_markdown_symbols(text: str) -> str:
    """Strip markdown bold/backticks/underscores."""
    s = re.sub(r"[*`_]", "", text)
    return re.sub(r"\s+", " ", s).strip()

GENERIC_VERIFICATION = "核对编译输出及日志无报错"


def extract_verification_step(verif_text: str, solution_text: str, project_name: str = "") -> str:
    """Extract a concrete, source-grounded verification; use a generic fallback only last."""
    def usable(text):
        value = clean_markdown_symbols(text)
        if len(value) < 4:
            return ""
        if "核对前置" in value or value in {GENERIC_VERIFICATION, "验证", "检查", "确认"}:
            return ""
        return value

    explicit = usable(verif_text)
    if explicit:
        return explicit

    # Prefer a complete sentence containing both an observable check and a concrete
    # command/expected result. This covers phrasing such as "跑 npm test，所有用例通过".
    sentences = [s.strip() for s in re.split(r"[。；;\n]+", clean_markdown_symbols(solution_text)) if s.strip()]
    check_re = re.compile(r"核对|验证|验收|检查|确认|判据|预期|期望|应(?:为|显示|返回|输出)|看到|显示|返回|输出|无报错|通过|退出码|判断|实测|复现|回归|重新(?:运行|执行|加载|测试)|再(?:运行|执行|测试)|跑一次|exit(?:\s+code)?|test|check|verify|diff|status|log", re.I)
    concrete_re = re.compile(r"`|[0-9]|命令|脚本|日志|输出|界面|页面|文件|结果|报错|错误|成功|失败|通过|符合|一致|消失|不再|正常", re.I)
    candidates = [s for s in sentences if check_re.search(s)]
    concrete = [s for s in candidates if concrete_re.search(s)]
    for sentence in reversed(concrete or candidates):
        if len(sentence) <= 100:
            return sentence.strip("，,.;:： ")

    # A bare executable check command is more useful than a fabricated generic check.
    code_spans = re.findall(r"`([^`\n]+)`", solution_text)
    command_re = re.compile(r"(?:^|\s)(?:npm|pnpm|yarn|pytest|python(?:3)?|node|adb|gradle|git|curl|diff|cmp|grep|rg|kicad-cli|jadx|uv4|uvision|mono|dotnet|make|cmake|get-date)(?:\s|$)|(?:^|\s)(?:--check|--test|--verify|--status|--diff|--version)(?:\s|$)|(?:is_available|isinstance|getattr|type\()", re.I)
    for command in reversed(code_spans):
        command = command.strip()
        if command_re.search(command):
            return f"执行 `{command}`，核对退出码与预期输出"

    return GENERIC_VERIFICATION

def distill_compact_single(cid: str, title: str, trigger: str, solution: str, verification: str = "") -> str:
    """Generate compact action card for single result with verification (strictly <= 78 tokens, guaranteed < 100)."""
    t_clean = clean_markdown_symbols(title)
    tr_clean = clean_markdown_symbols(trigger)
    tr_clean = re.sub(r"^(在|由于|因为|当|如果)", "", tr_clean)
    sl_clean = clean_markdown_symbols(solution)
    v_clean = clean_markdown_symbols(verification) if verification else "核对编译输出及日志无报错"

    t_part = trim_to_tokens(t_clean, 12)
    tr_part = trim_to_tokens(tr_clean, 14)
    sl_part = trim_to_tokens(sl_clean, 18)
    v_part = trim_to_tokens(v_clean, 14)

    res = f"[{cid}] {t_part}\n触发: {tr_part}\n解法: {sl_part}\n验证: {v_part}"

    # Balanced adaptive chunk trimming: prevents any single section from collapsing
    iters = 0
    while count_tokens(res) > 78 and iters < 25:
        iters += 1
        overshoot = count_tokens(res) - 78
        cut = max(2, int(overshoot * 0.6))
        candidates = []
        if len(sl_part) > 8:
            candidates.append(('sl', len(sl_part) / 14.0))
        if len(tr_part) > 6:
            candidates.append(('tr', len(tr_part) / 10.0))
        if len(v_part) > 6:
            candidates.append(('v', len(v_part) / 10.0))
        if len(t_part) > 6:
            candidates.append(('t', len(t_part) / 10.0))
        if not candidates:
            break
        pick = max(candidates, key=lambda c: c[1])[0]
        if pick == 'sl':
            sl_part = sl_part[:-min(cut, len(sl_part)-6)].rstrip("，；。、,.; :：")
        elif pick == 'tr':
            tr_part = tr_part[:-min(cut, len(tr_part)-5)].rstrip("，；。、,.; :：")
        elif pick == 'v':
            v_part = v_part[:-min(cut, len(v_part)-5)].rstrip("，；。、,.; :：")
        elif pick == 't':
            t_part = t_part[:-min(cut, len(t_part)-5)].rstrip("，；。、,.; :：")
        res = f"[{cid}] {t_part}\n触发: {tr_part}\n解法: {sl_part}\n验证: {v_part}"

    return res

def distill_compact_multi(cid: str, title: str, trigger: str, solution: str) -> str:
    """Generate single-line compact antidote for top-3 results (strictly <= 26 tokens)."""
    t_clean = clean_markdown_symbols(title)
    sl_clean = clean_markdown_symbols(solution)
    parts = re.split(r"[；;。]", sl_clean)
    core = parts[0].strip() if parts else sl_clean
    
    t_short = trim_to_tokens(t_clean, 8)
    core_short = trim_to_tokens(core, 10)
    
    res = f"[{cid}] {t_short}: {core_short}"
    while count_tokens(res) > 26 and len(core_short) > 2:
        core_short = core_short[:-1].rstrip("，；。、,.; :：")
        res = f"[{cid}] {t_short}: {core_short}"
    while count_tokens(res) > 26 and len(t_short) > 2:
        t_short = t_short[:-1].rstrip("，；。、,.; :：")
        res = f"[{cid}] {t_short}: {core_short}"
        
    return res


# ---------------------------------------------------------------------------
# 别名抽取
# ---------------------------------------------------------------------------
# 旧实现 `for w in re.findall(r"\b[a-zA-Z]{3,15}\b", raw_line): aliases.add(w)`
# 把原文里每个英文单词（the / and / for / with ...）都塞进别名，两个后果：
#   * index.json 随源文件膨胀（别名是索引里最大的一坨）；
#   * 检索误命中——查 "for" 之类虚词能命中一大片无关卡片。
# 新规则只收「标识符形状」的 token，纯小写普通单词则只认「已知地标词表」，
# 词表直接从 PROJECT_CONFIGS 的 keywords 派生，不另抄一份，避免再次漂移。

# 判定「这个词像标识符，而不是普通英文单词」。
# 不用一条大正则的原因：PascalCase（NsisMultiUser / ReadAllBytes）和
# 下划线形态（_headers）用正则写会互相吃掉边界，函数式判断更直观、更好维护。
def _is_identifier(tok: str) -> bool:
    if any(ch.isdigit() for ch in tok) or any(ch in "_.-" for ch in tok):
        return True                              # c51 / kv-cache / torch.cuda / 0xEF
    if len(tok) >= 2 and tok.isupper():
        return True                              # 全大写缩写 / 错误码: BOM / CRLF / OCR / C100
    return any(ch.isupper() for ch in tok[1:])   # 驼峰 / PascalCase: minWidth / ReadAllBytes


_CODE_WORD_RE = re.compile(r"[a-zA-Z0-9_\.\-]{2,25}")
_ERROR_CODE_RE = re.compile(r"\b[A-Za-z]\d{2,4}\b|\b0x[0-9A-Fa-f]{2,6}\b|\b[A-Z]{2,12}\b")
_PLAIN_WORD_RE = re.compile(r"\b[a-zA-Z][a-zA-Z0-9_\.\-]{2,24}\b")

# 地标词表 = 所有分类关键词（小写）。jadx / torch / kicad / bom 这类术语靠它兜底，
# 它们既不是驼峰也不带数字，纯靠形状判断会被丢掉。
_LANDMARK_WORDS = {
    str(kw).lower()
    for _cfg in PROJECT_CONFIGS
    for _cat in _cfg["categories"].values()
    for kw in _cat["keywords"]
}

# 英文虚词与过于普遍的词：即便形状合格也丢——它们不携带领域信息，只制造噪音。
_ALIAS_STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "these", "those", "from", "into",
    "are", "was", "were", "not", "but", "you", "all", "any", "can", "has", "have",
    "will", "then", "than", "them", "they", "when", "what", "how", "why", "use",
    "used", "using", "also", "only", "some", "such", "more", "most", "very", "each",
    "code", "error", "errors", "test", "tests", "file", "files", "line", "lines",
    "step", "case", "true", "false", "null", "none", "add", "must", "should",
    "first", "next", "after", "before", "work", "works", "done", "same", "other",
    "path", "thing", "things", "problem", "issue",
    "etc", "e.g", "i.e", "vs", "via", "per", "yet", "its",
}

# 显式地标：这些 ID 的别名是历史契约（CLI 查询、E2E 测试都直接依赖），
# 无论通用规则怎么收紧都必须保留。
_LANDMARK_ALIASES = {
    "KEIL-5": ["C100", "c100", "unprintable", "BOM", "bom", "UTF-8", "0xEF", "0xBB",
               "0xBF", "C141", "C129", "keil-loop-005"],
    "KICAD-1": ["666660", "NsisMultiUser", "allusers"],
}


def _keep_alias(word: str) -> bool:
    """别名准入：停用词一律不要，其余只认「地标词」或「标识符形状」。"""
    low = word.lower()
    if low in _ALIAS_STOPWORDS:
        return False
    if low in _LANDMARK_WORDS:
        return True
    return _is_identifier(word)


def extract_aliases(raw_line: str, cid: str, local_id: str, slug: str, title: str) -> list[str]:
    """抽取检索别名：ID 变体 + 代码 token + 错误码 + 标识符形状的技术词。

    返回按「长度降序」排好的列表——长别名更具体，kb.py 打分时天然优先。
    """
    aliases = {
        cid,
        cid.lower(),
        local_id,
        f"{slug}-{int(local_id):03d}" if local_id.isdigit() else f"{slug}-{local_id}",
        f"{slug}_{int(local_id):03d}" if local_id.isdigit() else f"{slug}_{local_id}",
        f"{slug}-{local_id}",
        f"{slug}{local_id}",
    }

    aliases.update(_LANDMARK_ALIASES.get(cid, ()))

    # 反引号里的内容通常是命令 / 路径 / 变量名：拆词后仍要过一遍准入，
    # 否则 `for i in ...` 这种 shell 片段会把 for / in 之类的虚词重新带回来。
    for code_span in re.findall(r"`([^`]+)`", raw_line):
        for word in _CODE_WORD_RE.findall(code_span):
            if not any(ch.isalnum() for ch in word):
                continue  # 纯标点碎片（'...' / '==='）没有检索价值
            if word.isdigit() and len(word) < 3:
                continue
            if _keep_alias(word):
                aliases.add(word)

    # 编译器错误码 / 十六进制字节 / 全大写缩写（C100 / 0xEF / BOM / CRLF）
    for code in _ERROR_CODE_RE.findall(raw_line):
        if _keep_alias(code):
            aliases.add(code)

    # 正文英文词：只留地标词与标识符形状的，普通单词视为噪音
    for word in _PLAIN_WORD_RE.findall(raw_line):
        if _keep_alias(word):
            aliases.add(word)

    return sorted(aliases, key=lambda x: (-len(x), x))


def parse_project_file(proj_dir: Path, cfg: dict):
    """Parse one project's 执行报告-已知坑点.md using 3-tier fallback parser."""
    file_path = proj_dir / cfg.get("source_subdir", cfg["project"]) / "执行报告-已知坑点.md"
    if not file_path.exists():
        print(f"[-] Warning: {file_path} not found.")
        return []

    with open(file_path, "r", encoding="utf-8") as f:
        raw_lines = f.readlines()

    # Step 1: Merge continuation lines
    cleaned_lines = []
    i = 0
    while i < len(raw_lines):
        line = raw_lines[i]
        while i + 1 < len(raw_lines) and not raw_lines[i + 1].strip().startswith(("-", "#", ">", "*")):
            line = line.rstrip("\r\n") + " " + raw_lines[i + 1].lstrip()
            i += 1
        s = line.strip()
        if s.startswith("- "):
            cleaned_lines.append(s)
        i += 1

    # Step 2: Extract entries
    entries = []
    seen_ids = set()
    seen_canonical_ids = {}
    for idx, raw_bullet in enumerate(cleaned_lines, 1):
        m = HEAD_REGEX.match(raw_bullet)
        if not m:
            continue

        head = m.group("head").strip()
        note = m.group("note") or ""
        rest = m.group("rest").strip()

        # Split head into ID and title
        head_parts = head.split(None, 1)
        local_id = head_parts[0]
        title = head_parts[1].strip() if len(head_parts) > 1 else head_parts[0]
        if note:
            title = f"{title}（{note}）"

        # Check for explicit verification / criterion
        verif = ""
        v_match = VERIF_REGEX.search(rest)
        if v_match:
            verif = v_match.group(1).strip()
            rest = rest[:v_match.start()].strip()

        # 3-Tier Fallback for Trigger and Solution
        m_how = HOW_TO_REGEX.search(rest)
        if m_how:
            trigger = rest[:m_how.start()].strip()
            solution = rest[m_how.end():].strip()
        elif "→" in rest:
            parts = rest.split("→", 1)
            trigger = parts[0].strip()
            solution = parts[1].strip()
        elif "->" in rest:
            parts = rest.split("->", 1)
            trigger = parts[0].strip()
            solution = parts[1].strip()
        else:
            trigger = rest
            solution = "参考触发条件描述排查并避免同类错误。"

        if trigger.endswith("→") or trigger.endswith("->"):
            trigger = trigger.rstrip("→->").strip()

        suffix = ""
        if local_id in seen_ids:
            suffix = "b"
        seen_ids.add(local_id)

        canonical_id = f"{cfg['prefix']}-{local_id}{suffix}"
        if canonical_id in seen_canonical_ids:
            raise ValueError(
                f"{file_path}: 重复 canonical ID {canonical_id}（条目 {idx} 与 {seen_canonical_ids[canonical_id]}）"
            )
        seen_canonical_ids[canonical_id] = idx
        slug_id = f"{cfg['slug']}-{int(local_id):03d}{suffix}" if local_id.isdigit() else f"{cfg['slug']}-{local_id}{suffix}"

        # Classify into Category based on keywords
        full_text_lower = f"{title} {trigger} {solution}".lower()
        best_cat_id = list(cfg["categories"].keys())[0]
        best_cat_info = cfg["categories"][best_cat_id]
        max_score = -1

        for cat_id, cat_info in cfg["categories"].items():
            score = 0
            for kw in cat_info["keywords"]:
                kw_lower = kw.lower()
                if kw_lower in title.lower():
                    score += 3
                elif kw_lower in full_text_lower:
                    score += 1
            if score > max_score:
                max_score = score
                best_cat_id = cat_id
                best_cat_info = cat_info

        # Synthesize anti-pattern description
        anti_pattern = ""
        if "误以为" in full_text_lower or "别以为" in full_text_lower or "误报" in full_text_lower:
            anti_pattern = "将表面假错或现象误认为真实根因，盲目排查表面语法或配置。"
        elif "贴顶" in full_text_lower or "oom" in full_text_lower or "溢出" in full_text_lower:
            anti_pattern = "未做显存或内存动态保护与切片，导致峰值直接贴顶引发崩溃。"
        else:
            anti_pattern = f"忽略 {cfg['tech_name']} 环境边界约束与规范，直接按常规假设编码。"

        # Generate tags
        tags = set()
        tags.add(cfg["prefix"])
        tags.add(cfg["slug"])
        tags.add(cfg["project"])
        tags.add(best_cat_info["name"])
        for kw in best_cat_info["keywords"][:6]:
            if kw.lower() in full_text_lower:
                tags.add(kw)

        # Extract actionable verification step
        v_extracted = extract_verification_step(verif, solution, cfg["project"])

        # Generate compact representations
        cs = distill_compact_single(canonical_id, title, trigger, solution, v_extracted)
        cm = distill_compact_multi(canonical_id, title, trigger, solution)

        # Generate aliases
        aliases = extract_aliases(raw_bullet, canonical_id, local_id, cfg["slug"], title)

        entries.append({
            "id": canonical_id,
            "slug": slug_id,
            "original_id": local_id,
            "project": cfg["project"],
            "domain": cfg["domain_name"],
            "domain_id": cfg["domain_id"],
            "tech": cfg["tech_name"],
            "tech_id": cfg["tech_id"],
            "category": best_cat_info["name"],
            "category_id": best_cat_id,
            "title": title,
            "trigger_conditions": trigger,
            "anti_patterns": anti_pattern,
            "solutions": solution,
            "verification_commands": v_extracted,
            "tags": sorted(list(tags)),
            "aliases": aliases,
            "compact_single": cs,
            "compact_multi": cm,
            "raw": raw_bullet
        })

    return entries


def _atomic_write_text(path: Path, text: str) -> None:
    """Write one complete UTF-8 file, then atomically replace the destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    temporary_path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _atomic_write_json(path: Path, data, *, indent: int) -> None:
    # Serialize before touching the destination so a serialization error cannot truncate it.
    text = json.dumps(data, ensure_ascii=False, indent=indent)
    _atomic_write_text(path, text)


def write_taxonomy_yaml(taxonomy_data: dict, tax_yaml_path: Path) -> None:
    """Atomically write the derived human-readable mirror of taxonomy.json."""
    _atomic_write_text(tax_yaml_path, _render_taxonomy_yaml(taxonomy_data))


def _render_taxonomy_yaml(taxonomy_data: dict) -> str:
    """Serialize taxonomy without third-party dependencies or partial target writes."""
    out = io.StringIO()
    out.write("# taxonomy.yaml - Cross-Project Knowledge Taxonomy\n")
    out.write("# DERIVED FILE: generated from taxonomy_data / taxonomy.json by harvest.py write_taxonomy_yaml().\n")
    out.write("# Do not edit by hand; re-run harvest.py (or mount into taxonomy.json) instead.\n")
    out.write(f'version: "{taxonomy_data["version"]}"\n')
    out.write(f'total_entries: {taxonomy_data["total_entries"]}\n')
    out.write("domains:\n")
    for d_id, d_data in taxonomy_data["domains"].items():
        out.write(f'  {d_id}:\n')
        out.write(f'    name: "{d_data["name"]}"\n')
        out.write("    tech_stacks:\n")
        for t_id, t_data in d_data["tech_stacks"].items():
            out.write(f'      {t_id}:\n')
            out.write(f'        name: "{t_data["name"]}"\n')
            out.write(f'        project_source: "{t_data["project_source"]}"\n')
            out.write(f'        slug: "{t_data["slug"]}"\n')
            out.write(f'        prefix: "{t_data["prefix"]}"\n')
            out.write("        categories:\n")
            for c_id, c_data in t_data["categories"].items():
                out.write(f'          {c_id}:\n')
                out.write(f'            name: "{c_data["name"]}"\n')
                kw_str = ", ".join(f'"{kw}"' for kw in c_data["keywords"])
                out.write(f'            keywords: [{kw_str}]\n')
                ent_str = ", ".join(f'"{eid}"' for eid in c_data["entries"])
                out.write(f'            entries: [{ent_str}]\n')
    return out.getvalue()


# ---------------------------------------------------------------------------
# 库状态读取（非破坏性写入的基础）
# ---------------------------------------------------------------------------

def load_records(records_dir: Path) -> dict:
    """读取 database/records/*.json 为 {id: record}。

    坏文件只警告不中断：一条记录格式坏了不该让整个收割停摆，更不该被静默丢弃。
    """
    records = {}
    if not records_dir.exists():
        return records
    for path in sorted(records_dir.glob("*.json")):
        try:
            with open(path, "r", encoding="utf-8") as f:
                rec = json.load(f)
        except Exception as exc:
            print(f"[WARN] 记录解析失败，已跳过且保留文件：{path.name}: {exc}")
            continue
        rid = rec.get("id") or path.stem
        records[str(rid)] = rec
    return records


def index_entry_from_record(rec: dict, rid: str = None) -> dict:
    """由 record 重建 index 条目（字段形状必须与解析产物完全一致）。

    preserved 条目本次没有解析结果，只能从 record 文件回填；字段少一个，
    kb.py 查询就会踩空，所以这里保持与 harvest 写 index 时同一个构造函数。
    取值全部走 get + 默认值：一条手工卡缺字段不该让整次重建崩掉。
    """
    rid = rid or rec.get("id") or ""

    def text(key):
        return str(rec.get(key) or "")

    return {
        "title": text("title"),
        "project": text("project"),
        "domain": text("domain"),
        "category": text("category"),
        "trigger_summary": text("trigger_conditions")[:50],
        "action_summary": text("solutions")[:60],
        "verification": text("verification_commands")[:40],
        "tags": rec.get("tags") or [],
        "aliases": rec.get("aliases") or [],
        "compact_single": text("compact_single"),
        "compact_multi": text("compact_multi"),
        "record_file": f"database/records/{rid}.json",
    }


# ---------------------------------------------------------------------------
# taxonomy 增量重建
# ---------------------------------------------------------------------------

def _iter_categories(tax: dict):
    """遍历 (domain_id, tech_id, category_id, category_dict)。"""
    for dom_id, dom in tax.get("domains", {}).items():
        for tech_id, tech in dom.get("tech_stacks", {}).items():
            for cat_id, cat in tech.get("categories", {}).items():
                yield dom_id, tech_id, cat_id, cat


def _collect_mounts(tax: dict) -> dict:
    """id -> (domain, tech, category)，即"它原来挂在哪儿"。"""
    mounts = {}
    for dom_id, tech_id, cat_id, cat in _iter_categories(tax):
        for eid in cat.get("entries", []):
            mounts.setdefault(str(eid), (dom_id, tech_id, cat_id))
    return mounts


def _ensure_skeleton(tax: dict, configs: list) -> None:
    """以现有 taxonomy 为底，补齐配置里的域/技术栈/分类，并刷新名称与关键词。

    只增不删：配置里没有的历史分类/技术栈原样留下（它们可能还挂着 preserved ID）；
    配置里有的则用配置值覆盖名称与关键词，保证 taxonomy 与解析规则同源。
    """
    domains = tax.setdefault("domains", {})
    for cfg in configs:
        dom = domains.setdefault(cfg["domain_id"], {"name": cfg["domain_name"], "tech_stacks": {}})
        dom.setdefault("name", cfg["domain_name"])
        dom["name"] = cfg["domain_name"]
        techs = dom.setdefault("tech_stacks", {})
        tech = techs.setdefault(cfg["tech_id"], {"categories": {}})
        tech["name"] = cfg["tech_name"]
        tech["project_source"] = cfg["project"]
        tech["slug"] = cfg["slug"]
        tech["prefix"] = cfg["prefix"]
        cats = tech.setdefault("categories", {})
        for cat_id, cat_cfg in cfg["categories"].items():
            cat = cats.setdefault(cat_id, {"entries": []})
            cat["name"] = cat_cfg["name"]
            cat["keywords"] = list(cat_cfg["keywords"])
            cat.setdefault("entries", [])


def _fallback_target(tax: dict):
    """最后兜底挂载点：优先 manual_additions 归档桶，否则第一个可用分类。

    兜底的意义是"宁可挂错位置，也不能让一条记录既在 records 里又不在 taxonomy 里"，
    否则四向计数必然破，且 kb.py 查不到它。
    """
    for dom_id, tech_id, cat_id, _cat in _iter_categories(tax):
        if cat_id == "manual_additions":
            return dom_id, tech_id, cat_id
    for dom_id, tech_id, cat_id, _cat in _iter_categories(tax):
        return dom_id, tech_id, cat_id
    return None


def _anchor_for(rec: dict, old_mounts: dict, tax: dict):
    """给一条 preserved 记录找挂载位置，返回 (domain, tech, category) 或 None。"""
    rid = str(rec.get("id"))
    rec_dom = rec.get("domain_id")
    rec_tech = rec.get("tech_id")
    rec_cat = rec.get("category_id")

    dom = tax["domains"].get(rec_dom)
    if dom:
        tech = dom["tech_stacks"].get(rec_tech)
        if tech:
            cats = tech["categories"]
            if rec_cat in cats:
                return (rec_dom, rec_tech, rec_cat)
            # 分类不存在（典型：record 自带 category_id="manual" 的旧卡）：
            # 挂回该技术栈首个分类，而不是新增分类节点——新增会悄悄改变分类总数。
            if cats:
                return (rec_dom, rec_tech, next(iter(cats)))

    # record 自带的锚点用不上，就留在它原来的分类位置
    old = old_mounts.get(rid)
    if old and old[0] in tax["domains"]:
        techs = tax["domains"][old[0]]["tech_stacks"]
        if old[1] in techs and old[2] in techs[old[1]]["categories"]:
            return old

    if dom:
        for tech_id, tech in dom["tech_stacks"].items():
            if tech["categories"]:
                return (rec_dom, tech_id, next(iter(tech["categories"])))
    return None


def rebuild_taxonomy(existing_tax, parsed_entries: list, preserved_records: dict):
    """增量重建 taxonomy。

    返回 (taxonomy_data, mounted: {id: (dom,tech,cat)}, fallback_ids: [id])。
    步骤：现有结构为底 -> 补骨架 -> 清空 entries -> 先挂本次解析结果 ->
    再按 record 自带锚点/原位置挂回 preserved。永不丢弃 ID。
    """
    if existing_tax:
        tax = copy.deepcopy(existing_tax)
    else:
        tax = {"version": "1.0", "total_entries": 0, "domains": {}}
    tax.setdefault("version", "1.0")
    tax.setdefault("domains", {})

    old_mounts = _collect_mounts(tax)
    _ensure_skeleton(tax, PROJECT_CONFIGS)

    for _dom_id, _tech_id, _cat_id, cat in _iter_categories(tax):
        cat["entries"] = []

    mounted = {}

    def put(eid, dom_id, tech_id, cat_id):
        tax["domains"][dom_id]["tech_stacks"][tech_id]["categories"][cat_id]["entries"].append(eid)
        mounted[eid] = (dom_id, tech_id, cat_id)

    for e in parsed_entries:
        put(e["id"], e["domain_id"], e["tech_id"], e["category_id"])

    fallback_ids = []
    for rid in sorted(preserved_records):
        if rid in mounted:  # 防御：parsed 与 preserved 按定义不相交
            continue
        target = _anchor_for(preserved_records[rid], old_mounts, tax)
        if target is None:
            fallback_ids.append(rid)
            target = _fallback_target(tax)
            if target is None:
                continue
        put(rid, target[0], target[1], target[2])

    return tax, mounted, fallback_ids


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """CLI：无参数 = 全量非破坏性重建（旧用法保持可用）。"""
    parser = argparse.ArgumentParser(
        prog="harvest.py",
        description="跨项目 AI 坑点收割机（默认：非破坏性全量重建）",
    )
    parser.add_argument(
        "--base-dir",
        default=os.environ.get("KB_BASE_DIR", r"D:\program"),
        help="源项目根目录（含各项目子目录），默认取环境变量 KB_BASE_DIR，否则 D:\\program",
    )
    parser.add_argument(
        "--out-dir",
        default=str(Path(__file__).resolve().parent),
        help="输出目录（写 database/ 与 taxonomy.*），默认脚本所在目录",
    )
    parser.add_argument("--dry-run", action="store_true", help="只解析不写盘，打印每项目解析数与分类分布")
    parser.add_argument("--check", action="store_true", help="只比对不写盘，列出「源有库没有」「库有源没有」")
    parser.add_argument("--strict", action="store_true", help="把 expected_count 的 WARN 升级为硬失败（CI 用）")
    return parser


def _warn_count_mismatch(label: str, actual: int, expected: int) -> bool:
    """打印计数偏差；返回是否偏差。默认只是 WARN——基线允许滞后于源文件。"""
    diff = actual - expected
    if diff == 0:
        return False
    print(f"[WARN] {label} 解析 {actual} 条 / 预期 {expected} 条（差 {diff:+d}）")
    return True


def _print_distribution(entries: list) -> None:
    dist = {}
    for e in entries:
        dist[e["category"]] = dist.get(e["category"], 0) + 1
    if not dist:
        print("      分类分布: （无条目）")
        return
    parts = [f"{name}={n}" for name, n in sorted(dist.items(), key=lambda kv: (-kv[1], kv[0]))]
    print("      分类分布: " + ", ".join(parts))


def _print_id_list(title: str, ids: list, limit: int = 10) -> None:
    print(f"{title}: {len(ids)}")
    for rid in ids[:limit]:
        print(f"    {rid}")
    if len(ids) > limit:
        print(f"    …（其余 {len(ids) - limit} 条略）")


def _validate_consistency(record_ids: set, record_file_ids: set, search_index: dict,
                          taxonomy_data: dict) -> tuple[list, dict]:
    """Validate four-way membership/counts and unique taxonomy mounts before writing."""
    mounts = [str(eid) for _dom, _tech, _cat, cat in _iter_categories(taxonomy_data)
              for eid in cat.get("entries", [])]
    mounted_ids = set(mounts)
    index_ids = set(search_index)
    counts = {
        "records 文件": len(record_file_ids),
        "index 条数": len(index_ids),
        "taxonomy 挂载": len(mounts),
        "total_entries": taxonomy_data.get("total_entries"),
    }
    errors = []
    if len(set(counts.values())) != 1:
        errors.append("四向计数不一致：" + ", ".join(f"{k}={v}" for k, v in counts.items()))
    duplicate_ids = sorted(eid for eid, count in collections.Counter(mounts).items() if count > 1)
    if duplicate_ids:
        errors.append(f"taxonomy 重复挂载 {len(duplicate_ids)} 条：{duplicate_ids[:8]}")
    expected = set(record_ids)
    for label, actual in (("record 文件", record_file_ids), ("index", index_ids),
                          ("taxonomy", mounted_ids)):
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        if missing:
            errors.append(f"{label} 缺少 {len(missing)} 条：{missing[:8]}")
        if extra:
            errors.append(f"{label} 多出 {len(extra)} 条：{extra[:8]}")
    return errors, counts


def _report_structure_errors(errors: list) -> None:
    for error in errors:
        print(f"[FAIL] {error}", file=sys.stderr)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    base_dir = Path(args.base_dir)
    out_dir = Path(args.out_dir)
    db_dir = out_dir / "database"
    records_dir = db_dir / "records"
    index_path = db_dir / "index.json"
    tax_json_path = out_dir / "taxonomy.json"
    tax_yaml_path = out_dir / "taxonomy.yaml"

    mode = "DRY-RUN" if args.dry_run else ("CHECK" if args.check else "REBUILD")
    expected_total = sum(cfg["expected_count"] for cfg in PROJECT_CONFIGS)

    print("==================================================================")
    print(f"{'Cross-Project AI Pitfall Harvester':^50}")
    print(f"  mode={mode}  base_dir={base_dir}  out_dir={out_dir}")
    print("==================================================================")

    if not base_dir.exists():
        print(f"[FAIL] 源目录不存在：{base_dir}", file=sys.stderr)
        return 2

    parsed_entries = []
    mismatch = False
    seen_canonical_ids = {}
    try:
        for cfg in PROJECT_CONFIGS:
            entries = parse_project_file(base_dir, cfg)
            for entry in entries:
                cid = entry["id"]
                if cid in seen_canonical_ids:
                    raise ValueError(f"重复 canonical ID {cid}（{seen_canonical_ids[cid]} 与 {cfg['project']}）")
                seen_canonical_ids[cid] = cfg["project"]
            parsed_entries.extend(entries)
            print(f"[*] {cfg['project']:<28}: 解析 {len(entries):>3} / 预期 {cfg['expected_count']:>3}")
            mismatch |= _warn_count_mismatch(f"项目 {cfg['project']}", len(entries), cfg["expected_count"])
            if args.dry_run:
                _print_distribution(entries)
    except (OSError, ValueError) as exc:
        print(f"[FAIL] 解析失败，未写盘：{exc}", file=sys.stderr)
        return 2

    total = len(parsed_entries)
    print("------------------------------------------------------------------")
    print(f"本次共解析 {total} 条（历史基线 {expected_total} 条）")
    mismatch |= _warn_count_mismatch("总计", total, expected_total)

    # --- 只读模式：dry-run / check 到此为止，绝不动盘上任何文件 -----------------
    if args.dry_run:
        print("[DRY-RUN] 未写盘。")
        return 1 if (args.strict and mismatch) else 0

    existing_records = load_records(records_dir)
    parsed_ids = {e["id"] for e in parsed_entries}
    preserved = {rid: rec for rid, rec in existing_records.items() if rid not in parsed_ids}

    # --- 在内存中完成重建与全部校验，任何结构错误都不能触碰目标文件 ----------
    existing_tax = None
    if tax_json_path.exists():
        try:
            with open(tax_json_path, "r", encoding="utf-8") as f:
                existing_tax = json.load(f)
            if not isinstance(existing_tax, dict):
                raise ValueError("taxonomy.json 顶层必须是对象")
        except (OSError, ValueError) as exc:
            print(f"[FAIL] taxonomy.json 解析失败，拒绝覆盖原库：{exc}", file=sys.stderr)
            return 2
    else:
        print("[WARN] 未找到 taxonomy.json，本次按 PROJECT_CONFIGS 从零建骨架")

    taxonomy_data, mounted, fallback_ids = rebuild_taxonomy(existing_tax, parsed_entries, preserved)
    sort_taxonomy_entries(taxonomy_data)
    taxonomy_data["total_entries"] = len(mounted)

    search_index = {}
    for e in parsed_entries:
        search_index[e["id"]] = index_entry_from_record(e, e["id"])
    for rid, rec in preserved.items():
        search_index[rid] = index_entry_from_record(rec, rid)

    projected_record_ids = set(existing_records) | parsed_ids
    projected_record_files = {p.stem for p in records_dir.glob("*.json")} | parsed_ids
    structure_errors, counts = _validate_consistency(
        projected_record_ids, projected_record_files, search_index, taxonomy_data
    )

    if args.check:
        source_only = sorted(parsed_ids - set(existing_records))
        db_only = sorted(set(existing_records) - parsed_ids)
        print("==================================================================")
        _print_id_list("[CHECK] 源有库没有（本次解析到、库里没有）", source_only)
        _print_id_list("[CHECK] 库有源没有（库里有、本次没解析到 -> preserved）", db_only)
        print(f"[CHECK] 源 {total} 条 / 库 {len(existing_records)} 条 / 差 {total - len(existing_records):+d}"
              f"（其中 {len(db_only)} 条会被保留而非删除）")
        _report_structure_errors(structure_errors)
        print("[CHECK] 未写盘。")
        if structure_errors or (args.strict and (source_only or db_only or mismatch)):
            return 1
        return 0

    if structure_errors:
        _report_structure_errors(structure_errors)
        print("[FAIL] 写盘前结构校验失败，未修改任何文件。", file=sys.stderr)
        return 1

    detail = ", ".join(f"{k}={v}" for k, v in counts.items())
    print(f"[+] 写盘前四向计数与唯一挂载校验通过：{detail}")

    # Serialize every derived artifact before the first replacement. Each destination is
    # then replaced atomically from a same-directory temporary file (never truncated).
    try:
        rendered_index = json.dumps(search_index, ensure_ascii=False, indent=1)
        rendered_taxonomy = json.dumps(taxonomy_data, ensure_ascii=False, indent=2)
        rendered_yaml = _render_taxonomy_yaml(taxonomy_data)
        for e in parsed_entries:
            json.dumps(e, ensure_ascii=False, indent=2)  # fail early on an unserializable card
    except (TypeError, ValueError) as exc:
        print(f"[FAIL] 产物序列化失败，未写盘：{exc}", file=sys.stderr)
        return 2

    try:
        print(f"[*] 原子写入 {len(parsed_entries)} 张解析产出的记录卡 -> {records_dir}")
        for e in parsed_entries:
            _atomic_write_json(records_dir / f"{e['id']}.json", e, indent=2)

        if preserved:
            sample = ", ".join(sorted(preserved)[:8])
            more = " …" if len(preserved) > 8 else ""
            print(f"[*] preserved（未解析到、原样保留不覆盖）：{len(preserved)} 条；示例 ID: {sample}{more}")
        else:
            print("[*] preserved：0 条（库里每条都被本次解析覆盖）")
        if fallback_ids:
            print(f"[WARN] {len(fallback_ids)} 条 preserved 记录按自有锚点与原位置都挂不上，已兜底挂载："
                  f"{', '.join(fallback_ids[:8])}{' …' if len(fallback_ids) > 8 else ''}")

        _atomic_write_text(index_path, rendered_index)
        print(f"[*] 检索索引 -> {index_path}（{len(search_index)} 条，{len(rendered_index.encode('utf-8')) / 1024:.1f} KB）")
        _atomic_write_text(tax_json_path, rendered_taxonomy)
        print(f"[*] taxonomy.json -> {tax_json_path}")
        _atomic_write_text(tax_yaml_path, rendered_yaml)
        print(f"[*] taxonomy.yaml -> {tax_yaml_path}")
    except OSError as exc:
        print(f"[FAIL] 原子写盘失败：{exc}", file=sys.stderr)
        return 2

    print("==================================================================")
    if mismatch and args.strict:
        print("[FAIL] --strict：解析数量偏离历史基线。")
        return 1
    if mismatch:
        print("[WARN] 解析数量偏离历史基线；结构校验已通过。")
    else:
        print("        Harvest 完成：计数基线一致、结构完整        ")
    print("==================================================================")
    return 0


if __name__ == "__main__":
    sys.exit(main())
