import base64
import shutil
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "windows" / "LocalDrive.ps1"
SHELL = shutil.which("pwsh")

TASK = base64.b64encode("Where-Object { $_.UniqueId -eq 'VOL1' -and $_.DriveLetter }".encode("utf-16-le")).decode()

# Fake cmdlets so no real disk or task is ever touched.
MOCKS = f"""
function Get-Volume {{ param($DriveLetter) [pscustomobject]@{{DriveLetter='Q';UniqueId='VOL1';DriveType='Removable';
  FileSystem=$(if ($DriveLetter -eq 'X') {{'exFAT'}} else {{'NTFS'}});Size=100GB;SizeRemaining=50GB}} }}
function Get-Partition {{ param($DriveLetter) }}
function Get-ScheduledTask {{ param($TaskName) if ($TaskName -eq 'JPUSD-Local-local-Q') {{
  [pscustomobject]@{{Actions=@([pscustomobject]@{{Arguments='-EncodedCommand {TASK}'}})}} }} }}
function Disable-ScheduledTask {{ param($TaskName) Write-Host DISABLED }}
function Dismount-DiskImage {{ param($ImagePath) Write-Host "DISMOUNTED $ImagePath" }}
"""


@unittest.skipUnless(SHELL, "PowerShell 7 is not installed")
class LocalDriveTests(unittest.TestCase):
    def run_script(self, arguments):
        return subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command",
                               f"{MOCKS}\n& '{SCRIPT}' {arguments}"],
                              capture_output=True, text=True, timeout=120)

    def test_make_local_is_dry_run_and_sizes_to_free_space(self):
        result = self.run_script("-Action MakeLocal -SourceLetter R -Letter J")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("create 49 GB", result.stdout)
        self.assertIn('"executed":false', result.stdout)

    def test_unsafe_requests_are_refused(self):
        for arguments in ("-Action MakeLocal -SourceLetter X -Letter J",
                          "-Action MakeLocal -SourceLetter R -Letter J -SizeGB 60",
                          "-Action Detach"):
            with self.subTest(arguments=arguments):
                self.assertNotEqual(self.run_script(arguments).returncode, 0)

    def test_detach_disables_reattach_before_dismounting(self):
        out = self.run_script("-Action Detach -Name local-Q -Execute").stdout
        self.assertLess(out.index("DISABLED"), out.index("DISMOUNTED"))


if __name__ == "__main__":
    unittest.main()
