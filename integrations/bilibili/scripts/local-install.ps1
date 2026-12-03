function Get-BilibiliDefaultHome {
    return Join-Path ([Environment]::GetFolderPath('UserProfile')) '.codex\local-mcp\bilibili'
}

function Get-BilibiliLocalHome {
    if ($env:BILIBILI_MCP_HOME) {
        if ($env:BILIBILI_MCP_HOME -notmatch '^[A-Za-z]:[\\/]') {
            throw 'BILIBILI_MCP_HOME must be an absolute path on a local drive.'
        }
        $path = [IO.Path]::GetFullPath($env:BILIBILI_MCP_HOME).TrimEnd('\')
        if ($path.Length -le 3 -or $path.Substring(2).Contains(':') -or $path -match '[ .](\\|$)') {
            throw 'BILIBILI_MCP_HOME cannot be a drive root, alternate data stream, or ambiguous Windows path.'
        }
        return $path
    }
    return Get-BilibiliDefaultHome
}

function Assert-BilibiliLocalPath {
    param([string]$Path, [switch]$Tree)
    $parent = $Path
    while ($parent) {
        $item = Get-Item -LiteralPath $parent -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Refusing to use a junction or symbolic link: $parent"
        }
        $parent = Split-Path -Parent $parent
    }
    if ($Tree -and (Test-Path -LiteralPath $Path -PathType Container)) {
        $pending = [Collections.Generic.Stack[string]]::new()
        $pending.Push($Path)
        while ($pending.Count) {
            foreach ($child in Get-ChildItem -LiteralPath ($pending.Pop()) -Force) {
                if ($child.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                    throw "Refusing to use a tree containing a junction or symbolic link: $($child.FullName)"
                }
                if ($child.PSIsContainer) { $pending.Push($child.FullName) }
            }
        }
    }
}

function Open-BilibiliRuntimeLease {
    param([string]$Directory, [switch]$Shared)
    $path = Join-Path $Directory '.runtime.lock'
    Assert-BilibiliLocalPath $path
    try {
        if ($Shared -and [IO.File]::Exists($path)) {
            return [IO.File]::Open($path, 'Open', 'Read', 'Read')
        }
        if ($Shared) {
            $seed = [IO.File]::Open($path, 'OpenOrCreate', 'ReadWrite', 'ReadWrite')
            $seed.Dispose()
            return [IO.File]::Open($path, 'Open', 'Read', 'Read')
        }
        return [IO.File]::Open($path, 'OpenOrCreate', 'ReadWrite', 'None')
    } catch [IO.IOException] {
        throw "The Bilibili runtime is busy. Close Codex and any manual Bilibili MCP session, then retry: $Directory"
    }
}

function Test-BilibiliOwner {
    param([string]$Directory)
    $path = Join-Path $Directory '.classcue-bilibili'
    Assert-BilibiliLocalPath $path
    return [IO.File]::Exists($path) -and [IO.File]::ReadAllText($path) -eq 'ClassCue.Bilibili.MCP.v1'
}

function Set-BilibiliOwner {
    param([string]$Directory)
    $path = Join-Path $Directory '.classcue-bilibili'
    Assert-BilibiliLocalPath $path
    if (Test-Path -LiteralPath $path) {
        if (!(Test-BilibiliOwner $Directory)) { throw "Unexpected ownership marker: $path" }
        return
    }
    [IO.File]::WriteAllText($path, 'ClassCue.Bilibili.MCP.v1')
}

function Test-BilibiliLegacyRuntime {
    param([string]$Runtime)
    foreach ($relative in @('pyvenv.cfg', 'Scripts\python.exe', 'Lib\site-packages\mcp\__init__.py',
            'Lib\site-packages\qrcode\__init__.py', 'Lib\site-packages\png.py')) {
        if (!(Test-Path -LiteralPath (Join-Path $Runtime $relative) -PathType Leaf)) { return $false }
    }
    return $true
}

function Get-BilibiliStoredFiles {
    param([string]$Directory)
    foreach ($name in @('bilibili_cookie.dpapi', 'state.sqlite3', 'state.sqlite3-wal', 'state.sqlite3-shm',
            'state.sqlite3-journal')) {
        Join-Path $Directory $name
    }
    if (Test-Path -LiteralPath $Directory -PathType Container) {
        Get-ChildItem -LiteralPath $Directory -Force |
            Where-Object { $_.Name -cmatch '^\.bilibili-[A-Za-z0-9_]+\.tmp$' } |
            ForEach-Object { $_.FullName }
    }
}

function Assert-BilibiliRuntimeStopped {
    param([string]$Runtime)
    $python = Join-Path $Runtime 'Scripts\python.exe'
    foreach ($process in Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe' OR Name='node.exe'") {
        if (($process.ExecutablePath -and $process.ExecutablePath.StartsWith("$Runtime\", [StringComparison]::OrdinalIgnoreCase)) -or
                ($process.CommandLine -and $process.CommandLine.IndexOf($python, [StringComparison]::OrdinalIgnoreCase) -ge 0)) {
            throw "The Bilibili runtime is running. Close Codex and any manual Bilibili MCP session, then retry: $Runtime"
        }
    }
}
