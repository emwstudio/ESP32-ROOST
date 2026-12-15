# iPhone 客户端（v0.2.0）

## 功能与边界

原生 SwiftUI，要求 **iOS 17 或更高版本**。Mac 仍是采集、分析和存储中枢，iPhone 通过 `http://<Mac-IP>:8765` 获取实时画面和真实数据，不绕过 Mac 直接连接摄像头。

当前支持鸟笼 `cage` 与阳台 `balcony` 两种场景。鸟笼版本的四个页面为：

- **直播**：原始 640×480 JPEG 画面、实测帧率、全屏观看、Mac 地址编辑和断线重连；下方显示小白、小黑的品种候选、今日饮水/进食次数、最近可见时间和最近行为。
- **动态**：真实饮水/进食片段、两只鸟或身份待确认的主体、带现场音轨的播放/暂停、播完重播、模型证据和不确定性。
- **分析**：今日饮水、进食和动态数，两只鸟的今日/累计次数、按小时分布及 MiniCPM5 日报。
- **成就**：每只鸟各自的饮水和进食成长线，在真实累计 **1、10、50、100、500 次** 时自动解锁，显示进度、差距和解锁时间。

“小白”和“小黑”是按羽色人工指定的名字，不是品种。低置信度品种只作为候选；黑鸟尚未获得清晰品种证据时显示“品种待确认”。身体状况只以可见行为记录呈现，不推断健康或疾病。

次数以 `(event_id, subject_id, behavior)` 去重：同一趟活动中，每只鸟的每种行为至多一次。两只鸟同时发生同一行为才分别计数。鸟笼长活动最多按 60 秒分段收尾，后续活动另计，避免缓冲无限增长。次数是保守下限，不是每一口水、每一粒小米或实际摄入量。身份不确定的录像可以保留复核，但不归入小白或小黑。

没有真实事件时显示零次和空状态，不生成演示到访、统计或成就。旧贴纸图鉴及本机手动打卡已移除，成就完全由 Mac 的 SQLite 真实事件驱动。

## 连接 Mac

1. 启动 0.2.0 或兼容版本的 Hub，鸟笼模式使用 `ROOST_SCENE=cage` 或 `--scene cage`。确保手机与 Mac 在同一个可互通的 Wi-Fi 下。
2. 用 Xcode 打开 `ios/Roost/Roost.xcodeproj`，选择模拟器或自己的 iPhone 运行。实体设备的签名由使用者在 Xcode 中配置。当前 Bundle ID 为 `com.emwstudio.roost`，Team 使用本机已配置的开发团队。
3. 打开“直播 → 连接设置”，输入 `Mac-IP:8765`，例如 `192.168.2.27:8765`。省略端口时使用 8765，也可填写完整的 `http://` 地址。
4. 点击“保存并连接”。地址持久化保存，错误地址会提示，连接失败可以重试。

快照每 15 秒读取一次，也可以下拉刷新；直播保持独立连接，不等待模型调用。局域网描述仅用于系统本地网络权限，App 不包含模型 API Key。未全局放开 App Transport Security；本次使用数字 IP 的本地 HTTP 连接，不申请公网 HTTP 访问。

### 网络安全边界

Hub 默认在 `0.0.0.0:8765` 提供无认证的只读 HTTP 接口，实际保护依赖可信局域网、路由器隔离和 Mac 防火墙。**不要把端口映射到公网，也不要在不可信网络中开放。** 当前版本不承诺公网访问、账号、远程推送或云同步。可通过 `ROOST_MOBILE_PORT` 修改端口。

### 接口

| 路径 | 用途 |
| --- | --- |
| `GET /api/v0.2/health` | Hub 版本、场景、最新帧序号、帧龄和关闭状态 |
| `GET /api/v0.2/snapshot` | 场景、录像、日报、个体状态、真实统计及成就 |
| `GET /api/v0.2/recordings/<visit-id>.mp4` | 按数据库 ID 读取录像；支持 HEAD 和单段 `Range: bytes=...` |
| `GET /api/v0.2/live.mjpeg` | Mac 中继的原始 JPEG MJPEG 帧流 |

快照只读查询 SQLite，不触发模型调用。`scene=cage` 时增加 `cage_subjects`、`achievements` 和 `cage_today`；旧 Hub 缺少这些字段时 App 使用空默认值，旧阳台录像继续可读。`recording_url` 只在数据库对应的真实 MP4 存在时返回；缺失时为 `null`，App 不创建播放器。

录像路径限制在配置的录像目录内，非法 ID、路径穿越或缺失文件返回 404。直播不重新编码、不降低摄像头分辨率，也不传输摄像头环境声；现场声音保留在事件录像中。

URLSession 会先返回 MJPEG 总响应，再逐个返回 `image/jpeg` 部件。App 的 `LiveStreamResponse` 接受两种合法响应，`LiveFrameAssembler` 兼容部件化 JPEG 和带 `Content-Length` 的原始 multipart 数据；半包等待补齐，截断数据不会交给 `UIImage`。

## 构建与检查

```bash
# Python Hub 回归
PYTHONPATH=hub/src python3 -m unittest discover -s hub/tests -v

# MJPEG 原始字节解析
swiftc -parse-as-library \
  ios/Roost/Roost/MultipartJPEGDecoder.swift \
  ios/Tests/Multipart/main.swift \
  -o .ios-build/decoder-check && .ios-build/decoder-check

# URLSession 响应与部件组帧
swiftc -parse-as-library \
  ios/Roost/Roost/LiveStreamResponse.swift \
  ios/Roost/Roost/LiveFrameAssembler.swift \
  ios/Roost/Roost/MultipartJPEGDecoder.swift \
  ios/Tests/LiveStream/main.swift \
  -o .ios-build/live-stream-check && .ios-build/live-stream-check

# 双鸟、成就、旧场景兼容模型
swiftc -parse-as-library \
  ios/Roost/Roost/Models.swift \
  ios/Tests/Models/main.swift \
  -o .ios-build/models-check && .ios-build/models-check

# iOS 通用模拟器构建，不改变签名配置
xcodebuild -project ios/Roost/Roost.xcodeproj \
  -scheme Roost -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build
```

iOS 工程使用同步文件组和生成式 Info.plist，不要另加实体 `Info.plist`。新增 Swift 文件由同步文件组自动纳入，移除的贴纸不再随 App 打包。

## 验收记录

- Python 后端回归覆盖双鸟解析、重复事件去重、录像生命周期、快照与 Range 下载、499/500 成就边界。
- Swift 脚本检查覆盖 MJPEG 解析、直播响应、双鸟/旧场景模型、nil 录像链接及成就进度。
- iOS simulator 构建已通过。任务独立模拟器已安装并启动本次构建，浏览器中可见真实摄像头直播，实测约 22.5–24 FPS；已通过浏览器点击切换直播与成就页，打开连接设置并确认完整软键盘和当前 Mac 地址。上述为模拟器结果，不等同于实体 iPhone 验收。
- 正式 Hub 已切换为 `cage` 并保持运行。浏览器中已验证真实录像的打开、画面推进、暂停、滑动查看模型证据、播放中返回列表和重新进入待播放状态；真实事件会解锁成就。录像为 640×480、24 FPS，含 16 kHz 双声道音轨，Range 下载已验证。
- 多行为卡片已将行为与时长分行，品种提示不会把单只鸟的拉丁学名套用到两只鸟身上。
- 一段重启前已编码的真实片段按实际媒体时长恢复并标记为部分录像，不把它当成完整活动，也不重复计数。
- 实体 iPhone 的签名验证和最终构建安装已成功；启动时系统报告设备未解锁，因此尚未完成真机界面验收。解锁后打开 ROOST，如仍提示开发者不受信任，需在系统设置中信任当前开发证书。
- 已开始的持续观察会继续积累数据；当前验收不声称已经完成未来 24 小时的身体状况结论，也不验证实体扬声器听感。
- 模型对真实白鸟样本给出过低置信度候选；新鸟笼提示词在运动模糊样本上保留羽色，但不确认品种。黑鸟没有清晰样本时不填写品种。
- 部署后的未来 24 小时记录持续积累；未发生的饮水、进食和身体状况不能提前声称已监测或正常。
