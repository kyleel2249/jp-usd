# Raw device and firmware safety policy

There is no raw physical-disk write executor: stable identity revalidation is mandatory before device access. the product supports inventory and preflight planning only for destructive raw-device workflows. It does not issue raw physical-disk writes, erase, format, partition-table destruction, destructive capacity tests, or firmware flash commands.

The `jpstorage.device_safety` module adds:
- Stable device identity and serial validation, including stable identity revalidation immediately before any future device open.
- Explicit exclusion of boot/system, pagefile, crash-dump, mounted-system and declared trading-data devices.
- Backup manifest hash, device binding, verified status and freshness checks.
- Typed exact-device identity confirmation.
- Auditable operation plan IDs in PLAN_ONLY mode.
- Firmware package hash checks and exact manufacturer/model/current-revision matching.
- Required vendor recovery method and an injected platform signature-verifier boundary.

A passing preflight is not permission to execute a destructive operation. It is not a replacement for an independent backup, operator review, vendor instructions, hardware interlocks or a tested rollback path. Firmware packages must be obtained from the hardware vendor and verified with Windows trust APIs; a manifest field alone is not a signature.
