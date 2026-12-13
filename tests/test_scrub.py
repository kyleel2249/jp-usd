import tempfile
import unittest
from pathlib import Path

from jpstorage.engine import StorageEngine
from jpstorage.scrub import Scrubber, ScrubBusy, scrub_all


class ScrubTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.engine = StorageEngine(self.root / "meta")
        self.engine.add_member(self.root / "m1")
        self.engine.add_member(self.root / "m2")
        source = self.root / "payload.bin"
        source.write_bytes(b"scrub me " * 200)
        self.obj = self.engine.put("payload.bin", source, replicas=2)

    def tearDown(self):
        self.temp.cleanup()

    def replica_files(self):
        return [p for m in ("m1", "m2") for p in (self.root / m / ".jp-usd" / "objects").glob(self.obj["id"])]

    def test_clean_pool_is_healthy(self):
        result = scrub_all(self.engine)
        self.assertEqual(result["objects_checked"], 1)
        self.assertEqual(result["healthy"], 1)
        self.assertEqual(result["unhealthy"], 0)
        self.assertGreater(result["bytes_verified"], 0)
        self.assertTrue(self.engine.audit_status()["valid"])

    def test_detects_corruption_without_repair(self):
        self.replica_files()[0].write_bytes(b"corrupted")
        result = scrub_all(self.engine)
        self.assertEqual(result["unhealthy"], 1)
        self.assertEqual(result["repaired"], 0)
        self.assertEqual(result["unhealthy_ids"], [self.obj["id"]])

    def test_auto_repair_restores_replica(self):
        self.replica_files()[0].write_bytes(b"corrupted")
        result = scrub_all(self.engine, auto_repair=True)
        self.assertEqual(result["repaired"], 1)
        self.assertEqual(result["unrepairable"], [])
        self.assertTrue(self.engine.verify(self.obj["id"])["healthy"])

    def test_reports_unrepairable_when_all_copies_bad(self):
        for path in self.replica_files():
            path.write_bytes(b"corrupted")
        result = scrub_all(self.engine, auto_repair=True)
        self.assertEqual(result["repaired"], 0)
        self.assertEqual(len(result["unrepairable"]), 1)

    def test_scrubber_background_trigger_and_busy_guard(self):
        scrubber = Scrubber(self.engine)
        self.assertTrue(scrubber.trigger())
        scrubber.wait(10)
        status = scrubber.status()
        self.assertFalse(status["running"])
        self.assertEqual(status["last_result"]["objects_checked"], 1)
        self.assertIsNone(status["last_error"])
        self.assertTrue(scrubber._run_lock.acquire(blocking=False))
        try:
            self.assertFalse(scrubber.trigger())
            with self.assertRaises(ScrubBusy):
                scrubber.run_once()
        finally:
            scrubber._run_lock.release()


if __name__ == "__main__":
    unittest.main()
