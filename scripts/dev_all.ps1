# One command starts the three independent LinkLens development services.
[CmdletBinding()]
param(
    [ValidateRange(1, 300)]
    [int]$StartupTimeoutSeconds = 45,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $projectRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$shellPath = (Get-Process -Id $PID).Path
$services = @()

function Test-ListeningPort([string]$Address, [int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $connection = $client.ConnectAsync($Address, $Port)
        if (-not $connection.Wait(300)) { return $false }
        return $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Start-LinkLensService([string]$Name, [string]$Script) {
    $stdout = Join-Path $logDirectory "$Name.stdout.log"
    $stderr = Join-Path $logDirectory "$Name.stderr.log"
    $scriptPath = Join-Path $PSScriptRoot $Script
    $process = Start-Process -FilePath $shellPath `
        -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ('"' + $scriptPath + '"')) `
        -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    # Keep the process handle so Windows PowerShell can retrieve its exit code.
    $null = $process.Handle
    Write-Host ("Started {0}: PID {1}" -f $Name, $process.Id)
    return [pscustomobject]@{ Name = $Name; Process = $process; Stdout = $stdout; Stderr = $stderr }
}

function Assert-ServicesRunning {
    foreach ($service in $services) {
        $service.Process.Refresh()
        if ($service.Process.HasExited) {
            throw ("{0} exited (code {1}). See {2}" -f $service.Name, $service.Process.ExitCode, $service.Stderr)
        }
    }
}

function Wait-ListeningPort([string]$Address, [int]$Port, [string]$Name) {
    $deadline = [DateTime]::UtcNow.AddSeconds($StartupTimeoutSeconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        Assert-ServicesRunning
        if (Test-ListeningPort $Address $Port) { return }
        Start-Sleep -Milliseconds 300
    }
    throw ("Timed out waiting for {0} on {1}:{2}. See logs in {3}" -f $Name, $Address, $Port, $logDirectory)
}

# Validate before starting any service. Read settings without printing credentials.
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Missing .venv\Scripts\python.exe. Install the project dependencies first."
}
foreach ($script in @("dev_mcp.ps1", "dev_api.ps1", "dev_worker.ps1")) {
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $script) -PathType Leaf)) {
        throw "Missing service script: $script"
    }
}
$configJson = & $python -c 'import json; from app.applications.linklens.infra.apk_config import APKSettings; from app.applications.linklens.infra.research_task_config import ResearchTaskSettings; c=APKSettings(); print(json.dumps(dict(mcp_host=c.mcp_host, mcp_port=c.mcp_port, event_intake_enabled=ResearchTaskSettings().event_intake_enabled)))'
if ($LASTEXITCODE -ne 0) { throw "Could not load project configuration." }
$config = $configJson | ConvertFrom-Json
foreach ($endpoint in @(
    [pscustomobject]@{ Name = "API"; Address = "127.0.0.1"; Port = 8000 },
    [pscustomobject]@{ Name = "MCP"; Address = $config.mcp_host; Port = $config.mcp_port }
)) {
    if (Test-ListeningPort $endpoint.Address $endpoint.Port) {
        throw ("{0} port {1} is already in use. Stop the existing service before using dev_all.ps1." -f $endpoint.Name, $endpoint.Port)
    }
}
if (-not $config.event_intake_enabled) {
    Write-Warning "Feishu event intake is disabled. Worker will only process the local queue."
}
if ($CheckOnly) {
    Write-Host "Preflight checks passed. No services were started."
    return
}

$logDirectory = Join-Path $projectRoot (".linklens-data\logs\dev-" + [DateTime]::Now.ToString("yyyyMMdd-HHmmss-fff") + "-" + $PID)
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
Write-Host "Logs: $logDirectory"
Write-Host "Keep this terminal open. Press Ctrl+C to stop this launcher's service trees."

try {
    $services += Start-LinkLensService "mcp" "dev_mcp.ps1"
    Wait-ListeningPort $config.mcp_host $config.mcp_port "MCP"
    $services += Start-LinkLensService "api" "dev_api.ps1"
    Wait-ListeningPort "127.0.0.1" 8000 "API"
    $services += Start-LinkLensService "worker" "dev_worker.ps1"
    Write-Host "All service processes started. Check worker.stderr.log for Feishu and MCP readiness."
    while ($true) {
        Assert-ServicesRunning
        Start-Sleep -Seconds 1
    }
} finally {
    # Avoid PowerShell pipelines during Ctrl+C: they may already be stopping.
    # Only terminate PID trees owned by this invocation, never by image name.
    for ($serviceIndex = $services.Count - 1; $serviceIndex -ge 0; $serviceIndex--) {
        $service = $services[$serviceIndex]
        try {
            $service.Process.Refresh()
            if (-not $service.Process.HasExited) {
                [Console]::WriteLine(("Stopping {0}: PID {1}" -f $service.Name, $service.Process.Id))
                $killInfo = [System.Diagnostics.ProcessStartInfo]::new()
                $killInfo.FileName = "$env:SystemRoot\System32\taskkill.exe"
                $killInfo.Arguments = "/PID " + $service.Process.Id + " /T /F"
                $killInfo.UseShellExecute = $false
                $killInfo.CreateNoWindow = $true
                $killer = [System.Diagnostics.Process]::Start($killInfo)
                $killer.WaitForExit()
                $killer.Dispose()
            }
        } catch {
            [Console]::Error.WriteLine(("Could not clean up {0}: PID {1}" -f $service.Name, $service.Process.Id))
        } finally {
            $service.Process.Dispose()
        }
    }
}
