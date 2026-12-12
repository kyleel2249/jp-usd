"""Regression tests for data-integrity defects found in the baseline audit."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jpstorage.blockpool import BlockPoolError, ExtentBlockPool
from jpstorage.device_safety import AuditChain
from jpstorage.engine import StorageEngine
from jpstorage.raid5 import Raid5Array, RaidError

REPO = Path(__file__).resolve().parents[1]


class Temp(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def image(self, name, size=8192):
        return ExtentBlockPool.create_member_image(self.root / name, size)

    def pool(self, name="meta"):
        return ExtentBlockPool(self.root / name, extent_bytes=4096)


class BlockPoolIntegrity(Temp):
    def test_hard_link_to_a_member_cannot_be_registered_twice(self):
        pool = self.pool()
        first = self.image("a")
        os.link(first, self.root / "alias")
        pool.add_member("a", first)
        with self.assertRaises(BlockPoolError):
            pool.add_member("b", self.root / "alias")

    def test_member_cannot_belong_to_two_pools(self):
        image = self.image("a")
        self.pool("one").add_member("a", image)
        with self.assertRaises(BlockPoolError):
            self.pool("two").add_member("a", image)

    def test_virtual_sector_size_is_fixed_once_capacity_exists(self):
        pool = self.pool()
        pool.add_member("a", self.image("a"), sector_size=512)
        pool.allocate()
        with self.assertRaises(BlockPoolError):
            pool.add_member("b", self.image("b"), sector_size=4096)
        self.assertEqual(pool.read(512, 512), bytes(512))

    def test_cross_member_write_completes_after_a_mid_write_failure(self):
        pool = self.pool()
        for name in ("a", "b"):
            pool.add_member(name, self.image(name, 4096))
        pool.allocate()
        second = pool._device_for("b")
        original = second.write

        def broken(*_):
            raise OSError("simulated failure on second member")
        second.write = broken
        with self.assertRaises(OSError):
            pool.write(0, b"N" * 8192)
        second.write = original
        self.assertEqual(self.pool().read(0, 8192), b"N" * 8192)


class BlockPoolLifecycle(Temp):
    def make(self):
        pool = self.pool()
        for name in ("a", "b", "c"):
            pool.add_member(name, self.image(name))
        pool.allocate(max_bytes=8192)  # both extents land on member a
        pool.write(0, b"D" * 8192)
        return pool

    def test_evacuate_then_remove_member_keeps_data(self):
        pool = self.make()
        self.assertEqual(pool.evacuate_member("a")["extents_moved"], 2)
        pool.remove_member("a")
        self.assertEqual(self.pool().read(0, 8192), b"D" * 8192)
        self.assertTrue(pool.check()["healthy"])
        self.assertEqual([m["member_id"] for m in pool.members()], ["b", "c"])

    def test_evacuate_without_enough_space_moves_nothing(self):
        pool = self.pool()
        for name in ("a", "b"):
            pool.add_member(name, self.image(name))
        pool.allocate()
        before = pool.mapping()
        with self.assertRaises(BlockPoolError):
            pool.evacuate_member("a")
        self.assertEqual(pool.mapping(), before)

    def test_interrupted_evacuation_never_exposes_copied_data_as_new_space(self):
        pool = self.make()
        target = pool._device_for("b")
        original = target.write

        def copy_then_die(offset, data):
            original(offset, data)
            raise OSError("crash before the mapping moved")
        target.write = copy_then_die
        with self.assertRaises(OSError):
            pool.evacuate_member("a")
        target.write = original
        pool.allocate(max_bytes=4096)  # reuses the half-evacuated range on b
        self.assertEqual(pool.read(8192, 4096), bytes(4096))
        self.assertEqual(pool.read(0, 8192), b"D" * 8192)

    def test_corrupt_write_journal_blocks_writes_but_stays_diagnosable(self):
        pool = self.make()
        pool.write_journal.write_bytes(b"garbage")
        reopened = self.pool()
        self.assertFalse(reopened.check()["healthy"])
        with self.assertRaises(BlockPoolError):
            reopened.write(0, b"x" * 4096)

    def test_command_line_lifecycle(self):
        def run(*args):
            result = subprocess.run(
                [sys.executable, "-m", "jpstorage.blockpool_cli", "--pool", str(self.root / "cli"),
                 "--extent-bytes", "4096", *args], cwd=REPO, capture_output=True, text=True, timeout=60)
            return result.returncode, json.loads(result.stdout or result.stderr)
        for name in ("a", "b"):
            self.assertEqual(run("create-image", str(self.root / name), "8192")[0], 0)
            self.assertEqual(run("add", name, str(self.root / name))[0], 0)
        self.assertEqual(run("allocate", "--bytes", "8192")[1]["allocated_bytes"], 8192)
        self.assertEqual(run("evacuate", "a")[1]["extents_moved"], 2)
        self.assertEqual(run("remove", "a")[0], 0)
        self.assertTrue(run("check")[1]["healthy"])
        code, body = run("shrink", "4096")
        self.assertEqual(code, 1)
        self.assertIn("discard_data", body["error"])
        self.assertEqual(run("status")[1]["capacity"]["capacity_bytes"], 8192)

    def test_member_with_existing_data_is_refused_and_left_untouched(self):
        used = self.root / "used"
        used.write_bytes(b"keep me " * 1024)
        with self.assertRaises(BlockPoolError):
            self.pool().add_member("a", used)
        self.assertEqual(used.read_bytes(), b"keep me " * 1024)

    def test_remove_member_with_data_is_refused(self):
        with self.assertRaises(BlockPoolError):
            self.make().remove_member("a")

    def test_shrink_needs_confirmation_and_reused_space_reads_as_zero(self):
        pool = self.make()
        with self.assertRaises(BlockPoolError):
            pool.shrink(4096)
        pool.shrink(4096, discard_data=True)
        self.assertEqual(pool.capacity()["capacity_bytes"], 4096)
        pool.allocate(max_bytes=4096)
        self.assertEqual(pool.read(4096, 4096), bytes(4096))
        self.assertEqual(pool.read(0, 4096), b"D" * 4096)

    def test_io_journal_is_bounded(self):
        pool = ExtentBlockPool(self.root / "meta", extent_bytes=4096, journal_retention=5)
        pool.add_member("a", self.image("a"))
        pool.allocate()
        for _ in range(12):
            pool.read(0, 512)
        with pool._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM io_journal").fetchone()["n"], 5)

    def test_check_reports_a_missing_member(self):
        pool = self.make()
        (self.root / "a").unlink()
        report = pool.check()
        self.assertFalse(report["healthy"])
        self.assertIn("a", report["problems"][0])


class Raid5Integrity(Temp):
    def test_losing_the_first_member_after_a_torn_write_does_not_corrupt(self):
        members = [self.root / f"m{i}" for i in range(3)]
        array = Raid5Array(members, 512)
        array.write_block(0, b"A" * 512)
        original, count = array._write, 0

        def crash(member, offset, block):
            nonlocal count
            original(member, offset, block)
            count += 1
            if count == 2:  # data written, parity not yet written
                raise OSError("crash")
        array._write = crash
        with self.assertRaises(OSError):
            array.write_block(1, b"B" * 512)
        # The first disk dies, taking everything stored on it, journal included.
        for item in self.root.glob("m0*"):
            item.unlink()
        self.assertEqual(Raid5Array(members, 512).read_block(0), b"A" * 512)

    def test_stale_journal_from_a_returning_disk_is_ignored(self):
        members = [self.root / f"m{i}" for i in range(3)]
        array = Raid5Array(members, 512)
        array.write_block(0, b"A" * 512)
        original = array._apply_record
        array._apply_record = lambda record: (_ for _ in ()).throw(OSError("crash"))
        with self.assertRaises(OSError):
            array.write_block(0, b"B" * 512)
        stale = (self.root / "m1.raid5-journal").read_bytes()
        array._apply_record = original
        array.write_block(0, b"C" * 512)
        (self.root / "m1.raid5-journal").write_bytes(stale)
        self.assertEqual(Raid5Array(members, 512).read_block(0), b"C" * 512)

    def test_failed_rebuild_leaves_no_partial_replacement(self):
        members = [self.root / f"m{i}" for i in range(3)]
        array = Raid5Array(members, 512)
        array.write_block(0, b"A" * 512)
        members[0].unlink()
        members[1].unlink()
        replacement = self.root / "new"
        with self.assertRaises(RaidError):
            array.rebuild_member(0, replacement)
        self.assertFalse(replacement.exists())


class AuditAndEngine(Temp):
    def test_torn_audit_tail_is_quarantined_not_fatal(self):
        chain = AuditChain(self.root / "audit.jsonl")
        chain.append({"n": 1})
        with chain.path.open("ab") as stream:
            stream.write(b'{"previous_hash":"ab')
        chain.append({"n": 2})
        self.assertTrue(chain.verify()["valid"])
        self.assertTrue(Path(str(chain.path) + ".torn").is_file())

    def test_tampered_audit_line_still_blocks_appends(self):
        chain = AuditChain(self.root / "audit.jsonl")
        chain.append({"n": 1})
        chain.path.write_text(chain.path.read_text().replace('"n": 1', '"n": 9'))
        with self.assertRaises(Exception):
            chain.append({"n": 2})

    def test_concurrent_processes_do_not_fork_the_audit_chain(self):
        code = ("import sys; from jpstorage.device_safety import AuditChain\n"
                "c=AuditChain(sys.argv[1])\n"
                "for i in range(40): c.append({'i':i})\n")
        target = str(self.root / "audit.jsonl")
        workers = [subprocess.Popen([sys.executable, "-c", code, target], cwd=REPO,
                                    stderr=subprocess.DEVNULL) for _ in range(3)]
        self.assertEqual([w.wait(120) for w in workers], [0, 0, 0])
        self.assertEqual(AuditChain(target).verify()["entries"], 120)

    def test_recovery_removes_staging_files_from_an_interrupted_put(self):
        engine = StorageEngine(self.root / "meta")
        engine.add_member(self.root / "member")
        source = self.root / "file"
        source.write_bytes(b"x" * 100)
        original = engine._hash_file

        def die(path):
            if ".txn-" in str(path):
                raise KeyboardInterrupt  # not caught by put's cleanup handler
            return original(path)
        engine._hash_file = die
        with self.assertRaises(KeyboardInterrupt):
            engine.put("obj", source)
        staging = self.root / "member" / ".jp-usd" / "objects"
        self.assertTrue(list(staging.glob(".txn-*")))
        StorageEngine(self.root / "meta").recover()
        self.assertEqual(list(staging.glob(".txn-*")), [])


if __name__ == "__main__":
    unittest.main()
