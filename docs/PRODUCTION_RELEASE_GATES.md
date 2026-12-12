# Production release gates

A release is blocked until every gate has evidence attached to the release record.

## Windows driver and service
- [ ] Windows 11/Server build host with compatible Visual Studio, SDK and WDK installed and version-pinned.
- [ ] Complete Storport virtual miniport or validated Microsoft-supported virtual-disk driver implementation; no placeholder device object.
- [ ] Build Debug/Release x64; inspect .sys, INF and CAT; static analysis and Static Driver Verifier clean.
- [ ] User-mode service with authenticated local IPC, ACLs, least-privilege broker, explicit elevation, request validation, audit and recovery.
- [ ] OS-visible virtual disk verified in Disk Management, PowerShell Storage cmdlets, DiskPart read-only inspection and filesystem mount tests.
- [ ] Driver Verifier on isolated sacrificial test systems; kernel crash dumps triaged.
- [ ] HLK storage, PnP, power, surprise-removal, flush/FUA, queue, alignment and stress suites pass.
- [ ] Hardware matrix covers SATA HDD/SSD, NVMe, USB mass-storage, SD readers, removable flash, DAS and supported network backends. Record exact models, firmware and controller IDs.
- [ ] Power-cut and cable-pull fault injection; crash-consistent replay and data-integrity verification.

## Data protection
- [ ] Block RAID layouts and parity validated against independent reference vectors.
- [ ] Write-ahead log ordering, barriers, flush/FUA and torn-write behavior validated on target hardware.
- [ ] Degraded-mode policy, rebuild throttling, scrub, latent-sector-error handling and rebuild interruption tests.
- [ ] RAID-5 tolerates one member failure only; it is not a backup and cannot recover two simultaneous failures.
- [ ] No raw-device operation bypasses identity binding, protected-volume exclusions, verified backup and audit.

## Desktop and installer
- [ ] Native desktop app talks only to authenticated service API; no direct arbitrary raw-device writes from UI.
- [ ] Per-user UI and elevated service separated; signed binaries and ACL review.
- [ ] Installer installs service/driver transactionally, validates signatures, supports rollback and preserves user data.
- [ ] Publisher code-signing identity protected in release secrets/HSM; timestamped signing and revocation validation.
- [ ] Microsoft attestation/WHQL submission and resulting signed package attached.
- [ ] Uninstall, upgrade, rollback and recovery tested.

## Current verified status
The repository contains a Python file-level pool and a file-backed RAID-5 reference backend. The RAID-5 backend is not a production block device, not a kernel driver, and not a substitute for hardware testing. This hosted environment cannot install WDK, run Driver Verifier/HLK, access physical test devices, obtain publisher credentials, or submit a Microsoft signing package. Never publish a release as production-ready until all gates above are evidenced.
