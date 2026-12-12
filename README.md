# JP-USD — Windows-first Storage Engineering Platform

**Status: Windows .NET service/WPF inventory prototype and Python transactional file-pooling/RAID reference backend. WDK foundation source and gated build/release automation are included. Not yet a production virtual block device or certified storage product.**

## Windows SDK projects
- windows/JPUSD.Service — .NET 8 Windows Service with SYSTEM/Administrators-only named-pipe ACL and fixed, read-only disk inventory.
- windows/JPUSD.Desktop — native WPF client for service status and physical-disk inventory.
- windows/JPUSD.Driver — minimal WDM toolchain foundation. It creates no disk and performs no storage I/O.
- windows/Build-Wdk.ps1 — validates and builds the WDK foundation on a provisioned Windows host.
- windows/Install-JPUSD.ps1 — elevated service/application bootstrap; it does not install a storage driver.

## Build
With .NET 8 SDK on Windows:

```powershell
dotnet build .\windows\JPUSD.Service\JPUSD.Service.csproj -c Release
dotnet build .\windows\JPUSD.Desktop\JPUSD.Desktop.csproj -c Release
```

With Visual Studio C++ workload, matching Windows SDK and WDK:

```powershell
.\windows\Test-WdkEnvironment.ps1
.\windows\Build-Wdk.ps1 -Configuration Release -Platform x64
```

The WDK workflow requires a dedicated self-hosted runner labelled self-hosted, windows, x64, wdk. The gated release workflow blocks production release until a real virtual-storage driver, INF/CAT package, hardware validation evidence and protected publisher-signing identity exist.

## Existing reference engine
Python 3.10+: SQLite WAL/FULL metadata, directory-backed members, whole-file allocation, synchronous replicas, SHA-256 verification, staged writes, transaction journal/reconciliation, loopback management API, guarded device-operation planning and file-backed RAID-5 reference tests.

See docs/IMPLEMENTATION_STATUS.md, docs/PRODUCTION_RELEASE_GATES.md, docs/WDK_BOOTSTRAP.md, docs/ADMIN_OPERATIONS.md and docs/RAW_DEVICE_SAFETY.md.
