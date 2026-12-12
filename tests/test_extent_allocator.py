import tempfile
import unittest
from pathlib import Path

from jpstorage.extent_allocator import (
    ExtentAllocatorError, MetadataQuorumError, TransactionalExtentAllocator,
)


class TransactionalExtentAllocatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.roots = (base / "meta-a", base / "meta-b")
        self.allocator = TransactionalExtentAllocator(self.roots)
        self.allocator.add_member("disk-A", 64 * 1024 * 1024, 4096)

    def tearDown(self):
        self.temp.cleanup()

    def test_reservation_is_persisted_and_recovered(self):
        reservation = self.allocator.reserve("disk-A", 4096, 8192, reservation_id="r1")
        reopened = TransactionalExtentAllocator(self.roots)
        self.assertEqual(reopened.status()["extents"][0]["reservation_id"], "r1")
        self.assertEqual(reservation["generation"], reopened.status()["generation"])

    def test_overlapping_reservation_is_rejected(self):
        self.allocator.reserve("disk-A", 4096, 8192)
        with self.assertRaises(ExtentAllocatorError):
            self.allocator.reserve("disk-A", 8192, 4096)

    def test_unaligned_and_out_of_bounds_ranges_are_rejected(self):
        with self.assertRaises(ExtentAllocatorError):
            self.allocator.reserve("disk-A", 1, 4096)
        with self.assertRaises(ExtentAllocatorError):
            self.allocator.reserve("disk-A", 64 * 1024 * 1024 - 4096, 8192)

    def test_release_returns_range_to_allocator(self):
        self.allocator.reserve("disk-A", 4096, 8192, reservation_id="r1")
        self.allocator.release("r1")
        self.allocator.reserve("disk-A", 4096, 8192, reservation_id="r2")
        self.assertEqual(self.allocator.status()["extents"][0]["reservation_id"], "r2")

    def test_corrupt_replica_fails_closed(self):
        self.allocator.reserve("disk-A", 4096, 4096)
        marker = self.roots[1] / "commit-00000000000000000002.json"
        marker.write_text("corrupt", encoding="ascii")
        recovered = TransactionalExtentAllocator(self.roots)
        self.assertEqual(recovered.status()["generation"], 1)
        self.assertEqual(recovered.status()["extents"], [])

    def test_member_identity_is_persisted_and_non_finite_values_are_rejected(self):
        identity = {"disk_unique_id": "stable-id", "partition_guid": "guid-1"}
        self.allocator.add_member("disk-B", 64 * 1024 * 1024, 4096, identity=identity)
        reopened = TransactionalExtentAllocator(self.roots)
        self.assertEqual(reopened.status()["members"]["disk-B"]["identity"], identity)
        with self.assertRaises(ValueError):
            self.allocator.add_member(
                "disk-C", 64 * 1024 * 1024, 4096,
                identity={"invalid": float("nan")},
            )


if __name__ == "__main__":
    unittest.main()
