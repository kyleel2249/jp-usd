# Storport v2 file-backed lab data plane

## Scope and safety boundary

The .NET Windows service now contains an optional StorportBlockWorker. It uses the existing version-2 IOCTL_MINIPORT_PROCESS_SERVICE_IRP messages to ATTACH, FETCH, execute READ/WRITE/FLUSH against a DurableFileBlockStore, COMPLETE each request, and DETACH on shutdown. This is a file-backed integration milestone only. It does not open PhysicalDrive, raw volumes, or partitions, and it is not a physical member allocator, RAID implementation, or production storage backend.

The worker is disabled unless all four machine environment variables are set. An elevated, opt-in helper is provided at `windows/Configure-StorportLab.ps1` (also included in the Windows package); use `-Mode Enable` only in a disposable VM and `-Mode Disable` to detach and clear the machine settings. Disabling preserves the backing-file contents.

- JPUSD_STORPORT_PATH: explicit Storport adapter path, for example \\\\.\\Scsi0:.
- JPUSD_BACKING_FILE: absolute path to a dedicated disposable backing file.
- JPUSD_CAPACITY_BYTES: exact capacity in bytes.
- JPUSD_BLOCK_SIZE: 512 or 4096.

On Windows, the backing path must be a local drive-letter path beneath ProgramData\\JPUSD\\Lab; device namespaces, volume namespaces, UNC paths and reparse-point lab directories/files are rejected. The backing file is created only when the configured path does not exist. An existing file must have exactly the configured length; it is never resized. The .wal sidecar is exclusively opened. Do not point this lab worker at a user document, system volume, physical-device namespace, or production data.

## Data path

1. The service opens the explicitly configured Storport adapter.
2. It sends v2 ATTACH with the exact virtual capacity and block size.
3. It polls FETCH using the bounded 64 KiB protocol payload limit.
4. WRITE payloads are copied from the miniport's mapped SRB buffer to the file backend; READ payloads are returned in COMPLETE; FLUSH is acknowledged only after the file and WAL are flushed.
5. The service completes each fetched request with its session, request ID and generation. Stale or empty FETCH responses are not treated as data.
6. On normal service shutdown it sends DETACH. If the process is terminated, the miniport's request timeout and service-idle logic remains the fail-closed mechanism.

The backend serializes writes. It writes a checksummed redo record to the WAL and calls Flush(true) before changing the data file, flushes the data file before clearing the WAL, and replays a valid outstanding record on service startup. A malformed or torn WAL fails closed instead of being silently discarded.

## Limitations and production gates

- This does not establish that the miniport loads, enumerates a disk, or performs I/O on any Windows kernel. A WDK compile is not runtime validation.
- This does not provide a native physical-device backend, stable disk identity reservation, multi-member extent map, mirroring, striping, RAID-5/6, rebuild, evacuation, or kernel-integrated redundancy.
- File flush ordering is not proof of power-loss durability on every filesystem, storage controller, USB bridge, or device cache. No power-cut test is claimed.
- The v2 IOCTL is polled synchronously. The C host protocol tests verify the 64-byte v2 header field offsets against the service's byte-level layout. It is not a production asynchronous service framework with cancellation-aware overlapped I/O, bounded service concurrency, or service-side per-request deadlines.
- The environment-variable configuration is an opt-in lab switch, not a signed administrative configuration workflow.
- No Driver Verifier, HLK, surprise-removal, PnP/power, soak, physical hardware, signed driver, or Microsoft certification pass is implied.

Never install the lab driver on a host containing valuable data. Validate only inside a disposable Windows VM with a dedicated test disk and recoverable snapshots.

## Fail-closed adapter publication gate

The Storport miniport now compiles with `JPUSD_ENABLE_LAB_DATA_PLANE=0` by default. In this default build, v2 ATTACH returns `JPUSD_XFER_STATUS_DISABLED`; it does not set capacity, create a service session, or trigger LUN publication. The service recognizes this status, logs that no LUN was exposed, and stops its lab worker rather than retrying.

A deliberate lab-only build can set the MSBuild property `JPUSD_ENABLE_LAB_DATA_PLANE=1` for isolated VM integration work. This is not enabled by the normal WDK CI build or the Windows installer. Do not turn it on for production or on a host with valuable data. The gate must remain disabled until the full Windows VM attach/enumeration/read/write/flush/service-crash/restart/cancel/reset and fault-injection test suite passes and the driver has completed the release gates.
