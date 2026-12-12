# Privileged disk and firmware operations

The current implementation provides fail-closed planning and validation only. It does not execute raw disk writes, erases, formatting, repartitioning, destructive capacity tests, vendor commands or firmware flashing.

Disk planning requires a fresh unique match of device UniqueId and serial, excludes boot/system disks, rejects caller-designated protected volumes (including trading volumes), and requires a verified, restore-tested backup bound to the same device. It produces an exact confirmation challenge and a PLAN_ONLY_NOT_EXECUTABLE plan. AuditChain provides an append-only hash-chained JSONL log; protect it with restrictive OS ACLs and external log shipping.

Firmware validation requires exact manufacturer, model, hardware revision and current firmware; the package SHA-256 must match; and a trusted Windows Authenticode/catalog validator must verify the vendor signature. The current callback is an integration seam, not a trust boundary by itself. Successful validation returns VALIDATED_ONLY_NOT_FLASHED.

## Production executor requirements

A future separately reviewed Windows executor must re-enumerate PnP identity immediately before open; acquire an exclusive handle; exclude boot, system, pagefile, crash-dump, BitLocker, mounted, clustered and protected/trading volumes; verify restore-tested backup; require short-lived operation-bound confirmation; journal intent and checkpoints off-target; recover deterministically after power loss; verify postconditions; and use vendor-supported signed firmware tooling only. A kernel driver must expose a narrow IOCTL surface and never accept arbitrary physical addresses or untrusted firmware payloads.

## WDK installer supplied

The uploaded wdksetup(1).exe is a PE32 Windows executable with SHA-256 ef1f16051b03564e20788ccee17262bee6e032ce4dd8dcfcafa6bf1ec1a90e03. It was not executed. Its Authenticode publisher, signature and product version have not been verified here. Verify the signature and match its version to the selected Visual Studio/Windows SDK before installing on a managed Windows development host.
