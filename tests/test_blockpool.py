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
        payload = bytes((i % 251 for i in range(8192)))
        self.pool.write(4096, payload)
        self.assertEqual(self.pool.read(4096, len(payload)), payload)
        self.pool.flush()

        reopened = ExtentBlockPool(self.root / "metadata", extent_bytes=4096)
        self.assertEqual(reopened.capacity()["capacity_bytes"], 16384)
        self.assertEqual(reopened.read(4096, len(payload)), payload)

    def test_allocator_default_and_explicit_limit_use_logical_sector_alignment(self):
        allocation = self.pool.allocate(max_bytes=4096)
        self.assertEqual(allocation["allocated_bytes"], 4096)
        self.assertEqual(self.pool.capacity()["capacity_bytes"], 4096)
        with self.assertRaises(ValueError):
            self.pool.allocate(max_bytes=512)
        with self.assertRaises(ValueError):
            self.pool.allocate(max_bytes=True)

    def test_unaligned_and_out_of_range_io_rejected(self):
        self.pool.allocate()
        with self.assertRaises(ValueError):
            self.pool.read(512, 512)
        with self.assertRaises(BlockPoolError):
            self.pool.read(16384, 4096)

    def test_offline_member_fails_closed(self):
        self.pool.allocate()
        self.pool.set_member_online("disk-a", False)
        with self.assertRaises(MemberOffline):
            self.pool.read(0, 4096)
        with self.assertRaises(MemberOffline):
            self.pool.flush()

    def test_evacuate_member_copies_data_before_mapping_switch_and_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pool = ExtentBlockPool(root / "metadata", extent_bytes=4096)
            source = ExtentBlockPool.create_member_image(root / "source.bin", 4096)
            destination = ExtentBlockPool.create_member_image(root / "destination.bin", 8192)
            pool.add_member("member-a", source, sector_size=512)
            pool.add_member("member-b", destination, sector_size=512)
            pool.allocate(max_bytes=4096)

            payload = bytes((i * 13) % 251 for i in range(4096))
            pool.write(0, payload)
            self.assertEqual(pool.mapping()[0]["member_id"], "member-a")

            result = pool.evacuate_member("member-a")
            self.assertEqual(result["extents_moved"], 1)
            self.assertEqual(pool.mapping()[0]["member_id"], "member-b")
            self.assertEqual(pool.read(0, len(payload)), payload)

            # Evacuation releases the original physical range for reuse.
            allocation = pool.allocate(max_bytes=4096)
            self.assertEqual(allocation["allocated_bytes"], 4096)
            self.assertEqual(allocation["extents"][0]["member_id"], "member-a")
            self.assertEqual(allocation["extents"][0]["member_offset"], 0)
            pool.evacuate_member("member-a")

            pool.remove_member("member-a")
            self.assertTrue(source.exists(), "member removal must not delete backing data")

    def test_evacuation_keeps_source_mapping_when_destination_verification_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pool = ExtentBlockPool(root / "metadata", extent_bytes=4096)
            source = ExtentBlockPool.create_member_image(root / "source.bin", 4096)
            target = ExtentBlockPool.create_member_image(root / "target.bin", 4096)
            pool.add_member("source", source)
            pool.add_member("target", target)
            pool.allocate(max_bytes=4096)
            payload = b"V" * 4096
            pool.write(0, payload)
            device = pool._device_for("target")
            original_read = device.read
            device.read = lambda offset, length: b"X" * length
            with self.assertRaises(BlockPoolError):
                pool.evacuate_member("source")
            device.read = original_read
            self.assertEqual(pool.mapping()[0]["member_id"], "source")
            self.assertEqual(pool.read(0, 4096), payload)

    def test_member_wal_is_replayed_through_extent_mapping(self):
        self.pool.allocate()
        device = self.pool._device_for("disk-a")
        payload = b"R" * 4096
        device._write_wal(0, payload)
        self.assertEqual(self.pool.read(0, 4096), payload)
        self.assertFalse(device.wal_path.exists())

    def test_missing_member_is_not_silently_recreated(self):
        self.pool.allocate()
        self.a.unlink()
        reopened = ExtentBlockPool(self.root / "metadata", extent_bytes=4096)
        with self.assertRaises(MemberOffline):
            reopened.read(0, 4096)
        self.assertFalse(self.a.exists())

    def test_raw_device_path_is_not_accepted(self):
        with self.assertRaises(BlockPoolError):
            self.pool.add_member("raw", r"\\.\PhysicalDrive0")
        with self.assertRaises(BlockPoolError):
            self.pool.add_member("raw-globalroot", r"\\?\GLOBALROOT\Device\Harddisk0\Partition0")

    def test_member_image_creation_never_overwrites(self):
        with self.assertRaises(FileExistsError):
            ExtentBlockPool.create_member_image(self.a, 8192)


if __name__ == "__main__":
    unittest.main()
