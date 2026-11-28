param([string]$Python = "python")
$ErrorActionPreference = "Stop"
$pluginRoot = Split-Path -Parent $PSScriptRoot
$dataRoot = if ($env:BILIBILI_MCP_HOME) { $env:BILIBILI_MCP_HOME } else {
    Join-Path ([Environment]::GetFolderPath("UserProfile")) ".codex\local-mcp\bilibili"
}
$runtime = Join-Path $dataRoot "runtime"
$pythonExe = Join-Path $runtime "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $pythonExe)) {
    & $Python -m venv $runtime
    if ($LASTEXITCODE -ne 0) { throw "Could not create the Bilibili Python runtime." }
}
& $pythonExe -m pip install --disable-pip-version-check -r (Join-Path $pluginRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Could not install Bilibili MCP dependencies." }
Write-Host "Bilibili MCP runtime ready: $pythonExe"
