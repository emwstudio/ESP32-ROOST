# iPhone 客户端（v0.2.0）

## 功能与边界

原生 SwiftUI，要求 **iOS 17 或更高版本**。Mac 仍是采集、分析和存储中枢，iPhone 通过 `http://<Mac-IP>:8765` 获取实时画面和真实数据，不绕过 Mac 直接连接摄像头。

- **直播**：原始 JPEG 画面、实测帧率、全屏观看、Mac 地址编辑和断线重连。全屏在当前模拟器系统上已验证持续推进；其他系统版本与实体设备未单独验收。
- **录像**：真实到访的缩略图、带现场音轨的播放/暂停、播完重播、鸟种候选、拉丁名、时间、行为、模型证据和不确定性。
- **分析**：到访次数、候选鸟种、累计停留、鸟种与行为分布、每日归纳。
- **图鉴**：从真实到访详情手动打卡，点亮对应候选鸟种。同一鸟种重复点击不增加数量，重启 App 后恢复。

“待复核”不等于已确认鸟种；打卡只是当前 iPhone 上的用户收集状态，使用 `UserDefaults` 保存，不云同步，也不会修改模型分析。没有真实到访时保持空状态，不生成演示到访或统计。

## 连接 Mac

1. 启动 0.2.0 或兼容版本的 Hub，确保手机与 Mac 在同一个可互通的 Wi-Fi 下。
2. 用 Xcode 打开 `ios/Roost/Roost.xcodeproj`，选择模拟器或自己的 iPhone 运行。实体设备的签名由使用者在 Xcode 中配置。当前 Bundle ID 为 `com.emwstudio.roost`；最初生成的 `com.roost.ios` 在本机签名时无法注册，已改为项目自己的标识。
3. 打开“直播 → 连接设置”，输入 `Mac-IP:8765`，例如 `192.168.2.27:8765`。省略端口时使用 8765，也可填写完整的 `http://` 地址。
4. 点击“保存并连接”。地址持久化保存，错误地址会提示，连接失败可以重试。

局域网描述仅用于系统本地网络权限，App 不包含模型 API Key。未全局放开 App Transport Security；本次使用数字 IP 的本地 HTTP 连接，不申请公网 HTTP 访问。

### 网络安全边界

Hub 默认在 `0.0.0.0:8765` 提供无认证的只读 HTTP 接口，实际保护依赖可信局域网、路由器隔离和 Mac 防火墙。**不要把端口映射到公网，也不要在不可信网络中开放。** 当前版本不承诺公网访问、账号、远程推送或云同步。可通过 `ROOST_MOBILE_PORT` 修改端口。

### 接口

| 路径 | 用途 |
| --- | --- |
| `GET /api/v0.2/health` | Hub 版本、最新帧序号、帧龄和关闭状态 |
| `GET /api/v0.2/snapshot` | 真实到访、模型证据、每日归纳与统计 |
| `GET /api/v0.2/recordings/<visit-id>.mp4` | 按数据库 ID 读取录像；支持 HEAD 和单段 `Range: bytes=...` |
| `GET /api/v0.2/live.mjpeg` | Mac 中继的原始 JPEG MJPEG 帧流 |

快照只读查询 SQLite，不触发模型调用。录像路径限制在配置的录像目录内，非法 ID、路径穿越或缺失文件返回 404。直播不重新编码、不降低摄像头分辨率，也不传输摄像头环境声；现场声音保留在事件录像中。

URLSession 会先返回 MJPEG 总响应，再逐个返回 `image/jpeg` 部件。App 的 `LiveStreamResponse` 接受两种合法响应，`LiveFrameAssembler` 兼容部件化 JPEG 和带 `Content-Length` 的原始 multipart 数据；半包等待补齐，截断数据不会交给 `UIImage`。

## 贴纸与许可

使用 [huashu-bird-sticker](https://github.com/alchaincyf/huashu-bird-sticker)，固定 data 2.3.15 / commit `c47e1d03c0255a28884cbb7bc01b57c8702465d9`。

- 插画：**CC BY 4.0**，署名“花叔（Huashu）/ huashu-bird-sticker”。
- 项目汇编数据：MIT；第三方鸟名与资料遵循各自许可。
- 珠颈斑鸠和麻雀贴纸随包提供，只做 WebP 到 PNG 的格式转换，未缩放或修改画面；其他鸟种按固定版本在线加载，使用系统缓存，不承诺离线可用。
- 插画主要由 AI 生成，可能有误，仅用于收藏，不作为识别证据。

完整来源和许可证位于 `ios/Roost/Roost/BirdStickers/ATTRIBUTION.md`、`UPSTREAM-LICENSE.md`、`LICENSES/`、`NOTICE.md` 和 `DATA-SOURCES.md`。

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

# 打卡幂等与恢复
swiftc -parse-as-library \
  ios/Roost/Roost/CollectionStore.swift \
  ios/Tests/Collection/main.swift \
  -o .ios-build/collection-check && .ios-build/collection-check

# 真实索引匹配
swiftc -parse-as-library \
  ios/Roost/Roost/SpeciesCatalog.swift \
  ios/Tests/Catalog/main.swift \
  -o .ios-build/catalog-check && \
  .ios-build/catalog-check ios/Roost/Roost/BirdStickers/stickers.json

# iOS 通用模拟器构建，不改变签名配置
xcodebuild -project ios/Roost/Roost.xcodeproj \
  -scheme Roost -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build
```

iOS 工程使用同步文件组和生成式 Info.plist，不要另加实体 `Info.plist`。贴纸和许可证随 App 打包。

## 本次验收范围

在任务拥有的 iPhone 模拟器上，使用真实数据库的只读快照和两条真实到访录像：

- 验证 MP4 完整下载、字节范围响应和原始 JPEG 帧；浏览器可见直播、两条录像详情、真实统计和日报。
- 实际播放短录像，确认画面推进、播放/暂停及结束后可重播。
- 从真实到访打卡，图鉴点亮 1 种珠颈斑鸠；重复操作不增加计数，重新启动 App 后仍保持。
- 验证连接设置、完整软键盘、地址保存与恢复。浏览器点击用于页面操作；原生输入用于完成地址替换，二者分别记录，不把输入工具的“已模拟”回执当作功能通过。
- 使用不含记录的数据库副本检查空录像与零统计；使用不可连接地址检查错误、重试及旧快照清除。正式数据库和正式 Hub 未用于写入测试记录。

**直播验收帧来自真实到访录像抽取的 JPEG 序列，不是摄像头当前画面的硬件验收。** 本次没有实体 iPhone、签名安装、真实 Wi-Fi 权限弹窗、实体音量或摄像头到 iPhone 的完整链路验收；不能据此承诺真机帧率、延迟、听感或公网行为。上述剩余项目需要在设备上继续验证。
