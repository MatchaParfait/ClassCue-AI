param([Parameter(Mandatory=$true)][string]$Project)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$form = [Windows.Forms.Form]::new()
$form.Text = '卸载 ClassCue-AI'
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.ClientSize = [Drawing.Size]::new(570,250)
$form.Font = [Drawing.Font]::new('Microsoft YaHei UI', 10)
$choice = 12
function Button($text, $x, $y, $width) {
    $b=[Windows.Forms.Button]::new()
    $b.Text=$text
    $b.Location=[Drawing.Point]::new($x,$y)
    $b.Size=[Drawing.Size]::new($width,38)
    $form.Controls.Add($b)
    return $b
}
$title=[Windows.Forms.Label]::new()
$title.Text='彻底卸载 ClassCue-AI（推荐）'
$title.Font=[Drawing.Font]::new($form.Font, [Drawing.FontStyle]::Bold)
$title.SetBounds(22,20,520,28)
$form.Controls.Add($title)
$detail=[Windows.Forms.Label]::new()
$detail.Text="清除此副本的程序、课程数据、设置和归属可核实的本地模型。移动导入的视频可能仅存于库内；默认项目内未改动的托管学习包也会清理。请先备份，外部自选导出目录不会删除。`n`n安装位置：$Project"
$detail.SetBounds(22,55,520,92)
$form.Controls.Add($detail)
$advanced = Button '高级选项…' 22 156 145
$advanced.TabStop=$true
$keep = Button '仅卸载程序，保留课程、设置和模型' 22 200 360
$keep.Visible=$false
$cancel = Button '取消' 329 148 90
$full = Button '继续彻底卸载' 432 148 116
$form.CancelButton=$cancel
$form.AcceptButton=$full
$full.Add_Click({ $form.Tag=10; $form.Close() })
$keep.Add_Click({ $form.Tag=11; $form.Close() })
$cancel.Add_Click({ $form.Tag=12; $form.Close() })
$advanced.Add_Click({
    $keep.Visible = !$keep.Visible
    if ($keep.Visible) { $keep.Focus() }
})
$null=$form.ShowDialog()
if ($null -ne $form.Tag) { $choice=[int]$form.Tag }
$form.Dispose()
exit $choice
