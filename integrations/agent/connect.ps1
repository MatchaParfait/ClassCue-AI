param(
    [ValidateSet('Clips', 'Courses')][string]$Scope = 'Clips',
    [ValidateSet('Codex', 'DeepSeek')][string]$Client = 'Codex',
    [string]$PythonExecutable,
    [string]$NodeExecutable
)

$ErrorActionPreference = 'Stop'
$installRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$node = if ($NodeExecutable) { (Resolve-Path -LiteralPath $NodeExecutable).Path } else {
    (Get-Command node.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}
& $node -e 'if (Number(process.versions.node.split(".")[0]) < 24) process.exit(1)'
if ($LASTEXITCODE -ne 0) { throw 'ClassCue MCP 需要 Node.js 24 或更新版本。' }
if (!$PythonExecutable) {
    $PythonExecutable = @(
        (Join-Path $installRoot '.venv\Scripts\python.exe'),
        (Join-Path $installRoot '.runtime\venv\Scripts\python.exe')
    ) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (!$PythonExecutable -or !(Test-Path -LiteralPath $PythonExecutable -PathType Leaf)) {
    throw '找不到 ClassCue 的 Python。请先启动一次 ClassCue，或提供 -PythonExecutable。'
}
$mcpEntry = (Resolve-Path -LiteralPath (Join-Path $installRoot 'integrations\codex-desktop\server.bundle.mjs')).Path
$pythonPath = (Resolve-Path -LiteralPath $PythonExecutable).Path
$mode = if ($Scope -eq 'Clips') { '--clips' } else { '--courses' }
$serverName = if ($Scope -eq 'Clips') { 'classcue_clip' } else { 'classcue_courses' }
$commandJson = ConvertTo-Json -InputObject $node -Compress
$argumentsJson = ConvertTo-Json -InputObject @($mcpEntry, $mode, $pythonPath) -Compress
if ($Client -eq 'DeepSeek') {
    @"
- insert:
    - id: mcp-$serverName
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: $serverName
        transport: stdio
        command: $commandJson
        args: $argumentsJson
        toolCallTimeoutMs: 220000
"@
} else {
    @"
[mcp_servers.$serverName]
command = $commandJson
args = $argumentsJson
tool_timeout_sec = 220
"@
}
