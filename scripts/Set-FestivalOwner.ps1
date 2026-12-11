param(
    [ValidateSet('Copy', 'Provision')]
    [string]$Action = 'Copy',
    [string]$Bundle
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$vault = Join-Path $projectRoot '.local\festival-owner-password.clixml'

function New-RandomHex {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
        return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    } finally {
        $rng.Dispose()
    }
}

if ($Action -eq 'Provision' -and -not (Test-Path -LiteralPath $vault)) {
    $candidate = New-RandomHex
    ConvertTo-SecureString -String $candidate -AsPlainText -Force | Export-Clixml -LiteralPath $vault
    $candidate = $null
}
if (-not (Test-Path -LiteralPath $vault)) { throw 'The owner password is unavailable for this Windows account.' }
$lockedPassword = Import-Clixml -LiteralPath $vault
$plain = [System.Net.NetworkCredential]::new('', $lockedPassword).Password
if ($plain -cnotmatch '^[a-f0-9]{64}$') { throw 'The owner password is invalid.' }

if ($Action -eq 'Copy') {
    Set-Clipboard -Value $plain
    Write-Output 'The owner password was copied to the clipboard.'
    return
}

if (-not $Bundle -or -not (Test-Path -LiteralPath $Bundle -PathType Container)) {
    throw 'Provide the linked Vercel deployment bundle.'
}
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $digest = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::ASCII.GetBytes($plain))).Replace('-', '').ToLowerInvariant()
} finally {
    $sha.Dispose()
}
$setting = $digest + '.' + (New-RandomHex)
$bundlePath = (Resolve-Path -LiteralPath $Bundle).Path
$setting | & python -B -c "import subprocess, sys; run = subprocess.run(['vercel.cmd', 'env', 'add', 'REVIEW_FESTIVAL_OWNER_SECRET', '--environment', 'production', '--sensitive', '--yes', '--cwd', sys.argv[1], '--scope', 'infra-assignment'], input=sys.stdin.buffer.read().strip() + bytes([10]), capture_output=True, timeout=45); raise SystemExit(run.returncode)" $bundlePath
if ($LASTEXITCODE -ne 0) { throw "Vercel owner configuration failed ($LASTEXITCODE)." }
Write-Output 'The owner account is configured for production.'
