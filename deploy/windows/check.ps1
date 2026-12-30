<#
.SYNOPSIS
  Shows whether the Activity Voice Assistant server is healthy: services, models, https, disk, recent log lines.
  powershell -ExecutionPolicy Bypass -File C:\ActivityAssistant\deploy\windows\check.ps1
#>
[CmdletBinding()]
param(
    [string]$InstallDir = ""
)
$ErrorActionPreference = "Continue"
if (-not $InstallDir) { $InstallDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path }
$EnvFile = Join-Path $InstallDir "backend\.env"
$OptionsFile = Join-Path $InstallDir "install-options.json"
$Port = 8000; $WebPort = 5080; $Domain = ""
if (Test-Path $OptionsFile) {
    $o = Get-Content $OptionsFile -Raw | ConvertFrom-Json
    if ($o.Port) { $Port = [int]$o.Port }
    if ($o.WebPort) { $WebPort = [int]$o.WebPort }
    if ($o.Domain) { $Domain = $o.Domain }
}
$problems = 0

function Get-EnvValue([string]$key) {
    if (-not (Test-Path $EnvFile)) { return "" }
    foreach ($line in [IO.File]::ReadAllLines($EnvFile)) {
        if ($line -match "^\s*$([regex]::Escape($key))\s*=(.*)$") { return $Matches[1].Trim() }
    }
    return ""
}
function Write-Ok([string]$t) { Write-Host "  OK    $t" -ForegroundColor Green }
function Write-Bad([string]$t) { Write-Host "  FAIL  $t" -ForegroundColor Red; $script:problems++ }
function Write-Info([string]$t) { Write-Host "        $t" }

Write-Host "Activity Voice Assistant - health check ($InstallDir)"
if (Test-Path (Join-Path $InstallDir "VERSION.txt")) { Write-Info ("Version: " + (Get-Content (Join-Path $InstallDir "VERSION.txt") -TotalCount 1)) }

Write-Host "`nServices"
foreach ($name in @("ActivityAssistant", "ActivityAssistantWeb", "Ollama", "Caddy")) {
    $s = Get-Service -Name $name -ErrorAction SilentlyContinue
    if (-not $s) { Write-Info "$name : not installed as a service" }
    elseif ($s.Status -eq "Running") { Write-Ok "$name is running" }
    else { Write-Bad "$name is $($s.Status)" }
}

Write-Host "`nBackend (http://127.0.0.1:$Port)"
try {
    $h = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 5
    Write-Ok "answers; meetings being recorded now: $($h.meetings_recording)"
    $p = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/providers/health" -TimeoutSec 30
    if ($p.ready) { Write-Ok "ready to take voice requests" } else { Write-Bad "not ready (see below)" }
    foreach ($part in @("speech", "llm", "tts")) {
        $v = $p.$part
        if ($null -eq $v) { continue }
        $line = "$part : " + ($v | ConvertTo-Json -Depth 4 -Compress)
        if ($v.ok) { Write-Ok $line } else { Write-Bad $line }
    }
}
catch { Write-Bad "no answer ($($_.Exception.Message)). Log: data\logs\service.log" }

Write-Host "`nWeb screen (http://127.0.0.1:$WebPort)"
try {
    $w = Invoke-RestMethod -Uri "http://127.0.0.1:$WebPort/frontend/health" -TimeoutSec 10
    Write-Ok "answers and reaches the backend ($($w.backend_ms) ms)"
}
catch {
    $code = $null
    if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
    if ($code -eq 503) { Write-Bad "answers, but cannot reach the backend on 127.0.0.1:$Port" }
    else { Write-Bad "no answer ($($_.Exception.Message)). Log: data\logs\web.log" }
}

try {
    $tags = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 5
    $want = Get-EnvValue "OLLAMA_MODEL"
    $have = @($tags.models | ForEach-Object { $_.name })
    if ($want -and ($have -contains $want -or $have -contains "$want`:latest")) { Write-Ok "Ollama has $want" }
    else { Write-Bad "Ollama model '$want' is not pulled (have: $($have -join ', ')). Run: ollama pull $want" }
}
catch { Write-Bad "Ollama does not answer on 127.0.0.1:11434" }

if ($Domain) {
    Write-Host "`nhttps (https://$Domain)"
    try {
        $r = Invoke-RestMethod -Uri "https://$Domain/api/health" -TimeoutSec 10
        if ($r.ok) { Write-Ok "https://$Domain/api/health answers" }
        $page = Invoke-WebRequest -UseBasicParsing -Uri "https://$Domain/" -TimeoutSec 10
        if ($page.Content -match 'id="activity-form"') { Write-Ok "https://$Domain/ shows the web screen" }
        else { Write-Bad "https://$Domain/ does not show the web screen (is the Caddyfile up to date?)" }
    }
    catch {
        $code = $null
        if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
        if ($code -eq 401) { Write-Ok "https://$Domain answers and asks for the password (access control is on)" }
        else { Write-Bad "https://$Domain/api/health: $($_.Exception.Message). Check DNS, the certificate and data\logs\caddy.log (from inside some networks the server cannot reach its own public name; then test from a PC)." }
    }
}

Write-Host "`nSettings"
$origin = Get-EnvValue "ALLOWED_ORIGINS"
if ($origin) { Write-Info "ALLOWED_ORIGINS = $origin" } else { Write-Bad "ALLOWED_ORIGINS is not set in backend\.env" }

Write-Host "`nDisk"
$paths = @($InstallDir, (Get-EnvValue "DATABASE_PATH"), (Get-EnvValue "MEETINGS_DIR")) | Where-Object { $_ }
$drives = $paths | ForEach-Object { [IO.Path]::GetPathRoot([IO.Path]::GetFullPath($_)) } | Sort-Object -Unique
foreach ($d in $drives) {
    $info = New-Object System.IO.DriveInfo($d)
    $gb = [math]::Round($info.AvailableFreeSpace / 1GB, 1)
    if ($gb -lt 5) { Write-Bad "$d $gb GB free (meeting audio needs about 115 MB per hour)" } else { Write-Ok "$d $gb GB free" }
}

$db = Get-EnvValue "DATABASE_PATH"
if ($db) {
    $log = Join-Path (Split-Path $db -Parent) "logs\service.log"
    if (Test-Path $log) {
        Write-Host "`nLast lines of $log"
        Get-Content $log -Tail 15 | ForEach-Object { Write-Info $_ }
    }
}

Write-Host ""
if ($problems -eq 0) { Write-Host "All checks passed." -ForegroundColor Green } else { Write-Host "$problems problem(s) found." -ForegroundColor Red; exit 1 }
