import tempfile
import unittest
from pathlib import Path

from jpstorage.blockpool import BlockPoolError, ExtentBlockPool, MemberOffline


class ExtentBlockPoolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pool = ExtentBlockPool(self.root / "metadata", extent_bytes=4096)
        self.a = ExtentBlockPool.create_member_image(self.root / "member-a.bin", 8192)
        self.b = ExtentBlockPool.create_member_image(self.root / "member-b.bin", 8192)
        self.pool.add_member("disk-a", self.a, sector_size=512)
        self.pool.add_member("disk-b", self.b, sector_size=4096)

    def tearDown(self):
        self.temp.cleanup()

    def test_aggregates_members_into_one_persistent_lba_space(self):
        allocation = self.pool.allocate()
        self.assertEqual(allocation["allocated_bytes"], 16384)
        mapping = self.pool.mapping()
        self.assertEqual([e["logical_start"] for e in mapping], [0, 4096, 8192, 12288])
        payload = bytes((i % 251 for i in range(1024)))
        self.pool.write(4096 - 512, payload)
        self.assertEqual(self.pool.read(4096 - 512, len(payload)), payload)
        self.pool.flush()

        reopened = ExtentBlockPool(self.root / "metadata", extent_bytes=4096)
        self.assertEqual(reopened.capacity()["capacity_bytes"], 16384)
        self.assertEqual(reopened.read(4096 - 512, len(payload)), payload)

    def test_unaligned_and_out_of_range_io_rejected(self):
        self.pool.allocate()
        with self.assertRaises(ValueError):
            self.pool.read(1, 512)
        with self.assertRaises(BlockPoolError):
            self.pool.read(16384, 512)

    def test_offline_member_fails_closed(self):
        self.pool.allocate()
        self.pool.set_member_online("disk-a", False)
        with self.assertRaises(MemberOffline):
            self.pool.read(0, 512)
        with self.assertRaises(MemberOffline):
            self.pool.flush()

    def test_raw_device_path_is_not_accepted(self):
        with self.assertRaises((FileNotFoundError, BlockPoolError)):
            self.pool.add_member("raw", r"\\.\PhysicalDrive0")

    def test_member_image_creation_never_overwrites(self):
        with self.assertRaises(FileExistsError):
            ExtentBlockPool.create_member_image(self.a, 8192)


if __name__ == "__main__":
    unittest.main()
