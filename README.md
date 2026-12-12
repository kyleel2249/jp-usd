# JP-USD — Storage Engineering Platform

**Current status: transactional file-pooling service prototype; not a production virtual block device or certified storage product.**

## Implemented

- Windows disk/partition/volume inventory using read-only Storage cmdlets.
- Python storage service with SQLite WAL metadata and FULL synchronous commits.
- Directory-backed storage members and whole-file allocation.
- Synchronous replica placement across distinct registered members.
- SHA-256 integrity verification, staged writes, atomic per-member rename and transaction journal.
- Interrupted-transaction reconciliation and loopback-only management API.
- Windows package installation helper and CI unit tests.

## Quick start

Python 3.10+:

```powershell
python -m pip install .
python -m jpstorage.service --root "$env:LOCALAPPDATA\JP-USD\metadata" --host 127.0.0.1 --port 8765
```

Add a storage member using the local API:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/members -ContentType 'application/json' -Body '{"path":"D:\\JPUSD-Member"}'
Invoke-RestMethod http://127.0.0.1:8765/api/status
```

The service is deliberately loopback-only. It does not expose remote administration or raw-device mutation. The engine stores whole files; it does not create one OS-visible disk.

Windows inventory:

```powershell
.\windows\Get-StorageInventory.ps1 -OutputPath .\storage-inventory.json
```

Run tests:

```bash
python -m unittest discover -s tests -v
```

## Not yet implemented

- Storport/KMDF virtual block-device driver, INF, compiled SYS, signed catalog or installer.
- True OS-visible unified block device.
- RAID striping/parity, quorum metadata, block-level replication, snapshots and point-in-time restore.
- Raw disk write/erase/partition/format operations, firmware flashing or destructive capacity tests.
- Automated hardware compatibility certification, Driver Verifier/HLK results, publisher signing or WHQL.
- Production desktop GUI backend and enterprise identity/key management.
- Trading-system integration. No live-trading settings or execution paths are modified.

See docs/IMPLEMENTATION_STATUS.md and driver/README.md for release gates. Never store broker credentials or synchronous trade/order state on an unqualified storage pool.
