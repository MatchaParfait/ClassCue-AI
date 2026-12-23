# First-run provisioning is done before a private Python may exist. Keep receipts in
# the installation. A directory created in an earlier attempt is never adopted by name.
function Get-BootstrapChecksum([string]$Value) {
    $hasher=[Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($Value))).Replace('-','').ToLowerInvariant() }
    finally { $hasher.Dispose() }
}

function Write-BootstrapProof($Step, [string]$Leaf, $Rows) {
    $target = Join-Path $Step.Ledger $Leaf
    $stream = [IO.File]::Open($target, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::Read)
    try {
        $record = [ordered]@{ schema=1; component=$Step.Key; installation=[ClassCueEntries]::FileId($ProjectRoot)
            ledger=[ClassCueEntries]::FileId($Step.Ledger); owner=$Step.Owner; directory=$Step.Directory
            self=[ClassCueEntries]::FileId($target); files=$Rows }
        $payload=($record | ConvertTo-Json -Depth 4 -Compress)
        $envelope=@{ payload=$payload; checksum=(Get-BootstrapChecksum $payload) } | ConvertTo-Json -Compress
        $bytes = [Text.Encoding]::UTF8.GetBytes($envelope)
        $stream.Write($bytes, 0, $bytes.Length); $stream.Flush($true)
    } finally { $stream.Dispose() }
}

function Read-BootstrapProof($Step, [string]$Path) {
    try {
        $id = [ClassCueEntries]::FileId($Path)
        if (!$id -or (Get-Item -LiteralPath $Path -Force).Length -gt 64MB) { return }
        $envelope = [IO.File]::ReadAllText($Path) | ConvertFrom-Json
        if ($envelope.checksum -cne (Get-BootstrapChecksum $envelope.payload)) { return }
        $row = $envelope.payload | ConvertFrom-Json
        if ($row.schema -eq 1 -and $row.component -ceq $Step.Key -and $row.installation -ceq [ClassCueEntries]::FileId($ProjectRoot) -and
            $row.ledger -ceq [ClassCueEntries]::FileId($Step.Ledger) -and $row.owner -ceq $Step.Owner -and
            $row.directory -ceq $Step.Directory -and $row.self -ceq $id) { return $row }
    } catch { return } # unknown or incomplete after power loss: do not adopt it
}

function Initialize-BootstrapInventory {
    if (!(Test-Path -LiteralPath (Join-Path $ProjectRoot '.release-install.json') -PathType Leaf) -or
        (Test-Path -LiteralPath (Join-Path $ProjectRoot '.git'))) { return $false }
    if (!('ClassCueEntries' -as [type])) {
        Add-Type -Path ([IO.Path]::Combine($PSScriptRoot, 'uninstall_entries.cs')) -ErrorAction Stop
    }
    return $true
}

function Start-BootstrapInventory([string[]]$Keys) {
    if (!(Initialize-BootstrapInventory)) { return }
    $ledger = Join-Path $RuntimeRoot 'bootstrap-receipts'
    foreach ($key in $Keys) {
        if ($key -notin @('bin','python','venv')) { throw 'Not a bootstrap component.' }
        $base = Join-Path $RuntimeRoot $key
        $owner = Join-Path $ledger "$key.owner.json"
        # Do not create a new proof for any existing directory (including a failed legacy install).
        $fresh = !(Test-Path -LiteralPath $base)
        if (!$fresh -and !(Test-Path -LiteralPath $owner -PathType Leaf)) { continue }
        if ($fresh -and (Test-Path -LiteralPath $owner)) { continue }
        if (!(Test-Path -LiteralPath $ledger)) { New-Item -ItemType Directory -Path $ledger -ErrorAction Stop | Out-Null }
        $null = [ClassCueEntries]::FileId($ledger)
        if ($fresh) { New-Item -ItemType Directory -Path $base -ErrorAction Stop | Out-Null }
        $step = [pscustomobject]@{ Key=$key; Base=$base; Ledger=$ledger; Owner=$null
            Directory=[ClassCueEntries]::FileId($base); Excluded=$null }
        if ($fresh) {
            # Bind siblings by a fresh cookie, not by a path that a user could later reuse.
            $step.Owner=[Guid]::NewGuid().ToString('N'); Write-BootstrapProof $step "$key.owner.json" @{}
        } else {
            try { $step.Owner=(([IO.File]::ReadAllText($owner) | ConvertFrom-Json).payload | ConvertFrom-Json).owner } catch { continue }
        }
        if ($step.Owner -notmatch '^[0-9a-f]{32}$' -or !(Read-BootstrapProof $step $owner) -or
            (Test-Path -LiteralPath (Join-Path $ledger "$key.done.json"))) { continue }
        $current = [ClassCueEntries]::ProvisioningFiles($base, $step.Directory)
        # A file first observed on retry could have been added by the user while the
        # installer was down. Only refresh a prior record if it still matches exactly.
        if (!$fresh) {
            foreach ($old in [IO.Directory]::GetFiles($ledger, "$key.*.json")) {
                $proof=Read-BootstrapProof $step $old
                if ($null -eq $proof) { continue }
                foreach ($item in $proof.files.PSObject.Properties) {
                    if ($current.ContainsKey($item.Name) -and $current[$item.Name] -ceq $item.Value) {
                        $null = $current.Remove($item.Name)
                    }
                }
            }
        }
        $step.Excluded=$current
        $step
    }
}

function Finish-BootstrapInventory($Steps, [bool]$Succeeded, $Published = $null) {
    foreach ($step in @($Steps)) {
        if ($null -eq $step) { continue }
        try {
            if ([ClassCueEntries]::FileId($step.Base) -cne $step.Directory -or
                !(Read-BootstrapProof $step (Join-Path $step.Ledger "$($step.Key).owner.json"))) { continue }
            $rows = [ClassCueEntries]::ProvisioningFiles($step.Base, $step.Directory)
            foreach ($known in $step.Excluded.Keys) { $null=$rows.Remove($known) }
            if ($step.Key -eq 'bin') {
                foreach ($name in @($rows.Keys)) {
                    if ($null -eq $Published -or !$Published.ContainsKey($name) -or
                        !$rows[$name].StartsWith($Published[$name]+':', [StringComparison]::Ordinal)) { $null=$rows.Remove($name) }
                }
            }
            $phase=if ($Succeeded) { 'done' } else { [Guid]::NewGuid().ToString('N') }
            Write-BootstrapProof $step "$($step.Key).$phase.json" $rows
        } catch { Write-Warning "Bootstrap ownership checkpoint was not saved: $_" }
    }
}
