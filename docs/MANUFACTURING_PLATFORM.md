# Manufacturing identity and controller catalog

JP-USD includes a catalog of the controller, host-interface, HBA and RAID models supplied in the manufacturing requirements. Catalog membership means a model is supported as a recognition candidate; it does not mean the host has detected that hardware.

## Evidence-based identification

Controller detection only reports IDENTIFIED when an exact catalog model string is found in explicit controller evidence fields (controller_model, controller_name, controller, hardware_ids, PCI vendor/device IDs, PnP IDs). Conflicting evidence is AMBIGUOUS. A disk brand or marketing model alone is not enough; otherwise status is UNIDENTIFIED. Inventory import preserves the evidence and creates a per-drive hardware fingerprint.

For Windows-native detection, the next driver-specific integration is to collect controller/parent PnP IDs and PCI VEN/DEV IDs using SetupAPI/Configuration Manager or CIM and map those identifiers to a reviewed hardware-ID database. PCI IDs are not guessed from marketing names.

## Per-drive manufacturing record

Each drive with a stable unique ID and serial in imported inventory receives:
- stable JP-USD device ID and SHA-256 hardware fingerprint;
- controller identification state and raw identity evidence;
- revisioned firmware development profile (build/source/toolchain/signing metadata; flashing off by default);
- initial observed firmware version and append-only firmware history;
- revisioned GPT/NTFS dry-run provisioning profile;
- manufacturing test history for capacity, media, SMART/health, performance, power-cycle and interface checks.

The registry uses SQLite WAL/FULL durability and the existing audit chain. Profile writes support optimistic revision checks. Test and firmware history records are append-only.

## API

- GET /api/manufacturing/controllers — controller catalog.
- GET /api/manufacturing/devices — all manufacturing device records.
- GET /api/manufacturing/devices/{unique_id} — device, firmware profile/history, provisioning profile and test history.
- PUT /api/manufacturing/devices/{unique_id}/profiles/firmware — revisioned profile update; body: profile and optional expected_revision.
- PUT /api/manufacturing/devices/{unique_id}/profiles/provisioning — same for provisioning profile.
- POST /api/manufacturing/devices/{unique_id}/firmware-history — append version event.
- POST /api/manufacturing/devices/{unique_id}/tests — append test result.

These endpoints are authenticated by the existing loopback bearer-token guard. Inventory import auto-creates manufacturing records for disks with both unique ID and serial. All controller names are catalogued but unknown/ambiguous silicon remains unclaimed.

## Firmware boundary

The profile is an editable, versioned engineering manifest, not an arbitrary firmware binary editor. Source compilation, signing, flashing and recovery require vendor/controller SDKs, exact board/flash layout, approved images, and controller-specific adapters. The firmware update service remains fail-closed and vendor-image-only. No generic flash writes are enabled by this registry.
