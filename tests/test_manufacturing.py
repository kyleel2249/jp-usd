import tempfile
import unittest
from pathlib import Path
from jpstorage.manufacturing import CONTROLLER_NAMES, ManufacturingRegistry, identify_controller
from jpstorage.topology import StorageTopologyCatalog

INVENTORY = {"disks":[{"number":0,"uniqueId":"uid-1","serialNumber":"serial-1","friendlyName":"Test SSD",
    "busType":"NVMe","sizeBytes":1024**3,"logicalSectorSize":512,"physicalSectorSize":4096,
    "controller_model":"Phison PS5018-E18"}],
    "physicalDisks":[{"serialNumber":"serial-1","manufacturer":"Example","model":"SSD-X","firmwareVersion":"1.0","healthStatus":"Healthy"}]}

class ManufacturingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.top=StorageTopologyCatalog(Path(self.tmp.name)/"top")
        self.top.import_inventory(INVENTORY)
        self.reg=ManufacturingRegistry(Path(self.tmp.name)/"meta",self.top)
        self.reg.sync_inventory(INVENTORY)
    def tearDown(self): self.tmp.cleanup()
    def test_catalog_contains_supplied_models(self):
        self.assertGreaterEqual(len(CONTROLLER_NAMES),200)
        self.assertIn("Intel ICH10",CONTROLLER_NAMES)
        self.assertIn("Tigo/YeeStor YS9082HC",CONTROLLER_NAMES)
    def test_exact_controller_evidence_identifies(self):
        result=identify_controller({"controller_model":"Phison PS5018-E18"})
        self.assertEqual(result["status"],"IDENTIFIED")
        self.assertEqual(result["controller"],"Phison PS5018-E18")
    def test_brand_alone_does_not_claim_controller(self):
        self.assertEqual(identify_controller({"manufacturer":"SanDisk","model":"Extreme SSD"})["status"],"UNIDENTIFIED")
    def test_inventory_creates_device_profiles_and_initial_history(self):
        d=self.reg.device("uid-1")
        self.assertEqual(d["controller"]["controller"],"Phison PS5018-E18")
        self.assertEqual(d["firmware_profile"]["flash_enabled"],False)
        self.assertEqual(d["provisioning_profile"]["mode"],"DRY_RUN")
        self.assertEqual(len(d["firmware_history"]),1)
    def test_stable_id_serial_collision_is_not_merged(self):
        replacement = {**INVENTORY, "disks":[{**INVENTORY["disks"][0], "serialNumber":"replacement-serial"}]}
        with self.assertRaises(ValueError):
            self.reg.sync_inventory(replacement)
        self.assertEqual(self.reg.device("uid-1")["serial"], "serial-1")

    def test_profile_revision_and_conflict(self):
        d=self.reg.device("uid-1")
        r=self.reg.update_profile("uid-1","firmware",{"controller":"Phison PS5018-E18"},d["firmware_profile"]["revision"])
        self.assertEqual(r["revision"],2)
        with self.assertRaises(ValueError):
            self.reg.update_profile("uid-1","firmware",{},1)
    def test_inventory_version_change_appends_observed_history(self):
        changed = {**INVENTORY, "physicalDisks":[{**INVENTORY["physicalDisks"][0], "firmwareVersion":"1.1"}]}
        self.top.import_inventory(changed)
        self.reg.sync_inventory(changed)
        history = self.reg.device("uid-1")["firmware_history"]
        self.assertEqual(len(history), 2)
        self.assertEqual(history[-1]["version"], "1.1")
        self.assertEqual(history[-1]["status"], "OBSERVED")

    def test_history_and_test_records(self):
        self.reg.add_firmware_version("uid-1","2.0",status="BUILT")
        self.reg.add_test("uid-1","capacity","PASS",{"reported_bytes":1024})
        d=self.reg.device("uid-1")
        self.assertEqual(len(d["firmware_history"]),2)
        self.assertEqual(d["manufacturing_tests"][0]["status"],"PASS")

if __name__=="__main__": unittest.main()
