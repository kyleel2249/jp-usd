import tempfile
import unittest
from pathlib import Path

from jpstorage.array import ArrayError, HEADER_BYTES, RedundantArray
from jpstorage.blockpool import BlockPoolError, ExtentBlockPool
from jpstorage.virtualdisk import VirtualDiskManager

MB = 1 << 20


class VirtualDiskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        images = []
        for name in "abc":
            path = self.root / name
            with path.open("wb") as stream:
                stream.truncate(HEADER_BYTES + 4 * MB)
            images.append(path)
        self.array = RedundantArray.create(self.root / "meta", "raid5", images)
        self.manager = VirtualDiskManager(self.array)

    def tearDown(self):
        self.temp.cleanup()

    def attach(self, name, size):
        disk = self.manager.create(name, size)["id"]
        self.manager.set_attached(disk, True)
        return disk

    def test_lifecycle_capacity_and_persistence(self):
        disk = self.attach("data", 2 * MB)
        self.manager.write(disk, MB - 512, b"z" * 1024)
        self.manager.flush(disk)
        self.manager.resize(disk, 3 * MB)
        reopened = VirtualDiskManager(RedundantArray(self.root / "meta"))
        self.assertEqual(reopened.read(disk, MB - 512, 1024), b"z" * 1024)
        self.assertEqual(reopened.pool_capacity()["allocated_bytes"], 3 * MB)
        self.assertEqual(reopened.info(disk)["size_bytes"], 3 * MB)

    def test_guards(self):
        disk = self.attach("data", MB)
        with self.assertRaises(ArrayError):
            self.manager.create("data", MB)
        with self.assertRaises(ArrayError):
            self.manager.create("huge", 100 * MB)
        with self.assertRaises(ArrayError):
            self.manager.read(disk, MB, 512)
        with self.assertRaises(ArrayError):
            self.manager.delete(disk, confirm_name="data")
        self.manager.set_attached(disk, False)
        with self.assertRaises(ArrayError):
            self.manager.read(disk, 0, 512)
        with self.assertRaises(ArrayError):
            self.manager.delete(disk, confirm_name="wrong")
        self.assertEqual(len(self.manager.list()), 1)

    def test_released_space_is_zeroed_before_reuse(self):
        first = self.attach("secret", 8 * MB)
        self.manager.write(first, 0, b"S" * (8 * MB))
        self.manager.set_attached(first, False)
        self.manager.delete(first, confirm_name="secret")
        second = self.attach("new", 8 * MB)
        self.assertEqual(self.manager.read(second, 0, 8 * MB), bytes(8 * MB))


class EvacuationTests(unittest.TestCase):
    def test_evacuate_then_remove_keeps_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pool = ExtentBlockPool(root / "meta", extent_bytes=4096)
            for name in "abc":
                pool.add_member(name, ExtentBlockPool.create_member_image(root / name, 16384))
            pool.allocate(max_bytes=24576)
            data = bytes(range(256)) * 96
            pool.write(0, data)
            with self.assertRaises(BlockPoolError):
                pool.remove_member("a")
            self.assertEqual(pool.evacuate_member("a")["extents_moved"], 4)
            pool.remove_member("a")
            self.assertEqual(pool.read(0, len(data)), data)
            with self.assertRaises(BlockPoolError):
                pool.evacuate_member("b")

    def test_sector_size_of_allocated_volume_cannot_grow(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pool = ExtentBlockPool(root / "meta", extent_bytes=4096)
            pool.add_member("a", ExtentBlockPool.create_member_image(root / "a", 8192))
            pool.allocate()
            with self.assertRaises(BlockPoolError):
                pool.add_member("b", ExtentBlockPool.create_member_image(root / "b", 8192), sector_size=4096)


if __name__ == "__main__":
    unittest.main()
