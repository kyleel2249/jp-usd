import hashlib,tempfile,unittest
from pathlib import Path
from jpstorage.device_guard import *
class GuardTests(unittest.TestCase):
 def setUp(self):
  self.d=DiskSnapshot("uid-1","serial-1","Model X","Vendor",100000,False,False,("VOL-A",),"NVMe")
  self.b=BackupAttestation("uid-1","file:///backup","a"*64,True,"2026-12-12T00:00:00Z",True)
 def test_plan_only(self):
  p=plan_disk_operation(target=self.d,current_inventory=[self.d],operation=DiskOperation.ERASE,backup=self.b)
  self.assertEqual(p.status,"PLAN_ONLY_NOT_EXECUTABLE")
 def test_boot_excluded(self):
  d=DiskSnapshot("u","s","m","v",1,True,True)
  b=BackupAttestation("u","file:///b","a"*64,True,"now",True)
  with self.assertRaises(GuardError): plan_disk_operation(target=d,current_inventory=[d],operation=DiskOperation.ERASE,backup=b)
 def test_protected_volume_excluded(self):
  with self.assertRaises(GuardError): plan_disk_operation(target=self.d,current_inventory=[self.d],operation=DiskOperation.FORMAT,backup=self.b,protected_volume_ids={"VOL-A"})
 def test_identity_rechecked(self):
  other=DiskSnapshot("uid-1","changed","Model X","Vendor",100000,False,False,("VOL-A",),"NVMe")
  with self.assertRaises(GuardError): plan_disk_operation(target=self.d,current_inventory=[other],operation=DiskOperation.ERASE,backup=self.b)
 def test_backup_restore_test_required(self):
  b=BackupAttestation("uid-1","file:///backup","a"*64,True,"now",False)
  with self.assertRaises(GuardError): plan_disk_operation(target=self.d,current_inventory=[self.d],operation=DiskOperation.ERASE,backup=b)
 def test_firmware_exact_model_and_digest(self):
  with tempfile.TemporaryDirectory() as td:
   p=Path(td)/"fw.bin"; p.write_bytes(b"firmware")
   m={"manufacturer":"Vendor","model":"Model X","hardware_revision":"A1","current_firmware":"1.0","target_firmware":"1.1","package_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"vendor_signature":"catalog"}
   r=verify_firmware_manifest(manufacturer="Vendor",model="Model X",hardware_revision="A1",current_firmware="1.0",manifest=m,package_path=p,signature_validator=lambda *_:True)
   self.assertEqual(r["status"],"VALIDATED_ONLY_NOT_FLASHED")
   with self.assertRaises(GuardError): verify_firmware_manifest(manufacturer="Other",model="Model X",hardware_revision="A1",current_firmware="1.0",manifest=m,package_path=p,signature_validator=lambda *_:True)
 def test_audit_chain(self):
  with tempfile.TemporaryDirectory() as td:
   a=AuditChain(Path(td)/"audit.jsonl"); x=a.append({"action":"plan"}); y=a.append({"action":"review"})
   self.assertNotEqual(x,y); self.assertEqual(len((Path(td)/"audit.jsonl").read_text().splitlines()),2)
if __name__=="__main__": unittest.main()
