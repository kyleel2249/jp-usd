import shutil
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "windows" / "CapacityManager.ps1"
SHELL = shutil.which("pwsh")

# Fake storage cmdlets so no real disk is ever touched.
MOCKS = """
function Get-Disk { param($Number) [pscustomobject]@{Number=1;UniqueId='ID1';PartitionStyle='GPT';LargestFreeExtent=50GB} }
function Get-Partition { param($DriveLetter) }
function New-Partition { param($DiskNumber,[switch]$UseMaximumSize,$DriveLetter) Write-Host CREATED }
function Format-Volume { param($DriveLetter,$FileSystem,[switch]$Confirm) }
function Get-StoragePool { param($FriendlyName) [pscustomobject]@{IsPrimordial=$false} }
function Get-PhysicalDisk { param($CanPool) [pscustomobject]@{UniqueId='SPARE'} }
function Get-VirtualDisk { param($FriendlyName) [pscustomobject]@{Size=100GB} }
function Add-PhysicalDisk { param($StoragePoolFriendlyName,$PhysicalDisks) Write-Host ADDED }
"""


@unittest.skipUnless(SHELL, "PowerShell 7 is not installed")
class CapacityManagerTests(unittest.TestCase):
    def run_script(self, arguments):
        return subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command",
                               f"{MOCKS}\n& '{SCRIPT}' {arguments}"],
                              capture_output=True, text=True, timeout=120)

    def test_free_space_needs_execute_and_confirmation(self):
        base = "-Action UseFreeSpace -DiskNumber 1 -Letter F"
        self.assertNotIn("CREATED", self.run_script(base).stdout)
        self.assertNotEqual(self.run_script(base + " -Execute").returncode, 0)
        result = self.run_script(base + " -ConfirmDiskId ID1 -Execute")
        self.assertIn("CREATED", result.stdout, result.stderr)

    def test_pool_expansion_guards(self):
        base = "-Action ExpandPool -PoolName P -PhysicalDiskId SPARE"
        for extra in ("-Execute", "-VirtualDiskName V -SizeGB 50 -ConfirmDiskId SPARE -Execute"):
            result = self.run_script(f"{base} {extra}")
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("ADDED", result.stdout)
        result = self.run_script(base + " -ConfirmDiskId SPARE -Execute")
        self.assertIn("ADDED", result.stdout, result.stderr)


if __name__ == "__main__":
    unittest.main()
