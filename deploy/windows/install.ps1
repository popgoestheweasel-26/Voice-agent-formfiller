<#
.SYNOPSIS
  Installs, or updates, the Activity Voice Assistant server on Windows: Whisper + Ollama + Piper
  (the Python backend) and the web screen (ASP.NET Core) behind https, at https://<Domain>.

.DESCRIPTION
  Run it from the extracted package, in PowerShell started as Administrator:

    powershell -ExecutionPolicy Bypass -File .\deploy\windows\install.ps1 -Domain assistant.yourcompany.com

  What it does:
    1. copies the package to -InstallDir (settings, data, models and the Python environment are kept)
    2. creates the Python environment and installs the libraries
    3. writes backend\.env on the first install (paths, models, allowed origins)
    4. downloads the Whisper and Piper models (one time)
    5. runs Ollama as a Windows service and pulls the language model
    6. runs the backend as the Windows service "ActivityAssistant" on 127.0.0.1 (via NSSM)
    7. runs the web screen as the Windows service "ActivityAssistantWeb" on 127.0.0.1:5080
    8. runs Caddy as the Windows service "Caddy": https on ports 443/80, certificate included
    9. checks that it answers

  Needs Python 3.12, the ASP.NET Core Runtime 8 or newer (10 recommended), NSSM and Caddy.

  Running it again from a newer package updates the install. It refuses to restart while a
  meeting is being recorded (a restart ends it), unless -Force is given.

.PARAMETER Domain
  The server's name, e.g. assistant.yourcompany.com. A DNS record must point to this server.
  Required on the first install; remembered afterwards.

.PARAMETER CertFile
  For an internal server that the internet cannot reach: your company's certificate (PEM) for
  -Domain, with -KeyFile. Without them Caddy gets a free Let's Encrypt certificate, which needs
  ports 80 and 443 reachable from the internet.

.PARAMETER ExtraOrigins
  Other web sites whose pages call this API from the browser, comma-separated
  (https://crm.yourcompany.com). Server-to-server calls do not need this.
#>
[CmdletBinding()]
param(
    [string]$Domain = "",
    [string]$CertFile = "",
    [string]$KeyFile = "",
    [string]$ExtraOrigins = "",
    [string]$InstallDir = "C:\ActivityAssistant",
    [string]$DataDir = "",
    [ValidateSet("auto", "gpu", "cpu")][string]$Hardware = "auto",
    [string]$WhisperModel = "",
    [string]$OllamaModel = "",
    [int]$Port = 8000,
    [int]$WebPort = 5080,
    [string]$DotnetExe = "",
    [string]$PythonExe = "",
    [string]$NssmExe = "",
    [string]$OllamaExe = "",
    [string]$CaddyExe = "",
    [string]$OllamaModelsDir = "",
    [switch]$NoService,
    [switch]$SkipModels,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$ServiceName = "ActivityAssistant"
$WebServiceName = "ActivityAssistantWeb"

function Write-Step([string]$text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Write-Note([string]$text) { Write-Host "    $text" }
function Write-Warn([string]$text) { Write-Host "    WARNING: $text" -ForegroundColor Yellow }

function Invoke-Native([string]$exe, [string[]]$arguments) {
    # Windows PowerShell 5.1 turns a program's stderr output (pip warnings, progress) into errors
    # when "Stop" is in effect; only the exit code decides success here.
    $ErrorActionPreference = "Continue"
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed (exit $LASTEXITCODE): $exe $($arguments -join ' ')" }
}

function Get-NativeOutput([string]$exe, [string[]]$arguments) {
    # Output of a probe command, or $null if it fails; never stops the script.
    $ErrorActionPreference = "Continue"
    try { $out = & $exe @arguments 2>$null } catch { $out = $null }
    $ok = $LASTEXITCODE -eq 0
    $global:LASTEXITCODE = 0
    if ($ok -and $out) { return ("$out").Trim() }
    return $null
}

function Invoke-Robocopy([string]$from, [string]$to, [string[]]$extra) {
    # /MIR mirrors; excluded folders/files (/XD, /XF) are neither copied nor deleted in the target.
    $ErrorActionPreference = "Continue"
    $arguments = @($from, $to, "/MIR", "/R:2", "/W:2", "/NFL", "/NDL", "/NJH", "/NJS", "/NP") + $extra
    & robocopy.exe @arguments | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying $from to $to failed (robocopy exit $LASTEXITCODE)" }
    $global:LASTEXITCODE = 0
}

function Get-EnvValue([string]$path, [string]$key) {
    if (-not (Test-Path $path)) { return "" }
    foreach ($line in [IO.File]::ReadAllLines($path)) {
        if ($line -match "^\s*$([regex]::Escape($key))\s*=(.*)$") { return $Matches[1].Trim() }
    }
    return ""
}

function Set-EnvValues([string]$path, [hashtable]$values) {
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.AddRange([string[]][IO.File]::ReadAllLines($path))
    foreach ($key in $values.Keys) {
        $pattern = "^\s*#?\s*$([regex]::Escape($key))\s*="
        $done = $false
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match $pattern) { $lines[$i] = "$key=$($values[$key])"; $done = $true; break }
        }
        if (-not $done) { $lines.Add("$key=$($values[$key])") }
    }
    Write-Utf8 $path ($lines -join "`r`n")
}

function Write-Utf8([string]$path, [string]$text) {
    # UTF-8 without a byte-order mark: python-dotenv and Caddy would otherwise misread the first line.
    [IO.File]::WriteAllText($path, $text + "`r`n", (New-Object System.Text.UTF8Encoding $false))
}

function Find-Exe([string]$given, [string]$name, [string[]]$candidates) {
    if ($given) {
        if (Test-Path $given) { return (Resolve-Path $given).Path }
        throw "$name not found at $given"
    }
    $cmd = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source -notlike "*\WindowsApps\*") { return $cmd.Source }
    foreach ($c in $candidates) { if ($c -and (Test-Path $c)) { return $c } }
    return $null
}

function Test-Service([string]$name) { return [bool](Get-Service -Name $name -ErrorAction SilentlyContinue) }

function Get-Health([int]$port) {
    try { return Invoke-RestMethod -Uri "http://127.0.0.1:$port/api/health" -TimeoutSec 5 } catch { return $null }
}

function Wait-Url([string]$url, [int]$seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        try { Invoke-RestMethod -Uri $url -TimeoutSec 5 | Out-Null; return $true } catch { Start-Sleep -Seconds 2 }
    }
    return $false
}

function Set-NssmService([string]$name, [string]$exe, [System.Collections.IDictionary]$settings, [string[]]$environment) {
    if (-not (Test-Service $name)) { Invoke-Native $NssmExe @("install", $name, $exe) }
    Invoke-Native $NssmExe @("set", $name, "Application", $exe)
    foreach ($k in $settings.Keys) { Invoke-Native $NssmExe @("set", $name, $k, $settings[$k]) }
    if ($environment) { Invoke-Native $NssmExe (@("set", $name, "AppEnvironmentExtra") + $environment) }
}

# ------------------------------------------------------------------------------------------------
$PackageDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not (Test-Path (Join-Path $PackageDir "backend\app\main.py"))) {
    throw "Run this script from the extracted package (backend\app\main.py not found under $PackageDir)."
}
$InstallDir = [IO.Path]::GetFullPath($InstallDir)
$Backend = Join-Path $InstallDir "backend"
$EnvFile = Join-Path $Backend ".env"
$VenvPython = Join-Path $Backend ".venv\Scripts\python.exe"
$FirstInstall = -not (Test-Path $EnvFile)

# Options of the first install are remembered, so an update keeps the same paths and address.
$OptionsFile = Join-Path $InstallDir "install-options.json"
$Remembered = @("Domain", "CertFile", "KeyFile", "DataDir", "Hardware", "Port", "WebPort", "OllamaModelsDir")
if (Test-Path $OptionsFile) {
    $saved = Get-Content $OptionsFile -Raw | ConvertFrom-Json
    foreach ($name in $Remembered) {
        if (-not $PSBoundParameters.ContainsKey($name) -and $saved.$name) { Set-Variable -Name $name -Value $saved.$name }
    }
}
if (-not $DataDir) { $DataDir = Join-Path $InstallDir "data" }
$DataDir = [IO.Path]::GetFullPath($DataDir)
$LogDir = Join-Path $DataDir "logs"

if (-not $Domain) { throw "Give -Domain, the name users and other apps will use, e.g. -Domain assistant.yourcompany.com" }
$Domain = $Domain.Trim().ToLower()
if ($Domain -notmatch "^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$") {
    throw "-Domain must be a host name such as assistant.yourcompany.com (no https://, no path): '$Domain'"
}
if (($CertFile -and -not $KeyFile) -or ($KeyFile -and -not $CertFile)) { throw "Give both -CertFile and -KeyFile, or neither." }
foreach ($f in @($CertFile, $KeyFile)) { if ($f -and -not (Test-Path $f)) { throw "File not found: $f" } }
if ($CertFile) { $CertFile = (Resolve-Path $CertFile).Path; $KeyFile = (Resolve-Path $KeyFile).Path }
$Origins = @("https://$Domain")
foreach ($o in ($ExtraOrigins -split ",")) {
    $o = $o.Trim().TrimEnd("/")
    if (-not $o) { continue }
    if ($o -notmatch "^https?://[^/\s]+$") { throw "-ExtraOrigins entries must look like https://crm.yourcompany.com (no path): '$o'" }
    $Origins += $o
}

if (-not $NoService) {
    $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $admin) { throw "Run PowerShell as Administrator (needed to install Windows services), or use -NoService." }
}

Write-Host "Activity Voice Assistant - Windows server install" -ForegroundColor Green
Write-Note "Package:   $PackageDir"
Write-Note "Install:   $InstallDir"
Write-Note "Data:      $DataDir"
Write-Note "Address:   https://$Domain"
if (Test-Path (Join-Path $PackageDir "VERSION.txt")) { Write-Note ("Version:   " + (Get-Content (Join-Path $PackageDir "VERSION.txt") -TotalCount 1)) }

# ---- 1. Hardware ---------------------------------------------------------------------------------
Write-Step "Checking the hardware"
if ($Hardware -eq "auto") {
    $smi = Find-Exe "" "nvidia-smi" @("$env:SystemRoot\System32\nvidia-smi.exe", "$env:ProgramFiles\NVIDIA Corporation\NVSMI\nvidia-smi.exe")
    $Hardware = "cpu"
    if ($smi) {
        $gpus = Get-NativeOutput $smi @("-L")
        if ($gpus) { $Hardware = "gpu"; Write-Note "NVIDIA GPU: $gpus" }
    }
}
Write-Note "Using: $Hardware"
if (-not $WhisperModel) { $WhisperModel = $(if ($Hardware -eq "gpu") { "large-v3-turbo" } else { "small.en" }) }
if (-not $OllamaModel) { $OllamaModel = $(if ($Hardware -eq "gpu") { "qwen3:8b" } else { "qwen2.5:3b" }) }

# ---- 2. Python and tools -------------------------------------------------------------------------
Write-Step "Finding Python and the tools"
if (-not $PythonExe) {
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { $PythonExe = Get-NativeOutput $py.Source @("-3.12", "-c", "import sys; print(sys.executable)") }
}
$PythonExe = Find-Exe $PythonExe "python" @("$env:ProgramFiles\Python312\python.exe", "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe")
if (-not $PythonExe) { throw "Python 3.12 not found. Install it from https://www.python.org/downloads/windows/ (tick 'Add python.exe to PATH'), or pass -PythonExe." }
$version = Get-NativeOutput $PythonExe @("-c", "import sys; print('%d.%d' % sys.version_info[:2])")
if (-not $version) { throw "Could not run $PythonExe" }
Write-Note "Python $version  $PythonExe"
if ([version]$version -lt [version]"3.10" -or [version]$version -ge [version]"3.14") { throw "Python $version is not supported; install Python 3.12." }
if ($version -ne "3.12") { Write-Warn "Tested with Python 3.12; $version should work but is untested." }

$CaddyExe = Find-Exe $CaddyExe "caddy" @("$env:ProgramFiles\Caddy\caddy.exe", "C:\caddy\caddy.exe")
if (-not $NoService) {
    $NssmExe = Find-Exe $NssmExe "nssm" @("$env:ProgramFiles\nssm\win64\nssm.exe", "C:\nssm\win64\nssm.exe")
    if (-not $NssmExe) { throw "NSSM not found. Download it from https://nssm.cc/download and copy win64\nssm.exe to C:\Windows\System32 (or pass -NssmExe)." }
    if (-not $CaddyExe) { throw "Caddy not found. Download caddy.exe (Windows amd64) from https://caddyserver.com/download, save it as C:\Program Files\Caddy\caddy.exe (or pass -CaddyExe)." }
    Write-Note "NSSM   $NssmExe"
}
if ($CaddyExe) { Write-Note "Caddy  $CaddyExe" }

# The web screen runs on the ASP.NET Core runtime, version 8 or newer.
$DotnetExe = Find-Exe $DotnetExe "dotnet" @("$env:ProgramFiles\dotnet\dotnet.exe")
$aspnet = $null
if ($DotnetExe) {
    # (one line per runtime: "Microsoft.AspNetCore.App 10.0.16 [C:\Program Files\dotnet\shared\...]")
    $runtimes = "$(Get-NativeOutput $DotnetExe @('--list-runtimes'))"
    $aspnet = [regex]::Matches($runtimes, "Microsoft\.AspNetCore\.App ((\d+)\.[\d.]+)") |
        Where-Object { [int]$_.Groups[2].Value -ge 8 } | ForEach-Object { "ASP.NET Core $($_.Groups[1].Value)" } | Select-Object -Last 1
}
if (-not $aspnet) {
    throw "The ASP.NET Core Runtime (8 or newer) is needed for the web screen. Install the 'ASP.NET Core Runtime 10.0 - Windows Hosting Bundle' from https://dotnet.microsoft.com/download/dotnet/10.0, then run this again (or pass -DotnetExe)."
}
Write-Note "dotnet $DotnetExe ($("$aspnet".Trim()))"

# ---- 3. Stop a running install (update) ----------------------------------------------------------
if ((-not $NoService) -and (Test-Service $ServiceName) -and (Get-Service $ServiceName).Status -eq "Running") {
    Write-Step "Stopping the running service for the update"
    $health = Get-Health $Port
    if ($health -and $health.meetings_recording -gt 0 -and -not $Force) {
        throw "$($health.meetings_recording) meeting(s) are being recorded right now; a restart would end them. Try again later, or add -Force."
    }
    Invoke-Native $NssmExe @("stop", $ServiceName)
}
elseif ($NoService -and (Get-Health $Port)) {
    Write-Warn "Something already answers on port $Port. Stop it before updating, or files may be locked."
}
if ((-not $NoService) -and (Test-Service $WebServiceName) -and (Get-Service $WebServiceName).Status -eq "Running") {
    # Its files are in use while it runs. Stopping it does not affect voice sessions or recordings.
    Invoke-Native $NssmExe @("stop", $WebServiceName)
}

# ---- 4. Copy the files -----------------------------------------------------------------------------
Write-Step "Copying the application to $InstallDir"
New-Item -ItemType Directory -Force -Path $InstallDir, $DataDir, $LogDir | Out-Null
if ($PackageDir -ne $InstallDir) {
    # Kept in the target: your settings (.env), the Python environment, models and data.
    Invoke-Robocopy (Join-Path $PackageDir "backend") $Backend @("/XD", ".venv", "models", "data", "__pycache__", ".pytest_cache", "/XF", ".env", "*.pyc")
    foreach ($dir in @("frontend\site", "deploy", "docs")) {
        $from = Join-Path $PackageDir $dir
        if (Test-Path $from) { Invoke-Robocopy $from (Join-Path $InstallDir $dir) @() }
    }
    Get-ChildItem -Path $PackageDir -File | Copy-Item -Destination $InstallDir -Force
}
else {
    Write-Note "Running from the install folder itself: nothing to copy."
}
$OldWebScreen = Join-Path $InstallDir "frontend\dist"
if (Test-Path $OldWebScreen) { Remove-Item -LiteralPath $OldWebScreen -Recurse -Force }   # the previous web screen (replaced by frontend\site)
foreach ($need in @("backend\app\main.py", "frontend\site\ActivityAssistant.Web.dll", "deploy\Caddyfile")) {
    if (-not (Test-Path (Join-Path $InstallDir $need))) { throw "Missing $($need) - is this a complete package?" }
}

# ---- 5. Python environment -------------------------------------------------------------------------
Write-Step "Installing the Python libraries (a few minutes the first time)"
if (-not (Test-Path $VenvPython)) { Invoke-Native $PythonExe @("-m", "venv", (Join-Path $Backend ".venv")) }
Invoke-Native $VenvPython @("-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip")
Invoke-Native $VenvPython @("-m", "pip", "install", "--disable-pip-version-check", "-r", (Join-Path $Backend "requirements.txt"))
$CudaDirs = @()
if ($Hardware -eq "gpu") {
    # ctranslate2 ships cuDNN on Windows; cuBLAS (CUDA 12) comes from this package. Its DLL folder
    # is put on the service's PATH below.
    Invoke-Native $VenvPython @("-m", "pip", "install", "--disable-pip-version-check", "nvidia-cublas-cu12")
    $CudaDirs = @(Get-ChildItem -Path (Join-Path $Backend ".venv\Lib\site-packages\nvidia\*\bin") -Directory -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    Write-Note ("CUDA libraries: " + ($CudaDirs -join "; "))
}

# ---- 6. Settings ---------------------------------------------------------------------------------
Write-Step "Settings (backend\.env)"
if ($FirstInstall) {
    Copy-Item (Join-Path $InstallDir "deploy\env.production.example") $EnvFile
    $gpu = $Hardware -eq "gpu"
    Set-EnvValues $EnvFile @{
        "WHISPER_MODEL"          = $WhisperModel
        "WHISPER_DEVICE"         = $(if ($gpu) { "cuda" } else { "cpu" })
        "WHISPER_COMPUTE_TYPE"   = $(if ($gpu) { "float16" } else { "int8" })
        "OLLAMA_MODEL"           = $OllamaModel
        "MAX_VOICE_SESSIONS"     = $(if ($gpu) { "60" } else { "10" })
        "ALLOWED_ORIGINS"        = ($Origins -join ",")
        "DATABASE_PATH"          = (Join-Path $DataDir "activity.db")
        "UPLOAD_DIR"             = (Join-Path $DataDir "uploads")
        "MEETINGS_DATABASE_PATH" = (Join-Path $DataDir "meetings.db")
        "MEETINGS_DIR"           = (Join-Path $DataDir "meetings")
    }
    Write-Note "Written. Every option is explained in backend\.env.example."
}
else {
    if ($PSBoundParameters.ContainsKey("Domain") -or $PSBoundParameters.ContainsKey("ExtraOrigins")) {
        Set-EnvValues $EnvFile @{ "ALLOWED_ORIGINS" = ($Origins -join ",") }
        Write-Note "ALLOWED_ORIGINS updated."
    }
    Write-Note "Kept your existing settings."
    $WhisperModel = Get-EnvValue $EnvFile "WHISPER_MODEL"
    $OllamaModel = Get-EnvValue $EnvFile "OLLAMA_MODEL"
}
$opts = [ordered]@{}
foreach ($name in $Remembered) { $opts[$name] = (Get-Variable -Name $name).Value }
Write-Utf8 $OptionsFile ($opts | ConvertTo-Json)
Write-Note "Whisper: $WhisperModel   Ollama: $OllamaModel"
Write-Note "Allowed origins: $(Get-EnvValue $EnvFile 'ALLOWED_ORIGINS')"

# ---- 7. Speech models -----------------------------------------------------------------------------
$HfHome = Join-Path $Backend "models\.hf"
if (-not $SkipModels) {
    Write-Step "Downloading the speech models (one time; Whisper $WhisperModel, the Kokoro voice and the Piper voice)"
    $env:HF_HOME = $HfHome
    Push-Location $Backend
    try { Invoke-Native $VenvPython @("-m", "app.download_models") } finally { Pop-Location }
}

# ---- 8. Ollama -------------------------------------------------------------------------------------
Write-Step "Ollama (language model)"
$OllamaExe = Find-Exe $OllamaExe "ollama" @("$env:ProgramFiles\Ollama\ollama.exe", "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe")
$OllamaService = $false
if (-not $OllamaExe) {
    Write-Warn "Ollama not found. Install it (https://ollama.com/download/windows), then run this script again."
    Write-Warn "Until then the assistant cannot understand speech; the forms still work by hand."
}
else {
    Write-Note "Ollama: $OllamaExe"
    if ($OllamaExe -like "$env:USERPROFILE\*") {
        Write-Warn "Ollama is installed for this user only. For a server, reinstall it for all users: OllamaSetup.exe /DIR=`"C:\Program Files\Ollama`""
    }
    if (-not $NoService) {
        if (-not $OllamaModelsDir) { $OllamaModelsDir = Join-Path $DataDir "ollama-models" }
        New-Item -ItemType Directory -Force -Path $OllamaModelsDir | Out-Null
        if (Get-Process -Name "ollama app" -ErrorAction SilentlyContinue) {
            Write-Warn "The Ollama tray app is running. Quit it (tray icon > Quit) and remove it from Startup, otherwise it competes with the service for port 11434."
        }
        Set-NssmService "Ollama" $OllamaExe ([ordered]@{
                "AppParameters" = "serve"
                "DisplayName"   = "Ollama (language model for the Activity Assistant)"
                "Start"         = "SERVICE_AUTO_START"
                "AppStdout"     = (Join-Path $LogDir "ollama.log")
                "AppStderr"     = (Join-Path $LogDir "ollama.log")
                "AppRotateFiles" = "1"
                "AppRotateBytes" = "10485760"
            }) @("OLLAMA_HOST=127.0.0.1:11434", "OLLAMA_MODELS=$OllamaModelsDir",
            "OLLAMA_NUM_PARALLEL=$(if ($Hardware -eq 'gpu') { '4' } else { '2' })",
            "OLLAMA_MAX_LOADED_MODELS=1", "OLLAMA_FLASH_ATTENTION=1", "OLLAMA_KEEP_ALIVE=24h")
        if ((Get-Service "Ollama").Status -ne "Running") { Invoke-Native $NssmExe @("start", "Ollama") }
        $OllamaService = $true
        $opts["OllamaModelsDir"] = $OllamaModelsDir
        Write-Utf8 $OptionsFile ($opts | ConvertTo-Json)
    }
    if (Wait-Url "http://127.0.0.1:11434/api/version" 60) {
        Write-Note "Pulling $OllamaModel (several GB the first time)..."
        $env:OLLAMA_HOST = "127.0.0.1:11434"
        Invoke-Native $OllamaExe @("pull", $OllamaModel)
    }
    else {
        Write-Warn "Ollama does not answer on 127.0.0.1:11434; pull the model later with: ollama pull $OllamaModel"
    }
}

# ---- 9. https front (Caddy configuration) -------------------------------------------------------------
Write-Step "https for $Domain (Caddy)"
$CaddyDir = Join-Path $DataDir "caddy"
$CaddyFile = Join-Path $CaddyDir "Caddyfile"
New-Item -ItemType Directory -Force -Path $CaddyDir | Out-Null
$OldCaddyConf = (Test-Path $CaddyFile) -and ([IO.File]::ReadAllText($CaddyFile) -match "frontend/dist")
if (-not (Test-Path $CaddyFile) -or $OldCaddyConf -or $PSBoundParameters.ContainsKey("Domain") -or $PSBoundParameters.ContainsKey("CertFile")) {
    # Same configuration as the Linux server (deploy\Caddyfile), with this server's ports.
    if ($OldCaddyConf) {
        Write-Note "The web screen is now its own service: the Caddyfile is rewritten for it."
        Write-Note "Changes you made to it (for example basic_auth) are in Caddyfile.previous: copy them back, then run this again."
    }
    $conf = [IO.File]::ReadAllText((Join-Path $InstallDir "deploy\Caddyfile"))
    $conf = $conf.Replace("assistant.example.com {", "$Domain {").Replace("127.0.0.1:8000", "127.0.0.1:$Port").Replace("127.0.0.1:5080", "127.0.0.1:$WebPort")
    if ($CertFile) {
        $conf = $conf.Replace("$Domain {", "$Domain {`r`n`ttls `"$($CertFile.Replace('\', '/'))`" `"$($KeyFile.Replace('\', '/'))`"")
    }
    if (Test-Path $CaddyFile) { Copy-Item $CaddyFile "$CaddyFile.previous" -Force; Write-Note "Previous file kept as Caddyfile.previous." }
    Write-Utf8 $CaddyFile ($conf.TrimEnd())
    Write-Note "Written: $CaddyFile"
}
else {
    Write-Note "Kept your existing $CaddyFile"
}
if ($CaddyExe) {
    $env:XDG_DATA_HOME = Join-Path $CaddyDir "data"; $env:XDG_CONFIG_HOME = Join-Path $CaddyDir "config"
    Invoke-Native $CaddyExe @("validate", "--config", $CaddyFile, "--adapter", "caddyfile")
    Write-Note "Caddyfile is valid."
}

# ---- 10. The services ----------------------------------------------------------------------------------
$uvicornArgs = "-m uvicorn app.main:app --host 127.0.0.1 --port $Port --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1"
$Site = Join-Path $InstallDir "frontend\site"
$webArgs = "`"$(Join-Path $Site 'ActivityAssistant.Web.dll')`" --urls http://127.0.0.1:$WebPort --Backend:BaseUrl http://127.0.0.1:$Port"
if ($NoService) {
    Write-Step "Done (files only, no services). Start the backend by hand with:"
    Write-Note "cd `"$Backend`""
    Write-Note "`$env:HF_HOME=`"$HfHome`"; `$env:HF_HUB_OFFLINE=`"1`""
    Write-Note ".venv\Scripts\python.exe $uvicornArgs"
    Write-Note "and the web screen, in a second window:"
    Write-Note "cd `"$Site`""
    Write-Note "& `"$DotnetExe`" $webArgs"
    exit 0
}

Write-Step "Windows services"
$environment = @("HF_HOME=$HfHome", "HF_HUB_OFFLINE=1", "PYTHONUNBUFFERED=1")
if ($CudaDirs) { $environment += "PATH=$($CudaDirs -join ';');$([Environment]::GetEnvironmentVariable('Path', 'Machine'))" }
Set-NssmService $ServiceName $VenvPython ([ordered]@{
        "AppParameters"        = $uvicornArgs
        "AppDirectory"         = $Backend
        "DisplayName"          = "Activity Voice Assistant"
        "Description"          = "Voice form filling and meeting notes (Whisper + Ollama + Piper). Restarting ends live meeting recordings."
        "Start"                = "SERVICE_AUTO_START"
        "AppStdout"            = (Join-Path $LogDir "service.log")
        "AppStderr"            = (Join-Path $LogDir "service.log")
        "AppRotateFiles"       = "1"
        "AppRotateOnline"      = "1"
        "AppRotateBytes"       = "10485760"
        "AppStopMethodConsole" = "15000"
        "AppExit"              = "Default Restart"
        "AppRestartDelay"      = "5000"
    }) $environment
if ($OllamaService) { Invoke-Native $NssmExe @("set", $ServiceName, "DependOnService", "Ollama") }
Invoke-Native $NssmExe @("start", $ServiceName)
Write-Note "ActivityAssistant started (127.0.0.1:$Port, not reachable from other machines)."

Set-NssmService $WebServiceName $DotnetExe ([ordered]@{
        "AppParameters"   = $webArgs
        "AppDirectory"    = $Site
        "DisplayName"     = "Activity Assistant web screen"
        "Description"     = "The Activity Assistant's pages (ASP.NET Core). Restarting it does not affect voice sessions or meeting recordings."
        "Start"           = "SERVICE_AUTO_START"
        "AppStdout"       = (Join-Path $LogDir "web.log")
        "AppStderr"       = (Join-Path $LogDir "web.log")
        "AppRotateFiles"  = "1"
        "AppRotateOnline" = "1"
        "AppRotateBytes"  = "10485760"
        "AppExit"         = "Default Restart"
        "AppRestartDelay" = "5000"
    }) @("ASPNETCORE_ENVIRONMENT=Production", "DOTNET_CLI_TELEMETRY_OPTOUT=1", "DOTNET_NOLOGO=1", "DOTNET_gcServer=0")
Invoke-Native $NssmExe @("start", $WebServiceName)
Write-Note "ActivityAssistantWeb started (127.0.0.1:$WebPort, not reachable from other machines)."

$caddyRunning = (Test-Service "Caddy") -and (Get-Service "Caddy").Status -eq "Running"
Set-NssmService "Caddy" $CaddyExe ([ordered]@{
        "AppParameters"  = "run --config `"$CaddyFile`" --adapter caddyfile"
        "AppDirectory"   = $CaddyDir
        "DisplayName"    = "Caddy (https for the Activity Assistant)"
        "Start"          = "SERVICE_AUTO_START"
        "AppStdout"      = (Join-Path $LogDir "caddy.log")
        "AppStderr"      = (Join-Path $LogDir "caddy.log")
        "AppRotateFiles" = "1"
        "AppRotateBytes" = "10485760"
    }) @("XDG_DATA_HOME=$(Join-Path $CaddyDir 'data')", "XDG_CONFIG_HOME=$(Join-Path $CaddyDir 'config')")
if ($caddyRunning) {
    # A reload keeps open connections; restarting would cut meeting recordings in progress.
    Invoke-Native $CaddyExe @("reload", "--config", $CaddyFile, "--adapter", "caddyfile")
}
else { Invoke-Native $NssmExe @("start", "Caddy") }

$rule = "Activity Assistant (https)"
Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort 80, 443 -Action Allow | Out-Null
Write-Note "Caddy started; firewall open for ports 80 and 443."

# ---- 11. Check -------------------------------------------------------------------------------------
Write-Step "Waiting for the backend (loading the models takes up to a few minutes)"
if (-not (Wait-Url "http://127.0.0.1:$Port/api/health" 300)) {
    throw "The backend did not answer within 5 minutes. See $LogDir\service.log"
}
$providers = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/providers/health" -TimeoutSec 30
if (-not (Wait-Url "http://127.0.0.1:$WebPort/frontend/health" 60)) {
    throw "The web screen did not answer within a minute. See $LogDir\web.log"
}
Write-Note "The web screen answers and reaches the backend."
Write-Host ""
Write-Host "Installed and running: https://$Domain" -ForegroundColor Green
Write-Note ("Providers: " + ($providers | ConvertTo-Json -Depth 6 -Compress))
Write-Note "Health check any time:  powershell -ExecutionPolicy Bypass -File `"$InstallDir\deploy\windows\check.ps1`""
Write-Note "Next: protect access (START-HERE.txt, step W5), then set up backups (step W6)."
