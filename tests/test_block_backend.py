import hashlib, json, tempfile, unittest
from pathlib import Path
from jpstorage.block_backend import BlockBoundsError, BlockIntegrityError, BlockDeviceError, DurableFileBlockDevice

class DurableBlockBackendTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name); self.path=self.root/"disk.bin"
  self.device=DurableFileBlockDevice(self.path,1024*1024)
 def tearDown(self): self.temp.cleanup()
 def test_read_write_flush_lba(self):
  payload=b"jp-usd"+bytes(506); self.device.write_blocks(2,payload)
  self.assertEqual(self.device.read_blocks(2,1),payload); self.device.flush()
 def test_bounds_and_alignment(self):
  with self.assertRaises(BlockBoundsError): self.device.read(1,512)
  with self.assertRaises(BlockBoundsError): self.device.write(1024*1024,bytes(512))
  with self.assertRaises(BlockBoundsError): self.device.read_blocks(0,0)
 def test_existing_file_never_truncated(self):
  with self.assertRaises(BlockDeviceError): DurableFileBlockDevice(self.path,512)
  self.assertEqual(self.path.stat().st_size,1024*1024)
 def test_wal_replay(self):
  payload=b"r"*512; self.device._write_wal(4096,payload)
  self.assertEqual(self.device.read(4096,512),payload); self.assertFalse(self.device.wal_path.exists())
 def test_checksum_tampering_fails_closed(self):
  self.device._write_wal(0,b"x"*512); rec=json.loads(self.device.wal_path.read_text())
  rec["data"]=(b"y"*512).hex(); self.device.wal_path.write_text(json.dumps(rec))
  with self.assertRaises(BlockIntegrityError): self.device.recover()
  self.assertEqual(self.path.read_bytes()[:512],bytes(512))
 def test_authenticated_wal_out_of_range_rejected(self):
  self.device._write_wal(0,b"x"*512); rec=json.loads(self.device.wal_path.read_text()); rec["offset"]=1024*1024
  unsigned=dict(rec); unsigned.pop("checksum")
  rec["checksum"]=hashlib.sha256(json.dumps(unsigned,sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()
  self.device.wal_path.write_text(json.dumps(rec))
  with self.assertRaises(BlockBoundsError): self.device.recover()

if __name__=="__main__": unittest.main()
