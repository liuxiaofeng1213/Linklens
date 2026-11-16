# LinkLens API 本地开发启动脚本。
# 只用 --reload-dir app，避免 Codex 写入 .codex-home / .linklens-data 时触发热重载杀掉聊天。

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

if (-not (Test-Path ".\.venv\Scripts\uvicorn.exe")) {
    Write-Error "找不到 .venv\Scripts\uvicorn.exe，请先创建虚拟环境并安装依赖。"
}

& .\.venv\Scripts\uvicorn.exe app.applications.linklens.main:app `
    --reload `
    --reload-dir app `
    --host 127.0.0.1 `
    --port 8000
