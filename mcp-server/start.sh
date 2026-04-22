#!/bin/bash
# 同时启动 Flask API 和 MCP Server (有头模式 + Xvfb)

# 启动虚拟显示器 (Xvfb)
Xvfb :99 -screen 0 1920x1080x24 &
echo "✅ Xvfb 虚拟显示器已启动 (DISPLAY=:99)"

# 等待 Xvfb 启动
sleep 2

# 设置环境变量
export DISPLAY=:99
export MCP_PORT=8000

# 初始化数据库（仅在不存在时）
if [ ! -f "data/database.db" ]; then
    python db/createTable.py
fi

# 启动 Flask API (后台运行)
python sau_backend.py &
echo "✅ Flask API 已启动 (端口 5409)"

# 等待 Flask API 启动
sleep 3

# 启动 MCP Server (前台运行)
echo "✅ MCP Server 启动中 (端口 8000)..."
python mcp-server/server_direct.py