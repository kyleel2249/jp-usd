import tempfile
import unittest
from pathlib import Path

from jpstorage.vendor_flash import (
    VendorFlashError,
    inspect_alcor_package,
    inspect_chipsbank_package,
    load_catalog,
    resolve_alcor_module,
    write_catalog,
)


class VendorFlashTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        controller = self.root / "UfdApi" / "UfdApi_X3" / "CTL" / "28"
        for folder in ("BIN", "DGD_BIN", "SCAN_BIN"):
            (controller / folder).mkdir(parents=True)
        (self.root / "AlcorMP.ini").write_text(
            "[MAIN]\nVer=20.09.04.00\nCusInfo=xT23 xT24\n", encoding="utf-8"
        )
        (controller / "ModuleList.ini").write_text(
            "[MODULE_MAPPING]\nFlash_A.bin = Flash_A.bin\nFlash_Missing.bin = nope.bin\n",
            encoding="utf-8",
        )
        (controller / "FlashList.ini").write_text(
            "[MODULE_FETURE]\nFlash_A.bin = 1,2,3,0004\n", encoding="utf-8"
        )
        (controller / "BIN" / "Flash_A.bin").write_bytes(b"alcor firmware module test")

    def tearDown(self):
        self.temp.cleanup()

    def test_catalog_import_and_exact_resolution(self):
        catalog = inspect_alcor_package(self.root)
        self.assertEqual(catalog["manufacturer"], "Alcor")
        self.assertEqual(catalog["version"], "20.09.04.00")
        self.assertEqual(len(catalog["module_mappings"]), 2)
        resolved = resolve_alcor_module(catalog, self.root, "flash_a.BIN")
        self.assertEqual(resolved["manufacturer"], "Alcor")
        self.assertEqual(resolved["target_module"], "Flash_A.bin")

    def test_missing_module_is_not_fallback_selected(self):
        catalog = inspect_alcor_package(self.root)
        with self.assertRaises(VendorFlashError):
            resolve_alcor_module(catalog, self.root, "Flash_Missing.bin")

    def test_vendor_boundary_is_enforced(self):
        catalog = inspect_alcor_package(self.root)
        catalog["manufacturer"] = "ChipsBank"
        with self.assertRaises(VendorFlashError):
            resolve_alcor_module(catalog, self.root, "Flash_A.bin")

    def test_integrity_mismatch_is_rejected(self):
        catalog = inspect_alcor_package(self.root)
        (self.root / "UfdApi/UfdApi_X3/CTL/28/BIN/Flash_A.bin").write_bytes(b"changed")
        with self.assertRaises(VendorFlashError):
            resolve_alcor_module(catalog, self.root, "Flash_A.bin")


    def test_chipsbank_exe_only_is_reported_incomplete(self):
        package = self.root / "chipsbank"
        package.mkdir()
        (package / "UmpToolV6A.exe").write_bytes(b"test executable")
        catalog = inspect_chipsbank_package(package)
        self.assertEqual(catalog["manufacturer"], "ChipsBank")
        self.assertFalse(catalog["source_package_complete"])
        self.assertFalse(catalog["coverage"]["companion_libraries_present"])
        self.assertEqual(len(catalog["assets"]), 1)

    def test_catalog_round_trip(self):
        catalog = inspect_alcor_package(self.root)
        destination = write_catalog(catalog, self.root / "catalog.json")
        self.assertEqual(load_catalog(destination)["version"], "20.09.04.00")


if __name__ == "__main__":
    unittest.main()
