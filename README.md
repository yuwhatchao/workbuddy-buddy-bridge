# workbuddy-buddy-bridge

让 [anthropics/claude-desktop-buddy](https://github.com/anthropics/claude-desktop-buddy) 的 ESP32 桌面宠物能被 **WorkBuddy** 驱动。

原项目的桌宠靠 Claude 桌面 App 内置的 BLE 桥接器（开发者模式 → Hardware Buddy）推送会话状态；WorkBuddy 没有这套内置桥接，设备只会显示 `No Claude connected`。本仓库在**不改固件**的前提下，补上桌面侧缺失的那一半——一个双通道桥接层，让 WorkBuddy 通过 MCP 工具直接驱动这只桌宠。

<p align="center">
  <img src="docs/device.jpg" alt="M5StickC Plus running the buddy firmware" width="500">
</p>

## ⚡ 一键配置（Windows，推荐）

不想碰命令行？直接下载/双击 **`workbuddy/dist/WorkBuddyBuddyBridge.exe`**：

1. 双击打开，弹出配置窗口。
2. 点「**一键配置**」——自动把 WorkBuddy 的 `mcp.json` 指向这个 exe 自身，并保留你已有的其他 MCP server。
3. 到 WorkBuddy 的连接器管理页对新出现的 `buddy-bridge` 点一次 **Trust**。

exe 内已打包全部依赖（Python、串口/BLE、MCP SDK），**电脑上无需安装 Python**。它同时是 MCP server：WorkBuddy 调用工具时会自动以 `--mcp` 模式拉起。也可用命令行 `WorkBuddyBuddyBridge.exe --configure` / `--selftest` / `--daemon`。想自己重新构建见 `workbuddy/build.bat`。

## 工作原理

```
WorkBuddy agent
      │  MCP tools (stdio)
      ▼
workbuddy/buddy_bridge/mcp_server.py ──► BuddyBridge ──► AutoTransport
                                             │              │
                                       10 秒心跳        BLE 优先 / 串口回退
                                             │              │
                                             └──────► M5StickCPlus
                                                        │
                                                        └─ 设备反向消息 (A/B 按钮决定、ack)
                                                               │
                                                               ▼
                                                       buddy_read() / messages.jsonl
```

状态快照示例：

```json
{"total":1,"running":1,"waiting":0,"msg":"reading file...","entries":["11:49 reading src/main.cpp"],"tokens":184502,"tokens_today":31200}
```

设备据此切换形态：`running>0` → busy，`waiting>0` → attention（LED 闪），全 0 → sleep。30 秒收不到任何数据就判定链路断开。

## 安装桥接层

```bash
python -m pip install -r workbuddy/requirements.txt
```

依赖：`pyserial`、`bleak`（Windows 上自动带 WinRT 后端）、`mcp` SDK（兼容 1.x / 2.x）。

## 方式 A：MCP server（推荐）

配置到 `~/.workbuddy/mcp.json`：

```json
{
  "mcpServers": {
    "buddy-bridge": {
      "command": "C:/Users/YuJunchao/.workbuddy/binaries/python/versions/3.13.12/python.exe",
      "args": ["<本仓库路径>/workbuddy/buddy_bridge/mcp_server.py"]
    }
  }
}
```

写入后不会自动生效：需要在连接器管理页右上角对新的 server 点 **Trust** 启用。之后即可直接调用这些工具：

| 工具 | 作用 |
| --- | --- |
| `buddy_status` | 推送会话快照（total/running/waiting/msg/entries/tokens） |
| `buddy_message` | 只更新屏幕状态行和最近记录 |
| `buddy_permission` | 在设备上弹出审批面板（id/tool/hint） |
| `buddy_clear_permission` | 清除审批面板 |
| `buddy_event` | 发送一次性 turn 事件（>4KB 会被固件丢弃） |
| `buddy_command` | 原始命令：owner / name / unpair / status / 文件夹推送 |
| `buddy_time` | 同步设备 RTC |
| `buddy_read` | 读取设备发来的消息（按钮决定、ack） |
| `buddy_info` | 查看通道、心跳、计数、最后错误 |
| `buddy_connect` | 强制切换通道或指定 COM 口 / BLE 地址 |

典型用法：`buddy_status(running=1, msg="编译中...")` 让桌宠切到 busy；`buddy_permission(...)` 让它进入 attention 并弹审批面板，按 A/B 后用 `buddy_read()` 取回决定。

## 方式 B：独立守护进程

不依赖 MCP，后台盯着一个状态文件，变化即推送，同时维持心跳：

```bash
python -m buddy_bridge.daemon \
  --state  C:/path/state.json \
  --messages C:/path/messages.jsonl \
  --prefer ble
```

- `--state`：JSON 快照文件，格式见 `workbuddy/state.json`。改文件内容即触发推送。
- `--messages`：设备反向消息以 JSON Lines 追加到这里。
- `--prefer ble|serial`：首选通道，断开自动切到另一条。
- `--port COM3` / `--address AA:BB:CC:DD:EE:FF`：跳过自动发现，直连。
- `--once`：推一次就退出，适合脚本调用。`-v`：详细日志（输出到 stderr）。

在 `workbuddy/` 目录下运行时可直接 `python -m buddy_bridge.daemon`。

## 连接与配对

**BLE**：固件广播名以 `Claude` 开头（如 `Claude-3A2F`），要求 LE Secure Connections 配对。首次连接时 Windows 会弹蓝牙配对框，输入**设备屏幕上显示的 6 位数字**。配对信息保存在系统里，之后自动重连。BLE 不可用自动回退串口。

**串口**：插上 USB，装好 CP210x/CH340 驱动，115200 8N1。桥接自动挑一个串口；多个设备时用 `--port COM3` 指定。串口通道无需配对。

设备 Info → BLUETOOTH 页可看 `linked` / `discover` / `off` 和最近消息时间，方便确认链路状态。

## 协议速查

完整规范见 **[REFERENCE.md](REFERENCE.md)**。要点：

- Nordic UART Service：`6e400001…` / RX `6e400002…`（写）/ TX `6e400003…`（通知）。
- 所有数据为 UTF-8 JSON，一行一个对象，以 `\n` 结束。
- 输入快照字段：`total`、`running`、`waiting`、`msg`、`entries[]`、`tokens`、`tokens_today`、`prompt{id,tool,hint}`、`completed`、`time:[epoch,tz]`。
- 设备反向：`{"cmd":"permission","id":"...","decision":"once"|"deny"}`，以及对命令的 `{"ack":"...","ok":true,...}`。
- 固件缓冲有限：`msg` 23 字节、`entries` 每条 91 字节 × 8 条；桥接自动按 UTF-8 字符边界截断，中文不会乱码。

## 已知限制

- **设备按钮不能真正批准 WorkBuddy 的权限请求。** WorkBuddy 的权限确认在它自己的界面完成，桥接没有接入它的权限系统。按 A/B 产生的决定只会回传到桥接供读取，不会代替你在 WorkBuddy 里点批准。要真正联动需要 WorkBuddy 暴露权限 hook/API。
- 桥接进程退出后心跳停止，约 30 秒后桌宠回到休眠。MCP 模式由 WorkBuddy 保持进程存活；需要常驻显示请用守护进程模式。
- 固件未改动；换到 ESP32-S3 + 2.8" IPS 需另写显示/输入驱动层，不在本桥接范围内。

## 故障排查

| 现象 | 检查 |
| --- | --- |
| `buddy_info` 显示 `channel: none` 且有错误 | 看 `last_error`；BLE 检查蓝牙是否开启、设备是否唤醒；串口检查驱动和 COM 口 |
| 桌宠显示 `No Claude connected` | 心跳是否在运行；`--once` 推完就退出，30 秒后会休眠 |
| BLE 连上但马上断开 | 配对未完成；在设备 Info → BLUETOOTH 看状态，重新配对 |
| 中文显示成方块或乱码 | M5StickCPlus 字库有限，尽量用短英文/数字 |
| `sent` 计数不涨 | 通道没连上；用 `buddy_connect(prefer="serial", port="COM3")` 强制指定 |

---

# 固件（上游原项目）

以下为 [anthropics/claude-desktop-buddy](https://github.com/anthropics/claude-desktop-buddy) 的原始说明，本仓库完整保留了固件源码与素材。

Claude for macOS and Windows can connect Claude Cowork and Claude Code to maker devices over BLE. The firmware in `src/` is an example desk pet built on ESP32: it sleeps when nothing's happening, wakes when sessions start, gets impatient when an approval is pending, and lets you approve or deny right from the device.

> Building your own device? You don't need any of the firmware here — see [REFERENCE.md](REFERENCE.md) for the wire protocol (NUS UUIDs, JSON schemas, folder push).

### Hardware

Firmware targets ESP32 with Arduino, depending on the M5StickCPlus library for display/IMU/buttons — you'll need that board, or a fork swapping those drivers for your pin layout.

### Flashing

Install [PlatformIO Core](https://docs.platformio.org/en/latest/core/installation/), then:

```bash
pio run -t upload
# if previously flashed, wipe first:
pio run -t erase && pio run -t upload
```

On-device factory reset: **hold A → settings → reset → factory reset → tap twice**.

### Pairing with Claude Desktop (original bridge)

Enable developer mode (**Help → Troubleshooting → Enable Developer Mode**), open **Developer → Open Hardware Buddy…**, click **Connect**, pick your device. For the WorkBuddy bridge instead, see the MCP/daemon sections above.

### Controls

|                         | Normal            | Pet         | Info        | Approval    |
| ----------------------- | ----------------- | ----------- | ----------- | ----------- |
| **A** (front)           | next screen       | next screen | next screen | **approve** |
| **B** (right)           | scroll transcript | next page   | next page   | **deny**    |
| **Hold A**              | menu              | menu        | menu        | menu        |
| **Power** (left, short) | toggle screen off |             |             |             |
| **Power** (left, ~6s)   | hard power off    |             |             |             |
| **Shake**               | dizzy             |             |             | —           |
| **Face-down**           | nap (energy refills) |          |             |             |

Screen auto-powers-off after 30s idle (stays on while an approval is pending). Any button wakes it.

### ASCII / GIF pets

Eighteen ASCII pets, each with seven animations (sleep, idle, busy, attention, celebrate, dizzy, heart); menu → "next pet" cycles them. For a custom GIF character, drop a pack folder (with `manifest.json` and 96px-wide GIFs) onto the Hardware Buddy drop target, or skip BLE with `tools/flash_character.py characters/bufo` (stages into `data/` then `pio run -t uploadfs`). Whole folder must stay under 1.8MB. See `characters/bufo/` for an example.

### The seven states

| State       | Trigger                     | Feel                        |
| ----------- | --------------------------- | --------------------------- |
| `sleep`     | bridge not connected        | eyes closed, slow breathing |
| `idle`      | connected, nothing urgent   | blinking, looking around    |
| `busy`      | sessions actively running   | sweating, working           |
| `attention` | approval pending            | alert, **LED blinks**       |
| `celebrate` | level up (every 50K tokens) | confetti, bouncing          |
| `dizzy`     | you shook the stick         | spiral eyes, wobbling       |
| `heart`     | approved in under 5s        | floating hearts             |

### Project layout

```
src/
  main.cpp       — loop, state machine, UI screens
  buddy.cpp      — ASCII species dispatch + render helpers
  buddies/       — one file per species, seven anim functions each
  ble_bridge.cpp — Nordic UART service, line-buffered TX/RX
  character.cpp  — GIF decode + render
  data.h         — wire protocol, JSON parse
  xfer.h         — folder push receiver
  stats.h        — NVS-backed stats, settings, owner, species choice
workbuddy/
  buddy_bridge/transport.py   — BLE + serial dual-channel transport
  buddy_bridge/bridge.py      — snapshot, heartbeat, device messages
  buddy_bridge/mcp_server.py  — MCP tools for WorkBuddy
  buddy_bridge/daemon.py      — standalone file-watching daemon
  tests/                      — protocol tests (no hardware needed)
characters/  — example GIF character packs
tools/       — generators and converters
```

## Credits & license

Firmware and docs © 2026 Anthropic, PBC, MIT licensed (see [LICENSE](LICENSE)). The `characters/bufo/` GIFs are third-party artwork from [bufo.zone](https://bufo.zone), not covered by the MIT license — rights remain with their creators. The WorkBuddy bridge under `workbuddy/` is an independent addition.
