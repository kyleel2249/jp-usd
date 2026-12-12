# Windows WDK bootstrap and driver release gates

## Uploaded installer

The user supplied `wdksetup(1).exe`. Static inspection identified a PE32 Windows GUI executable, 1,405,536 bytes, SHA-256:

`ef1f16051b03564e20788ccee17262bee6e032ce4dd8dcfcafa6bf1ec1a90e03`

This is not proof of publisher authenticity. Before running it on a Windows build host, verify:

```powershell
Get-AuthenticodeSignature .\wdksetup(1).exe | Format-List *
Get-FileHash .\wdksetup(1).exe -Algorithm SHA256
```

Proceed only when the signature status is Valid and the signer is the expected Microsoft publisher. The installer has not been executed by this project automation.

## Build-host prerequisites

- Supported Windows 11 or Windows Server build host.
- Visual Studio 2022 with Desktop development with C++.
- Matching Windows SDK and Windows Driver Kit (WDK).
- MSBuild and WDK driver build targets.
- Separate sacrificial test machine with kernel debugging configured.
- Test certificate for isolated test-signing only; never distribute a test-signed driver.

## Build checks

Run from an elevated Developer PowerShell after installing a matching WDK:

```powershell
.\windows\Test-WdkEnvironment.ps1
```

The script reports toolchain presence only. It does not claim to compile or validate a driver.

## Driver architecture gate

The project must choose and prototype a Microsoft-supported virtual storage architecture (Storport virtual miniport or a supported virtual-disk framework) before implementing request dispatch. A real driver must correctly implement request lifetime, cancellation, queueing, flush/FUA, PnP/power, surprise removal, capacity and alignment reporting, error propagation and teardown. User-mode service calls must never block kernel dispatch.

## Required validation before deployment

1. Static Driver Verifier / Code Analysis and compiler warnings-as-errors.
2. Driver Verifier on isolated test systems, with crash-dump triage.
3. HLK storage and device compatibility suites.
4. Randomized I/O, queue-depth, flush/FUA and boundary testing.
5. Power interruption, surprise removal, reset and reconnect testing.
6. Filesystem consistency and recovery after injected faults.
7. Hardware matrix across supported controller, bus and device firmware combinations.
8. Publisher signing and Microsoft attestation/WHQL as applicable.

No SYS, INF, CAT, signed driver or production installer is produced by this repository revision.
