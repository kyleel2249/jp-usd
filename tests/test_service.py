import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer

from jpstorage.engine import StorageEngine
from jpstorage.service import make_handler, load_or_create_token


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.engine = StorageEngine(root / "metadata")
        self.token = "test-token-with-more-than-forty-characters-0123456789"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.engine, self.token))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def request(self, path, method="GET", body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = Request(self.base + path, data=data, headers=headers, method=method)
        with urlopen(req, timeout=3) as response:
            return response.status, json.loads(response.read())

    def test_token_is_created_and_reused(self):
        token_path = Path(self.temp.name) / "private" / "control.token"
        first = load_or_create_token(token_path)
        second = load_or_create_token(token_path)
        self.assertGreaterEqual(len(first), 40)
        self.assertEqual(first, second)

    def test_console_page_is_served_without_api_token(self):
        req = Request(self.base + "/")
        with urlopen(req, timeout=3) as response:
            html = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("AUTHENTICATED FILE-POOL CONSOLE", html)

    def test_requires_bearer_token(self):
        with self.assertRaises(HTTPError) as caught:
            self.request("/api/status")
        self.assertEqual(caught.exception.code, 401)

    def test_rejects_invalid_token(self):
        with self.assertRaises(HTTPError) as caught:
            self.request("/api/status", token="incorrect-token")
        self.assertEqual(caught.exception.code, 403)

    def test_authenticated_status_and_audit(self):
        status, body = self.request("/api/status", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(body["service"], "JP-USD Storage Engine")
        self.assertTrue(body["audit"]["valid"])

    def test_add_member_requires_token_and_registers_path(self):
        member_path = Path(self.temp.name) / "member"
        status, body = self.request("/api/members", "POST", {"path": str(member_path)}, self.token)
        self.assertEqual(status, 201)
        self.assertEqual(self.engine.members()[0]["id"], body["id"])

    def test_store_and_verify_file_through_api(self):
        root = Path(self.temp.name)
        member = root / "member"
        self.engine.add_member(member)
        source = root / "payload.bin"
        source.write_bytes(b"transactional file payload")
        status, body = self.request("/api/objects", "POST",
                                    {"name": "payload.bin", "source": str(source), "replicas": 1},
                                    self.token)
        self.assertEqual(status, 201)
        _, verified = self.request("/api/verify/" + body["id"], token=self.token)
        self.assertTrue(verified["healthy"])

    def test_topology_inventory_pool_and_independent_drive_api(self):
        gib = 1 << 30
        inventory = {
            "disks": [{
                "number": 4, "uniqueId": "stable-disk-4", "serialNumber": "serial-4",
                "friendlyName": "Mixed NVMe", "busType": "NVMe", "partitionStyle": "GPT",
                "sizeBytes": 4 * gib, "logicalSectorSize": 512, "physicalSectorSize": 4096,
                "isBoot": False, "isSystem": False, "isReadOnly": False, "isOffline": False,
                "isRemovable": False, "operationalStatus": ["Online"]
            }],
            "partitions": [],
            "physicalDisks": [{
                "serialNumber": "serial-4", "manufacturer": "Vendor", "model": "Mixed NVMe",
                "firmwareVersion": "1.0", "mediaType": "SSD", "healthStatus": "Healthy"
            }]
        }
        status, imported = self.request("/api/topology/inventory", "POST",
                                        {"inventory": inventory}, self.token)
        self.assertEqual(status, 200)
        self.assertEqual(imported["imported"], 1)
        status, pool = self.request("/api/topology/pools", "POST",
                                    {"name": "Shared", "layout": "span"}, self.token)
        self.assertEqual(status, 201)
        status, assigned = self.request("/api/topology/pools/" + pool["pool_id"] + "/members",
                                        "POST", {"unique_id": "stable-disk-4",
                                                 "confirmation": "stable-disk-4"}, self.token)
        self.assertEqual(status, 202)
        self.assertEqual(assigned["active_capacity_bytes"], 0)
        _, topology = self.request("/api/topology", token=self.token)
        self.assertEqual(topology["pools"][0]["member_count"], 1)
        self.assertEqual(topology["pools"][0]["active_capacity_bytes"], 0)

    def test_origin_rejects_non_loopback(self):
        req = Request(self.base + "/api/status", headers={
            "Authorization": "Bearer " + self.token,
            "Origin": "https://attacker.example"
        })
        with urlopen(req, timeout=3) as response:
            self.assertNotIn("Access-Control-Allow-Origin", response.headers)


if __name__ == "__main__":
    unittest.main()
