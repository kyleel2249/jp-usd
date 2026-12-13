# Block RAID core (`windows/JPUSD.BlockRaid`)

Portable C11 implementation of RAID-1 (n-way mirror) and RAID-5 (left-symmetric rotating parity) over
abstract member devices. No allocation, no OS calls: the caller provides member read/write/flush
callbacks, a durable write-intent store and one scratch buffer
(`jpr_scratch_bytes(chunk_sectors, sector_size)`). The same source builds in user mode (service) and,
with the caller supplying callbacks, in kernel mode.

## Guarantees (host-verified)

- **Layout.** Each member reserves `JPR_META_SECTORS` (8) for two CRC-protected superblock copies
  (sectors 0 and 1); data starts after. RAID-5 capacity is `rows * chunk * (members-1)`.
- **Single-failure tolerance.** One lost member (RAID-5) or all but one (RAID-1) never changes data read
  back. A member that returns `JPR_E_IO` mid-operation is failed and the operation is retried degraded.
- **Write hole closed for a healthy array.** A row is marked in the durable intent store before its
  first write; intents are cleared only after every member flush succeeds (`jpr_flush`). After a crash,
  `jpr_recover` resynchronises exactly the dirty rows, and a scrub then finds zero mismatches. RAID-5
  writes parity before data so a single device failure during a write is still reconstructible.
- **Generation fencing.** Every membership change bumps a generation persisted to surviving members.
  `jpr_assemble` refuses a stale member that comes back (it is treated as failed and must be rebuilt),
  refuses foreign-UUID or parameter-mismatched members, and survives loss of one superblock copy.
- **Rebuild.** `jpr_replace_member` + `jpr_rebuild` reconstruct a member row by row while the array
  serves I/O; a member that fails during rebuild returns the array to degraded, not corrupt.
- **Scrub.** `jpr_scrub` detects and optionally repairs silent parity/mirror divergence and refuses to run
  on a degraded array.

## Known limits (do not market around these)

- **Degraded write hole.** If power fails during a write while the array is already degraded, the stripe's
  lost member cannot be recomputed. `jpr_recover` reports such rows in `*unrecoverable`; they are not
  silently "repaired". This is inherent to RAID-5 without a data journal.
- **Not a backup.** RAID-5 tolerates one member failure only.
- **Single-threaded per array.** The caller serialises all calls on one array object.
- **Rebuild is not resumable.** An interrupted rebuild restarts from row 0 (the member keeps no valid
  superblock until it completes, so it can never be mistaken for a good member).
- **Unwritten blocks are undefined** after `jpr_format`; only redundancy is established.
- **No hardware semantics proven.** The callbacks decide whether a flush reaches stable media. Behaviour
  under real power loss, FUA/flush handling and heterogeneous devices is unvalidated (see
  `docs/validation/DRIVER_VERIFIER_HLK_POWERLOSS_PLAN.md`).
- **Not yet connected** to the Storport service worker. `StorportBlockWorker` still uses
  `DurableFileBlockStore`. The integration seam is a `jpr_member_io` adapter per member (physical member
  transport from `docs/PHYSICAL_EXTENT_MAP_BINDING.md`) behind the existing READ/WRITE/FLUSH calls.

## Tests

`tests/blockraid_tests.c` (run by `tests/run_native_tests.sh` under ASan/UBSan, and compiled with MSVC
in `windows-wdk.yml`): reference-model comparison for RAID-1 x2/x3 and RAID-5 x3/x4/x5; every single
member failure with replacement and rebuild; injected read/write failures mid-stream; double-failure
refusal; power cut after every member write (cut write lost and landed) with recovery and scrub; stale
member fencing; superblock damage; silent-corruption scrub/repair; failed rebuild. The crash test also
asserts that the write hole is observable without recovery, so it cannot pass vacuously. Mutation checks
(skipping recovery, wrong parity math, disabled fencing) each make the suite fail.
