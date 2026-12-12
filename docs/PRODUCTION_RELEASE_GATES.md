# Production release gates

A production release is blocked until every gate has objective, independently reviewable evidence.

## Windows SDK and WDK
- [x] Pinned Visual Studio 2026, Windows SDK and WDK NuGet package versions restored and verified by successful hosted CI build.
- [x] WDM foundation builds x64 with warnings-as-errors in GitHub Actions (toolchain gate only; not a storage driver).
- [x] Storport callback scaffold builds x64 with warnings-as-errors and passes WDK Universal ApiValidator in GitHub Actions (compile/API-layering gate only; it still returns NO_DEVICE for all SRBs).
- [x] Bounded `IOCTL_MINIPORT_PROCESS_SERVICE_IRP` status callback and versioned wire-layout host tests compile and pass WDK Universal ApiValidator.
- [ ] Optional v2 service worker and WAL-backed file target compile and pass Windows integration tests; source has been added; the initial build exposed an invalid C# regex escape, which was corrected, and the Windows native service/WPF build passed on commit `c109a794` (run `48976781178`). The latest self-contained packaging build remains pending.
- [x] Storport VMiniport selected; a separate WDK project registers the documented virtual-adapter callbacks and fails requests closed while no backend is attached.
- [ ] OS-visible virtual disk implements real READ/WRITE/flush, durable request queueing, cancellation, timeout, PnP/power, surprise removal, capacity/alignment, error propagation and teardown.
- [x] Userspace file-backed extent reference engine persists virtual-LBA mappings and tests cross-member READ/WRITE/FLUSH and 4K alignment; this is not physical-disk or Storport integration.
- [x] Lab-only INF/CAT generated; WDK DPVerifier, Inf2Cat signability, and InfVerif `/w` and `/h` pass in run 48932272784. The package SYS, INF and CAT are included in the unsigned lab artifact.
- [ ] Production INF/CAT package reviewed, signed and tested on the supported OS matrix.
- [x] CodeQL security-extended C/C++ analysis plus Microsoft Windows-driver must-fix suite completed; SARIF uploaded in run 48932677626.
- [ ] Review and triage every CodeQL alert in the uploaded SARIF before production approval.
- [ ] Static Driver Verifier: unavailable in the pinned WDK 10.0.28000 package because Microsoft retired SDV for WDK builds newer than 26017; use CodeQL as the current static-analysis path.
- [ ] Driver Verifier with Storport Verification on isolated sacrificial systems; kernel crash dumps triaged.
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
The WDM foundation and Storport callback scaffold compile with x64 WDK. The Storport VMiniport passes the documented v2 FETCH/COMPLETE/ATTACH/DETACH protocol into its host-tested transport and exposes SCSI READ/WRITE/FLUSH requests when a service session is attached. A service-side v2 file-backed lab worker and checksummed redo-WAL backend have now been added in source, with the worker disabled by default. Windows .NET service and WPF compilation passed on commit `c109a794` (run `48976781178`); self-contained packaging for later commits is still running. Driver loading and runtime validation remain pending.

A lab-only root-enumerated INF source is present. Its first Inf2Cat run failed because the SYS was not included in the package folder. The project now adds `$(TargetPath)` to `FilesToPackage`, and the WDK package build is rerunning with INF/CAT output verification. The lab INF is not part of the production installer.

The Python RAID-5 reference engine now uses versioned checksummed WAL records, validates member/stripe/block structure, and has deterministic crash-injection tests at each member-write boundary. It is still a file-backed reference engine; Windows directory-entry durability and physical-device flush semantics are not proven.

The CodeQL workflow uses the v4 pack-registry input and the Microsoft Windows-driver must-fix suite. The Windows-driver suite requires `microsoft/cpp-queries@0.0.5`; omitting it caused pack resolution failure, while running its full default suite hit unsupported `Table` query metadata. The workflow now includes only the dependency's `Diagnostics` suite, avoiding the incompatible full suite while satisfying the driver pack dependency. The corrected analysis run is pending. Static Driver Verifier is retired and absent from the pinned WDK; Microsoft identifies CodeQL as the primary static analysis tool.

Driver Verifier/Storport Verification, HLK, physical hardware and power-loss tests require an isolated dedicated Windows test environment. Publisher signing and Microsoft attestation/WHQL require signing credentials and submission access. The installer does not install the lab miniport. Do not label any build production-ready until every gate is evidenced.

## Cross-device capacity aggregation
- [x] Logical aggregation semantics and safety architecture documented in `docs/CROSS_DEVICE_CAPACITY_POOLING.md`.
- [ ] Discover unallocated extents across physical disks using stable hardware identity and current partition-table generation.
- [x] Reference virtual-LBA extent map and regular-file cross-member I/O implemented and regression-tested; no raw physical device access is performed.
- [ ] Reserve eligible extents transactionally without touching neighboring partitions or protected volumes.
- [ ] Persist a versioned virtual-LBA-to-member-LBA extent map with redundant metadata and generation fencing.
- [ ] Integrate extent mapping with the Storport block backend and prove durable READ/WRITE/flush behavior.
- [ ] Validate heterogeneous SATA HDD, SATA SSD, NVMe and USB members, including sector-size and hot-plug differences, on physical Windows hardware.
- [ ] Verify evacuation-before-removal, degraded behavior, rebuild and recovery after member loss.
- [ ] Independently verify that aggregate capacity, redundancy overhead and failure-domain reporting are accurate.

A pool that spans disks without mirror/parity protection has no fault tolerance. Loss of a member can make all or part of the virtual disk unavailable. Multiple partitions on one physical disk do not constitute independent RAID failure domains.
