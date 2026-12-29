<#
.SYNOPSIS
  Backs up saved activities, attachments and meeting notes. Keeps 14 days (-KeepDays).
  Meeting audio (large) is mirrored to <Destination>\meeting-audio instead of being copied every night.

  One-off:            powershell -ExecutionPolicy Bypass -File C:\ActivityAssistant\deploy\windows\backup.ps1 -Destination E:\Backups\ActivityAssistant
  Every night 02:30:  ... backup.ps1 -Destination E:\Backups\ActivityAssistant -Register     (as Administrator)

  Put the destination on another disk, and copy it off the server regularly.
#>
[CmdletBinding()]
param(
    [string]$Destination = "",
    [string]$InstallDir = "",
    [int]$KeepDays = 14,
    [switch]$Register
)
$ErrorActionPreference = "Stop"
if (-not $InstallDir) { $InstallDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path }
if (-not $Destination) { $Destination = Join-Path $InstallDir "backups" }
$Backend = Join-Path $InstallDir "backend"
$EnvFile = Join-Path $Backend ".env"
$Python = Join-Path $Backend ".venv\Scripts\python.exe"

function Get-EnvPath([string]$key, [string]$default) {
    $value = ""
    if (Test-Path $EnvFile) {
        foreach ($line in [IO.File]::ReadAllLines($EnvFile)) {
            if ($line -match "^\s*$([regex]::Escape($key))\s*=(.*)$") { $value = $Matches[1].Trim() }
        }
    }
    if (-not $value) { $value = $default }
    if (-not [IO.Path]::IsPathRooted($value)) { $value = Join-Path $Backend $value }   # same rule as the backend
    return [IO.Path]::GetFullPath($value)
}

if ($Register) {
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument (
        "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Destination `"$Destination`" -InstallDir `"$InstallDir`" -KeepDays $KeepDays")
    $trigger = New-ScheduledTaskTrigger -Daily -At "02:30"
    $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName "ActivityAssistant Backup" -Action $action -Trigger $trigger -Principal $principal -Force | Out-Null
    Write-Host "Scheduled: 'ActivityAssistant Backup' every night at 02:30 to $Destination"
    return
}

$stamp = Get-Date -Format "yyyy-MM-dd"
New-Item -ItemType Directory -Force -Path $Destination | Out-Null

# SQLite's own backup API: a consistent copy even while the service is writing.
$copyDb = "import sqlite3, sys; s = sqlite3.connect(sys.argv[1]); d = sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()"
foreach ($db in @(@{ Key = "DATABASE_PATH"; Default = "data/activity.db"; Name = "activity" },
                  @{ Key = "MEETINGS_DATABASE_PATH"; Default = "data/meetings.db"; Name = "meetings" })) {
    $src = Get-EnvPath $db.Key $db.Default
    if (Test-Path $src) {
        $dst = Join-Path $Destination "$($db.Name)-$stamp.db"
        $ErrorActionPreference = "Continue"
        & $Python -c $copyDb $src $dst
        $code = $LASTEXITCODE
        $ErrorActionPreference = "Stop"
        if ($code -ne 0) { throw "Backing up $src failed" }
        Write-Host "Saved $dst"
    }
}

$uploads = Get-EnvPath "UPLOAD_DIR" "data/uploads"
if ((Test-Path $uploads) -and (Get-ChildItem $uploads -Recurse -File | Select-Object -First 1)) {
    $zip = Join-Path $Destination "uploads-$stamp.zip"
    Compress-Archive -Path (Join-Path $uploads "*") -DestinationPath $zip -Force
    Write-Host "Saved $zip"
}

$meetings = Get-EnvPath "MEETINGS_DIR" "data/meetings"
if (Test-Path $meetings) {
    $ErrorActionPreference = "Continue"
    & robocopy.exe $meetings (Join-Path $Destination "meeting-audio") /E /XO /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    $code = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($code -ge 8) { throw "Copying meeting audio failed (robocopy exit $code)" }
    $global:LASTEXITCODE = 0
    Write-Host "Mirrored meeting audio to $(Join-Path $Destination 'meeting-audio')"
}

$old = Get-ChildItem -Path $Destination -File | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) }
$old | Remove-Item -Force
if ($old) { Write-Host "Removed $(@($old).Count) backup file(s) older than $KeepDays days" }
