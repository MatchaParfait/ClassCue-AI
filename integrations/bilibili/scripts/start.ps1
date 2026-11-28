$ErrorActionPreference = "Stop"
$pluginRoot = Split-Path -Parent $PSScriptRoot
$dataRoot = if ($env:BILIBILI_MCP_HOME) { $env:BILIBILI_MCP_HOME } else {
    Join-Path ([Environment]::GetFolderPath("UserProfile")) ".codex\local-mcp\bilibili"
}
$pythonExe = Join-Path $dataRoot "runtime\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $pythonExe)) {
    [Console]::Error.WriteLine("Bilibili MCP runtime missing. Run scripts/setup.ps1 in the plugin source first.")
    exit 1
}
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
& $pythonExe -u (Join-Path $pluginRoot "server.py")
exit $LASTEXITCODE
