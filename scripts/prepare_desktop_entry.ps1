param([Parameter(Mandatory=$true)][string]$ProjectRoot)
$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$Launcher = Join-Path $ProjectRoot "ClassCue-AI.exe"
if (Test-Path -LiteralPath $Launcher -PathType Leaf) { return }

# Set up a stable shortcut target before any Python environment exists.
$Compiler = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$Source = Join-Path $ProjectRoot "scripts\desktop_entry.cs"
$Icon = Join-Path $ProjectRoot "assets\desktop.ico"
$BuildDir = Join-Path $ProjectRoot (".desktop-entry-" + [Guid]::NewGuid().ToString("N"))
$Output = Join-Path $BuildDir "ClassCue-AI.exe"
New-Item -ItemType Directory -Path $BuildDir | Out-Null
try {
    & $Compiler /nologo /target:winexe /optimize+ /reference:System.Windows.Forms.dll "/win32icon:$Icon" "/out:$Output" $Source
    if ($LASTEXITCODE -ne 0) { throw "ClassCue-AI launcher compilation failed." }
    try {
        [IO.File]::Move($Output, $Launcher)
    } catch [IO.IOException] {
        if (-not (Test-Path -LiteralPath $Launcher -PathType Leaf)) { throw }
    }
} finally {
    if (Test-Path -LiteralPath $Output) { Remove-Item -LiteralPath $Output }
    [IO.Directory]::Delete($BuildDir)
}
