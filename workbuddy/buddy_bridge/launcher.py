#!/usr/bin/env python3
"""One-click GUI launcher for the WorkBuddy Buddy Bridge.

Double-clicking the .exe opens this window. A single click on the big button:
  1. writes/updates ~/.workbuddy/mcp.json to point at this exe in --mcp mode
  2. verifies the config and reports what the user must do next (Trust)
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Optional

from . import config

APP_TITLE = "WorkBuddy 桌宠桥接 · 一键配置"
VERSION = "1.0.0"


def _hide_console() -> None:
    """On Windows, hide the console window that PyInstaller --console opens."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    try:
        import ctypes
        ctypes.windll.kernel32.FreeConsole()
    except Exception:
        pass


class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("620x480")
        self.resizable(False, False)
        self._build_ui()
        self._refresh_status()
        self.after(200, self._show_first_run_hint)

    # -- UI -----------------------------------------------------------------
    def _build_ui(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        header = ttk.Frame(self, padding=(20, 18, 20, 8))
        header.pack(fill="x")
        ttk.Label(header, text="WorkBuddy 桌宠桥接", font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(
            header,
            text="让 M5StickCPlus 桌宠显示 WorkBuddy 的会话状态。配置一次，之后自动生效。",
            font=("Segoe UI", 10), foreground="#555",
        ).pack(anchor="w", pady=(4, 0))

        self.status_var = tk.StringVar(value="正在检查配置…")
        status_box = ttk.LabelFrame(self, text="当前状态", padding=12)
        status_box.pack(fill="x", padx=20, pady=(8, 6))
        self.status_label = ttk.Label(status_box, textvariable=self.status_var,
                                      font=("Consolas", 10), justify="left")
        self.status_label.pack(anchor="w")

        action_box = ttk.Frame(self, padding=(20, 6))
        action_box.pack(fill="x")
        self.configure_btn = ttk.Button(
            action_box, text="一 键 配 置", command=self._on_configure,
        )
        self.configure_btn.pack(fill="x", ipady=14)
        ttk.Label(action_box, text="点击后会写入 WorkBuddy 配置，不会覆盖你已有的其他 MCP server。",
                  font=("Segoe UI", 9), foreground="#777").pack(pady=(6, 0))

        row = ttk.Frame(action_box)
        row.pack(fill="x", pady=(12, 0))
        ttk.Button(row, text="测试连接", command=self._on_test, width=14).pack(side="left")
        ttk.Button(row, text="打开配置目录", command=self._open_config_dir, width=16).pack(side="left", padx=8)
        ttk.Button(row, text="查看配置", command=self._on_view, width=12).pack(side="left")
        ttk.Button(row, text="移除配置", command=self._on_unconfigure, width=12).pack(side="right")

        log_box = ttk.LabelFrame(self, text="日志", padding=(12, 8))
        log_box.pack(fill="both", expand=True, padx=20, pady=(12, 16))
        self.log = tk.Text(log_box, height=8, font=("Consolas", 9), wrap="word",
                           background="#fafafa", relief="flat")
        self.log.pack(fill="both", expand=True)
        self.log.configure(state="disabled")

        footer = ttk.Frame(self)
        footer.pack(fill="x", side="bottom", pady=(0, 10))
        ttk.Label(footer, text=f"v{VERSION}  ·  无需安装 Python 或任何依赖",
                  font=("Segoe UI", 8), foreground="#999").pack()

    # -- helpers ------------------------------------------------------------
    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")
        self.update_idletasks()

    def _refresh_status(self) -> None:
        if config.is_configured():
            entry = config.desired_entry()
            self.status_var.set(
                f"✓ 已配置\n"
                f"配置文件：{config.mcp_config_path()}\n"
                f"启动命令：{entry['command']} {' '.join(entry['args'])}"
            )
            self.configure_btn.configure(text="重 新 配 置")
        else:
            self.status_var.set(
                f"✗ 尚未配置\n配置文件：{config.mcp_config_path()}\n点击下面的按钮开始一键配置。"
            )
            self.configure_btn.configure(text="一 键 配 置")

    def _show_first_run_hint(self) -> None:
        if not config.is_configured():
            self._log("欢迎使用 WorkBuddy 桌宠桥接。")
            self._log("提示：点击「一键配置」后，还需在 WorkBuddy 的连接器管理页对新 server 点一次 Trust。")

    # -- actions ------------------------------------------------------------
    def _on_configure(self) -> None:
        def work():
            try:
                self._log("开始配置…")
                cfg = config.configure()
                exe_cmd, args = config.desired_entry()
                self._log(f"✓ 已写入：{config.mcp_config_path()}")
                self._log(f"  命令：{exe_cmd} {' '.join(args)}")
                self._log(f"  当前所有 server：{', '.join(cfg.get('mcpServers', {}))}")
                self._log("")
                self._log("下一步：打开 WorkBuddy → 连接器管理 → 自定义连接器，")
                self._log("找到 buddy-bridge 并点击 Trust（信任）即可。")
                self.after(0, self._refresh_status)
                self.after(0, lambda: messagebox.showinfo(
                    APP_TITLE,
                    "配置完成！\n\n请再到 WorkBuddy 的连接器管理页对 buddy-bridge 点一次 Trust（信任），\n之后我就可以直接控制桌宠了。",
                ))
            except Exception as exc:
                self._log(f"✗ 配置失败：{exc}")
                self.after(0, lambda: messagebox.showerror(APP_TITLE, f"配置失败：\n{exc}"))
        threading.Thread(target=work, daemon=True).start()

    def _on_test(self) -> None:
        def work():
            self._log("测试 MCP server 启动…")
            try:
                cmd, args = config.desired_entry()
                proc = subprocess.run(
                    [cmd, *args, "--selftest"],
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
        threading.Thread(target=work, daemon=True).start()

    def _on_view(self) -> None:
        self._log("---- 配置内容 ----")
        self._log(config.config_summary())
        self._log("-------------------")

    def _on_unconfigure(self) -> None:
        if not messagebox.askyesno(APP_TITLE, "确定要移除 buddy-bridge 配置吗？\n其他 MCP server 不受影响。"):
            return
        try:
            removed = config.unconfigure()
            self._log("已移除 buddy-bridge 配置。" if removed else "本来就没有配置。")
            self._refresh_status()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"移除失败：{exc}")

    def _open_config_dir(self) -> None:
        path = config.mcp_config_path()
        directory = str(path.parent)
        try:
            if sys.platform == "win32":
                os.startfile(directory)  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.run(["open", directory], check=False)
            else:
                subprocess.run(["xdg-open", directory], check=False)
        except Exception as exc:
            self._log(f"打开目录失败：{exc}")


def main() -> None:
    _hide_console()
    app = Launcher()
    app.mainloop()


if __name__ == "__main__":
    main()
