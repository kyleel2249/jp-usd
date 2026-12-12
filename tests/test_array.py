import itertools
import random
import tempfile
import unittest
from pathlib import Path

from jpstorage.array import ArrayDegradedError, ArrayError, HEADER_BYTES, RedundantArray

CHUNK = 4096
ROWS = 8


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.counter = itertools.count()

    def tearDown(self):
        self.temp.cleanup()

    def image(self, rows=ROWS):
        path = self.root / f"m{next(self.counter)}.img"
        with path.open("wb") as stream:
            stream.truncate(HEADER_BYTES + rows * CHUNK)
        return path

    def make(self, level, count):
        return RedundantArray.create(self.root / f"meta{next(self.counter)}", level,
                                     [self.image() for _ in range(count)], chunk_size=CHUNK)

    def fill(self, array, seed=1):
        size = array.capacity()["usable_bytes"]
        data = bytearray(random.Random(seed).randbytes(size))
        array.write(0, data)
        return data

    def corrupt(self, array, slot, row):
        with open(array.members()[slot]["path"], "r+b") as stream:
            stream.seek(HEADER_BYTES + row * CHUNK)
            stream.write(b"\xa5" * 64)


class ArrayTests(Base):
    LAYOUTS = [("span", 2), ("stripe", 3), ("mirror", 2), ("mirror", 3),
               ("raid5", 3), ("raid5", 5), ("raid6", 4), ("raid6", 6)]

    def test_random_io_matches_model_and_persists(self):
        for level, count in self.LAYOUTS:
            with self.subTest(level=level, count=count):
                array = self.make(level, count)
                model = self.fill(array)
                rng = random.Random(count)
                sectors = len(model) // 512
                for _ in range(30):
                    start = rng.randrange(sectors)
                    length = rng.randint(1, min(40, sectors - start))
                    data = rng.randbytes(length * 512)
                    array.write(start * 512, data)
                    model[start * 512:(start + length) * 512] = data
                array.flush()
                reopened = RedundantArray(array.root)
                self.assertEqual(reopened.read(0, len(model)), bytes(model))
                self.assertTrue(reopened.scrub()["clean"])

    def test_every_tolerated_failure_combination_reads_and_writes(self):
        for level, count, failures in [("mirror", 3, 2), ("raid5", 4, 1), ("raid6", 5, 2)]:
            for down in itertools.combinations(range(count), failures):
                with self.subTest(level=level, down=down):
                    array = self.make(level, count)
                    model = self.fill(array)
                    for slot in down:
                        array.set_online(slot, False)
                    self.assertEqual(array.read(0, len(model)), bytes(model))
                    array.write(512, b"d" * 9216)
                    model[512:512 + 9216] = b"d" * 9216
                    self.assertEqual(array.read(0, len(model)), bytes(model))
                    for slot in down:
                        array.set_online(slot, True)
                    # Returned members are stale and must not be trusted.
                    self.assertEqual(array.read(0, len(model)), bytes(model))
                    for slot in down:
                        self.assertTrue(array.rebuild(slot)["complete"])
                    self.assertTrue(array.scrub()["clean"])
                    self.assertEqual(array.capacity()["health"], "healthy")

    def test_too_many_failures_fail_closed(self):
        for level, count, down in [("stripe", 2, 1), ("raid5", 3, 2), ("raid6", 4, 3)]:
            array = self.make(level, count)
            self.fill(array)
            for slot in range(down):
                array.set_online(slot, False)
            with self.assertRaises(ArrayDegradedError):
                array.read(0, array.capacity()["usable_bytes"])
            with self.assertRaises(ArrayDegradedError):
                array.write(0, b"x" * 65536)
            self.assertEqual(array.capacity()["health"], "failed")

    def test_write_hole_is_closed_by_journal_replay(self):
        for level, count in [("mirror", 2), ("raid5", 4), ("raid6", 5)]:
            with self.subTest(level=level):
                array = self.make(level, count)
                model = self.fill(array)

                def crash():
                    raise KeyboardInterrupt("power loss after journal commit")
                array.recover, original = lambda: {"pending": False}, array.recover

                def commit_then_die(writes, stale, real=array._commit):
                    real(writes, stale)
                    crash()
                array._commit = commit_then_die
                with self.assertRaises(KeyboardInterrupt):
                    array.write(0, b"n" * CHUNK)
                array.recover = original
                reopened = RedundantArray(array.root)
                model[:CHUNK] = b"n" * CHUNK
                self.assertEqual(reopened.read(0, len(model)), bytes(model))
                self.assertTrue(reopened.scrub()["clean"])

    def test_silent_corruption_is_detected_and_repaired(self):
        for level, count in [("mirror", 2), ("raid5", 3), ("raid6", 4)]:
            with self.subTest(level=level):
                array = self.make(level, count)
                model = self.fill(array)
                self.corrupt(array, 0, 2)
                self.assertEqual(array.read(0, len(model)), bytes(model))
                report = array.scrub()
                self.assertEqual((report["corrupt_chunks"], report["repaired"]), (1, 1))
                self.assertTrue(array.scrub()["clean"])

    def test_corruption_without_redundancy_is_reported_not_returned(self):
        array = self.make("stripe", 2)
        self.fill(array)
        self.corrupt(array, 0, 0)
        with self.assertRaises(ArrayDegradedError):
            array.read(0, CHUNK)
        self.assertEqual(array.scrub()["unrecoverable"], [0])

    def test_replacement_rebuild_is_validated_and_resumable(self):
        array = self.make("raid5", 3)
        model = self.fill(array)
        lost = Path(array.members()[1]["path"])
        lost.unlink()
        self.assertEqual(array.capacity()["health"], "degraded")
        with self.assertRaises(ArrayError):
            array.replace_member(1, self.image(rows=ROWS - 1))
        dirty = self.image()
        with dirty.open("r+b") as stream:
            stream.write(b"precious user data")
        with self.assertRaises(ArrayError):
            array.replace_member(1, dirty)
        self.assertEqual(dirty.read_bytes()[:18], b"precious user data")
        array.replace_member(1, self.image())
        partial = array.rebuild(1, max_rows=3)
        self.assertEqual((partial["cursor"], partial["complete"]), (3, False))
        array.write(0, b"w" * len(model))
        reopened = RedundantArray(array.root)
        self.assertTrue(reopened.rebuild(1)["complete"])
        self.assertEqual(reopened.read(0, len(model)), b"w" * len(model))
        self.assertTrue(reopened.scrub()["clean"])

    def test_swapped_member_identity_is_not_trusted(self):
        first, second = self.make("mirror", 2), self.make("mirror", 2)
        model = self.fill(first)
        self.fill(second, seed=2)
        Path(first.members()[0]["path"]).write_bytes(Path(second.members()[0]["path"]).read_bytes())
        self.assertFalse(first.members()[0]["present"])
        self.assertEqual(first.read(0, len(model)), bytes(model))

    def test_span_expansion_and_heterogeneous_capacity(self):
        array = RedundantArray.create(self.root / "s", "span", [self.image(4), self.image(10)],
                                      chunk_size=CHUNK)
        self.assertEqual(array.capacity()["usable_bytes"], 14 * CHUNK)
        model = self.fill(array)
        array.add_member(self.image(6))
        self.assertEqual(array.capacity()["usable_bytes"], 20 * CHUNK)
        self.assertEqual(array.read(0, len(model)), bytes(model))


if __name__ == "__main__":
    unittest.main()
