param([switch]$Desktop, [switch]$PrepareOnly, [switch]$CleanupOnly)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$ProjectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).ProviderPath
if (Test-Path -LiteralPath (Join-Path $ProjectRoot '.classcue-uninstall-pending')) { throw 'ClassCue-AI uninstall is pending.' }
$RuntimeRoot = Join-Path $ProjectRoot ".runtime"
$UvBin = Join-Path $RuntimeRoot "bin"
$UvExe = Join-Path $UvBin "uv.exe"
$RuntimeVenv = Join-Path $RuntimeRoot "venv"
$RuntimePython = Join-Path $RuntimeVenv "Scripts\python.exe"

if (-not $CleanupOnly -and -not (Test-Path -LiteralPath (Join-Path $ProjectRoot "uv.lock"))) {
    throw "uv.lock is missing. Download a complete project release and try again."
}

# Unmanaged installs do not write a self-update receipt into the user profile.
$env:UV_UNMANAGED_INSTALL = $UvBin
$env:UV_PROJECT_ENVIRONMENT = $RuntimeVenv
$env:UV_PYTHON_INSTALL_DIR = Join-Path $RuntimeRoot "python"
$env:PYTHONUTF8 = "1"

$CacheParent = Join-Path $RuntimeRoot "install-cache"
$SetupCache = Join-Path $CacheParent "bootstrap"
$OwnerPath = Join-Path $CacheParent "bootstrap.owner"
$VerifiedPath = Join-Path $CacheParent "bootstrap.verified"
$OwnerText = "ClassCue installer cache v1"
$Hasher = [Security.Cryptography.SHA256]::Create()
$SetupHash = [BitConverter]::ToString($Hasher.ComputeHash(
    [Text.Encoding]::UTF8.GetBytes($ProjectRoot.ToLowerInvariant()))).Replace("-", "")
$Hasher.Dispose()
$SetupMutex = New-Object Threading.Mutex($false, "Local\ClassroomDependencySetup-$($SetupHash.Substring(0,12))")
try { $OwnsSetup = $SetupMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $OwnsSetup = $true }
if (-not $OwnsSetup) {
    $SetupMutex.Dispose()
    if ($CleanupOnly) { return }
    throw "Another ClassCue-AI dependency setup is running. Wait for it to finish and try again."
}

function Complete-DependencyCleanup {
    Push-Location -LiteralPath $ProjectRoot
    try {
        & $RuntimePython -m classcue.storage.install_cache
        if ($LASTEXITCODE -eq 0 -and -not (Test-Path -LiteralPath $SetupCache)) {
            Remove-Item -LiteralPath $VerifiedPath
        } else {
            Write-Warning "Dependency cache cleanup will be retried on the next launch."
        }
    } finally {
        Pop-Location
    }
}

$SavedEnvironment = @{}
$SetupEnvironment = @{
    UV_CACHE_DIR = (Join-Path $SetupCache "uv")
    UV_LINK_MODE = "hardlink"
    TEMP = (Join-Path $SetupCache "tmp")
    TMP = (Join-Path $SetupCache "tmp")
    TMPDIR = (Join-Path $SetupCache "tmp")
}
try {
    foreach ($PathToCheck in @($RuntimeRoot, $CacheParent, $SetupCache, $OwnerPath, $VerifiedPath, $SetupEnvironment.UV_CACHE_DIR, $SetupEnvironment.TEMP)) {
        $Item = Get-Item -LiteralPath $PathToCheck -Force -ErrorAction SilentlyContinue
        if ($null -ne $Item -and ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "The dependency setup directory cannot be a link or junction."
        }
    }
    if ($CleanupOnly) {
        if ((Test-Path -LiteralPath $VerifiedPath -PathType Leaf) -and
            (Test-Path -LiteralPath $RuntimePython -PathType Leaf)) {
            Complete-DependencyCleanup
        }
        return
    }
    New-Item -ItemType Directory -Force -Path $RuntimeRoot | Out-Null
    . (Join-Path $PSScriptRoot 'bootstrap_receipts.ps1')
    # Windows PowerShell 5 compiles Add-Type with .NET Framework CodeDOM. Load it
    # *before* redirecting TEMP/TMP to uv's deeper, potentially non-ASCII staging path.
    # Keep the compiler failure separate from an actual native ownership error.
    try { $trackBootstrap = Initialize-BootstrapInventory }
    catch {
        $trackBootstrap = $false
        Write-Warning ("Cannot initialize first-launch inventory at {0}: {1}" -f $_.InvocationInfo.PositionMessage,$_.Exception.Message)
    }
    function Begin-Inventory([string[]]$Keys) {
        if (!$trackBootstrap) { return }
        try { Start-BootstrapInventory $Keys }
        catch { Write-Warning ("Cannot track first-launch ownership at {0}: {1}" -f $_.InvocationInfo.PositionMessage,$_.Exception.Message) }
    }
    if (Test-Path -LiteralPath $OwnerPath -PathType Leaf) {
        if ((Get-Content -LiteralPath $OwnerPath -Raw).Trim() -ne $OwnerText) {
            throw "The dependency setup directory has an invalid ownership record."
        }
    } elseif ((Test-Path -LiteralPath $SetupCache) -or (Test-Path -LiteralPath $OwnerPath)) {
        throw "The dependency setup path already exists without an ownership record."
    } else {
        New-Item -ItemType Directory -Force -Path $CacheParent | Out-Null
        New-Item -ItemType File -Path $OwnerPath -Value $OwnerText | Out-Null
    }
    if (Test-Path -LiteralPath $VerifiedPath) { Remove-Item -LiteralPath $VerifiedPath }
    New-Item -ItemType Directory -Force -Path $SetupEnvironment.TEMP | Out-Null
    foreach ($Name in $SetupEnvironment.Keys) {
        $SavedEnvironment[$Name] = [Environment]::GetEnvironmentVariable($Name, "Process")
        [Environment]::SetEnvironmentVariable($Name, $SetupEnvironment[$Name], "Process")
    }

    if (-not (Test-Path -LiteralPath $UvExe)) {
        $binStep = @(Begin-Inventory @('bin'))
        New-Item -ItemType Directory -Force -Path $UvBin | Out-Null
        $binOK = $false
        $published = @{}
        $stage = $null
        $priorUnmanaged = [Environment]::GetEnvironmentVariable('UV_UNMANAGED_INSTALL', 'Process')
        Write-Host "First launch: downloading the portable uv runtime..." -ForegroundColor Cyan
        try {
            if ($binStep.Count) {
                $stage = Join-Path $SetupEnvironment.TEMP ('uv-publish-' + [Guid]::NewGuid().ToString('N'))
                New-Item -ItemType Directory -Path $stage | Out-Null
                $env:UV_UNMANAGED_INSTALL = $stage
            }
            $Installer = Invoke-RestMethod -Uri "https://astral.sh/uv/install.ps1" -TimeoutSec 60
            Invoke-Expression $Installer
            if ($stage) {
                foreach ($name in @('uv.exe','uvx.exe','uvw.exe')) {
                    $source = Join-Path $stage $name
                    if (!(Test-Path -LiteralPath $source -PathType Leaf)) { continue }
                    $id = [ClassCueEntries]::FileId($source)
                    $dest = Join-Path $UvBin $name
                    if (!(Test-Path -LiteralPath $dest)) {
                        [IO.File]::Move($source,$dest) # same-volume publication, no overwrite
                        $published[$name] = $id
                    }
                }
                if (!$published.ContainsKey('uv.exe')) { throw 'uv was not published to the private runtime.' }
            }
            $binOK = Test-Path -LiteralPath $UvExe -PathType Leaf
        } catch {
            throw "Could not download uv. Check the network and launch again. Error: $($_.Exception.Message)"
        } finally {
            [Environment]::SetEnvironmentVariable('UV_UNMANAGED_INSTALL', $priorUnmanaged, 'Process')
            if ($stage) { try { [IO.Directory]::Delete($stage, $false) } catch { } }
            Finish-BootstrapInventory $binStep $binOK $published
        }
    }

    if (-not (Test-Path -LiteralPath $UvExe)) {
        throw "uv finished downloading, but the executable was not found at $UvExe"
    }

    Write-Host "Preparing the private Python runtime and locked dependencies..." -ForegroundColor Cyan
    $SyncOptions = @("sync", "--project", $ProjectRoot, "--frozen", "--no-dev", "--managed-python", "--python", "3.12")
    if ($Desktop) { $SyncOptions += @("--extra", "desktop") }
    $runtimeSteps = @(Begin-Inventory @('python','venv'))
    $syncOK = $false
    try {
        & $UvExe @SyncOptions
        if ($LASTEXITCODE -ne 0) {
            throw "Python setup failed. Check access to the Python and PyPI download sources."
        }
        if (-not (Test-Path -LiteralPath $RuntimePython -PathType Leaf)) {
            throw "Setup completed, but the private Python executable is missing: $RuntimePython"
        }
        $syncOK = $true
    } finally { Finish-BootstrapInventory $runtimeSteps $syncOK }

    Write-Host "Checking the bundled GTCRN playback model..." -ForegroundColor Cyan
    & $RuntimePython (Join-Path $PSScriptRoot "prepare_gtcrn.py")
    if ($LASTEXITCODE -ne 0) {
        throw "Bundled GTCRN resources are missing or damaged. Download a complete project copy and retry."
    }

    New-Item -ItemType File -Path $VerifiedPath | Out-Null
    Complete-DependencyCleanup
} finally {
    foreach ($Name in $SavedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $SavedEnvironment[$Name], "Process")
    }
    $SetupMutex.ReleaseMutex()
    $SetupMutex.Dispose()
}

if ($PrepareOnly) { exit 0 }
Write-Host "Starting ClassCue-AI..." -ForegroundColor Cyan
& $RuntimePython (Join-Path $PSScriptRoot "start_frontend.py") start
if ($LASTEXITCODE -ne 0) {
    throw "The app failed to start. Review the launcher message and service logs."
}
