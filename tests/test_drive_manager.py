import shutil
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "windows" / "DriveManager.ps1"
SHELL = shutil.which("pwsh")

# Fake storage cmdlets so no real disk is ever touched.
MOCKS = """
function Get-Partition { param($DriveLetter,$DiskNumber) [pscustomobject]@{DiskNumber=1;Size=10GB} }
function Get-PartitionSupportedSize { param($DriveLetter) [pscustomobject]@{SizeMin=5GB;SizeMax=20GB} }
function Get-Disk { param($Number) [pscustomobject]@{Number=1;UniqueId='ID1';IsBoot=$false;IsSystem=($Number -eq 0);PartitionStyle='RAW'} }
function Resize-Partition { param($DriveLetter,$Size) Write-Host "RESIZED $Size" }
function Initialize-Disk { throw 'must not run' }
"""


@unittest.skipUnless(SHELL, "PowerShell 7 is not installed")
class DriveManagerTests(unittest.TestCase):
    def run_script(self, arguments):
        command = f"{MOCKS}\n& '{SCRIPT}' {arguments}"
        return subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command", command],
                              capture_output=True, text=True, timeout=120)

    def test_resize_is_dry_run_by_default(self):
        result = self.run_script("-Action Resize -Letter D")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"executed":false', result.stdout)
        self.assertNotIn("RESIZED", result.stdout)

    def test_resize_executes_to_maximum(self):
        result = self.run_script("-Action Resize -Letter D -Execute")
        self.assertIn(f"RESIZED {20 * 2**30}", result.stdout, result.stderr)

    def test_unsafe_requests_are_refused(self):
        for arguments in ("-Action Resize -Letter D -SizeGB 6 -Execute",
                          "-Action Resize -Letter D -SizeGB 500 -Execute",
                          "-Action Initialize -DiskNumber 0 -Letter E -Execute",
                          "-Action Initialize -DiskNumber 1 -Letter E -ConfirmDiskId wrong -Execute",
                          "-Action Persist -Path relative.vhdx"):
            with self.subTest(arguments=arguments):
                self.assertNotEqual(self.run_script(arguments).returncode, 0)


if __name__ == "__main__":
    unittest.main()
