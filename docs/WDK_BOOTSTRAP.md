# Windows SDK/WDK build pipeline

## Current WDK source boundary

windows/JPUSD.Driver/JPUSD.Driver.vcxproj is a minimal x64 WDM foundation to prove the WDK compiler/linker pipeline. It creates no device object, exposes no disk, accepts no IOCTLs, and performs no storage I/O. It is not a virtual-disk, Storport, KMDF storage, or production driver. No INF/CAT install package is produced.

## Build host

Use a dedicated Windows 11 or Windows Server build host with Visual Studio 2022 and Desktop development with C++, a matching Windows SDK and WDK, MSBuild and PowerShell 5.1+.

Run:

```powershell
.\windows\Test-WdkEnvironment.ps1
.\windows\Build-Wdk.ps1 -Configuration Release -Platform x64
```

The unsigned lab artifact is written to artifacts/driver/Release/JPUSD.Foundation.sys. Never install unsigned lab artifacts on production machines.

## CI runner

The Windows WDK driver build workflow requires a dedicated self-hosted runner labelled self-hosted, windows, x64, wdk. Install and maintain the SDK/WDK on that runner, isolate it from production, patch it, and restrict repository access. GitHub-hosted windows-latest is used for .NET SDK/WPF; WDK is not assumed to be installed there.

## Release policy

The JP-USD gated release workflow fails closed unless protected publisher-signing secrets exist and installable INF/CAT files exist. It additionally blocks release while the real virtual-storage driver and hardware validation remain incomplete. Never commit certificates or passwords.

The previously supplied WDK installer was statically identified as a PE32 executable (SHA-256 ef1f16051b03564e20788ccee17262bee6e032ce4dd8dcfcafa6bf1ec1a90e03). Its Authenticode publisher was not verified; do not execute until signature is Valid and signer is Microsoft.

## Remaining engineering gates

Implement a supported virtual-storage architecture and validate request lifetime, cancellation, queueing, flush/FUA, PnP/power, surprise removal, capacity/alignment, error propagation, teardown, crash recovery and hardware compatibility. Require Code Analysis/Static Driver Verifier, Driver Verifier on sacrificial systems, HLK, randomized I/O, power-loss tests, filesystem recovery, signed CAT/INF packaging, publisher signing and Microsoft attestation/WHQL where applicable.
