# Hamster Observer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 复用现有 Hub 实现仓鼠出现的位置/动作提醒，并将 iPhone 与 Mac 收缩为直播、事件和语音提示的核心体验。

**Architecture:** 新增 `hamster` 场景及轻量观察结构，复用现有视频、音频、SQLite、Range 与提醒链路。用独立离线入口验证用户 MP4，正式鸟笼 Hub 保持不动。

**Tech Stack:** Python 3.9 标准库、SQLite、现有 ModelBest/VoxCPM2、SwiftUI、AVKit、Xcode。

**Spec:** `docs/superpowers/specs/2026-12-18-hamster-observer-design.md`

## Global Constraints

- 不把测试 MP4 当现场，不写正式鸟笼数据，不启动第二个摄像头 Hub，不改变现有摄像头参数。
- 只有实际看见仓鼠且有证据才提醒；unknown 不当作出现，不编位置、动作或健康结论。
- 首次确认每趟活动提醒一次，不逐帧播报；语音失败不影响事件录像。
- 仓鼠使用 `data/audio/MOSS.wav` 和现有逐字稿，缺失参考音必须报错，不能冒充 MOSS。
- iPhone 仅直播、动态；Mac 仅录像、提示音。保留原始 MJPEG、播放控制与旧场景兼容。

## Review Focus

- 模型输出 null、非法 activity、空 evidence：不得触发提醒或保存误报（Task 1）。
- 同一活动多个分析段：只发一条语音提示，不能反复说话（Task 2）。
- 缺少 MOSS.wav 或语音 API 失败：明确报错，不删除录像、不声称 MOSS 已播放（Task 1/2）。
- 简化页面后旧 scene 数据不可混淆，hamster 不得出现鸟类成就或双鸟卡（Task 2/3）。
- 测试素材含音轨，离线回放必须保留原音轨，不能只有视频（Task 4）。

---

### Task 1: 仓鼠观察结构与 MOSS 提示

**Files:**
- Create: `hub/src/roost/hamster.py`
- Modify: `hub/src/roost/speech.py`
- Test: `hub/tests/test_hamster.py`

**Interfaces:**
- Produces: `HamsterObservation`、`analyze_hamster(client, source)`、`hamster_alert_text(observation)`；`synthesize_alert(..., reference_audio=None, reference_text=None)`。

- [ ] **Step 1: 写失败测试。** 验证实际攀爬样本解析、null/空证据/非法 activity 不提醒、位置 unknown 回退“视野内”、动作 unknown 明说待确认、真实文案包含位置和动作。验证参考音及逐字稿进入 `synthesize_studio`，默认调用不增加参考参数。
- [ ] **Step 2: 运行红测。** `PYTHONPATH=hub/src python3 -m unittest hub.tests.test_hamster -v`，预期缺少 `roost.hamster`。
- [ ] **Step 3: 实现观察结构和语音选项。** 复用 `BehaviorObservation` 与 JSON 解析；activity 使用 running/climbing/exploring/eating/drinking/grooming/resting/other/unknown。`synthesize_alert` 在提供参考音时走 `synthesize_studio` 并仍输出 16kHz 单声道 PCM。
- [ ] **Step 4: 运行绿测并提交。** 同上命令及现有 speech 测试通过，提交 `feat: add hamster observation and MOSS alerts`。

### Task 2: 场景、提醒与离线入口

**Files:**
- Modify: `hub/src/roost/service.py`
- Modify: `hub/src/roost/mobile_api.py`
- Modify: `hub/src/roost/hamster.py`
- Modify: `hub/src/roost/visits.py`
- Test: `hub/tests/test_hamster_service.py`

**Interfaces:**
- Consumes: Task 1 的观察与提示函数。
- Produces: `scene=hamster` 服务与快照、每趟一次提醒、独立 `python -m roost.hamster --video <MP4>` 离线验证。

- [ ] **Step 1: 写失败测试。** Mock 模型和编码，验证首次出现发一次提醒、无出现不提醒、事件保存 scene=hamster 且无鸟类成就、提示失败不丢录像、原 MP4 音轨保留、离线数据库不写正式路径。
- [ ] **Step 2: 运行红测。** `PYTHONPATH=hub/src python3 -m unittest hub.tests.test_hamster_service -v`，预期场景不支持。
- [ ] **Step 3: 接入场景。** 到达确认用 `analyze_hamster`，候选和收尾沿用原音视频与 visits；首次确认发送一次。离线入口在独立目录保留原素材与音轨、写真实模型分析、启动现有小屏语音 worker 和快照服务。
- [ ] **Step 4: 运行绿测并提交。** 新旧 Python 回归通过，提交 `feat: add hamster monitoring workflow`。

### Task 3: 精简 iPhone 与 Mac

**Files:**
- Modify: `ios/Roost/Roost/RootView.swift`、`LiveView.swift`、`VisitsView.swift`
- Delete: `ios/Roost/Roost/AchievementsView.swift`、`CageAnalysisView.swift`、`CageStatusView.swift`
- Modify: `macos/Roost/Roost/App.swift`、`SpeechStudioView.swift`
- Delete: `macos/Roost/Roost/VisitsView.swift`、`SummaryView.swift`
- Test: `ios/Tests/Models/main.swift`、`hub/tests/test_real_visit_presentation.py`

**Interfaces:**
- Produces: iPhone 直播/动态两页，Mac 录像/提示音两入口；不改变 Bundle ID 与 Team。

- [ ] **Step 1: 写兼容检查。** 确认 hamster 快照不含 cage 字段时可解码、空事件 nil URL 安全，Mac 原真实录像自检仍能运行。
- [ ] **Step 2: 简化页面。** iPhone 删除分析、成就及双鸟卡，仓鼠标题与空状态改为观察提醒；Mac 删除行为和总结入口，SpeechStudioView 只保留文案、MOSS 提示、生成试听、导出、发送，默认文案使用仓鼠位置与动作。
- [ ] **Step 3: 构建验证并提交。** Swift 检查、iOS simulator build、Mac build/self-check 全通过，提交 `feat: simplify apps around observation alerts`。

### Task 4: 真实素材与交付验证

**Files:**
- Modify: `README.md`、`docs/mobile-ios.md`、`launchd/com.roost.hub.plist`

**Interfaces:**
- Produces: 仓鼠离线验证记录、简化版使用说明、可复用正式场景开关。

- [ ] **Step 1: 更新说明。** 记录两页/两入口、提示规则、MOSS 参考音要求；模板场景写 hamster，但不改正在运行的鸟笼 Hub。
- [ ] **Step 2: 真实素材端到端。** 使用用户 jerry.mov 的保留画质 MP4 调用 MiniCPM-V、保存原音轨、调用 VoxCPM2/MOSS、验证 Range 与播放器；可将 WAV 发送到小屏，区分传输回执与实际听感。
- [ ] **Step 3: 最终验证与交付。** 全量 Python/Swift/Mac/iOS 测试和构建、实际简化页面检查、GitHub 推送。报告真实识别与生成结果，未验证的现场识别和实体听感明确保留。
