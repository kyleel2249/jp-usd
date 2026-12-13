import hashlib
import tempfile
import unittest
from pathlib import Path

from jpstorage.device_safety import AuditChain
from jpstorage.firmware import (FirmwareCatalog, FirmwareError, FirmwareManager, confirmation_phrase,
                                plan_update)
from jpstorage.topology import StorageTopologyCatalog

GIB = 1 << 30


def inventory(boot=False, bus="NVMe"):
    return {
        "disks": [{
            "number": 4, "uniqueId": "stable-disk-4", "serialNumber": "serial-4",
            "friendlyName": "Mixed NVMe", "busType": bus, "partitionStyle": "GPT",
            "sizeBytes": 4 * GIB, "logicalSectorSize": 512, "physicalSectorSize": 4096,
            "isBoot": boot, "isSystem": boot, "isReadOnly": False, "isOffline": False,
            "isRemovable": False, "operationalStatus": ["Online"]}],
        "partitions": [],
        "physicalDisks": [{"serialNumber": "serial-4", "manufacturer": "Vendor", "model": "Mixed NVMe",
                           "firmwareVersion": "1.0", "mediaType": "SSD", "healthStatus": "Healthy"}]}


class Runner:
    def __init__(self, code=0, out="ok", err=""):
        self.calls, self.code, self.out, self.err = [], code, out, err

    def __call__(self, command, env, timeout):
        self.calls.append((command, env, timeout))
        return self.code, self.out, self.err


class FirmwareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.topology = StorageTopologyCatalog(self.root / "topology")
        self.topology.import_inventory(inventory())
        self.image = self.root / "fw.bin"
        self.image.write_bytes(b"\x01firmware" * 512)
        self.sha = hashlib.sha256(self.image.read_bytes()).hexdigest()
        self.catalog = FirmwareCatalog(self.root / "firmware-catalog.json")
        self.runner = Runner()

    def tearDown(self):
        self.temp.cleanup()

    def manager(self, enabled=True):
        audit = AuditChain(self.root / "audit.jsonl")
        return FirmwareManager(self.topology, self.catalog, audit, enabled=enabled,
                               runner=self.runner, require_windows=False)

    def record(self):
        return self.manager()._record("stable-disk-4")

    def test_plan_allows_clean_drive(self):
        plan = plan_update(self.record(), self.image, self.sha)
        self.assertTrue(plan["allowed"], plan["blockers"])
        self.assertEqual(plan["image"]["sha256"], self.sha)

    def test_plan_blocks_bad_hash_missing_hash_and_relative_path(self):
        self.assertFalse(plan_update(self.record(), self.image, "0" * 64)["allowed"])
        self.assertFalse(plan_update(self.record(), self.image, None)["allowed"])
        self.assertFalse(plan_update(self.record(), "fw.bin", self.sha)["allowed"])
        self.assertFalse(plan_update(self.record(), self.root / "missing.bin", self.sha)["allowed"])

    def test_plan_blocks_boot_pool_and_unsupported_bus(self):
        record = self.record()
        self.assertFalse(plan_update({**record, "is_boot": 1}, self.image, self.sha)["allowed"])
        self.assertFalse(plan_update({**record, "pool_id": "p"}, self.image, self.sha)["allowed"])
        self.assertFalse(plan_update({**record, "bus_type": "USB"}, self.image, self.sha)["allowed"])
        self.assertFalse(plan_update({**record, "health": "Warning"}, self.image, self.sha)["allowed"])

    def test_dry_run_never_runs_anything(self):
        result = self.manager(enabled=False).apply("stable-disk-4", str(self.image), self.sha)
        self.assertTrue(result["dry_run"])
        self.assertEqual(self.runner.calls, [])

    def test_execute_requires_enable_flag_and_confirmation(self):
        with self.assertRaises(FirmwareError) as caught:
            self.manager(enabled=False).apply("stable-disk-4", str(self.image), self.sha,
                                              confirmation=confirmation_phrase("stable-disk-4"), execute=True)
        self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(FirmwareError) as caught:
            self.manager().apply("stable-disk-4", str(self.image), self.sha, confirmation="yes", execute=True)
        self.assertEqual(caught.exception.status, 400)
        self.assertEqual(self.runner.calls, [])

    def test_execute_runs_once_with_parameters_in_environment(self):
        result = self.manager().apply("stable-disk-4", str(self.image), self.sha, slot=2,
                                      confirmation=confirmation_phrase("stable-disk-4"), execute=True)
        self.assertTrue(result["submitted"])
        command, env, _ = self.runner.calls[0]
        self.assertEqual(env["JPUSD_SERIAL"], "serial-4")
        self.assertEqual(env["JPUSD_SLOT"], "2")
        self.assertEqual(env["JPUSD_IMAGE"], str(self.image))
        self.assertNotIn(str(self.image), command[-1])  # values are never interpolated into the script
        self.assertTrue(self.manager().audit.verify()["valid"])

    def test_failed_flash_is_reported(self):
        self.runner = Runner(code=1, err="boom")
        with self.assertRaises(FirmwareError) as caught:
            self.manager().apply("stable-disk-4", str(self.image), self.sha,
                                 confirmation=confirmation_phrase("stable-disk-4"), execute=True)
        self.assertEqual(caught.exception.status, 502)

    def test_blocked_drive_cannot_execute(self):
        pool = self.topology.create_pool("P")
        self.topology.assign_to_pool("stable-disk-4", pool["pool_id"], confirmation="stable-disk-4")
        with self.assertRaises(FirmwareError):
            self.manager().apply("stable-disk-4", str(self.image), self.sha,
                                 confirmation=confirmation_phrase("stable-disk-4"), execute=True)
        self.assertEqual(self.runner.calls, [])

    def test_invalid_slot_and_unknown_drive(self):
        with self.assertRaises(FirmwareError):
            self.manager().apply("stable-disk-4", str(self.image), self.sha, slot=0)
        with self.assertRaises(FirmwareError) as caught:
            self.manager().advisory("nope")
        self.assertEqual(caught.exception.status, 404)

    def test_catalog_advisory_statuses(self):
        self.assertEqual(self.manager().advisory("stable-disk-4")["status"], "no_catalog")
        self.catalog.path.write_text('{"entries":[{"manufacturer":"Vendor","model":"Mixed NVMe",'
                                     '"target_version":"2.0","image_sha256":"%s"}]}' % self.sha)
        advisory = self.manager().advisory("stable-disk-4")
        self.assertEqual(advisory["status"], "update_available")
        self.assertEqual(advisory["target_version"], "2.0")
        # The catalog hash is used when the operator does not supply one.
        self.assertTrue(self.manager().apply("stable-disk-4", str(self.image))["plan"]["allowed"])
        self.catalog.path.write_text("{not json")
        self.assertEqual(self.manager().advisory("stable-disk-4")["status"], "catalog_invalid")

    def test_inspect_parses_json(self):
        self.runner = Runner(out='{"SlotCount":2}')
        result = self.manager().inspect("stable-disk-4")
        self.assertEqual(result["firmware_information"]["SlotCount"], 2)


if __name__ == "__main__":
    unittest.main()
