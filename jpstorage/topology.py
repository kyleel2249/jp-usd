"""Persistent storage-topology catalogue for shared pools and independent disks.

This is a metadata/planning layer. It imports read-only Windows inventory and
records intended topology; it does not reserve raw sectors, alter partitions,
format disks, or expose a physical disk as a virtual block device. A drive is
not counted as active pool capacity until a separately validated physical
backend has reserved and verified its extents.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import eligibility


class TopologyError(RuntimeError):
    pass


class StorageTopologyCatalog:
    SCHEMA_VERSION = 1
    INDEPENDENT_FIXED = "INDEPENDENT_FIXED"
    INDEPENDENT_UNCLASSIFIED = "INDEPENDENT_UNCLASSIFIED"
    POOL_PENDING = "POOL_MEMBER_PENDING_BACKEND"

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "topology.sqlite3"
        self.lock = threading.RLock()
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS metadata(
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pools(
                    pool_id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                    layout TEXT NOT NULL, state TEXT NOT NULL,
                    created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS drives(
                    unique_id TEXT PRIMARY KEY, serial TEXT NOT NULL,
                    disk_number INTEGER NOT NULL, name TEXT NOT NULL,
                    manufacturer TEXT NOT NULL, model TEXT NOT NULL,
                    firmware TEXT NOT NULL, bus_type TEXT NOT NULL,
                    media_type TEXT NOT NULL, capacity_bytes INTEGER NOT NULL,
                    logical_sector INTEGER NOT NULL, physical_sector INTEGER NOT NULL,
                    partition_style TEXT NOT NULL, health TEXT NOT NULL,
                    is_boot INTEGER NOT NULL, is_system INTEGER NOT NULL,
                    is_read_only INTEGER NOT NULL, is_offline INTEGER NOT NULL,
                    is_removable INTEGER, fingerprint TEXT NOT NULL,
                    eligibility_state TEXT NOT NULL, reasons TEXT NOT NULL,
                    free_regions TEXT NOT NULL, topology_mode TEXT NOT NULL,
                    pool_id TEXT REFERENCES pools(pool_id),
                    inventory_seen REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS drives_pool_idx ON drives(pool_id);
            """)
            row = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
            if row is None:
                db.execute("INSERT INTO metadata(key,value) VALUES('schema_version',?)",
                           (str(self.SCHEMA_VERSION),))
            elif int(row[0]) != self.SCHEMA_VERSION:
                raise TopologyError("Unsupported topology catalogue schema.")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _physical_by_serial(inventory):
        return {str(d.get("serialNumber") or "").strip(): d
                for d in inventory.get("physicalDisks") or []}

    def import_inventory(self, inventory):
        """Import a read-only inventory snapshot; never opens a device handle."""
        if not isinstance(inventory, dict) or not isinstance(inventory.get("disks"), list):
            raise ValueError("inventory must contain a disks array")
        physical = self._physical_by_serial(inventory)
        assessed = {r["uniqueId"]: r for r in eligibility.assess(inventory)}
        now = time.time()
        imported = 0
        with self.lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for disk in inventory["disks"]:
                unique_id = str(disk.get("uniqueId") or "").strip()
                if not unique_id:
                    continue
                serial = str(disk.get("serialNumber") or "").strip()
                details = physical.get(serial, {})
                assessment = assessed.get(unique_id, {})
                existing = db.execute("SELECT * FROM drives WHERE unique_id=?",
                                      (unique_id,)).fetchone()
                # Preserve the operator's topology assignment, but invalidate it
                # if the stable layout fingerprint changes after rediscovery.
                mode = existing["topology_mode"] if existing else self.INDEPENDENT_UNCLASSIFIED
                pool_id = existing["pool_id"] if existing else None
                state = assessment.get("state", eligibility.UNKNOWN)
                fingerprint = assessment.get("fingerprint", "")
                if existing and existing["fingerprint"] != fingerprint and pool_id:
                    mode = self.POOL_PENDING
                    state = "STALE_LAYOUT"
                removable = disk.get("isRemovable")
                if removable is not None:
                    removable = 1 if bool(removable) else 0
                values = (
                    unique_id, serial, int(disk.get("number", -1)),
                    str(disk.get("friendlyName") or "Unknown device"),
                    str(details.get("manufacturer") or ""),
                    str(details.get("model") or disk.get("friendlyName") or ""),
                    str(details.get("firmwareVersion") or ""),
                    str(disk.get("busType") or "").upper(),
                    str(details.get("mediaType") or "Unknown"),
                    int(disk.get("sizeBytes") or 0),
                    int(disk.get("logicalSectorSize") or 0),
                    int(disk.get("physicalSectorSize") or disk.get("logicalSectorSize") or 0),
                    str(disk.get("partitionStyle") or ""),
                    str(details.get("healthStatus") or "Unknown"),
                    int(bool(disk.get("isBoot"))), int(bool(disk.get("isSystem"))),
                    int(bool(disk.get("isReadOnly"))), int(bool(disk.get("isOffline"))),
                    removable, fingerprint, state,
                    json.dumps(assessment.get("reasons", [])),
                    json.dumps(assessment.get("freeRegions", [])),
                    mode, pool_id, now
                )
                db.execute("""
                    INSERT INTO drives VALUES(
                        ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                    )
                    ON CONFLICT(unique_id) DO UPDATE SET
                        serial=excluded.serial,disk_number=excluded.disk_number,
                        name=excluded.name,manufacturer=excluded.manufacturer,
                        model=excluded.model,firmware=excluded.firmware,
                        bus_type=excluded.bus_type,media_type=excluded.media_type,
                        capacity_bytes=excluded.capacity_bytes,
                        logical_sector=excluded.logical_sector,
                        physical_sector=excluded.physical_sector,
                        partition_style=excluded.partition_style,health=excluded.health,
                        is_boot=excluded.is_boot,is_system=excluded.is_system,
                        is_read_only=excluded.is_read_only,is_offline=excluded.is_offline,
                        is_removable=excluded.is_removable,fingerprint=CASE WHEN drives.pool_id IS NOT NULL AND drives.fingerprint<>excluded.fingerprint THEN drives.fingerprint ELSE excluded.fingerprint END,
                        eligibility_state=CASE WHEN drives.pool_id IS NOT NULL AND drives.fingerprint<>excluded.fingerprint THEN 'STALE_LAYOUT' ELSE excluded.eligibility_state END,
                        reasons=excluded.reasons,free_regions=excluded.free_regions,
                        topology_mode=excluded.topology_mode,pool_id=excluded.pool_id,
                        inventory_seen=excluded.inventory_seen
                """, values)
                imported += 1
            db.commit()
        return {"imported": imported, "mode": "READ_ONLY_INVENTORY",
                "physical_mutations": 0}

    def create_pool(self, name, *, layout="span"):
        name = str(name or "").strip()
        if not name or len(name) > 96:
            raise ValueError("Pool name must contain 1 to 96 characters.")
        if layout not in {"span", "stripe", "mirror", "raid5", "raid6"}:
            raise ValueError("Unsupported storage layout.")
        pool_id = str(uuid.uuid4())
        with self.lock, self._db() as db:
            db.execute("INSERT INTO pools VALUES(?,?,?,?,?)",
                       (pool_id, name, layout, "PLANNED", time.time()))
        return {"pool_id": pool_id, "name": name, "layout": layout,
                "state": "PLANNED", "active_capacity_bytes": 0}

    def assign_to_pool(self, unique_id, pool_id, *, confirmation):
        if confirmation != unique_id:
            raise TopologyError("Typed stable device identity confirmation does not match.")
        with self.lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            drive = db.execute("SELECT * FROM drives WHERE unique_id=?", (unique_id,)).fetchone()
            pool = db.execute("SELECT * FROM pools WHERE pool_id=?", (pool_id,)).fetchone()
            if drive is None or pool is None:
                raise KeyError(unique_id if drive is None else pool_id)
            if drive["pool_id"]:
                raise TopologyError("Drive already belongs to a pool.")
            if drive["is_boot"] or drive["is_system"]:
                raise TopologyError("Boot and system drives cannot join a shared pool.")
            if drive["eligibility_state"] != eligibility.ELIGIBLE:
                raise TopologyError("Drive is not eligible: " + drive["eligibility_state"])
            if drive["is_offline"] or drive["is_read_only"]:
                raise TopologyError("Offline or read-only drives cannot join a pool.")
            if drive["health"].casefold() not in {"healthy", "ok"}:
                raise TopologyError("A positively healthy physical-device status is required.")
            logical, physical = drive["logical_sector"], drive["physical_sector"]
            if (logical not in (512, 4096) or physical not in (512, 4096)
                    or physical < logical or physical % logical
                    or drive["capacity_bytes"] % physical):
                raise TopologyError("Unsupported or inconsistent sector geometry.")
            if pool["layout"] in {"mirror", "raid5", "raid6"} and drive["is_removable"] != 0:
                raise TopologyError("Redundant layouts require positively identified non-removable members.")
            # A changed inventory fingerprint must be re-imported and reviewed.
            db.execute("UPDATE drives SET topology_mode=?,pool_id=? WHERE unique_id=?",
                       (self.POOL_PENDING, pool_id, unique_id))
            db.commit()
        return {"unique_id": unique_id, "pool_id": pool_id,
                "state": self.POOL_PENDING,
                "active_capacity_bytes": 0,
                "note": "Topology assignment only; no physical extents are reserved."}

    def keep_independent(self, unique_id, *, confirmation, fixed=False):
        if confirmation != unique_id:
            raise TopologyError("Typed stable device identity confirmation does not match.")
        with self.lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            drive = db.execute("SELECT * FROM drives WHERE unique_id=?", (unique_id,)).fetchone()
            if drive is None:
                raise KeyError(unique_id)
            if drive["pool_id"]:
                raise TopologyError("Evacuate and detach the drive from its pool first.")
            if fixed and drive["is_removable"] is not False and drive["is_removable"] != 0:
                raise TopologyError("Cannot classify a drive as fixed when removability is unknown or true.")
            mode = self.INDEPENDENT_FIXED if fixed else self.INDEPENDENT_UNCLASSIFIED
            db.execute("UPDATE drives SET topology_mode=? WHERE unique_id=?", (mode, unique_id))
            db.commit()
        return {"unique_id": unique_id, "topology_mode": mode}

    def remove_pool(self, pool_id):
        with self.lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM drives WHERE pool_id=?", (pool_id,)).fetchone():
                raise TopologyError("Detach every pool member before deleting the pool.")
            if db.execute("DELETE FROM pools WHERE pool_id=?", (pool_id,)).rowcount != 1:
                raise KeyError(pool_id)
            db.commit()

    def drives(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM drives ORDER BY disk_number").fetchall()
        return [{
            "unique_id": r["unique_id"], "serial": r["serial"],
            "disk_number": r["disk_number"], "name": r["name"],
            "manufacturer": r["manufacturer"], "model": r["model"],
            "firmware": r["firmware"], "bus_type": r["bus_type"],
            "media_type": r["media_type"], "capacity_bytes": r["capacity_bytes"],
            "logical_sector": r["logical_sector"], "physical_sector": r["physical_sector"],
            "health": r["health"], "eligibility_state": r["eligibility_state"],
            "reasons": json.loads(r["reasons"]), "free_regions": json.loads(r["free_regions"]),
            "topology_mode": r["topology_mode"], "pool_id": r["pool_id"],
            "is_removable": None if r["is_removable"] is None else bool(r["is_removable"]),
            "inventory_seen": r["inventory_seen"]
        } for r in rows]

    def pools(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM pools ORDER BY created").fetchall()
        drives = self.drives()
        result = []
        for pool in rows:
            members = [d for d in drives if d["pool_id"] == pool["pool_id"]]
            result.append({
                "pool_id": pool["pool_id"], "name": pool["name"],
                "layout": pool["layout"], "state": pool["state"],
                "members": members, "member_count": len(members),
                "active_capacity_bytes": 0,
                "planned_unallocated_bytes": sum(
                    region["lengthBytes"] for d in members for region in d["free_regions"]
                )
            })
        return result

    def topology(self):
        drives = self.drives()
        pools = self.pools()
        return {
            "drives": drives, "pools": pools,
            "independent_fixed": [d for d in drives if d["topology_mode"] == self.INDEPENDENT_FIXED],
            "independent_unclassified": [d for d in drives if d["topology_mode"] == self.INDEPENDENT_UNCLASSIFIED],
            "pool_pending_backend": [d for d in drives if d["topology_mode"] == self.POOL_PENDING],
            "physical_mutations_enabled": False,
            "production_block_backend": False
        }
