# Production release gates

A production release is blocked until every gate has objective, independently reviewable evidence.

## Windows SDK and WDK
- [x] Pinned Visual Studio 2026, Windows SDK and WDK NuGet package versions restored and verified by successful hosted CI build.
- [x] WDM foundation builds x64 with warnings-as-errors in GitHub Actions (toolchain gate only; not a storage driver).
- [ ] Supported Storport virtual miniport or other Microsoft-supported virtual-storage architecture selected and implemented.
- [ ] Virtual block device implements request lifetime, cancellation, queueing, flush/FUA, PnP/power, surprise removal, capacity/alignment, error propagation and teardown.
- [ ] INF/CAT package generated and validated; Static Driver Verifier and Code Analysis clean.
- [ ] Driver Verifier on isolated sacrificial systems; kernel crash dumps triaged.
- [ ] HLK storage, PnP, power, surprise-removal, flush/FUA, queue, alignment and stress suites pass.
- [ ] Publisher signing, timestamp verification, revocation validation and Microsoft attestation/WHQL evidence attached.

## Data protection
- [ ] Block RAID layouts/parity independently validated; WAL ordering, barriers, flush/FUA and torn writes tested on target hardware.
- [ ] Degraded mode, rebuild throttling, scrub, latent-sector errors and interrupted rebuild tested.
- [ ] RAID-5 tolerates one member failure only; it is not a backup.
- [ ] Raw-device operations enforce identity binding, protected-volume exclusions, verified backup and audit.

## Desktop, operator identity and installer
- [ ] Operator SID allow-list and client impersonation are reviewed on supported Windows versions.
- [ ] Native privileged service API has command-level authorization, revalidation, audit and bounded request handling.
- [ ] Full pool, RAID, health, recovery and device-management desktop workflows.
- [ ] Transactional install/upgrade/rollback/uninstall preserves application configuration and user data.
- [ ] Publisher signing identity protected in release secrets/HSM; timestamped signed binaries.
- [ ] Recovery and compatibility matrix verified.

## Current verified status
Repository contains a Windows .NET service/WPF control-plane prototype, an authenticated Python file-level pool reference service, a file-backed RAID-5 reference backend, a WDM build-foundation source project, and automated Windows executable packaging. The WDM foundation has passed an x64 WDK compile and produced an unsigned lab .sys, but it is not a virtual disk or storage driver. The hosted WDK workflow can compile the current foundation, but Driver Verifier/HLK and physical hardware tests require an isolated dedicated Windows test environment. Hosted CI cannot acquire publisher credentials or submit a Microsoft signing package. The selected Storport architecture and implementation contract are documented in docs/STORPORT_VMINIPORT_DESIGN.md; no miniport code exists yet. Do not label any build production-ready until every gate is evidenced.
