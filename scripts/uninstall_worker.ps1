param([Parameter(Mandatory=$true)][int]$DesktopPid, [int]$LauncherPid=0, [switch]$QuietResult)
# QuietResult suppresses status dialogs on a headless desktop. It can never
# authorize an uninstall or resume: the native handshake remains mandatory.
$ErrorActionPreference = 'Stop'
# Retry.cmd may inherit its own directory as cwd. Don't keep any part of the
# recovery workspace open after this script has finished its cleanup.
Set-Location -LiteralPath ([Environment]::SystemDirectory)
[Environment]::CurrentDirectory = [Environment]::SystemDirectory
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Security
Add-Type -Path (Join-Path $PSScriptRoot 'uninstall_entries.cs')
$Utf8 = [Text.Encoding]::UTF8
$Scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
$Entropy = $Utf8.GetBytes('ClassCue-AI/uninstall/v1')
$Receipt = Join-Path $PSScriptRoot 'pending.bin'
$Ready = Join-Path $PSScriptRoot 'ready'
$Retry = Join-Path $PSScriptRoot 'Retry.cmd'
$Keep = $false
$Complete = $false
$Pins = $null
$Guard = $null
$DbLease = $null
$SetupDone = $false
$Committed = $false
$ResultMessage = $null
$ChangedWhileUninstalling = @{}
function Show($message, $buttons, $icon) {
    if ($QuietResult -or ![Environment]::UserInteractive) { [Console]::Error.WriteLine($message); return 'Cancel' }
    try {
        return [Windows.Forms.MessageBox]::Show($message, 'ClassCue-AI', $buttons, $icon,
                   [Windows.Forms.MessageBoxDefaultButton]::Button2)
    } catch { [Console]::Error.WriteLine($message); return 'Cancel' }
}
function Assert-Workspace {
    if (!$Guard -or $Record.workspaceId -ne $Guard.DirectoryId -or
        $Record.workspacePath -ine [IO.Path]::GetFullPath($PSScriptRoot)) {
        throw '恢复目录与原事务不符（CC-RECOVERY-LOCATION）。请回到原恢复目录；未修改安装。'
    }
}
function Assert-Transaction {
    Assert-Workspace
    if ([ClassCueEntries]::Identity($Root) -ne $Record.identity -or
        ![ClassCueEntries]::FileId($Marker) -or ([IO.FileInfo]$Marker).Length -gt 100 -or
        [IO.File]::ReadAllText($Marker) -ne (Split-Path -Leaf $PSScriptRoot)) {
        throw '安装目录或卸载事务已变化，未继续。'
    }
}
function Release-UnconfirmedMarker {
    if (!$Record -or !$Marker -or ![IO.File]::Exists($Marker)) { return }
    Assert-Workspace
    $pinsForMarker = [ClassCueEntries]::Pin($Root,$Record.identity)
    try {
        $id = [ClassCueEntries]::FileId($Marker)
        if (!$id) { return }
        $hasher = [Security.Cryptography.SHA256]::Create()
        try {
            $expected = [BitConverter]::ToString($hasher.ComputeHash(
                [Text.Encoding]::ASCII.GetBytes((Split-Path -Leaf $PSScriptRoot)))).Replace('-','')
        } finally { $hasher.Dispose() }
        if ([ClassCueEntries]::Hash($Marker) -ne $expected) { return } # another transaction's marker
        [ClassCueEntries]::Verified($Marker,$expected,$id,$true)
    } finally { foreach ($h in $pinsForMarker) { $h.Dispose() } }
}
function Save-Record {
    $bytes = $Utf8.GetBytes((ConvertTo-Json -InputObject $Record -Depth 8 -Compress))
    $protected = [Security.Cryptography.ProtectedData]::Protect($bytes, $Entropy, $Scope)
    [IO.File]::WriteAllBytes($Receipt + '.tmp', $protected)
    if ([IO.File]::Exists($Receipt)) {
        $old = $Receipt + '.old'
        [IO.File]::Replace($Receipt + '.tmp', $Receipt, $old)
        [IO.File]::Delete($old)
    } else { [IO.File]::Move($Receipt + '.tmp', $Receipt) }
}
# MS-SHLLINK Unicode StringData. WScript.Shell.Arguments loses Chinese path
# characters on some Windows system code pages (see existing installer QA).
function Link-Arguments($Path) {
    $r = [IO.BinaryReader]::new([IO.File]::OpenRead($Path))
    try {
        $size = $r.ReadUInt32()
        if ($size -ne 76) { return $null }
        $r.BaseStream.Position = 20
        $flags = $r.ReadUInt32()
        if (!($flags -band 128) -or !($flags -band 32)) { return $null }
        $r.BaseStream.Position = $size
        if ($flags -band 1) { $null = $r.ReadBytes($r.ReadUInt16()) }
        if ($flags -band 2) { $pos = $r.BaseStream.Position; $n=$r.ReadUInt32(); $r.BaseStream.Position=$pos+$n }
        foreach ($bit in @(4,8,16,32)) {
            if ($flags -band $bit) {
                $n=$r.ReadUInt16()
                $bytes=$r.ReadBytes(2*$n)
                if ($bit -eq 32) { return [Text.Encoding]::Unicode.GetString($bytes) }
            }
        }
        return $null
    } finally { $r.Dispose() }
}
function Owned-Links([bool]$Apply, [bool]$Capture=$false) {
    $Shell = New-Object -ComObject WScript.Shell
    $MenuRoot = $Shell.SpecialFolders.Item('Programs')
    $Desktop = $Shell.SpecialFolders.Item('Desktop')
    $SystemScript = Join-Path ([Environment]::SystemDirectory) 'wscript.exe'
    foreach ($Name in @('ClassCue-AI','课堂重点复习')) {
        $Menu = Join-Path $MenuRoot $Name
        $RemovedMenuLink = $false
        foreach ($p in @((Join-Path $Desktop ($Name + '.lnk')),(Join-Path $Menu ($Name + '.lnk')))) {
            if (![IO.File]::Exists($p)) { continue }
            [ClassCueEntries]::Visit($p, '', $false, $false, $false)
            $linkId = [ClassCueEntries]::FileId($p)
            $linkHash = [ClassCueEntries]::Hash($p)
            $link = $Shell.CreateShortcut($p)
            if ($link.TargetPath -ieq $SystemScript -and
                (Link-Arguments $p) -ieq ('"' + (Join-Path $Root 'scripts\desktop_launcher.vbs') + '"')) {
                if ($Capture) { $Record.linkIds[$p] = $linkId + "/" + $linkHash }
                elseif ($Apply) {
                    $before = if ($Record.linkIds -is [Collections.IDictionary]) { $Record.linkIds[$p] } else { $Record.linkIds.PSObject.Properties[$p].Value }
                    if ($before -ne ($linkId + "/" + $linkHash)) { continue }
                    # Replacing a link between inspection and deletion must not
                    # remove somebody else's shortcut.
                    [ClassCueEntries]::Verified($p,$linkHash,$linkId,$true)
                    if ((Split-Path -Parent $p) -ieq $Menu) { $RemovedMenuLink=$true }
                }
            }
        }
        if ($Apply -and $RemovedMenuLink) { [ClassCueEntries]::Visit($Menu, '', $false, $true, $true) }
    }
}
function Check-Setup {
    if (!$Plan.setup -or $Record.innoDone) { return }
    $key = [Microsoft.Win32.RegistryKey]::OpenBaseKey('CurrentUser','Registry64')
    try { $entry = $key.OpenSubKey('Software\Microsoft\Windows\CurrentVersion\Uninstall\ClassCue-AI_is1')
        try {
            if ($null -eq $entry) {
                if ($Record.innoStarted) {
                    $Record.innoDone = $true; Save-Record; return
                }
                throw 'Windows 安装登记已变化，未运行卸载器。'
            }
            $exe = Join-Path $Root 'unins000.exe'
            if ($entry.SubKeyCount -ne 0 -or $entry.GetValue('InstallLocation','').TrimEnd('\') -ine $Root -or
                $entry.GetValue('DisplayVersion','') -ne $Plan.setup -or
                $entry.GetValue('UninstallString','') -notin @($exe,('"' + $exe + '"'))) {
                throw 'Windows 安装登记与此副本不匹配。'
            }
        } finally { if ($null -ne $entry) { $entry.Dispose() } }
    } finally { $key.Dispose() }

}
function Entries([bool]$Apply, [bool]$SetupOnly=$false) {
    foreach ($p in $Plan.files.PSObject.Properties) {
        $isSetup = $Plan.setup -and $p.Name -in @('unins000.exe','unins000.dat','.classcue-inno-registration','.classcue-inno-uninstall.exe')
        if ($SetupOnly -and !$isSetup) { continue }
        if ($Apply -and !$SetupOnly -and $isSetup) { continue }
        $id = if ($Record.ids -is [Collections.IDictionary]) { $Record.ids[$p.Name] } else { $Record.ids.PSObject.Properties[$p.Name].Value }
        if (!$id) { continue }
        $file = [ClassCueEntries]::PathIn($Root,$p.Name)
        if ($p.Name -in $Plan.user_files) {
            if (![ClassCueEntries]::UserFile($file,[string]$p.Value,[string]$id,$Apply)) {
                $ChangedWhileUninstalling[$p.Name] = $true
            }
        } else {
            [ClassCueEntries]::Verified($file,[string]$p.Value,[string]$id,$Apply)
        }
    }
    if ($SetupOnly) { return }
    foreach ($p in $Plan.trees) {
        $items = if ($Record.treeLists -is [Collections.IDictionary]) { $Record.treeLists[$p] } else { $Record.treeLists.PSObject.Properties[$p].Value }
        $base = [ClassCueEntries]::PathIn($Root,$p)
        foreach ($member in $items) {
            $path = if (!$member.Name) { $base } else { [ClassCueEntries]::PathIn($base, $member.Name) }
            [ClassCueEntries]::MemberAt($path,[string]$member.Id,[bool]$member.Directory,$Apply)
        }
    }
}
try {
    # Ownership starts before publishing even an unarmed recovery receipt.
    # A second Resume never reads a stale snapshot or removes this helper's
    # marker/PIN while the owner is waiting, arming or applying cleanup.
    $Keep = $true  # no receipt or fixture file may be deleted without ownership
    $Guard = [ClassCueEntries]::TryLockWorkspace($PSScriptRoot)
    if (!$Guard) {
        $busy = '此卸载仍在进行。当前窗口不会修改标记或恢复记录。请返回原卸载窗口。'
        [Console]::Error.WriteLine($busy)
        if (!$QuietResult -and [Environment]::UserInteractive) {
            [void][Windows.Forms.MessageBox]::Show($busy,'ClassCue-AI','OK','Warning')
        }
        exit 3
    }
    if ($DesktopPid -gt 0) {
        if (@($Ready,$Retry,$Receipt,($Receipt+'.tmp'),($Receipt+'.old'),(Join-Path $PSScriptRoot 'armed')) |
            Where-Object { Test-Path -LiteralPath $_ }) {
            throw '此恢复目录已经有另一份事务。不会删除或覆盖它。'
        }
        $Keep = $false
        $DesktopProcess = [Diagnostics.Process]::GetProcessById($DesktopPid)
        $null = $DesktopProcess.Handle  # bind before acknowledging the *live* launcher
        $Bootloader = $null
        if ($LauncherPid -gt 0) {
            $Bootloader = [Diagnostics.Process]::GetProcessById($LauncherPid)
            $null = $Bootloader.Handle
        }
        $Plan = [Console]::In.ReadLine() | ConvertFrom-Json
        if ($Plan.protocol -ne 1) { throw '此安装的卸载清单协议不兼容，未开始清理。' }
        $Root = [string]$Plan.root
        $Record = [pscustomobject]@{ identity=[ClassCueEntries]::Identity($Root); workspaceId=$Guard.DirectoryId;
            workspacePath=[IO.Path]::GetFullPath($PSScriptRoot); plan=$Plan; innoStarted=$false; innoDone=$false; armed=$false; cleaned=$false; ids=@{}; treeLists=@{}; dirIds=@{}; linkIds=@{} }
        $Marker = Join-Path $Root '.classcue-uninstall-pending'
        Check-Setup
        Owned-Links $false $true
        foreach ($p in $Plan.files.PSObject.Properties) {
            $Record.ids[$p.Name] = [ClassCueEntries]::FileId([ClassCueEntries]::PathIn($Root,$p.Name))
        }
        foreach ($item in $Plan.trees) {
            $base = [ClassCueEntries]::PathIn($Root,$item)
            $Record.treeLists[$item] = [ClassCueEntries]::Snapshot($base,[ClassCueEntries]::FileId($base))
        }
        foreach ($dir in $Plan.dirs) {
            $Record.dirIds[$dir] = [ClassCueEntries]::FileId([ClassCueEntries]::PathIn($Root,$dir))
        }
        Save-Record
        [IO.File]::WriteAllText($Retry, '@"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0uninstall_worker.ps1" 0',[Text.Encoding]::ASCII)
        [IO.File]::WriteAllText($Ready,'ready')
        $final = [Console]::In.ReadLine()
        if (!$final -or [Console]::In.ReadLine() -ne 'CONFIRM') { return }
        Assert-Transaction
        $Plan = $final | ConvertFrom-Json
        if ($Plan.root -cne $Root -or $Plan.marker -cne $Record.plan.marker -or
            $Plan.protocol -ne 1 -or $Plan.complete -ne $Record.plan.complete -or $Plan.setup -ne $Record.plan.setup) { throw '最终发行身份发生变化。' }
        $Record.plan = $Plan
        $Keep = $true
        $Record.armed=$true; Save-Record
        $Committed = $true
        [IO.File]::WriteAllText((Join-Path $PSScriptRoot 'armed'),'armed')
        if (!$DesktopProcess.WaitForExit(120000)) { throw '桌面尚未退出；没有开始卸载。' }
        $DesktopProcess.Dispose()
        if ($Bootloader) {
            if (!$Bootloader.WaitForExit(120000)) { throw '卸载界面还没有退出，没有开始删除。' }
            $Bootloader.Dispose()
        }
    } else {
        $Keep = $true
        # Always read after obtaining the same guard as the original worker.
        $raw = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($Receipt), $Entropy,$Scope)
        $Record = ConvertFrom-Json ($Utf8.GetString($raw))
        Assert-Workspace
        $Plan = $Record.plan; $Root = [string]$Plan.root
        if ($Plan.protocol -ne 1) { throw '此安装的卸载清单协议不兼容，未继续清理。' }
        $Marker = Join-Path $Root '.classcue-uninstall-pending'
        $Keep = $true
        if (!$Record.cleaned) { Assert-Transaction }
        if (!$Record.armed) {
            if ((Show "上次卸载未获准执行，没有删除文件。要取消待处理事务并恢复正常启动吗？" YesNo Warning) -eq 'Yes') {
                Assert-Transaction
                Release-UnconfirmedMarker; $Keep=$false
            }
            return
        }
        $mode = if ($Plan.complete) { '彻底卸载' } else { '保留资料的卸载' }
        if ((Show "是否继续先前确认的${mode}？`n$Root" YesNo Warning) -ne 'Yes') { return }
    }
    if ($Record.cleaned -and ![IO.File]::Exists($Marker)) {
        # Files were already committed. Never touch a recreated installation.
        if ([IO.Directory]::Exists($Root) -and [ClassCueEntries]::Identity($Root) -eq $Record.identity) {
            [ClassCueEntries]::Visit($Root,'',$false,$true,$true)
        }
        $Keep = $false; return
    }
    do {
        try {
            $Pins = [ClassCueEntries]::Pin($Root,$Record.identity)
            Assert-Transaction
            foreach ($lease in @('.runtime/desktop_instance.lock','.runtime/frontend_start.lock','.runtime/updates/install.lock','data/library/.project.db.backend.lock')) {
                $p = [ClassCueEntries]::PathIn($Root,$lease)
                if ([IO.File]::Exists($p)) { $f=[IO.File]::Open($p,'Open','ReadWrite','None'); $f.Dispose() }
            }
            $dbLeasePath = [ClassCueEntries]::PathIn($Root,'data/library/.project.db.backend.lock')
            if ($Plan.files.PSObject.Properties['data/library/project.db'] -and
                [IO.File]::Exists([ClassCueEntries]::PathIn($Root,'data/library/project.db'))) {
                $DbLease = [ClassCueEntries]::Lease($dbLeasePath)
                $dbLeaseId = [ClassCueEntries]::FileId($dbLeasePath)
            }
            Check-Setup
            Owned-Links $false
            # Preflight identity, links, content and foreign shortcut ownership *before* Inno.
            Entries $false
            Entries $true
            Owned-Links $true
            if ($Plan.setup -and !$Record.innoDone) {
                # Our Setup creates exactly one current-user key. Recheck its
                # target before removing it, never recurse or affect other apps.
                Check-Setup
                $Record.innoStarted = $true; Save-Record
                $reg = [Microsoft.Win32.RegistryKey]::OpenBaseKey('CurrentUser','Registry64')
                try {
                    $parentKey = $reg.OpenSubKey('Software\Microsoft\Windows\CurrentVersion\Uninstall',$true)
                    try { $parentKey.DeleteSubKey('ClassCue-AI_is1',$false) }
                    finally { $parentKey.Dispose() }
                } finally { $reg.Dispose() }
                $Record.innoDone = $true; Save-Record
            }
            Entries $true $true  # keep the native exit path until other cleanup has passed
            if ($DbLease) {
                $DbLease.Dispose(); $DbLease=$null
                # When an existing lock was also listed as a managed file,
                # closing the lease may already have removed it.
                [ClassCueEntries]::Verified($dbLeasePath,'',$dbLeaseId,$true)
            }
            foreach ($dir in $Plan.dirs) {
                $dirId = if ($Record.dirIds -is [Collections.IDictionary]) { $Record.dirIds[$dir] } else { $Record.dirIds.PSObject.Properties[$dir].Value }
                if ($dirId) { [ClassCueEntries]::MemberAt([ClassCueEntries]::PathIn($Root,$dir),[string]$dirId,$true,$true) }
            }
            Assert-Transaction
            $Record.cleaned = $true; Save-Record
            [ClassCueEntries]::Visit($Marker, '', $false, $false, $true)
            $left = @([IO.Directory]::EnumerateFileSystemEntries($Root))
            foreach ($h in $Pins) { $h.Dispose() }; $Pins = $null
            if (!$left.Count -and [ClassCueEntries]::Identity($Root) -eq $Record.identity) {
                [ClassCueEntries]::Visit($Root,'',$false,$true,$true)
            }
            $Complete=$true; $Keep=$false
            $message = if ($Plan.complete) { '此安装已经卸载。' } else { '程序已经卸载，课程、设置、模型和学习包已保留。' }
            if ($left.Count) { $message += "`n以下未能证明独占归属的内容已保留：`n" + (($left | Select-Object -First 15) -join "`n") }
            $specific = @((@($Plan.retained) + @($ChangedWhileUninstalling.Keys)) | Sort-Object -Unique | Where-Object { $_ -and (Test-Path -LiteralPath ([ClassCueEntries]::PathIn($Root,$_))) })
            if ($specific.Count) { $message += "`n需自行复核的位置：`n" + ($specific -join "`n") }
            if ($Plan.external) { $message += "`n保留的外置位置：`n" + ($Plan.external -join "`n") }
            $ResultMessage = $message
        } catch {
            [Console]::Error.WriteLine($_.Exception.Message)
            if ($DbLease) { $DbLease.Dispose(); $DbLease=$null }
            if ($Pins) { foreach ($h in $Pins) { $h.Dispose() }; $Pins = $null }
            if ((Show ("卸载尚未完成。`n" + $_.Exception.Message + "`n解除占用后可重试；取消不会撤回已删除的文件。稍后继续：`n" + $Retry) RetryCancel Warning) -ne 'Retry') { break }
        }
    } until ($Complete)
    if (!$Complete) { exit 2 }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    if ($Keep -and !$QuietResult -and [Environment]::UserInteractive) {
        [void][Windows.Forms.MessageBox]::Show(("卸载尚未完成。`n"+$_.Exception.Message+"`n请在关闭应用后运行：`n"+$Retry),'ClassCue-AI','OK','Warning')
    }
    exit 1
} finally {
    if ($DbLease) { $DbLease.Dispose() }
    if ($Pins) { foreach ($h in $Pins) { $h.Dispose() } }
    try {
        if (!$Keep -and !$Committed -and $DesktopPid -gt 0) {
            try { Release-UnconfirmedMarker }
            catch {
                # Uncertain ownership: keep the DPAPI receipt and Retry.cmd.
                $Keep = $true
                [Console]::Error.WriteLine($_.Exception.Message)
            }
        }
        if (!$Keep -and $Guard) {
            # Make the receipt impossible to replay while we still own the
            # mutex. The mutex never creates, opens or deletes a disk file.
            foreach ($f in @($Receipt,($Receipt+'.tmp'),($Receipt+'.old'),$Retry,$Ready,
                             (Join-Path $PSScriptRoot 'armed'),(Join-Path $PSScriptRoot 'uninstall_entries.cs'),$PSCommandPath)) {
                if ([IO.File]::Exists($f)) {
                    try {
                        $id = [ClassCueEntries]::FileId($f)
                        if ($id) { [ClassCueEntries]::Verified($f,'',$id,$true) }
                    } catch { [Console]::Error.WriteLine($_.Exception.Message) }
                }
            }
        }
    } finally {
        if ($Guard) { $Guard.Dispose() }
    }
    if (!$Keep -and ![IO.Directory]::EnumerateFileSystemEntries($PSScriptRoot).GetEnumerator().MoveNext()) {
        try { [IO.Directory]::Delete($PSScriptRoot) } catch [IO.IOException] { }
        try { [IO.Directory]::Delete((Split-Path -Parent $PSScriptRoot)) } catch [IO.IOException] { }
    }
}

# The final notice is not a transaction step. All program and recovery-file
# cleanup is finished before the user can leave this information box open.
if ($Complete -and $ResultMessage) {
    if (!$QuietResult -and [Environment]::UserInteractive) {
        try { [void][Windows.Forms.MessageBox]::Show($ResultMessage,'ClassCue-AI','OK','Information') }
        catch { [Console]::Out.WriteLine($ResultMessage) }
    } else { [Console]::Out.WriteLine($ResultMessage) }
}
