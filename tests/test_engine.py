import tempfile,unittest,sqlite3
from pathlib import Path
from jpstorage.engine import StorageEngine,InsufficientCapacity,StorageError
from jpstorage.device_safety import SafetyError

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
 def test_status(self):
  self.assertEqual(self.e.status()["member_count"],2)
  self.assertTrue(self.e.status()["audit"]["valid"])
 def test_recovery_reconstructs_replica_metadata_after_rename(self):
  o=self.e.put("recoverable",self.src,2)
  db=sqlite3.connect(self.e.db_path)
  try:
   db.execute("DELETE FROM replicas WHERE object_id=? AND member_id=(SELECT id FROM members WHERE path=?)",(o["id"],str(self.b.resolve())))
   db.execute("UPDATE objects SET state='PREPARING' WHERE id=?",(o["id"],))
   db.commit()
  finally:
   db.close()
  result=self.e.recover()
  self.assertEqual(result["reconciled"],1)
  recovered=next(x for x in self.e.list_objects() if x["id"]==o["id"])
  self.assertEqual(recovered["state"],"COMMITTED")
  self.assertTrue(self.e.verify(o["id"])["healthy"])
 def test_recovery_keeps_object_degraded_below_replica_requirement(self):
  o=self.e.put("degraded",self.src,2)
  db=sqlite3.connect(self.e.db_path)
  try:
   rel=db.execute("SELECT relpath FROM replicas WHERE object_id=? AND member_id=(SELECT id FROM members WHERE path=?)",(o["id"],str(self.b.resolve()))).fetchone()[0]
   db.execute("DELETE FROM replicas WHERE object_id=? AND member_id=(SELECT id FROM members WHERE path=?)",(o["id"],str(self.b.resolve())))
   db.execute("UPDATE objects SET state='PREPARING' WHERE id=?",(o["id"],))
   db.commit()
  finally:
   db.close()
  (self.b/rel).unlink()
  self.e.recover()
  recovered=next(x for x in self.e.list_objects() if x["id"]==o["id"])
  self.assertEqual(recovered["state"],"DEGRADED")
 def test_audit_chain_tampering_fails_closed(self):
  self.e.audit.append({"action":"test"})
  path=self.root/"meta"/"audit.jsonl"
  path.write_text(path.read_text().replace('"test"','"tampered"'))
  self.assertFalse(self.e.audit.verify()["valid"])
  with self.assertRaises(SafetyError): self.e.audit.append({"action":"should-not-append"})

if __name__=="__main__": unittest.main()
