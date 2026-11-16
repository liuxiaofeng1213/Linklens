# LinkLens MCP 独立服务启动脚本。
# API 和研究 Worker 共用该服务，分别启动、停止。

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Error "找不到 .venv\Scripts\python.exe，请先创建虚拟环境并安装依赖。"
}

& .\.venv\Scripts\python.exe -m app.applications.linklens.tools.mcp_server
exit $LASTEXITCODE
