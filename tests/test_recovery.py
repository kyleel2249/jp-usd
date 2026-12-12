import shutil, struct, subprocess, tempfile, unittest, zlib
from pathlib import Path

from jpstorage import drive_inspector as di, recovery as rc

S, MIB = 512, 1024 * 1024


def ntfs_boot(sectors):
    b = bytearray(S)
    b[3:11] = b"NTFS    "
    struct.pack_into("<HB", b, 11, S, 8)
    struct.pack_into("<QQQ", b, 40, sectors, 4, 8)
    b[510:512] = b"\x55\xaa"
    return bytes(b)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.img = str(Path(self.dir.name) / "disk.img")
        self.undo = str(Path(self.dir.name) / "undo.json")
        with open(self.img, "wb") as f:
            f.truncate(32 * MIB)
        self.vol = {"type": "NTFS", "start": MIB, "size": 8 * MIB}
        boot = ntfs_boot(self.vol["size"] // S - 1)
        self.put(MIB, boot)
        self.put(MIB + self.vol["size"] - S, boot)

    def put(self, offset, data):
        with open(self.img, "r+b") as f:
            f.seek(offset)
            f.write(data)

    def raw(self):
        return Path(self.img).read_bytes()

    def diag(self):
        with di.RawSource(self.img) as s:
            return rc.diagnose(s)

    def repair(self, **kw):
        with di.RawSource(self.img) as s:
            planned = rc.plan(s, **kw)
        rc.apply(self.img, planned["plan_id"], self.undo, **kw)
        return planned

    def make_gpt(self):
        with di.RawSource(self.img) as s:
            writes = rc.build_gpt(s, [self.vol], S)
        for offset, data in writes:
            self.put(offset, data)

    def assert_healthy_gpt(self):
        with di.RawSource(self.img) as s:
            report = di.analyze(s)
        gpt = report["gpt"]
        self.assertTrue(gpt["header_crc32_ok"] and gpt["entries_crc32_ok"] and gpt["backup_header_present"])
        self.assertEqual(report["partitions"][0]["filesystems"][0]["type"], "NTFS")

    def test_restores_primary_gpt_from_backup_and_undoes(self):
        self.make_gpt()
        self.put(0, bytes(34 * S))
        damaged = self.raw()
        self.assertEqual(self.diag()["action"], "restore-gpt")
        self.repair()
        self.assert_healthy_gpt()
        self.assertEqual(self.diag()["findings"], ["Both GPT copies are valid."])
        rc.undo(self.img, self.undo)
        self.assertEqual(self.raw(), damaged)

    def test_restores_backup_gpt_from_primary(self):
        self.make_gpt()
        self.put(32 * MIB - 33 * S, bytes(33 * S))
        self.repair()
        self.assert_healthy_gpt()

    def test_rebuilds_lost_table_mbr(self):
        self.assertEqual(self.diag()["action"], "rebuild-table")
        self.assertEqual(self.repair()["scheme"], "mbr")
        with di.RawSource(self.img) as s:
            part = di.analyze(s)["partitions"][0]
        self.assertEqual((part["start_offset"], part["size_bytes"]), (MIB, 8 * MIB))
        self.assertNotEqual(self.raw()[440:444], bytes(4))

    def test_rebuilds_lost_table_gpt(self):
        self.repair(scheme="gpt")
        self.assert_healthy_gpt()

    def test_restores_ntfs_boot_sector(self):
        self.make_gpt()
        self.put(MIB, bytes(S))
        self.assertEqual(self.diag()["action"], "restore-boot")
        self.repair()
        self.assert_healthy_gpt()

    def test_stale_gpt_is_not_restored_over_a_newer_mbr(self):
        self.make_gpt()
        self.put(S, bytes(33 * S))
        self.put(0, rc._mbr(bytes(S), [(0x07, MIB // S, 8 * MIB // S)], S))
        self.assertIsNone(self.diag()["action"])

    def test_wrong_confirmation_writes_nothing(self):
        before = self.raw()
        with self.assertRaises(di.InspectError):
            rc.apply(self.img, "nope", self.undo)
        self.assertEqual(self.raw(), before)
        self.assertFalse(Path(self.undo).exists())

    def test_blank_disk_has_no_action(self):
        self.put(0, bytes(32 * MIB))
        self.assertIsNone(self.diag()["action"])

    @unittest.skipUnless(shutil.which("mkfs.ext4"), "mkfs.ext4 not available")
    def test_finds_a_real_ext4_filesystem(self):
        self.put(0, bytes(32 * MIB))
        part = Path(self.dir.name) / "p.img"
        with open(part, "wb") as f:
            f.truncate(16 * MIB)
        subprocess.run(["mkfs.ext4", "-q", "-F", str(part)], check=True)
        self.put(MIB, part.read_bytes())
        found = self.diag()["partitions"]
        self.assertEqual([(v["type"], v["start"], v["size"]) for v in found], [("ext4", MIB, 16 * MIB)])


if __name__ == "__main__":
    unittest.main()
