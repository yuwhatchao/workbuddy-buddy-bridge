#!/usr/bin/env python3
"""Native Windows GUI launcher for the WorkBuddy Buddy Bridge.

Implemented with ctypes + user32.dll so it needs NO third-party GUI toolkit
(the bundled Python has no tkinter). A single click configures mcp.json.

If anything fails, an error MessageBox is shown instead of silently exiting.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
from ctypes import wintypes
from typing import Optional

from . import config

APP_TITLE = "WorkBuddy 桌宠桥接 · 一键配置"
VERSION = "1.0.0"

# --- Win32 constants -------------------------------------------------------
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_SETFONT = 0x0030
ES_MULTILINE = 0x0004
ES_READONLY = 0x0800
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_VSCROLL = 0x00200000
WS_OVERLAPPEDWINDOW = 0x00CF0000
CW_USEDEFAULT = -2147483648  # 0x80000000 as signed 32-bit (ctypes-safe)
DEFAULT_GUI_FONT = 17
MB_OK = 0x00000000
MB_ICONINFO = 0x00000040
MB_ICONERROR = 0x00000010
MB_ICONQUESTION = 0x00000020
MB_YESNO = 0x00000004
IDYES = 6
EM_SETSEL = 0x00B1
EM_REPLACESEL = 0x00CB

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
gdi32 = ctypes.windll.gdi32

# --- Control IDs -----------------------------------------------------------
ID_CONFIGURE = 1001
ID_TEST = 1002
ID_OPEN_DIR = 1003
ID_VIEW = 1004
ID_UNCONFIGURE = 1005
ID_STATUS = 2001
ID_LOG = 2002

_APP: Optional["Launcher"] = None


def _msgbox(text: str, title: str = APP_TITLE, flags: int = MB_OK) -> int:
    return user32.MessageBoxW(None, text, title, flags)


def _set_text(hwnd, text: str) -> None:
    user32.SetWindowTextW(hwnd, text)


def _append_log(hwnd, text: str) -> None:
    if not hwnd:
        return
    length = user32.GetWindowTextLengthW(hwnd)
    user32.SendMessageW(hwnd, EM_SETSEL, length, length)
    user32.SendMessageW(hwnd, EM_REPLACESEL, 0, text + "\r\n")


# --- Win32 types ----------------------------------------------------------
# Some Python builds (including the bundled 3.13 here) omit HCURSOR from
# ctypes.wintypes. Define pointer-sized handles ourselves so the GUI works
# on every Windows Python without depending on wintypes aliases.
class HANDLE(ctypes.c_void_p):
    """Pointer-sized handle kept as a ctypes object (never a truncated int)."""


HWND = HINSTANCE = HICON = HCURSOR = HBRUSH = HGDIOBJ = HANDLE
ATOM = ctypes.c_ushort
LRESULT = ctypes.c_ssize_t

# WNDPROC signature (LRESULT is pointer-sized)
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", HINSTANCE),
        ("hIcon", HICON),
        ("hCursor", HCURSOR),
        ("hbrBackground", HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", HICON),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


# ctypes defaults restype to c_int, which silently truncates 64-bit handles.
for _fn, _restype in (
    (user32.MessageBoxW, ctypes.c_int),
    (user32.SetWindowTextW, ctypes.c_int),
    (user32.GetWindowTextLengthW, ctypes.c_int),
    (user32.SendMessageW, LRESULT),
    (user32.RegisterClassExW, ATOM),
    (user32.CreateWindowExW, HWND),
    (gdi32.GetStockObject, HGDIOBJ),
    (user32.ShowWindow, ctypes.c_int),
    (user32.UpdateWindow, ctypes.c_int),
    (user32.GetMessageW, ctypes.c_int),
    (user32.TranslateMessage, ctypes.c_int),
    (user32.DispatchMessageW, LRESULT),
    (user32.DefWindowProcW, LRESULT),
    (kernel32.GetModuleHandleW, HINSTANCE),
    (kernel32.GetLastError, wintypes.DWORD),
):
    _fn.restype = _restype

# Callback arguments arrive as Python ints; declare these explicitly or
# 64-bit LPARAM/WPARAM values get truncated to 32 bits.
user32.DefWindowProcW.argtypes = [HWND, wintypes.UINT, wintypes.WPARAM,
                                  wintypes.LPARAM]


@WNDPROC
def _wnd_proc(hwnd, msg, wparam, lparam):
    if msg == WM_COMMAND:
        ctrl_id = wparam & 0xFFFF
        if _APP:
            _APP.on_command(ctrl_id)
        return 0
    if msg == WM_DESTROY:
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


class Launcher:
    """Minimal native Win32 window."""

    def __init__(self):
        self.hwnd = None
        self.controls = {}
        self._class_name = "WorkBuddyBuddyBridge"
        self._font = gdi32.GetStockObject(DEFAULT_GUI_FONT)

    # -- construction -------------------------------------------------------
    def _control(self, cls: str, text: str, cid: int,
                 x: int, y: int, w: int, h: int, style: int = 0):
        hwnd = user32.CreateWindowExW(
            0, cls, text, WS_VISIBLE | WS_CHILD | style,
            x, y, w, h, self.hwnd, ctypes.c_void_p(cid),
            kernel32.GetModuleHandleW(None), None,
        )
        if hwnd:
            user32.SendMessageW(hwnd, WM_SETFONT, self._font, 1)
            self.controls[cid] = hwnd
        return hwnd

    def build(self) -> None:
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = _wnd_proc
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hbrBackground = HANDLE(6)  # COLOR_WINDOW + 1
        wc.lpszClassName = self._class_name
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            err = kernel32.GetLastError()
            if err != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                raise ctypes.WinError(err)

        self.hwnd = user32.CreateWindowExW(
            0, self._class_name, APP_TITLE, WS_OVERLAPPEDWINDOW,
            CW_USEDEFAULT, CW_USEDEFAULT, 640, 500,
            None, None, kernel32.GetModuleHandleW(None), None,
        )
        if not self.hwnd:
            raise ctypes.WinError(kernel32.GetLastError())

        self._control("Static", "WorkBuddy 桌宠桥接", 2003, 24, 22, 560, 32)
        self._control("Static",
                      "让 M5StickCPlus 桌宠显示 WorkBuddy 的会话状态。配置一次，之后自动生效。",
                      2004, 24, 58, 580, 20)
        self._control("Static", "当前状态", 2005, 24, 100, 560, 18)
        self._control("Edit", "", ID_STATUS, 24, 122, 580, 70,
                      ES_MULTILINE | ES_READONLY | WS_VSCROLL)
        self._control("Button", "一 键 配 置", ID_CONFIGURE, 24, 208, 580, 46)
        self._control("Button", "测试连接", ID_TEST, 24, 270, 130, 30)
        self._control("Button", "打开配置目录", ID_OPEN_DIR, 166, 270, 140, 30)
        self._control("Button", "查看配置", ID_VIEW, 318, 270, 120, 30)
        self._control("Button", "移除配置", ID_UNCONFIGURE, 450, 270, 154, 30)
        self._control("Static", "日志", 2006, 24, 316, 560, 18)
        self._control("Edit", "", ID_LOG, 24, 338, 580, 110,
                      ES_MULTILINE | ES_READONLY | WS_VSCROLL)
        self._control("Static", f"v{VERSION}  ·  无需安装 Python 或任何依赖",
                      2007, 24, 458, 580, 18)

        self._refresh_status()

    def show(self) -> None:
        user32.ShowWindow(self.hwnd, 5)  # SW_SHOW
        user32.UpdateWindow(self.hwnd)
        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    # -- helpers ------------------------------------------------------------
    def _log(self, text: str) -> None:
        _append_log(self.controls.get(ID_LOG), text)

    def _refresh_status(self) -> None:
        if config.is_configured():
            entry = config.desired_entry()
            text = (f"✓ 已配置\r\n配置文件：{config.mcp_config_path()}\r\n"
                    f"启动命令：{entry['command']} {' '.join(str(a) for a in entry['args'])}")
            _set_text(self.controls.get(ID_STATUS), text)
            _set_text(self.controls.get(ID_CONFIGURE), "重 新 配 置")
        else:
            text = (f"✗ 尚未配置\r\n配置文件：{config.mcp_config_path()}\r\n"
                    f"点击「一键配置」开始。")
            _set_text(self.controls.get(ID_STATUS), text)
            _set_text(self.controls.get(ID_CONFIGURE), "一 键 配 置")

    # -- actions ------------------------------------------------------------
    def on_command(self, cid: int) -> None:
        if cid == ID_CONFIGURE:
            threading.Thread(target=self._do_configure, daemon=True).start()
        elif cid == ID_TEST:
            threading.Thread(target=self._do_test, daemon=True).start()
        elif cid == ID_VIEW:
            self._log("---- 配置内容 ----")
            self._log(config.config_summary())
            self._log("-------------------")
        elif cid == ID_OPEN_DIR:
            self._open_config_dir()
        elif cid == ID_UNCONFIGURE:
            self._do_unconfigure()

    def _do_configure(self) -> None:
        try:
            self._log("开始配置…")
            cfg = config.configure()
            exe_cmd, args = config.desired_entry()
            self._log(f"✓ 已写入：{config.mcp_config_path()}")
            self._log(f"  命令：{exe_cmd} {' '.join(str(a) for a in args)}")
            self._log(f"  当前所有 server：{', '.join(cfg.get('mcpServers', {}))}")
            self._log("")
            self._log("下一步：WorkBuddy → 连接器管理 → 自定义连接器，")
            self._log("找到 buddy-bridge 点一次 Trust（信任）。")
            self._refresh_status()
            _msgbox("配置完成！\n\n请到 WorkBuddy 的连接器管理页对 buddy-bridge 点一次 Trust（信任），\n之后我就可以直接控制桌宠了。",
                    APP_TITLE, MB_OK | MB_ICONINFO)
        except Exception as exc:
            self._log(f"✗ 配置失败：{exc}")
            _msgbox(f"配置失败：\n{exc}", APP_TITLE, MB_OK | MB_ICONERROR)

    def _do_test(self) -> None:
        self._log("测试 MCP server 启动…")
        try:
            cmd, args = config.desired_entry()
            proc = subprocess.run(
                [cmd, *[str(a) for a in args], "--selftest"],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            if proc.returncode == 0:
                self._log("✓ MCP server 启动正常")
                if out:
                    self._log("  " + out.replace("\n", "\n  "))
            else:
                self._log(f"✗ 启动失败（退出码 {proc.returncode}）")
                self._log("  " + (err or out))
        except Exception as exc:
            self._log(f"✗ 测试失败：{exc}")

    def _do_unconfigure(self) -> None:
        if _msgbox("确定要移除 buddy-bridge 配置吗？\n其他 MCP server 不受影响。",
                   APP_TITLE, MB_YESNO | MB_ICONQUESTION) != IDYES:
            return
        try:
            removed = config.unconfigure()
            self._log("已移除 buddy-bridge 配置。" if removed else "本来就没有配置。")
            self._refresh_status()
        except Exception as exc:
            _msgbox(f"移除失败：{exc}", APP_TITLE, MB_OK | MB_ICONERROR)

    def _open_config_dir(self) -> None:
        directory = str(config.mcp_config_path().parent)
        try:
            os.startfile(directory)  # noqa: S606
        except Exception as exc:
            self._log(f"打开目录失败：{exc}")


def main() -> None:
    global _APP
    if sys.platform != "win32":
        print("GUI launcher only supports Windows. Use --configure instead.")
        return
    app = Launcher()
    _APP = app
    app.build()
    app.show()


if __name__ == "__main__":
    main()
