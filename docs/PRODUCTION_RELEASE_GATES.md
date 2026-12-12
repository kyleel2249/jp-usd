# Production release gates

A production release is blocked until every gate has objective evidence.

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

## Desktop and installer
- [ ] Native desktop uses authenticated service API; no arbitrary raw-device writes from UI.
- [ ] UI/service privilege separation, explicit elevation, ACL review and audit.
- [ ] Transactional install/upgrade/rollback/uninstall preserves user data.
- [ ] Publisher signing identity protected in release secrets/HSM; timestamped signed binaries.
- [ ] Recovery and compatibility matrix verified.

## Current verified status
Repository contains Windows .NET service/WPF inventory prototype, Python file-level pool and file-backed RAID-5 reference backend, and a WDM build-foundation source project with gated build/release automation. The WDM foundation is not a virtual disk or storage driver. Hosted execution here cannot install WDK, run Driver Verifier/HLK, access physical test devices, obtain publisher credentials, or submit a Microsoft signing package. Do not label any build production-ready until every gate is evidenced.
