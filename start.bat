@echo off
REM ETF 份额(规模)监控系统 - Windows 一键启动
REM 用法：双击本文件，自动开浏览器访问 http://127.0.0.1:8731
cd /d "%~dp0"

REM 优先用 python，其次 py
set "PY=python"
where python >nul 2>nul || set "PY=py"
where %PY% >nul 2>nul || (
  echo ❌ 未找到 Python，请先安装 Python 3.8+ 并勾选 "Add to PATH"
  pause
  exit /b 1
)

echo 🚀 正在启动 ETF 监控系统...
start "" http://127.0.0.1:8731
%PY% server.py --port 8731
pause
