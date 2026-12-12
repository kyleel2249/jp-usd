# JP-USD — Windows-first Storage Engineering Platform

**Status:** Windows .NET service/WPF control-plane prototype; signed-in operator SID authorization; automatic self-contained Windows EXE packaging; authenticated Python file-pool console; transactional whole-file replicas and hash-chained audit reference implementation. Not yet a production virtual block device or certified storage product.

## Windows application
- `windows/JPUSD.Service` — LocalSystem Windows service with exact operator-SID named-pipe ACL and per-request client identity validation. Current native commands: identity, status, read-only physical disk inventory.
- `windows/JPUSD.Desktop` — native WPF operator UI.
- `windows/Install-JPUSD.ps1` — elevated staged installer with failure rollback and retained previous-version rollback.
- `windows/Rollback-JPUSD.ps1` — restores the retained prior application version.
- `.github/workflows/windows-exe.yml` — automatically publishes self-contained win-x64 service and desktop EXEs on relevant pushes to `main`.

## Downloading the EXEs
Open the repository Actions tab and select the latest **Windows executable package** run. Download the artifact named `JP-USD-Windows-x64-<commit>`. Extract it, open elevated PowerShell in the extracted directory, and run:

```powershell
.\Install-JPUSD.ps1
```

The workflow artifact is an unsigned CI build. Production signing and release remain gated on a verified publisher certificate, actual driver package and independent hardware-validation evidence.

## Python file-pool management console
Run:

```powershell
python -m jpstorage.service --host 127.0.0.1 --port 8765
python -m http.server 8766 --bind 127.0.0.1 --directory ui
```

Open `http://127.0.0.1:8766` and paste the bearer token from the metadata root's `control.token` file. The loopback API provides member registration, whole-file replica placement, verification, transaction reconciliation and audit-chain validation.

## Reference engine
SQLite WAL/FULL metadata, whole-file allocation, synchronous file replicas, SHA-256 checks, staged writes, recovery reconciliation, hash-chained audit log and a file-backed RAID-5 WAL reference backend with tests. These are userspace reference components, not a kernel-integrated block-storage implementation.

## Production blockers
No real Storport/KMDF virtual storage driver, no OS-visible pooled block device, no production block RAID, no Driver Verifier/Static Driver Verifier/HLK or physical hardware validation, no installable signed INF/CAT package, and no Microsoft attestation/WHQL approval. The WDK workflow requires a dedicated self-hosted runner labelled `self-hosted, windows, x64, wdk`; its queued status means that runner is not currently available. See `docs/PRODUCTION_RELEASE_GATES.md` and `docs/IMPLEMENTATION_STATUS.md`.
