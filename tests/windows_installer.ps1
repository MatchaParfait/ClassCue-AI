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
    foreach ($Link in $Links) {
        if (!(Test-Path -LiteralPath $Link)) { throw 'A default shortcut was not created.' }
        $Shortcut = $Shell.CreateShortcut($Link)
        $Expected = Join-Path $Target 'scripts\desktop_launcher.vbs'
        $Script = [IO.Path]::GetFullPath($Shortcut.Arguments.Trim('"'))
        $WorkingDirectory = [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetFullPath($Shortcut.WorkingDirectory))
        if ($Script -ne [IO.Path]::GetFullPath($Expected) -or
            $WorkingDirectory -ne [IO.Path]::GetFullPath($Target) -or
            [IO.Path]::GetFileName($Shortcut.TargetPath) -ne 'wscript.exe') {
            throw "Shortcut does not point to the chosen installation. Target: $($Shortcut.TargetPath). Arguments: $($Shortcut.Arguments). Working directory: $($Shortcut.WorkingDirectory). Expected script: $Expected"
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
