[CmdletBinding(SupportsShouldProcess)]
param(
    [switch]$LocalOnly,
    [switch]$PurgeData
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'local-install.ps1')
$dataRoot = Get-BilibiliLocalHome
$runtime = Join-Path $dataRoot 'runtime'
Assert-BilibiliLocalPath $dataRoot
$lease = $null

try {
    $qrDirectory = Join-Path $dataRoot 'chat-qr'
    $dataFiles = @()
    if ($PurgeData) {
        $dataFiles = @(Get-BilibiliStoredFiles $dataRoot)
    }
    $targets = @()
    $removeRuntime = $false
    if (Test-Path -LiteralPath $dataRoot -PathType Container) {
        if (!$WhatIfPreference) { $lease = Open-BilibiliRuntimeLease $dataRoot }
        Assert-BilibiliRuntimeStopped $runtime
        Assert-BilibiliLocalPath $qrDirectory
        if (Test-Path -LiteralPath $qrDirectory -PathType Container) {
            $dataFiles += @(Get-ChildItem -LiteralPath $qrDirectory -Force |
                Where-Object { $_.Name -cmatch '^bili-[A-Za-z0-9_]+\.png$' } |
                ForEach-Object { $_.FullName })
        }
        foreach ($path in $dataFiles) {
            Assert-BilibiliLocalPath $path
            if (Test-Path -LiteralPath $path -PathType Container) { throw "Expected a Bilibili MCP file: $path" }
            if (Test-Path -LiteralPath $path -PathType Leaf) { $targets += $path }
        }
        Assert-BilibiliLocalPath -Path $runtime -Tree
        $removeRuntime = Test-Path -LiteralPath $runtime -PathType Container
        if (!$removeRuntime -and (Test-Path -LiteralPath $runtime)) { throw "Expected a Bilibili runtime directory: $runtime" }
        $legacy = $removeRuntime -and $dataRoot -eq (Get-BilibiliDefaultHome) -and (Test-BilibiliLegacyRuntime $runtime)
        if ($removeRuntime -and !$legacy -and !(Test-BilibiliOwner $runtime)) {
            throw "Cannot confirm ownership of the Bilibili runtime: $runtime"
        }
        if ($targets.Count -and !$legacy -and !(Test-BilibiliOwner $dataRoot)) {
            throw "Cannot confirm ownership of the Bilibili MCP files: $dataRoot"
        }
    }

    if (!$LocalOnly -and $PSCmdlet.ShouldProcess('bilibili@classcue', 'Remove the Codex plugin')) {
        $codexCommand = Get-Command codex -CommandType Application, ExternalScript -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if (!$codexCommand) {
            throw 'Codex CLI is unavailable. Remove the plugin in Codex, then rerun this script with -LocalOnly.'
        }
        & $codexCommand.Source plugin remove bilibili@classcue
        if ($LASTEXITCODE -ne 0) { throw 'Codex could not remove the plugin. No Bilibili runtime files were removed.' }
    }

    if ($removeRuntime -and $PSCmdlet.ShouldProcess($runtime, 'Remove the Bilibili Python environment')) {
        Assert-BilibiliLocalPath -Path $runtime -Tree
        Set-BilibiliOwner $dataRoot
        Set-BilibiliOwner $runtime
        try {
            # Leave the ownership marker in place if part of the deletion fails.
            foreach ($child in Get-ChildItem -LiteralPath $runtime -Force) {
                if ($child.Name -ne '.classcue-bilibili') {
                    Assert-BilibiliLocalPath -Path $child.FullName -Tree
                    Remove-Item -LiteralPath $child.FullName -Recurse -Force
                }
            }
            Remove-Item -LiteralPath (Join-Path $runtime '.classcue-bilibili') -Force
            try {
                [IO.Directory]::Delete($runtime)
            } catch {
                Assert-BilibiliLocalPath $runtime
                if (Test-Path -LiteralPath $runtime -PathType Container) { Set-BilibiliOwner $runtime }
                throw
            }
        } catch {
            throw "Cleanup did not finish. Close any active Bilibili MCP session and retry. Remaining path: $runtime"
        }
    }
    foreach ($path in $targets) {
        if ($PSCmdlet.ShouldProcess($path, 'Remove the Bilibili MCP file')) {
            Assert-BilibiliLocalPath $path
            try {
                [IO.File]::Delete($path)
            } catch {
                throw "Could not remove a Bilibili MCP file. Close active sessions and retry. Remaining path: $path"
            }
        }
    }
    if ($targets.Count -and (Test-Path -LiteralPath $qrDirectory -PathType Container) -and
            !(Get-ChildItem -LiteralPath $qrDirectory -Force | Select-Object -First 1) -and
            $PSCmdlet.ShouldProcess($qrDirectory, 'Remove the empty QR directory')) {
        [IO.Directory]::Delete($qrDirectory)
    }
} finally {
    if ($lease) { $lease.Dispose() }
}
