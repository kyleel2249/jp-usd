<#
JP-USD local drive: makes space on a removable or external drive appear to Windows as a LOCAL (fixed) disk.
The hardware still reports "removable", so this creates a VHDX file on that drive and attaches it; Windows
treats an attached VHDX as a fixed disk. Existing files are kept. Dry run unless -Execute.

  Status                                   volumes and whether Windows sees them as Fixed or Removable
  MakeLocal -SourceLetter E -Letter J      [-SizeGB 100] [-Fixed]   (default: free space minus 1 GB)
  Detach    -Name local-E                  ALWAYS run before unplugging the drive
  Attach    -Name local-E
  Remove    -Name local-E                  stop auto-attach and detach; the VHDX file and its data are kept
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Status','MakeLocal','Attach','Detach','Remove')][string]$Action,
    [ValidatePattern('^[A-Za-z]$')][string]$SourceLetter,
    [ValidatePattern('^[A-Za-z]$')][string]$Letter,
    [ValidateRange(0, 65536)][int]$SizeGB = 0,
    [ValidatePattern('^[A-Za-z0-9-]{1,32}$')][string]$Name,
    [switch]$Fixed,
    [switch]$Execute
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

if ($Execute -and $env:OS -eq 'Windows_NT') {
    $me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run from an elevated PowerShell.' }
}

function Out-Result($Change) {
    [pscustomobject]@{ action = $Action; change = $Change; executed = [bool]$Execute } | ConvertTo-Json -Compress
}
function Get-TaskName { if (-not $Name) { throw "-Name is required for $Action." }; return "JPUSD-Local-$Name" }

# The task looks only on the original volume (by volume ID), so it survives drive-letter changes and
# never attaches a look-alike file from another device.
function Get-MountCommand([string]$VolumeId, [string]$FileName) {
    $id = $VolumeId -replace "'", "''"
    return "`$v = Get-Volume | Where-Object { `$_.UniqueId -eq '$id' -and `$_.DriveLetter }; " +
        "if (`$v) { `$p = `"`$(`$v.DriveLetter):\JPUSD\$FileName`"; " +
        "if ((Test-Path -LiteralPath `$p) -and -not (Get-DiskImage -ImagePath `$p).Attached) { Mount-DiskImage -ImagePath `$p | Out-Null } }"
}

function Get-ImagePathFromTask($Task) {
    $encoded = ($Task.Actions[0].Arguments -split ' ')[-1]
    $command = [Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($encoded))
    if ($command -notmatch "UniqueId -eq '(.+?)' -and") { throw 'The auto-attach task is not one created by this script.' }
    $id = $Matches[1] -replace "''", "'"
    $volume = Get-Volume | Where-Object { $_.UniqueId -eq $id -and $_.DriveLetter }
    if (-not $volume) { throw 'The drive that holds this virtual disk is not connected.' }
    return "$($volume.DriveLetter):\JPUSD\$Name.vhdx"
}

switch ($Action) {
    'Status' {
        $rows = @(Get-Volume | Where-Object { $_.DriveLetter } | ForEach-Object {
            [pscustomobject]@{ letter = "$($_.DriveLetter)"; windowsSees = "$($_.DriveType)"; fileSystem = "$($_.FileSystem)"
                size = $_.Size; free = $_.SizeRemaining }
        })
        ConvertTo-Json -InputObject $rows -Depth 3
    }
    'MakeLocal' {
        if (-not $SourceLetter -or -not $Letter) { throw '-SourceLetter and -Letter are required.' }
        $volume = Get-Volume -DriveLetter $SourceLetter
        if (@('NTFS','ReFS') -notcontains "$($volume.FileSystem)") {
            throw "$SourceLetter`: is $($volume.FileSystem). A virtual disk needs NTFS or ReFS. 'convert $SourceLetter`: /FS:NTFS' converts FAT32 and keeps files; exFAT must be backed up and reformatted."
        }
        if (Get-Partition -DriveLetter $Letter -ErrorAction SilentlyContinue) { throw "Drive letter $Letter is in use." }
        $available = [math]::Floor($volume.SizeRemaining / 1GB) - 1
        if ($available -lt 1) { throw "$SourceLetter`: needs at least 2 GB free." }
        $size = if ($SizeGB -gt 0) { $SizeGB } else { [int][math]::Min($available, 65536) }
        if ($size -gt $available) { throw "-SizeGB can be at most $available on this drive." }
        $Name = "local-$($SourceLetter.ToUpperInvariant())"
        $vhd = "$($SourceLetter):\JPUSD\$Name.vhdx"
        if (Test-Path -LiteralPath $vhd) { throw "$vhd already exists. Use -Action Attach -Name $Name." }
        $task = Get-TaskName
        if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { throw "$Name is already registered. Run -Action Remove -Name $Name first." }
        if ($Execute) {
            New-Item -ItemType Directory -Force -Path "$($SourceLetter):\JPUSD" | Out-Null
            $type = if ($Fixed) { 'fixed' } else { 'expandable' }
            $script = [IO.Path]::GetTempFileName()
            try {
                Set-Content -LiteralPath $script -Encoding Unicode -Value @(
                    "create vdisk file=`"$vhd`" maximum=$($size * 1024) type=$type", 'attach vdisk', 'convert gpt',
                    'create partition primary', "format fs=ntfs quick label=`"JPUSD-$Name`"", "assign letter=$Letter")
                $output = & diskpart.exe /s $script
                if ($LASTEXITCODE -ne 0) { throw "diskpart failed: $($output -join ' ')" }
            } finally { Remove-Item -LiteralPath $script -Force }
            $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes((Get-MountCommand $volume.UniqueId "$Name.vhdx")))
            $definition = @{
                TaskName  = $task
                Action    = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -EncodedCommand $encoded"
                Trigger   = @((New-ScheduledTaskTrigger -AtStartup),
                              (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)))
                Principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -RunLevel Highest
                Settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
            }
            Register-ScheduledTask @definition | Out-Null
        }
        Out-Result "create $size GB $vhd as local disk $Letter`: (name $Name)"
    }
    default {
        $task = Get-TaskName
        $registered = Get-ScheduledTask -TaskName $task
        $vhd = Get-ImagePathFromTask $registered
        if ($Execute) {
            if ($Action -eq 'Attach') {
                if (-not (Get-DiskImage -ImagePath $vhd).Attached) { Mount-DiskImage -ImagePath $vhd | Out-Null }
                Enable-ScheduledTask -TaskName $task | Out-Null
            } else {
                # Disable first, otherwise the task reattaches the disk within a minute.
                Disable-ScheduledTask -TaskName $task | Out-Null
                Dismount-DiskImage -ImagePath $vhd | Out-Null
                if ($Action -eq 'Remove') { Unregister-ScheduledTask -TaskName $task -Confirm:$false }
            }
        }
        Out-Result "$Action $vhd"
    }
}
