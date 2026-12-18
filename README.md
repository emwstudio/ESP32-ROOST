# ESP32-ROOST

**Version 0.2.0 · MIT License**

用 ESP32、Mac 和 MiniCPM 系列模型搭建的本地观察系统。v0.2.0 聚焦仓鼠的 **直播、事件录像、出现提醒和活动分析**：仓鼠出现时，桌面小屏显示提醒，并用 MOSS 参考音色播报它在哪里、在做什么。

原鸟笼 `cage` 与阳台 `balcony` 场景及旧数据保留；简化后的客户端不再展示双鸟统计或成就页面。默认 Hub 场景仍是 `balcony`，仓鼠监测需显式设置 `ROOST_SCENE=hamster` 或 `--scene hamster`。

## 核心功能

- **实时监视**：摄像头通过局域网向 Mac 推送原始 640×480 JPEG 画面，Mac 转发到桌面小屏和 iPhone。
- **仓鼠出现提醒**：MiniCPM-V 返回可见位置和动作，首次确认每趟活动提醒一次，不逐帧重复播报。空证据、未确认出现或非法动作不会触发提醒。
- **活动分析**：按出现时间、活跃时段、可见区域和路径整理记录，标注藏匿候选，并提供谨慎的活捉笼布置建议。Mac 与 iPhone 共用同一份分析口径。
- **MOSS 提示音**：VoxCPM2 使用本地参考 WAV 及对应逐字稿合成提示音。参考音缺失或 API 失败会明确记录，不冒充 MOSS，也不影响事件录像；即使命中缓存也会先检查参考音。参考音合成默认总超时为 600 秒，需预留模型生成时间。
- **事件录像**：保存活动片段及现场声音，可在 Mac 或 iPhone 复核。测试视频不会写入正式观察数据。
- **Mac App**：保留 **录像、分析、提示音** 三个入口，支持回放、活动归纳、修改文案、生成试听、导出 WAV 和发送到小屏。
- **iPhone App**：原生 iOS 17+，仓鼠场景为 **直播、动态、分析** 三个标签；旧场景保留直播与动态。
- **摄像头 OTA**：支持通过本地网络更新摄像头固件，减少拆装次数。

提示只说模型实际看见的内容。位置未知时使用“视野内”；动作未知时明确“具体动作待确认”。不编品种、健康结论或摄入量。

真实记录少于 3 次时只显示已观察事实并提示继续观察，不判断常用路径、不标注藏匿候选，也不提供具体活捉位置。每次事件在同一区域最多计一次；多位置事件不虚构分区域停留时长。只有至少两个不同已知位置构成可见移动，且重复路径有证据时才给通道建议。藏匿候选不等于确定巢穴，建议须结合现场复核，不保证抓到。视频演示使用独立测试目录中的 `analysis.json`，必须明确标记“演示”，不写入真实 visits，也不用于真实抓捕决策。

## 系统组成

```text
ESP32 摄像头板
  │  视频 + 麦克风音频
  ▼
Mac Hub
  ├── 转发实时画面 ───────────────► ESP32 桌面监视屏
  ├── MiniCPM-V API ──────────────► 仓鼠出现、位置和动作分析
  ├── 本地聚合 + MiniCPM5 ───────► 区域、时段、可见路径与文字归纳
  ├── VoxCPM2 API ────────────────► MOSS 参考音色提示音
  ├── SQLite + 事件音视频 ────────► Mac App（录像 / 分析 / 提示音）
  └── 原始 JPEG MJPEG + JSON + MP4 ► iPhone App（直播 / 动态 / 分析）
```

### 硬件角色

- ESP32 摄像头板：采集画面和现场声音。
- ESP32 桌面监视屏：全屏显示实时画面，显示出现提醒并播放提示音。
- Mac：运行 Hub、模型客户端、数据存储和 Mac App。
- 仓鼠活动区域、稳定供电及可互通的局域网。

本文只描述硬件在系统中的角色，不限定品牌或产品型号。

## 模型调用方式

| 模型 | 用途 |
| --- | --- |
| MiniCPM-V-4.7-35B-A3B | 仓鼠出现、位置、动作及可见证据 |
| VoxCPM2 | 使用参考音频与逐字稿生成提示音 |
| MiniCPM5-15B-A2.5B | 演示活动的文字归纳及旧鸟笼/阳台场景的数据归纳 |

当前通过 **ModelBest API** 使用模型，Mac 负责采集协调、运动检测、存储和展示，**不是在本地加载这些大模型**。需要可用的 ModelBest 账号、网络和 API 额度。

模型可能误判或漏判；请结合原录像复核。位置、动作必须有可见依据，靠近食盆或水不等于正在进食或饮水。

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

### 2. 配置模型与 MOSS 参考音

```bash
export MODELBEST_API_KEY="你的 ModelBest API Key"
mkdir -p data/audio
cp /path/to/authorized-MOSS.wav data/audio/MOSS.wav
```

参考音请只使用自己录制或已获授权的 WAV。仓鼠场景使用 `hub/src/roost/service.py` 中的 `MOSS_REFERENCE_TEXT` 作为参考逐字稿；应与参考 WAV 的实际说话内容一致。

也可以在 macOS 钥匙串中创建名为 `roost.modelbest` 的通用密码项，客户端会自动读取。不要把 API Key、Wi-Fi 密码、参考音或真实观察数据提交到仓库。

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

### 4. 启动仓鼠 Hub

```bash
cd /path/to/ESP32-ROOST
export PYTHONPATH="$PWD/hub/src"
export MODELBEST_API_KEY="你的 ModelBest API Key"

python3 -m roost.service \
  --scene hamster \
  --display-ip <小屏的局域网 IP> \
  --camera-ip <摄像头的局域网 IP> \
  --record-dir data/live \
  --database data/roost.db
```

**仅在摄像头已经对准仓鼠活动区域后切换。** 当前提供的仓鼠 MP4 是离线测试素材，不代表已经具备现场仓鼠机位；不要用它替换正在运行的鸟笼服务。

登录后自动运行可参考 `launchd/com.roost.hub.plist`；复制到 `~/Library/LaunchAgents/` 前，先修改项目路径、设备 IP 和日志路径，并确认机位正确。旧鸟笼/阳台场景仍可通过 `--scene cage`、`--scene balcony` 使用。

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

“录像”读取真实事件；“分析”汇总出现时间、区域、可见路径和活捉建议；“提示音”使用 MOSS 参考音生成语音，可试听、导出或发送同一 WAV 到小屏。生成与试听不会写入仓鼠观察记录。

Mac 直接读取所选目录的 SQLite。若存在合法演示 `analysis.json`（`source="demo"` 且 `data_note` 含“演示”），显示独立演示分析；文件缺失、损坏或来源非法时回退真实仓鼠记录，不会用演示数字覆盖真实结果。没有有效仓鼠证据的旧鸟类数据不会生成仓鼠分析。真实结构化区域、时间和路径在本地聚合；MiniCPM5 文字归纳的模型标识只在实际调用过该模型时展示。

若数据目录不在默认位置，通过“选择数据目录”指向包含 `roost.db` 和 `live/` 的目录。小屏传输回执与实际听感分别验证。

## 用本地视频离线验证

离线入口不会绑定摄像头 UDP，也不会写正式 `data/roost.db`。输入 MP4/MOV 时只复制或转封装，不降低原内容画质；事件文件保留输入视频的原始音轨。

```bash
ffmpeg -i /path/to/jerry.mov -c copy .ios-build/hamster/jerry-test.mp4

PYTHONPATH=hub/src python3 -m roost.hamster \
  --video .ios-build/hamster/jerry-test.mp4 \
  --record-dir .ios-build/hamster-verified/live \
  --database .ios-build/hamster-verified/roost.db \
  --reference-audio "$PWD/data/audio/MOSS.wav" \
  --serve --port 8770
```

离线分析会保存原视频、`scene=hamster` 的真实模型结果，并通过同一提醒链路生成 MOSS 提示音。快照位于 `http://127.0.0.1:8770/api/v0.2/snapshot`，包含可见位置、动作和证据；录像接口支持 Range 下载。

数据库必须位于离线录像根目录内。入口会在创建服务前拒绝正式 `data/` 布局、目录外数据库和包含其他场景记录的数据库，拒绝时不创建目录或写入记录。没有有效仓鼠证据、位置/动作字段非法或分析失败的输入不会建立事件。

默认会尝试向 `192.168.2.34` 发送小屏语音；可用 `--display-ip` 修改，或用 `--no-alert` 只验证视频分析与存储。`--seconds 180` 可让快照服务在指定时间后退出。

## iPhone App

使用 Xcode 打开 `ios/Roost/Roost.xcodeproj`，选择 iPhone 模拟器或自己的 iPhone 运行。当前 Bundle ID 为 `com.emwstudio.roost`；实体设备安装所需的 Apple 签名由使用者在 Xcode 中配置。

首次使用时，在“直播 → 连接设置”中填写 Mac 的局域网地址，例如 `192.168.2.27:8765`。iPhone 与 Mac 需连接同一个可互通的 Wi-Fi。地址保存在当前 iPhone，之后可直接观看：

- **直播**：原始画质、实测帧率、全屏观看和断线重连。
- **动态**：仓鼠活动录像、现场声音、模型证据和不确定性。
- **分析**：真实或明确标记的演示来源、最近出现、活跃时段、区域停留、可见路径和活捉建议。样本不足只提示继续观察，不显示虚假规律。

快照每 15 秒刷新；直播持续连接，不等待模型分析。仓鼠场景的分析字段为 `hamster_analysis`，旧 Hub 缺少该字段时正常显示空状态。详细连接和接口见 [iPhone 客户端文档](docs/mobile-ios.md)。

## 数据与隐私

```text
data/
├── roost.db              # 真实事件、模型分析及旧场景数据
├── live/
│   ├── *.mp4             # 活动画面与现场声音
│   └── events.jsonl      # 原始运行事件
└── audio/                # MOSS 参考音、提示音缓存和自定义语音
```

- `data/` 用于本地运行数据，已在 `.gitignore` 中排除。
- 事件按 `scene` 隔离；简化界面不会把旧鸟笼数据或测试素材冒充现场仓鼠记录。
- 新事件录像不自动按期删除；沿用磁盘剩余空间不足时停止采集的保护。
- 图像、视频、文本和参考音频是否发送到模型服务，取决于所使用的 API 功能。
- 本地参考音及真实观察数据不随项目模板分发。

## 验证

```bash
PYTHONPATH=hub/src python3 -m unittest discover -s hub/tests -v

swiftc -parse-as-library \
  macos/Roost/Roost/Models.swift \
  macos/Roost/Roost/HamsterAnalysis.swift \
  macos/Roost/Roost/DataStore.swift \
  macos/Tests/HamsterAnalysis/main.swift \
  -o .ios-build/mac-hamster-analysis-check && .ios-build/mac-hamster-analysis-check

macos/Roost/build/Build/Products/Release/Roost.app/Contents/MacOS/Roost \
  --self-check data

sqlite3 -readonly data/roost.db "PRAGMA integrity_check;"
```

iPhone 模型与传输检查见 `docs/mobile-ios.md`。

## 当前限制

- 主视频链路目标为 24 FPS；桌面小屏实测帧率受解码能力和网络环境影响，不承诺固定帧率。
- 只保存事件片段，不提供全天候连续录像回放。离线素材保留的是整段输入视频。
- 小屏扬声器用于提示音，不等于实时播放摄像头环境声。
- 位置、动作和事件可能存在误判或漏判，不提供健康诊断。
- 模型 API 延迟、Wi-Fi 和设备供电异常会影响分析与提醒。
- 摄像头 OTA 更新前应保证供电和网络稳定，避免中断烧录。
- iPhone 客户端仅面向可信局域网，不承诺公网直播、远程推送或云同步；直播为画面，现场声音保留在事件录像中。
- 现场仓鼠识别和实体小屏听感须在机位、设备就位后实际验证，不能用离线素材代替。

## 项目结构

```text
ESP32-ROOST/
├── firmware/
│   ├── camera/            # 摄像头固件
│   └── display/           # 桌面监视屏固件
├── hub/
│   ├── src/roost/         # Python Hub、仓鼠观察、模型客户端与存储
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
