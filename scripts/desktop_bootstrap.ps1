param([switch]$HiddenLauncher)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (Test-Path -LiteralPath (Join-Path $ProjectRoot '.classcue-uninstall-pending')) { throw 'ClassCue-AI uninstall is pending.' }
$Hasher = [Security.Cryptography.SHA256]::Create()
$Hash = [BitConverter]::ToString($Hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($ProjectRoot.ToLowerInvariant()))).Replace("-", "")
$Hasher.Dispose()
$Mutex = New-Object Threading.Mutex($false, "Local\ClassroomBootstrap-$($Hash.Substring(0,12))")
try { $OwnsBootstrap = $Mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $OwnsBootstrap = $true }
if (-not $OwnsBootstrap) { $Mutex.Dispose(); exit 0 }
$Runtime = Join-Path $ProjectRoot ".runtime"
$LogDirectory = Join-Path $Runtime "logs"
New-Item -ItemType Directory -Force -Path $LogDirectory | Out-Null

$script:Scene = $null
$script:Artwork = $null
$script:StartupFailed = $false
$script:CardBounds = [Drawing.Rectangle]::Empty
$Paper = [Drawing.ColorTranslator]::FromHtml("#fbf8ef")
$Ink = [Drawing.ColorTranslator]::FromHtml("#243a30")
$Text = [Drawing.ColorTranslator]::FromHtml("#415a4d")
$Accent = [Drawing.ColorTranslator]::FromHtml("#347251")
$Track = [Drawing.ColorTranslator]::FromHtml("#dbe5d8")
$ErrorInk = [Drawing.ColorTranslator]::FromHtml("#9f3636")
if ([Windows.Forms.SystemInformation]::HighContrast) {
    $Paper = [Drawing.SystemColors]::Window
    $Ink = $Text = $ErrorInk = [Drawing.SystemColors]::WindowText
    $Accent = [Drawing.SystemColors]::Highlight
    $Track = [Drawing.SystemColors]::ButtonFace
}

$Form = New-Object Windows.Forms.Form
$Form.Text = "ClassCue-AI"
$Form.Size = New-Object Drawing.Size(1280, 850)
$Form.MinimumSize = New-Object Drawing.Size(800, 600)
$Form.StartPosition = "CenterScreen"
$Form.BackColor = if ([Windows.Forms.SystemInformation]::HighContrast) { $Paper } else {
    [Drawing.ColorTranslator]::FromHtml("#edf2e9")
}
try { $Form.Icon = New-Object Drawing.Icon((Join-Path $ProjectRoot "assets\desktop.ico")) } catch {}

$Brand = New-Object Windows.Forms.Label
$Brand.AutoSize = $true
$Brand.BackColor = $Paper
$Brand.ForeColor = $Ink
$Brand.Padding = New-Object Windows.Forms.Padding(13, 8, 13, 9)
$Brand.Font = New-Object Drawing.Font("Segoe UI", 14, [Drawing.FontStyle]::Bold)
$Brand.Text = "ClassCue-AI"
$Form.Controls.Add($Brand)

$Caption = New-Object Windows.Forms.Label
$Caption.BackColor = $Paper
$Caption.ForeColor = $Ink
$Caption.Font = New-Object Drawing.Font("Microsoft YaHei UI", 15, [Drawing.FontStyle]::Bold)
$Form.Controls.Add($Caption)
$Label = New-Object Windows.Forms.Label
$Label.BackColor = $Paper
$Label.ForeColor = $Text
$Label.Font = New-Object Drawing.Font("Microsoft YaHei UI", 10.5)
$Label.Text = "正在启动 ClassCue-AI…"
$Form.Controls.Add($Label)
$Activity = New-Object Windows.Forms.Panel
$Activity.BackColor = $Track
$Form.Controls.Add($Activity)
$Pulse = New-Object Windows.Forms.Panel
$Pulse.BackColor = $Accent
$Pulse.Size = New-Object Drawing.Size(20, 3)
$Activity.Controls.Add($Pulse)

$Retry = New-Object Windows.Forms.Button
$Retry.Text = "重试启动"
$Retry.Size = New-Object Drawing.Size(100, 34)
$Retry.Visible = $false
$Form.Controls.Add($Retry)
$Logs = New-Object Windows.Forms.Button
$Logs.Text = "查看日志"
$Logs.Size = New-Object Drawing.Size(100, 34)
$Logs.Visible = $false
$Form.Controls.Add($Logs)
$Logs.Add_Click({ Start-Process notepad.exe -ArgumentList "`"$(Join-Path $LogDirectory 'desktop-prepare-error.log')`"" })

function Update-Layout {
    $Edge = 24
    $Inset = 16
    $Width = [int][Math]::Min(400, $Form.ClientSize.Width - 2 * $Edge)
    $TextWidth = $Width - 2 * $Inset
    $CaptionHeight = 0
    $Brand.Location = New-Object Drawing.Point($Edge, $Edge)
    $Caption.Visible = [bool]$Caption.Text
    if ($Caption.Text) {
        $CaptionHeight = [Windows.Forms.TextRenderer]::MeasureText($Caption.Text, $Caption.Font,
            (New-Object Drawing.Size($TextWidth, 0)), [Windows.Forms.TextFormatFlags]::WordBreak).Height
    }
    $StatusHeight = [Windows.Forms.TextRenderer]::MeasureText($Label.Text, $Label.Font,
        (New-Object Drawing.Size($TextWidth, 0)), [Windows.Forms.TextFormatFlags]::WordBreak).Height + 4
    $CaptionBlock = if ($CaptionHeight) { $CaptionHeight + 5 } else { 0 }
    $ActionHeight = if ($script:StartupFailed) { $Retry.Height } else { 3 }
    $CardHeight = 14 + $CaptionBlock + $StatusHeight + 8 + $ActionHeight + 14
    $CardTop = $Form.ClientSize.Height - $CardHeight - $Edge
    $script:CardBounds = New-Object Drawing.Rectangle($Edge, $CardTop, $Width, $CardHeight)
    $Left = $Edge + $Inset
    $Top = $CardTop + 14
    if ($CaptionHeight) { $Caption.SetBounds($Left, $Top, $TextWidth, $CaptionHeight) }
    $Top += $CaptionBlock
    $Label.SetBounds($Left, $Top, $TextWidth, $StatusHeight)
    $Top += $StatusHeight + 8
    $Activity.Visible = -not $script:StartupFailed
    if ($script:StartupFailed) {
        $Retry.Location = New-Object Drawing.Point($Left, $Top)
        $Logs.Location = New-Object Drawing.Point(($Left + 110), $Top)
    } else {
        $Activity.SetBounds($Left, $Top, 80, 3)
    }
    $Form.Invalidate()
}

# Draw the selected image behind the controls with the same crop as the WebView.
$Form.Add_Paint({
    param($Sender, $EventArgs)
    if ($script:Artwork) {
        $Width = $Form.ClientSize.Width
        $Height = $Form.ClientSize.Height
        $Scale = [Math]::Max($Width / $script:Artwork.Width, $Height / $script:Artwork.Height)
        $DrawWidth = [int][Math]::Ceiling($script:Artwork.Width * $Scale)
        $DrawHeight = [int][Math]::Ceiling($script:Artwork.Height * $Scale)
        $EventArgs.Graphics.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBilinear
        $EventArgs.Graphics.DrawImage($script:Artwork, [int](($Width - $DrawWidth) / 2),
            [int](($Height - $DrawHeight) / 2), $DrawWidth, $DrawHeight)
    }
    $EventArgs.Graphics.FillRectangle($PaperBrush, $script:CardBounds)
})
$PaperBrush = New-Object Drawing.SolidBrush($Paper)
$Form.Add_Resize({ Update-Layout })
Update-Layout

function Load-StartupArtwork {
    try {
        $ArtRoot = Join-Path $ProjectRoot "assets\startup"
        $Manifest = Get-Content -LiteralPath (Join-Path $ArtRoot "scenes.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        $Candidates = @($Manifest.scenes | Where-Object {
            $_.id -cmatch '^[a-z0-9][a-z0-9-]{0,63}$' -and
            $_.file -cmatch '^[a-z0-9][a-z0-9-]{0,63}\.jpg$' -and
            $_.background -match '^#[0-9a-fA-F]{6}$' -and
            (Test-Path -LiteralPath (Join-Path $ArtRoot $_.file))
        })
        $Previous = $null
        try { $Previous = Get-Content -LiteralPath (Join-Path $Runtime "startup-scene.json") -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
        while ($Candidates.Count -gt 0 -and -not $script:Artwork) {
            $Alternatives = @($Candidates | Where-Object { $_.id -ne $Previous.id })
            $Pool = if ($Alternatives.Count -gt 0) { $Alternatives } else { $Candidates }
            $Candidate = $Pool | Get-Random
            $Candidates = @($Candidates | Where-Object { $_.id -ne $Candidate.id })
            try {
                $ImagePath = Join-Path $ArtRoot $Candidate.file
                if ((Get-Item -LiteralPath $ImagePath).Length -gt 1048576) { continue }
                $SourceArtwork = [Drawing.Image]::FromFile($ImagePath)
                try { $script:Artwork = New-Object Drawing.Bitmap($SourceArtwork) } finally { $SourceArtwork.Dispose() }
                $script:Scene = $Candidate
                $env:CLASSROOM_STARTUP_SCENE = $script:Scene.id
            } catch {}
        }
    } catch {}
    if ($script:Scene) {
        $Caption.Text = $script:Scene.caption
        Update-Layout
    }
}

$Timer = New-Object Windows.Forms.Timer
$Timer.Interval = 250
$script:Preparation = $null
$script:Desktop = $null
$script:Launching = $false

function Show-Failure([string]$Message) {
    $Timer.Stop()
    $script:Launching = $false
    $script:StartupFailed = $true
    $Label.Text = $Message
    $Label.ForeColor = $ErrorInk
    $Retry.Visible = $true
    $Logs.Visible = $true
    Update-Layout
}

function Begin-Preparation {
    $script:StartupFailed = $false
    $Retry.Visible = $false
    $Logs.Visible = $false
    $Label.ForeColor = $Text
    $Label.Text = "正在检查桌面环境和页面…"
    Update-Layout
    try {
        $script:Preparation = Start-Process powershell.exe -WindowStyle Hidden -PassThru -ArgumentList @(
            "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", "`"$(Join-Path $PSScriptRoot 'prepare_desktop.ps1')`""
        ) -RedirectStandardOutput (Join-Path $LogDirectory "desktop-prepare.log") -RedirectStandardError (Join-Path $LogDirectory "desktop-prepare-error.log")
        # Open the handle before a fast preparation process can exit.
        $null = $script:Preparation.Handle
        $Timer.Start()
    } catch {
        Show-Failure "桌面准备未能开始，请查看日志后重试。"
    }
}

function Test-DesktopWindow {
    $Response = $null
    $Reader = $null
    try {
        $State = Get-Content -LiteralPath (Join-Path $Runtime "desktop_instance.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($State.service -ne "classroom-desktop" -or $State.port -lt 1 -or $State.port -gt 65535) { return $false }
        $Request = [Net.HttpWebRequest]::Create("http://127.0.0.1:$($State.port)/command")
        $Request.Proxy = $null
        $Request.Timeout = 500
        $Request.ReadWriteTimeout = 500
        $Request.Method = "POST"
        $Request.ContentType = "application/json"
        $Request.Headers["Authorization"] = "Bearer $($State.token)"
        $Payload = [Text.Encoding]::UTF8.GetBytes('{"action":"status"}')
        $Request.ContentLength = $Payload.Length
        $Stream = $Request.GetRequestStream()
        try { $Stream.Write($Payload, 0, $Payload.Length) } finally { $Stream.Dispose() }
        $Response = $Request.GetResponse()
        $Reader = New-Object IO.StreamReader($Response.GetResponseStream())
        $Status = $Reader.ReadToEnd() | ConvertFrom-Json
        return [bool]$Status.window_ready
    } catch {
        return $false
    } finally {
        if ($Reader) { $Reader.Dispose() }
        if ($Response) { $Response.Dispose() }
    }
}

$Retry.Add_Click({ Begin-Preparation })
$FirstFrame = New-Object Windows.Forms.Timer
$FirstFrame.Interval = 1
$FirstFrame.Add_Tick({
    $FirstFrame.Stop()
    if ($HiddenLauncher) {
        # WScript's SW_HIDE can also suppress the first ShowWindow for this form.
        $Form.Hide()
        $Form.Show()
    }
    # Paint confirmation before decoding the artwork or starting any preparation.
    $Form.Refresh()
    Load-StartupArtwork
    Begin-Preparation
    try {
        Add-Type -AssemblyName PresentationFramework
        if ([Windows.SystemParameters]::ClientAreaAnimation) { $Motion.Start() }
    } catch {
        # Keep the indicator static if the Windows animation setting is unavailable.
    }
})
$Motion = New-Object Windows.Forms.Timer
$Motion.Interval = 38
$Clock = [Diagnostics.Stopwatch]::StartNew()
$Motion.Add_Tick({
    if ($script:StartupFailed) { return }
    $Phase = ($Clock.ElapsedMilliseconds % 1360) / 1360.0
    $Pulse.Left = [int](30 - 30 * [Math]::Cos(2 * [Math]::PI * $Phase))
})
$Form.Add_Shown({ $FirstFrame.Start() })
$Form.Add_FormClosing({
    param($Sender, $EventArgs)
    if (($script:Preparation -and -not $script:Preparation.HasExited) -or
        ($script:Launching -and -not $script:Desktop.HasExited)) {
        $EventArgs.Cancel = $true
        $Label.Text = "正在准备应用，请等待本次准备结束后再关闭。"
        Update-Layout
    }
})
$Timer.Add_Tick({
    if ($script:Launching) {
        if (Test-DesktopWindow) {
            $Timer.Stop()
            $script:Launching = $false
            $Form.Close()
        } elseif ($script:Desktop.HasExited -or [DateTime]::UtcNow -gt $script:WindowDeadline) {
            Show-Failure "桌面窗口未能打开，请查看日志后重试。"
        }
        return
    }
    if (-not $script:Preparation.HasExited) { return }
    $script:Preparation.WaitForExit()
    if ($script:Preparation.ExitCode -ne 0) {
        Show-Failure "桌面准备未完成，请检查网络与日志后重试。`n源码版首次构建页面需要 Node.js。"
        return
    }
    try {
        $Config = Get-Content -LiteralPath (Join-Path $Runtime "desktop_ready.json") -Raw -Encoding UTF8 | ConvertFrom-Json
        $script:Desktop = Start-Process -FilePath $Config.host -WorkingDirectory $ProjectRoot -PassThru -ArgumentList "--desktop"
        $null = $script:Desktop.Handle
        $script:Launching = $true
        $script:WindowDeadline = [DateTime]::UtcNow.AddSeconds(60)
        $Label.Text = "正在打开视频库…"
        Update-Layout
    } catch {
        Show-Failure "桌面窗口未能启动，请查看日志后重试。"
    }
})
try {
    [Windows.Forms.Application]::Run($Form)
} finally {
    $Timer.Dispose()
    $FirstFrame.Dispose()
    $Motion.Dispose()
    $Form.Dispose()
    $PaperBrush.Dispose()
    if ($script:Artwork) { $script:Artwork.Dispose() }
    $Mutex.ReleaseMutex()
    $Mutex.Dispose()
}
