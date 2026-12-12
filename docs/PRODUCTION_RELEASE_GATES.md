# Production release gates

A production release is blocked until every gate has objective, independently reviewable evidence.

## Windows SDK and WDK
- [ ] Dedicated patched Windows build host with pinned Visual Studio, SDK and WDK versions.
- [ ] Isolated WDK Actions runner labelled self-hosted, windows, x64, wdk.
- [ ] WDM foundation builds x64 with warnings-as-errors (toolchain gate only; not a storage driver).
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
Repository contains a Windows .NET service/WPF control-plane prototype, an authenticated Python file-level pool reference service, a file-backed RAID-5 reference backend, a WDM build-foundation source project, and automated Windows executable packaging. The WDM foundation is not a virtual disk or storage driver. The WDK workflow currently requires a dedicated self-hosted runner that is not available. Hosted CI cannot perform Driver Verifier/HLK, physical hardware tests, acquire publisher credentials, or submit a Microsoft signing package. Do not label any build production-ready until every gate is evidenced.
