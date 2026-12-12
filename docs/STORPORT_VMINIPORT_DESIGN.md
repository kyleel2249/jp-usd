# Storport virtual miniport architecture decision

Status: **selected for implementation; not yet implemented or validated**  
Decision date: 2026-12-12  
Scope: Windows OS-visible virtual block device for JP-USD

## Decision

Use a Storport virtual miniport (VMiniport) as the Windows kernel-facing block-device adapter. Do not convert the existing WDM foundation driver into a pretend disk, and do not use a filesystem minifilter or WinFsp as a substitute for a block device. The existing Python pool remains a file-level reference engine and is not the miniport's backing store.

The miniport must register as a virtual adapter using the Storport-supported virtual-device model. Its only purpose is to translate supported SCSI storage requests into bounded, cancellable requests to a separately validated block backend. The miniport must not perform filesystem operations, call user-mode code while holding spin locks, or expose arbitrary kernel memory or command execution.

## Required components

1. **Storport adapter and LUN lifecycle**
   - DriverEntry initializes Storport with a complete HW_INITIALIZATION_DATA table.
   - Implement and review the documented adapter callbacks for discovery, initialization, request dispatch, adapter control, reset, and resource teardown.
   - Advertise a virtual device only through the documented virtual-miniport mechanism.
   - Define stable adapter/LUN identity, one explicit virtual LUN initially, deterministic inquiry/VPD data, capacity, logical/physical sector sizes, alignment, queue depth and feature bits.
   - PnP, power transitions, stop/remove, surprise removal, reset, unload and partial initialization unwind must be explicit state transitions.

2. **SCSI command contract**
   - Implement only a deliberately enumerated command allow-list: INQUIRY, REPORT LUNS as required by the chosen Storport model, TEST UNIT READY, READ CAPACITY(10/16), READ(10/16), WRITE(10/16), SYNCHRONIZE CACHE(10/16), REQUEST SENSE, MODE SENSE(6/10) and the minimum discovery commands Windows requires.
   - Reject unsupported opcodes, invalid CDB lengths, invalid flags, out-of-range LBAs, integer overflow, impossible transfer lengths and misaligned requests with precise SCSI status/sense data.
   - Do not advertise UNMAP/TRIM, FUA, write cache, flush, discard, reservations or any optional capability until the backend implements and tests its exact semantics.
   - Validate every request against the published capacity with checked arithmetic before mapping buffers.

3. **Asynchronous request engine**
   - Define request ownership and exactly-once completion across queued, running, cancelled, timed-out, reset and teardown states.
   - Bound queue depth and memory use; apply backpressure rather than allocating without limit.
   - Support cancellation and timeout without completing a request twice or freeing a buffer still in use.
   - Never block in a Storport callback on filesystem or pageable work. Use the documented Storport execution model and legal IRQL for every operation.
   - Record counters and bounded ETW diagnostics without logging payload data or secrets.

4. **Block backend and service transport**
   - Storport VMiniport service notifications will use the documented `HwProcessServiceRequest` / `IOCTL_MINIPORT_PROCESS_SERVICE_IRP` reverse-callback mechanism only for bounded control/notification work. Microsoft documents that this callback runs at PASSIVE_LEVEL and that the miniport completes the pending IRP with `StorPortCompleteServiceIrp`; `HwCompleteServiceIrp` must drain pending IRPs during adapter removal.
   - Do not assume that the reverse-callback IOCTL is, by itself, a complete bulk block-I/O transport or a general-purpose completion channel. The service protocol must be separately specified, versioned, authenticated, bounded, cancellation-aware and tested for service death, adapter removal and machine crash before it can carry READ/WRITE payloads.
   - Any data-plane design must use documented Windows driver interfaces, bounded nonpaged queues, stable request IDs, generation fencing and exactly-once completion. Do not hold Storport locks while waiting for user mode; never wait synchronously for service I/O in `HwStartIo`.
   - A separate control-device/transport component may be evaluated for the block data path, but it must have a documented ownership/lifetime model and an independent threat review before adoption. A kernel driver must never trust a user-mode service merely because it is LocalSystem.
   - Backend contract: read blocks, write blocks, flush, query geometry/capabilities, report health, freeze/quiesce, recover and detach.
   - Every request carries a volume generation and transaction sequence; stale-generation I/O is rejected.
   - Backend durability contract must specify ordering, flush barriers, FUA mapping (if advertised), torn-write behavior, journal commit points and recovery after either process or machine crash.
   - A service restart must not silently reattach an inconsistent pool or report writes durable before they are durable.

5. **Pool metadata and redundancy**
   - Separate metadata quorum/availability from data placement; persist pool UUID, member UUIDs, geometry, generation, layout, checksums and write-intent journal.
   - Implement transactional allocation, parity/mirror updates, write-hole protection, recovery and rebuild before presenting a redundant virtual disk.
   - RAID-5 tolerates one member failure only and is not a backup. RAID-0 must not be offered for removable/unreliable media as a safe configuration.
   - Scrub, latent-sector error handling, rebuild throttling, degraded state and operator-visible data-risk state are mandatory.

6. **Security and privileged operations**
   - Keep the service API command-scoped and deny-by-default. Authorize the installing operator SID and administrators separately; impersonate and revalidate every client request.
   - Do not automatically add users to local Administrators or grant broad pipe ACLs.
   - Bind destructive operations to a stable device identity plus fresh revalidation; exclude boot, system, pagefile, crash-dump and mounted protected volumes unless a separately reviewed supported workflow exists.
   - Require verified backup evidence, explicit target/operation confirmation, transaction journal, audit event and post-operation verification for destructive operations.
   - No generic firmware flashing or arbitrary raw-device write endpoint.

## Implementation sequence and exit criteria

- [x] Create a separate Storport VMiniport WDK project and retain the no-device WDM foundation as a toolchain smoke test. The new miniport registers required callbacks but deliberately rejects all requests until a durable backend is integrated. This does not satisfy disk enumeration or block-I/O acceptance.
- [ ] Compile the new Storport VMiniport project against pinned WDK/SDK packages with warnings-as-errors; inspect generated symbols, imports and binary metadata. The previous WDM foundation build is green, but the new project's first build is pending.
- [ ] Complete unit tests for CDB parsing, checked LBA arithmetic, sense mapping, geometry and state-machine transitions. A pure CDB parser helper and initial host-side regression tests are now present and wired into the Windows WDK workflow; this is not yet integrated into a Storport miniport.
- [ ] Add a deterministic fake backend and host-side request-engine tests for completion races, cancellation, timeout, reset, service loss and teardown.
- [ ] Add INF/catalog packaging and validate installation metadata; never install an unsigned or unreviewed driver on a production workstation.
- [ ] Run Static Driver Verifier, Code Analysis, Driver Verifier and kernel fault-injection on isolated disposable VMs.
- [ ] Run HLK storage, PnP, power, queue, alignment, flush/FUA, surprise-removal and stress suites.
- [ ] Run physical-device compatibility, repeated reboot, forced service termination, power-loss, degraded rebuild, scrub and long-duration soak tests.
- [ ] Obtain publisher signing and Microsoft attestation/WHQL evidence; verify timestamp, chain, revocation and package integrity.
- [ ] Only then enable the driver installer and declare a production OS-visible pooled disk.

## Explicit non-goals for the first kernel milestone

- No generic SCSI pass-through.
- No arbitrary firmware update interface.
- No raw physical disk mutation from the desktop UI.
- No support claim for removable USB media until surprise-removal and write-cache semantics are validated on target hardware.
- No claim that a successful WDK compile proves device enumeration, block I/O correctness or data durability.

## Current repository truth

The current `windows/JPUSD.Driver/JPUSD.Driver.c` is a WDM no-device foundation: it completes create/close and rejects other IRPs. It has no Storport callbacks, no adapter, no LUN, no disk geometry and no block I/O. The existing successful WDK workflow proves only that this foundation compiles. The document above is the implementation contract, not evidence that the miniport exists.

## Microsoft implementation references

- [Implementing a Storport virtual miniport driver](https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/initialization-of-storage-virtual-miniport-drivers): required VMiniport callbacks, `HW_INITIALIZATION_DATA`, `AdapterInterfaceType = Internal`, `HwBuildIo = NULL`, and `VirtualDevice = TRUE`.
- [Storport miniport driver routines](https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/storport-miniport-driver-routines): queue behavior and Storport-specific callback differences.
- [HW_STARTIO callback](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/storport/nc-storport-hw_startio): virtual miniport IRQL and SRB completion expectations.
- [SCSI_REQUEST_BLOCK](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/storport/ns-storport-_scsi_request_block): request structure and supported SRB function semantics.

These references define the Windows interface contract. They do not constitute implementation or test evidence for JP-USD.


## Additional Microsoft transport references

- [HwProcessServiceRequest](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/storport/nc-storport-hw_process_service_request): PASSIVE_LEVEL reverse-callback entry point and completion through StorPortCompleteServiceIrp.
- [HwCompleteServiceIrp](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/storport/nc-storport-hw_complete_service_irp): adapter-removal callback for completing outstanding reverse-callback IRPs.
- [IOCTL_MINIPORT_PROCESS_SERVICE_IRP](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntddscsi/ni-ntddscsi-ioctl_miniport_process_service_irp): caller-supplied user-defined input/output buffer contract.

The reverse-callback mechanism is not represented as a proven bulk READ/WRITE transport. The separate data path remains an open implementation and validation gate.


## Storport project scaffold added 2026-12-12

A separate `windows/JPUSD.Storport/JPUSD.Storport.vcxproj` miniport project and `JPUSD.Storport.c` source have been added. The source uses the modern `HW_INITIALIZATION_DATA` path with `STOR_FEATURE_VIRTUAL_MINIPORT`, BTL8 addressing, and role-typed callback declarations. It registers `HwFindAdapter`, `HwInitialize`, `HwStartIo`, `HwAdapterControl`, `HwResetBus`, and `HwFreeAdapterResources`. The adapter configuration sets `VirtualDevice = TRUE`. The StartIo path completes requests as `SRB_STATUS_NO_DEVICE`; no LUN is advertised as usable and no READ/WRITE/flush is claimed. The project is a lab integration scaffold only. It has no INF/CAT and is not included in installation.

The WDK build script now builds and hashes both the WDM foundation and the new Storport project. The new project's first WDK build is the next verification gate.


## Control-plane reverse callback

The lab miniport now registers `HwProcessServiceRequest` and `HwCompleteServiceIrp`. It accepts only `IOCTL_MINIPORT_PROCESS_SERVICE_IRP` with a version-1 24-byte request and 40-byte response `QUERY_STATUS` structure, validates size/version/reserved/request ID and output length, echoes the request ID, returns adapter lifecycle state with zero backend capabilities, and completes the IRP through `StorPortCompleteServiceIrp`. Requests are completed synchronously; no IRP is retained. The removal callback therefore has no pending request list to drain. This is a narrow status/control handshake only, not a bulk READ/WRITE transport. A read-only .NET service client is now present. It accepts an explicit `\\.\ScsiN:` path and validates the versioned status response; runtime communication and adapter discovery remain untested. Queueing, cancellation, and the bulk block data plane remain unimplemented.


The control protocol layout is also host-compiled and regression-tested in `tests/storport_service_protocol_tests.c`; CI asserts the request/response structure sizes and version/opcode constants. The kernel project has matching compile-time `C_ASSERT` layout checks. These tests validate the wire ABI only; they do not prove that a user-mode service can discover/open the adapter or that a block data path exists.


### Service-side status request

The authorized native service exposes the read-only `storport-status` pipe command. Its JSON request is `{"command":"storport-status","devicePath":"\\\\.\\Scsi0:"}`. The client accepts only an explicit `\\.\ScsiN:` path, opens that adapter with read/write device access required by the IOCTL access bits, sends only the status query, and validates the 40-byte response and echoed request ID. No disk data is read or written by this command. Device-path discovery and live VM verification remain outstanding.
