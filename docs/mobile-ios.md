# iPhone 客户端（v0.2.0）

## 功能与边界

原生 SwiftUI，要求 **iOS 17 或更高版本**。Mac 负责采集、分析和存储，iPhone 通过 `http://<Mac-IP>:8765` 读取画面和真实事件，不绕过 Mac 直接连接摄像头。

v0.2.0 只保留两个标签：

- **直播**：原始 640×480 JPEG 画面、实测帧率、全屏观看、Mac 地址编辑和断线重连。仓鼠场景显示“仓鼠观察”，不再展示双鸟卡、统计或成就。
- **动态**：按时间查看真实事件，播放带现场声音的录像，并查看仓鼠的位置、动作、模型证据、不确定性和片段时长。仓鼠场景显示“仓鼠动态”和“观察详情”，不包含鸟类主体或食量字段。没有事件时显示空状态，不生成演示数据。

Mac App 同样只保留 **录像、提示音** 两个入口。原鸟笼和阳台的 Hub 数据格式及读取兼容保留，不在界面上叠加双鸟统计、行为分析或成就页面。

仓鼠提示只在模型实际看见仓鼠且返回可见证据时触发。每趟活动首次确认提醒一次，说明可见位置和动作；位置未知时说“视野内”，动作未知时明确“具体动作待确认”，不逐帧解说，也不推断健康状况。

## 连接 Mac

1. 仓鼠机位准备好后，启动 Hub 并设置 `ROOST_SCENE=hamster` 或 `--scene hamster`。没有仓鼠机位时，不要把正在运行的鸟笼服务切换到仓鼠模式。
2. 用 Xcode 打开 `ios/Roost/Roost.xcodeproj`，选择模拟器或自己的 iPhone 运行。实体设备的签名由使用者在 Xcode 中配置。Bundle ID 为 `com.emwstudio.roost`，保留已有 Team 设置。
3. 打开“直播 → 连接设置”，输入 `Mac-IP:8765`，例如 `192.168.2.27:8765`。省略端口时使用 8765，也可填写完整的 `http://` 地址。
4. 点击“保存并连接”。地址持久化保存，连接失败可以重试。

快照每 15 秒读取一次，也可以下拉刷新；直播保持独立连接，不等待模型调用。App 不包含模型 API Key。局域网描述仅用于系统本地网络权限，未全局放开 App Transport Security；本次使用数字 IP 的本地 HTTP 连接，不申请公网 HTTP 访问。

### 网络安全边界

Hub 默认在 `0.0.0.0:8765` 提供无认证的只读 HTTP 接口，实际保护依赖可信局域网、路由器隔离和 Mac 防火墙。**不要把端口映射到公网，也不要在不可信网络中开放。** 不承诺公网访问、账号、远程推送或云同步。可通过 `ROOST_MOBILE_PORT` 修改端口。

### 接口

| 路径 | 用途 |
| --- | --- |
| `GET /api/v0.2/health` | Hub 版本、场景、最新帧序号、帧龄和关闭状态 |
| `GET /api/v0.2/snapshot` | 当前场景的真实录像及观察信息 |
| `GET /api/v0.2/recordings/<visit-id>.mp4` | 按数据库 ID 读取录像；支持 HEAD 和单段 `Range: bytes=...` |
| `GET /api/v0.2/live.mjpeg` | Mac 中继的原始 JPEG MJPEG 帧流 |

快照只读查询 SQLite，不触发模型调用。旧 Hub 缺少 `cage_subjects`、`achievements` 等字段时 App 使用空默认值，旧场景录像继续可读。`recording_url` 只在数据库对应的真实 MP4 存在时返回；缺失时为 `null`，App 不创建播放器。

录像路径限制在配置的录像目录内，非法 ID、路径穿越或缺失文件返回 404。直播不重新编码、不降低摄像头分辨率，也不传输摄像头环境声；现场声音保留在事件录像中。

URLSession 先返回 MJPEG 总响应，再逐个返回 `image/jpeg` 部件。`LiveStreamResponse` 接受两种合法响应，`LiveFrameAssembler` 兼容部件化 JPEG 和带 `Content-Length` 的原始 multipart 数据；半包等待补齐，截断数据不会交给 `UIImage`。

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

# 仓鼠与旧场景兼容模型
swiftc -parse-as-library \
  ios/Roost/Roost/Models.swift \
  ios/Tests/Models/main.swift \
  -o .ios-build/models-check && .ios-build/models-check

# iOS 通用模拟器构建，不改变签名配置
xcodebuild -project ios/Roost/Roost.xcodeproj \
  -scheme Roost -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build
```

iOS 工程使用同步文件组和生成式 Info.plist，不要另加实体 `Info.plist`。新增 Swift 文件由同步文件组自动纳入。

## 验收范围

- Python 覆盖仓鼠位置/动作解析、提醒去重、空证据、非法字段、原视频音轨、独立数据库、快照与 Range 下载。
- Swift 脚本覆盖 MJPEG、直播响应、仓鼠/旧场景模型和 nil 录像链接。
- 模拟器已实际查看“直播、动态”两个标签，并点击真实录像进入播放；模拟器结果不等于实体 iPhone 验收。审查修复后的直播画面约 23.9–24.2 FPS，最后恢复原 `192.168.2.27:8765` 鸟笼连接。
- 真实仓鼠快照已验证位置、动作、证据和空主体字段，Swift 模型已验证“仓鼠 / 绿色容器边缘 / 攀爬”。预览文本通道未能正确替换地址，原生软件键盘开关为 disabled，因此未完成仓鼠场景的模拟器交互验收，也不声称完成真机仓鼠界面验收。
- 实体 iPhone 的签名验证和安装曾成功，设备启动时未解锁，因此没有声称完成真机界面验收。
- 仓鼠现场机位的识别效果、实际提醒到达和实体扬声器听感需在对应硬件就位后另行验证；用户提供 MP4 的离线结果不是现场监测结果。
