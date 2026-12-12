# Windows operator access and executable package

## Signed-in operator authorization
The elevated installer records the installing Windows user's SID in HKLM\\SOFTWARE\\JPUSD\\OperatorSid. The LocalSystem service grants its named-pipe ACL to that exact SID, SYSTEM and local Administrators. The service also impersonates each pipe client and revalidates the caller SID on every request. A different local user is not automatically granted access. Re-run the installer from the intended signed-in account to change the configured operator.

This is a privileged broker boundary, not an automatic change to Windows local-group membership. The service currently exposes only identity, status and read-only disk inventory. Future write operations must be added as explicit allow-listed service commands with policy checks, device identity revalidation, transactional recovery and audit. Arbitrary shell execution and raw-device writes remain disabled.

## Build Windows executables
Every push to main that changes Windows source or the Windows packaging workflow triggers .github/workflows/windows-exe.yml. GitHub Actions builds self-contained win-x64 single-file service and WPF executables and uploads a 30-day artifact named JP-USD-Windows-x64-<commit>. Download the ZIP, extract it, open an elevated PowerShell window in the extracted folder, and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\\Install-JPUSD.ps1
```

The installer stages files, backs up an existing installation, registers/updates the LocalSystem service, writes the operator SID and attempts rollback on failure. The desktop executable is installed under Program Files\\JP-USD\\desktop.

## File-pool console API
The Python reference service binds only to loopback and requires a generated bearer token for all API calls. The token is stored in the metadata root as control.token; the local HTML console requires the token to be pasted into the page. The API provides member registration, file object placement with whole-file replicas, object verification and recovery. This API is not a kernel virtual disk or block RAID backend.
