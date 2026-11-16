# LinkLens 独立研究 Worker；API 与 MCP 分别启动。
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Error "找不到 .venv\Scripts\python.exe，请先创建虚拟环境并安装依赖。"
}
& .\.venv\Scripts\python.exe -m app.applications.linklens.workers.research_tasks @args
exit $LASTEXITCODE
