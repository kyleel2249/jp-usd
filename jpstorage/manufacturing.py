"""Controller catalog and per-drive manufacturing lifecycle registry.

Identification is evidence-based: model/vendor strings are not treated as proof of a
controller. Unknown or ambiguous hardware remains explicitly UNIDENTIFIED.
This is a metadata/workflow layer, not a generic firmware disassembler/flasher.
"""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path

CONTROLLER_NAMES = [
    "Phison",
    "Silicon Motion",
    "Realtek",
    "ASMedia",
    "Custom controller",
    "Toshiba",
    "SanDisk",
    "Intel PCH SATA",
    "Intel RST",
    "Intel VMD",
    "Intel ICH2",
    "Intel ICH3",
    "Intel ICH4",
    "Intel ICH5",
    "Intel ICH6",
    "Intel ICH7",
    "Intel ICH8",
    "Intel ICH9",
    "Intel ICH10",
    "AMD FCH SATA",
    "AMD RAIDXpert2",
    "ASMedia ASM1061",
    "ASMedia ASM1062",
    "ASMedia ASM1064",
    "ASMedia ASM1164",
    "ASMedia ASM1166",
    "ASMedia ASM2362",
    "ASMedia ASM2364",
    "ASMedia ASM2464PD",
    "JMicron JMB360",
    "JMicron JMB361",
    "JMicron JMB362",
    "JMicron JMB363",
    "JMicron JMB368",
    "JMicron JMB575",
    "JMicron JMB582",
    "JMicron JMB585",
    "JMicron JMS567",
    "JMicron JMS578",
    "JMicron JMS583",
    "Marvell 88SE6121",
    "Marvell 88SE9120",
    "Marvell 88SE9123",
    "Marvell 88SE9125",
    "Marvell 88SE9128",
    "Marvell 88SE9172",
    "Marvell 88SE9215",
    "Marvell 88SE9230",
    "Marvell 88SE9235",
    "Marvell 88SE9485",
    "Realtek RTL9210",
    "Realtek RTL9210B",
    "Realtek RTL9220DP",
    "VIA VT6410",
    "VIA VT6420",
    "VIA VT6421",
    "Silicon Image SiI 0680",
    "Silicon Image SiI 3112",
    "Silicon Image SiI 3114",
    "Silicon Image SiI 3124",
    "Silicon Image SiI 3132",
    "Silicon Image SiI 3512",
    "Promise Ultra100",
    "Promise Ultra133",
    "Promise FastTrak TX2300",
    "Promise FastTrak TX4310",
    "Broadcom SAS 1068E",
    "Broadcom SAS 2008",
    "Broadcom SAS 2108",
    "Broadcom SAS 2208",
    "Broadcom SAS 2308",
    "Broadcom SAS 3008",
    "Broadcom SAS 3108",
    "Broadcom SAS 3408",
    "Broadcom SAS 3508",
    "Broadcom SAS 3808",
    "Broadcom SAS 3908",
    "Broadcom HBA 9400",
    "Broadcom HBA 9500",
    "Broadcom HBA 9600",
    "Broadcom MegaRAID 9260",
    "Broadcom MegaRAID 9271",
    "Broadcom MegaRAID 9361",
    "Broadcom MegaRAID 9460",
    "Broadcom MegaRAID 9560",
    "Broadcom MegaRAID 9670",
    "Dell PERC H200",
    "Dell PERC H310",
    "Dell PERC H330",
    "Dell PERC H350",
    "Dell PERC H700",
    "Dell PERC H710",
    "Dell PERC H730",
    "Dell PERC H740P",
    "Dell PERC H755",
    "Dell PERC H840",
    "Dell HBA330",
    "Dell HBA355i",
    "HPE Smart Array P410i",
    "HPE Smart Array P420i",
    "HPE Smart Array P440ar",
    "HPE Smart Array P408i-a",
    "HPE Smart Array P816i-a",
    "HPE Smart Array E208i-a",
    "Microchip Adaptec SmartRAID 3151",
    "Microchip Adaptec SmartRAID 3154",
    "Microchip Adaptec SmartRAID 3162",
    "Microchip Adaptec SmartRAID 3254",
    "Microchip Adaptec SmartHBA 2100",
    "Microchip Adaptec SmartHBA 2200",
    "Adaptec ASR-6805",
    "Adaptec ASR-71605",
    "Adaptec ASR-8405",
    "Adaptec AIC-7850",
    "Adaptec AIC-7890",
    "Adaptec AHA-2940",
    "LSI 53C810",
    "LSI 53C875",
    "LSI 53C895",
    "HighPoint RocketRAID 640L",
    "HighPoint RocketRAID 2720SGL",
    "HighPoint RocketRAID 3740A",
    "HighPoint SSD7101A",
    "HighPoint SSD7104F",
    "HighPoint SSD7505",
    "HighPoint SSD7540",
    "Areca ARC-1214",
    "Areca ARC-1224",
    "Areca ARC-1883i",
    "Areca ARC-1886",
    "Phison PS3108-S8",
    "Phison PS3109-S9",
    "Phison PS3110-S10",
    "Phison PS3111-S11",
    "Phison PS3112-S12",
    "Phison PS5007-E7",
    "Phison PS5008-E8",
    "Phison PS5012-E12",
    "Phison PS5013-E13T",
    "Phison PS5015-E15T",
    "Phison PS5016-E16",
    "Phison PS5018-E18",
    "Phison PS5019-E19T",
    "Phison PS5021-E21T",
    "Phison PS5026-E26",
    "Phison PS5027-E27T",
    "Phison PS5031-E31T",
    "Silicon Motion SM2246EN",
    "Silicon Motion SM2256",
    "Silicon Motion SM2258",
    "Silicon Motion SM2258XT",
    "Silicon Motion SM2259",
    "Silicon Motion SM2259XT",
    "Silicon Motion SM2260",
    "Silicon Motion SM2262",
    "Silicon Motion SM2262EN",
    "Silicon Motion SM2263",
    "Silicon Motion SM2263XT",
    "Silicon Motion SM2265",
    "Silicon Motion SM2267",
    "Silicon Motion SM2267XT",
    "Silicon Motion SM2268XT",
    "Silicon Motion SM2269XT",
    "Silicon Motion SM2270",
    "Silicon Motion SM2508",
    "Samsung S4LN045X01 (MEX)",
    "Samsung S4LN058A01 (MGX)",
    "Samsung S4LP077X01 (MJX)",
    "Samsung S4LR020 (Polaris)",
    "Samsung S4LR021 (Phoenix)",
    "Samsung S4LR033 (Elpis)",
    "Samsung S4LV008 (Pascal)",
    "Samsung Piccolo",
    "InnoGrit IG5208",
    "InnoGrit IG5216",
    "InnoGrit IG5220",
    "InnoGrit IG5236",
    "InnoGrit IG5666",
    "Maxio MAS0902A",
    "Maxio MAS1102",
    "Maxio MAP1001",
    "Maxio MAP1002",
    "Maxio MAP1202",
    "Maxio MAP1602",
    "Maxio MAP1806",
    "Marvell 88SS9174",
    "Marvell 88SS9187",
    "Marvell 88SS9189",
    "Marvell 88SS1074",
    "Marvell 88SS1092",
    "Marvell 88SS1093",
    "Marvell 88SS1100",
    "Marvell Bravera SC5",
    "SK hynix Cepheus",
    "SK hynix Aries",
    "SK hynix Alistar",
    "SK hynix Pearl",
    "WD/SanDisk 20-82-007011",
    "WD/SanDisk 20-82-10023-A1",
    "WD/SanDisk 20-82-10081-A1",
    "Kioxia TC58NC1202GST",
    "Micron DM01B2",
    "Micron DM02A1",
    "Starblaze STAR1000P",
    "Tenafe TC2200",
    "Tigo/YeeStor YS9082HC"
]
FAMILIES = {
    "host_sata": ("Intel PCH SATA", "Intel ICH", "AMD FCH SATA", "ASMedia ASM10", "ASMedia ASM11", "JMicron JMB3", "VIA VT", "Silicon Image SiI", "Promise Ultra", "Promise FastTrak"),
    "host_nvme_usb": ("Intel RST", "Intel VMD", "ASMedia ASM23", "JMicron JMS", "Realtek RTL"),
    "sas_raid_hba": ("Broadcom", "Dell PERC", "Dell HBA", "HPE Smart Array", "Microchip Adaptec", "Adaptec ASR", "Adaptec AIC", "Adaptec AHA", "LSI 53C", "HighPoint RocketRAID", "Areca ARC"),
    "ssd_controller": ("Phison PS", "Silicon Motion SM", "Samsung S", "Samsung Piccolo", "InnoGrit", "Maxio", "Marvell 88SS", "Marvell Bravera", "SK hynix", "WD/SanDisk", "Kioxia", "Micron", "Starblaze", "Tenafe", "Tigo/YeeStor"),
    "manufacturer_or_custom": ("Phison", "Silicon Motion", "Realtek", "ASMedia", "Custom controller", "Toshiba", "SanDisk"),
}


def controller_catalog():
    rows = []
    for name in CONTROLLER_NAMES:
        family = next((key for key, prefixes in FAMILIES.items() if name.startswith(prefixes)), "other")
        rows.append({"name": name, "family": family, "identification": "catalogued_not_detected",
                     "evidence_required": ["controller_model", "controller_name", "hardware_ids", "pci_vendor_id/device_id", "pnp_device_id"]})
    return rows


def identify_controller(evidence):
    if not isinstance(evidence, dict):
        evidence = {}
    fields = ("controller_model", "controller_name", "controller", "hardware_ids",
              "pci_vendor_id", "pci_device_id", "pnp_device_id", "controller_pnp_id",
              "controllerPnpId", "controllerName", "parentPnpIds", "hardwareIds",
              "pciVendorId", "pciDeviceId", "pnpDeviceId")
    text = " ".join(str(evidence.get(k, "")) for k in fields).casefold()
    # Prefer longest specific model names over broad manufacturer labels.
    matches = [n for n in CONTROLLER_NAMES if len(n) > 8 and n.casefold() in text]
    matches.sort(key=len, reverse=True)
    if not matches:
        return {"status": "UNIDENTIFIED", "controller": None, "candidates": [],
                "reason": "No exact controller model was present in the hardware evidence. Drive brand/model is not proof of controller silicon."}
    if len(matches) > 1 and len(matches[0]) == len(matches[1]):
        return {"status": "AMBIGUOUS", "controller": None, "candidates": matches,
                "reason": "Conflicting controller model strings were found."}
    name = matches[0]
    family = next((key for key, prefixes in FAMILIES.items() if name.startswith(prefixes)), "other")
    return {"status": "IDENTIFIED", "controller": name, "family": family,
            "candidates": [name], "reason": "Exact catalog model string matched supplied hardware evidence."}


class ManufacturingError(ValueError):
    pass


class ManufacturingRegistry:
    def __init__(self, root, topology, audit=None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "manufacturing.sqlite3"
        self.topology = topology
        self.audit = audit
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS devices(
                unique_id TEXT PRIMARY KEY, device_id TEXT NOT NULL UNIQUE,
                serial TEXT NOT NULL, hardware_fingerprint TEXT NOT NULL,
                manufacturer TEXT NOT NULL, model TEXT NOT NULL,
                firmware_version TEXT NOT NULL, controller_json TEXT NOT NULL,
                identity_json TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS firmware_profiles(
                unique_id TEXT PRIMARY KEY REFERENCES devices(unique_id),
                profile_json TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS firmware_history(
                id TEXT PRIMARY KEY, unique_id TEXT NOT NULL REFERENCES devices(unique_id),
                version TEXT NOT NULL, image_sha256 TEXT, source TEXT NOT NULL,
                status TEXT NOT NULL, notes TEXT NOT NULL, created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS firmware_history_device ON firmware_history(unique_id,created);
            CREATE TABLE IF NOT EXISTS provisioning_profiles(
                unique_id TEXT PRIMARY KEY REFERENCES devices(unique_id),
                profile_json TEXT NOT NULL, revision INTEGER NOT NULL, updated REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS manufacturing_tests(
                id TEXT PRIMARY KEY, unique_id TEXT NOT NULL REFERENCES devices(unique_id),
                test_name TEXT NOT NULL, status TEXT NOT NULL, results_json TEXT NOT NULL,
                operator TEXT NOT NULL, created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS manufacturing_tests_device ON manufacturing_tests(unique_id,created);
            """)

    @contextmanager
    def _db(self):
        """Yield a configured connection and always release its OS file handle.

        sqlite3.Connection's context manager commits/rolls back transactions but
        does not close the connection. Explicit closure is required on Windows,
        where an open handle prevents temporary-directory cleanup and safe DB
        replacement during service maintenance.
        """
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA foreign_keys=ON")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
        finally:
            db.close()

    def _log(self, entry):
        if self.audit:
            self.audit.append({"component": "manufacturing", **entry})

    @staticmethod
    def _fingerprint(identity):
        raw = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        return hashlib.sha256(raw).hexdigest()

    def sync_inventory(self, inventory):
        if not isinstance(inventory, dict) or not isinstance(inventory.get("disks"), list):
            raise ManufacturingError("inventory must contain a disks list")
        physical = {str(x.get("serialNumber") or "").strip(): x
                    for x in inventory.get("physicalDisks") or []}
        now, created, updated = time.time(), 0, 0
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for disk in inventory["disks"]:
                uid = str(disk.get("uniqueId") or "").strip()
                serial = str(disk.get("serialNumber") or "").strip()
                if not uid or not serial:
                    continue
                detail = physical.get(serial, {})
                evidence = {**detail, **disk}
                controller = identify_controller(evidence)
                identity = {
                    "unique_id": uid, "serial": serial,
                    "manufacturer": str(detail.get("manufacturer") or disk.get("manufacturer") or ""),
                    "model": str(detail.get("model") or disk.get("model") or disk.get("friendlyName") or ""),
                    "bus_type": str(disk.get("busType") or ""),
                    "capacity_bytes": int(disk.get("sizeBytes") or 0),
                    "logical_sector": int(disk.get("logicalSectorSize") or 0),
                    "physical_sector": int(disk.get("physicalSectorSize") or 0),
                    "pnp_device_id": str(evidence.get("pnp_device_id") or evidence.get("pnpDeviceId") or ""),
                    "controller_name": str(evidence.get("controller_name") or evidence.get("controllerName") or ""),
                    "controller_pnp_id": str(evidence.get("controller_pnp_id") or evidence.get("controllerPnpId") or ""),
                    "parent_pnp_ids": evidence.get("parent_pnp_ids") or evidence.get("parentPnpIds") or [],
                    "hardware_ids": evidence.get("hardware_ids") or evidence.get("hardwareIds") or [],
                    "pci_vendor_id": str(evidence.get("pci_vendor_id") or evidence.get("pciVendorId") or ""),
                    "pci_device_id": str(evidence.get("pci_device_id") or evidence.get("pciDeviceId") or ""),
                }
                fingerprint = self._fingerprint(identity)
                old = db.execute("SELECT hardware_fingerprint,firmware_version,serial FROM devices WHERE unique_id=?", (uid,)).fetchone()
                if old is not None and old["serial"] != serial:
                    raise ManufacturingError("Stable unique ID is now associated with a different serial; refusing to merge two physical drives.")
                device_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "jp-usd:" + uid + ":" + serial))
                db.execute("""INSERT INTO devices VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(unique_id) DO UPDATE SET
                    serial=excluded.serial,hardware_fingerprint=excluded.hardware_fingerprint,
                    manufacturer=excluded.manufacturer,model=excluded.model,
                    firmware_version=excluded.firmware_version,controller_json=excluded.controller_json,
                    identity_json=excluded.identity_json,updated=excluded.updated""",
                    (uid, device_id, serial, fingerprint, identity["manufacturer"], identity["model"],
                     str(detail.get("firmwareVersion") or disk.get("firmwareVersion") or ""),
                     json.dumps(controller, sort_keys=True), json.dumps(identity, sort_keys=True), now, now))
                if old is None:
                    created += 1
                    db.execute("INSERT INTO firmware_profiles VALUES(?,?,?,?)",
                               (uid, json.dumps({"hardware_specific": True, "controller": controller,
                                "source_tree": None, "toolchain": None, "build_target": None,
                                "signing_policy": "vendor_or_manufacturer_required",
                                "flash_enabled": False, "status": "PROFILE_ONLY_REQUIRES_CONTROLLER_ADAPTER"}, sort_keys=True), 1, now))
                    db.execute("INSERT INTO provisioning_profiles VALUES(?,?,?,?)",
                               (uid, json.dumps({"partition_style": "GPT", "filesystem": "NTFS",
                                "volume_label": "JPUSD", "partition_size_bytes": None,
                                "allocation_unit_size": 4096, "mode": "DRY_RUN",
                                "destructive_execution_requires_explicit_operator_confirmation": True}, sort_keys=True), 1, now))
                    version = str(detail.get("firmwareVersion") or disk.get("firmwareVersion") or "")
                    db.execute("INSERT INTO firmware_history VALUES(?,?,?,?,?,?,?,?)",
                               (str(uuid.uuid4()), uid, version or "UNKNOWN", None, "inventory",
                                "OBSERVED", "Initial firmware version observed during inventory import.", now))
                else:
                    observed_version = str(detail.get("firmwareVersion") or disk.get("firmwareVersion") or "")
                    if observed_version and observed_version != old["firmware_version"]:
                        db.execute("INSERT INTO firmware_history VALUES(?,?,?,?,?,?,?,?)",
                                   (str(uuid.uuid4()), uid, observed_version, None, "inventory",
                                    "OBSERVED", "Firmware version changed in a subsequent inventory snapshot.", now))
                    if old["hardware_fingerprint"] != fingerprint:
                        updated += 1
            db.commit()
        if created or updated:
            self._log({"action": "inventory_synced", "created": created, "updated": updated})
        return {"created": created, "updated": updated, "total": created + updated}

    def devices(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM devices ORDER BY created").fetchall()
        return [self._device(r) for r in rows]

    @staticmethod
    def _device(row):
        return {"unique_id": row["unique_id"], "device_id": row["device_id"],
                "serial": row["serial"], "hardware_fingerprint": row["hardware_fingerprint"],
                "manufacturer": row["manufacturer"], "model": row["model"],
                "firmware_version": row["firmware_version"],
                "controller": json.loads(row["controller_json"]),
                "identity": json.loads(row["identity_json"]),
                "created": row["created"], "updated": row["updated"]}

    def device(self, unique_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM devices WHERE unique_id=?", (unique_id,)).fetchone()
            if row is None:
                raise KeyError(unique_id)
            result = self._device(row)
            fp = db.execute("SELECT profile_json,revision,updated FROM firmware_profiles WHERE unique_id=?", (unique_id,)).fetchone()
            pp = db.execute("SELECT profile_json,revision,updated FROM provisioning_profiles WHERE unique_id=?", (unique_id,)).fetchone()
            result["firmware_profile"] = {**json.loads(fp["profile_json"]), "revision": fp["revision"], "updated": fp["updated"]}
            result["provisioning_profile"] = {**json.loads(pp["profile_json"]), "revision": pp["revision"], "updated": pp["updated"]}
            result["firmware_history"] = [dict(x) for x in db.execute("SELECT * FROM firmware_history WHERE unique_id=? ORDER BY created", (unique_id,))]
            result["manufacturing_tests"] = [dict(x) | {"results": json.loads(x["results_json"])} for x in db.execute("SELECT * FROM manufacturing_tests WHERE unique_id=? ORDER BY created", (unique_id,))]
            return result

    def update_profile(self, unique_id, kind, profile, expected_revision=None):
        if kind not in {"firmware", "provisioning"} or not isinstance(profile, dict):
            raise ManufacturingError("kind must be firmware/provisioning and profile must be an object.")
        if len(json.dumps(profile)) > 65536:
            raise ManufacturingError("Profile exceeds 64 KiB.")
        table = "firmware_profiles" if kind == "firmware" else "provisioning_profiles"
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(f"SELECT revision FROM {table} WHERE unique_id=?", (unique_id,)).fetchone()
            if row is None:
                raise KeyError(unique_id)
            if expected_revision is not None and expected_revision != row["revision"]:
                raise ManufacturingError("Profile revision conflict; fetch the latest revision and retry.")
            revision = row["revision"] + 1
            db.execute(f"UPDATE {table} SET profile_json=?,revision=?,updated=? WHERE unique_id=?",
                       (json.dumps(profile, sort_keys=True), revision, time.time(), unique_id))
            db.commit()
        self._log({"action": "profile_updated", "unique_id": unique_id, "kind": kind, "revision": revision})
        return {"unique_id": unique_id, "kind": kind, "revision": revision, "profile": profile}

    def add_firmware_version(self, unique_id, version, *, image_sha256=None, source="operator", status="RECORDED", notes=""):
        version = str(version or "").strip()
        if not version or len(version) > 128:
            raise ManufacturingError("Firmware version must contain 1 to 128 characters.")
        if image_sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", str(image_sha256)):
            raise ManufacturingError("image_sha256 must be a 64-character SHA-256 hex digest.")
        if status not in {"OBSERVED", "BUILT", "VERIFIED", "FLASH_SUBMITTED", "FLASH_CONFIRMED", "FAILED", "ROLLED_BACK", "RECORDED"}:
            raise ManufacturingError("Unsupported firmware history status.")
        record_id, now = str(uuid.uuid4()), time.time()
        with self._db() as db:
            db.execute("INSERT INTO firmware_history VALUES(?,?,?,?,?,?,?,?)",
                       (record_id, unique_id, version, image_sha256.lower() if image_sha256 else None,
                        source[:128], status, notes[:2048], now))
            if status in {"OBSERVED", "FLASH_CONFIRMED"}:
                db.execute("UPDATE devices SET firmware_version=?,updated=? WHERE unique_id=?", (version, now, unique_id))
        self._log({"action": "firmware_version_recorded", "unique_id": unique_id, "version": version, "status": status})
        return {"id": record_id, "unique_id": unique_id, "version": version, "status": status, "created": now}

    def add_test(self, unique_id, test_name, status, results=None, operator=""):
        if not test_name or len(test_name) > 128:
            raise ManufacturingError("test_name must contain 1 to 128 characters.")
        if status not in {"PASS", "FAIL", "BLOCKED", "NOT_RUN", "WARNING"}:
            raise ManufacturingError("Test status must be PASS, FAIL, BLOCKED, NOT_RUN or WARNING.")
        results = results or {}
        if not isinstance(results, dict) or len(json.dumps(results)) > 65536:
            raise ManufacturingError("results must be an object no larger than 64 KiB.")
        test_id, now = str(uuid.uuid4()), time.time()
        with self._db() as db:
            db.execute("INSERT INTO manufacturing_tests VALUES(?,?,?,?,?,?,?)",
                       (test_id, unique_id, test_name, status, json.dumps(results, sort_keys=True), str(operator)[:128], now))
        self._log({"action": "manufacturing_test_recorded", "unique_id": unique_id, "test": test_name, "status": status})
        return {"id": test_id, "unique_id": unique_id, "test_name": test_name, "status": status, "created": now}
