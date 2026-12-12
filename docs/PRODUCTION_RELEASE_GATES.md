# Production release gates

A production release is blocked until every gate has objective, independently reviewable evidence.

## Windows SDK and WDK
- [x] Pinned Visual Studio 2026, Windows SDK and WDK NuGet package versions restored and verified by successful hosted CI build.
- [x] WDM foundation builds x64 with warnings-as-errors in GitHub Actions (toolchain gate only; not a storage driver).
- [x] Storport callback scaffold builds x64 with warnings-as-errors and passes WDK Universal ApiValidator in GitHub Actions (compile/API-layering gate only; it still returns NO_DEVICE for all SRBs).
- [x] Bounded `IOCTL_MINIPORT_PROCESS_SERVICE_IRP` status callback and versioned wire-layout host tests compile and pass WDK Universal ApiValidator; no service-side device discovery/client or bulk I/O transport exists yet.
- [x] Storport VMiniport selected; a separate WDK project registers the documented virtual-adapter callbacks and fails requests closed while no backend is attached.
- [ ] OS-visible virtual disk implements real READ/WRITE/flush, durable request queueing, cancellation, timeout, PnP/power, surprise removal, capacity/alignment, error propagation and teardown.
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
Repository contains a Windows .NET service/WPF control-plane prototype, an authenticated Python file-level pool reference service, a file-backed RAID-5 reference backend with versioned checksummed WAL validation, a WDM build-foundation project, a separate Storport VMiniport callback scaffold, and automated Windows executable packaging. The WDM foundation has passed an x64 WDK compile and produced an unsigned lab .sys. The Storport callback scaffold is not yet a working disk: it returns NO_DEVICE for all SRBs, has no durable backend or service data path, and is not included in the installer. The new Storport source compiles and links in CI. Detailed diagnostics identified the ApiValidator failure as an x86 MSBuild selection that invoked a missing x86 ApiValidator.exe in the WDK NuGet package. The WDK workflow now selects x64 MSBuild, and the corrected post-link validation is pending; no Storport build gate is claimed green. Driver Verifier/HLK and physical hardware tests require an isolated dedicated Windows test environment. Hosted CI cannot acquire publisher credentials or submit a Microsoft signing package. See docs/STORPORT_VMINIPORT_DESIGN.md for the interface and acceptance contract. Do not label any build production-ready until every gate is evidenced.
