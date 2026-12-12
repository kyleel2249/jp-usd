import tempfile, unittest
from pathlib import Path
from jpstorage.raid5 import Raid5Array

class Raid5Tests(unittest.TestCase):
    def test_write_read_parity_and_single_member_rebuild(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); members=[root/f"m{i}.bin" for i in range(3)]
            a=Raid5Array(members,512)
            payload=b"durable block"
            padded=payload+bytes(512-len(payload))
            a.write_block(0,payload)
            self.assertEqual(a.read_block(0)[:len(payload)],payload)
            self.assertEqual(members[2].read_bytes()[:512],padded)
            members[0].unlink()
            replacement=root/"replacement.bin"
            result=a.rebuild_member(0,replacement)
            self.assertEqual(result["bytes"],512)
            self.assertEqual(replacement.read_bytes()[:len(payload)],payload)
    def test_rotating_parity_reconstructs_and_rebuilds_each_member(self):
        for missing_index in range(3):
            with self.subTest(missing_index=missing_index), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                members = [root / f"member-{i}.bin" for i in range(3)]
                array = Raid5Array(members, 512)
                payloads = [bytes([i + 1]) * 512 for i in range(6)]
                for logical_block, payload in enumerate(payloads):
                    array.write_block(logical_block, payload)

                members[missing_index].unlink()
                for logical_block, payload in enumerate(payloads):
                    self.assertEqual(array.read_block(logical_block), payload)

                replacement = root / f"replacement-{missing_index}.bin"
                result = array.rebuild_member(missing_index, replacement)
                self.assertEqual(result["bytes"], 3 * 512)
                rebuilt_members = list(members)
                rebuilt_members[missing_index] = replacement
                rebuilt = Raid5Array(rebuilt_members, 512)
                for logical_block, payload in enumerate(payloads):
                    self.assertEqual(rebuilt.read_block(logical_block), payload)

    def test_two_missing_members_fail_closed(self):
        from jpstorage.raid5 import RaidError
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            members = [root / f"member-{i}.bin" for i in range(3)]
            array = Raid5Array(members, 512)
            array.write_block(0, b"protected data")
            members[0].unlink()
            members[1].unlink()
            with self.assertRaisesRegex(RaidError, "cannot recover more than one"):
                array.read_block(0)
            with self.assertRaisesRegex(RaidError, "degraded"):
                array.write_block(0, b"overwrite")

    def test_parity_verification_detects_corruption_and_refuses_degraded_scrub(self):
        from jpstorage.raid5 import RaidError
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            members = [root / f"member-{i}.bin" for i in range(3)]
            array = Raid5Array(members, 512)
            array.write_block(0, b"parity verification")
            self.assertEqual(array.verify_parity(), {
                "stripes_checked": 1, "mismatches": [], "consistent": True
            })

            members[2].write_bytes(bytes(512))
            result = array.verify_parity()
            self.assertFalse(result["consistent"])
            self.assertEqual(result["mismatches"], [{"stripe": 0, "parity_member": 2}])

            members[0].unlink()
            with self.assertRaisesRegex(RaidError, "members are missing"):
                array.verify_parity()

    def test_wal_replay(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); members=[root/f"m{i}" for i in range(3)]
            a=Raid5Array(members,512)
            data=b"x"*512
            rec={"version":1,"stripe":0,"writes":[{"member":i,"data":data.hex()} for i in range(3)]}
            a._journal_write(rec)
            self.assertTrue(a.recover()["replayed"])
            self.assertFalse(a.journal.exists())
    def test_crash_after_each_member_write_replays_complete_stripe(self):
        payload=b"crash-consistency"
        padded=payload+bytes(512-len(payload))
        for fail_after in (1,2,3):
            with self.subTest(fail_after=fail_after), tempfile.TemporaryDirectory() as td:
                root=Path(td); members=[root/f"m{i}" for i in range(3)]
                array=Raid5Array(members,512)
                original_write=array._write
                writes=0
                def fail_after_write(member,offset,block):
                    nonlocal writes
                    original_write(member,offset,block)
                    writes+=1
                    if writes==fail_after:
                        raise OSError("simulated abrupt process termination")
                array._write=fail_after_write
                with self.assertRaisesRegex(OSError,"simulated abrupt process termination"):
                    array.write_block(0,payload)
                self.assertTrue(array.journal.exists())
                recovered=Raid5Array(members,512)
                self.assertEqual(recovered.read_block(0),padded)
                self.assertFalse(recovered.journal.exists())
    def test_wal_checksum_detects_tampering_before_replay(self):
        import json
        from jpstorage.raid5 import RaidError
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); members=[root/f"m{i}" for i in range(3)]
            a=Raid5Array(members,512)
            data=b"z"*512
            rec={"version":2,"stripe":0,"writes":[{"member":i,"data":data.hex()} for i in range(3)]}
            a._journal_write(rec)
            payload=json.loads(a.journal.read_text(encoding="utf-8"))
            payload["writes"][0]["data"]=bytes(512).hex()
            a.journal.write_text(json.dumps(payload),encoding="utf-8")
            with self.assertRaisesRegex(RaidError,"checksum mismatch"):
                a.recover()
            self.assertEqual([p.stat().st_size for p in members],[0,0,0])
    def test_wal_rejects_duplicate_or_missing_member_entries(self):
        from jpstorage.raid5 import RaidError
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); members=[root/f"m{i}" for i in range(3)]
            a=Raid5Array(members,512)
            block=(b"x"*512).hex()
            rec={"version":1,"stripe":0,"writes":[
                {"member":0,"data":block},
                {"member":0,"data":block},
                {"member":2,"data":block},
            ]}
            a.journal.write_text(__import__("json").dumps(rec),encoding="utf-8")
            with self.assertRaisesRegex(RaidError,"duplicate"):
                a.recover()
            self.assertTrue(a.journal.exists())
    def test_requires_three_members(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError): Raid5Array([Path(td)/"a",Path(td)/"b"])
if __name__=="__main__": unittest.main()
