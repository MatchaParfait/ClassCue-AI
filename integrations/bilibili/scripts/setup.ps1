param([string]$Python = "python", [switch]$AdoptLegacyRuntime)
$ErrorActionPreference = "Stop"
$pluginRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'local-install.ps1')
$dataRoot = Get-BilibiliLocalHome
$runtime = Join-Path $dataRoot "runtime"
$pythonExe = Join-Path $runtime "Scripts\python.exe"
Assert-BilibiliLocalPath $runtime
[void][IO.Directory]::CreateDirectory($dataRoot)
$lease = Open-BilibiliRuntimeLease $dataRoot
try {
    $existingRuntime = Test-Path -LiteralPath $runtime
    if ($existingRuntime) {
        Assert-BilibiliLocalPath -Path $runtime -Tree
        $legacyAllowed = $dataRoot -eq (Get-BilibiliDefaultHome) -or $AdoptLegacyRuntime
        if (!(Test-BilibiliOwner $runtime) -and (!$legacyAllowed -or !(Test-BilibiliLegacyRuntime $runtime))) {
            throw "The existing runtime does not look like a Bilibili MCP installation: $runtime"
        }
    }
    if (!$existingRuntime -and !(Test-BilibiliOwner $dataRoot)) {
        $existingData = @((Get-BilibiliStoredFiles $dataRoot) + (Join-Path $dataRoot 'chat-qr') |
            Where-Object { Test-Path -LiteralPath $_ })
        if ($existingData.Count) {
            throw "The directory already contains unregistered Bilibili data. Choose a dedicated empty directory: $dataRoot"
        }
    }
    Assert-BilibiliRuntimeStopped $runtime
    Set-BilibiliOwner $dataRoot
    [void][IO.Directory]::CreateDirectory($runtime)
    Set-BilibiliOwner $runtime
    if (-not (Test-Path -LiteralPath $pythonExe)) {
        & $Python -m venv $runtime
        if ($LASTEXITCODE -ne 0) { throw "Could not create the Bilibili Python runtime." }
    }
    & $pythonExe -m pip install --disable-pip-version-check --no-cache-dir -r (Join-Path $pluginRoot "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Could not install Bilibili MCP dependencies." }
} finally {
    $lease.Dispose()
}
Write-Host "Bilibili MCP runtime ready: $pythonExe"
Write-Host "Uninstall from the source checkout: $PSScriptRoot\uninstall.ps1"
