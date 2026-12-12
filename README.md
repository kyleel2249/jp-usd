# JP-USD — Storage Engineering Platform

**Status: transactional file-pooling prototype with guarded device-operation planning. Not a production virtual block device or certified storage product.**

Implemented: read-only Windows storage inventory; SQLite WAL/FULL metadata; directory-backed storage members; whole-file allocation; synchronous replicas; SHA-256 verification; staged writes and transaction journal; recovery reconciliation; loopback-only management API; guarded disk-operation planning with stable identity, boot/system and protected-volume checks, restore-tested backup evidence and hash-chained audit; exact-match firmware manifest/hash/signature-callback validation (validation only); CI unit tests.

Install and run (Python 3.10+):

```powershell
python -m pip install .
python -m jpstorage.service --root "$env:LOCALAPPDATA\JP-USD\metadata" --host 127.0.0.1 --port 8765
```

Inventory:

```powershell
.\windows\Get-StorageInventory.ps1 -OutputPath .\storage-inventory.json
```

Tests:

```bash
python -m unittest discover -s tests -v
```

Not implemented: native Windows service/IOCTL; Storport/KMDF virtual block driver or OS-visible unified disk; block RAID/parity/quorum/snapshots; destructive raw-disk executor or firmware flashing; native desktop application backend; Driver Verifier/HLK/hardware validation; publisher signing/WHQL; live trading integration. See docs/IMPLEMENTATION_STATUS.md, docs/ADMIN_OPERATIONS.md and driver/WDK_BUILD.md.
