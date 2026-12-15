# ESP32-ROOST

**Version 0.2.0 · MIT License**

用 ESP32 和 MiniCPM 系列模型搭建的本地鸟类观察系统。当前 v0.2.0 支持两种场景：

- **鸟笼监测**：观察小白、小黑两只宠物鸟，分别记录饮水和吃小米的事件，保存带现场声音的复核录像；iPhone 查看直播、行为动态、统计与成长成就。
- **阳台观察**：保留原有的野鸟到访、候选鸟种、行为分析和每日归纳能力。

默认仍是 `balcony`，鸟笼部署需显式设置 `ROOST_SCENE=cage` 或 `--scene cage`。旧真实数据不会因场景切换而删除。

## 项目特点

- **实时监视**：摄像头通过局域网向 Mac 推送原始 640×480 JPEG 画面，Mac 转发到桌面小屏和 iPhone。
- **双鸟身份**：白色个体叫小白，黑色个体叫小黑。名字是稳定身份，不是品种；品种单独保留候选、置信度与证据。
- **事件录像**：鸟笼仅保存有明确饮水或啄食证据的活动片段，不连续写入全天候录像。身份不确定时可以保存复核录像，但不归入小白或小黑。
- **画面与声音一起保存**：事件录像包含摄像头采集的现场声音，支持播放、暂停和音量调整。
- **保守计数**：一趟活动中，每只鸟的每种行为至多计一次；重复模型分段不会反复增加次数。鸟笼长活动最多按 60 秒分段收尾，避免录像无限等待。次数是可见行为的保守下限，不是每一口水或每一粒小米。
- **成长成就**：小白、小黑分别按饮水、进食的累计真实事件数，在 **1、10、50、100、500 次** 解锁成就。没有手动打卡或模拟进度。
- **统计与归纳**：MiniCPM5 汇总真实个体事件、行为规律和每日观察记录。
- **语音提示**：VoxCPM2 生成提示音并发送到小屏扬声器；普通在场不反复播报，有效饮水或进食事件才提醒。
- **Mac App**：查阅真实录像、行为证据、候选鸟种、统计和每日归纳，选择本地数据目录。
- **iPhone App**：原生 iOS 17+，包含直播、动态、分析、成就四页。
- **语音实验室**：支持默认音色、文字设计音色和 WAV 参考音色复刻，可自定义文案、试听、导出和发送到小屏。
- **摄像头 OTA**：支持通过本地网络更新摄像头固件，减少拆装次数。

## 系统组成

```text
ESP32 摄像头板
  │  视频 + 麦克风音频
  ▼
Mac Hub
  ├── 转发实时画面 ───────────────► ESP32 桌面监视屏
  ├── MiniCPM-V API ──────────────► 双鸟身份、品种候选与行为分析
  ├── MiniCPM5 API ───────────────► 真实行为统计与每日归纳
  ├── VoxCPM2 API ────────────────► 小屏语音提示
  ├── SQLite + 事件音视频 ────────► Mac App
  └── 原始 JPEG MJPEG + JSON + MP4 ► iPhone App（直播 / 动态 / 分析 / 成就）
```

### 硬件角色

- ESP32 摄像头板：采集笼内或阳台画面和现场声音。
- ESP32 桌面监视屏：全屏显示实时画面，并通过扬声器播放提示音。
- Mac：运行 Hub、模型客户端、数据存储和 Mac App。
- 鸟笼或喂鸟器、水碗、小米或谷物、稳定供电及局域网。

本文只描述硬件在系统中的角色，不限定品牌或产品型号。

## 模型调用方式

当前版本通过 **ModelBest API** 使用以下模型：

| 模型 | 用途 |
| --- | --- |
| MiniCPM-V-4.7-35B-A3B | 双鸟可见状态、候选品种、饮水/进食证据与不确定性分析 |
| MiniCPM5-15B-A2.5B | 真实事件汇总、行为统计和每日归纳 |
| VoxCPM2 | 自定义提示音、音色设计和参考音色复刻 |

Mac 负责采集协调、运动检测、数据存储和展示，**不是在本地加载这些大模型**。使用模型功能需要可用的 ModelBest 账号、网络和 API 额度。

品种与行为属于模型判断，不等于人工鉴定。饮水必须有喙接触水或明确吞咽的证据；进食必须有啄食或明确吞咽的证据。靠近碗、张嘴或食物变化不能单独计数。系统不通过视觉换算摄入量，也不提供疾病诊断；未看清不等于鸟不在或身体异常。

## 环境要求

- macOS 14 或更高版本
- iOS 17 或更高版本（使用 iPhone 客户端时）
- Python 3.9 或更高版本
- Xcode（用于构建 Mac/iPhone App）
- FFmpeg 与 ffprobe
- ESP-IDF 5.5.x（当前验证环境为 5.5.5）
- 局域网内可互通的摄像头、小屏、Mac 和 iPhone

Python Hub 只使用标准库，无需额外安装 Python 依赖。

## 快速开始

### 1. 获取代码

```bash
git clone https://github.com/emwstudio/ESP32-ROOST.git
cd ESP32-ROOST
```

### 2. 配置模型凭据

```bash
export MODELBEST_API_KEY="你的 ModelBest API Key"
```

也可以在 macOS 钥匙串中创建名为 `roost.modelbest` 的通用密码项，客户端会自动读取。不要把 API Key、Wi-Fi 密码或真实观察数据提交到仓库。

### 3. 构建并烧录固件

摄像头固件需要相应的驱动组件。请先按照 `firmware/camera/CMakeLists.txt` 和 `firmware/display/CMakeLists.txt` 检查组件路径；本地 `third_party/` 中的驱动内容不作为通用依赖自动下载。

通过 `menuconfig` 配置 `ROOST_WIFI_SSID`、`ROOST_WIFI_PASSWORD`、`ROOST_HUB_IP`，然后构建和烧录：

```bash
idf.py -C firmware/camera build
idf.py -C firmware/camera -p /dev/cu.usbmodemXXXX flash

idf.py -C firmware/display build
idf.py -C firmware/display -p /dev/cu.usbmodemYYYY flash
```

请将串口替换为电脑实际识别的设备。摄像头 OTA 的使用方式见 `docs/superpowers/specs/2026-12-11-camera-ota-design.md`。

### 4. 启动鸟笼 Hub

```bash
cd /path/to/ESP32-ROOST
export PYTHONPATH="$PWD/hub/src"
export MODELBEST_API_KEY="你的 ModelBest API Key"

python3 -m roost.service \
  --scene cage \
  --display-ip <小屏的局域网 IP> \
  --camera-ip <摄像头的局域网 IP> \
  --record-dir data/live \
  --database data/roost.db
```

继续使用阳台模式时省略 `--scene cage`。登录后自动运行可参考 `launchd/com.roost.hub.plist`；复制到 `~/Library/LaunchAgents/` 前，先修改项目路径、设备 IP 和日志路径。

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

使用 Xcode 打开 `ios/Roost/Roost.xcodeproj`，选择 iPhone 模拟器或自己的 iPhone 运行。当前 Bundle ID 为 `com.emwstudio.roost`；实体设备安装所需的 Apple 签名由使用者在 Xcode 中配置。

首次使用时，在“直播 → 连接设置”中填写 Mac 的局域网地址，例如 `192.168.2.27:8765`。iPhone 与 Mac 需连接同一个可互通的 Wi-Fi。地址保存在当前 iPhone，之后可直接观看：

- **直播**：原始画质画面、实测帧率、全屏观看、两只鸟状态卡、今日饮水和进食次数、最近可见时间。
- **动态**：饮水/进食录像、现场声音、个体身份、模型证据和不确定性。
- **分析**：今日事件、两只鸟的统计、按小时规律和 MiniCPM5 日报。
- **成就**：每只鸟各自的饮水和进食成长线、真实次数、下一级差距及解锁时间。

快照每 15 秒刷新；直播持续连接，不等待模型分析。详细连接和接口见 [iPhone 客户端文档](docs/mobile-ios.md)。

## 数据与隐私

```text
data/
├── roost.db              # 旧到访、个体行为、成就、模型分析和每日归纳
├── live/
│   ├── *.mp4             # 饮水/进食或阳台到访画面与现场声音
│   └── events.jsonl      # 原始运行事件
└── audio/                # 参考音与自定义语音
```

- `data/` 用于本地运行数据，已在 `.gitignore` 中排除。
- 新鸟笼录像不自动按期删除；沿用磁盘剩余空间不足时停止采集的保护。
- 图像、视频、文本和参考音频是否发送到模型服务，取决于所使用的 API 功能。
- 参考音色复刻请只使用自己录制或已获授权的音频。
- 本地参考音及真实观察数据不随项目模板分发。

## 验证

```bash
PYTHONPATH=hub/src python3 -m unittest discover -s hub/tests -v

macos/Roost/build/Build/Products/Release/Roost.app/Contents/MacOS/Roost \
  --self-check data

sqlite3 -readonly data/roost.db "PRAGMA integrity_check;"
```

iPhone 模型与传输检查见 `docs/mobile-ios.md`。

## 当前限制

- 主视频链路目标为 24 FPS；桌面小屏实测帧率受解码能力和网络环境影响，不承诺固定帧率。
- 只保存事件片段，不提供全天候连续录像回放。
- 小屏扬声器用于提示音，不等于实时播放摄像头环境声。
- 品种、行为、身份和事件次数可能存在误判或漏判，请结合原录像复核。
- 同一趟活动里反复发生的同一行为只计一次，次数是保守下限。
- Wi-Fi、模型 API 和设备供电异常会影响分析与提醒。
- 摄像头 OTA 更新前应保证供电和网络稳定，避免中断烧录。
- iPhone 客户端仅面向可信局域网，不承诺公网直播、远程推送或云同步；直播为画面，现场声音保留在事件录像中。
- 部署后开始的 24 小时观察需要实际积累，不能把空数据或测试数据当成监测结果。

## 项目结构

```text
ESP32-ROOST/
├── firmware/
│   ├── camera/            # 摄像头固件
│   └── display/           # 桌面监视屏固件
├── hub/
│   ├── src/roost/         # Python Hub、模型客户端、个体事件与存储
│   └── tests/             # Python 回归测试
├── macos/Roost/           # SwiftUI Mac App
├── ios/Roost/             # SwiftUI iPhone App
├── ios/Tests/             # iPhone 逻辑与流解析检查
├── launchd/               # 可选的自动启动配置
├── docs/                  # 设计、实施和验收记录
└── data/                  # 本地运行数据，不纳入版本控制
```

## 版本与开源协议

当前版本：**0.2.0**。

本项目原创代码遵循 **MIT License**，完整条款见 [LICENSE](LICENSE)。第三方驱动与组件遵循各自目录中的许可证声明。

欢迎提交 Issue 和 Pull Request。涉及采集、存储或模型行为的修改，请同时提供相应的回归测试与真实场景验证结果。
