$ErrorActionPreference = "Stop"
$pluginRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'local-install.ps1')
$dataRoot = Get-BilibiliLocalHome
$pythonExe = Join-Path $dataRoot "runtime\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $pythonExe)) {
    [Console]::Error.WriteLine("Bilibili MCP runtime missing. Run scripts/setup.ps1 in the plugin source first.")
    exit 1
}
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
$lease = Open-BilibiliRuntimeLease $dataRoot -Shared
try {
    & $pythonExe -u (Join-Path $pluginRoot "server.py")
    exit $LASTEXITCODE
} finally {
    $lease.Dispose()
}
