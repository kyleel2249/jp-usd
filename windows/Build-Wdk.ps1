#Requires -Version 5.1
[CmdletBinding()]
param([ValidateSet('Debug','Release')][string]$Configuration='Release',[string]$Platform='x64')
$ErrorActionPreference='Stop'
$repoRoot=Split-Path -Parent $PSScriptRoot
& (Join-Path $PSScriptRoot 'Test-WdkEnvironment.ps1') | Write-Output
$msbuild=(Get-Command msbuild.exe -ErrorAction Stop).Source
$project=Join-Path $PSScriptRoot 'JPUSD.Driver\JPUSD.Driver.vcxproj'
& $msbuild $project /restore /m /nologo /v:minimal "/p:Configuration=$Configuration" "/p:Platform=$Platform" /p:SignMode=Off
if($LASTEXITCODE -ne 0){throw "WDK MSBuild failed with exit code $LASTEXITCODE"}
$driver=Join-Path $repoRoot "artifacts\driver\$Configuration\JPUSD.Foundation.sys"
if(-not(Test-Path -LiteralPath $driver -PathType Leaf)){throw "Expected driver output missing: $driver"}
$hash=Get-FileHash -LiteralPath $driver -Algorithm SHA256
$signature=Get-AuthenticodeSignature -LiteralPath $driver
[pscustomobject]@{Configuration=$Configuration;Platform=$Platform;Driver=$driver;Length=(Get-Item $driver).Length;Sha256=$hash.Hash;SignatureStatus=$signature.Status}|ConvertTo-Json
