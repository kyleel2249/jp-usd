import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jpstorage.engine import StorageEngine
from jpstorage.service import make_handler

TOKEN = "test-token-with-more-than-forty-characters-0123456789"
GIB = 1 << 30
INVENTORY = {
    "disks": [{"number": 4, "uniqueId": "stable-disk-4", "serialNumber": "serial-4",
               "friendlyName": "Mixed NVMe", "busType": "NVMe", "partitionStyle": "GPT",
               "sizeBytes": 4 * GIB, "logicalSectorSize": 512, "physicalSectorSize": 4096,
               "isBoot": False, "isSystem": False, "isReadOnly": False, "isOffline": False,
               "isRemovable": False, "operationalStatus": ["Online"]}],
    "partitions": [],
    "physicalDisks": [{"serialNumber": "serial-4", "manufacturer": "Vendor", "model": "Mixed NVMe",
                       "firmwareVersion": "1.0", "mediaType": "SSD", "healthStatus": "Healthy"}]}


class FirmwareApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        engine = StorageEngine(self.root / "meta")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine, TOKEN))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.call("/api/topology/inventory", "POST", {"inventory": INVENTORY})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def call(self, path, method="GET", body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": "Bearer " + TOKEN}
        if data is not None:
            headers["Content-Type"] = "application/json"
        with urlopen(Request(self.base + path, data=data, headers=headers, method=method), timeout=5) as r:
            return r.status, json.loads(r.read())

    def test_advisories_list_drive_and_report_updates_disabled(self):
        _, body = self.call("/api/firmware/advisories")
        self.assertFalse(body["updates_enabled"])
        self.assertEqual(body["advisories"][0]["current_version"], "1.0")
        _, single = self.call("/api/firmware/advisory/stable-disk-4")
        self.assertEqual(single["status"], "no_catalog")

    def test_dry_run_reports_blockers_and_execute_is_refused_by_default(self):
        _, dry = self.call("/api/firmware/apply", "POST",
                           {"unique_id": "stable-disk-4", "image_path": "relative.bin"})
        self.assertTrue(dry["dry_run"])
        self.assertFalse(dry["plan"]["allowed"])
        with self.assertRaises(HTTPError) as caught:
            self.call("/api/firmware/apply", "POST",
                      {"unique_id": "stable-disk-4", "image_path": "x", "execute": True})
        self.assertEqual(caught.exception.code, 403)

    def test_pool_assignment_includes_firmware_advisory(self):
        _, pool = self.call("/api/topology/pools", "POST", {"name": "P"})
        _, assigned = self.call("/api/topology/pools/" + pool["pool_id"] + "/members", "POST",
                                {"unique_id": "stable-disk-4", "confirmation": "stable-disk-4"})
        self.assertIn("firmware_advisory", assigned)

    def test_unknown_drive_is_404(self):
        with self.assertRaises(HTTPError) as caught:
            self.call("/api/firmware/advisory/nope")
        self.assertEqual(caught.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
