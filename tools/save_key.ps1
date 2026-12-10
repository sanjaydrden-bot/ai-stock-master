param([string]$Name)
# Clipboard mein copy ki hui key ko .env file mein $Name ke naam se save karta hai.
$v = (Get-Clipboard -Raw)
if ($null -eq $v -or $v.Trim() -eq "") {
    Write-Host "Clipboard khaali hai. Pehle key/token copy karein, phir dobara chalayein."
    exit 1
}
$v = $v.Trim()
$f = Join-Path (Split-Path $PSScriptRoot -Parent) ".env"
$lines = @()
if (Test-Path $f) { $lines = @(Get-Content $f | Where-Object { $_ -notmatch "^$Name=" }) }
$lines = @("$Name=$v") + $lines
Set-Content -Path $f -Value $lines -Encoding ascii
$start = $v.Substring(0, [Math]::Min(6, $v.Length))
Write-Host "$Name save ho gaya (shuruaat: $start...)."
