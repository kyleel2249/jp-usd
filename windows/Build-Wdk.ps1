#Requires -Version 5.1
[CmdletBinding()]
param([ValidateSet('Debug','Release')][string]$Configuration='Release',[string]$Platform='x64')
$ErrorActionPreference='Stop'
$repoRoot=Split-Path -Parent $PSScriptRoot
& (Join-Path $PSScriptRoot 'Test-WdkEnvironment.ps1') | Write-Output
$msbuild=(Get-Command msbuild.exe -ErrorAction Stop).Source
if ($msbuild -notmatch '[\\/]amd64[\\/]') { throw "The WDK NuGet ApiValidator requires x64 MSBuild. Resolved MSBuild path: $msbuild" }
Write-Host "Using x64 MSBuild: $msbuild"

$projects = @(
    @{ Name='WDM foundation smoke test'; Path=(Join-Path $PSScriptRoot 'JPUSD.Driver\JPUSD.Driver.vcxproj'); Output=(Join-Path $repoRoot "artifacts\driver\$Configuration\JPUSD.Foundation.sys") },
    @{ Name='Storport VMiniport lab scaffold'; Path=(Join-Path $PSScriptRoot 'JPUSD.Storport\JPUSD.Storport.vcxproj'); Output=(Join-Path $repoRoot "artifacts\driver\storport\$Configuration\JPUSD.Storport.Lab.sys") }
)

$results = @()
foreach ($project in $projects) {
    if (-not (Test-Path -LiteralPath $project.Path -PathType Leaf)) {
        throw "WDK project missing: $($project.Path)"
    }
    Write-Host "Building $($project.Name): $($project.Path)"
    & $msbuild $project.Path /restore /m /nologo /v:detailed "/p:Configuration=$Configuration" "/p:Platform=$Platform" /p:SignMode=Off
    if ($LASTEXITCODE -ne 0) {
        throw "WDK MSBuild failed for $($project.Name) with exit code $LASTEXITCODE"
    }
    if (-not (Test-Path -LiteralPath $project.Output -PathType Leaf)) {
        throw "Expected driver output missing for $($project.Name): $($project.Output)"
    }
    $hash = Get-FileHash -LiteralPath $project.Output -Algorithm SHA256
    $signature = Get-AuthenticodeSignature -LiteralPath $project.Output
    $packageFiles = @()
    if ($project.Name -like 'Storport*') {
        foreach ($extension in @('.sys','.inf','.cat')) {
            $packageFile = Join-Path (Join-Path (Split-Path -Parent $project.Output) "JPUSD.Storport") ("JPUSD.Storport.Lab" + $extension)
            if (-not (Test-Path -LiteralPath $packageFile -PathType Leaf)) {
                throw "Expected lab driver package file missing: $packageFile"
            }
            $packageHash = Get-FileHash -LiteralPath $packageFile -Algorithm SHA256
            $packageFiles += [pscustomobject]@{
                Path=$packageFile
                Length=(Get-Item $packageFile).Length
                Sha256=$packageHash.Hash
            }
        }
        $infVerif = Get-ChildItem -Path (Join-Path $env:USERPROFILE '.nuget\packages\microsoft.windows.wdk.x64\10.0.28000.2526\c') -Filter InfVerif.exe -File -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match '[\\/]x64[\\/]InfVerif\.exe    }
    $results += [pscustomobject]@{
        Name=$project.Name
        Driver=$project.Output
        Length=(Get-Item $project.Output).Length
        Sha256=$hash.Hash
        SignatureStatus=$signature.Status
        PackageFiles=$packageFiles
    }
}
$results | ConvertTo-Json -Depth 4
 } |
            Select-Object -First 1
        if (-not $infVerif) {
            $toolRoot = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\Tools'
            if (Test-Path -LiteralPath $toolRoot) {
                $infVerif = Get-ChildItem -Path $toolRoot -Filter InfVerif.exe -File -Recurse -ErrorAction SilentlyContinue |
                    Where-Object { $_.FullName -match '[\\/]x64[\\/]InfVerif\.exe    }
    $results += [pscustomobject]@{
        Name=$project.Name
        Driver=$project.Output
        Length=(Get-Item $project.Output).Length
        Sha256=$hash.Hash
        SignatureStatus=$signature.Status
        PackageFiles=$packageFiles
    }
}
$results | ConvertTo-Json -Depth 4
 } |
                    Select-Object -First 1
            }
        }
        if (-not $infVerif) { throw 'InfVerif.exe was not found in the pinned WDK/SDK tool roots.' }
        $packageInf = Join-Path (Join-Path (Split-Path -Parent $project.Output) 'JPUSD.Storport') 'JPUSD.Storport.Lab.inf'
        foreach ($mode in @('/w','/h')) {
            Write-Host "Running InfVerif $mode on lab-only Storport INF"
            & $infVerif.FullName $mode $packageInf
            if ($LASTEXITCODE -ne 0) { throw "InfVerif $mode failed with exit code $LASTEXITCODE" }
        }
    }
    $results += [pscustomobject]@{
        Name=$project.Name
        Driver=$project.Output
        Length=(Get-Item $project.Output).Length
        Sha256=$hash.Hash
        SignatureStatus=$signature.Status
        PackageFiles=$packageFiles
    }
}
$results | ConvertTo-Json -Depth 4
