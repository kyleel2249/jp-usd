<#
JP-USD drive manager. Every change is a dry run unless -Execute is given.
  List            disks, partitions and how far each can grow
  Resize          -Letter D [-SizeGB 500] (omit size for maximum; -AllowShrink to shrink)
  Rename          -Letter D [-Label Data] [-NewLetter E]
  Initialize      -DiskNumber 2 -Letter E -ConfirmDiskId <id>   (blank disk only)
  ConvertStyle    -DiskNumber 2 -Style GPT|MBR -ConfirmDiskId <id>   (empty disk only)
  CreateVirtual   -Path D:\JPUSD\data.vhdx -SizeGB 100 -Letter J   (permanent)
  ExpandVirtual   -Path D:\JPUSD\data.vhdx -SizeGB 200
  Persist/Unpersist -Path D:\JPUSD\data.vhdx   (auto-attach at startup)
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('List','Resize','Rename','Initialize','ConvertStyle','CreateVirtual','ExpandVirtual','Persist','Unpersist')]
    [string]$Action,
    [ValidatePattern('^[A-Za-z]$')][string]$Letter,
    [ValidatePattern('^[A-Za-z]$')][string]$NewLetter,
    [ValidateRange(0, 65536)][int]$SizeGB = 0,
    [int]$DiskNumber = -1,
    [string]$Path,
    [ValidateLength(0, 32)][string]$Label,
    [ValidateSet('GPT','MBR')][string]$Style = 'GPT',
    [string]$ConfirmDiskId,
    [switch]$AllowShrink,
    [switch]$Execute
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

if ($Execute -and $env:OS -eq 'Windows_NT') {
    $me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run from an elevated PowerShell.' }
}

function Out-Result($Change, $Done) {
    [pscustomobject]@{ action = $Action; change = $Change; executed = [bool]$Done } | ConvertTo-Json -Compress
}
function Need($Value, $Name) { if (-not $Value) { throw "-$Name is required for $Action." } }

function Get-ConfirmedDisk {
    if ($DiskNumber -lt 0) { throw "-DiskNumber is required for $Action." }
    $disk = Get-Disk -Number $DiskNumber
    if ($disk.IsBoot -or $disk.IsSystem) { throw 'Boot and system disks are protected.' }
    if ($Execute -and $ConfirmDiskId -cne $disk.UniqueId) { throw "Pass -ConfirmDiskId '$($disk.UniqueId)' to confirm this disk." }
    return $disk
}

function Get-VhdPath {
    Need $Path 'Path'
    if (-not [IO.Path]::IsPathRooted($Path) -or $Path -notmatch '\.vhdx$' -or $Path -match '["\x00-\x1f]') {
        throw 'Path must be a full .vhdx path without quotes.'
    }
    return $Path
}

function Invoke-DiskPart([string[]]$Commands) {
    $script = [IO.Path]::GetTempFileName()
    try {
        Set-Content -LiteralPath $script -Value $Commands -Encoding Unicode
        $output = & diskpart.exe /s $script
        if ($LASTEXITCODE -ne 0) { throw "diskpart failed: $($output -join ' ')" }
    } finally { Remove-Item -LiteralPath $script -Force }
}

function Get-TaskName($Vhd) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $bytes = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Vhd.ToLowerInvariant()))
    return 'JPUSD-Mount-' + ([BitConverter]::ToString($bytes, 0, 8) -replace '-', '')
}

function Register-Mount($Vhd) {
    $command = "Mount-DiskImage -ImagePath '$($Vhd -replace "'", "''")'"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
    $task = @{
        TaskName  = Get-TaskName $Vhd
        Action    = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -EncodedCommand $encoded"
        Trigger   = New-ScheduledTaskTrigger -AtStartup
        Principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -RunLevel Highest
    }
    Register-ScheduledTask @task -Force | Out-Null
}

switch ($Action) {
    'List' {
        $rows = foreach ($disk in Get-Disk) {
            $parts = foreach ($p in @(Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue)) {
                $max = $null
                try { $max = (Get-PartitionSupportedSize -DiskNumber $disk.Number -PartitionNumber $p.PartitionNumber).SizeMax } catch { }
                [pscustomobject]@{ number = $p.PartitionNumber; letter = "$($p.DriveLetter)".Trim([char]0); size = $p.Size; maxSize = $max }
            }
            [pscustomobject]@{ disk = $disk.Number; id = $disk.UniqueId; name = $disk.FriendlyName; size = $disk.Size
                style = "$($disk.PartitionStyle)"; protected = [bool]($disk.IsBoot -or $disk.IsSystem); partitions = @($parts) }
        }
        ConvertTo-Json -InputObject @($rows) -Depth 5
    }
    'Resize' {
        Need $Letter 'Letter'
        $part = Get-Partition -DriveLetter $Letter
        $range = Get-PartitionSupportedSize -DriveLetter $Letter
        $target = if ($SizeGB -gt 0) { [uint64]$SizeGB * 1GB } else { [uint64]$range.SizeMax }
        if ($target -lt $range.SizeMin -or $target -gt $range.SizeMax) {
            throw "Size must be between $($range.SizeMin) and $($range.SizeMax) bytes. Growth needs unallocated space directly after the partition."
        }
        if ($target -lt $part.Size) {
            if (-not $AllowShrink) { throw 'This would shrink the partition. Back up, then add -AllowShrink.' }
            $disk = Get-Disk -Number $part.DiskNumber
            if ($disk.IsBoot -or $disk.IsSystem) { throw 'Shrinking a boot or system disk is refused.' }
        }
        if ($Execute -and $target -ne $part.Size) { Resize-Partition -DriveLetter $Letter -Size $target }
        Out-Result "$Letter`: $($part.Size) -> $target bytes" ($Execute -and $target -ne $part.Size)
    }
    'Rename' {
        Need $Letter 'Letter'
        if (-not $Label -and -not $NewLetter) { throw 'Give -Label or -NewLetter.' }
        $part = Get-Partition -DriveLetter $Letter
        $disk = Get-Disk -Number $part.DiskNumber
        if ($NewLetter -and ($disk.IsBoot -or $disk.IsSystem)) { throw 'Changing letters on a boot or system disk is refused.' }
        if ($Execute) {
            if ($Label) { Set-Volume -DriveLetter $Letter -NewFileSystemLabel $Label }
            if ($NewLetter) { Set-Partition -DriveLetter $Letter -NewDriveLetter $NewLetter }
        }
        Out-Result "$Letter`: label='$Label' letter='$NewLetter'" $Execute
    }
    'Initialize' {
        Need $Letter 'Letter'
        $disk = Get-ConfirmedDisk
        if ("$($disk.PartitionStyle)" -ne 'RAW') { throw 'Only a blank (RAW) disk can be initialized.' }
        if ($Execute) {
            Initialize-Disk -Number $disk.Number -PartitionStyle $Style
            New-Partition -DiskNumber $disk.Number -UseMaximumSize -DriveLetter $Letter | Out-Null
            Format-Volume -DriveLetter $Letter -FileSystem NTFS -NewFileSystemLabel $Label -Confirm:$false | Out-Null
        }
        Out-Result "disk $($disk.Number) ($($disk.UniqueId)) -> $Style NTFS $Letter`:" $Execute
    }
    'ConvertStyle' {
        $disk = Get-ConfirmedDisk
        if (@(Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue).Count) { throw 'Disk has partitions; converting would destroy data.' }
        if ($Execute) { Set-Disk -Number $disk.Number -PartitionStyle $Style }
        Out-Result "disk $($disk.Number) -> $Style" $Execute
    }
    'CreateVirtual' {
        Need $Letter 'Letter'
        $vhd = Get-VhdPath
        if ($SizeGB -lt 1) { throw '-SizeGB is required.' }
        if (Test-Path -LiteralPath $vhd) { throw 'That file already exists.' }
        if (Get-Partition -DriveLetter $Letter -ErrorAction SilentlyContinue) { throw "Drive letter $Letter is in use." }
        if ($Execute) {
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $vhd) | Out-Null
            Invoke-DiskPart @("create vdisk file=`"$vhd`" maximum=$($SizeGB * 1024) type=expandable", 'attach vdisk',
                'convert gpt', 'create partition primary', "format fs=ntfs quick label=`"$($Label -replace '"','')`"", "assign letter=$Letter")
            Register-Mount $vhd
        }
        Out-Result "create $SizeGB GB $vhd as $Letter`: with startup attach" $Execute
    }
    'ExpandVirtual' {
        $vhd = Get-VhdPath
        if (-not (Test-Path -LiteralPath $vhd)) { throw 'Virtual disk file not found.' }
        $image = Get-DiskImage -ImagePath $vhd
        if ([uint64]$SizeGB * 1GB -le $image.Size) { throw "-SizeGB must exceed the current size of $($image.Size) bytes." }
        if ($Execute) {
            if ($image.Attached) { Dismount-DiskImage -ImagePath $vhd | Out-Null }
            try { Invoke-DiskPart @("select vdisk file=`"$vhd`"", "expand vdisk maximum=$($SizeGB * 1024)") }
            finally { Mount-DiskImage -ImagePath $vhd | Out-Null }
            $number = (Get-DiskImage -ImagePath $vhd | Get-Disk).Number
            $data = Get-Partition -DiskNumber $number | Sort-Object Offset | Select-Object -Last 1
            $max = (Get-PartitionSupportedSize -DiskNumber $number -PartitionNumber $data.PartitionNumber).SizeMax
            Resize-Partition -DiskNumber $number -PartitionNumber $data.PartitionNumber -Size $max
        }
        Out-Result "expand $vhd to $SizeGB GB" $Execute
    }
    'Persist' {
        $vhd = Get-VhdPath
        if (-not (Test-Path -LiteralPath $vhd)) { throw 'Virtual disk file not found.' }
        if ($Execute) { Register-Mount $vhd }
        Out-Result "attach $vhd at startup" $Execute
    }
    'Unpersist' {
        $vhd = Get-VhdPath
        if ($Execute) { Unregister-ScheduledTask -TaskName (Get-TaskName $vhd) -Confirm:$false }
        Out-Result "stop attaching $vhd at startup" $Execute
    }
}
