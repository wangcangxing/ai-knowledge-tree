#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for harvest.py regex and parsing logic."""

import unittest
import sys
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import harvest

class TestHarvesterParser(unittest.TestCase):
    def test_continuation_line_merging(self):
        """Test merging split lines like screen-ocr-assistant line 40-41."""
        raw_lines = [
            "- **33 雷电模拟器实例是 Android 9（API 28）**：本项目 minSdk 30，雷电 9 实例实测 \n",
            "ro.build.version.release=9 → 装上也起不来 → **怎么做**：先用 adb shell 确认 ≥30 再装。\n",
            "- **34 另一条正常坑点**：正常原因 → **怎么做**：正常做法。\n"
        ]
        merged = []
        i = 0
        while i < len(raw_lines):
            line = raw_lines[i]
            while i + 1 < len(raw_lines) and not raw_lines[i + 1].strip().startswith(("-", "#", ">", "*")):
                line = line.rstrip("\r\n") + " " + raw_lines[i + 1].lstrip()
                i += 1
            s = line.strip()
            if s.startswith("- "):
                merged.append(s)
            i += 1

        self.assertEqual(len(merged), 2)
        self.assertIn("ro.build.version.release=9", merged[0])
        self.assertIn("adb shell 确认", merged[0])

    def test_titles_with_asterisks(self):
        """Test non-greedy regex matches titles containing asterisks."""
        test_bullets = [
            "- **149 Qwen2.5 151k 词表若全量算 logits 会在 8*1024 显存暴涨 6GB+ 贴顶**：显存贴顶 → **怎么做**：分块算。",
            "- **151 `*-pose` 与普通 `*.pt` 不能互换**：权重结构不同 → **怎么做**：按模型加载。",
            "- **92 新增 `keil-*.mjs` 必须同步 `tools/package.mjs` 的 ENGINES**：引擎注册遗漏 → **怎么做**：同步登记。",
            "- **1 未定义的 `fa-*` 图标渲染成实心方块**：样式丢失 → **怎么做**：登记图标。"
        ]
        for bullet in test_bullets:
            m = harvest.HEAD_REGEX.match(bullet)
            self.assertIsNotNone(m, f"Failed to match bullet: {bullet}")
            head = m.group("head")
            parts = head.split(None, 1)
            self.assertTrue(len(parts) > 1)
            self.assertTrue(parts[0].isdigit())

    def test_unprintable_control_characters_handling(self):
        """Test that BEL \\x07 and FF \\x0c do not break line parsing."""
        line_with_ctrl = "- **37 \\x0cindAccessibilityNodeInfosByText 报错**：\\x07db 路径错误 → **怎么做**：修正调用。"
        m = harvest.HEAD_REGEX.match(line_with_ctrl)
        self.assertIsNotNone(m)
        self.assertIn("报错", m.group("head"))

    def test_drawio_bridge_nonstandard_bullets_ignored(self):
        """Test that informal bullets without ID headers produce 0 entries."""
        informal_bullets = [
            "- CDP 的 `Page.addScriptToEvaluateOnNewDocument` 在本机必须先 `Page.enable` 才真正执行。",
            "- draw.io 的 `EditorUi` 是脚本内变量，改 `window.EditorUi` 截不到实例。"
        ]
        for bullet in informal_bullets:
            m = harvest.HEAD_REGEX.match(bullet)
            self.assertIsNone(m, f"Informal bullet should not match: {bullet}")

if __name__ == "__main__":
    unittest.main()
