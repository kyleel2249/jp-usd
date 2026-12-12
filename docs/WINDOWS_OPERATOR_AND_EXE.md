# Windows operator access, executable package and integrated file-pool console

The elevated installer records the installing Windows user's SID in HKLM\\SOFTWARE\\JPUSD\\OperatorSid. The LocalSystem service grants its named-pipe ACL to that exact SID, SYSTEM and local Administrators. It impersonates each pipe client and revalidates the caller SID for every request. This is a privileged broker boundary, not automatic Windows local-group membership. The native service currently exposes identity, status and read-only disk inventory only.

Every push to main that changes Windows source, the Python pool or the packaging workflow triggers .github/workflows/windows-exe.yml. GitHub Actions builds a self-contained win-x64 .NET service, a self-contained WPF desktop executable and a bundled JPUSD.PoolService.exe with its authenticated local API and embedded HTML console.

Download the ZIP artifact named JP-USD-Windows-x64-<commit> from the latest Windows executable package workflow. Extract it, open elevated PowerShell in the extracted directory and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\\Install-JPUSD.ps1
```

The installer stages files, backs up an existing installation, registers/updates the LocalSystem service, writes the operator SID and attempts rollback on failure. It retains one previous application version at Program Files\\JP-USD.rollback. Launch JPUSD.Desktop.exe and select **Open file-pool console**. The desktop starts the bundled Python service under the signed-in user's account, waits for the loopback endpoint and opens the browser with the user's token in a URL fragment; the console removes the fragment from browser history immediately.

The Python API binds only to loopback and requires a generated bearer token for all API calls. It supports member registration, whole-file replica placement, verification, interrupted transaction reconciliation and hash-chain audit verification. The Python backend remains a file-level reference pool, not a kernel virtual disk or block RAID backend. Windows directory ACLs for token and pool data should be reviewed on shared machines.
