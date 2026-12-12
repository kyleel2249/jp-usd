param([string]$Python="python",[string]$InstallRoot="$env:ProgramFiles\JP-USD",[switch]$RegisterScheduledTask)
$ErrorActionPreference="Stop"
$source=Split-Path -Parent $PSScriptRoot
New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
Copy-Item (Join-Path $source "jpstorage") $InstallRoot -Recurse -Force
Copy-Item (Join-Path $source "pyproject.toml") $InstallRoot -Force
& $Python -m pip install --no-warn-script-location $InstallRoot
if ($LASTEXITCODE -ne 0) { throw "Package installation failed." }
if ($RegisterScheduledTask) {
 $action=New-ScheduledTaskAction -Execute $Python -Argument "-m jpstorage.service --host 127.0.0.1 --port 8765"
 $trigger=New-ScheduledTaskTrigger -AtLogOn
 Register-ScheduledTask -TaskName "JP-USD Storage Service" -Action $action -Trigger $trigger -Description "Loopback-only storage management API" -Force | Out-Null
}
Write-Host "Service package installed. No kernel driver was installed."
