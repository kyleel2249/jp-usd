# Privileged disk and firmware operations

The current implementation in jpstorage.device_safety provides fail-closed planning and validation only. It does not execute raw disk writes, erases, formatting, repartitioning, destructive capacity tests, vendor commands or firmware flashing.

Disk planning requires stable device identity and serial, excludes boot/system, pagefile, crash-dump, mounted-system and declared trading-data devices, requires a fresh device snapshot, and binds backup evidence to the exact target. Backup manifests are hash-checked, freshness-checked and must declare verified contents. A typed exact-device confirmation is required. The resulting plan is PLAN_ONLY and execution_enabled=false. AuditChain adds an append-only hash-chained JSONL log; protect it with restrictive OS ACLs and external log shipping.

Firmware validation requires exact manufacturer, model, hardware revision and current firmware; package SHA-256 must match; the package must have a trusted vendor signature; and the manifest must include a vendor recovery method. The Windows signature-verifier callback is an integration seam, not a trust boundary until implemented with Authenticode/catalog trust APIs and pinned publisher policy. Successful validation is VALIDATED_NOT_FLASHED.

## Production executor requirements

A future separately reviewed Windows executor must re-enumerate PnP identity immediately before open; acquire an exclusive handle; exclude boot, system, pagefile, crash-dump, BitLocker, mounted, clustered and protected/trading volumes; verify restore-tested backup; require short-lived operation-bound confirmation; journal intent and checkpoints off-target; recover deterministically after power loss; verify postconditions; and use vendor-supported signed firmware tooling only. A kernel driver must expose a narrow IOCTL surface and never accept arbitrary physical addresses or untrusted firmware payloads.

The uploaded wdksetup(1).exe has been statically identified as a PE32 executable. Its SHA-256 is ef1f16051b03564e20788ccee17262bee6e032ce4dd8dcfcafa6bf1ec1a90e03. It was not executed and its Authenticode publisher/signature has not been verified here. Verify it on Windows before installation.
