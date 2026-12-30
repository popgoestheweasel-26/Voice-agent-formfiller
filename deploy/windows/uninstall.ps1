<#
.SYNOPSIS
  Removes the Windows services of the Activity Voice Assistant (ActivityAssistant,
  ActivityAssistantWeb, Caddy; with
  -AlsoOllama also Ollama), its firewall rule and the backup task. Files, settings and data are kept:
  delete C:\ActivityAssistant yourself once the saved activities and meetings are no longer needed.

  powershell -ExecutionPolicy Bypass -File C:\ActivityAssistant\deploy\windows\uninstall.ps1 [-AlsoOllama]
#>
[CmdletBinding()]
param(
    [string]$NssmExe = "nssm",
    [switch]$AlsoOllama
)
$ErrorActionPreference = "Stop"
$names = @("Caddy", "ActivityAssistantWeb", "ActivityAssistant")
if ($AlsoOllama) { $names += "Ollama" }
foreach ($name in $names) {
    if (Get-Service -Name $name -ErrorAction SilentlyContinue) {
        $ErrorActionPreference = "Continue"      # NSSM prints to stderr; the exit code decides
        & $NssmExe stop $name | Out-Null
        & $NssmExe remove $name confirm
        $code = $LASTEXITCODE
        $ErrorActionPreference = "Stop"
        if ($code -ne 0) { throw "Could not remove the service $name" }
    }
    else { Write-Host "$name is not installed." }
}
Get-NetFirewallRule -DisplayName "Activity Assistant (https)" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Unregister-ScheduledTask -TaskName "ActivityAssistant Backup" -Confirm:$false -ErrorAction SilentlyContinue
Write-Host "Services removed. Files and data are still in place."
