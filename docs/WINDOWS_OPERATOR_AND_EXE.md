# Windows operator access, executable package and local pool console

## Signed-in operator authorization
The elevated installer records the installing Windows user's SID in HKLM\\SOFTWARE\\JPUSD\\OperatorSid. The LocalSystem service grants its named-pipe ACL to that exact SID, SYSTEM and local Administrators. It impersonates each pipe client and revalidates the caller SID for every request. A different local user is not automatically granted access. Re-run the installer from the intended signed-in account to change the configured operator.

This is a privileged broker boundary, not an automatic change to Windows local-group membership. The native service currently exposes only identity, status and read-only disk inventory. Future native write operations must be explicit allow-listed commands with identity revalidation, policy checks, transaction recovery and audit. Arbitrary shell execution and raw-device writes remain disabled.

## Build Windows executables
Every push to main that changes Windows source or the Windows packaging workflow triggers .github/workflows/windows-exe.yml. GitHub Actions builds self-contained win-x64 single-file service and WPF executables and uploads a 30-day artifact named JP-USD-Windows-x64-<commit>. Download the ZIP, extract it, open an elevated PowerShell window in the extracted folder, and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\\Install-JPUSD.ps1
```

The installer stages files, backs up an existing installation, registers/updates the LocalSystem service, writes the operator SID and attempts rollback on failure. The desktop executable is installed under Program Files\\JP-USD\\desktop.

## File-pool console API
Run the Python reference service on loopback:

```powershell
python -m jpstorage.service --host 127.0.0.1 --port 8765
```

On first launch it creates a random bearer token in the metadata root as control.token. Serve the repository ui folder separately, for example with `python -m http.server 8766 --bind 127.0.0.1 --directory ui`, open http://127.0.0.1:8766 and paste the token. The API requires the token for every request, caps JSON bodies, uses constant-time token comparison and allows CORS only for loopback web origins. It supports member registration, whole-file replica placement, integrity verification, recovery reconciliation and audit-chain verification.

The Python backend remains a file-level reference pool, not a kernel virtual disk or block RAID backend. Windows directory ACLs for the token file should be reviewed on shared machines; loopback binding alone is not an authentication mechanism.
