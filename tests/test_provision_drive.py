import shutil
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "windows" / "Provision-Drive.ps1"
SHELL = shutil.which("pwsh")

MOCKS = r"""
function Get-Disk {
    param([int]$Number)
    $d = [pscustomobject]@{ Number=2; UniqueId='JPUSD-DISK-02'; SerialNumber='SERIAL-02';
        FriendlyName='JPUSD Test Drive'; Size=64GB; PartitionStyle='RAW';
        IsBoot=$false; IsSystem=$false; IsOffline=$false; IsReadOnly=$false }
    if ($PSBoundParameters.ContainsKey('Number') -and $Number -ne 2) { throw 'unexpected disk number' }
    return $d
}
function Get-Partition {
    param([int]$DiskNumber,[string]$DriveLetter)
    return @()
}
function Initialize-Disk { throw 'MUTATION MUST NOT RUN IN TEST PREFLIGHT' }
function New-Partition { throw 'MUTATION MUST NOT RUN IN TEST PREFLIGHT' }
function Format-Volume { throw 'MUTATION MUST NOT RUN IN TEST PREFLIGHT' }
"""

@unittest.skipUnless(SHELL, "PowerShell 7 is not installed")
class ProvisionDriveTests(unittest.TestCase):
    def run_script(self, args):
        command = f"{MOCKS}\n& '{SCRIPT}' {args}"
        return subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-Command", command],
                              capture_output=True, text=True, timeout=60)

    def test_preflight_is_dry_run_and_reports_plan(self):
        result = self.run_script("-DiskNumber 2 -Letter E")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"executed":false', result.stdout)
        self.assertIn('"fileSystem":"NTFS"', result.stdout)
        self.assertNotIn("MUTATION", result.stdout)

    def test_execute_requires_all_three_confirmations(self):
        args = "-DiskNumber 2 -Letter E -Execute"
        result = self.run_script(args)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ConfirmDiskId", result.stderr)
        result = self.run_script(args + " -ConfirmDiskId JPUSD-DISK-02")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ConfirmSerial", result.stderr)
        result = self.run_script(args + " -ConfirmDiskId JPUSD-DISK-02 -ConfirmSerial SERIAL-02")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Confirmation phrase", result.stderr)

    def test_wrong_confirmation_phrase_is_refused(self):
        result = self.run_script(
            "-DiskNumber 2 -Letter E -Execute -ConfirmDiskId JPUSD-DISK-02 "
            "-ConfirmSerial SERIAL-02 -ConfirmationPhrase 'PROVISION wrong'")
        self.assertNotEqual(result.returncode, 0)

    def test_rejects_invalid_drive_letter_and_size(self):
        self.assertNotEqual(self.run_script("-DiskNumber 2 -Letter EE").returncode, 0)
        self.assertNotEqual(self.run_script("-DiskNumber 2 -Letter E -PartitionSizeGB -1").returncode, 0)

if __name__ == "__main__":
    unittest.main()
