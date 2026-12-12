import tempfile,unittest,sqlite3
from pathlib import Path
from jpstorage.engine import StorageEngine,InsufficientCapacity,StorageError
class EngineTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name); self.e=StorageEngine(self.root/"meta")
  self.a=self.root/"a"; self.b=self.root/"b"; self.e.add_member(self.a); self.e.add_member(self.b)
  self.src=self.root/"input.bin"; self.src.write_bytes(b"durable-data"*1000)
 def tearDown(self): self.tmp.cleanup()
 def test_mirror_commit(self):
  o=self.e.put("payload",self.src,2); self.assertEqual(o["state"],"COMMITTED"); self.assertTrue(self.e.verify(o["id"])["healthy"])
 def test_capacity_guard(self):
  with self.assertRaises(InsufficientCapacity): self.e.put("payload",self.src,3)
 def test_duplicate_rejected(self):
  self.e.put("payload",self.src)
  with self.assertRaises(StorageError): self.e.put("payload",self.src)
 def test_corruption_detected(self):
  o=self.e.put("payload",self.src); db=sqlite3.connect(self.e.db_path)
  rel=db.execute("select relpath from replicas where object_id=?",(o["id"],)).fetchone()[0]; db.close()
  (self.a/rel).write_bytes(b"tampered"); self.assertFalse(self.e.verify(o["id"])["healthy"])
 def test_status(self): self.assertEqual(self.e.status()["member_count"],2)
if __name__=="__main__": unittest.main()
