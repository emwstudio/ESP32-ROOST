# Event-only Storage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 只保留完整、24 FPS、带声音的鸟类到访事件，并清除旧连续录像。

**Architecture:** 主 RTP 经 `UdpTee` 分别提供给完整事件帧与 2 FPS 运动分析，FFmpeg `-c:v copy` 输出原始 JPEG，使用同一输出的 PTS 和字节数校验帧边界与时间戳。以最近 4 秒循环缓存和可转磁盘的活跃事件临时文件记录视频，并在事件结束时冻结独立音频缓冲。等待全部分析后，有鸟或待复核事件才原子发布；小屏转发路径不变。

**Tech Stack:** Python 3 标准库、现有 FFmpeg、SQLite、SwiftUI/AVKit、现有 MiniCPM API。

**Spec:** `docs/superpowers/specs/2026-12-11-event-only-storage-design.md`

## Global Constraints

- 不修改摄像头分辨率、JPEG 质量、24 FPS 配置或小屏转发参数。
- 不降低事件录像帧率；2 FPS 只用于模型分析。
- 无鸟和待复核必须区分，API 故障不能自动删除潜在有效事件。
- 项目无 Git 仓库、无现有自动化测试框架；使用一次性真实行为断言、FFprobe 和 Mac App 实测，不新增测试脚手架，不执行 Git 操作。
- 由主会话直接实施，不使用子代理。

## Review Focus

- 长事件不能无限占用 RAM：测试缓存可转磁盘且可关闭清理。
- 同一事件多段分析不能产生多条到访：测试 start、segment、end 只写入一次。
- 最后一段无鸟不能删除前面已确认有鸟的事件：测试跨段合并判断。
- 模型失败不能误删：测试无有效观察时进入待复核。
- 缓存与正式录像不能混在 App 列表：验证临时文件位于 `data/cache/candidates`，正式文件位于 `data/live`。

### Task 1: 保留有效事件并清理旧存储

**Files:**
- Modify: `data/roost.db`
- Preserve: `data/evaluation/clips/eating_junco.mp4`
- Create: `data/evaluation/clips/microphone_sample.mp4`
- Delete: 用户已授权的连续录像、无引用候选和试验录像

**Interfaces:**
- 两条现场事件的新路径为 `data/live/<visit-id>.mp4`，数据库 `clip_path` 同步更新。

- [x] 停止正式服务，核对数据库引用及文件存在性。
- [x] 从已验证的现场连续录像截取 6 秒麦克风测试素材，保持原编码。
- [x] 原子迁移两条现场事件，更新路径并验证 SQLite 与文件。
- [x] 只删除已授权且未被引用的目标，记录删除数量、字节数及剩余空间。

### Task 2: JPEG 到访缓存与完整录像封装

**Files:**
- Create: `hub/src/roost/visit_recording.py`
- Create: `hub/src/roost/event_stream.py`
- Modify: `hub/src/roost/udp_tee.py`
- Modify: `hub/src/roost/media.py`

**Interfaces:**
- `VisitBuffer.add_frame(source_us: int, jpeg: bytes) -> None`
- `VisitBuffer.begin(source_us: int) -> None`
- `VisitBuffer.finish(source_us: int) -> BufferedVisit`
- `BufferedVisit.encode(output: Path, audio) -> None`
- `BufferedVisit.close() -> None`
- `UdpTee.timestamp_callback` 提供主流 RTP 时间戳，`EventJpegReceiver` 输出对应的完整 JPEG。

- [x] 用一次性断言证明缓存模块尚不存在，确认 RED。
- [x] 实现 4 秒循环缓存、线程安全的开始/结束、临时文件转储与关闭清理。
- [x] 从真实鸟类素材缓存 JPEG，封装 640×480、24 FPS、带真实麦克风声音的 MP4；FFprobe 验证。
- [x] `MediaPipeline(record=False)` 禁止启动连续录像进程，同时保留现有预览、运动和声音路径。
- [x] 验证缓存回调不会阻塞或改变小屏转发。

### Task 3: 合并到访并按模型结果保留

**Files:**
- Modify: `hub/src/roost/service.py`
- Modify: `hub/src/roost/visit_recording.py`

**Interfaces:**
- `should_keep_visit(observations) -> bool`
- 每个运动事件一个 `visit_id`；结束后等待该事件所有分析 Future，再调用一次 `Storage.record_visit`。

- [x] 用一次性断言覆盖全为 False 时删除、任一为 True/None 时保留、空结果待复核、前段有鸟后段无鸟仍保留，先确认 RED。
- [x] 将运动候选移至 `data/cache/candidates`，分析后清理临时 MP4、WAV 和 JPG。
- [x] 实现同一 `visit_id` 的分析收集、合并、提醒去重与完整事件保存；离线 `source` 测试路径保持兼容。
- [x] 用真实事件封装和模拟模型结果运行 start、segment、end，断言只有一次保存、无鸟时零正式文件。
- [x] 运行 Python 编译检查和现有媒体/模型调用检查，确认没有接口回归。

### Task 4: Mac App 与正式部署验收

**Files:**
- Modify: `macos/Roost/Roost/Models.swift`
- Modify: `macos/Roost/Roost/DataStore.swift`

**Interfaces:**
- 数据库引用的事件显示“到访片段”；`data/live` 不再包含运动候选或全天连续文件。

- [x] 修正事件标签的数据来源并重新构建 Release App。
- [x] 用测试事件验证录像、行为和总结页只显示一个完整事件，实际播放和暂停正常。
- [x] 恢复正常 `data` 目录并重启正式 LaunchAgent。
- [x] 观察小屏心跳、延迟、麦克风与存储日志，确认没有连续录像进程和新增连续 MP4。
- [x] 报告已验证项、真实鸟种/24 小时稳定性限制及最终磁盘占用。
