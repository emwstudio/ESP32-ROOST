# ESP32-ROOST

**Version 0.2.0 · MIT License**

用 ESP32 和 MiniCPM 系列模型搭建的阳台喂鸟观察系统：摄像头持续监看，小鸟到访时保存画面与现场声音，桌面小屏实时显示并播报提醒，Mac App 负责录像查阅、行为分析和每日归纳，iPhone App 支持直播、录像、报告与鸟类贴纸打卡。

## 项目特点

- **实时监视**：摄像头通过局域网向 Mac 推送画面，Mac 转发到桌面小屏。
- **事件录像**：只保留检测到活动、经过模型分析的到访片段，不连续写入全天候录像。
- **画面与声音一起保存**：事件录像包含摄像头采集的现场声音，支持播放、暂停和音量调整。
- **鸟种与行为分析**：使用 MiniCPM-V 判断鸟类是否出现、候选鸟种、停留和进食等行为；不确定的内容标记为“待复核”。
- **统计与归纳**：使用 MiniCPM5 汇总到访频次、鸟种分布、行为统计和每日观察记录。
- **语音提示**：使用 VoxCPM2 生成提示音并发送到小屏扬声器。
- **Mac App**：查看真实录像、行为证据、候选鸟种、统计和每日归纳，并选择本地数据目录。
- **iPhone App**：原生 iOS 17+，通过同一局域网内的 Mac 观看原始画质直播、回放到访录像、查看分析报告，并从真实到访打卡解锁鸟类贴纸。
- **语音实验室**：支持默认音色、文字设计音色和 WAV 参考音色复刻，可自定义文案、试听、导出和发送到小屏。
- **摄像头 OTA**：支持通过本地网络更新摄像头固件，减少拆装次数。

## 系统组成

```text
ESP32 摄像头板
  │  视频 + 麦克风音频
  ▼
Mac Hub
  ├── 转发实时画面 ───────────────► ESP32 桌面监视屏
  ├── MiniCPM-V API ──────────────► 鸟种与行为分析
  ├── MiniCPM5 API ───────────────► 数据统计与每日归纳
  ├── VoxCPM2 API ────────────────► 小屏语音提示
  ├── SQLite + 事件音视频 ────────► Mac App
  └── 原始 JPEG MJPEG + JSON + MP4 ► iPhone App（直播 / 录像 / 分析 / 图鉴）
```

### 硬件角色

- ESP32 摄像头板：安装在食物斜上方，采集画面和现场声音。
- ESP32 桌面监视屏：全屏显示实时画面，并通过扬声器播放提示音。
- Mac：运行 Hub、模型客户端、数据存储和 Mac App。
- 喂鸟器、谷物、稳定供电及局域网。

本文只描述硬件在系统中的角色，不限定品牌或产品型号。

## 模型调用方式

当前版本通过 **ModelBest API** 使用以下模型：

| 模型 | 用途 |
| --- | --- |
| MiniCPM-V-4.7-35B-A3B | 到访确认、候选鸟种、行为与不确定性分析 |
| MiniCPM5-15B-A2.5B | 鸟种分布、行为统计和每日归纳 |
| VoxCPM2 | 自定义提示音、音色设计和参考音色复刻 |

Mac 负责采集协调、运动检测、数据存储和展示，**不是在本地加载这些大模型**。使用模型功能需要可用的 ModelBest 账号、网络和 API 额度。

鸟种与行为属于模型判断，不等于人工鉴定。食量不能只凭画面可靠换算成克数；需要准确食量时，应增加称重硬件。

## 环境要求

- macOS 14 或更高版本
- iOS 17 或更高版本（使用 iPhone 客户端时）
- Python 3.9 或更高版本
- Xcode（用于构建 Mac App）
- FFmpeg 与 ffprobe
- ESP-IDF 5.5.x（当前验证环境为 5.5.5）
- 局域网内可互通的摄像头、小屏和 Mac

Python Hub 只使用标准库，无需额外安装 Python 依赖。

## 快速开始

### 1. 获取代码

```bash
git clone https://github.com/emwstudio/ESP32-ROOST.git
cd ESP32-ROOST
```

### 2. 配置模型凭据

可以通过环境变量提供 API Key：

```bash
export MODELBEST_API_KEY="你的 ModelBest API Key"
```

也可以在 macOS 钥匙串中创建名为 `roost.modelbest` 的通用密码项，客户端会自动读取。

不要把 API Key、Wi-Fi 密码或真实观察数据提交到仓库。

### 3. 构建并烧录固件

摄像头固件需要相应的驱动组件。请先按照 `firmware/camera/CMakeLists.txt` 和 `firmware/display/CMakeLists.txt` 检查组件路径；本地 `third_party/` 中的驱动内容不作为通用依赖自动下载。

通过 `menuconfig` 配置 Wi-Fi 和 Hub 地址：

- `ROOST_WIFI_SSID`
- `ROOST_WIFI_PASSWORD`
- `ROOST_HUB_IP`

然后分别构建、烧录摄像头和小屏：

```bash
idf.py -C firmware/camera build
idf.py -C firmware/camera -p /dev/cu.usbmodemXXXX flash

idf.py -C firmware/display build
idf.py -C firmware/display -p /dev/cu.usbmodemYYYY flash
```

请将串口替换为电脑实际识别的设备。摄像头 OTA 的使用方式见 `docs/superpowers/specs/2026-12-11-camera-ota-design.md`。

### 4. 启动 Hub

```bash
cd /path/to/ESP32-ROOST
export PYTHONPATH="$PWD/hub/src"
export MODELBEST_API_KEY="你的 ModelBest API Key"

python3 -m roost.service \
  --display-ip <小屏的局域网 IP> \
  --camera-ip <摄像头的局域网 IP> \
  --record-dir data/live \
  --database data/roost.db
```

需要登录后自动运行时，可参考 `launchd/com.roost.hub.plist`。复制到 `~/Library/LaunchAgents/` 前，先修改其中的项目路径、设备 IP 和日志路径。

检查 Hub：

```bash
launchctl print gui/$(id -u)/com.roost.hub
```

### 5. 启动 Mac App

```bash
xcodebuild \
  -project macos/Roost/Roost.xcodeproj \
  -scheme Roost \
  -configuration Release \
  -derivedDataPath macos/Roost/build \
  build

open macos/Roost/build/Build/Products/Release/Roost.app
```

App 只读取真实数据。若数据目录不在默认位置，请通过“选择数据目录”指向包含 `roost.db` 和 `live/` 的目录。

## iPhone App

使用 Xcode 打开 `ios/Roost/Roost.xcodeproj`，选择 iPhone 模拟器或自己的 iPhone 运行。实体设备安装所需的 Apple 签名由使用者在 Xcode 中配置。

首次使用时，在“直播 → 连接设置”中填写 Mac 的局域网地址，例如 `192.168.2.27:8765`。iPhone 与 Mac 需连接同一个可互通的 Wi-Fi，Hub 需为 0.2.0 或兼容版本。地址保存在当前 iPhone，之后可直接观看：

- **直播**：Mac 中继的原始 JPEG 画面、实测帧率、全屏观看和断线重连。
- **录像**：真实到访片段、现场声音、播放与重播、鸟种候选和模型证据。
- **分析**：真实到访次数、候选鸟种、累计停留、分布与每日归纳。
- **图鉴**：从真实到访详情打卡解锁贴纸；同一鸟种不重复计数，重启后保留。打卡只保存在本机，不代表模型已确认鸟种，也不进行云同步。

详细连接、接口、素材许可和验收范围见 [iPhone 客户端文档](docs/mobile-ios.md)。

## Mac App 页面

- **录像**：选择、播放和暂停真实到访片段，调整进度和现场音量。
- **行为**：查看候选鸟种、行为、到达与离开时间、模型证据及不确定性。
- **总结**：查看到访统计、鸟种与行为分布、每日归纳。
- **语音实验室**：调试文案和音色，生成、试听、导出 WAV 或发送到小屏。

“待复核·某鸟种”表示模型给出了候选，但证据不足；它不会计入已确认鸟种。没有真实到访时，App 保持空状态，不生成虚构记录。

## 数据与隐私

默认数据布局：

```text
data/
├── roost.db              # SQLite 到访、模型分析和每日归纳
├── live/
│   ├── *.mp4             # 到访画面与现场声音
│   └── events.jsonl      # 原始运行事件
└── audio/                # 参考音与自定义语音
```

- `data/` 用于本地运行数据，已在 `.gitignore` 中排除。
- 图像、视频、文本和参考音频是否发送到模型服务，取决于所使用的 API 功能。
- 参考音色复刻请只使用自己录制或已获授权的音频。
- 本地参考音及真实观察数据不随项目模板分发。

## 验证

运行 Python 回归：

```bash
PYTHONPATH=hub/src python3 -m unittest discover -s hub/tests -v
```

运行真实数据自检：

```bash
macos/Roost/build/Build/Products/Release/Roost.app/Contents/MacOS/Roost \
  --self-check data
```

检查数据库：

```bash
sqlite3 -readonly data/roost.db "PRAGMA integrity_check;"
```

## 当前限制

- 主视频链路目标为 24 FPS；小屏在室外实测通常约为 20 FPS，受解码能力和网络环境影响，不承诺固定 24 FPS。
- 只保存事件片段，不提供全天候连续录像回放。
- 小屏扬声器用于提示音，不等于实时播放摄像头环境声。
- 鸟种、数量和食量可能存在误判，请结合原录像复核。
- Wi-Fi、模型 API 和设备供电异常会影响分析与提醒。
- 摄像头 OTA 更新前应保证供电和网络稳定，避免中断烧录。
- iPhone 客户端仅面向可信局域网，不承诺公网直播、远程推送或云同步；直播为画面，现场声音保留在事件录像中。

## 项目结构

```text
ESP32-ROOST/
├── firmware/
│   ├── camera/            # 摄像头固件
│   └── display/           # 桌面监视屏固件
├── hub/
│   ├── src/roost/         # Python Hub、模型客户端与存储
│   └── tests/             # Python 回归测试
├── macos/Roost/           # SwiftUI Mac App
├── ios/Roost/             # SwiftUI iPhone App 与贴纸素材
├── ios/Tests/             # iPhone 逻辑与流解析检查
├── launchd/               # 可选的自动启动配置
├── docs/                  # 设计、实施和验收记录
└── data/                  # 本地运行数据，不纳入版本控制
```

## 版本与开源协议

当前版本：**0.2.0**。

本项目原创代码遵循 **MIT License**，完整条款见 [LICENSE](LICENSE)。第三方驱动与组件遵循各自目录中的许可证声明。iPhone 鸟类贴纸来自花叔的 `huashu-bird-sticker`，插画采用 CC BY 4.0、项目汇编数据采用 MIT；来源、固定版本和完整声明见 [贴纸许可](ios/Roost/Roost/BirdStickers/ATTRIBUTION.md)。贴纸是收藏插画，不作为识别证据。

欢迎提交 Issue 和 Pull Request。涉及采集、存储或模型行为的修改，请同时提供相应的回归测试与真实场景验证结果。
