import tempfile
import unittest
from pathlib import Path

from jpstorage.topology import StorageTopologyCatalog, TopologyError


GIB = 1 << 30


def disk(number, **extra):
    value = {
        "number": number, "uniqueId": f"disk-id-{number}", "serialNumber": f"serial-{number}",
        "friendlyName": f"Drive {number}", "busType": "NVMe", "partitionStyle": "GPT",
        "sizeBytes": 4 * GIB, "logicalSectorSize": 512, "physicalSectorSize": 4096,
        "isBoot": False, "isSystem": False, "isReadOnly": False, "isOffline": False,
        "operationalStatus": ["Online"], "isRemovable": False
    }
    value.update(extra)
    return value


def inventory(*disks):
    return {
        "disks": list(disks), "partitions": [],
        "physicalDisks": [
            {"serialNumber": d["serialNumber"], "manufacturer": "Vendor",
             "model": d["friendlyName"], "firmwareVersion": "1.0",
             "mediaType": "SSD", "healthStatus": "Healthy"} for d in disks
        ]
    }


class StorageTopologyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.catalog = StorageTopologyCatalog(Path(self.temp.name) / "catalog")

    def tearDown(self):
        self.temp.cleanup()

    def test_inventory_import_keeps_drives_independent_by_default(self):
        result = self.catalog.import_inventory(inventory(disk(0), disk(1, busType="SATA")))
        self.assertEqual(result["mode"], "READ_ONLY_INVENTORY")
        self.assertEqual(result["physical_mutations"], 0)
        drives = self.catalog.drives()
        self.assertEqual(len(drives), 2)
        self.assertTrue(all(d["topology_mode"] == "INDEPENDENT_UNCLASSIFIED" for d in drives))

    def test_create_shared_pool_and_assign_mixed_bus_drives_as_pending_only(self):
        self.catalog.import_inventory(inventory(disk(0), disk(1, busType="SATA")))
        pool = self.catalog.create_pool("Mixed storage", layout="span")
        first = self.catalog.assign_to_pool("disk-id-0", pool["pool_id"],
                                            confirmation="disk-id-0")
        second = self.catalog.assign_to_pool("disk-id-1", pool["pool_id"],
                                             confirmation="disk-id-1")
        self.assertEqual(first["state"], "POOL_MEMBER_PENDING_BACKEND")
        self.assertEqual(second["state"], "POOL_MEMBER_PENDING_BACKEND")
        summary = self.catalog.pools()[0]
        self.assertEqual(summary["member_count"], 2)
        self.assertEqual(summary["active_capacity_bytes"], 0)
        self.assertGreater(summary["planned_unallocated_bytes"], 0)

    def test_boot_system_and_unhealthy_disks_cannot_join_pool(self):
        self.catalog.import_inventory(inventory(
            disk(0, isBoot=True), disk(1, isSystem=True),
            disk(2, operationalStatus=["Lost Communication"])
        ))
        pool = self.catalog.create_pool("Safe pool")
        for identity in ("disk-id-0", "disk-id-1", "disk-id-2"):
            with self.assertRaises(TopologyError):
                self.catalog.assign_to_pool(identity, pool["pool_id"], confirmation=identity)

    def test_redundant_pool_rejects_removable_or_unknown_media(self):
        self.catalog.import_inventory(inventory(disk(0, isRemovable=True)))
        pool = self.catalog.create_pool("Redundant", layout="mirror")
        with self.assertRaises(TopologyError):
            self.catalog.assign_to_pool("disk-id-0", pool["pool_id"], confirmation="disk-id-0")

    def test_pool_rejects_inconsistent_sector_geometry_and_unknown_health(self):
        self.catalog.import_inventory(inventory(
            disk(0, physicalSectorSize=512, logicalSectorSize=4096),
            disk(1)
        ))
        pool = self.catalog.create_pool("Geometry")
        with self.assertRaises(TopologyError):
            self.catalog.assign_to_pool("disk-id-0", pool["pool_id"], confirmation="disk-id-0")
        unknown = inventory(disk(2))
        unknown["physicalDisks"][0]["healthStatus"] = "Unknown"
        self.catalog.import_inventory(unknown)
        with self.assertRaises(TopologyError):
            self.catalog.assign_to_pool("disk-id-2", pool["pool_id"], confirmation="disk-id-2")

    def test_typed_identity_confirmation_is_mandatory(self):
        self.catalog.import_inventory(inventory(disk(0)))
        pool = self.catalog.create_pool("Pool")
        with self.assertRaises(TopologyError):
            self.catalog.assign_to_pool("disk-id-0", pool["pool_id"], confirmation="wrong")

    def test_fixed_classification_requires_known_nonremovable_device(self):
        self.catalog.import_inventory(inventory(disk(0), disk(1, isRemovable=True),
                                                disk(2, isRemovable=None)))
        self.assertEqual(self.catalog.keep_independent("disk-id-0", confirmation="disk-id-0",
                                                       fixed=True)["topology_mode"], "INDEPENDENT_FIXED")
        for identity in ("disk-id-1", "disk-id-2"):
            with self.assertRaises(TopologyError):
                self.catalog.keep_independent(identity, confirmation=identity, fixed=True)

    def test_layout_change_marks_pool_assignment_stale(self):
        self.catalog.import_inventory(inventory(disk(0)))
        pool = self.catalog.create_pool("Pool")
        self.catalog.assign_to_pool("disk-id-0", pool["pool_id"], confirmation="disk-id-0")
        changed = disk(0, sizeBytes=5 * GIB)
        self.catalog.import_inventory(inventory(changed))
        self.assertEqual(self.catalog.drives()[0]["eligibility_state"], "STALE_LAYOUT")
        self.assertEqual(self.catalog.drives()[0]["topology_mode"], "POOL_MEMBER_PENDING_BACKEND")
        self.catalog.import_inventory(inventory(changed))
        self.assertEqual(self.catalog.drives()[0]["eligibility_state"], "STALE_LAYOUT")

    def test_pool_cannot_be_removed_while_drives_are_assigned(self):
        self.catalog.import_inventory(inventory(disk(0)))
        pool = self.catalog.create_pool("Pool")
        self.catalog.assign_to_pool("disk-id-0", pool["pool_id"], confirmation="disk-id-0")
        with self.assertRaises(TopologyError):
            self.catalog.remove_pool(pool["pool_id"])


if __name__ == "__main__":
    unittest.main()
