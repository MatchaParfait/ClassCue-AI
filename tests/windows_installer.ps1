param(
    [Parameter(Mandatory=$true)][string]$Zip,
    [Parameter(Mandatory=$true)][string]$Setup
)
$ErrorActionPreference = 'Stop'
if (-not $env:CLASSCUE_TEST_RUN_DIR) { throw 'Use tests/run_validation.cjs to run this check.' }
$Shell = New-Object -ComObject WScript.Shell
$Links = @(
    (Join-Path $Shell.SpecialFolders.Item('Desktop') 'ClassCue-AI.lnk'),
    (Join-Path $Shell.SpecialFolders.Item('Programs') 'ClassCue-AI\ClassCue-AI.lnk')
)
foreach ($Link in $Links) {
    if (Test-Path -LiteralPath $Link) { throw 'Run installer validation under a clean Windows user.' }
}
$Target = Join-Path $env:CLASSCUE_TEST_RUN_DIR '安装 验收\ClassCue-AI'
$Uninstaller = Join-Path $Target 'unins000.exe'
if (Test-Path -LiteralPath $Target) { throw 'Validation target must be new.' }

function Invoke-SetupProcess($File, $SetupArguments) {
    $Process = Start-Process -FilePath (Resolve-Path -LiteralPath $File).Path -ArgumentList $SetupArguments -WindowStyle Hidden -Wait -PassThru
    if ($Process.ExitCode -ne 0) { throw "Installer process returned $($Process.ExitCode)." }
}

function Get-UnicodeShortcutFields($File) {
    # MS-SHLLINK StringData retains Unicode on runners with a non-Chinese system code page.
    $Reader = [IO.BinaryReader]::new([IO.File]::OpenRead($File))
    try {
        $HeaderSize = $Reader.ReadUInt32()
        if ($HeaderSize -ne 0x4C) { throw "Invalid Shell Link header: $File" }
        $Reader.BaseStream.Position = 0x14
        $Flags = $Reader.ReadUInt32()
        if (($Flags -band 0x80) -eq 0) { throw "Shortcut does not store Unicode strings: $File" }
        $Reader.BaseStream.Position = $HeaderSize
        if ($Flags -band 0x01) { $null = $Reader.ReadBytes($Reader.ReadUInt16()) }
        if ($Flags -band 0x02) {
            $LinkInfoStart = $Reader.BaseStream.Position
            $LinkInfoSize = $Reader.ReadUInt32()
            $Reader.BaseStream.Position = $LinkInfoStart + $LinkInfoSize
        }
        $Fields = @{}
        foreach ($Entry in ([ordered]@{ Name = 0x04; RelativePath = 0x08; WorkingDirectory = 0x10; Arguments = 0x20 }).GetEnumerator()) {
            if ($Flags -band $Entry.Value) {
                $Length = $Reader.ReadUInt16()
                $Fields[$Entry.Key] = [Text.Encoding]::Unicode.GetString($Reader.ReadBytes(2 * $Length))
            }
        }
        return $Fields
    } finally {
        $Reader.Dispose()
    }
}

try {
    Invoke-SetupProcess $Setup @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/DIR=`"$Target`"")
    Expand-Archive -LiteralPath $Zip -DestinationPath (Join-Path $env:CLASSCUE_TEST_RUN_DIR 'portable')
    $Reference = Join-Path $env:CLASSCUE_TEST_RUN_DIR 'portable'
    foreach ($File in (Get-ChildItem -LiteralPath $Reference -Recurse -Force -File)) {
        $Name = $File.FullName.Substring($Reference.Length + 1)
        $Installed = Join-Path $Target $Name
        if ((Get-FileHash -LiteralPath $File.FullName).Hash -ne (Get-FileHash -LiteralPath $Installed).Hash) {
            throw "Installer payload differs from the ZIP: $Name"
        }
    }
    $Receipt = Get-Content -LiteralPath (Join-Path $Target '.classcue-inno-registration')
    if ($Receipt.Count -ne 3 -or $Receipt[0] -ne (Get-FileHash -LiteralPath $Uninstaller).Hash -or
        $Receipt[1] -ne (Get-FileHash -LiteralPath (Join-Path $Target 'unins000.dat')).Hash -or
        $Receipt[2] -ne (Get-FileHash -LiteralPath (Join-Path $Target '.classcue-inno-uninstall.exe')).Hash) {
        throw 'Setup did not record its own generated uninstaller identities.'
    }
    foreach ($Link in $Links) {
        if (!(Test-Path -LiteralPath $Link)) { throw 'A default shortcut was not created.' }
        $Shortcut = $Shell.CreateShortcut($Link)
        $Fields = Get-UnicodeShortcutFields $Link
        $Expected = '"{0}"' -f (Join-Path $Target 'scripts\desktop_launcher.vbs')
        if ($Fields.Arguments -ne $Expected -or
            $Fields.WorkingDirectory.TrimEnd('\') -ne $Target -or
            [IO.Path]::GetFileName($Shortcut.TargetPath) -ne 'wscript.exe') {
            throw "Shortcut does not point to the chosen installation. Target: $($Shortcut.TargetPath). Arguments: $($Fields.Arguments). Working directory: $($Fields.WorkingDirectory). Expected arguments: $Expected"
        }
    }
    $Retained = @('data\library.sqlite3', 'data\settings.json', 'models\asr\fixture.bin', '.runtime\fixture\state.json')
    foreach ($Name in $Retained) {
        $File = Join-Path $Target $Name
        New-Item -ItemType Directory -Path (Split-Path -Parent $File) -Force | Out-Null
        Set-Content -LiteralPath $File -Value 'ClassCue validation fixture'
    }
    Invoke-SetupProcess $Uninstaller @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
    foreach ($Name in $Retained) {
        if ((Get-Content -Raw -LiteralPath (Join-Path $Target $Name)).Trim() -ne 'ClassCue validation fixture') {
            throw "Uninstall did not preserve $Name"
        }
    }
    foreach ($File in @($Links) + @((Join-Path $Target '.release-install.json'))) {
        if (Test-Path -LiteralPath $File) { throw 'Uninstall left a shortcut or the installation marker.' }
    }
    Write-Output 'Installer payload, Unicode destination, shortcuts and data preservation passed.'
} finally {
    if (Test-Path -LiteralPath $Uninstaller) {
        Invoke-SetupProcess $Uninstaller @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
    }
}
