[CmdletBinding()]
param(
    [string]$ApiUrl = 'https://dku.kloud.zone/client/api'
)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$localDir = Join-Path $taskRoot '.local'
[void](New-Item -ItemType Directory -Path $localDir -Force)
$destination = Join-Path $localDir 'cloudstack.credentials.xml'
$apiKey = Read-Host 'CloudStack API Key (hidden)' -AsSecureString
$secretKey = Read-Host 'CloudStack Secret Key (hidden)' -AsSecureString
if ($apiKey.Length -eq 0 -or $secretKey.Length -eq 0) {
    throw 'Both keys are required. No credential file was written.'
}
[pscustomobject]@{
    ApiUrl = $ApiUrl
    ApiKey = $apiKey
    SecretKey = $secretKey
} | Export-Clixml -LiteralPath $destination
Write-Output 'Credentials saved with Windows user encryption. Values were not displayed.'
Write-Output 'You can now tell Codex: credentials saved.'
