# Shared pools and independent physical-drive topology

The storage-topology catalogue is a durable, SQLite WAL/FULL metadata layer. It
imports the JSON produced by the read-only Windows inventory script and records
whether each discovered drive is kept independent or assigned to a planned
shared pool.

## Two distinct storage modes

- **Independent fixed drive**: a supported non-removable physical drive remains
  independently addressable and is not counted toward shared-pool capacity.
  The catalogue only assigns this role after Windows explicitly reports
  `isRemovable=false`; unknown removability is not treated as fixed.
- **Shared storage pool**: multiple drives with different vendors, models,
  capacities and supported bus types can be assigned to one logical pool plan.
  Each drive retains its own stable identity, geometry and health record.

The topology API is authenticated and loopback-only:

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/topology` | Read pools and independent drives |
| POST | `/api/topology/inventory` | Import a read-only inventory snapshot |
| POST | `/api/topology/pools` | Create a planned pool (`span`, `stripe`, `mirror`, `raid5`, `raid6`) |
| POST | `/api/topology/pools/{pool_id}/members` | Assign a drive using its exact typed stable ID |
| POST | `/api/topology/drives/{unique_id}/independent` | Keep a drive independent; optionally classify it as fixed |

## Safety and truthful capacity reporting

A topology assignment is **not** a physical reservation. Pool members remain in
`POOL_MEMBER_PENDING_BACKEND`; their free regions are shown as planned
unallocated capacity, while active pool capacity remains zero. The catalogue
does not open PhysicalDrive handles, write sectors, change partition tables,
format volumes, move data, or create a Windows-visible virtual disk.

A device is eligible only when stable identity, GPT layout, supported bus and
sector geometry, health, online state, and free-region checks pass. Boot/system
drives, already assigned drives, unsupported devices and drives with no usable
unallocated region are rejected. A layout fingerprint change on an assigned
drive is persistently marked `STALE_LAYOUT`; the catalogue will not silently
accept the changed partition map on a later inventory refresh.

The topology catalog is intentionally separate from the regular-file
`ExtentBlockPool` reference backend. Neither component is a production raw
physical-disk allocator. Production pooling still requires a physical block
adapter, stable range reservation, crash-safe extent-map integration with
Storport, native asynchronous I/O, verified evacuation/rebuild, and Windows
hardware/Driver Verifier/HLK validation. Do not place production data on this
topology plan or the file-backed lab backend.
