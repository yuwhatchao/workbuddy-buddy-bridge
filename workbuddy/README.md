# WorkBuddy Bridge for claude-desktop-buddy

让 M5StickCPlus 桌宠能被 WorkBuddy 驱动。原项目依赖 Claude 桌面 App 内置的 BLE 桥接器（开发者模式 → Hardware Buddy）来推送会话状态；WorkBuddy 没有这个内置桥接，所以桌宠只会显示 `No Claude connected`。这里补上桌面侧缺失的那一半。

**固件不用改。** 原项目固件原生支持 BLE 和 USB 串口两条输入通道，都解析同一套 JSON 行协议。桥接层只需要把状态写进去。

## ⚡ 最简单：双击 exe 一键配置（Windows）

`dist/WorkBuddyBuddyBridge.exe` 是打包好的单文件程序，**电脑上不需要装 Python 或任何依赖**。

1. 双击 `WorkBuddyBuddyBridge.exe`，弹出配置窗口。
2. 点「**一键配置**」——自动把 `~/.workbuddy/mcp.json` 指向这个 exe 本身（以 `--mcp` 模式运行），并保留你已有的其他 MCP server 配置。
3. 按提示到 WorkBuddy 的连接器管理页，对 `buddy-bridge` 点一次 **Trust（信任）**。

完成后 WorkBuddy 需要驱动桌宠时会自动拉起这个 exe，无需你再做任何事。窗口里还有「测试连接」「查看配置」「移除配置」按钮。

> 自己重新打包：`workbuddy\build.bat`（需要 Python + `pip install -r requirements.txt`，并额外装 `pyinstaller`）。

## 工作原理

```
WorkBuddy agent
      │  MCP tools (stdio)
      ▼
buddy_bridge/mcp_server.py  ──► BuddyBridge ──► AutoTransport
                                    │              │
                              10s 心跳         BLE 优先 / 串口回退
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

## 安装

```bash
python -m pip install -r workbuddy/requirements.txt
```

依赖：`pyserial`、`bleak`（Windows 上自动带 WinRT 后端）、`mcp` SDK。

## 方式 A：MCP server（推荐）

配置到 `C:/Users/YuJunchao/.workbuddy/mcp.json`：

```json
{
  "mcpServers": {
    "buddy-bridge": {
      "command": "python",
      "args": ["C:/Users/YuJunchao/WorkBuddy/2026-11-29-11-49-34/claude-desktop-buddy/workbuddy/buddy_bridge/mcp_server.py"]
    }
  }
}
```

写入后不会自动生效：需要打开连接器管理页右上角的自定义连接器入口，对新 server 点 **Trust** 启用。之后我就可以直接调用这些工具：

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

典型用法：我调用 `buddy_status(running=1, msg="编译中...")`，桌宠就切到 busy 并显示这行字；调用 `buddy_permission(id="req_1", tool="Bash", hint="rm -rf /tmp/x")`，桌宠进入 attention 并显示审批面板，按 A/B 后用 `buddy_read()` 取回决定。

## 方式 B：独立守护进程

不依赖 MCP，后台盯着一个状态文件，变化就推送，同时维持心跳：

```bash
python -m buddy_bridge.daemon ^
  --state  C:/path/state.json ^
  --messages C:/path/messages.jsonl ^
  --prefer ble
```

- `--state`：JSON 快照文件，格式见 `workbuddy/state.json`。改文件内容即触发推送。
- `--messages`：设备反向消息以 JSON Lines 追加到这里。
- `--prefer ble|serial`：首选通道，断开会自动切到另一条。
- `--port COM3` / `--address AA:BB:CC:DD:EE:FF`：跳过自动发现，直连。
- `--once`：推一次就退出，适合脚本里调用。
- `-v`：详细日志（输出到 stderr）。

在 `workbuddy/` 目录下运行时可以直接 `python -m buddy_bridge.daemon`。

## 连接与配对

**BLE**：固件广播名以 `Claude` 开头（如 `Claude-3A2F`），要求 LE Secure Connections 配对。首次连接时 Windows 会弹出蓝牙配对框，输入**设备屏幕上显示的 6 位数字**。配对信息会保存在系统里，之后自动重连。BLE 不可用时自动回退串口。

**串口**：插上 USB，装好 CP210x/CH340 驱动，115200 8N1。桥接会自动挑一个串口；多个设备时用 `--port COM3` 指定。串口通道不需要配对。

设备 Info → BLUETOOTH 页可以看到 `linked` / `discover` / `off` 和最近消息时间，方便确认链路状态。

## 协议速查

完整规范见仓库根目录 `REFERENCE.md`。要点：

- Nordic UART Service：`6e400001…` / RX `6e400002…`（写）/ TX `6e400003…`（通知）。
- 所有数据都是 UTF-8 JSON，一行一个对象，以 `\n` 结束。
- 输入快照字段：`total`、`running`、`waiting`、`msg`、`entries[]`、`tokens`、`tokens_today`、`prompt{id,tool,hint}`、`completed`、`time:[epoch,tz]`。
- 设备反向：`{"cmd":"permission","id":"...","decision":"once"|"deny"}`，以及对命令的 `{"ack":"...","ok":true,...}`。
- 固件缓冲区有限：`msg` 23 字节、`entries` 每条 91 字节 × 8 条；桥接会自动按 UTF-8 字符边界截断，中文不会变乱码。

## 已知限制

- **设备按钮不能真正批准 WorkBuddy 的权限请求。** WorkBuddy 自己的权限确认在 WorkBuddy 界面完成，桥接没有接入它的权限系统。按 A/B 产生的决定只会回传到桥接（可被调用方读取），不会代替你在 WorkBuddy 里点批准。要真正联动需要 WorkBuddy 暴露权限 hook/API。
- 桥接进程退出后心跳停止，约 30 秒后桌宠回到休眠。MCP server 模式由 WorkBuddy 保持进程存活；需要常驻显示请用守护进程模式。
- 固件本身没有改动；如果要换到 ESP32-S3 + 2.8" IPS，需要另写显示/输入驱动层，这部分不在本桥接范围内。

## 故障排查

| 现象 | 检查 |
| --- | --- |
| `buddy_info` 显示 `channel: none` 且有错误 | 看 `last_error`；BLE 检查蓝牙是否开启、设备是否唤醒；串口检查驱动和 COM 口 |
| 桌宠显示 `No Claude connected` | 心跳是否在运行；`--once` 模式推完就退出，30 秒后会休眠 |
| BLE 连上但马上断开 | 配对未完成；在设备 Info → BLUETOOTH 看状态，重新配对 |
| 中文显示成方块或乱码 | M5StickCPlus 屏幕字库有限，尽量用短英文/数字 |
| `sent` 计数不涨 | 通道没连上；用 `buddy_connect(prefer="serial", port="COM3")` 强制指定 |
