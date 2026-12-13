# JP-USD manufacturing provisioning

Run a read-only preflight:

```powershell
.\Provision-Drive.ps1 -DiskNumber 2 -Letter E
```

The default invocation emits a JSON plan and performs no disk writes.

## Supported provisioning profile

- Partition style: GPT (default) or MBR.
- Filesystem: NTFS (default), ReFS, exFAT or FAT32, subject to Windows and device support.
- Primary partition: whole available capacity by default, or a bounded size in GiB.
- Volume label and allocation-unit size are configurable.
- Quick format is the default; full format is opt-in with -FullFormat.

## Explicit execution

Execution requires elevated PowerShell, a RAW disk with no partitions, online and writable state, and both a stable UniqueId and serial number. The operator must supply both exact identity values and the exact phrase PROVISION <UniqueId>. Identity is re-read before initialization, partition creation, formatting and final verification.

Example (replace values with exact values from a fresh inventory):

```powershell
.\Provision-Drive.ps1 -DiskNumber 2 -Letter E -PartitionStyle GPT `
  -FileSystem NTFS -Label "JPUSD-DATA" `
  -ConfirmDiskId "EXACT-UNIQUE-ID" -ConfirmSerial "EXACT-SERIAL" `
  -ConfirmationPhrase "PROVISION EXACT-UNIQUE-ID" -Execute
```

The script refuses non-RAW disks, existing partitions, boot/system disks, offline/read-only devices, ambiguous identities, and MBR layouts above 2 TiB. A failure after initialization can leave the disk partially provisioned; inspect it and do not blindly rerun. It does not run on discovery, firmware-profile creation, or drive attachment.

## Firmware development vs. firmware update

jpstorage/firmware.py currently provides firmware advisories, read-only firmware-slot inspection, hash-checked vendor-image update planning, and guarded Windows Update-StorageFirmware submission. It does not patch arbitrary firmware binaries or compile firmware source.

A safe custom firmware pipeline must be bound to the actual controller/SoC, board revision, flash geometry, bootloader, vendor protocol, source tree, build toolchain and recovery path. Those values are not interchangeable across drive models. The next implementation step for custom firmware editing is a profile/build adapter for the exact controller family and a reproducible signed build, with flashing kept as a separate explicit and recoverable operation. Never infer a firmware image from capacity or model-name similarity alone.

Manufacturing automation should be staged:
1. Create/register the device record and hardware revision.
2. Generate its model-specific firmware workspace and build from matching source/toolchain.
3. Verify the build manifest, image hash and vendor/OEM signature policy.
4. Provision blank media using the explicit workflow above.
5. Run read/write, capacity, SMART/health and power-cycle validation.
6. Archive firmware, provisioning and test evidence against the device serial/unique ID.

No physical firmware modification or destructive formatting is automatic.
