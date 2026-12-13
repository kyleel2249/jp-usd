# Vendor USB flash integration

## Integration model

JP-USD maintains one application-level manufacturing workflow while keeping vendor
firmware, NAND modules, command protocols, and driver dependencies in separate
controller-family namespaces. Alcor xT23/xT24 resources must never be selected by a
ChipsBank controller match, and vice versa.

The Alcor package importer is:

```powershell
python tools/import_vendor_flash.py "C:\\VendorPackages\\ALCOR_U2_MP_v20.09.04.00_xT23_xT24"
```

It reads the Alcor `AlcorMP.ini`, `CTL/28/ModuleList.ini`, and
`CTL/28/FlashList.ini`, indexes BIN files in `BIN`, `DGD_BIN`, and
`SCAN_BIN`, and writes a JSON catalogue containing relative paths, sizes, SHA-256
hashes, flash-profile parameters, module mappings, and unresolved targets. For a
ChipsBank package, use `python tools/import_vendor_flash.py <package-root> --vendor chipsbank`;
that inventories supplied EXE/DLL/BIN/INI/SYS resources and reports whether the companion
package is complete.

The importer does not copy, modify, patch, or flash vendor binaries. The operator
retains the original vendor package in its extracted directory. Module resolution
requires an exact source-module mapping and rechecks the target file hash at use time.
There is no cross-vendor fallback.

## Current source-package coverage

### Alcor U2 MP 20.09.04.00

The supplied xT23/xT24 package contains the Alcor X3 controller API, USB communication
libraries, low-level flash libraries, ECC support, burn-in/read-write test components,
serial-number support, Windows driver packages, configuration files, and BIN resources.

The supplied package currently indexes 266 flash-profile entries, 195 module mappings,
and 226 BIN assets across the controller's BIN, DGD_BIN, and SCAN_BIN folders. Two
mapping targets remain unresolved in the supplied archive:

- `28_Micron16T_LS_04.bin`
- `36_HY3DM1.bin`

These are reported rather than substituted with a different module.

Static PE export inspection found a single named export on `UfdApi_X3.dll`:
`UfdApi_ExportFunc`; `UfdComLib.dll` similarly exposes `UfdCom_ExportFunc`.
The `BurnIN.dll` exports `BurnInTest` and `RWSpeedTest`. The dispatcher ABI,
structure layouts, calling conventions, operation codes, buffer ownership, and
completion semantics have not been established from the supplied materials. The
binary exports must not be called through guessed signatures.

### ChipsBank UMPTool V6A

Only `UmpToolV6A.exe` was supplied. Its companion DLLs, controller firmware, flash
database, configuration files, and driver package were not supplied. Consequently,
there is no ChipsBank firmware payload to import yet, and its command dispatcher ABI
cannot be integrated from the EXE alone.

## Operation integration contract

The shared UI and job model can represent controller discovery, Flash ID reading,
scan, erase, format, firmware/module programming, configuration read/write, read/write
verification, burn-in, benchmark, serial-number programming, and recovery. Each
operation must be dispatched through the backend registered for the positively
identified controller family. The common layer must not translate Alcor vendor opcodes
into ChipsBank opcodes or invent a generic command where the vendor ABI is unknown.

A backend is considered executable only after its vendor API contract is established,
its dependencies are integrity-checked, and its command/result structures are tested.
This is not a UI feature toggle: it is a requirement for issuing correct hardware
commands. The existing Windows disk/partition operations remain separate from
controller-level NAND manufacturing operations.

## Binary distribution

Vendor binaries are not committed into the public source repository by this importer.
Keep the original vendor archives in an operator-controlled, access-restricted package
store, record hashes in the generated catalogue, and stage the package into the local
runtime only when redistribution rights and vendor licensing permit it.
