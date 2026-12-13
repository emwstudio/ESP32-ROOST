# Roost 重启检查点

## 当前状态

- 项目目录：`/Users/emwstudio/esp32/esp32-roost`。
- 代码、Release App、SQLite 数据库和验收记录均已落盘；项目不是 Git 仓库，没有创建提交。
- 重启前 Hub 与 Roost App 已正常停止；最后一个室内运动事件已完成分析和清理，没有正在写入的正式录像。
- `data/live` 约 6.4 MB，`data/cache` 为空，没有连续录像文件。
- 数据库快照：`data/backups/roost_before_restart_20261211_092153.db`。
- 快照已通过 SQLite `integrity_check`，包含 3 条到访、2 条每日总结、3 条模型调用记录，与源库数量一致。

## 已实现并验证的功能

- 摄像头主链路保持 640×480、原 JPEG 质量和 24 FPS；2 FPS 只用于运动与模型分析。
- 小屏全屏监视，无底部状态栏；摄像头麦克风声音随事件保存。
- Mac 只长期保留有鸟或待复核的完整到访；全部明确无鸟则丢弃，同一趟多段分析合并为一条记录。
- 已删除约 11.22 GB 旧连续录像，保留三条数据库关联记录和评估素材。
- 音频缓冲支持事件前已收包、独立长事件缓冲、连续 PCM 覆盖等待、UDP 乱序补齐、实际视频终点和独立并发缺口结果。
- 受控真实音视频停止测试中，分析切片与完整到访的 `missing_ms` 均为 0；文件为 640×480、24 FPS、16 kHz 双声道。该结果不代表任何情况下都零丢包。
- Release App 已实测录像选择、播放、中途暂停、系统目录选择、行为页和总结页；待复核鸟种不会冒充已确认鸟种。

详细设计与验收记录：

- `docs/superpowers/specs/2026-12-11-event-only-storage-design.md`
- `docs/superpowers/plans/2026-12-11-event-only-storage.md`
- `.superpowers/sdd/2026-12-11-event-only-storage/progress.md`

## 重启后的入口

Hub 的 Launch Agent 为 `/Users/emwstudio/Library/LaunchAgents/com.roost.hub.plist`，已确认 `RunAtLoad=true`。配置上是登录后自动启动，但本次冷启动是否成功仍需重启后实测。

检查 Hub：

```bash
launchctl print gui/501/com.roost.hub
```

如果 App 没有自动恢复，打开：

```bash
open "/Users/emwstudio/esp32/esp32-roost/macos/Roost/build/Build/Products/Release/Roost.app"
```

App 数据目录保持为 `/Users/emwstudio/esp32/esp32-roost/data`。日志为 `data/hub.stdout.log`、`data/hub.stderr.log` 和 `data/live/events.jsonl`。

## 重启后的正式实测顺序

1. 验证 Hub 冷启动、摄像头与麦克风收包、小屏恢复全屏画面，确认没有花屏和连续录像进程。
2. 在真实安装位置调整画面，使食物与水清晰可见，检查约 20 cm 对焦、逆光与夜间画面。
3. 实测挥手或真实小鸟到来，核对小屏实际刷新率与延迟；不把主录像 24 FPS 当作面板实际 24 FPS。
4. 记录一次完整真实到访，检查鸟进来到离开的起止范围、首尾声音和 `missing_ms`。近期日志出现过个别 20 ms 音频缺口和一次覆盖等待超时，需重点观察。
5. 用人工观察作为标准答案，核对 MiniCPM-V 的鸟种、数量与行为；不确定时保留待复核，不强行给确定鸟种。
6. 验证 VoxCPM2 提示音实际听感、播报内容与去重；已有播放回执不等于人工听感验收。
7. 在 Mac App 刷新并核对一次到访只出现一次，验证播放、暂停、进度、现场音量、行为统计与每日总结。
8. 最后进行长时间运行、Wi-Fi/API 异常和再次重启恢复测试，同时检查防水、供电与存储增长。

食量不能只凭视觉可靠换算成克数；如需准确克数，应增加称重硬件。本文不保存 API Key 或 Wi-Fi 密码。

## 重启后实测进展

- Mac 冷启动后 Launch Agent 已自动拉起 Hub，确认自动启动配置有效。
- 随后真实日志暴露偶发 RTP 丢包下的 JPEG 帧边界错误，曾导致 Hub 重启。已用真实探针与一次性回归定位：单路 90 秒处理 2158 帧、完整负载 240 秒处理 5764 帧，无丢包时均无错帧；旧日志明确存在 RTP 丢包。
- `EventJpegReceiver` 已改为按 FFmpeg 输出帧字节数切分，不再用第一个 `FF D9` 猜测边界；不完整 JPEG 丢弃并记录，后续完整帧继续处理。帧内 EOI、3 字节分片、不完整帧后续恢复、正常停止关闭 stderr 的回归均通过。
- 修复后的正式 Hub 已恢复，正在继续做连续运行监测；不能把短时间无错误写成长期稳定。
- 真实取景目前主要是天花板和墙角，没有食物与水，真实鸟到访、20 cm 安装对焦和进食行为仍待现场调整镜头后验收。
- VoxCPM2 已生成明确标注的测试提示音，时长 3.84 秒；小屏播放 ACK 为 103/103 包、0 丢包、0 错误。ACK 不代替人工听感确认。
- Mac App 重启后数据自检通过，3 条记录与 2 条总结仍可读取，实际播放与中途暂停再次通过。

### 修复后 5 分钟正式监测

- 连续监测 300.61 秒、91 个心跳区间，无 `media_error`，无 Hub 重启。
- 摄像头完成帧率中位数 23.95 FPS；小屏提交帧率中位数 23.94 FPS，最低单窗口 22.13 FPS。提交帧率不是肉眼或摄像测屏结果。
- 摄像头到小屏的延迟中位数 166.1 ms。
- 正式视频源累计出现 4 个 RTP 缺口，服务未重启；没有产生不完整 JPEG 输出。
- 36 个真实分析音频片段中，33 个 `missing_ms=0`，三个分别缺 20、60、20 ms；没有尾音等待超时。少量 UDP 音频缺口仍需长期观察。
- 当前静止天花板画面仍持续触发运动检测。真实模型负例均判定无鸟且没有保存正式到访，但频繁调用说明真实部署时需要继续观察运动阈值与持续事件占用。
- MiniCPM5 固定文案 API 实测通过，返回“喂鸟器文本模型测试通过。”，模型 ID 正确，耗时约 0.37 秒。
- 已启动后续 1 小时健康监测；真实鸟到访、20 cm 对焦和人工听感仍未完成现场验收。

### 小屏提示音杂音排查

- 用户实际听感确认测试提示音像杂音，证明此前的播放 ACK 不能作为音质验收。
- Mac 端 WAV 为 16 kHz、单声道、16 位 PCM，61440 帧、3.84 秒，波形 RMS/峰值正常；VoxCPM2 原始返回也确认为 48 kHz、单声道、PCM16。
- 根因：Mac `pcm_to_rtp_packets` 直接发送主机小端 PCM，而小屏 `audio_play_rtp` 按 RTP/L16 网络大端格式还原样本，导致每个样本高低字节颠倒。
- 已知 7 个 PCM 样本的端到端断言先失败，修复后通过。发送端现在只在 UDP 包化时转换为网络大端，Mac 本地 WAV 保持不变，小屏解码和摄像头麦克风链路不需要改。
- 同一段完整 WAV 已重新发送：103 个包逐样本回环完全一致，小屏 ACK 103/103、dropped=0、errors=0。实际人声是否清晰仍等待用户听感确认，不能仅凭 ACK 宣称修复完成。
- 正式 Hub 已正常重启并加载修复；前一次 1 小时监测为部署修复主动停止，不记为稳定性故障，新的 1 小时监测已启动。
- 长测试中 80 段只有一段疑似有鸟，其余均明确无鸟；该疑似误报触发了旧字节序提示音并保存 899.54 秒待复核事件 `data/live/5e90b10472354d8ca184cf018ac13726.mp4`。它是测试证据，不能冒充真实鸟到访或已确认鸟种。播报出现英文 `unknown` 也列为后续文案修正项。

## 摄像头 OTA 已交付并实测

- 设计与实施计划：`docs/superpowers/specs/2026-12-11-camera-ota-design.md`、`docs/superpowers/plans/2026-12-11-camera-ota.md`。
- 16 MB Flash 已改为 factory、ota_0、ota_1 各 3 MiB；保留旧固件备份 `data/backups/camera_pre_ota_20261211_121612`。
- 初始 USB 刷写只操作摄像头 `/dev/cu.usbmodem101`，小屏未改动。Wi-Fi 查询确认 factory 可响应 OTA 命令。
- 非 Mac URL 和 97 字节伪固件均被拒绝，运行分区保持 factory。
- 有效固件通过真实 Wi-Fi OTA 完整传输 1,064,592 字节并自动重启，factory 切换到 ota_0；SHA-256 为 `42e32a9f1b65c4dec4da108a70fd01b76a92df7a16adc1ade39260c683d66639`。
- 新应用先在 pending_verify 状态启动，恢复 Hub 后实测 23.949 FPS，麦克风和小屏恢复；120 帧后状态变为 valid。
- 首次验收结果：`data/acceptance/camera_ota_verification.json`。首次运行 ota_0、下一升级分区 ota_1、出帧后 ota_state=2。
- 后续应用更新命令：`PYTHONPATH=hub/src python3 -m roost.camera_ota --firmware firmware/camera/build/roost_camera.bin`；查询使用同一模块的 `--info-only`。执行升级时应暂停 Hub，升级并重启后恢复 Hub。
- OTA 不更新 Bootloader/分区表，未实测下载中断电回滚，也未启用 Secure Boot；仅限受信家庭局域网。应用超过 3 MiB 或需要改分区时仍需 USB。
- 当前 OTA 应用已标有效，可以切换移动电源。正式整板测试待供电切换后继续；语音实际听感与真实鸟到访仍是独立待验项。

### OTA 独立复核与第二次无线升级

- 独立复核无 Critical；已修复目标分区成功判定、最终 UDP 状态丢失的结果复核、最终状态重发、瞬时状态读取错误重试，以及 HTTP 内容与审计 SHA-256 使用同一不可变字节快照。
- 新增回归均先失败后通过：异常/缺失目标分区拒绝、最终状态丢失后只读查询确认成功、服务器启动后源文件变化不影响传输快照。
- 修复固件再次通过真实 Wi-Fi OTA：1,064,848 字节，从 ota_0 切到 ota_1，SHA-256 `6b71089c951630445d5da56cc4f206f7fe02efe901f873c23a33337ef689a656`。
- 第二次升级后恢复 Hub，音视频正常，ota_1 已从 pending 转为 valid，下一分区为 ota_0。当前运行分区以这条最新记录为准。
- 完整结果仍保存在 `data/acceptance/camera_ota_verification.json`。实际断电回滚和 Secure Boot 仍未验证。

### 室外曝光与近距对焦历史试验（2026-12-11 14:22；曝光补偿已撤销）

- 偏暗主要不是分辨率或码流问题，而是逆光构图：远处天空与楼体明亮，近处食物处于阴影。食物模糊另涉及对焦，不能靠加亮度解决。
- 保留 `CAMERA_AE_LEVEL=1`，OV5640 自动曝光目标由 55 调为 65；未使用数字亮度拉伸，640×480、JPEG quality 12、24 FPS 均未降低。设置位于 `firmware/camera/main/app_main.c`。
- 调亮前 `outdoor_before_20261211_140222.jpg` 是真实分析录像抽帧；调亮后 `outdoor_after_20261211_141217.jpg` 是 RTP 直接复制原始 JPEG，不经过录像二次压缩。不是恒定照度实验，亮度差异不能全部归因于固件。
- 同一食物 ROI（x=0..500、y=280..470）平均亮度 52.91→76.43，约 +44.5%；中位数 49.99→71.89；低于 40 的像素 29.42%→4.09%。食物区域没有白剪切。
- 高光代价明确：整图 RGB 均不低于 250 的白像素 4.04%→13.84%。因为监视重点是食物，保留温和调亮；现场应减少天空入镜，不应继续猛加曝光。对比见 `outdoor_exposure_comparison.jpg` 与 `outdoor_exposure_comparison.json`。
- 原连续 AF 日志为 `raw=32、focused=0、busy=1`。依据 OV5640 单次对焦完成状态 `0x10`，将 AF 初始化改为手动模式后显式 `trigger + wait`，并在摄像头 UDP 5002 心跳增加 AF 状态。
- 单次对焦固件真实 Wi-Fi OTA 成功，1,065,408 字节，SHA-256 `da7e2796c4c6d71622b0eb8c397148530a4c198dc622b45fd2382681dbd76e07`，从 ota_0 切到 ota_1；最终 ota_state=2、next=ota_0。调亮版固件备份为 `data/backups/roost_camera_exposure_ae1.bin`。
- 调亮后对焦实拍 `focus_single_20261211_142226.jpg` 为直接原始 JPEG。心跳确认 `af_raw=16、af_focused=1、af_busy=0`、摄像头 23.997 FPS；采样窗 24.16 FPS，70 帧，源 RTP gaps=0，不完整 JPEG=0。小屏 feed/decode errors=0。
- 局部细节仅小幅改善，食物仍不够清楚，不能宣称当前 20 cm 构图已完成近摄验收。现场应把镜头略向下调，使食物和水占据画面中心并减少天空，在最终安装位置重启摄像头做一次 AF；若仍模糊，再查近摄能力及镜头前是否有透明防护片。
- 原始图像、对焦局部对比、OTA 和最终健康检查均保存在 `data/acceptance/`。正式 Hub 已恢复，当前运行无 media_error/motion_error，麦克风持续收包。
- 语音字节序和逐包传输虽已验证，但用户尚未确认修复后的实际听感；真实鸟到访、鸟种准确率、真实事件首尾录音和长期户外运行仍待现场验收。

### 显示修正：默认曝光 + 小屏背光调节（2026-12-11；先 80%，现 100%）

- 用户观察指出：摄像头原图本来就够亮，暗主要来自小屏。源码核实 BSP 初始化先设 100%，但 `firmware/display/main/ui.cpp` 随后强制设成 30%；用户判断正确，不应通过摄像头曝光去补小屏背光。
- 上节 `CAMERA_AE_LEVEL=1` 仅是已撤销的历史试验。当前 `firmware/camera/main/app_main.c` 为默认 `CAMERA_AE_LEVEL=0`，保留已验证的单次对焦、640×480、JPEG quality 12 与 24 FPS。
- 默认曝光固件通过真实 Wi-Fi OTA 从 ota_1 回到 ota_0，1,065,408 字节，SHA-256 `55e6d4d5a7e84add21d7752f61342ce675b60103944345c6a1c995bd3c7a963c`，ota_state=2、next=ota_1。原 AE+1 单次对焦固件已备份为 `data/backups/roost_camera_single_af_ae1.bin`。
- 小屏亮度从 30% 调为 80%，没有直接长期拉满，以兼顾功耗与 AMOLED 老化。USB 刷写及 Flash 校验成功，二进制 SHA-256 `7aa995ca7308ad8c82a3a93fb91093b89ca05569b278ecf349341cff831a25ad`；正常复位后的真实启动日志为 `Display brightness=80%`，见 `data/acceptance/display_brightness80_boot.log`。
- 默认曝光原始 JPEG：`data/acceptance/default_exposure_20261211_143529.jpg`。直接 RTP 抓帧为 640×480、24.16 FPS、零源 RTP 缺口、零不完整 JPEG；稳定摄像头心跳 24.006 FPS，AF 仍为 raw16/focused1/busy0。
- 80% 背光前后室外日志对照：30% 时小屏提交帧率中位 20.245 FPS、完成帧 23.918 FPS、解码 48.706ms；80% 时分别 20.489、23.824、47.813ms，feed/decode errors 均为 0。没有证据表明此次背光调整降低了帧率，但也不是严格控制变量的显示器功耗实验。
- 较早室内 23.94 FPS 不能代表室外小屏帧率。当前室外复杂 JPEG 解码约 48ms，小屏实际约 20.5 FPS，摄像头与 Mac 录像仍约 24 FPS。室外小屏全场景 24 FPS 仍需单独优化解码，不得通过降低分辨率或画质凑数。
- 正式 Hub、摄像头、麦克风与小屏已恢复；当前服务没有 media_error/motion_error。80% 的主观亮度仍需用户直接看实体小屏确认，日志与 JPEG 数据不能代替肉眼验收。
- 详细证据：`camera_default_exposure_ota.json`、`default_exposure_20261211_143529.json`、`default_exposure_steady_heartbeat.json`、`display_brightness80_verification.json` 均位于 `data/acceptance/`。
- 用户随后明确选择 100% 小屏亮度，当前 `firmware/display/main/ui.cpp` 已设为 100%。USB 刷写及 Flash 校验通过，SHA-256 `49599cd0d7c7b10f785252741a4ba82155d15f74850d2bd93ff0ea89199e0acd`；真实启动日志为 `Display brightness=100%`。
- 启动早期一次心跳发送 errno=12，随后已恢复，不计为稳定推流故障。有效稳定心跳已提交 621 帧，feed/decode errors=0，麦克风持续收包。摄像头保持默认曝光，未再 OTA。
- 100% 证据：`data/acceptance/display_brightness100_boot.log` 与 `data/acceptance/display_brightness100_verification.json`。满亮度实际观感仍以用户直接看实体屏幕为准。

### Mac App 工具栏统一与正式数据清理（2026-12-11 15:12）

- 用户看到的 `DATA` 不是按钮，而是 `App.swift` 工具栏中的当前目录名静态 `Text`，因此不可点击且容易被误认为调试按钮。该文本已移除；“选择数据目录”与“刷新”现在使用相同的原生 `Label` 按钮结构，文件夹图标与刷新图标并列，完整目录路径位于悬停提示中。
- 清理前正式数据库有 6 条到访、6 次模型调用、2 条每日总结。逐条核对均为评估/调试阶段的 `needs_review`，没有已确认鸟种；包括评估样片、早期花屏、室内运动误报及长时段待复核误报，不能作为真实到访统计。
- 首次清理脚本因两种相对路径解析不一致，在备份阶段主动停止，数据库和原录像未修改。随后按 App 的 `RoostDataLoader.recordingURL` 规则解析新旧路径，完整备份 5 段 live 录像并逐个校验 SHA-256，再清空正式数据库。
- 当前正式数据库为 0 条到访、0 次模型调用、0 条每日总结，`integrity_check=ok`。备份位于 `data/backups/app_test_data_20261211_150556/`，包含数据库、5 段录像及 `cleanup_manifest.json`；评估素材 `data/evaluation` 保留用于模型回归，但不再出现在正式 App 数据中。
- 使用项目标准命令 `xcodebuild -project macos/Roost/Roost.xcodeproj -scheme Roost -configuration Release -derivedDataPath macos/Roost/build build` 构建成功，原交付路径 `macos/Roost/build/Build/Products/Release/Roost.app` 已更新；自检结果为 `0 recordings, 0 visits, 0 daily summaries`。
- 已通过 KimiCU 检查实际 Release 窗口和截图：无 DATA 标签，目录/刷新按钮各一个且样式一致，录像空状态正确。实际点击目录按钮后系统 `NSOpenPanel` 正常打开，取消后返回主窗口。新版 App 保持打开，Hub 正常运行。
- 清理后正式录像为空，因此本轮未重新宣称录像播放通过；播放实现未改动，真实到访产生新片段后再做现场播放验收。

### 实装全流程模拟与正式采集启动（2026-12-11 15:52）

- 实装原始画面 `data/acceptance/installed_scene_20261211_152321.jpg`：640×480、默认 AE=0、24.165 FPS，120 帧、源 RTP gaps=0、不完整 JPEG=0。现场录音 265 包、0 丢包，2 秒 PCM 非静音、missing_ms=0。摄像头心跳 AF raw16/focused1。
- 画质仍有明确限制：近处食物模糊、远处楼体更清晰，水面未入镜。AF `focused=1` 只表示传感器完成对焦，不证明对到喂食区；本轮不把近摄画质标为通过。
- 真实 MiniCPM-V API 预检：当前实装图正确返回 bird_present=false；标准评估视频正确检出 1 只鸟和 eating。可是标注为灰头灯草鹀的样片被识别成“灰头岭雀”，物种准确率仍未通过，正式记录必须继续保留待复核，不能把物种输出当成确定事实。
- 完整模拟到访仅替换运动触发与视觉识别，返回明确标记的“测试小鸟／eating”；真实部分包括摄像头 JPEG、麦克风、事件缓冲、H.264/AAC 封装、MiniCPM5 文案与日报、VoxCPM2、UDP 播放、小屏、SQLite 和 Mac App。
- 模拟事件 ID `6b706a836ace4241a65cdf88b392007c`：约 10.25 秒、640×480、24 FPS、16kHz 双声道；247 个原始帧、补 2 帧，candidate_audio 与 visit_audio 的 missing_ms 均为 0。MiniCPM5 文案与日报准确保留模拟语义，VoxCPM2 实际生成语音，小屏 ACK 77/77、dropped=0、errors=0。
- Mac App 实测刷新后出现模拟录像；播放时进度到 1.2501 秒、按钮变为暂停，暂停后保持 1.3963 秒。统计显示 1 条待复核、0 个已确认鸟种，日报明确显示模拟、需清理。
- 模拟结束后已定向删除测试 visit/model_call/daily_summary/语音缓存，录像移至 `data/acceptance/installed_simulated_visit.mp4` 作为证据。正式数据库恢复 0/0/0，App 实际刷新回空状态。完整证据 `data/acceptance/installed_simulated_visit.json`。
- 对焦区域试验依据 OV5640 80×60 VVF，将 touch zone 设为左上角 (32,42)、大小 16×12（图像 x=256..384、y=336..432）。真实 OTA 与抓图执行成功，但食物相邻边缘细节约 -1.6%、目标框约 -3.8%，远处楼体约 +17.5%，没有改善，未保留该无效改动。
- 回滚固件与试验前备份 SHA-256 均为 `55e6d4d5a7e84add21d7752f61342ce675b60103944345c6a1c995bd3c7a963c`，当前运行 ota_0、ota_state=2。源码也已同步回滚。现场仍需把食物和水移到画面中央、镜头略下压并适当后移后重新对焦，以区分对焦目标与近摄距离问题。
- 正式服务于 15:43:44 启动并持续运行；15:52 汇总时 Hub PID 19059 仍存活，当前运行无 media/motion/event/speech 错误。麦克风 25,087 包、0 丢包；摄像头 23.997/23.972 FPS、AF focused1；小屏室外提交中位 20.368 FPS、延迟中位 219.85ms、feed/decode errors=0。
- Launch Agent `RunAtLoad=true`、`KeepAlive.SuccessfulExit=false`，异常退出自动重启已配置。`caffeinate -dimsu -t 86400` 的系统/显示/磁盘防睡眠断言均已核实。磁盘剩余 94.78 GiB。
- 正式数据库当前 0 visits/0 model_calls/0 summaries，live 无 MP4，只有 event/motion 两个 FFmpeg，没有连续录像。真实有鸟或待复核事件才会进入正式存储；每日总结计划在本机时间 23:55 生成。Mac App 明天点“刷新”即可查看新结果。
- `data/acceptance/formal_24h_start.json` 保存正式启动健康快照。当前只是启动前验收，不宣称已经完成 24 小时稳定运行；提示音主观听感、真实鸟到访与鸟种准确率、近距画质及室外小屏 24 FPS 仍分别待验。

### 用户确认实装范围与室外 20 FPS 原因（2026-12-11 16:01）

- 用户确认鸟落在画面视野中心，对焦符合实际安装需求，不再继续调整对焦或安装距离。保留当前默认曝光与中央单次 AF 固件；此前区域对焦试验仅作为已回滚的历史记录。
- 用户确认喂食器只有杂粮、谷物等，没有水，鸟只进食，不需要饮水检测。`Behavior.DRINKING` 已删除；视觉提示的 behavior 列表改为 `eating|preening|perching|alert|other|unknown`，明确只提供谷物、不提供水、不检测饮水。
- `service.py` 的英文 bird alert 与中文语音文案映射均移除 drinking；Mac App `Models.swift` 的“饮水”标签也移除。模型若仍返回 drinking，解析层通过未知枚举兜底为 `unknown`，不会进入饮水播报或统计。
- 一次性解析回归先按预期失败，修改后通过：drinking→unknown，其余 eating/preening/perching/alert/other/unknown 不变。真实 MiniCPM-V 饮水评估素材回归的最终 behavior 不是 drinking（该次返回 eating，仅证明范围限制，不作为真实喂食或模型理解正确的结论）。
- Mac App Release 标准构建成功，自检通过。Hub 已于 16:01:10 重启加载新规则，新运行无媒体错误，麦克风、小屏正常；新的 24 小时 caffeinate 已启动。
- 正式运行已自然产生一条非模拟待复核记录 `cd7d3f6f3cd74e9fb4fa7ae93b8ad68b`，约 82.01 秒、perching、物种未知、needs_review。它不是确认鸟到访，也不是本轮模拟数据，已保留供人工复核。
- 室外小屏约 20 FPS 的根因是 JPEG 解码预算：24 FPS 每帧最多 41.67ms，而实装室外复杂画面的解码约 47–50ms，对应理论上限约 20–21 FPS。网络完成帧仍约 24 FPS、feed/decode errors=0，Mac 事件录像也独立保持 24 FPS。
- 小屏队列主动丢弃来不及处理的帧以保留最新画面和控制延迟，因此 queue_dropped 增加不是同等数量的网络丢包。调亮度前室外中位 20.245 FPS，调后约 20.489 FPS，不是背光导致；较早室内简单画面曾达到 23.94 FPS，不能外推室外。
- 若后续要求小屏也稳定 24 FPS，需要把解码耗时压到 41.67ms 以下，单独优化 JPEG 解码器/执行路径；不能靠调亮度或 Wi-Fi 解决，也不通过降低摄像头分辨率、录像画质或摄像头帧率凑数。今晚正式采集前不贸然改解码链路。

### 小屏 24 FPS 实机优化试验：未达标并完整回滚（2026-12-11 16:42）

- 用户明确要求尝试小屏 24 FPS，约束是不降低摄像头分辨率、录像质量或小屏显示分辨率。只修改小屏固件，摄像头和 Hub 主链路未改；原 100% 亮度固件备份为 `data/backups/roost_display_brightness100.bin`。
- 原始室外基线：面板提交中位 20.335 FPS、网络完成 23.899 FPS、解码 48.543ms、送屏 46.991ms、feed/decode errors=0。配置核实 CPU 240MHz、PSRAM 80MHz、编译性能优化已启用；`esp_new_jpeg` 已含 ESP32-S3 SIMD/汇编。
- `esp_new_jpeg` 官方性能表中 640×480、4:2:0、RGB565 解码约 20.46 FPS，与实测接近，说明原解码器已接近该库公开参考吞吐，不存在简单打开某个性能开关即可到 24 的路径。
- 分块解码试验：640×480 分块输出到内部 RAM，再复制到帧缓冲，显示仍中央 480×480。实测解码约 53.2ms、约 18.7 FPS，比原方案慢，且 DMA 最小余量降到约 6.4KB、心跳发送受影响，立即否决并移除。
- QSPI 试验：40→60MHz 时送屏中位约 41.66ms，但解码仍是瓶颈，面板仍约 20.34 FPS；80MHz 仅用于双核试验。送屏提速本身不能提升最终 FPS。
- 双核试验使用两个独立解码器、递增序号重排、真实核心分工，最终面板不是解码任务自报。初版约 17.17 FPS；调度让出后约 17.54 FPS；扩展到 5 个 PSRAM 帧缓冲和 2 个待显示槽位后约 17.286 FPS。最后版本单帧解码指标约 45ms、送屏约 35ms，但实际吞吐仍不达标，且延迟升至约 370ms，因此按约定停止该架构，不继续叠加修补。
- 所有试验代码均已从 `app_main.cpp`、`ui.cpp/.h`、`jpeg_display.cpp/.h` 和 BSP QSPI 配置移除，恢复单解码器、两个帧缓冲、40MHz QSPI、100% 亮度。
- 回滚构建与备份 SHA-256 完全一致：`49599cd0d7c7b10f785252741a4ba82155d15f74850d2bd93ff0ea89199e0acd`。重新刷写后启动正常，DMA 余量恢复约 26KB，实测约 19.844 FPS、延迟 214.1ms、feed/decode errors=0，摄像头和 Mac 录像仍约 24 FPS。
- 初次回滚脚本误用 `LIVE 20.` 字符串作为通过条件，实际 19.84 FPS 属正常室外约 20 范围；已改用二进制哈希、19.5–20.8 FPS 容差、启动状态、错误数和延迟综合验收，通过，无需再次刷写。
- 结论仅是本轮在保留原图像与全分辨率前提下，分块、QSPI 和双核管线未实现稳定 24 FPS，不宣称硬件永远无法达到。后续若继续需更换或深度修改解码方案，并重新评估画质、吞吐、延迟和长期稳定性。正式采集服务保持运行，实验未生成模拟到访或修改正式数据。

### 演示数据与正式 VoxCPM2 语音实验室（2026-12-13）

- 用户明确区分：模拟数据仅用于纯演示版本；语音实验室是正式功能，不随演示开关隐藏。
- 历史上曾加入独立 `data/demo` 供录屏展示；后续用户明确要求清除演示内容，现已删除虚构数据库、AI 小鸟素材、演示入口及对应生成/播放代码。VoxCPM2 语音实验室继续作为正式功能保留。
- 当前 App 只读取真实数据目录，不再提供演示切换。真实到访“1cf5d8ac75eb444993e4bb1271af7745”于 2026-12-13 13:21:55（UTC+8）触发，13:22:02 保存，含 4 秒 H.264 画面和 16 kHz 双声道音轨。上午 11:21 查询时数据库为 0 条，该记录当时尚未产生；原始事件日志和文件时间已交叉核实。
- 待复核鸟种不再隐藏为“待确认鸟种”：界面与自检显示“待复核·珠颈斑鸠”，但不计入已确认鸟种。新增真实数据展示回归，确保待复核候选可见且不被误报为已确认。
- 正式语音实验室支持自定义文案、默认音色、文字音色设计、WAV 参考音色复刻、可选逐字稿、CFG、参考音频降噪和文本规范化。API Key 继续只由 Python 客户端从环境或 macOS Keychain 读取。
- 真实 API 验证：默认音色 2.72 秒，文字设计音色 5.44 秒，项目自生成 WAV 的普通参考复刻 3.52 秒，均为 48 kHz 单声道。没有使用私人录音。
- 实测 Mac 播放与结束恢复；同一段默认 WAV 发送小屏收到 73 包播放回执。ACK 不等于人工听感验收。实际导出 `data/audio/Roost_Demo_Export.wav`，与源 WAV 的 SHA-256 完全一致。
- 真实生成曾暴露流式 WAV 的 RIFF/data 长度为 `0xFFFFFFFF`，Python 误报 44739.24 秒；FFmpeg 实际时长 2.72 秒。新增回归先复现失败，再按实际 PCM 重写标准 WAV，第二次真实生成已正确显示 2.72 秒。首个异常头测试文件已删除。
- Release App 实际操作通过：演示切换、录像播放/暂停、行为详情、鸟种与行为统计、每日归纳、语音生成、Mac 播放、导出及返回真实数据。原生参考文件选择器已打开；参考复刻的真实 API 验证通过同一 Python 客户端命令完成，未宣称自动化完整走完文件选中流程。
- 最终标准 Release 构建成功，无编译警告；14 项 Python 回归和既有 RTP 大端字节序回归通过。App 自检为演示 5 visits/4 recordings/2 summaries/3 species、真实 0 visits；所有演示录像链接存在且可读取。Hub PID 34870 仍在运行，未重启采集服务或修改固件。
- 实现计划与验收记录：`docs/superpowers/plans/2026-12-13-demo-speech-studio.md`、`.superpowers/sdd/2026-12-13-demo-speech-studio/progress.md`。

### 演示横幅与声音描述布局修正（2026-12-13）

- 用户实测发现行为页演示横幅与搜索栏重叠、声音描述首行截顶。截图与 AX 坐标复现：横幅底部 y=86、搜索框顶部 y=64，间距 -22 点。
- 根因分别为覆盖式 `safeAreaInset` 没让 HSplitView 内容让位，以及声音描述 TextEditor 缺少播报文案输入框已有的内边距。
- 横幅改为 detail 内真正参与布局的 VStack 顶部区域；声音描述增加 6 点内边距。相同 AX 几何断言从 RED（-22）变为 GREEN（+22），两页修复后截图均确认无重叠、首行完整。
- Release 构建成功；14 项 Python 回归与 RTP 回归再次通过，演示/真实数据自检通过，正式数据库哈希未变，Hub 未重启。

### 声音描述首行截顶的二次修正（2026-12-13）

- 用户截图指出上一版仍截顶，判断正确。外层 `.padding(6)` 只移动整个 ScrollView，未改变 NSTextView 内部文字容器的裁剪位置，不能据此认定修复。
- 已移除该方案，改用 `NSViewRepresentable` 原生 NSTextView，设置 `textContainerInset = (width: 8, height: 10)`，保留 Binding 与 delegate 文本同步。
- Release 构建成功。对默认文本和聚焦状态分别截取原始分辨率局部图，“清亮、亲切、语速稍快”首行均完整，上方有明确内部留白；AX 确认聚焦状态。
- 14 项 Python 回归、演示数据自检再次通过，正式数据库哈希未变。

### 演示清理与真实到访复核（2026-12-13）

- 演示数据库、AI 小鸟素材、演示生成/播放脚本及 Mac 演示入口已全部移除；VoxCPM2 语音实验室、MOSS 参考音、参考逐字稿和默认三句提示文案保留。
- 真实录像在 Mac App 中实际播放并暂停，声音入口正常；行为页显示“待复核·珠颈斑鸠”，不把它计入已确认鸟种。
- 上午 11:21 查询时数据库确实为 0 条，当前真实片段于 13:21:55 触发、13:22:02 保存。原始事件、文件修改时间与提问时间戳一致，未发现已保存记录被漏查；若指上午肉眼见到的另一只鸟，则没有可检索的到访事件，不能据此断言鸟未出现。
- 清理后 13 项 Python 回归、RTP/L16 回归及 Release 构建通过。正式 Hub 持续运行，小屏心跳 feed_errors=0，麦克风持续接收且 dropped_packets=0，数据库 integrity_check=ok。
