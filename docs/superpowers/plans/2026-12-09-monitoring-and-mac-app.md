# 音视频、全屏监视与原生 Mac App Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 保存同步现场音频、量化并降低显示延迟、全屏显示小屏画面，交付原生 Mac App 的录像、行为和总结功能。

**Architecture:** 摄像头通过 UDP 发送同源时间戳的 RTP/JPEG 和 RTP/L16；Mac 保存 H.264/AAC、事件与 SQLite，并测量显示延迟。小屏只显示 480×480 全屏画面，Mac App 使用 SwiftUI/AVKit 直接读取本地文件和 SQLite。

**Tech Stack:** ESP-IDF 5.5、ES7210/I2S、RTP/JPEG、RTP/L16、FFmpeg、Python 标准库、SwiftUI、AVKit、SQLite3。

**Spec:** `docs/superpowers/specs/2026-12-09-monitoring-and-mac-app-design.md`

## Global Constraints

- 设备间使用 UDP；只有 ModelBest 云端使用 HTTPS。
- 真实麦克风 16kHz/16-bit/双声道，音频端口 UDP/5010；视频保持 640×480@16FPS。
- 小屏为 480×480@16FPS 居中裁切，不拉伸、不显示状态栏。
- 环境声进入录像，VoxCPM2 提示音不得混入环境录音。
- Mac App 是原生 macOS 应用，不改成网页，不引入第三方包，不泄露 API Key 或 Wi-Fi 密码。
- 项目无既有测试体系，不新建测试脚手架；使用真实 API、真实硬件、一次性诊断输入和产品自检命令。
- 不宣称未实测的低延迟、音频听感、识别准确率或 24 小时稳定性。

## Review Focus

- 麦克风静音、格式错误或音画不同步：必须记录真实 PCM 和两端音轨。
- 只测量发送 FPS 而忽略显示排队：必须关联实际提交帧的源 RTP 时间戳。
- 全屏后内部 DMA 不足或帧率下降：必须实测内存与帧率，不能退回状态栏掩盖。
- 数据库被 hub 同时写入：App 必须只读打开并处理 WAL、空记录、空物种和 `estimated_food_g=null`。
- 未写完的录像、无音轨录像、缺失事件文件：App 必须显示状态和错误，不得崩溃。

---

### Task 1: 同源时间与真实延迟测量

**Files:**
- Modify: `firmware/camera/main/rtp_sender.c/.h`
- Modify: `firmware/display/main/network.cpp`
- Modify: `hub/src/roost/udp_relay.py`
- Modify: `hub/src/roost/service.py`

**Interfaces:**
- `time_sync` / `time_sync_response`：Mac 单调微秒与板端 `esp_timer_get_time()` 微秒。
- 显示心跳包含 `presented_rtp_timestamp`、`presented_board_time_us`。
- 中转回调包含 RTP 时间戳、首包接收与末包转发时间。

- [ ] 保存当前可工作的固件二进制到 `data/backups/`，确认可回滚。
- [ ] 将摄像头视频 RTP 时间戳改为 `esp_timer_get_time()/1000*90`，实现 UDP 时钟请求/响应；显示端在 `ui_present_back_buffer()` 后记录帧时间与板端时间。
- [ ] Mac 计算两块板的时钟偏移，关联中转帧和显示帧，记录 `camera_to_display_ms`、`mac_to_display_ms`、`source_to_mac_ms`。
- [ ] 用真实视频读取心跳，确认至少一组时间关联有效；打印实际延迟分布和每 5 秒实际提交帧数。若时间戳无法对应，先修协议，不进入延迟优化。

### Task 2: 摄像头双麦克风与同步录像

**Files:**
- Create: `firmware/camera/main/audio_input.c/.h`
- Modify: `firmware/camera/main/app_main.c`、`firmware/camera/main/CMakeLists.txt`、`firmware/camera/CMakeLists.txt`
- Create: `hub/src/roost/audio.py`
- Modify: `hub/src/roost/media.py`、`hub/src/roost/service.py`、`hub/src/roost/motion.py`

**Interfaces:**
- `audio_input_start()` 初始化 I2S/ES7210，采集 16kHz/16-bit/双声道 PCM。
- RTP/L16 每 20ms 一包发送 UDP/5010；音频与视频使用同一板端时钟。
- `AudioRecorder.clip(source_start_us, source_end_us)` 返回与事件同时间段的 PCM。

- [ ] 对照官方 BSP 验证 I2C 总线复用、ES7210、I2S 输入和 `esp_codec_dev_read()` 返回值，不能重复创建 I2C 总线。
- [ ] 将 PCM 转为网络大端 RTP/L16 发送；采集日志必须包含实际非零样本的 RMS，不得仅记录 API 成功。
- [ ] SDP 增加音频输入，连续 MP4 增加 AAC 音轨；保留预览的 RTP/JPEG 参数。
- [ ] Mac 以有界窗口保存带源时间戳的音频，在事件合成时生成对应 WAV，再与 RGB 视频合成为有 AAC 音轨的 MP4。
- [ ] 实测讲话或敲击，验证 PCM 非零、连续录像有音轨、事件片段有音轨；检查时长、双声道和可解码性。

### Task 3: 根据测量降低延迟

**Files:**
- Modify: `hub/src/roost/media.py`、`hub/src/roost/service.py`、`hub/src/roost/udp_relay.py`
- 仅在证据需要时创建 `hub/src/roost/udp_tee.py`

**Interfaces:**
- 复用 Task 1 的帧时间戳与延迟指标；小屏仍接收 RTP/JPEG。

- [ ] 用 Task 1 的数据区分摄像头/FFmpeg/中转/小屏各段瓶颈，不以猜测选择优化。
- [ ] 若源到 Mac 的编码分支造成排队，将原始摄像头 UDP 分流到独立预览与 H.264 记录进程，预览不经 H.264 编码；若瓶颈在显示端，修正其队列或刷新路径。
- [ ] 进行同场景对照，输出优化前后中位延迟与实际提交帧率。目标稳定网络下中位延迟 <500ms，不能通过降低帧率换取低延迟。

### Task 4: 480×480 全屏显示

**Files:**
- Modify: `firmware/display/main/ui.cpp`、`firmware/display/main/app_main.cpp`、`firmware/display/main/audio_player.cpp`
- Modify: `hub/src/roost/media.py`

**Interfaces:**
- 小屏 `decode_jpeg(..., 480, 480)`；预览居中裁切 480×480。
- `ui_set_status()` 不再创建或显示文字；诊断信息仍通过 UDP 心跳提供。

- [ ] 删除状态栏与启动文字，视频占满 480×480。
- 预览从 640×480 居中裁切，不拉伸。
- [ ] 使用两个 16 行内部绘制缓冲，音频任务栈移到 PSRAM；LVGL 栈位置按实测调整，防止内部 DMA 不足。
- [ ] 在真实屏幕上检查画面比例、DMA 错误、看门狗、提交帧数和延迟。若全屏不能保持约 16FPS，继续修正刷新路径，不把 480×360 伪装成 480×480。

### Task 5: 原生 Mac App

**Files:**
- Create: `macos/Roost/Roost.xcodeproj/project.pbxproj`
- Create: `macos/Roost/Roost/App.swift`
- Create: `macos/Roost/Roost/Models.swift`
- Create: `macos/Roost/Roost/DataStore.swift`
- Create: `macos/Roost/Roost/RecordingsView.swift`
- Create: `macos/Roost/Roost/VisitsView.swift`
- Create: `macos/Roost/Roost/SummaryView.swift`
- Create: `macos/Roost/Roost/Info.plist`

**Interfaces:**
- `RoostStore` 只读加载录像、`visits`、`model_calls`、`daily_summaries`。
- `AVPlayer` 播放选中文件；行为记录可以跳转对应录像。
- `--self-check <data-directory>` 输出实际记录数、物种统计和音轨检查结果。

- [ ] 创建原生 macOS target 与简洁侧边栏：录像、行为、总结；默认使用项目 `data/`，支持选择目录与刷新。
- [ ] 使用系统 SQLite3 只读读取数据，处理 WAL、空物种、空文件与空克数。
- [ ] 录像页用 AVPlayer 播放、暂停、拖动和音量控制，显示文件日期、时长、大小和音轨状态。
- [ ] 行为页显示物种、时间、行为、模型、证据和不确定性；总结页显示到访数、物种分布、行为统计和日报。
- [ ] 执行 `xcodebuild` 和 `--self-check`，打开 `.app` 实际检查三页、选择播放、行为跳转与刷新。

### Task 6: 最终真机与 App 验收

**Files:**
- Modify only files with evidence of a defect above; update `launchd/com.roost.hub.plist` only if service arguments change.

- [ ] 运行两块固件的标准构建、Python `compileall` 与 `xcodebuild`。
- [ ] 通过 launchd 启动正式服务，验证真实音视频、实际显示延迟、全屏帧率与提示音。
- [ ] 用公开鸟类样本验证候选事件、同步音轨、SQLite 与 Mac App 跳转。
- [ ] 检查最终日志和新建产物，删除不需要的临时输出，保留备份、正式录像、事件、数据库和验证证据。
- [ ] 明确列出仍未验证的实际听感、真实鸟类准确率、极端网络与 24 小时连续运行。


## 实施结果（最终架构）

- 预览改为原始 RTP/JPEG 直传，不再经 FFmpeg 预览编码。小屏先裁左 560 像素再弃左 80 像素，得到中央 480×480；双帧缓冲与 32 行内部 DMA 条纹并行刷新。
- 运动分析使用独立 `RJP1` 整帧小包通道，源帧号、偏移、长度和摄像头时间戳在 Mac 重组。摄像头与音频保留相同源时钟，事件按源时间截取 PCM。
- 连续录像采用 H.264/AAC 和 `-copyts -start_at_zero`；自检包含真实非零 PCM、连续音轨和事件音轨。
- `data/center560_verified/` 记录到约 189ms 的中位延迟和约 16FPS；Mac App 已用原生界面验证播放、行为详情、公开样本跳转与总结页。
- 长时间运行、真实鸟种准确率和真人现场听感不在本次短时验收的保证范围内。


## 收尾修复与验收记录

- 显示链路最终采用 Mac 完整帧中继：`rtp_jpeg.py` 重组原始 RTP/JPEG，`frame_relay.py` 只转发完整帧并保留本地补包缓存。不再使用摄像头上游重传缓存，避免把旧包和补包请求堆积到显示链路。
- 取消逐包人工限速。实测 Mac 的发送耗时曾达到 120–160ms/帧，取消后完整帧发送通常约 1ms，源与显示均保持约 16FPS。没有以降低采集帧率换取低延迟。
- `data/final_stable_summary.json` 记录 60 秒实测：中位端到端延迟 192.5ms、最大 216.6ms、解码错误 0、无录像或运动进程故障。正式恢复后的 `data/final_service_verification.json` 最终回归测得中位 229.0ms、最大 243.1ms，麦克风持续接收，当前丢包计数为 0。小屏保持 480×480 中央裁切，无状态栏。
- `MediaPipeline` 增加数据目录锁和项目 PID 管理，启动时只清理命令行确认属于本项目的旧进程；`RoostService` 处理 SIGTERM，并管理有期限的 caffeinate 子进程。`udp_util.py` 仅在端口释放期间最多等待 5 秒，永久占用仍报错。真实旧 FFmpeg 清理、目录互斥、锁释放和三次强制 launchd 重启均通过。
- 音频与视频分别展开 90kHz/16kHz RTP 时间戳，处理回绕和重启。运动 RGB 与源时间通过 FIFO 对应；音频按源时间排序去重，缺包保留位置，重叠覆盖按并集统计，补偿不再出现负值。事件包含预卷与末帧时长，长事件每段使用独立 ID。
- `data/event_final_verification_v2/` 的两个明确标注的诊断事件均有非零现场 PCM 与 AAC：视频 12.000s/11.500s，AAC 11.987s/11.456s，两个 ID 独立。公开鸟图叠加在真实摄像头帧上驱动链路，不能当作真实阳台鸟到访或识别准确率证明。
- Mac App 已用 Release 原生界面验证目录选择、三页、播放/暂停、首次和重复定位。连续录像定位测试期望 1.5s，实测首次与重复定位均为 1.5s。空 schema、指定目录事件链接、音量滑杆与正式目录范围均检查过；日常录像优先读取 `data/live` 和数据库明确关联的事件。
- ModelBest 直连 HTTPS 后，公开 H.264 视频与事件 MJPEG 均获得分析结果，MiniCPM5 生成播报文案，VoxCPM2 播放 ACK 为 77/77 包、零丢包、零驱动错误。鸟种与食量仍要求结合录像复核，不能把模型候选名当成真实准确率。

### 审查修复补充

- `frame_relay` 增加启动握手、错误队列和可停止线程；`RoostService` 在中转失败时整体失败并清理，退出时先停止中转再释放目录锁。永久占用端口的启动故障已验证会明确报错并关闭资源。
- 运动缺帧按源时间保持上一帧，超过 2 秒的中断结束事件并重置参考帧；`encode_candidate` 以扩展后的帧序列生成视频。真实 FFmpeg 验证缺失一个 2FPS 采样槽时仍输出 4 帧、2.000 秒，长间隔不会把前后事件硬拼在一起。
- PID 文件写入 `pid`、`instance`、`started_at`。`MediaPipeline` 仅清理实例环境变量、启动时间和项目命令行都匹配的子进程；不可验证的旧纯 PID 文件不清理。无关进程故障注入未被误杀，合法旧 FFmpeg 能正常接管。
- `audio.py` 的重叠音频覆盖按并集计算，补偿时间不为负；小屏显示时间戳与板端时间成对加锁读取，音频写入错误也计入完成 ACK。

### 决策记录

- Ruling: 采用完整帧中继，而不是继续扩大摄像头重传缓存。理由是低延迟需要丢弃不完整的旧帧，而不是补回排队旧帧；代价是网络较差时会丢弃不完整帧，不能承诺所有源帧都显示。
- Ruling: Mac 不添加逐包 sleep。理由是它限制转发吞吐并形成秒级积压；代价是更依赖 Wi-Fi 短时突发承载和本地补包，需在真实环境继续观察。
- Ruling: ModelBest 使用同一官方域名的直连 HTTPS，而非本机代理。理由是代理下出现 TLS 超时和 SSE 中断；凭据仍仅存 Keychain，未改变认证方式或服务商。
- Ruling: 公开鸟图只作为诊断输入并明确标注，不写入真实到访结论。真实鸟种准确率、食量克重、真人听感、极端 Wi-Fi 与 24 小时连续运行不在本次短时验收保证范围内。
