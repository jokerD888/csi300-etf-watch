#!/bin/bash
# ETF 份额(规模)监控系统 - macOS / Linux 启动脚本
# 用法: ./start.sh  (可选: ./start.sh --port 9000)
cd "$(dirname "$0")"
PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN=python3
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN=python
else
  echo "❌ 未找到 Python，请先安装 Python 3.8+"
  exit 1
fi
echo "🚀 正在启动 ETF 监控系统..."
"$PYTHON_BIN" server.py "$@" &
SRV_PID=$!
sleep 2
if curl -s -o /dev/null "http://127.0.0.1:${PORT:-8731}/" 2>/dev/null; then
  echo "✅ 已启动，正在打开浏览器..."
  if command -v open >/dev/null 2>&1; then
    open "http://127.0.0.1:${PORT:-8731}/"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "http://127.0.0.1:${PORT:-8731}/" &
  fi
else
  echo "⚠️  服务可能未完全启动，请检查终端输出"
fi
echo "📌 访问地址: http://127.0.0.1:${PORT:-8731}/  (Ctrl+C 退出)"
wait $SRV_PID
