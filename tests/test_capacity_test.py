import tempfile
import unittest
from pathlib import Path

from jpstorage import capacity_test as ct


class CapacityTestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "mine.txt").write_text("keep")
        self.written = ct.write(self.root, limit=10_000, block=1024, per_file=4)["written_bytes"]

    def tearDown(self):
        self.tmp.cleanup()

    def check(self):
        return ct.verify(self.root, expect=self.written, block=1024)

    def test_good_drive_passes_and_clean_keeps_other_files(self):
        self.assertEqual(self.written, 10_000)
        self.assertTrue(self.check()["passed"])
        self.assertEqual(ct.clean(self.root)["removed_files"], 3)
        self.assertEqual((self.root / "mine.txt").read_text(), "keep")

    def test_overwritten_block_is_reported(self):
        first = self.root / ct.FOLDER / "000000.bin"
        data = bytearray(first.read_bytes())
        data[:1024] = ct.pattern(2, 0, 1024)  # wrap-around, as fake drives do
        first.write_bytes(data)
        self.assertEqual(self.check()["bad_bytes"], 1024)

    def test_lost_file_is_reported(self):
        (self.root / ct.FOLDER / "000001.bin").unlink()
        result = self.check()
        self.assertEqual(result["missing_bytes"], 4096)
        self.assertFalse(result["passed"])


if __name__ == "__main__":
    unittest.main()
