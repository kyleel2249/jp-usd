import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jpstorage import capacity_jobs
from jpstorage import capacity_test as ct
from jpstorage.drives import list_drives


class CapacityJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "meta").mkdir()
        self.jobs = capacity_jobs.CapacityJobs(self.root / "meta")

    def tearDown(self):
        self.tmp.cleanup()

    def finish(self):
        for job in list(self.jobs.jobs.values()):
            job["thread"].join(60)
        return self.jobs.status()["jobs"][0]

    def test_write_then_verify_then_clean(self):
        with mock.patch.object(capacity_jobs, "RESERVE", 0):
            self.jobs.start(str(self.root), 0.003)
        job = self.finish()
        self.assertIsNone(job["error"])
        self.assertTrue(job["result"]["passed"])
        self.assertTrue(job["result"]["verdict"].startswith("partial"))
        self.assertGreater(self.jobs.clean(str(self.root))["removed_files"], 0)
        self.assertFalse((self.root / ct.FOLDER).exists())

    def test_protected_volume_needs_a_limit(self):
        with self.assertRaises(ValueError):
            self.jobs.start(str(self.root))

    def test_relative_path_is_refused(self):
        with self.assertRaises(ValueError):
            self.jobs.start("relative", 1)

    def test_wrapped_writes_are_identified(self):
        written = ct.write(self.root, limit=8192, block=1024, per_file=4)["written_bytes"]
        first = self.root / ct.FOLDER / "000000.bin"
        first.write_bytes(ct.pattern(1, 0, 1024) + first.read_bytes()[1024:])
        result = ct.verify(self.root)  # expected size comes from the manifest
        self.assertEqual((written, result["aliased_bytes"], result["first_bad_offset"]), (8192, 1024, 0))
        self.assertTrue(result["verdict"].startswith("failed"))

    def test_record_is_reserved_before_filling(self):
        seen = []
        record = self.root / ct.FOLDER / ct.MANIFEST
        ct.write(self.root, limit=4096, block=1024, progress=lambda n: seen.append(record.stat().st_size))
        self.assertEqual(set(seen) | {record.stat().st_size}, {ct.MANIFEST_SIZE})

    def test_drive_listing(self):
        self.assertTrue(all(d["total_bytes"] >= d["free_bytes"] for d in list_drives()))


if __name__ == "__main__":
    unittest.main()
