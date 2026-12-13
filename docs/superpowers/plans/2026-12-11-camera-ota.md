# Camera OTA Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 首次 USB 刷写后，摄像头可由 MacBook 通过局域网安全地轮换 OTA 应用分区，不再为每次固件修改拔插 USB。

**Architecture:** UDP 只承载来自 Mac 的显式控制与状态；摄像头用 ESP-IDF 原生 HTTP OTA 下载到非运行应用分区。自定义 factory + ota_0 + ota_1 分区、镜像完整性校验和启动回滚保护现有可运行固件。

**Tech Stack:** ESP-IDF 5.5.5 / C11、esp_https_ota、esp_ota_ops、Python 3 标准库 HTTP/UDP。

**Spec:** `docs/superpowers/specs/2026-12-11-camera-ota-design.md`

## Global Constraints

- 保持 640×480、JPEG quality 12、24 FPS、音频和小屏转发参数不变。
- 只更新应用 `.bin`；不通过 OTA 更新 Bootloader 或分区表。
- 仅配置中的 Mac IP 可发起命令和提供 URL；不自动更新、不访问公网固件服务。
- 当前目录不是 Git 仓库，不执行 Git 操作；无既有测试框架，用一次性协议断言、真实构建/刷写和硬件验证。
- 主会话直接实施；小屏 `/dev/cu.usbmodem3101` 不得被本次刷写触碰。

## Review Focus

- 非 Mac 来源或非 Mac URL：Task 1 协议断言验证拒绝且不创建 OTA 任务。
- 不完整、非固件或超大镜像：Task 1/4 验证不改变当前启动分区。
- 重复命令与并发更新：Task 1 验证同请求幂等、不同请求返回 busy。
- 断电或新应用未通过出帧验证：Task 1 配置回滚，Task 4 明确记录未实测的故障类别。
- OTA 后音视频时间戳重置：Task 4 重启 Hub 并验证真实流恢复。

---

### Task 1: 双分区与原生 OTA 固件

**Files:**
- Create: `firmware/camera/partitions.csv`
- Create: `firmware/camera/main/ota_update.c`
- Create: `firmware/camera/main/ota_update.h`
- Modify: `firmware/camera/main/CMakeLists.txt`
- Modify: `firmware/camera/main/rtp_sender.c`
- Modify: `firmware/camera/main/app_main.c`
- Modify: `firmware/camera/sdkconfig.defaults`
- Modify: `data/camera_sdkconfig.conf`（仅 OTA/分区相关键）

**Interfaces:**
- `void ota_handle_control(const cJSON *message, const struct sockaddr_in *source)` 处理 `camera_ota_info` 与 `camera_ota_begin`。
- `void ota_mark_valid_after_frames(uint32_t frame_count)` 在至少 120 个成功帧后确认待验证应用。
- UDP JSON 状态：`camera_ota_status`，字段 `request_id/stage/received/total/error`；信息：`camera_ota_info`，字段 `version/build_date/build_time/running_partition/next_partition/ota_state`。

- [x] 用一次性断言确认 OTA 模块与自定义分区尚不存在，记录 RED。
- [x] 创建 NVS/PHY 原偏移不变、`otadata@0x10000`、三个 3 MiB 应用分区的 CSV；启用 custom partition、HTTP OTA 和 Bootloader rollback。
- [x] 实现来源 IP、URL 前缀、请求 ID、预期大小与 busy/重复请求校验；无效请求不创建任务。
- [x] 用独立任务执行 `esp_https_ota_begin/perform/is_complete_data_received/finish`，禁止自动重定向；成功才回复 rebooting 并重启，失败 abort 且保留当前启动分区。
- [x] 将控制入口接入 `rtp_sender_poll_time_sync()`，在成功出帧达到 120 后标记有效；不改变视频或音频配置。
- [x] 运行 Python 协议断言、`python3 -m py_compile hub/src/roost/*.py` 和 `idf.py build`。Expected: 构建成功，应用小于 `0x300000`。

### Task 2: Mac 本地 OTA 工具

**Files:**
- Create: `hub/src/roost/camera_ota.py`

**Interfaces:**
- CLI：`python3 -m roost.camera_ota --firmware PATH [--camera-ip 192.168.2.40] [--hub-ip IP] [--info-only]`。
- 正常退出时打印升级前后 `running_partition/version`、文件大小与 SHA-256；任何下载/校验失败均非零退出且不报告成功。

- [x] 用一次性伪摄像头 UDP 断言覆盖 info 查询、单文件 HTTP、随机路径 404、错误状态和超时，先确认模块缺失 RED。
- [x] 实现仅绑定 Mac LAN IP 的临时 HTTP 服务与单随机文件路径，固件传输使用 Content-Length，服务结束后关闭。
- [x] 实现带请求 ID 的 UDP 命令、有限重试、进度输出、busy/错误处理，以及重启后分区切换确认。
- [x] 重跑伪摄像头协议断言和 Python 编译。Expected: 全部通过，无目录浏览或永久后台服务。

### Task 3: 首次 USB 刷写与恢复基线

**Files:**
- Create: `data/acceptance/camera_ota_initial_flash.log`
- Create: `data/acceptance/camera_ota_baseline.json`

- [x] 正常停止正式 Hub，确认摄像头仍连接 `/dev/cu.usbmodem101`，小屏不参与刷写。
- [x] 执行 `idf.py -p /dev/cu.usbmodem101 flash`，保存日志。Expected: factory 应用写入 `0x20000`，分区表写入成功。
- [x] 查询 OTA info 并保存基线。Expected: `running_partition=factory`，下一分区为 `ota_0`。
- [x] 重启 Hub，确认麦克风、小屏心跳、640×480/24 FPS 和没有连续录像进程。

### Task 4: 真实 OTA、失败保护与交付

**Files:**
- Create: `data/acceptance/camera_ota_verification.json`
- Modify: `docs/restart-checkpoint.md`
- Modify: `.superpowers/sdd/2026-12-11-event-only-storage/progress.md`

- [x] 用非固件小文件执行 OTA。Expected: 摄像头拒绝、工具非零退出、info 仍显示原分区且无需复位恢复。
- [x] 对有效 `roost_camera.bin` 执行无线 OTA。Expected: 完整下载、校验、重启，运行分区从 factory 切到 ota_0。
- [x] 重启 Hub，验证出帧后 OTA 状态转为 valid，视频、麦克风、小屏和 Mac App 数据仍正常。
- [x] 记录实际结果与未实测的断电回滚/Secure Boot 边界，清理无效测试文件，恢复后续健康监测。
