param(
    [Parameter(Mandatory=$true)][string]$ProjectRoot,
    [Parameter(Mandatory=$true)][string]$AppName,
    [string]$Hotkey = "",
    [string]$LegacyAppName = ""
)
$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$Script = Join-Path $ProjectRoot "scripts\desktop_launcher.vbs"
$Icon = Join-Path $ProjectRoot "assets\desktop.ico"
if (-not (Test-Path -LiteralPath $Script) -or -not (Test-Path -LiteralPath $Icon)) {
    throw "Desktop launcher or icon is missing."
}
if ($Hotkey -and $Hotkey -notmatch '^CTRL\+(ALT|SHIFT)\+[A-Z0-9]$') {
    throw "Unsupported keyboard shortcut."
}
$Shell = New-Object -ComObject WScript.Shell
$Target = Join-Path $ProjectRoot "ClassCue-AI.exe"
$LegacyTarget = Join-Path $env:WINDIR "System32\wscript.exe"
$Programs = $Shell.SpecialFolders.Item("Programs")
$Desktop = $Shell.SpecialFolders.Item("Desktop")
$Menu = Join-Path $Programs $AppName
$Destinations = @(
    (Join-Path $Desktop "$AppName.lnk"),
    (Join-Path $Menu "$AppName.lnk")
)
function Test-OwnedShortcut($Shortcut) {
    return ($Shortcut.TargetPath -eq $Target -and -not $Shortcut.Arguments) -or
        ($Shortcut.TargetPath -eq $LegacyTarget -and $Shortcut.Arguments -eq "`"$Script`"")
}
foreach ($Destination in $Destinations) {
    if ((Test-Path -LiteralPath $Destination) -and
        -not (Test-OwnedShortcut ($Shell.CreateShortcut($Destination)))) {
        throw "An unrelated shortcut already uses this name."
    }
}
& (Join-Path $PSScriptRoot "prepare_desktop_entry.ps1") -ProjectRoot $ProjectRoot
New-Item -ItemType Directory -Force -Path $Menu | Out-Null
foreach ($Destination in $Destinations) {
    $Shortcut = $Shell.CreateShortcut($Destination)
    $Shortcut.TargetPath = $Target
    $Shortcut.Arguments = ""
    $Shortcut.WorkingDirectory = $ProjectRoot
    $Shortcut.IconLocation = "$Icon,0"
    $Shortcut.Description = $AppName
    # One registration avoids duplicate hotkey handlers for the same command.
    $Shortcut.Hotkey = if ($Destination -eq $Destinations[0]) { $Hotkey } else { "" }
    $Shortcut.Save()
}
if ($LegacyAppName -and $LegacyAppName -ne $AppName) {
    $LegacyMenu = Join-Path $Programs $LegacyAppName
    $LegacyMenuShortcut = Join-Path $LegacyMenu "$LegacyAppName.lnk"
    foreach ($Legacy in @((Join-Path $Desktop "$LegacyAppName.lnk"), $LegacyMenuShortcut)) {
        if ((Test-Path -LiteralPath $Legacy -PathType Leaf) -and
            (Test-OwnedShortcut ($Shell.CreateShortcut($Legacy)))) {
            Remove-Item -LiteralPath $Legacy
            if ($Legacy -eq $LegacyMenuShortcut -and
                -not (Get-ChildItem -LiteralPath $LegacyMenu -Force | Select-Object -First 1)) {
                [IO.Directory]::Delete($LegacyMenu)
            }
        }
    }
}
