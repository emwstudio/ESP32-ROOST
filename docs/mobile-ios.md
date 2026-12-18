# iPhone 客户端（v0.2.0）

## 功能与边界

原生 SwiftUI，要求 **iOS 17 或更高版本**。Mac 负责采集、分析和存储，iPhone 通过 `http://<Mac-IP>:8765` 读取画面和真实事件，不绕过 Mac 直接连接摄像头。

仓鼠场景保留三个核心标签，旧场景保留直播与动态：

- **直播**：原始 640×480 JPEG 画面、实测帧率、全屏观看、Mac 地址编辑和断线重连。仓鼠场景显示“仓鼠观察”，不再展示双鸟卡、统计或成就。
- **动态**：按时间查看真实事件，播放带现场声音的录像，并查看仓鼠的位置、动作、模型证据、不确定性和片段时长。仓鼠场景显示“仓鼠动态”和“观察详情”，不包含鸟类主体或食量字段。没有事件时显示空状态，不生成演示数据。
- **分析**：查看出现时间、活跃时段、区域与停留、可见路径、藏匿候选和活捉笼布置建议。明确区分真实观察与拍摄演示，不从单次记录推断常用路径或具体陷阱位置。

Mac App 保留 **录像、分析、提示音** 三个入口。原鸟笼和阳台的 Hub 数据格式及读取兼容保留，不在界面上叠加双鸟统计或成就页面。Mac 没有演示文件时直接从真实 SQLite 记录生成保守分析，旧鸟类事件不参与仓鼠聚合。

真实少于 3 次有效记录时只展示事实并提示继续观察；藏匿候选不是确定巢穴，活捉建议须现场复核，不保证抓捕成功。MiniCPM-V-4.7-35B-A3B 负责观察位置、动作与证据；MiniCPM5-15B-A2.5B 负责实际发生过的文字归纳，不虚构“MiniCPM5.5”或独立变焦模型。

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

快照只读查询 SQLite，不触发模型调用。旧 Hub 缺少 `cage_subjects`、`achievements`、`hamster_analysis` 等字段时 App 使用空默认值或空状态，旧场景录像继续可读。`hamster_analysis` 为 null、空对象、空数组或字段类型错误时，仅分析页进入空状态，不影响其余快照和录像。`recording_url` 只在数据库对应的真实 MP4 存在时返回；缺失时为 `null`，App 不创建播放器。

仓鼠场景的快照新增可选 `hamster_analysis`，字段为 `source/model/summary/data_note/total_appearances/last_seen_at/active_hours/zones/paths/recommendations/insufficient_data`。`active_hours` 包含本地 `hour/count`；`zones` 包含 `name/visits/seconds/role`；`paths` 包含 `zones/count/last_seen_at`；建议包含 `title/detail/zone`。少于 3 次真实有效记录时 `insufficient_data=true`，不输出具体活捉位置。

拍摄演示使用离线录像根目录下的 `analysis.json`，不是真实数据库记录。只有 `source="demo"` 且 `data_note` 含“演示”的合法 JSON 才能覆盖显示；非法文件回退真实聚合。真实分析始终标记 `source="real"`，不把演示 visits 混入数据库。MiniCPM5 仅生成归纳文字，结构化演示次数、时间与路径以演示文件为准。

同日演示可附 `demo_date`、`timezone` 和 `observations`。逐次记录包含起止时间、路径与各区域停留秒数，加载时校验都在同一天、时间不重叠、时长可归属，以及小时分布、区域次数、路径计数和最近出现时间与汇总一致；不一致时回退真实聚合。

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
  ios/Roost/Roost/HamsterAnalysis.swift \
  ios/Tests/Models/main.swift \
  -o .ios-build/models-check && .ios-build/models-check

# Mac 真实回退、演示来源验证与旧场景隔离
swiftc -parse-as-library \
  macos/Roost/Roost/Models.swift \
  macos/Roost/Roost/HamsterAnalysis.swift \
  macos/Roost/Roost/DataStore.swift \
  macos/Tests/HamsterAnalysis/main.swift \
  -o .ios-build/mac-hamster-analysis-check && .ios-build/mac-hamster-analysis-check

# iOS 通用模拟器构建，不改变签名配置
xcodebuild -project ios/Roost/Roost.xcodeproj \
  -scheme Roost -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build
```

iOS 工程使用同步文件组和生成式 Info.plist，不要另加实体 `Info.plist`。新增 Swift 文件由同步文件组自动纳入。

## 验收范围

- Python 覆盖仓鼠位置/动作解析、提醒去重、空证据、非法字段、原视频音轨、独立数据库、快照、Range 下载，以及真实/演示分析来源与样本不足边界。
- Swift 脚本覆盖 MJPEG、直播响应、仓鼠/旧场景模型、nil 录像链接、旧 Hub 缺少分析字段，以及演示字段解码。Mac 使用临时 SQLite 检查真实回退、非法演示回退与旧鸟类记录隔离。
- 模拟器用于检查仓鼠“直播、动态、分析”三个标签和对应录像回放；模拟器结果不等于实体 iPhone 验收，不能用浏览器预览代替原生功能检查。
- 演示视频只有视频流，时长 10.366667 秒；同步 MOSS WAV 时长 10.366688 秒。拍摄演示不写真实 visits，独立演示文件与真实数据库分开保存。
- 实体 iPhone 的当前版本安装、局域网连接和页面交互仍需在设备上验证。仓鼠现场机位的识别效果、实际提醒到达、实际活动路径和实体扬声器听感也不能用离线素材替代。
