@echo off
chcp 65001 >nul
REM Build the single-file WorkBuddy Buddy Bridge executable.
REM Run: workbuddy\build.bat

cd /d "%~dp0"
echo Building WorkBuddyBuddyBridge.exe ...
python -m PyInstaller ^
  --onefile ^
  --console ^
  --name WorkBuddyBuddyBridge ^
  --distpath dist ^
  --workpath build ^
  --specpath . ^
  --hidden-import buddy_bridge ^
  --hidden-import buddy_bridge.bridge ^
  --hidden-import buddy_bridge.transport ^
  --hidden-import buddy_bridge.mcp_server ^
  --hidden-import buddy_bridge.daemon ^
  --hidden-import buddy_bridge.launcher ^
  --hidden-import buddy_bridge.config ^
  --hidden-import serial.tools.list_ports ^
  --hidden-import bleak ^
  --hidden-import bleak.backends.winrt.client ^
  --hidden-import mcp.server.mcpserver ^
  --hidden-import mcp.server.lowlevel.server ^
  --collect-all bleak ^
  entry.py

echo.
if errorlevel 1 (
  echo BUILD FAILED
  exit /b 1
)
echo BUILD OK: %~dp0dist\WorkBuddyBuddyBridge.exe
