import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class SafetyContractTests(unittest.TestCase):
    def test_inventory_script_is_read_only(self):
        script = (ROOT / "windows" / "Get-StorageInventory.ps1").read_text()
        forbidden = ["Clear-Disk", "Format-Volume", "Initialize-Disk",
                     "Set-Partition", "Remove-Partition", "Set-Disk",
                     "Optimize-Volume", "Repair-Volume"]
        for command in forbidden:
            self.assertNotIn(command, script)

    def test_trading_isolation_contract_exists(self):
        doc = (ROOT / "docs" / "TRADING_ISOLATION.md").read_text()
        self.assertIn("Do not disable, pause, throttle, or modify live trading", doc)
        self.assertIn("synchronous order-submission", doc)

    def test_raw_disk_safety_is_explicit(self):
        doc = (ROOT / "docs" / "RAW_DEVICE_SAFETY.md").read_text()
        self.assertIn("no raw physical-disk write", doc.lower())
        self.assertIn("stable identity revalidation", doc.lower())

if __name__ == "__main__":
    unittest.main()
