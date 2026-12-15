# Cage Monitoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 在 v0.2.0 的现有 Mac/iPhone 系统中加入小白、小黑的饮水与进食事件监测、复核录像及真实次数成就。

**Architecture:** 保留 balcony 默认路径与现有帧中继、预录和数据库；`cage` 场景新增双鸟模型结果、个体事件和成就表，在原有到访结束时发布有明确行为的录像。iPhone 通过现有快照和 Range API 展示直播、动态、分析、成就。

**Tech Stack:** Python 3.9 标准库、SQLite、现有 ModelBest API、SwiftUI/iOS 17、AVKit、Xcode。

**Spec:** `docs/superpowers/specs/2026-12-15-cage-monitoring-design.md`

## Global Constraints

- 不降低 640×480 原始 JPEG 画质，不重写已验证的 MJPEG、音频缓冲和 Range 下载。
- 不新增 Python 依赖；保留所有旧真实记录，默认 `--scene balcony`，正式部署显式使用 `cage`。
- 小白/小黑是羽色对应的身份，不是品种；品种候选与置信度必须分开呈现，黑鸟未知不得猜测。
- 次数是一趟活动中每只鸟每种行为至多一次，是保守下限；不声称摄入克数、毫升数或医疗诊断。
- 只有 drinking/eating 触发完整事件录像；身份不确定可保留录像，但不能归入小白/小黑统计。
- 成就为每只鸟每种行为 1、10、50、100、500 次，自动解锁，不保留贴纸或手工打卡。
- Bundle ID 固定 `com.emwstudio.roost`，Team `N5AZFWXT88`；文档不写硬件品牌或具体产品型号。

## Review Focus

- 模型把 `birds` 写成对象、混入 `null` 或把行为写成未知字符串：跳过无效项，不能崩溃或增加计数（Task 1）。
- 同一模型结果重复保存或两只鸟同时饮水：按 `(event_id, subject_id, behavior)` 去重并分别计数（Task 2）。
- 录像发布失败或数据库路径指向文件之外：保留事件证据但不产生可播放链接，路径校验不能绕过（Task 3）。
- 空数据库或全是普通停留：iPhone 显示零次和空成就，不能拿阳台旧数据冒充宠物鸟统计（Task 4）。
- 断网、列表切换和播放器离开页面：取消旧请求、停止音频、不得把旧快照显示为新数据（Task 4）。

---

### Task 1: 双鸟模型输出与安全解析

**Files:**
- Create: `hub/src/roost/cage.py`
- Modify: `hub/src/roost/behavior.py`
- Test: `hub/tests/test_cage.py`

**Interfaces:**
- Consumes: 现有 `ModelResponse`、`ModelBestClient`、`Behavior`、`_extract_json`。
- Produces: `CageBirdObservation`、`CageObservation`、`cage_observation_from_response(response)`、`analyze_cage(client, frames_or_clip)`、`has_reviewable_behavior(observations)`、`primary_cage_observation(observations, started_fallback=False)`。

- [x] **Step 1: 写失败测试。** `test_cage_parser_rejects_invalid_and_uncertain_fields` 输入空数组、对象代替数组、`null` 项、未知颜色、非法 behavior/confidence、空品种；断言得到有效空观察而非异常。`test_cage_parser_keeps_two_subjects_and_drinking` 断言白/黑分别映射 `xiaobai/xiaohei`，饮水和进食保留证据、品种及低置信度。`test_only_explicit_eating_or_drinking_is_reviewable` 断言普通停留、不可见和 None 均不触发录像。

- [x] **Step 2: 验证失败。** Run: `PYTHONPATH=hub/src python3 -m unittest hub.tests.test_cage -v`。Expected: FAIL，`No module named roost.cage`。

- [x] **Step 3: 实现解析。** 给 `Behavior` 增加 `DRINKING`，保留 balcony 提示词原行为。`CageObservation` 包含 birds、uncertainty、model、latency_seconds、usage、raw_response；`CageBirdObservation` 包含 visible、color、behavior、species、confidence、evidence、uncertainty，提供可空 `subject_id`。提示词指定左水碗、右小米碗及饮水/啄食证据要求；图像/视频复用现有客户端。解析仅接受 `visible is true` 与合法枚举，未知输出不映射到宠物身份。

- [x] **Step 4: 实现到访汇总。** `has_reviewable_behavior` 只接受可见且身份明确的 drinking/eating，或证据明确但颜色未知的 drinking/eating；`primary_cage_observation` 返回现有 `BehaviorObservation`，供 `visits` 与语音兼容，合并各段证据和不确定性，不生成食量克数。没有可保存行为时不返回伪主观察。

- [x] **Step 5: 验证并提交。** Run: `PYTHONPATH=hub/src python3 -m unittest hub.tests.test_cage -v`。Expected: PASS。Commit: `feat: parse dual-bird cage observations`。

### Task 2: 个体事件、统计与成就存储

**Files:**
- Modify: `hub/src/roost/storage.py`
- Test: `hub/tests/test_cage_storage.py`

**Interfaces:**
- Consumes: `CageObservation`、`CageBirdObservation`。
- Produces: `Storage.record_cage_observations(event_id, observation, started_at, ended_at) -> list[dict]`、`Storage.attach_cage_recording(event_id, clip_path)`、`Storage.cage_snapshot() -> dict`、`ACHIEVEMENT_THRESHOLDS = (1, 10, 50, 100, 500)`。

- [x] **Step 1: 写失败测试。** 覆盖：两只鸟同时喝水各 1 次；同 event 重复保存不增加；同 event 喝水与进食分别计算；perching 不计入饮水进食；未知颜色不计入两只鸟；无鸟/遮挡不更新 last_seen；第 499 不解锁、500 解锁且重复保存只有一个成就；未知品种可保存为 null。

- [x] **Step 2: 验证失败。** Run: `PYTHONPATH=hub/src python3 -m unittest hub.tests.test_cage_storage -v`。Expected: FAIL，缺少新方法。

- [x] **Step 3: 添加无损 schema。** 创建 `subjects`、`bird_observations`、`achievements`；事件唯一键为 `(event_id, subject_id, behavior)`，成就唯一键为 `(subject_id, behavior, threshold)`。初始化两只鸟但不生成任何事件；`presence` 仅用于可见状态。使用事务与 `INSERT OR IGNORE` 保存模型观察，返回首次真实解锁。

- [x] **Step 4: 实现聚合。** 品种更新优先保留 high/medium/low 中更有依据的候选，不能由低置信度覆盖更高置信度；`cage_snapshot` 返回 `cage_subjects`（候选、置信度、最近可见/行为、今日及累计次数）、`achievements`（真实进度、解锁时间、来源）、`cage_today`（按个体、行为、本地小时计数）。次数只来自事件表，不从内存或手工打卡推算。

- [x] **Step 5: 实现录像关联。** `attach_cage_recording` 只更新该 event 的 drinking/eating 行，保存相对 data 的路径；不生成文件。重复发布保持幂等。

- [x] **Step 6: 验证并提交。** Run: `PYTHONPATH=hub/src python3 -m unittest hub.tests.test_cage_storage hub.tests.test_cage -v`。Expected: PASS。Commit: `feat: store bird events and achievements`。

### Task 3: 鸟笼事件录像、快照与日报

**Files:**
- Modify: `hub/src/roost/service.py`
- Modify: `hub/src/roost/mobile_api.py`
- Modify: `hub/src/roost/visits.py`
- Modify: `hub/tests/test_mobile_api.py`
- Test: `hub/tests/test_cage_service.py`

**Interfaces:**
- Consumes: Task 1/2 的解析、主观察和存储接口，现有 `VisitBuffer` 与音频对象。
- Produces: `RoostService(..., scene="balcony")`、`--scene balcony|cage` / `ROOST_SCENE`、快照的 `scene/cage_subjects/achievements/cage_today`，以及带真实录像链接的饮水/进食 `visits`。

- [x] **Step 1: 写失败测试。** 用 mock 模型、媒体和临时目录验证：cage 普通到访不编码/不留 visits；饮水事件保留原 VisitBuffer 编码和音频、写 visits、关联录像并解锁真实成就；编码失败无虚构链接；两只鸟分别记数但只产生一个 MP4；模型失败不制造行为。balcony 的 `should_keep_visit` 路径不变。

- [x] **Step 2: 验证失败。** Run: `PYTHONPATH=hub/src python3 -m unittest hub.tests.test_cage_service -v`。Expected: FAIL，cage 场景尚未实现。

- [x] **Step 3: 接入场景。** `RoostService` 从参数选择场景；cage 的分析函数保存 presence/行为事件，抑制普通在场语音。finish 时仅对可复核行为编码、原子发布 MP4，再写 visits 和 attach；只有有效饮水/进食允许 VoxCPM2 提醒，播报名字和动作而非低置信度品种。数据库异常沿用现有错误恢复，文件和音频缓冲必须关闭。

- [x] **Step 4: 扩展快照与日报。** 快照包含场景和 Task 2 聚合；balcony 保留原返回。动态项附加 subject_ids/names；同一视频两名主角可以合并展示，身份未知标为待确认。所有 URL 经 `_recording_path` 实际文件检查。日报优先发送 cage 的真实个体事件与统计，不补健康结论。

- [x] **Step 5: 写 API 回归。** 使用 `Storage` 初始化临时数据库，断言空 cage 数据为两只零计数鸟、499/500 的 API 结果一致、只有存在文件的录像可 Range 下载、旧数据库升级后 visits 可继续读取、缺失字段的模型分段仍不破坏快照。

- [x] **Step 6: 验证并提交。** Run: `PYTHONPATH=hub/src python3 -m unittest discover -s hub/tests -v`。Expected: 全部 PASS。Commit: `feat: record cage behavior events`。

### Task 4: iPhone 双鸟状态、动态、分析与成就

**Files:**
- Modify: `ios/Roost/Roost/Models.swift`
- Modify: `ios/Roost/Roost/RootView.swift`
- Modify: `ios/Roost/Roost/ContentView.swift`
- Modify: `ios/Roost/Roost/LiveView.swift`
- Modify: `ios/Roost/Roost/VisitsView.swift`
- Modify: `ios/Roost/Roost/AnalysisView.swift`
- Create: `ios/Roost/Roost/AchievementsView.swift`
- Delete: `ios/Roost/Roost/CollectionView.swift`、`CollectionStore.swift`、`SpeciesCatalog.swift`、`BirdStickers/`、`ios/Tests/Collection/`、`ios/Tests/Catalog/`
- Test: `ios/Tests/Models/main.swift`

**Interfaces:**
- Consumes: `/api/v0.2/snapshot`、`live.mjpeg`、真实 `recording_url`。
- Produces: `CageSubject`、`Achievement`、`CageToday` Decodable 模型及四个标签：直播、动态、分析、成就。

- [x] **Step 1: 写模型失败检查。** 使用固定 JSON 验证 snake_case 解码、两只鸟零计数、低置信度品种、500 解锁和 nil 时间、没有录制 URL 的事件；验证 balcony 快照在没有 cage 字段时仍解码。先在 `ios/Tests/Models/main.swift` 添加断言并按现有脚本方式编译执行，预期找不到新类型。

- [x] **Step 2: 实现模型与状态。** 新字段在 balcony 下用 `decodeIfPresent` 给空默认值；录制 URL 改为可空，缺失时不创建播放器。删除 `CollectionStore` 注入与打卡调用，成就不持久化任何手工勾选。

- [x] **Step 3: 实现四个页面。** 直播下加两只鸟状态卡，显示今日次数和最近可见；动态明确“饮水/进食事件”，保留播放器控制和证据，无 URL 给不可播放解释；分析以真实计数画两只鸟对比和小时分布，不写健康正常；成就以系统 `drop.fill`、`fork.knife`、`lock.fill`、`checkmark.seal.fill` 显示每鸟每行为的等级和真实进度。空状态说明继续观察，不出现测试数字。

- [x] **Step 4: 移除贴纸并检查生命周期。** 删除贴纸索引、插画、许可文本和旧测试，清理 Xcode 资源引用；保留共享主题。 SnapshotStore 失败时清除旧快照，离开播放器暂停，刷新仍经同一 client，不引入模拟数据。

- [x] **Step 5: 验证并提交。** 运行 iOS 脚本检查及 `bash /Users/emwstudio/.kimi-code/plugins/managed/mobile-app-building/skills/ios-app-building/scripts/xcode-build.sh /Users/emwstudio/esp32/esp32-roost/.worktrees/cage/ios/Roost --scheme Roost`。Expected: 脚本断言与 build 全通过。Commit: `feat: add iPhone cage monitoring`。

### Task 5: 文档、真实链路与部署验收

**Files:**
- Modify: `README.md`、`docs/mobile-ios.md`、`hub/pyproject.toml`、`launchd/com.roost.hub.plist`
- Modify: `docs/superpowers/plans/2026-12-15-cage-monitoring.md`

**Interfaces:**
- Consumes: 已测试的 cage 服务和 iOS App，现有 `com.roost.hub` LaunchAgent。
- Produces: v0.2.0 鸟笼版本文档、唯一正式 Hub、实际验证记录。

- [x] **Step 1: 更新说明。** 描述两种场景、次数为保守事件下限、无摄入量/医疗判断、成就规则；移除贴纸资源及许可说明，保留 VoxCPM2、Mac App、原始画质与旧数据说明。本地 LaunchAgent 仅添加 `ROOST_SCENE=cage`，不改 Wi-Fi、密钥、摄像头参数。

- [x] **Step 2: 静态与构建验证。** Run: Python 全量回归、Mac Release build + `--self-check data`、iOS 脚本检查与 simulator build、`git diff --check`。Expected: 全通过且无意外新文件。

- [x] **Step 3: 浏览器与真机验收。** 读取 mobile preview 指南，使用任务专用 simulator 和支持的预览；先验证真实 Mac 连接及两个可观察操作，再验证直播、动态播放、报告、成就。实体 Meng的iPhone 在已解锁且信任签名的前提下安装同一 `com.emwstudio.roost` 构建；失败则明确区分签名、信任和网络问题，不声称通过。

- [x] **Step 4: 部署唯一 Hub。** 合并已验证分支到 main，先 `launchctl bootout gui/$(id -u)/com.roost.hub`，确认原进程退出再 bootstrap；不并行启动第二服务。检查真实帧、麦克风、快照、Range 和 API 场景，只有模型实际识别饮水/进食才增加真实事件数。

- [x] **Step 5: 提交并交付。** 记录已验证范围与仍受限的鸟种/遮挡/24小时数据，提交文档。最终消息给出 iPhone 使用入口、统计口径和实际结果；不能把空记录或测试夹具说成已观察到的鸟。
