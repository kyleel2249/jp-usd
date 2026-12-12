# WDK build bootstrap

The WDK project uses the Microsoft-owned NuGet package `Microsoft.Windows.WDK.x64` version `10.0.28000.2526`. The WDK package brings the matching Windows SDK C++ dependency. The CI job uses the GitHub-hosted `windows-2025-vs2026` runner and MSBuild; Microsoft documents this runner family for WDK driver builds with the WDK NuGet package.

Run locally from a Visual Studio 2026 Developer PowerShell with the Desktop development with C++ workload:

```powershell
.\windows\Test-WdkEnvironment.ps1
.\windows\Build-Wdk.ps1 -Configuration Release -Platform x64
```

MSBuild restores the WDK and matching SDK C++ packages through NuGet, disables signing for the unsigned lab build, and writes an unsigned lab .sys to `artifacts/driver/Release`. This current WDM source is only a toolchain foundation: it creates no device object, virtual disk, storage request queue or block I/O. It must never be installed as a storage driver.

The automated build does not perform Driver Verifier, Static Driver Verifier, HLK, hardware compatibility, power-failure or surprise-removal validation. It does not sign the driver or produce an INF/CAT install package. Those remain separate production gates.
