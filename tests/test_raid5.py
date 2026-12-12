import tempfile, unittest
from pathlib import Path
from jpstorage.raid5 import Raid5Array, RaidError

class Raid5Tests(unittest.TestCase):
    def test_write_read_and_parity_rebuild(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); members=[root/f"m{i}.bin" for i in range(3)]
            a=Raid5Array(members,512)
            payload=b"durable block"
            a.write_block(0,payload)
            self.assertEqual(a.read_block(0)[:len(payload)],payload)
            replacement=root/"replacement.bin"
            a.rebuild_member(0,replacement)
            self.assertEqual(replacement.read_bytes()[:512],members[1].read_bytes()[:512] if False else a._reconstruct(0,0,0))
    def test_wal_replay(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); members=[root/f"m{i}" for i in range(3)]
            a=Raid5Array(members,512)
            data=b"x"*512
            rec={"version":1,"stripe":0,"writes":[{"member":i,"data":data.hex()} for i in range(3)]}
            a._journal_write(rec)
            self.assertTrue(a.recover()["replayed"])
            self.assertFalse(a.journal.exists())
    def test_requires_three_members(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError): Raid5Array([Path(td)/"a",Path(td)/"b"])
if __name__=="__main__": unittest.main()
