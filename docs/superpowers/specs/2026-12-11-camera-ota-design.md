# 摄像头局域网 OTA 设计

## 目标与边界

让 ESP32-S3-CAM-OV5640 在首次 USB 刷写后，可以从 MacBook 通过家庭局域网更新应用固件，避免每次修改都拔插摄像头。小屏继续保留 USB 调试，不在本次增加小屏 OTA。

- 保持 640×480、原 JPEG 质量、24 FPS、麦克风和小屏转发行为不变。
- 只更新应用固件；Bootloader、分区表变更仍需要 USB。
- 不自动检查或安装更新，不连接公网固件服务器。
- 更新由 Mac 显式发起，使用 HTTP/TCP 传输，UDP 只承载控制与状态消息。
- 原型只接受配置中 Mac IP 的 OTA 命令和 URL。HTTP 服务仅更新期间运行并绑定 Mac LAN 地址。该方案不面向不受信网络；后续可叠加签名固件与 Secure Boot。

## 方案与取舍

采用 ESP-IDF 原生 `esp_https_ota` / `esp_ota_ops`，而不是引入 ArduinoOTA 组件或自造 UDP 文件传输。原生组件已经提供镜像头、芯片目标、应用镜像校验、写入非运行分区和启动分区切换，减少维护成本。

自定义 16 MB Flash 分区：保留原 NVS/PHY 区域，增加 `otadata`，设置 3 MiB `factory`、3 MiB `ota_0`、3 MiB `ota_1`。当前应用约 0.9 MiB，空间充足。工厂分区保留可 OTA 的恢复固件；常规升级在两个 OTA 分区之间轮换。

启用 Bootloader 应用回滚。新 OTA 应用只有在摄像头成功发送至少 120 帧后才调用 `esp_ota_mark_app_valid_cancel_rollback()`。下载中断、镜像校验失败时不改变启动分区；待验证应用若不能完成启动与出帧，重启时由 Bootloader 回退。

## 组件

### 摄像头

新增 `ota_update.c/.h`，通过现有 UDP 控制端口接收：

- `camera_ota_info`：返回应用版本、构建时间、运行分区与下一升级分区。
- `camera_ota_begin`：包含请求 ID、Mac 本地 HTTP URL 和预期字节数；创建独立 OTA 任务并回复进度。

仅 `CONFIG_ROOST_HUB_IP` 可以发起命令，URL 主机也必须是该地址。OTA 任务检查目标分区容量，循环调用 `esp_https_ota_perform()`，确认完整接收并核对预期字节数后，才调用 `esp_https_ota_finish()`。失败时中止，不重启、不修改当前启动分区；成功后先回复状态，再重启。

### Mac

新增 `roost.camera_ota` 命令：读取应用 `.bin`，计算文件 SHA-256 供审计，启动只提供单一随机路径的本地 HTTP 服务，查询升级前分区，发送升级命令并显示进度。摄像头重启后再次查询，确认运行分区确实切换。HTTP 服务不暴露目录，结束后关闭。

## 验证

1. Python 编译与摄像头 ESP-IDF 完整构建，确认镜像小于 3 MiB，视频配置未变。
2. 首次只刷摄像头 `/dev/cu.usbmodem101`，不碰小屏 `/dev/cu.usbmodem3101`；确认运行 `factory`、视频与麦克风恢复。
3. 非固件文件 OTA 必须被拒绝，原分区继续运行。
4. 有效固件无线 OTA 后确认从 `factory` 切换到 `ota_0`，重启 Hub 后恢复 24 FPS 视频、小屏与声音。
5. 记录成功和失败日志。实际断电回滚、Secure Boot 和不受信网络安全不在本轮已验证范围内。
