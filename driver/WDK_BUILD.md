# WDK build and validation pipeline

The WDK is a host-side dependency and is not vendored. Use a supported Windows build host with Visual Studio 2022 Desktop C++, a mutually compatible Windows SDK and WDK, MSBuild, Code Analysis and Static Driver Verifier. Run `windows/Test-WdkPrerequisites.ps1` in an elevated PowerShell session to inventory prerequisites. Set `JPUSD_WDK_INSTALLER` to a local installer path to verify its Authenticode status; a valid signature is required before trusting an installer. The script does not install or execute an installer.

CI release gates: detect WDK targets and fail closed if absent; build Debug and Release x64; run Code Analysis/Static Driver Verifier where supported; run unit and service tests; emit unsigned test artifacts only; require protected release environment for publisher signing; then execute Driver Verifier, HLK storage tests, crash-dump review, power interruption, surprise removal, flush/FUA, alignment, queue-depth and soak tests on dedicated hardware.

No .sys, INF, CAT, Storport/KMDF driver project, publisher certificate, signed installer or HLK report is currently present. A real virtual block driver needs a complete storage request path, cancellation, PnP/power, flush/FUA and recovery semantics; a placeholder device object is not a virtual disk.
