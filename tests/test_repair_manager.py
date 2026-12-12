import shutil
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "windows" / "RepairManager.ps1"
SHELL = shutil.which("pwsh")

# Disk 1 is failing. Fake cmdlets so no real disk is ever touched.
MOCKS = """
function Get-Disk { param($Number) [pscustomobject]@{HealthStatus='Healthy'} }
function Get-PhysicalDisk { [pscustomobject]@{DeviceId='1';HealthStatus='Warning'} }
function Get-Partition { param($DriveLetter) [pscustomobject]@{DiskNumber=1} }
function Repair-Volume { param($DriveLetter,[switch]$Scan,[switch]$SpotFix,[switch]$OfflineScanAndFix) Write-Host REPAIRED; 'NoErrorsFound' }
"""


@unittest.skipUnless(SHELL, "PowerShell 7 is not installed")
class RepairManagerTests(unittest.TestCase):
    def run_script(self, arguments):
        return subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command",
                               f"{MOCKS}\n& '{SCRIPT}' {arguments}"],
                              capture_output=True, text=True, timeout=120)

    def test_failing_disk_is_not_written_without_backup(self):
        result = self.run_script("-Action Fix -Letter D -Execute")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("REPAIRED", result.stdout)

    def test_fix_runs_after_backup_is_declared(self):
        result = self.run_script("-Action Fix -Letter D -DataBackedUp -Execute")
        self.assertIn("REPAIRED", result.stdout, result.stderr)

    def test_rescue_refuses_same_physical_disk(self):
        result = self.run_script("-Action Rescue -Letter D -Destination 'E:\\Rescue' -Execute")
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
