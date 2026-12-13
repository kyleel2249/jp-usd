# JP-USD — Windows-first Storage Engineering Platform

**Status:** Windows .NET service/WPF control-plane prototype with signed-in operator SID authorization; automated self-contained Windows EXE packaging; bundled authenticated Python file-pool service and browser console; transactional whole-file replicas and hash-chained audit reference implementation. Not yet a production virtual block device or certified storage product.

## Windows application package
- `windows/JPUSD.Service` — LocalSystem Windows service with exact operator-SID named-pipe ACL and per-request client identity validation. Current native commands: identity, status and read-only physical-disk inventory.
- `windows/JPUSD.Desktop` — native WPF operator UI with identity/status, disk inventory and launch of the bundled file-pool console.
- `windows/PoolServiceLauncher.py` — PyInstaller entry point for the Python storage service.
- `windows/Install-JPUSD.ps1` — elevated staged installer targeting the system-drive root (`C:\\JP-USD` by default), with failure rollback and retained previous-version rollback.
- `windows/Setup-JPUSD.cmd` / `windows/Setup-JPUSD.ps1` — double-click bootstrapper; captures the interactive user's SID before UAC elevation, installs the full package, registers and starts the service, creates a Start Menu shortcut, and launches the desktop.
- `windows/Rollback-JPUSD.ps1` — swaps back to the retained previous application version.
- `.github/workflows/windows-exe.yml` — automatically builds the service EXE, desktop EXE and file-pool service EXE on relevant pushes to `main`.

## Download and install
Open the repository Actions tab and select the latest **Windows executable package** run. Download the artifact named `JP-USD-Windows-x64-<commit>` and extract it. Double-click `Setup-JPUSD.cmd` and approve the Windows UAC prompt. The bootstrapper installs the complete package under the system-drive root (normally `C:\JP-USD`), registers and starts the Windows service, authorizes the interactive Windows account that launched setup, creates a Start Menu shortcut, and opens the desktop. No manual PowerShell command is required. The installer retains the previous version for rollback.

The package is currently an unsigned CI build, not a publisher-signed commercial installer. Production signing and release remain gated on a verified publisher certificate, a validated driver package and independent hardware-validation evidence.

## File-pool management console
The WPF desktop launches the bundled `JPUSD.PoolService.exe` under the signed-in user's account and opens the local authenticated console. The Python API binds only to loopback and uses a generated bearer token in the user's `%USERPROFILE%\.jp-usd\control.token`. It supports member registration, whole-file replica placement, verification, interrupted transaction reconciliation and hash-chain audit verification.

## Operations: scrub, metrics and health
The file-pool service also provides a background **integrity scrub** (re-hash every copy, optional auto-repair from healthy copies, on demand or via `--scrub-interval`), a Prometheus `/api/metrics` endpoint, an unauthenticated minimal `/api/health` probe, failed-token lockout and a hardened console (CSP). See `docs/OPERATIONS.md`.

## Capacity testing and local drives
The console tests a drive's real capacity, and `windows/LocalDrive.ps1` presents removable-drive space as a fixed local disk. The installer places the drive tools in `Program Files\JP-USD\tools`. See `docs/CAPACITY_AND_LOCAL_DRIVES.md`.

## Manufacturing provisioning and firmware development
`windows/Provision-Drive.ps1` adds repeatable, dry-run-first provisioning for verified blank physical drives: GPT/MBR, NTFS/ReFS/exFAT/FAT32, configurable partition sizing, volume labels and allocation units, with serial + stable-ID confirmation and identity revalidation. See `docs/PROVISIONING.md`.

The current firmware manager supports inspection and guarded updates using verified vendor images; it is not a generic firmware binary patcher/compiler. Model-specific custom firmware editing requires a controller/SoC-specific source/build adapter, signed reproducible builds and a recovery procedure. See `docs/PROVISIONING.md` for the staged manufacturing workflow and required hardware profile.

## Manufacturing identity, controller catalog and per-drive lifecycle

The authenticated service catalogs 200+ supplied controller/chipset/HBA/RAID models and auto-creates a manufacturing record when inventory imports a drive with a stable unique ID and serial. Each record contains a stable JP-USD device ID, hardware fingerprint and evidence-based controller identification (IDENTIFIED / AMBIGUOUS / UNIDENTIFIED), editable revisioned firmware and provisioning profiles, firmware-version history, and append-only manufacturing test records. See `docs/MANUFACTURING_PLATFORM.md`.

Controller catalog membership is not a claim that the hardware is detected. Exact model strings must be present in controller/PCI/PnP evidence; a disk brand or marketing model alone is insufficient. Unknown hardware remains explicitly UNIDENTIFIED. Firmware profiles are engineering manifests, not generic binary patchers or flashers; controller-specific SDKs, board/flash layouts, reproducible builds, signing and recovery are required before real firmware deployment.

API: `GET /api/manufacturing/controllers`, `GET /api/manufacturing/devices`, `GET /api/manufacturing/devices/{unique_id}`, `PUT /api/manufacturing/devices/{unique_id}/profiles/{firmware|provisioning}`, `POST /api/manufacturing/devices/{unique_id}/firmware-history`, and `POST /api/manufacturing/devices/{unique_id}/tests`.

## Reference storage engine
SQLite WAL/FULL metadata, whole-file allocation, synchronous file replicas, streaming SHA-256 checks, staged writes, expected-replica metadata, interrupted transaction reconciliation, hash-chained audit log and a file-backed RAID-5 WAL reference backend with tests. These are userspace reference components, not a kernel-integrated block-storage implementation.

## Native Windows physical storage backend
The Windows package includes a guarded integration with Microsoft's Storage Spaces provider for physical-disk inventory, preflight planning, pool and virtual-disk creation, and repair/rebuild job monitoring. See `docs/WINDOWS_STORAGE_SPACES_BACKEND.md`. The create workflow requires explicit execution, exact physical-disk identity confirmation, a data-loss acknowledgement and PowerShell confirmation.

Storage Spaces consumes whole eligible physical disks; it cannot claim only arbitrary unallocated partition ranges. The JP-USD Storport/physical raw-disk implementation, partial-disk reservation, hardware validation, driver signing and Microsoft certification are not complete. Do not use the file-backed lab engine for production data.

## Shared pools and independent drives
The authenticated local API includes a persistent storage-topology catalogue. It can import read-only Windows disk inventory, keep non-removable disks in an independent-fixed role, and create shared-pool topology plans spanning mixed supported drive types and models. See `docs/STORAGE_TOPOLOGY_CATALOG.md`.

This is a topology/control-plane milestone, not raw-device pooling: pool members are explicitly marked pending physical backend integration and active pool capacity remains zero until a validated block backend reserves extents. No physical disk is formatted or modified by inventory import or topology assignment. The file-backed `ExtentBlockPool` remains a test/reference engine.

## Block RAID core and release tooling
`windows/JPUSD.BlockRaid` is a portable C RAID-1/RAID-5 block engine with a write-intent journal, generation-fenced superblocks, degraded I/O, rebuild and scrub, host-tested with fault injection (`docs/BLOCK_RAID.md`). A Production Storport package flavor, attestation CAB builder, attested-package verifier and Windows validation scripts are in `windows/` (`docs/ATTESTATION_AND_VALIDATION.md`). None of this is hardware-validated or Microsoft-approved.

## Production blockers
Not yet done: runtime proof of the Storport virtual storage driver on a Windows kernel; an OS-visible pooled block device; a physical-member backend connecting the host-tested block RAID core to the driver; Driver Verifier/HLK or physical hardware validation (Static Driver Verifier is retired from the pinned WDK; CodeQL is the static-analysis path); a signed, installable INF/CAT package; and Microsoft attestation/WHQL approval. The WDK workflow uses Microsoft's WDK NuGet package on the `windows-2025-vs2026` hosted runner. The release workflow remains fail-closed until publisher signing, installable package files and independent production-validation evidence are present. See `docs/PRODUCTION_RELEASE_GATES.md` and `docs/IMPLEMENTATION_STATUS.md`.
