# Drive firmware management

This feature **updates** drive firmware with unmodified, vendor-published images. It does not edit, patch or generate firmware. Firmware images are vendor-specific and signed, and a modified image can permanently disable a drive.

## What it does

1. **Advisories** – on every drive (and in the response when a drive is added to a pool) the service compares the firmware version in the imported inventory with an optional catalog you maintain.
2. **Inspect** – read-only query of the drive's firmware slots (`Get-StorageFirmwareInformation`).
3. **Plan / dry run** – `POST /api/firmware/apply` without `execute` only reviews the update and returns blockers and warnings.
4. **Apply** – hands the image to Windows' `Update-StorageFirmware`. Windows and the drive validate the image themselves.

Nothing is ever flashed automatically, including when drives are created or added to pools: creation only produces an advisory.

## Catalog (optional)

Create `firmware-catalog.json` in the service root (default `%USERPROFILE%\.jp-usd`):

```json
{"entries": [{"manufacturer": "Vendor", "model": "Model name as shown in inventory",
              "target_version": "2.0", "image_sha256": "<vendor-published sha256>",
              "notes": "Release notes URL or summary"}]}
```

Versions are compared for equality only; check the vendor's release notes to confirm the target is actually newer.

## Enabling updates

Updates are off by default. Start the service with `--enable-firmware-updates` (Windows only). Without the flag, advisories, inspection and dry runs still work and any `execute: true` request is refused with `403`.

## Safety gates for every flash

- vendor SHA-256 supplied and matching the image;
- not a boot or system disk, not a pool member (detach first), reports healthy, NVMe/SATA/SAS only;
- drive resolved by recorded serial number and the firmware version must still match the inventory;
- exact typed confirmation `FLASH <drive unique id>`;
- one update at a time; every request and outcome is written to the hash-chained audit log;
- parameters are passed to PowerShell via environment variables, never interpolated into the script.

Multi-slot drives require an explicit `slot`; use Inspect to list slots.

## Caveats

The PowerShell path has not been exercised against physical hardware in CI. Try it first on a spare, backed-up drive, on stable power. Always follow the vendor's own instructions for your model.
