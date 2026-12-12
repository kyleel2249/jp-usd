# Implementation status — 2026-12-12

## Implemented source and automation
- Windows .NET 8 LocalSystem service with named-pipe access limited to SYSTEM, local Administrators and the exact installing operator SID stored in HKLM\\SOFTWARE\\JPUSD.
- Per-request named-pipe client impersonation and SID revalidation; arbitrary command execution is not exposed.
- Native WPF operator UI for identity/status, read-only disk inventory and launch of the bundled file-pool console.
- Elevated staged Windows installer, service registration, rollback on failed upgrade and retained previous-version rollback script.
- GitHub Actions workflow builds self-contained win-x64 single-file Windows service and desktop EXEs plus a bundled PyInstaller file-pool service EXE; it uploads a 30-day ZIP artifact on relevant pushes to main.
- Python loopback management API with bearer token, constant-time comparison, request-size limits, loopback CORS allow-list, embedded static console, member registration, file object placement, verification, recovery and audit endpoints.
- Python transactional file-pool reference engine with SQLite WAL/FULL, whole-file replicas, streaming SHA-256, staging, POSIX directory sync, expected-replica metadata and interrupted transaction reconciliation.
- Hash-chained audit log with verification; append fails closed if existing chain integrity is broken.
- File-backed RAID-5 reference engine with rotating XOR parity, stripe WAL replay, single-member reconstruction/rebuild tests, versioned checksummed journals, strict member/stripe/block-length validation, POSIX directory fsync after journal replace/removal, and deterministic crash-injection recovery tests after each of three member-write boundaries. Windows directory-entry durability is not yet proven by this Python reference engine. Windows directory-entry durability is not yet proven by this Python reference engine.
- Guarded raw-device operation planning with exact identity, backup evidence, protected-volume exclusions and firmware package validation only.
- Python unit tests for engine, RAID-5, device safety, audit chain and authenticated local API.

## Operator access
The installer authorizes the Windows SID of the account running the elevated installer. The service runs as LocalSystem and brokers only explicit commands to that SID; the user does not need direct access to SYSTEM. This does not add the account to the Windows Administrators group. Native service operations currently remain identity/status/inventory only. File-pool operations run as the signed-in user through the separate token-authenticated Python service. Administrative raw-device mutations are not enabled.

## Not production-complete or validated
- A separate Storport VMiniport WDK project now registers the documented StorPortInitialize entry point and required virtual-adapter callbacks (find adapter, initialize, StartIo, adapter control, reset, and resource teardown). It configures a virtual adapter but deliberately completes all SRBs as NO_DEVICE because no durable block backend is attached. It does not expose a usable disk, does not perform READ/WRITE/flush, and is not installable. A bounded versioned control/status reverse-callback handler using IOCTL_MINIPORT_PROCESS_SERVICE_IRP has now been added; it reports adapter state and explicitly reports no block capabilities. It is not the bulk data path. The callback implementation, compile-time wire-layout assertions, host protocol ABI test, and WDK Universal ApiValidator all passed again with request-ID correlation in run 48930898004; runtime communication with a real service/device handle remains untested. This is an integration scaffold, not a functioning virtual storage driver.
- No kernel-integrated block pooling, production block RAID/parity, flush/FUA correctness, power-fail atomicity or block recovery.
- Python pool is a file-level userspace reference engine; recovery and journal tests are not proof of production durability across arbitrary hardware/OS crashes.
- Native service has no pool mutation API and WPF UI has no complete native RAID/health/recovery/raw-device workflows.
- Pure C SCSI CDB validation helper parses a deliberately narrow command set and rejects unsupported flags, invalid lengths, out-of-range LBAs and oversized transfers. Host-side regression tests compile and run separately from the kernel-mode projects, including 250,000 deterministic fuzz cases per WDK workflow run. The helper is not yet called by the Storport miniport and performs no block I/O.
- WDK build pipeline uses pinned Microsoft's WDK NuGet packages on a Windows 2025 / Visual Studio 2026 hosted runner. CI successfully compiled the x64 WDM foundation and uploaded an unsigned 5 KB .sys artifact; this is only a no-device toolchain foundation, not a storage driver. Latest Python storage-engine tests and Windows executable packaging workflows completed successfully. A subsequent WDK build exposed a CRT-header collision because the portable parser source was incorrectly compiled into the kernel-mode WDM foundation; that source has now been removed from the WDM project and remains host-tested separately. The corrected WDK foundation build passed on commit 678d931fcd3478a7b12443e2c313db3ebed428c4. A separate Storport miniport project has since been added to the WDK build script; its first compile is pending.
- Driver Verifier, Static Driver Verifier, HLK, kernel debugging, power-loss, surprise-removal, soak and physical device compatibility testing have not run.
- A lab-only root-enumerated INF source has been added, but no validated INF/CAT package has been produced yet. The first Inf2Cat run found the SYS binary missing from the package directory; the project now adds `$(TargetPath)` to `FilesToPackage` and the package-path verification is rerunning. The lab INF is not included in the production installer. No publisher-signed kernel driver, Microsoft attestation/WHQL, signed MSI, secure updater or certification evidence exists.
- GitHub Windows EXE artifact is an unsigned CI package, not a production-signed installer.
- No generic firmware flasher or unrestricted raw-disk destructive executor.
- Live trading workloads remain isolated; no trading app or broker integration is present.

## Release rule
No production storage release until every gate in docs/PRODUCTION_RELEASE_GATES.md is evidenced. Never install the WDM foundation as a storage driver or describe it as a virtual disk.
