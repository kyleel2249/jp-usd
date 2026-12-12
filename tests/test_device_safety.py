import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path

from jpstorage.device_safety import (
    BackupEvidence, DeviceIdentity, SafetyError,
    plan_destructive_operation, validate_firmware_package,
)


class DeviceSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.device = DeviceIdentity(
            unique_id="SCSI\\DISK&VEN_TEST&PROD_MODEL\\SERIAL-001",
            serial="SERIAL-001", manufacturer="Acme", model="Model X",
            firmware_revision="1.2", capacity_bytes=1_000_000_000
        )
        self.manifest = self.root / "backup.json"
        self.manifest.write_text(json.dumps({
            "device_unique_id": self.device.unique_id,
            "verification_status": "verified",
            "files_verified": 12
        }))
        digest = hashlib.sha256(self.manifest.read_bytes()).hexdigest()
        self.backup = BackupEvidence(str(self.manifest), digest, True,
                                     time.time(), self.device.unique_id)

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_is_plan_only(self):
        plan = plan_destructive_operation(self.device, "erase", self.backup,
                                          self.device.unique_id)
        self.assertEqual(plan["mode"], "PLAN_ONLY")
        self.assertFalse(plan["execution_enabled"])

    def test_protected_device_refused(self):
        protected = DeviceIdentity(**{**self.device.__dict__, "is_system": True})
        with self.assertRaises(SafetyError):
            plan_destructive_operation(protected, "format", self.backup,
                                       protected.unique_id)

    def test_wrong_typed_identity_refused(self):
        with self.assertRaises(SafetyError):
            plan_destructive_operation(self.device, "erase", self.backup, "Disk 0")

    def test_backup_tampering_refused(self):
        self.manifest.write_text("{}")
        with self.assertRaises(SafetyError):
            plan_destructive_operation(self.device, "erase", self.backup,
                                       self.device.unique_id)

    def test_firmware_exact_match_and_signature(self):
        package = self.root / "firmware.bin"
        package.write_bytes(b"vendor signed firmware payload")
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        manifest = self.root / "firmware.json"
        manifest.write_text(json.dumps({
            "manufacturer": "Acme", "model": "Model X",
            "from_revision": "1.2", "to_revision": "1.3",
            "package_sha256": digest, "recovery_method": "vendor recovery mode"
        }))
        result = validate_firmware_package(
            target=self.device, package_path=str(package), package_sha256=digest,
            manifest_path=str(manifest), signature_verifier=lambda _: True
        )
        self.assertEqual(result["status"], "VALIDATED_NOT_FLASHED")
        self.assertFalse(result["execution_enabled"])

    def test_firmware_wrong_model_refused(self):
        package = self.root / "firmware.bin"
        package.write_bytes(b"firmware")
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        manifest = self.root / "firmware.json"
        manifest.write_text(json.dumps({
            "manufacturer": "Acme", "model": "Different",
            "from_revision": "1.2", "to_revision": "1.3",
            "package_sha256": digest, "recovery_method": "vendor recovery"
        }))
        with self.assertRaises(SafetyError):
            validate_firmware_package(
                target=self.device, package_path=str(package), package_sha256=digest,
                manifest_path=str(manifest), signature_verifier=lambda _: True
            )

    def test_untrusted_signature_refused(self):
        package = self.root / "firmware.bin"
        package.write_bytes(b"firmware")
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        manifest = self.root / "firmware.json"
        manifest.write_text(json.dumps({
            "manufacturer": "Acme", "model": "Model X",
            "from_revision": "1.2", "to_revision": "1.3",
            "package_sha256": digest, "recovery_method": "vendor recovery"
        }))
        with self.assertRaises(SafetyError):
            validate_firmware_package(
                target=self.device, package_path=str(package), package_sha256=digest,
                manifest_path=str(manifest), signature_verifier=lambda _: False
            )


    def test_audit_chain_appends_linked_entries(self):
        from jpstorage.device_safety import AuditChain
        log = AuditChain(self.root / "audit.jsonl")
        first = log.append({"action": "plan-created"})
        second = log.append({"action": "plan-reviewed"})
        self.assertNotEqual(first, second)
        rows = [json.loads(line) for line in (self.root / "audit.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["previous_hash"], rows[0]["entry_hash"])



if __name__ == "__main__":
    unittest.main()

    def test_audit_chain_appends_linked_entries(self):
        from jpstorage.device_safety import AuditChain
        log = AuditChain(self.root / "audit.jsonl")
        first = log.append({"action": "plan-created"})
        second = log.append({"action": "plan-reviewed"})
        self.assertNotEqual(first, second)
        rows = [json.loads(line) for line in (self.root / "audit.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["previous_hash"], rows[0]["entry_hash"])
