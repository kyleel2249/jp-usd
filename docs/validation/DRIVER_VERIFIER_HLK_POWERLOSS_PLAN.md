# JP-USD kernel driver validation plan

**Evidence status: NOT RUN.** This document is a test plan, not proof of test execution. The current Storport project is a lab callback scaffold that returns `SRB_STATUS_NO_DEVICE` for all SRBs. Do not install it on a production host. Runtime qualification begins only after a persistent block backend, working SCSI READ/WRITE/flush, cancellation/timeouts, PnP/power handling, and recovery are implemented.

## 1. Lab safety and prerequisites

- Use a disposable Windows 11 / Windows Server test VM with kernel debugging enabled, a restorable snapshot, and no production data attached.
- Never point JP-USD at the VM boot disk, pagefile disk, crash-dump disk, or any disk containing the hypervisor datastore.
- Use a dedicated non-boot test disk or disposable virtual disks. Record device instance IDs, serials, bus type, capacity, sector sizes, firmware, and write-cache settings before each run.
- Keep the current lab-only INF separate from the production installer. The lab INF is unsigned and is not a production package.
- Enable kernel memory dumps and retain the exact driver SYS, INF, CAT, source commit, build logs, and SHA-256 hashes for every test.

## 2. Driver Verifier and Storport Verification

**Not run.** The current CI runner does not load the miniport or execute kernel verifier workloads.

On the disposable test VM only:
1. Install the lab package after a successful runtime-capability gate; do not install the current no-device scaffold on a production workstation.
2. Open Driver Verifier and select the JP-USD Storport driver. Enable standard verification plus the Storport Verification option available for the target OS/WDK.
3. Reboot and confirm the verifier configuration with `verifier /querysettings`.
4. Run a sustained workload containing sequential and random reads/writes, queue depth variation, flush/FUA, cancellation, timeouts, resets, service restart, adapter stop/restart, surprise removal, and suspend/resume.
5. Capture and triage every bugcheck. A clean run must include the exact OS build, driver hash, verifier settings, workload duration, test result, and dump review.
6. Disable verifier and reboot with `verifier /reset` after the test.

Do not enable verifier on a daily-use workstation or on a boot-critical storage driver without a tested recovery path.

## 3. Static analysis

- Static Driver Verifier is retired/unavailable in the pinned modern WDK. JP-USD uses the Microsoft Windows-driver CodeQL query pack plus CodeQL C/C++ security queries instead.
- The CodeQL workflow must complete and its SARIF results must be reviewed. A green workflow alone is not a substitute for triaging findings.
- Preserve the CodeQL database/build logs and the driver validation log (DVL) as release evidence.

## 4. HLK qualification

**Not run.** HLK requires a dedicated HLK Controller and one or more HLK Clients with the target OS and supported hardware.

After the miniport implements a real disk:
- Run the applicable Storage Adapter, Storage Device, Device Fundamentals, Driver Fundamentals, PnP, power-management, and reliability tests for every supported OS release.
- Run tests against the actual supported bus/device combinations and representative capacity/sector-size/write-cache configurations.
- Review all failures, apply applicable errata, rerun failed tests, and archive the HLK playlist, result package, client logs, OS build, driver package hashes, and DVL.
- Do not claim WHQL/HLK qualification until Microsoft accepts the submitted results.

## 5. Crash consistency and power-loss testing

**Physical power-loss validation not run.** Process-crash injection in the Python file-backed RAID-5 reference engine is not equivalent to a physical power cut or proof of kernel block durability.

Required cases for the native block backend:
- Crash before WAL prepare is durable.
- Crash after WAL prepare and before the first member write.
- Crash after each individual data/parity member write.
- Crash after device flush and before journal retirement.
- Crash during rebuild, degraded writes, and recovery.
- Abrupt service termination, kernel bugcheck, surprise removal, controller reset, and actual power interruption.
- Reboot and verify all acknowledged writes, checksums, parity, allocation metadata, and transaction sequence numbers. No acknowledged write may silently disappear.

Use a programmable power controller or equivalent test rig for physical power interruption. Record exact cut point, device/controller firmware, cache policy, flush/FUA behavior, and recovery evidence.

## 6. Physical hardware matrix

Test each supported device class independently before combining devices into a pool:
- NVMe (multiple vendors/controllers and firmware revisions).
- SATA HDD and SSD.
- SAS HDD/SSD and HBA/controller combinations.
- USB mass-storage devices and removable media, if explicitly supported.
- Different logical/physical sector sizes, write-cache settings, hot-plug behavior, surprise removal, and power transitions.

For every combination, validate enumeration, capacity, alignment, sustained throughput, queue-depth behavior, flush semantics, error propagation, degraded mode, rebuild, device replacement, and data integrity.

## 7. Publisher signing and Microsoft submission

**Not available in this repository's current environment.** The release workflow requires protected publisher certificate secrets and independent production approval evidence. Production submission additionally requires the publisher's signing credentials and the appropriate Microsoft Hardware Dev Center account/permissions.

- Sign the driver package with the approved publisher certificate and SHA-256 timestamping.
- Verify SYS/CAT signatures and package hashes on a clean test machine.
- Submit the package and required HLK evidence through the Microsoft Hardware Dev Center workflow (attestation or WHQL, as applicable).
- Archive submission identifiers, Microsoft responses, signed artifacts, and final certificate chain.

## 8. Release acceptance

A release is blocked until all applicable runtime, crash-consistency, hardware, HLK, signing, and certification evidence is reviewed and archived. The current Storport callback scaffold is not production-ready and must not be represented as a functioning virtual disk.
