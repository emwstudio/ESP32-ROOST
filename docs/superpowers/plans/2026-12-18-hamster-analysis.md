# Hamster Activity Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 Mac 与 iPhone 增加有证据边界的仓鼠区域、时间、路径分析与明确标记的拍摄演示。

**Architecture:** Python 聚合真实 visits，通过显式 `analysis.json` 覆盖演示分析；iOS 与 Mac 读取同一 JSON。演示不写真实数据库，模型文字归纳与结构化演示数字分离。

**Tech Stack:** Python 3.9 标准库、SQLite、SwiftUI、AVKit、Xcode、现有 ModelBest API。

**Spec:** `docs/superpowers/specs/2026-12-18-hamster-analysis-design.md`

## Global Constraints

- 演示必须有 `source="demo"` 和含“演示”的 `data_note`；不得写入真实 visits。
- 真实不足 3 次时 `insufficient_data=true`，不输出常用路径或具体陷阱建议。
- 只使用 MiniCPM-V-4.7-35B-A3B 和 MiniCPM5-15B-A2.5B，不虚构 MiniCPM5.5。
- 建议仅针对活捉笼，不把模拟路径或单条证据当成确定习性、巢穴或抓捕保证。
- 旧场景与旧 Hub 兼容，保留无原声视频和同步 MOSS，不改固件。

## Review Focus

- 单次或未知位置：只展示事实，不编造常用路径、藏匿点或陷阱位置（Task 1 的样本不足测试）。
- 缺失/非法演示文件：不能静默覆盖真实数据，必须回退真实聚合（Task 1 的来源验证测试）。
- 旧 Hub 没有分析字段或字段为空：Swift 解码和空状态不得崩溃（Task 2 的兼容测试）。
- 演示模型文案：不得改变结构化演示数字、时间和来源（Task 3 的真实 API 校验）。
- 长中文区域名和窄屏：不能遮住来源、时间或建议内容（Task 3 的实际页面检查）。

---

### Task 1: 真实聚合与演示来源验证

**Files:**
- Create: `hub/src/roost/hamster_analysis.py`
- Modify: `hub/src/roost/mobile_api.py`
- Test: `hub/tests/test_hamster_analysis.py`

**Interfaces:**
- Produces: `summarize_hamster_visits(visits, *, model=None, summary=None) -> dict`、`load_hamster_analysis_override(root: Path) -> Optional[dict]`；快照新增可选 `hamster_analysis`。
- JSON 使用 `source/model/summary/data_note/total_appearances/last_seen_at/active_hours/zones/paths/recommendations/insufficient_data`，结构见 Spec。

- [ ] **Step 1: 写失败测试。** 三条含明确“包装袋旁→容器边缘”证据的记录得到 3 次出现、22 点分布和 2 次同路径；单条或 unknown 位置时 `insufficient_data=true` 且无具体布置建议。无文件时返回 None，合法 demo 保留标记，非法 source、缺“演示”说明和坏 JSON 回退真实结果。
- [ ] **Step 2: 运行红测。** `PYTHONPATH=hub/src python3 -m unittest hub.tests.test_hamster_analysis -v`，预期缺少 `roost.hamster_analysis`。
- [ ] **Step 3: 实现聚合与覆盖。** 只从明确证据提取路径；不能从单条证据推断习性。`_snapshot()` 在 hamster 场景调用真实聚合，再允许合法演示覆盖。
- [ ] **Step 4: 运行绿测与快照测试。** 同上命令及 `hub.tests.test_mobile_api hub.tests.test_scene_isolation` 全通过，提交 `feat: add hamster activity analysis`。

### Task 2: iPhone 与 Mac 分析页面

**Files:**
- Create: `ios/Roost/Roost/HamsterAnalysis.swift`、`ios/Roost/Roost/HamsterAnalysisView.swift`
- Create: `macos/Roost/Roost/HamsterAnalysis.swift`、`macos/Roost/Roost/HamsterAnalysisView.swift`
- Modify: `ios/Roost/Roost/RootView.swift`、`ios/Roost/Roost/Models.swift`、`ios/Tests/Models/main.swift`
- Modify: `macos/Roost/Roost/App.swift`、`macos/Roost/Roost/DataStore.swift`

**Interfaces:**
- 共用 Spec 的 JSON；`Snapshot.hamsterAnalysis` 可选；Mac `Snapshot.hamsterAnalysis` 来自独立 `analysis.json`。
- iPhone 仓鼠场景为直播/动态/分析，Mac 为录像/分析/提示音。

- [ ] **Step 1: 写失败兼容检查。** 旧 Hub 无字段得到 nil；demo 解码得到 `source="demo"`、18 次出现、12 次主路径和“绿色容器边缘”。Mac 自检读取同一份演示文件。
- [ ] **Step 2: 实现模型和页面。** 滚动布局展示来源、最近出现、时段分布、区域、路径与活捉建议；真实样本不足显示继续观察，不显示虚假精度。
- [ ] **Step 3: 验证并提交。** Swift 模型检查、iOS simulator build、Mac Release build/self-check 全通过，提交 `feat: add hamster analysis screens`。

### Task 3: 演示生成、实机验收与交付

**Files:**
- Modify: `README.md`、`docs/mobile-ios.md`
- Local only: `.ios-build/hamster-verified/analysis.json`、`.ios-build/hamster_demo.py`

**Interfaces:**
- 合法演示覆盖显示 18 次出现、12 次主路径，明确标记演示；MiniCPM5 只生成归纳文字。

- [ ] **Step 1: 生成演示。** 用独立脚本写入跨夜示例，调用真实 MiniCPM5 生成简短归纳，验证模型名、来源、18/12 数字和非空文案，不改真实数据库。
- [ ] **Step 2: 页面与链路验收。** 重启当前仓鼠演示，检查 API、Mac 分析页与录像播放、iPhone 分析页与回放；确认无原声视频和同步 MOSS 未被改写。
- [ ] **Step 3: 全量验证与交付。** 全量 Python/Swift/Mac/iOS 测试构建，更新文档，整分支审查后合并 main 并推送。保持演示供拍摄，不恢复真实鸟笼服务，直到用户明确结束拍摄。
