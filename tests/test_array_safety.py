"""Regressions: array restart safety and multi-process metadata safety."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jpstorage.array import ArrayDegradedError, RedundantArray
from jpstorage.extent_allocator import ExtentAllocatorError, TransactionalExtentAllocator

REPO = Path(__file__).resolve().parents[1]


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)


class RestartBeforeDisksArrive(Temp):
    def crash_then_reopen_without_disks(self, level, count, hidden):
        members = [self.root / f"{level}{i}" for i in range(count)]
        for path in members:
            with path.open("wb") as stream:
                stream.truncate(4096 + 65536 * 4)
        meta = self.root / f"meta-{level}"
        array = RedundantArray.create(meta, level, members)
        array.write(0, b"A" * 4096)
        array.recover = lambda: {"replayed": 0, "pending": False}  # crash after journal commit
        array.write(0, b"B" * 4096)
        for path in members[:hidden]:
            os.rename(path, str(path) + ".away")
        early = RedundantArray(meta)
        self.assertTrue(early.recover()["pending"])
        with self.assertRaises(ArrayDegradedError):
            early.read(0, 4096)
        for path in members[:hidden]:
            os.rename(str(path) + ".away", path)
        later = RedundantArray(meta)
        self.assertEqual(later.read(0, 4096), b"B" * 4096)
        self.assertEqual(later.capacity()["health"], "healthy")

    def test_mirror(self):
        self.crash_then_reopen_without_disks("mirror", 2, 2)

    def test_raid5(self):
        self.crash_then_reopen_without_disks("raid5", 3, 2)

    def test_raid6(self):
        self.crash_then_reopen_without_disks("raid6", 4, 3)


class AllocatorAcrossInstances(Temp):
    def roots(self):
        return (self.root / "one", self.root / "two")

    def test_second_instance_cannot_reserve_the_same_range(self):
        first = TransactionalExtentAllocator(self.roots())
        first.add_member("disk", 1 << 20)
        second = TransactionalExtentAllocator(self.roots())
        first.reserve("disk", 0, 4096)
        with self.assertRaises(ExtentAllocatorError):
            second.reserve("disk", 0, 4096)
        self.assertEqual(len(second.status()["extents"]), 1)

    def test_parallel_processes_lose_no_reservation(self):
        TransactionalExtentAllocator(self.roots()).add_member("disk", 1 << 20)
        code = ("import sys\nfrom jpstorage.extent_allocator import TransactionalExtentAllocator as A\n"
                "a=A((sys.argv[1],sys.argv[2])); w=int(sys.argv[3])\n"
                "for i in range(10): a.reserve('disk',(w*10+i)*4096,4096)\n")
        roots = [str(p) for p in self.roots()]
        workers = [subprocess.Popen([sys.executable, "-c", code, *roots, str(w)], cwd=REPO)
                   for w in range(3)]
        self.assertEqual([w.wait(120) for w in workers], [0, 0, 0])
        self.assertEqual(len(TransactionalExtentAllocator(self.roots()).status()["extents"]), 30)

    def test_old_generations_are_pruned(self):
        allocator = TransactionalExtentAllocator(self.roots())
        allocator.add_member("disk", 1 << 20)
        for i in range(20):
            allocator.reserve("disk", i * 4096, 4096)
        for root in self.roots():
            self.assertLessEqual(len(list(root.glob("snapshot-*.json"))), 3)
        self.assertEqual(len(TransactionalExtentAllocator(self.roots()).status()["extents"]), 20)

    def test_crash_during_first_initialisation_is_not_permanent(self):
        one, two = self.roots()
        one.mkdir()
        two.mkdir()
        (one / "snapshot-00000000000000000000.json").write_text("partial")
        self.assertEqual(TransactionalExtentAllocator(self.roots()).status()["generation"], 0)


if __name__ == "__main__":
    unittest.main()
