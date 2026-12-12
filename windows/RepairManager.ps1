<#
JP-USD repair manager. Changes are a dry run unless -Execute.
  Diagnose                      health, wear, temperature and error counts (read-only)
  Scan     -Letter D            check the file system without changing it
  Rescue   -Letter D -Destination E:\Rescue    copy files off a suspect drive
  Fix      -Letter D [-Deep]    repair the file system (-Deep takes the volume offline)
  Online   -DiskNumber 2        clear offline and read-only flags
Fix and Online refuse an unhealthy disk unless -DataBackedUp is given.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Diagnose','Scan','Rescue','Fix','Online')][string]$Action,
    [ValidatePattern('^[A-Za-z]$')][string]$Letter,
    [int]$DiskNumber = -1,
    [string]$Destination,
    [switch]$Deep,
    [switch]$DataBackedUp,
    [switch]$Execute
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

function Get-DiskHealth($Number) {
    $states = @("$((Get-Disk -Number $Number).HealthStatus)")
    $states += @(Get-PhysicalDisk | Where-Object { "$($_.DeviceId)" -eq "$Number" } | ForEach-Object { "$($_.HealthStatus)" })
    $bad = @($states | Where-Object { $_ -ne 'Healthy' })
    if ($bad.Count) { return $bad[0] }
    return 'Healthy'
}
function Assert-SafeToWrite($Number) {
    $health = Get-DiskHealth $Number
    if ($health -ne 'Healthy' -and -not $DataBackedUp) {
        throw "Disk $Number reports '$health'. Repairs can finish off a failing drive: run Rescue first, then add -DataBackedUp."
    }
}
function Out-Result($Detail, $Done) {
    [pscustomobject]@{ action = $Action; detail = "$Detail"; executed = [bool]$Done } | ConvertTo-Json -Compress
}

switch ($Action) {
    'Diagnose' {
        $rows = foreach ($d in Get-PhysicalDisk) {
            $r = $null
            try { $r = $d | Get-StorageReliabilityCounter } catch { }
            [pscustomobject]@{ disk = $d.DeviceId; name = $d.FriendlyName; health = "$($d.HealthStatus)"; status = "$($d.OperationalStatus)"
                temperatureC = $(if ($r) { $r.Temperature }); wearPercent = $(if ($r) { $r.Wear })
                readErrors = $(if ($r) { $r.ReadErrorsUncorrected }); writeErrors = $(if ($r) { $r.WriteErrorsUncorrected }) }
        }
        ConvertTo-Json -InputObject @($rows)
    }
    'Scan' {
        if (-not $Letter) { throw '-Letter is required.' }
        Out-Result (Repair-Volume -DriveLetter $Letter -Scan) $true
    }
    'Rescue' {
        if (-not $Letter -or -not $Destination) { throw '-Letter and -Destination are required.' }
        if ($Destination -notmatch '^[A-Za-z]:\\') { throw '-Destination must be a full path such as E:\Rescue.' }
        $source = Get-Partition -DriveLetter $Letter
        $target = Get-Partition -DriveLetter $Destination.Substring(0, 1)
        if ($source.DiskNumber -eq $target.DiskNumber) { throw 'Destination must be on a different physical disk.' }
        $detail = "$Letter`:\ -> $Destination"
        if ($Execute) {
            & robocopy.exe "$Letter`:\" $Destination /E /XJ /R:1 /W:1 /NP "/LOG+:$($Destination.TrimEnd('\'))-rescue.log" | Out-Null
            if ($LASTEXITCODE -ge 8) { $detail += ' (INCOMPLETE: some files could not be copied; see the log)' }
        }
        Out-Result $detail $Execute
    }
    'Fix' {
        if (-not $Letter) { throw '-Letter is required.' }
        Assert-SafeToWrite (Get-Partition -DriveLetter $Letter).DiskNumber
        $result = "would repair $Letter`:"
        if ($Execute) {
            if ($Deep) { $result = Repair-Volume -DriveLetter $Letter -OfflineScanAndFix }
            else {
                Repair-Volume -DriveLetter $Letter -Scan | Out-Null
                $result = Repair-Volume -DriveLetter $Letter -SpotFix
            }
        }
        Out-Result $result $Execute
    }
    'Online' {
        if ($DiskNumber -lt 0) { throw '-DiskNumber is required.' }
        Assert-SafeToWrite $DiskNumber
        if ($Execute) {
            $disk = Get-Disk -Number $DiskNumber
            if ($disk.IsOffline) { Set-Disk -Number $DiskNumber -IsOffline $false }
            if ($disk.IsReadOnly) { Set-Disk -Number $DiskNumber -IsReadOnly $false }
        }
        Out-Result "bring disk $DiskNumber online and writable" $Execute
    }
}
