# JP-USD — Windows-first Storage Engineering Platform

**Status: Windows-native service and WPF control-plane source added; transactional file-pooling prototype and guarded device-operation planning. Not yet a production virtual block device or certified storage product.**

## Windows-first source projects
- windows/JPUSD.Service — .NET 8 Windows Service with SYSTEM/Administrators-only named-pipe ACL and fixed, read-only Get-Disk inventory command.
- windows/JPUSD.Desktop — native WPF desktop client for service status and physical-disk inventory.
- windows/Install-JPUSD.ps1 — elevated build/register bootstrap; it does not install a kernel driver.
- .github/workflows/windows-native.yml — Windows runner builds service and desktop projects.

Build on Windows with .NET 8 SDK:

```powershell
dotnet build .\windows\JPUSD.Service\JPUSD.Service.csproj -c Release
dotnet build .\windows\JPUSD.Desktop\JPUSD.Desktop.csproj -c Release
```

Register the service from an elevated PowerShell session after a successful build:

```powershell
.\windows\Install-JPUSD.ps1
```

The installer script rebuilds both projects and registers the service. Launch the WPF app separately from its build output.

## Existing prototype
Python 3.10+: SQLite WAL/FULL metadata, directory-backed storage members, whole-file allocation, synchronous replicas, SHA-256 verification, staged writes, transaction journal/reconciliation, loopback management API, guarded disk-operation planning and file-backed RAID-5 reference tests.

## Not yet implemented
No compiled Storport/KMDF driver, OS-visible unified disk, kernel-integrated block RAID, production crash-consistent block recovery, full storage service control plane, complete desktop workflows, Driver Verifier/HLK/hardware validation, production signing, WHQL/attestation or signed production installer. See docs/IMPLEMENTATION_STATUS.md and docs/PRODUCTION_RELEASE_GATES.md.