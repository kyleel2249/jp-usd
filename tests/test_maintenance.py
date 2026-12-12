import hashlib, tempfile, time, unittest
from pathlib import Path
from jpstorage.engine import StorageEngine
from jpstorage.maintenance import restore, repair, delete
from jpstorage.device_safety import BackupEvidence, DeviceIdentity, SafetyError, verify_backup_evidence

class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.engine=StorageEngine(self.root/"meta")
        for name in ("a","b"): self.engine.add_member(self.root/name)
        self.source=self.root/"in.bin"; self.source.write_bytes(b"data"*100)
        self.oid=self.engine.put("in.bin",self.source,2)["id"]
    def tearDown(self): self.tmp.cleanup()
    def test_repair_then_restore(self):
        (self.root/"a"/".jp-usd"/"objects"/self.oid).write_bytes(b"bad")
        self.assertEqual(repair(self.engine,self.oid)["state"],"COMMITTED")
        self.assertTrue(self.engine.verify(self.oid)["healthy"])
        out=self.root/"out.bin"; restore(self.engine,self.oid,out)
        self.assertEqual(out.read_bytes(),self.source.read_bytes())
        with self.assertRaises(FileExistsError): restore(self.engine,self.oid,out)
    def test_delete_frees_name(self):
        self.assertEqual(delete(self.engine,self.oid)["leftover_files"],[])
        self.engine.put("in.bin",self.source)
    def test_nan_backup_timestamp_is_rejected(self):
        manifest=self.root/"m.json"; manifest.write_text('{"device_unique_id":"d","verification_status":"verified"}')
        digest=hashlib.sha256(manifest.read_bytes()).hexdigest()
        target=DeviceIdentity("d","s","v","m","1",1)
        verify_backup_evidence(BackupEvidence(str(manifest),digest,True,time.time(),"d"),target)
        with self.assertRaises(SafetyError):
            verify_backup_evidence(BackupEvidence(str(manifest),digest,True,float("nan"),"d"),target)

if __name__=="__main__": unittest.main()
