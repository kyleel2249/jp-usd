"""Read-only disk eligibility assessment and reservation planning.

Consumes the JSON produced by windows/Get-StorageInventory.ps1. Nothing here
opens a device or changes a partition table: the output is a plan.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ELIGIBLE = "Eligible"
INELIGIBLE = "Ineligible"
ALLOCATED = "AlreadyAllocated"
IN_USE = "InUse"
UNSUPPORTED = "Unsupported"
MAINTENANCE = "RequiresMaintenance"
OFFLINE = "Offline"
DEGRADED = "Degraded"
UNKNOWN = "Unknown"

SUPPORTED_BUSES = {"SATA", "SAS", "NVME", "USB", "ATA", "SCSI", "RAID", "SD"}
ALIGNMENT = 1 << 20
MINIMUM_REGION = 1 << 30


def _key(disk: dict) -> str:
    return str(disk.get("uniqueId") or "").strip()


def free_regions(disk: dict, partitions: list[dict]) -> list[dict]:
    """Aligned gaps between partitions, keeping 1 MiB clear at each end for GPT."""
    size = int(disk.get("sizeBytes") or 0)
    used = sorted((int(p["offsetBytes"]), int(p["offsetBytes"]) + int(p["sizeBytes"]))
                  for p in partitions if p.get("diskNumber") == disk.get("number"))
    regions, cursor = [], ALIGNMENT
    for start, end in used + [(size - ALIGNMENT, size)]:
        first = -(-cursor // ALIGNMENT) * ALIGNMENT
        last = min(start, size - ALIGNMENT) // ALIGNMENT * ALIGNMENT
        if last - first >= MINIMUM_REGION:
            regions.append({"offsetBytes": first, "lengthBytes": last - first})
        cursor = max(cursor, end)
    return regions


def layout_fingerprint(disk: dict, partitions: list[dict]) -> str:
    """Changes whenever identity, size or partition layout changes."""
    body = [_key(disk), disk.get("serialNumber"), disk.get("sizeBytes"),
            sorted((p.get("offsetBytes"), p.get("sizeBytes")) for p in partitions
                   if p.get("diskNumber") == disk.get("number"))]
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def assess(inventory: dict, allocated_ids=()) -> list[dict]:
    disks = inventory.get("disks") or []
    partitions = inventory.get("partitions") or []
    physical = {str(p.get("serialNumber") or "").strip(): p
                for p in inventory.get("physicalDisks") or []}
    identities = [_key(d) for d in disks]
    results = []
    for disk in disks:
        reasons: list[str] = []
        identity = _key(disk)
        mine = [p for p in partitions if p.get("diskNumber") == disk.get("number")]
        operational = {str(s).lower() for s in disk.get("operationalStatus") or []}
        health = str(physical.get(str(disk.get("serialNumber") or "").strip(), {})
                     .get("healthStatus") or "").lower()
        regions = free_regions(disk, partitions)
        bus = str(disk.get("busType") or "").upper()
        if not identity or identities.count(identity) > 1:
            state = UNKNOWN
            reasons.append("No unique stable identifier.")
        elif disk.get("isBoot") or disk.get("isSystem") or any(
                p.get("isBoot") or p.get("isSystem") for p in mine):
            state = INELIGIBLE
            reasons.append("Boot or system disk is protected.")
        elif identity in set(allocated_ids):
            state = ALLOCATED
            reasons.append("Already a pool member.")
        elif bus not in SUPPORTED_BUSES:
            state = UNSUPPORTED
            reasons.append(f"Bus type '{bus or 'unknown'}' is not supported.")
        elif disk.get("logicalSectorSize") not in (512, 4096):
            state = UNSUPPORTED
            reasons.append("Logical sector size must be 512 or 4096.")
        elif disk.get("isOffline"):
            state = OFFLINE
            reasons.append("Disk is offline.")
        elif health in ("warning", "unhealthy"):
            state = DEGRADED
            reasons.append(f"Health status is {health}.")
        elif disk.get("isReadOnly"):
            state = MAINTENANCE
            reasons.append("Disk is read-only.")
        elif str(disk.get("partitionStyle") or "").upper() != "GPT":
            state = MAINTENANCE
            reasons.append("A GPT partition table is required; initialise the disk deliberately first.")
        elif operational and not operational <= {"online", "ok"}:
            state = DEGRADED
            reasons.append("Operational status: " + ", ".join(sorted(operational)))
        elif not regions:
            state = IN_USE
            reasons.append("No unallocated region of at least 1 GiB.")
        else:
            state = ELIGIBLE
            if not health:
                reasons.append("Health data is unavailable for this device.")
        results.append({"uniqueId": identity, "number": disk.get("number"),
                        "name": disk.get("friendlyName"), "busType": bus, "state": state,
                        "reasons": reasons, "freeRegions": regions if state == ELIGIBLE else [],
                        "fingerprint": layout_fingerprint(disk, partitions)})
    return results


def plan_reservation(inventory: dict, unique_id: str, length_bytes: int,
                     *, confirmation: str, allocated_ids=()) -> dict:
    """Return an aligned region plan for an explicitly confirmed eligible disk."""
    if confirmation != unique_id:
        raise ValueError("Typed device identity confirmation does not match.")
    if length_bytes < MINIMUM_REGION or length_bytes % ALIGNMENT:
        raise ValueError("Reservation must be at least 1 GiB and a multiple of 1 MiB.")
    for entry in assess(inventory, allocated_ids):
        if entry["uniqueId"] != unique_id:
            continue
        if entry["state"] != ELIGIBLE:
            raise ValueError(f"Disk is {entry['state']}: {' '.join(entry['reasons'])}")
        for region in entry["freeRegions"]:
            if region["lengthBytes"] >= length_bytes:
                return {"mode": "PLAN_ONLY", "uniqueId": unique_id, "diskNumber": entry["number"],
                        "offsetBytes": region["offsetBytes"], "lengthBytes": length_bytes,
                        "fingerprint": entry["fingerprint"]}
        raise ValueError("No single free region is large enough.")
    raise ValueError("Disk not found in inventory.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Assess a saved storage inventory (read-only).")
    parser.add_argument("inventory", help="JSON from Get-StorageInventory.ps1 -OutputPath")
    args = parser.parse_args(argv)
    data = json.loads(Path(args.inventory).read_text(encoding="utf-8-sig"))
    print(json.dumps(assess(data), indent=2))


if __name__ == "__main__":
    main()
